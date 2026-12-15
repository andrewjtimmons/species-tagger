"""`species-tagger setup`: check the machine and prove the model works."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from importlib import metadata, resources
from pathlib import Path

from . import model

STATE_FILE = Path.home() / ".config" / "species-tagger" / "setup.json"
SAMPLE_SPECIES = "Elanus leucurus"  # White-tailed Kite
MIN_PYTHON = (3, 10)


def exiftool_missing() -> bool:
    if shutil.which("exiftool"):
        return False
    print("exiftool is not installed. On macOS run: brew install exiftool")
    return True


def setup_has_passed() -> bool:
    """True if setup passed with the pybioclip version installed now."""
    try:
        state = json.loads(STATE_FILE.read_text())
        return state["pybioclip"] == metadata.version("pybioclip")
    except (OSError, ValueError, KeyError, TypeError, metadata.PackageNotFoundError):
        return False


def run_setup() -> int:
    # A failed setup must not leave an old pass behind.
    STATE_FILE.unlink(missing_ok=True)

    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < MIN_PYTHON:
        print(f"Python {version} is too old. Python 3.10 or newer is needed.")
        return 1
    print(f"ok  Python {version}")

    try:
        bioclip_version = metadata.version("pybioclip")
        device = model.pick_device()
        name = model.model_name()
    except (ImportError, metadata.PackageNotFoundError) as err:
        print(f"A dependency is missing ({err}). Reinstall species-tagger, see README.md.")
        return 1
    print(f"ok  pybioclip {bioclip_version}")

    if exiftool_missing():
        return 1
    print("ok  exiftool")
    print(f"ok  device: {device}")

    print("..  loading BioCLIP 2 (the first time downloads about 4 GB)")
    classifier = model.Classifier(device, offline=False)
    print(f"ok  model: {name}")

    from PIL import Image

    sample = resources.files("species_tagger") / "data" / "sample.jpg"
    with sample.open("rb") as f, Image.open(f) as image:
        best = classifier.classify(image.convert("RGB"))[0]
    if best.species != SAMPLE_SPECIES:
        print(f"FAILED  self-test: expected {SAMPLE_SPECIES}, got {best.species}")
        return 1
    print(f"ok  self-test: {best.keyword} ({best.score:.2f})")

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state = {
        "pybioclip": bioclip_version,
        "model": name,
        "device": device,
        "passed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")
    print("\nSetup passed. Now run: species-tagger /path/to/folder --dry-run")
    return 0
