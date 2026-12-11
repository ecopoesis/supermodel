"""Persistent state: settings and the model list, kept in one JSON file under DATA_DIR.

Every read and write goes through Store's lock. Saves are atomic (write a temp file, then
rename) and the file is mode 600 because it holds the Hugging Face token.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import threading
from pathlib import Path

DEFAULT_SETTINGS = {
    "hf_token": "",
    "default_quants": ["Q8_0"],
    "speed_limit_mbs": 0.0,  # MB/s (10^6 bytes); 0 = unlimited
    # Publishers whose quantized repos are trusted, in order of preference. The base
    # model's own org is always tried first.
    "quant_publishers": ["unsloth", "ggml-org", "bartowski", "lmstudio-community"],
    "paused": False,
}

# Artifact statuses.
PENDING, RESOLVING, DOWNLOADING, DONE, FAILED, UNAVAILABLE = (
    "pending", "resolving", "downloading", "done", "failed", "unavailable")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def new_artifact(name: str) -> dict:
    return {"name": name, "status": PENDING, "source": None, "commit": None, "files": [],
            "bytes": 0, "done_bytes": 0, "error": None, "updated": now()}


def planned_artifacts(model: dict, settings: dict) -> list[str]:
    """Artifact names a model should have: "full" plus its quants (or the default quants)."""
    names = ["full"] if model.get("include_full", True) else []
    quants = model.get("quants")
    names += quants if quants is not None else settings["default_quants"]
    seen, out = set(), []
    for n in names:
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


class Store:
    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / "state.json"
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)  # notified when work may be available
        if self.path.exists():
            self.state = json.loads(self.path.read_text())
        else:
            self.state = {"settings": {}, "models": []}
        self.state["settings"] = {**DEFAULT_SETTINGS, **self.state.get("settings", {})}
        # Anything interrupted by a restart goes back in the queue.
        for m in self.state["models"]:
            for a in m["artifacts"].values():
                if a["status"] in (RESOLVING, DOWNLOADING):
                    a["status"] = PENDING
        self.reconcile()
        self.save()

    # -- persistence ---------------------------------------------------------------------
    def save(self) -> None:
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self.state, f, indent=1)
            os.replace(tmp, self.path)

    def notify(self) -> None:
        with self.lock:
            self.changed.notify_all()

    # -- helpers ------------------------------------------------------------------------
    @property
    def settings(self) -> dict:
        return self.state["settings"]

    def model(self, repo: str) -> dict | None:
        return next((m for m in self.state["models"] if m["repo"].lower() == repo.lower()), None)

    def reconcile(self) -> None:
        """Make sure every model has an artifact entry for each planned artifact.

        Artifacts no longer planned are kept (their files may be on disk) and shown as
        "not in plan" by the UI, which offers to delete their files.
        """
        with self.lock:
            for m in self.state["models"]:
                for name in planned_artifacts(m, self.settings):
                    if not any(k.lower() == name.lower() for k in m["artifacts"]):
                        m["artifacts"][name] = new_artifact(name)

    def snapshot(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.state)
