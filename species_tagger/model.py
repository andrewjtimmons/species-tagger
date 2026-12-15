"""BioCLIP 2, through pybioclip. Heavy imports happen only when it is used."""

from __future__ import annotations

import os
from dataclasses import dataclass

ANIMAL_KINGDOMS = {"Animalia", "Metazoa"}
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
    def __init__(self, device: str, offline: bool = True) -> None:
        if offline:
            # Setup already downloaded everything. This stops Hugging Face from
            # checking for updates, so a run needs no network. It must be set
            # before huggingface_hub is first imported.
            os.environ["HF_HUB_OFFLINE"] = "1"
        from bioclip import Rank, TreeOfLifeClassifier

        self._rank = Rank.SPECIES
        self._model = TreeOfLifeClassifier(device=device)

    def classify(self, image, k: int = 3) -> list[Guess]:
        """The k best guesses, highest score first."""
        rows = self._model.predict(
            [image], self._rank, k=k, callback=lambda done, total: None
        )
        return [
            Guess(r["species"], r["common_name"], r["kingdom"], r["score"]) for r in rows
        ]
