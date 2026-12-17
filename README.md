# species-tagger

Identifies the animal species in each CR3 and JPEG in a folder and writes it as
a keyword that Lightroom can search. It runs [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2)
on your own computer. Run it before importing the photos into Lightroom.

## Install

Needs macOS, [uv](https://docs.astral.sh/uv/), exiftool, and about 5 GB of disk.

```
brew install exiftool
uv tool install --python 3.12 --editable .
species-tagger setup
```

Setup downloads the model (about 4 GB, once) and checks it on a sample photo.

## Use

```
species-tagger /path/to/folder --dry-run   # print guesses and scores, write nothing
species-tagger /path/to/folder             # write keywords
```

| Option | What it does | Default |
| --- | --- | --- |
| `--dry-run` | Print the top 3 guesses for every photo, write nothing | Off |
| `--min-score N` | Below this score (0 to 1) a photo is unknown | 0.8 |
| `--region NAME` | Only guess animals found in this region: `california` or `none` | `california` |
| `--device NAME` | Force `cuda`, `mps` or `cpu` | Auto-detect |
| `--force` | Redo photos that are already done | Off |
| `--no-bursts` | Do not name unknown photos from the photos around them | Off |

Then import the photos into Lightroom, leaving the `.xmp` files next to them,
and search `keyword: great blue heron`.

## What it writes

- **CR3:** the keyword goes in a sidecar, `IMG_1234.xmp`. An existing sidecar is
  added to, not replaced. The CR3 is never modified.
- **JPEG:** the keyword is embedded in the file.
- **`species-tagger-manifest.jsonl`:** the result for each photo, in the same
  folder. Photos listed there are skipped next time. `--force` also takes back a
  keyword the tool added earlier if the answer has changed.

Subfolders are not searched. A photo whose best guess is a plant or fungus counts
as unknown.

## Bursts

After classifying, an unknown photo can take its species from the nearest
identified photos before and after it, if those two agree and were taken:

- within 1 second of each other, or
- within 60 seconds of each other, and the photo's own best guess is that species.

These photos have a `burst` field in the manifest naming the two photos used.

## Region

By default only animals recorded in California can be guessed. Use `--region none`
for photos taken elsewhere. The list is every animal species with a research-grade,
wild observation in California on [iNaturalist](https://www.inaturalist.org), and
its common names are the ones used as keywords. To refresh it, run
`python3 tools/fetch_region.py 14 species_tagger/data/california.csv`.

BioCLIP and iNaturalist sometimes use different names for a species.
`species_tagger/region.py` matches them up. Dogs and wolves share one label in
BioCLIP, and it is written as "Domestic Dog".

## Tests

```
uv venv --python 3.12 && uv pip install -e .
.venv/bin/python -m unittest discover tests
```
