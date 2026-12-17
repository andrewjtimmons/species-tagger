# Species tagger v1 plan

Dec 15, 2026 · @andy

## Status

Dec 15, 2026: v1 is built. `species-tagger setup` and `species-tagger <folder>` both work on the MacBook. What is left is calibrating the cutoff and importing a photo whose sidecar the tool created from scratch. See README.md for how to install and run it.

First real batch, Dec 16, 2026: 1,635 CR3s in 9.5 minutes, no failures. 1,292 were tagged across 10 species and 343 were unknown. In a spot check of 40 tagged photos the tags looked right, apart from one crow that may be a raven. Most of the 40 unknowns checked did show a bird, often the same one as in neighboring photos. Several best guesses between 0.6 and 0.8 were wrong, which supports the 0.8 cutoff.

Where the build differs from or adds to the plan below:

- `uv tool install` installs the dependencies. `setup` checks them, downloads the model and runs the self-test.
- `--min-score` defaults to 0.8, chosen by Andy on Dec 16, 2026. It has not been calibrated on photos of known species.
- Guesses are limited to animals found in California by default (`--region california`, added Dec 16, 2026). The list comes from iNaturalist. `--region none` turns it off. This replaces the `--region-taxa` idea below: pybioclip's own subset feature would force a plant photo into the nearest animal, so plants and fungi stay in as possible answers.
- A photo whose best guess is not an animal counts as unknown, because BioCLIP also knows plants and fungi.
- If BioCLIP has no common name for a species, the keyword is the scientific name.
- `--dry-run` covers every photo, including ones already in the manifest.
- `--force` removes a keyword the tool added earlier if the new answer is different. Keywords the tool did not add are kept.
- Portrait CR3s are rotated upright first. The embedded preview is stored sideways, and a sideways test photo was misidentified.
- Species with fewer than 10 sightings in the California list are left out (`--min-sightings`, added Dec 16, 2026). The default of 10 was chosen from the counts and has not been tested on a batch.
- Unknown photos can take their species from the photos just before and after them (added Dec 16, 2026, see Bursts in README.md). On the first batch this named 151 of the 343 unknowns. All 151 were looked at: about 14 show a small, blurry bird that is probably, but not certainly, the same species.
- Subfolders are not searched.

## Goal

v1 is a command-line tool for macOS that identifies the animal species in each photo in a folder and writes it as a keyword that Lightroom cloud can search. It runs BioCLIP 2 locally through the [pybioclip](https://github.com/imageomics/pybioclip) package. It classifies from the JPEG preview embedded in each raw file, so it never decodes a raw. At the end it prints a count per species.

The project lives in a new `species-tagger` directory inside `~/Desktop/dev`. It is a git repo, and commits are pushed to GitHub.

These are out of scope for v1:

- Windows and CUDA support. The design keeps this easy to add later.
- Cropping to the animal with a detector such as MegaDetector.
- Tagging photos that are already in Lightroom cloud. Adobe's public API has no way to write keywords to an existing photo, so the tool runs on photos before import.
- SpeciesNet as a second model.

## Setup command

`species-tagger setup` gets the machine ready and proves the model works before any real run. The main command refuses to run until setup has passed.

1. Check the Python version and install the dependencies, mainly `pybioclip` and PyTorch.
2. Check that `exiftool` is installed. If it is missing, print the install command (`brew install exiftool`).
3. Download the BioCLIP 2 model and its TreeOfLife label embeddings. pybioclip fetches both on first use, and this step forces that download so the first real run is not slow.
4. Detect the compute device and report it.
5. Run a self-test: classify a sample photo bundled with the tool and confirm the expected species comes back.
6. Record that setup passed, along with the model version and device.

## Pipeline

`species-tagger /path/to/folder` runs six steps on the folder it is pointed at.

1. **Scan.** Find every CR3 and JPEG in the folder. Skip any file already listed in the manifest (see step 6), so reruns are safe.
2. **Extract previews.** Pull the embedded full-size JPEG from each CR3 with exiftool, streamed straight into memory. No temp files are written. A small background queue extracts a few photos ahead of the model. JPEGs are read directly.
3. **Classify.** Run BioCLIP 2 through pybioclip's `TreeOfLifeClassifier` at species rank. Each photo gets a top species, its common name and a score.
4. **Apply the cutoff.** A photo whose top score is below the cutoff counts as unknown and gets no keyword. BioCLIP always guesses something, even for a photo with no animal, so the cutoff is what keeps bad tags out.
5. **Write keywords.** Write the common name, such as "Great Blue Heron", to XMP `dc:subject`. For a CR3 this goes in a sidecar next to the file (`IMG_1234.CR3` gets `IMG_1234.xmp`), and the raw is never modified. If the sidecar already exists, the keyword is added to it, and its existing keywords, edits and other metadata are kept. Otherwise a new sidecar is created. For a JPEG the keyword is embedded in the file. Lightroom cloud keywords are flat, so no hierarchical fields are written. Exiftool runs once in `-stay_open` batch mode, because launching it per file costs 100–200 ms each.
6. **Record and report.** Append each file and its result to a manifest file in the folder. The manifest is how the tool knows a file is done. A keyword cannot serve as that marker, because unknown photos have no keyword and would be reclassified on every run. Then print the counts, highest first:

```
species tagged
Great Blue Heron: 25
Anna's Hummingbird: 20
unknown: 10
```

Device selection is automatic: CUDA if present, then Apple's GPU (MPS), then CPU. pybioclip takes the device as a parameter, which is what makes Windows support a small later change.

## Command-line options

v1 has two commands, `species-tagger setup` and `species-tagger <folder>`. The folder command takes these options.

| Option | What it does | Default |
| --- | --- | --- |
| `--dry-run` | Classify and print each photo's top guesses and scores, but write nothing | Off |
| `--min-score <n>` | Cutoff below which a photo counts as unknown | 0.8, see below |
| `--device <name>` | Force `cuda`, `mps` or `cpu` | Auto-detect |
| `--force` | Ignore the manifest and reclassify every file | Off |

The cutoff has no documented value. pybioclip's docs recommend no threshold, and their own examples show a correct ID scoring 0.94 in one case and 0.77 in another. The plan is to calibrate it: run `--dry-run` on a folder of photos whose species are known, read the scores, and pick the cutoff from that.

## Lightroom import test

One risk has to be settled before the build: it is not confirmed that Lightroom cloud reads keywords from a CR3's XMP sidecar on import. Lightroom reliably reads edits from sidecars. For keywords, one [Lightroom Queen forum report](https://www.lightroomqueen.com/community/goto/post?id=1217901) found that Adobe's cloud read them from XMP embedded in the file but not from a raw file's sidecar. That report was about photos synced from Lightroom Classic, so it may not apply to a direct import.

The test uses `tag_test.py`, a script that writes one given species keyword to every photo in a folder. It uses the same write path the real tool will use.

1. Make a folder with one CR3 and one JPEG.
2. Run `brew install exiftool`, then `python3 tag_test.py /path/to/folder "Great Blue Heron"`.
3. Import both photos into Lightroom, selecting only the photos and not the `.xmp` file.
4. Search Lightroom for "Great Blue Heron".

| Result | What it means |
| --- | --- |
| Both photos found | Sidecars work. Build v1 as planned. |
| Only the JPEG found | Lightroom ignores sidecar keywords. Step 5 of the pipeline changes: convert each CR3 to DNG, which holds XMP inside the file, and import the DNG. |
| Neither found | `dc:subject` is not enough by itself. Investigate before building. |

**Result, Dec 15, 2026: sidecars work, so no DNG conversion is needed.** One CR3 (Canon EOS R6 Mark II) was imported with a sidecar that Lightroom had written earlier and `tag_test.py` had added the keyword to. The keyword showed up on the photo in Lightroom. Searching `keyword: great blue heron` found it, and so did plain `great blue heron`. The photo is of a White-tailed Kite, so plain search must have matched the keyword and not the picture. The plain search returned about 700 photos, many with no keyword, because Lightroom's search also guesses from picture content, so the `keyword:` form is the easier way to find tagged photos.

Not tested yet: a sidecar created from scratch by the script, and a JPEG.

The script has been run on a JPEG and a stand-in file with a `.CR3` extension, not on a real CR3. It wrote the keyword to `dc:subject` in both cases, left the stand-in raw unchanged, and did not duplicate the keyword on a second run.

```python
#!/usr/bin/env python3
"""Write one species keyword to every photo in a folder.

This is the Lightroom import test for the species tagger. It writes the
keyword to XMP dc:subject, the standard keyword field.

  Raw files (CR3, CR2, ...): the keyword goes in a sidecar next to the
  file, e.g. IMG_1234.CR3 -> IMG_1234.xmp. The raw file is not modified.
  If the sidecar already exists, the keyword is added to it and everything
  else in it is kept. Otherwise a new sidecar is created.

  JPEG / HEIC / TIFF / DNG: the keyword is embedded in the file itself.

Usage:
  python3 tag_test.py /path/to/folder "Great Blue Heron"

Requires exiftool (macOS: brew install exiftool).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

RAW_EXTS = {".cr3", ".cr2", ".crw", ".nef", ".arw", ".raf", ".orf", ".rw2"}
EMBED_EXTS = {".jpg", ".jpeg", ".heic", ".tif", ".tiff", ".dng"}


def find_sidecar(photo: Path) -> Path | None:
    """Return the photo's existing sidecar, matching .xmp in any case."""
    for p in photo.parent.iterdir():
        if p.stem == photo.stem and p.suffix.lower() == ".xmp":
            return p
    return None


def write_keyword(target: Path, keyword: str) -> None:
    """Add the keyword to dc:subject in target, without duplicating it.

    Other keywords and metadata already in target are kept. If target is an
    .xmp file that does not exist yet, exiftool creates it.
    """
    cmd = [
        "exiftool",
        "-overwrite_original",
        f"-XMP-dc:Subject-={keyword}",  # remove first so reruns don't duplicate
        f"-XMP-dc:Subject+={keyword}",
        str(target),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())


def read_keywords(target: Path) -> str:
    result = subprocess.run(
        ["exiftool", "-s3", "-XMP-dc:Subject", str(target)],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="folder of photos to tag")
    parser.add_argument("species", help='keyword to write, e.g. "Great Blue Heron"')
    args = parser.parse_args()

    if shutil.which("exiftool") is None:
        print("exiftool is not installed. On macOS run: brew install exiftool")
        return 1
    if not args.folder.is_dir():
        print(f"Not a folder: {args.folder}")
        return 1

    photos = sorted(
        p
        for p in args.folder.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in RAW_EXTS | EMBED_EXTS
    )
    if not photos:
        print(f"No photos found in {args.folder}")
        return 1

    tagged = 0
    for photo in photos:
        is_raw = photo.suffix.lower() in RAW_EXTS
        if is_raw:
            existing = find_sidecar(photo)
            target = existing or photo.with_suffix(".xmp")
            where = f"{'updated' if existing else 'created'} sidecar {target.name}"
        else:
            target = photo
            where = "embedded"
        try:
            write_keyword(target, args.species)
        except RuntimeError as err:
            print(f"FAILED  {photo.name}: {err}")
            continue
        tagged += 1
        print(f"tagged  {photo.name}  ({where})  keywords: {read_keywords(target)}")

    print(f"\nspecies tagged\n{args.species}: {tagged}")
    return 0 if tagged == len(photos) else 1


if __name__ == "__main__":
    sys.exit(main())
```

## Improving prediction accuracy

pybioclip's own guide, [Improving Prediction Accuracy](https://imageomics.org/pybioclip/geo-restricted-taxa/), is about one idea: restrict the labels BioCLIP can choose from to the species found in a region. Its worked example is birds in Hawai'i, where the unrestricted top predictions are wrong and the restricted ones are right.

The page has these sections:

- **Prediction Using a Geographically Restricted List.** Introduces the three pybioclip features for predicting from a limited set of terms: `--cls`, `--bins` and `--subset`.
- **Getting a Geographically Restricted List of Taxa.** Names two sources for a region's species list, GBIF and Map of Life.
  - **GBIF Web Interface Tutorial.** Builds a species-list download for a region drawn as a polygon, filtered to a group such as birds.
  - **MOL Web Interface Tutorial.** Downloads a species list from a Map of Life regional species report.
- **Examples Using a Geographically Restricted List of Taxa for Prediction.** Runs each of the three features on the Hawai'i bird list and shows the output.

The three features map to possible command-line options for this tool. None is in v1 yet.

| pybioclip feature | What it does | Possible option here |
| --- | --- | --- |
| `--cls <file>` | Predicts only from a text file of labels, one per line. Labels can be species, families or orders. | `--species-list <file>` |
| `--subset <file.csv>` | Predicts only within listed taxa, reusing the precomputed TreeOfLife embeddings. Faster than `--cls`, and always answers at species level. | `--region-taxa <file.csv>` |
| `--bins <file.csv>` | Groups labels into custom bins, such as families into "Waterfowl". | `--bins <file.csv>`, if broad group keywords are wanted |

pybioclip also has `--k <n>`, which returns the top n predictions. The `--dry-run` output should use it to show the top few guesses per photo.

## Open decisions and build order

Three decisions are still open:

- [ ] Keyword format: common name only, or common name plus scientific name as a second keyword?
- [ ] Cutoff value for `--min-score`, set from a dry run on photos with known species.
- [x] Which accuracy options, if any, go into v1. A regional species list, limited to California.

The build goes in this order:

1. Create `~/Desktop/dev/species-tagger`, run `git init`, add a GitHub remote, and commit `tag_test.py`.
2. Run the Lightroom import test and record the result.
3. Build `species-tagger setup` and confirm the self-test passes on the MacBook Air.
4. Build the pipeline with `--dry-run` first, then calibrate the cutoff.
5. Add keyword writing and the manifest, using the sidecar or DNG route the test selected.
6. Push each step to GitHub as it lands.

These are the facts the build can rely on, with their sources:

- BioCLIP 2 is MIT licensed and is pybioclip's default model. See the [model card](https://huggingface.co/imageomics/bioclip-2) and the [pybioclip repo](https://github.com/imageomics/pybioclip).
- pybioclip's Python API is `TreeOfLifeClassifier().predict(image, Rank.SPECIES)`, which returns the taxonomy, a `common_name` and a `score`. See the [Python tutorial](https://imageomics.github.io/pybioclip/python-tutorial).
- Lightroom cloud keywords are a flat list with no hierarchy. See [Lightroom Queen on keyword sync](https://www.lightroomqueen.com/sync-keywords/).
- Adobe's public Lightroom API has no documented way to write keywords to an existing asset. See this [Adobe community thread](https://community.adobe.com/questions-680/lightroom-partner-api-writing-keywords-title-and-caption-of-existing-assets-1654313) from November 2026.

The speed figures discussed for this project were estimates: about 0.15–0.3 s per image on the MacBook Air and 15–25 ms on the RTX 4070 Ti Super. Measured on the MacBook (M4): about 0.2–0.3 s per image once the model is loaded, plus about 20 s to start. The RTX figure has not been measured.
