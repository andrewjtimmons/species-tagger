#!/usr/bin/env python3
"""Download a region's animal species list from iNaturalist.

Lists every animal species with a research-grade, wild observation in the place.
California is place 14. Run from the repo root:

  python3 tools/fetch_region.py 14 species_tagger/data/california.csv
"""

import csv
import json
import sys
import time
import urllib.parse
import urllib.request

API = "https://api.inaturalist.org/v1/observations/species_counts"
ANIMALS, INSECTS, MOTHS_AND_BUTTERFLIES = 1, 47158, 47157
# The API stops at 10,000 results per query, so the animals are split up.
QUERIES = [
    {"taxon_id": ANIMALS, "without_taxon_id": INSECTS},
    {"taxon_id": INSECTS, "without_taxon_id": MOTHS_AND_BUTTERFLIES},
    {"taxon_id": MOTHS_AND_BUTTERFLIES},
]


def fetch(params: dict) -> dict:
    request = urllib.request.Request(
        f"{API}?{urllib.parse.urlencode(params)}",
        headers={"User-Agent": "species-list-fetcher"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def main() -> None:
    place, out = sys.argv[1:]
    species = {}
    for query in QUERIES:
        page, seen = 1, 0
        while True:
            data = fetch({
                "place_id": place, "quality_grade": "research", "captive": "false",
                "hrank": "species", "per_page": 500, "page": page, **query,
            })
            if data["total_results"] > 10_000:
                sys.exit(f"Too many results for one query, split it further: {query}")
            for row in data["results"]:
                taxon = row["taxon"]
                if taxon["rank"] != "species":
                    continue  # hybrids
                species[taxon["name"]] = (
                    taxon.get("preferred_common_name") or "",
                    taxon.get("iconic_taxon_name") or "",
                    row["count"],
                )
            seen += len(data["results"])
            if not data["results"] or seen >= data["total_results"]:
                break
            page += 1
            time.sleep(1)  # iNaturalist asks for about one request a second
        print(f"{query}: {seen}")
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["species", "common_name", "group", "observations"])
        for name, details in sorted(species.items()):
            writer.writerow([name, *details])
    print(f"{len(species)} species written to {out}")


if __name__ == "__main__":
    main()
