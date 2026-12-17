"""Tests for everything but the model, which is replaced by a fake.

Run with: python -m unittest discover tests   (needs exiftool)
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from species_tagger import cli
from species_tagger.model import Guess, title_case
from species_tagger.bursts import find_fills, parse_time
from species_tagger.region import group_labels, load_species
from species_tagger.photos import (
    ExifTool, ExifToolError, find_photos, load_image, read_keywords, update_keywords,
)

HERON = Guess("Ardea herodias", "Great blue heron", "Animalia", 0.9)
KITE = Guess("Elanus leucurus", "White-tailed kite", "Animalia", 0.9)


class FakeClassifier:
    def __init__(self, guess):
        self.guess = guess
        self.calls = 0

    def classify(self, image, k=3):
        self.calls += 1
        return [self.guess]


class TaggerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.exiftool = ExifTool()
        self.addCleanup(self.exiftool.close)

    def jpeg(self, name="a.jpg", size=(60, 40)):
        path = self.dir / name
        Image.new("RGB", size, "gray").save(path)
        return path

    def run_cli(self, guess, *options):
        fake = FakeClassifier(guess)
        out = io.StringIO()
        with mock.patch.object(cli, "setup_has_passed", return_value=True), \
                mock.patch.object(cli.model, "Classifier", return_value=fake), \
                contextlib.redirect_stdout(out):
            code = cli.main([str(self.dir), "--device", "cpu", *options])
        return code, out.getvalue(), fake.calls

    def keywords(self, path):
        return read_keywords(path, self.exiftool)

    def test_title_case(self):
        self.assertEqual(title_case("Great blue heron"), "Great Blue Heron")
        self.assertEqual(title_case("Anna's hummingbird"), "Anna's Hummingbird")
        self.assertEqual(title_case("bird of paradise"), "Bird of Paradise")

    def test_no_common_name_uses_scientific_name(self):
        self.assertEqual(Guess("Ardea alba", "", "Animalia", 0.9).keyword, "Ardea alba")

    def test_find_photos(self):
        for name in ("b.CR3", "a.JPG", "c.jpeg", "d.xmp", ".hidden.jpg", "e.png"):
            (self.dir / name).touch()
        self.assertEqual([p.name for p in find_photos(self.dir)], ["a.JPG", "b.CR3", "c.jpeg"])

    def test_raw_gets_sidecar_and_is_not_modified(self):
        raw = self.dir / "a.CR3"
        raw.write_bytes(b"raw")
        self.assertTrue(update_keywords(raw, self.exiftool, add="Great Blue Heron"))
        self.assertEqual(raw.read_bytes(), b"raw")
        self.assertEqual(self.keywords(self.dir / "a.xmp"), ["Great Blue Heron"])

    def test_existing_sidecar_keeps_its_contents(self):
        raw, sidecar = self.dir / "a.CR3", self.dir / "a.XMP"
        raw.touch()
        self.exiftool.run("-XMP-dc:Subject=trip", "-XMP-xmp:Rating=4", str(sidecar))
        update_keywords(raw, self.exiftool, add="Great Blue Heron")
        self.assertEqual(self.keywords(sidecar), ["trip", "Great Blue Heron"])
        self.assertEqual(self.exiftool.run("-s3", "-XMP-xmp:Rating", str(sidecar)).strip(), b"4")
        self.assertFalse(update_keywords(raw, self.exiftool, add="Great Blue Heron"))
        self.assertEqual(len([p for p in self.dir.iterdir() if p.suffix.lower() == ".xmp"]), 1)

    def test_jpeg_is_rotated_upright(self):
        path = self.jpeg()
        self.exiftool.run("-n", "-overwrite_original", "-IFD0:Orientation=6", str(path))
        self.assertEqual(load_image(path, self.exiftool).size, (40, 60))

    def test_exiftool_error_is_reported_and_process_survives(self):
        with self.assertRaises(ExifToolError):
            self.exiftool.run("-j", str(self.dir / "missing.jpg"))
        self.assertIn(b".", self.exiftool.run("-ver"))

    def test_rerun_skips_done_and_unknown_photos(self):
        path = self.jpeg()
        unsure = Guess("Ardea herodias", "Great blue heron", "Animalia", 0.1)
        code, out, calls = self.run_cli(unsure)
        self.assertEqual((code, calls), (0, 1))
        self.assertIn("unknown: 1", out)
        self.assertEqual(self.keywords(path), [])
        self.assertEqual(self.run_cli(HERON)[2], 0)

    def test_plants_are_unknown(self):
        path = self.jpeg()
        self.run_cli(Guess("Quercus agrifolia", "Coast live oak", "Plantae", 0.99))
        self.assertEqual(self.keywords(path), [])

    def test_dry_run_writes_nothing(self):
        path = self.jpeg()
        before = path.read_bytes()
        _, out, _ = self.run_cli(HERON, "--dry-run")
        self.assertIn("0.90  Great Blue Heron (Ardea herodias)", out)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.dir.iterdir()), [path])

    def test_force_replaces_the_tools_own_keyword(self):
        path = self.jpeg()
        self.run_cli(HERON)
        self.run_cli(HERON, "--force")
        self.run_cli(KITE, "--force")
        self.assertEqual(self.keywords(path), ["White-tailed Kite"])

    def test_force_keeps_a_keyword_the_user_added(self):
        path = self.jpeg()
        update_keywords(path, self.exiftool, add="Great Blue Heron")
        self.run_cli(HERON)
        self.run_cli(KITE, "--force")
        self.assertEqual(self.keywords(path), ["Great Blue Heron", "White-tailed Kite"])

    def test_bad_photo_fails_alone_and_is_retried(self):
        (self.dir / "bad.jpg").write_bytes(b"not a jpeg")
        self.jpeg("good.jpg")
        code, out, _ = self.run_cli(HERON)
        self.assertEqual(code, 1)
        self.assertIn("Great Blue Heron: 1", out)
        self.assertIn("failed: 1", out)
        lines = (self.dir / cli.MANIFEST_NAME).read_text().splitlines()
        self.assertEqual([json.loads(x)["file"] for x in lines], ["good.jpg"])

    def test_manifest_survives_a_truncated_line(self):
        manifest = self.dir / cli.MANIFEST_NAME
        manifest.write_text('{"file": "a.jpg"}\n{"file": "b.j')
        cli.append_manifest(manifest, {"file": "c.jpg"})
        self.assertEqual(set(cli.read_manifest(manifest)), {"a.jpg", "c.jpg"})

    def test_find_fills(self):
        def entry(keyword, species="Ardea herodias", **extra):
            return {"keyword": keyword, "species": species, **extra}

        heron, agrees, other = entry("Heron"), entry(None), entry(None, "Capra hircus")

        def filled(*rows):
            names = "abcdefgh"
            entries = {names[i]: e for i, (e, _) in enumerate(rows)}
            times = {names[i]: t for i, (_, t) in enumerate(rows)}
            return [f.file for f in find_fills(entries, times)]

        # Same burst: filled whatever the photo's own guess was.
        self.assertEqual(filled((heron, 0), (other, 0.1), (agrees, 0.2), (heron, 0.3)), ["b", "c"])
        # Same scene: filled only if the photo's own guess agrees.
        self.assertEqual(filled((heron, 0), (other, 5), (agrees, 6), (heron, 30)), ["c"])
        self.assertEqual(filled((heron, 0), (agrees, 5), (heron, 90)), [])
        # The neighbors must agree, and there must be one on each side.
        kite = entry("Kite", "Elanus leucurus")
        self.assertEqual(filled((heron, 0), (agrees, 0.1), (kite, 0.2)), [])
        self.assertEqual(filled((heron, 0), (agrees, 0.1)), [])
        # A photo that was filled in does not vouch for others.
        borrowed = entry("Heron", burst=["x", "y"])
        self.assertEqual(filled((heron, 0), (agrees, 0.1), (borrowed, 0.2)), [])

    def test_parse_time(self):
        gap = parse_time("2026:12:16 16:54:42.07-07:00") - parse_time("2026:12:16 16:54:41.97-07:00")
        self.assertAlmostEqual(gap, 0.1, places=3)
        self.assertIsNone(parse_time(None))
        self.assertIsNone(parse_time("0000:00:00 00:00:00"))

    def test_bursts_are_filled_on_a_rerun_and_undone_by_force(self):
        photos = [self.jpeg(f"{n}.jpg") for n in "abc"]
        for i, photo in enumerate(photos):
            self.exiftool.run("-overwrite_original", "-DateTimeOriginal=2026:12:16 10:00:00",
                              f"-SubSecTimeOriginal={i}0", str(photo))
        manifest = self.dir / cli.MANIFEST_NAME
        for name, keyword in (("a", "Heron"), ("b", None), ("c", "Heron")):
            cli.append_manifest(manifest, {"file": f"{name}.jpg", "keyword": keyword,
                                           "species": "Ardea herodias", "score": 0.5})
        self.assertIn("No photos to tag", self.run_cli(KITE, "--no-bursts")[1])
        code, out, calls = self.run_cli(KITE)
        self.assertEqual((code, calls), (0, 0))
        self.assertIn("Heron: 1\nunknown: 0\n(1 named", out)
        self.assertEqual(self.keywords(photos[1]), ["Heron"])
        self.assertIn("No photos to tag", self.run_cli(KITE)[1])
        self.run_cli(KITE, "--force")
        self.assertEqual(self.keywords(photos[1]), ["White-tailed Kite"])

    def test_region_groups(self):
        def label(kingdom, class_, name, common=""):
            return [[kingdom, "", class_, "", "", *name.split()], common]

        labels = [
            label("Animalia", "Aves", "Ardea herodias", "Great blue heron"),
            label("Animalia", "Aves", "Accipiter cooperii", "Cooper's hawk"),  # renamed
            label("Animalia", "Aves", "Astur cooperii"),  # same species, new name
            label("Animalia", "Aves", "Circus cyaneus", "Hen harrier"),  # split
            label("Animalia", "Aves", "Elanus caeruleus", "Black-winged Kite"),  # not in CA
            label("Plantae", "", "Quercus robur", "English oak"),
        ]
        assigned, groups = group_labels(labels, load_species("california"))
        names = [groups[i][1] if i >= 0 else None for i in assigned]
        self.assertEqual(names, ["Great Blue Heron", "Cooper's Hawk", "Cooper's Hawk",
                                 "Northern Harrier", None, "English oak"])
        self.assertEqual(assigned[1], assigned[2])

    def test_min_sightings(self):
        def names(minimum):
            return {s["common_name"] for s in load_species("california", minimum)}

        self.assertIn("Pearl Kite", names(0))  # seen once
        self.assertNotIn("Pearl Kite", names(10))
        self.assertIn("White-tailed Kite", names(10))

    def test_min_sightings_option_reaches_the_model(self):
        self.jpeg()
        for options, expected in (([], 10), (["--min-sightings", "3"], 3)):
            with mock.patch.object(cli, "setup_has_passed", return_value=True), \
                    mock.patch.object(cli.model, "Classifier",
                                      return_value=FakeClassifier(HERON)) as made, \
                    contextlib.redirect_stdout(io.StringIO()):
                cli.main([str(self.dir), "--device", "cpu", "--dry-run", *options])
            self.assertEqual(made.call_args.kwargs["min_sightings"], expected)

    def test_refuses_to_run_before_setup(self):
        out = io.StringIO()
        with mock.patch.object(cli, "setup_has_passed", return_value=False), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main([str(self.dir)]), 1)
        self.assertIn("species-tagger setup", out.getvalue())


if __name__ == "__main__":
    unittest.main()
