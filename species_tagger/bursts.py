"""Naming unknown photos from the photos taken just before and after them.

In a burst the bird often turns away or blurs for a few frames. If the nearest
identified photos on both sides show the same species, the frames in between
almost certainly do too.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

# The identified photos on either side are at most this many seconds apart.
SAME_BURST = 1.0
# Over a longer gap the photo's own best guess must also be that species.
SAME_SCENE = 60.0


@dataclass(frozen=True)
class Fill:
    file: str
    keyword: str
    before: str
    after: str


def parse_time(text: str | None) -> float | None:
    """Seconds from an exiftool date. The time zone is ignored: only gaps matter."""
    if not text:
        return None
    for length, pattern in ((22, "%Y:%m:%d %H:%M:%S.%f"), (19, "%Y:%m:%d %H:%M:%S")):
        try:
            return datetime.strptime(text[:length], pattern).timestamp()
        except ValueError:
            continue
    return None


def find_fills(entries: dict[str, dict], times: dict[str, float]) -> list[Fill]:
    """Unknown photos whose species can be taken from their neighbors.

    Only photos the model identified itself count as neighbors, never photos
    that were filled in this way before.
    """
    order = sorted((n for n in entries if n in times), key=lambda n: (times[n], n))
    fills = []
    before = None
    unknown: list[str] = []
    for name in order:
        entry = entries[name]
        if entry.get("burst"):
            continue
        if not entry["keyword"]:
            unknown.append(name)
            continue
        if before and entries[before]["keyword"] == entry["keyword"]:
            gap = times[name] - times[before]
            for n in unknown:
                agrees = entries[n]["species"] == entry["species"]
                if gap <= SAME_BURST or (gap <= SAME_SCENE and agrees):
                    fills.append(Fill(n, entry["keyword"], before, name))
        before, unknown = name, []
    return fills
