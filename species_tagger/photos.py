"""Finding photos, reading their previews, and writing keywords with exiftool."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageOps

from .bursts import parse_time

RAW_EXTS = {".cr3"}
JPEG_EXTS = {".jpg", ".jpeg"}
ORIENTATION_TAG = 0x0112

# The model sees 224x224, so decoding the JPEG at reduced size loses nothing
# and is several times faster than decoding all 24 megapixels.
DECODE_SIZE = (896, 896)


class ExifToolError(RuntimeError):
    pass


class ExifTool:
    """One long-lived exiftool process. Starting one per file is slow.

    Not thread-safe: use one instance per thread.
    """

    def __init__(self) -> None:
        self._count = 0
        self._proc = subprocess.Popen(
            ["exiftool", "-stay_open", "True", "-@", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def __enter__(self) -> ExifTool:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self._proc.poll() is None:
            try:
                self._proc.communicate(b"-stay_open\nFalse\n", timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                self._proc.kill()
                self._proc.wait()

    def run(self, *args: str, check: bool = True) -> bytes:
        """Run one exiftool command and return its stdout.

        With check=False, errors about some of the files are ignored.
        """
        if any("\n" in a or "\r" in a for a in args):
            raise ExifToolError("file names containing line breaks are not supported")
        self._count += 1
        n = self._count
        # -echo4 prints to stderr when the command is done, with its exit status.
        lines = [*args, "-echo4", f"{{done{n} ${{status}}}}", f"-execute{n}", ""]
        try:
            self._proc.stdin.write("\n".join(lines).encode())
            self._proc.stdin.flush()
        except OSError as err:
            raise ExifToolError("exiftool stopped unexpectedly") from err
        out = self._read_until(self._proc.stdout, f"{{ready{n}}}".encode())
        errors = []
        marker = f"{{done{n} ".encode()
        while True:
            line = self._proc.stderr.readline()
            if not line:
                raise ExifToolError("exiftool stopped unexpectedly")
            if line.startswith(marker):
                status = line[len(marker):].strip(b"}\r\n ")
                break
            errors.append(line.decode(errors="replace").strip())
        if check and status != b"0":
            raise ExifToolError("; ".join(errors) or f"exiftool failed ({status.decode()})")
        return out

    @staticmethod
    def _read_until(stream, marker: bytes) -> bytes:
        """Read lines until one ends with marker. Binary output has no final newline."""
        chunks = []
        while True:
            line = stream.readline()
            if not line:
                raise ExifToolError("exiftool stopped unexpectedly")
            stripped = line.rstrip(b"\r\n")
            if stripped.endswith(marker):
                chunks.append(stripped[: -len(marker)])
                return b"".join(chunks)
            chunks.append(line)


def is_raw(photo: Path) -> bool:
    return photo.suffix.lower() in RAW_EXTS


def find_photos(folder: Path) -> list[Path]:
    """Every CR3 and JPEG directly inside folder, sorted by name."""
    return sorted(
        p
        for p in folder.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in RAW_EXTS | JPEG_EXTS
    )


def load_image(photo: Path, exiftool: ExifTool) -> Image.Image:
    """Load the photo upright, using the embedded preview for a raw file."""
    if not is_raw(photo):
        return _decode(photo)

    data = exiftool.run("-b", "-JpgFromRaw", str(photo))
    if not data:
        data = exiftool.run("-b", "-PreviewImage", str(photo))
    if not data:
        raise ValueError("no embedded JPEG preview found")
    # The preview is stored as the sensor saw it. The raw holds the rotation.
    orientation = exiftool.run("-n", "-s3", "-IFD0:Orientation", str(photo)).strip()
    return _decode(io.BytesIO(data), int(orientation or 1))


def _decode(source, orientation: int | None = None) -> Image.Image:
    with Image.open(source) as image:
        image.draft("RGB", DECODE_SIZE)
        if orientation is not None:
            image.getexif()[ORIENTATION_TAG] = orientation
        return ImageOps.exif_transpose(image).convert("RGB")


def read_times(photos: list[Path], exiftool: ExifTool) -> dict[str, float]:
    """When each photo was taken, in seconds. Photos without a date are left out."""
    tags = ("-SubSecDateTimeOriginal", "-DateTimeOriginal")
    out = exiftool.run("-j", "-fast2", *tags, *map(str, photos), check=False)
    times = {}
    for record in json.loads(out or b"[]"):
        taken = parse_time(
            record.get("SubSecDateTimeOriginal") or record.get("DateTimeOriginal")
        )
        if taken is not None:
            times[Path(record["SourceFile"]).name] = taken
    return times


def find_sidecar(photo: Path) -> Path | None:
    """Return the photo's existing sidecar, matching .xmp in any case."""
    for p in photo.parent.iterdir():
        if p.stem == photo.stem and p.suffix.lower() == ".xmp":
            return p
    return None


def keyword_target(photo: Path) -> Path:
    """The file that holds the photo's keywords. A raw file is never written to."""
    if is_raw(photo):
        return find_sidecar(photo) or photo.with_suffix(".xmp")
    return photo


def read_keywords(target: Path, exiftool: ExifTool) -> list[str]:
    if not target.exists():
        return []
    record = json.loads(exiftool.run("-j", "-XMP-dc:Subject", str(target)))[0]
    subject = record.get("Subject", [])
    return [str(s) for s in (subject if isinstance(subject, list) else [subject])]


def update_keywords(
    photo: Path, exiftool: ExifTool, add: str | None = None, remove: str | None = None
) -> bool:
    """Add and remove one keyword, keeping everything else in the file.

    Returns True if `add` was not already there.
    """
    target = keyword_target(photo)
    existing = read_keywords(target, exiftool)
    args = []
    if remove is not None and remove != add and remove in existing:
        args.append(f"-XMP-dc:Subject-={remove}")
    added = add is not None and add not in existing
    if added:
        args.append(f"-XMP-dc:Subject+={add}")
    if args:
        # -P keeps the file's modification date.
        exiftool.run("-overwrite_original", "-P", *args, str(target))
    return added
