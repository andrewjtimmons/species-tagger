"""BioCLIP 2, through pybioclip. Heavy imports happen only when it is used."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .region import ANIMAL_KINGDOMS, group_labels, load_species

DEVICES = ("cuda", "mps", "cpu")
SMALL_WORDS = {"of", "the", "and", "in", "de", "du", "la"}


@dataclass(frozen=True)
class Guess:
    species: str  # scientific name
    common_name: str
    kingdom: str
    score: float

    @property
    def keyword(self) -> str:
        """The common name, or the scientific name if the model has none."""
        return title_case(self.common_name) if self.common_name else self.species

    @property
    def is_animal(self) -> bool:
        return self.kingdom in ANIMAL_KINGDOMS


def title_case(name: str) -> str:
    """"Great blue heron" -> "Great Blue Heron". The model's labels mix both."""
    words = name.split()
    return " ".join(
        w if i and w in SMALL_WORDS else w[:1].upper() + w[1:]
        for i, w in enumerate(words)
    )


def model_name() -> str:
    from bioclip._constants import BIOCLIP_MODEL_STR

    return BIOCLIP_MODEL_STR


def pick_device(requested: str | None = None) -> str:
    import torch

    available = {
        "cuda": torch.cuda.is_available(),
        "mps": torch.backends.mps.is_available(),
        "cpu": True,
    }
    if requested:
        if not available[requested]:
            raise ValueError(f"device '{requested}' is not available on this computer")
        return requested
    return next(d for d in DEVICES if available[d])


class Classifier:
    def __init__(
        self,
        device: str,
        offline: bool = True,
        region: str | None = None,
        min_sightings: int = 0,
    ) -> None:
        if offline:
            # Setup already downloaded everything. This stops Hugging Face from
            # checking for updates, so a run needs no network. It must be set
            # before huggingface_hub is first imported.
            os.environ["HF_HUB_OFFLINE"] = "1"
        from bioclip import Rank, TreeOfLifeClassifier

        self._rank = Rank.SPECIES
        self._model = TreeOfLifeClassifier(device=device)
        self._groups = None
        if region:
            self._limit_to(region, min_sightings)

    def _limit_to(self, region: str, min_sightings: int) -> None:
        import torch

        assigned, self._groups = group_labels(
            self._model.get_current_txt_names(), load_species(region, min_sightings)
        )
        assigned = torch.tensor(assigned)
        self._kept = torch.nonzero(assigned >= 0).squeeze(1)
        self._group_of_kept = assigned[self._kept]

    def classify(self, image, k: int = 3) -> list[Guess]:
        """The k best guesses, highest score first."""
        if self._groups is not None:
            return self._classify_in_region(image, k)
        rows = self._model.predict(
            [image], self._rank, k=k, callback=lambda done, total: None
        )
        return [
            Guess(r["species"], r["common_name"], r["kingdom"], r["score"]) for r in rows
        ]

    def _classify_in_region(self, image, k: int) -> list[Guess]:
        import torch

        probs = self._model.create_batched_probabilities_for_images(
            [image],
            self._model.get_txt_embeddings(),
            batch_size=1,
            callback=lambda done, total: None,
        )["0"]
        # Drop the labels outside the region and scale the rest to add up to 1.
        # That equals running the model with only those labels.
        kept = probs[self._kept]
        scores = torch.zeros(len(self._groups)).index_add_(0, self._group_of_kept, kept)
        top = (scores / scores.sum()).topk(k)
        return [
            Guess(*self._groups[i], score)
            for i, score in zip(top.indices.tolist(), top.values.tolist())
        ]
