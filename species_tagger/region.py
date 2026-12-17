"""Limiting the model's animal guesses to the species found in a region.

BioCLIP's labels and iNaturalist's species list do not always use the same
scientific name, because species get renamed and split. Each label is matched
to a species in the region by, in order: the ALIASES table, the scientific
name, then the common name.

Labels that are not animals are kept, so a photo of a plant still comes out as
a plant instead of being forced into the nearest animal.
"""

from __future__ import annotations

import csv
from importlib import resources

ANIMAL_KINGDOMS = {"Animalia", "Metazoa"}
REGIONS = ("california",)

# BioCLIP label -> keyword, where neither name matches the region's list.
# Mostly North American species since split from the one BioCLIP knows.
ALIASES = {
    "Accipiter gentilis": "American Goshawk",
    "Aeorestes cinereus": "Northern Hoary Bat",
    "Arizona elegans": "Glossy Snake",
    "Canis lupus": "Domestic Dog",  # BioCLIP has one label for dogs and wolves
    "Cervus elaphus": "Elk",
    "Charadrius mongolus": "Siberian Sand-Plover",
    "Circus cyaneus": "Northern Harrier",
    "Cistothorus palustris": "Marsh Wren",
    "Glaucomys sabrinus": "Flying Squirrel",
    "Homo sapiens": "Human",
    "Masticophis flagellum": "Coachwhip",
    "Mustela erminea": "Ermine",
    "Peromyscus maniculatus": "Deer Mouse",
    "Sula leucogaster": "Brown Booby",
    "Tamias ochrogenys": "Yellow-cheeked Chipmunk",
    "Vireo gilvus": "Warbling Vireo",
}


def load_species(region: str, min_sightings: int = 0) -> list[dict]:
    """The region's species that have been seen there at least min_sightings times."""
    path = resources.files("species_tagger") / "data" / f"{region}.csv"
    with path.open(encoding="utf-8", newline="") as f:
        return [
            row for row in csv.DictReader(f) if int(row["observations"]) >= min_sightings
        ]


def _plain(name: str) -> str:
    return name.lower().replace("-", " ").replace("’", "'")


def group_labels(labels: list, species: list[dict]) -> tuple[list[int], list[tuple]]:
    """Assign each BioCLIP label to a species in the region.

    Returns a group number for each label, -1 for animals not in the region,
    and the (scientific name, common name, kingdom) of each group. Two labels
    for the same species share a group, so their scores can be added up.
    """
    by_name = {row["species"]: row for row in species}
    by_common_name = {
        (_plain(row["common_name"]), row["group"]): row
        for row in species
        if row["common_name"]
    }
    groups: list[tuple] = []
    numbers: dict = {}
    assigned = []
    for (kingdom, _, class_, *_, genus, epithet), common in labels:
        name = f"{genus} {epithet}"
        if kingdom not in ANIMAL_KINGDOMS:
            key, details = name, (name, common, kingdom)
        elif name in ALIASES:
            key = details = (name, ALIASES[name], kingdom)
        else:
            row = by_name.get(name)
            if row is None and common:
                row = by_common_name.get((_plain(common), class_))
            if row is None:
                assigned.append(-1)
                continue
            key = details = (row["species"], row["common_name"] or common, kingdom)
        if key not in numbers:
            numbers[key] = len(groups)
            groups.append(details)
        assigned.append(numbers[key])
    return assigned, groups
