"""Hugging Face Hub lookups: what files make up an artifact, and where a quant comes from.

Uses the Hub's REST API directly (stable, and the same calls the `hf` CLI makes).

Artifacts:
  full   the model repo itself, minus duplicate weight formats when safetensors exist.
  <QUANT>
    GGUF quant types (Q8_0, Q4_K_M, UD-Q4_K_XL, BF16, MXFP4, ...): the matching .gguf files
      from a quantized repo derived from the model, published by the model's own org or a
      trusted publisher.
    Anything else (FP8, AWQ, GPTQ-Int8, MLX-8bit, ...): a whole derived repo whose name ends
      in -<QUANT>, e.g. Qwen/Qwen4-35B-A3B-FP8.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

import httpx

HUB = "https://huggingface.co"

# When a repo has safetensors, skip the same weights in older or duplicate formats.
DUPLICATE_FORMATS = ["*.bin", "*.pt", "*.pth", "*.ckpt", "*.h5", "*.msgpack", "*.onnx",
                     "*.onnx_data", "original/*", "onnx/*", "openvino/*", "*.gguf"]
# Small files fetched alongside GGUF quants: model card, license, chat template.
GGUF_EXTRAS = ["README.md", "LICENSE*", "*.jinja", "params", "*.json"]

GGUF_QUANT = re.compile(r"^(UD-)?(I?Q\d(_[A-Z0-9]+)*|BF16|F16|F32|MXFP4(_MOE)?|TQ\d_\d)$", re.I)


class Unavailable(Exception):
    """No source for this artifact exists (as opposed to a transient error)."""


@dataclass
class Resolved:
    source: str
    commit: str
    files: list[dict] = field(default_factory=list)  # {path, size, sha256}

    @property
    def bytes(self) -> int:
        return sum(f["size"] for f in self.files)


def is_gguf_quant(name: str) -> bool:
    return bool(GGUF_QUANT.match(name))


def quant_in_path(quant: str, path: str) -> bool:
    """True if the quant name appears in a file path as a whole token: Q8_0 matches
    "Model-Q8_0-00001-of-00003.gguf" and "Q8_0/Model.gguf", but not "Model-Q8_0_L.gguf"
    (a different quant), "IQ8_0" or "UD-Q8_K_XL". The token must end at '.', '-', '/' or the
    end of the path."""
    return re.search(rf"(^|[^A-Za-z0-9]){re.escape(quant)}(?=[.\-/]|$)", path, re.I) is not None


def parse_repo(text: str) -> str:
    """Accept 'org/repo' or a huggingface.co URL; return 'org/repo'."""
    t = text.strip()
    m = re.match(r"^(?:https?://)?(?:www\.)?(?:hf\.co|huggingface\.co)/(.+)$", t)
    if m:
        t = m.group(1)
    parts = [p for p in t.split("/") if p]
    if len(parts) < 2 or parts[0] in ("datasets", "spaces"):
        raise ValueError(f"not a model repo: {text!r}")
    repo = f"{parts[0]}/{parts[1]}"
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError(f"not a model repo: {text!r}")
    return repo


class Hub:
    def __init__(self, token_fn=lambda: "", client: httpx.Client | None = None):
        self.token_fn = token_fn
        self.client = client or httpx.Client(timeout=60, follow_redirects=True)

    def _headers(self) -> dict:
        tok = self.token_fn()
        return {"Authorization": f"Bearer {tok}"} if tok else {}

    def _get(self, path: str, **params):
        r = self.client.get(HUB + path, params=params, headers=self._headers())
        if r.status_code in (401, 404):
            raise Unavailable(f"{path} not found (or gated/private: HTTP {r.status_code})")
        r.raise_for_status()
        return r.json()

    def model_info(self, repo: str, revision: str = "main") -> dict:
        return self._get(f"/api/models/{repo}/revision/{revision}", blobs="true")

    def exists(self, repo: str) -> bool:
        try:
            self._get(f"/api/models/{repo}")
            return True
        except Unavailable:
            return False

    def derived_quants(self, repo: str) -> list[dict]:
        """Quantized repos that declare `repo` as their base model, most downloaded first."""
        return self._get("/api/models", filter=f"base_model:quantized:{repo}",
                         sort="downloads", direction="-1", limit="200")

    @staticmethod
    def _files(info: dict) -> list[dict]:
        out = []
        for s in info.get("siblings", []):
            lfs = s.get("lfs") or {}
            out.append({"path": s["rfilename"], "size": s.get("size") or lfs.get("size") or 0,
                        "sha256": lfs.get("sha256")})
        return out

    # -- artifact resolution ---------------------------------------------------------------
    def resolve_full(self, repo: str) -> Resolved:
        info = self.model_info(repo)
        files = self._files(info)
        if any(f["path"].endswith(".safetensors") for f in files):
            files = [f for f in files if not any(fnmatch.fnmatch(f["path"], p) for p in DUPLICATE_FORMATS)]
        return Resolved(source=repo, commit=info["sha"], files=files)

    def _candidates(self, repo: str, publishers: list[str], override: str | None,
                    accept=lambda rid: True) -> list[str]:
        if override:
            return [override]
        org = repo.split("/")[0]
        order = [org] + [p for p in publishers if p.lower() != org.lower()]
        rank = {p.lower(): i for i, p in enumerate(order)}
        derived = [d["id"] for d in self.derived_quants(repo)
                   if d["id"].split("/")[0].lower() in rank and accept(d["id"])]
        # Stable sort: publisher preference first, Hub's download ranking within a publisher.
        return sorted(derived, key=lambda rid: rank[rid.split("/")[0].lower()])

    def resolve_quant(self, repo: str, quant: str, publishers: list[str],
                      override: str | None = None) -> Resolved:
        tried = []
        if is_gguf_quant(quant):
            for cand in self._candidates(repo, publishers, override,
                                         accept=lambda rid: "gguf" in rid.lower()):
                tried.append(cand)
                info = self.model_info(cand)
                files = self._files(info)
                quant_files = [f for f in files if f["path"].lower().endswith(".gguf")
                               and quant_in_path(quant, f["path"])]
                if quant_files:
                    extras = [f for f in files if not f["path"].lower().endswith(".gguf")
                              and any(fnmatch.fnmatch(f["path"], p) for p in GGUF_EXTRAS)]
                    return Resolved(source=cand, commit=info["sha"], files=quant_files + extras)
        else:
            suffix = f"-{quant}".lower()
            name = repo.split("/")[1]
            official = f"{repo.split('/')[0]}/{name}-{quant}"
            cands = [override] if override else (
                ([official] if self.exists(official) else []) +
                [c for c in self._candidates(repo, publishers, None,
                                             accept=lambda rid: rid.lower().endswith(suffix))
                 if c.lower() != official.lower()])
            for cand in cands:
                tried.append(cand)
                r = self.resolve_full(cand)
                if r.files:
                    return r
        where = ", ".join(tried) if tried else "no matching repos from " + ", ".join(
            [repo.split("/")[0]] + publishers)
        raise Unavailable(f"no {quant} found ({where})")
