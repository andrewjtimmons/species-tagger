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
from .photos import ExifTool, find_photos, load_image, update_keywords
from .region import REGIONS
from .setup_check import exiftool_missing, run_setup, setup_has_passed

MANIFEST_NAME = "species-tagger-manifest.jsonl"
UNKNOWN = "unknown"
PREFETCH = 4

DEFAULT_MIN_SCORE = 0.8
DEFAULT_REGION = "california"


def score_arg(text: str) -> float:
    value = float(text)
    if not 0 <= value <= 1:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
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
    parser.add_argument("--device", choices=model.DEVICES, help="default: auto-detect")
    parser.add_argument(
        "--force", action="store_true", help="redo photos that are already done"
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


def tag_photo(photo: Path, best: model.Guess, keyword: str | None, previous: dict,
              writer: ExifTool) -> dict:
    """Write the keyword and return the photo's manifest entry."""
    # On a --force rerun, take back the old keyword, but only if this tool added it.
    ours = previous.get("keyword") if previous.get("added") else None
    added = update_keywords(photo, writer, add=keyword, remove=ours)
    return {
        "file": photo.name,
        "keyword": keyword,
        "added": added or (keyword is not None and keyword == ours),
        "species": best.species,
        "score": round(best.score, 4),
        "tagged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def process(photos: list[Path], classifier, args: argparse.Namespace,
            manifest: Path, done: dict[str, dict]) -> int:
    counts: Counter = Counter()
    failed = 0
    # Two processes: one is used by the loading thread, one by this thread.
    with ExifTool() as reader, ExifTool() as writer:
        for i, (photo, future) in enumerate(load_ahead(photos, reader), 1):
            label = f"[{i}/{len(photos)}] {photo.name}"
            try:
                guesses = classifier.classify(future.result())
                best = guesses[0]
                keyword = choose_keyword(best, args.min_score)
                if not args.dry_run:
                    entry = tag_photo(photo, best, keyword, done.get(photo.name, {}), writer)
                    append_manifest(manifest, entry)
            except Exception as err:  # one bad photo must not stop the run
                failed += 1
                print(f"{label}  FAILED: {err}")
                continue
            counts[keyword or UNKNOWN] += 1
            print(f"{label}  {keyword or UNKNOWN}")
            shown = guesses if args.dry_run else [] if keyword else [best]
            for g in shown:
                note = "" if g.is_animal else f", {g.kingdom}"
                print(f"    {g.score:.2f}  {g.keyword} ({g.species}{note})")

    print("\nspecies found (dry run, nothing written)" if args.dry_run else "\nspecies tagged")
    unknown = counts.pop(UNKNOWN, 0)
    for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        print(f"{name}: {count}")
    print(f"{UNKNOWN}: {unknown}")
    if failed:
        print(f"failed: {failed}")
    return 1 if failed else 0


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
    photos = find_photos(folder)
    done = read_manifest(manifest)
    # A dry run is for looking at scores, so it covers every photo.
    if not (args.force or args.dry_run):
        total = len(photos)
        photos = [p for p in photos if p.name not in done]
        if total != len(photos):
            print(f"Skipping {total - len(photos)} already done (use --force to redo)")
    if not photos:
        print("No photos to tag.")
        return 0

    try:
        device = model.pick_device(args.device)
    except ValueError as err:
        print(err)
        return 1
    region = None if args.region == "none" else args.region
    print(
        f"Loading BioCLIP 2 on {device}, cutoff {args.min_score}, "
        f"region {args.region}",
        flush=True,
    )
    return process(photos, model.Classifier(device, region=region), args, manifest, done)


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
