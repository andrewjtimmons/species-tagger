"""Command line: `species-tagger setup` and `species-tagger <folder>`."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import model
from .bursts import find_fills
from .photos import ExifTool, find_photos, load_image, read_times, update_keywords
from .region import REGIONS
from .setup_check import exiftool_missing, run_setup, setup_has_passed

MANIFEST_NAME = "species-tagger-manifest.jsonl"
UNKNOWN = "unknown"
PREFETCH = 4

DEFAULT_MIN_SCORE = 0.8
DEFAULT_REGION = "california"
DEFAULT_MIN_SIGHTINGS = 10


def score_arg(text: str) -> float:
    value = float(text)
    if not 0 <= value <= 1:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
    return value


def count_arg(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="species-tagger",
        description="Tag each CR3 and JPEG in a folder with the animal species in it.",
        epilog="Run `species-tagger setup` once before the first use.",
    )
    parser.add_argument("folder", type=Path, help="folder of photos to tag")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the top guesses for every photo, but write nothing",
    )
    parser.add_argument(
        "--min-score",
        type=score_arg,
        default=DEFAULT_MIN_SCORE,
        metavar="N",
        help="below this score, 0 to 1, a photo is unknown (default: %(default)s)",
    )
    parser.add_argument(
        "--region",
        choices=[*REGIONS, "none"],
        default=DEFAULT_REGION,
        help="only guess animals found in this region (default: %(default)s)",
    )
    parser.add_argument(
        "--min-sightings",
        type=count_arg,
        default=DEFAULT_MIN_SIGHTINGS,
        metavar="N",
        help="leave out species seen fewer than N times in the region "
        "(default: %(default)s)",
    )
    parser.add_argument("--device", choices=model.DEVICES, help="default: auto-detect")
    parser.add_argument(
        "--force", action="store_true", help="redo photos that are already done"
    )
    parser.add_argument(
        "--no-bursts",
        action="store_true",
        help="do not name unknown photos from the photos before and after them",
    )
    return parser.parse_args(argv)


def read_manifest(path: Path) -> dict[str, dict]:
    """The latest entry for each file name."""
    entries = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
                entries[entry["file"]] = entry
            except (ValueError, KeyError, TypeError):
                continue  # a line cut short by a crash: that photo is redone
    return entries


def append_manifest(path: Path, entry: dict) -> None:
    # Start on a new line even if a crash cut the last one short.
    existing = path.read_bytes() if path.exists() else b""
    needs_newline = bool(existing) and not existing.endswith(b"\n")
    with path.open("a", encoding="utf-8") as f:
        f.write(("\n" if needs_newline else "") + json.dumps(entry, ensure_ascii=False) + "\n")


def load_ahead(photos: list[Path], exiftool: ExifTool):
    """Yield (photo, future image), loading a few photos ahead of the model."""
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        pending = deque()
        for photo in photos:
            pending.append((photo, pool.submit(load_image, photo, exiftool)))
            if len(pending) > PREFETCH:
                yield pending.popleft()
        while pending:
            yield pending.popleft()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def choose_keyword(best: model.Guess, min_score: float) -> str | None:
    """The keyword to write, or None if the photo counts as unknown."""
    return best.keyword if best.is_animal and best.score >= min_score else None


def make_entry(photo: Path, best: model.Guess, keyword: str | None) -> dict:
    return {
        "file": photo.name,
        "keyword": keyword,
        "species": best.species,
        "score": round(best.score, 4),
    }


def save(photo: Path, entry: dict, previous: dict, writer: ExifTool, manifest: Path) -> None:
    """Write the entry's keyword to the photo, then record it in the manifest."""
    keyword = entry["keyword"]
    # If the answer changed, take back the old keyword, but only if this tool added it.
    ours = previous.get("keyword") if previous.get("added") else None
    added = update_keywords(photo, writer, add=keyword, remove=ours)
    entry["added"] = added or (keyword is not None and keyword == ours)
    entry["tagged_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    append_manifest(manifest, entry)


def classify_photos(photos: list[Path], classifier, args: argparse.Namespace,
                    manifest: Path, entries: dict[str, dict], writer: ExifTool) -> list[str]:
    """Identify each photo and add it to entries. Returns the names that failed."""
    failed = []
    with ExifTool() as reader:  # used only by the loading thread
        for i, (photo, future) in enumerate(load_ahead(photos, reader), 1):
            label = f"[{i}/{len(photos)}] {photo.name}"
            try:
                guesses = classifier.classify(future.result())
                best = guesses[0]
                keyword = choose_keyword(best, args.min_score)
                entry = make_entry(photo, best, keyword)
                if not args.dry_run:
                    save(photo, entry, entries.get(photo.name, {}), writer, manifest)
            except Exception as err:  # one bad photo must not stop the run
                failed.append(photo.name)
                print(f"{label}  FAILED: {err}")
                continue
            entries[photo.name] = entry
            print(f"{label}  {keyword or UNKNOWN}")
            shown = guesses if args.dry_run else [] if keyword else [best]
            for g in shown:
                note = "" if g.is_animal else f", {g.kingdom}"
                print(f"    {g.score:.2f}  {g.keyword} ({g.species}{note})")
    return failed


def fill_bursts(photos: list[Path], args: argparse.Namespace, manifest: Path,
                entries: dict[str, dict], writer: ExifTool) -> list[str]:
    """Name unknown photos from their neighbors. Returns the names filled in."""
    present = {p.name: p for p in photos}
    entries = {name: e for name, e in entries.items() if name in present}
    if all(e["keyword"] for e in entries.values()):
        return []
    fills = find_fills(entries, read_times([present[n] for n in entries], writer))
    if fills:
        print("\nNamed from the photos before and after:")
    filled = []
    for fill in fills:
        old = entries[fill.file]
        entry = {**old, "keyword": fill.keyword, "burst": [fill.before, fill.after]}
        try:
            if not args.dry_run:
                save(present[fill.file], entry, old, writer, manifest)
        except Exception as err:
            print(f"{fill.file}  FAILED: {err}")
            continue
        old.update(entry)
        filled.append(fill.file)
        print(f"{fill.file}  {fill.keyword}")
    return filled


def print_report(entries: list[dict], filled: int, failed: int, dry_run: bool) -> None:
    counts = Counter(e["keyword"] or UNKNOWN for e in entries)
    print("\nspecies found (dry run, nothing written)" if dry_run else "\nspecies tagged")
    unknown = counts.pop(UNKNOWN, 0)
    for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        print(f"{name}: {count}")
    print(f"{UNKNOWN}: {unknown}")
    if filled:
        print(f"({filled} named from the photos before and after)")
    if failed:
        print(f"failed: {failed}")


def run_folder(args: argparse.Namespace) -> int:
    if not args.folder.is_dir():
        print(f"Not a folder: {args.folder}")
        return 1
    if not setup_has_passed():
        print("Run `species-tagger setup` first.")
        return 1
    if exiftool_missing():
        return 1

    folder = args.folder.resolve()
    manifest = folder / MANIFEST_NAME
    everything = find_photos(folder)
    done = read_manifest(manifest)
    # A dry run is for looking at scores, so it covers every photo.
    redo = args.force or args.dry_run
    todo = [p for p in everything if redo or p.name not in done]
    if len(todo) < len(everything):
        print(f"Skipping {len(everything) - len(todo)} already done (use --force to redo)")

    entries = dict(done)
    failed: list[str] = []
    filled: list[str] = []
    with ExifTool() as writer:
        if todo:
            try:
                device = model.pick_device(args.device)
            except ValueError as err:
                print(err)
                return 1
            region = None if args.region == "none" else args.region
            print(
                f"Loading BioCLIP 2 on {device}, cutoff {args.min_score}, "
                f"region {args.region}"
                + (f" (at least {args.min_sightings} sightings)" if region else ""),
                flush=True,
            )
            classifier = model.Classifier(
                device, region=region, min_sightings=args.min_sightings
            )
            failed = classify_photos(todo, classifier, args, manifest, entries, writer)
        if not args.no_bursts:
            filled = fill_bursts(everything, args, manifest, entries, writer)

    changed = ({p.name for p in todo} - set(failed)) | set(filled)
    if not changed and not failed:
        print("No photos to tag.")
        return 0
    print_report([entries[n] for n in changed], len(filled), len(failed), args.dry_run)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[:1] == ["setup"]:
            argparse.ArgumentParser(
                prog="species-tagger setup",
                description="Download the model and check that everything works.",
            ).parse_args(argv[1:])
            return run_setup()
        return run_folder(parse_args(argv))
    except KeyboardInterrupt:
        print("\nStopped. Finished photos are recorded, so run it again to continue.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
