# Supermodel

A small download manager for archiving AI models from Hugging Face to local disk, so you
keep copies of open-weight models even if they later become hard to get.

- **A list of models**, each archived as its original full-precision weights plus a set of
  quantized versions: a default list (e.g. `Q8_0`) that each model can override.
- **One download at a time**, in list order, with an optional **speed limit** that applies
  live, even mid-file.
- **Resumable and verified:** downloads resume from where they stopped (pause, restart,
  network drop), and each file is checked against the size and SHA-256 that Hugging Face
  publishes before it's moved into place.
- **Self-describing archive:** each model gets a `supermodel.json` recording exactly which
  repo, commit and files every version came from, so the archive makes sense without the app.
- **Delete** a model and its files leave the disk.
- Dark and light themes (follows the system, or pick one).
- The Hugging Face CLI (`hf`) is included in the image for anything the UI doesn't do.

## Layout on disk

```
/models/<org>/<repo>/
  full/            the original repo (duplicate weight formats skipped when safetensors exist)
  Q8_0/            one folder per quant
  supermodel.json  sources, commits, files and checksums
```

## Where quants come from

- **GGUF types** (`Q8_0`, `Q4_K_M`, `UD-Q4_K_XL`, `BF16`, `MXFP4`, …): the matching `.gguf`
  files from a GGUF repo that declares the model as its base, published by the model's own
  org or one of the **trusted publishers** (default: unsloth, ggml-org, bartowski,
  lmstudio-community, in that order). Other uploaders are ignored, so you don't end up with
  someone's fine-tune by accident.
- **Other names** (`FP8`, `AWQ`, `GPTQ-Int8`, `MLX-8bit`, …): a whole repo named
  `<model>-<NAME>`, preferring the model's own org (e.g. `Qwen/Qwen4-35B-A3B-FP8`).
- Each model can name an explicit quant source repo instead.

If nothing suitable exists, that version is marked *unavailable* (with what was searched);
**Retry** searches again later.

## Running

```yaml
services:
  supermodel:
    image: ghcr.io/ecopoesis/supermodel:latest
    user: "1000:1000"
    ports: ["8000:8000"]
    volumes:
      - ./data:/data      # settings, model list, HF token (mode 600)
      - ./models:/models  # the archive
```

| Variable | Default | |
|---|---|---|
| `SUPERMODEL_DATA` | `/data` | state directory |
| `SUPERMODEL_MODELS` | `/models` | archive root |
| `SUPERMODEL_PASSWORD` | unset | if set, HTTP Basic auth with this password (any username) |

There's no authentication unless `SUPERMODEL_PASSWORD` is set; it's meant for a home network
or behind a proxy. The Hugging Face token is write-only in the UI.

## Development

```sh
# backend (Python 3.13)
cd backend && pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
SUPERMODEL_DATA=../data SUPERMODEL_MODELS=../models uvicorn supermodel.main:app --reload

# UI (Svelte 5 + Vite), proxies /api to :8000
cd web && npm install && npm run dev
```

Pushes to `main` publish `ghcr.io/ecopoesis/supermodel:main`; tags `vX.Y.Z` publish
`:X.Y.Z` and `:latest`.
