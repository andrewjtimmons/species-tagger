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
