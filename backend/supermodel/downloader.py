"""The download worker: one thread, one file at a time, in model-list order.

For each pending artifact it resolves the file list (hub.py), then downloads each file over
HTTPS from the Hub's resolve URL pinned to the exact commit:
  - resumes from <file>.part using an HTTP Range request,
  - throttles to settings.speed_limit_mbs (read live, so changes apply mid-file),
  - verifies size and, for LFS files, the SHA-256 the Hub publishes,
  - renames into place only after verification.
Pausing, editing or deleting a model interrupts the current file; its .part is kept (or
removed with the model) and the download resumes later.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

import httpx

from . import store as st
from .hub import HUB, Hub, Unavailable

log = logging.getLogger("supermodel.downloader")
CHUNK = 1 << 20  # 1 MiB
RETRIES = 5


class Interrupted(Exception):
    pass


class Throttle:
    """Token bucket; rate in bytes/second, 0 = unlimited. Allows up to 1 s of burst."""

    def __init__(self):
        self.allowance = 0.0
        self.last = time.monotonic()

    def consume(self, n: int, rate: float) -> None:
        now = time.monotonic()
        if rate <= 0:
            self.allowance, self.last = 0.0, now
            return
        self.allowance = min(rate, self.allowance + (now - self.last) * rate) - n
        self.last = now
        if self.allowance < 0:
            time.sleep(-self.allowance / rate)


def model_dir(root: Path, repo: str) -> Path:
    return root / repo


def artifact_dir(root: Path, repo: str, name: str) -> Path:
    return model_dir(root, repo) / name


class Worker(threading.Thread):
    def __init__(self, store: st.Store, root: str | Path, hub: Hub | None = None):
        super().__init__(daemon=True, name="downloader")
        self.store = store
        self.root = Path(root)
        self.hub = hub or Hub(token_fn=lambda: self.store.settings.get("hf_token", ""))
        self.client = httpx.Client(timeout=httpx.Timeout(60, read=120), follow_redirects=True)
        self.throttle = Throttle()
        self.active: dict | None = None   # {repo, artifact, file, file_bytes, file_done, speed}
        self.interrupt = threading.Event()
        self.idle = threading.Event()
        self.stopping = False

    # -- queue -------------------------------------------------------------------------
    def next_job(self):
        with self.store.lock:
            if self.store.settings["paused"]:
                return None
            for m in self.store.state["models"]:
                planned = {n.lower() for n in st.planned_artifacts(m, self.store.settings)}
                for name, a in m["artifacts"].items():
                    if name.lower() in planned and a["status"] == st.PENDING:
                        return m["repo"], name
        return None

    def run(self):
        while not self.stopping:
            job = self.next_job()
            if job is None:
                self.idle.set()
                with self.store.lock:
                    self.store.changed.wait(timeout=30)
                continue
            self.idle.clear()
            self.interrupt.clear()
            try:
                self.process(*job)
            except Exception:  # never let the worker die
                log.exception("unexpected error processing %s", job)
            finally:
                self.active = None

    def request_interrupt(self, repo: str | None = None, timeout: float = 15) -> None:
        """Stop the current job (if it's for `repo`, or any job when repo is None) and wait
        until the worker has let go of it, so its files can safely be deleted."""
        cur = self.active
        if cur is None or (repo is not None and cur["repo"].lower() != repo.lower()):
            return
        self.interrupt.set()
        self.store.notify()
        deadline = time.monotonic() + timeout
        while self.active is cur and time.monotonic() < deadline:
            time.sleep(0.05)

    # -- one artifact -------------------------------------------------------------------
    def _set(self, repo, name, **fields):
        with self.store.lock:
            m = self.store.model(repo)
            if not m or name not in m["artifacts"]:
                raise Interrupted("model removed")
            m["artifacts"][name].update(fields, updated=st.now())
            self.store.save()
            return m["artifacts"][name]

    def process(self, repo: str, name: str) -> None:
        self.active = {"repo": repo, "artifact": name, "file": None, "file_bytes": 0,
                       "file_done": 0, "speed": 0.0}
        with self.store.lock:
            m = self.store.model(repo)
            a = m["artifacts"][name]
            resolved = a["commit"] is not None
            publishers = list(self.store.settings["quant_publishers"])
            override = m.get("quant_repo")
        try:
            if not resolved:
                self._set(repo, name, status=st.RESOLVING, error=None)
                r = (self.hub.resolve_full(repo) if name == "full"
                     else self.hub.resolve_quant(repo, name, publishers, override))
                files = [dict(f, done=False) for f in r.files]
                a = self._set(repo, name, source=r.source, commit=r.commit, files=files,
                              bytes=r.bytes, done_bytes=0)
            need = sum(f["size"] for f in a["files"] if not f["done"])
            self.root.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(self.root).free
            if need > free * 0.95:
                raise RuntimeError(f"not enough space: needs {need / 1e9:.0f} GB, {free / 1e9:.0f} GB free")
            self._set(repo, name, status=st.DOWNLOADING, error=None)
            dest = artifact_dir(self.root, repo, name)
            for i, f in enumerate(a["files"]):
                if f["done"]:
                    continue
                self._download_with_retries(repo, name, a["source"], a["commit"], f, dest)
                with self.store.lock:
                    cur = self.store.model(repo)
                    if not cur or name not in cur["artifacts"]:
                        raise Interrupted("model removed")
                    art = cur["artifacts"][name]
                    art["files"][i]["done"] = True
                    art["done_bytes"] = sum(x["size"] for x in art["files"] if x["done"])
                    self.store.save()
            art = self._set(repo, name, status=st.DONE, error=None)
            self._write_manifest(repo)
            log.info("done: %s %s (%s)", repo, name, art["source"])
        except Interrupted:
            with self.store.lock:
                m = self.store.model(repo)
                if m and name in m["artifacts"] and m["artifacts"][name]["status"] in (st.RESOLVING, st.DOWNLOADING):
                    m["artifacts"][name]["status"] = st.PENDING
                    self.store.save()
        except Unavailable as e:
            self._safe_set(repo, name, status=st.UNAVAILABLE, error=str(e))
        except Exception as e:
            log.warning("failed: %s %s: %s", repo, name, e)
            self._safe_set(repo, name, status=st.FAILED, error=f"{type(e).__name__}: {e}")

    def _safe_set(self, repo, name, **fields):
        try:
            self._set(repo, name, **fields)
        except Interrupted:
            pass

    # -- one file -----------------------------------------------------------------------
    def _download_with_retries(self, repo, name, source, commit, f, dest: Path):
        for attempt in range(1, RETRIES + 1):
            try:
                return self._download(repo, name, source, commit, f, dest)
            except Interrupted:
                raise
            except (httpx.HTTPError, OSError, ValueError) as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403, 404):
                    raise
                if attempt == RETRIES:
                    raise
                wait = min(300, 10 * 2 ** (attempt - 1))
                log.warning("%s: %s (attempt %d/%d, retrying in %ds)", f["path"], e, attempt, RETRIES, wait)
                if self.interrupt.wait(wait):
                    raise Interrupted()

    def _download(self, repo, name, source, commit, f, dest: Path):
        final = dest / f["path"]
        part = final.with_name(final.name + ".part")
        final.parent.mkdir(parents=True, exist_ok=True)
        size, want_sha = f["size"], f.get("sha256")
        self.active.update(file=f["path"], file_bytes=size, file_done=0)

        if final.exists() and final.stat().st_size == size:
            return  # already downloaded and verified (files are only renamed in after checks)

        h = hashlib.sha256() if want_sha else None
        have = part.stat().st_size if part.exists() else 0
        if have > size:
            part.unlink()
            have = 0
        if h and have:
            with open(part, "rb") as p:  # re-hash what we already have
                while chunk := p.read(CHUNK):
                    h.update(chunk)

        if have < size:
            tok = self.store.settings.get("hf_token", "")
            headers = {"Authorization": f"Bearer {tok}"} if tok else {}
            if have:
                headers["Range"] = f"bytes={have}-"
            url = f"{HUB}/{source}/resolve/{commit}/{f['path']}"
            with self.client.stream("GET", url, headers=headers) as r:
                if r.status_code == 416 and have == size:
                    pass
                else:
                    r.raise_for_status()
                    if have and r.status_code != 206:  # server ignored the range: start over
                        have, h = 0, (hashlib.sha256() if want_sha else None)
                    mode = "ab" if have else "wb"
                    window_t, window_b = time.monotonic(), 0
                    with open(part, mode) as out:
                        for chunk in r.iter_bytes(CHUNK):
                            if self.interrupt.is_set() or self.store.settings["paused"]:
                                raise Interrupted()
                            out.write(chunk)
                            if h:
                                h.update(chunk)
                            have += len(chunk)
                            window_b += len(chunk)
                            self.active["file_done"] = have
                            self.throttle.consume(len(chunk), float(self.store.settings["speed_limit_mbs"]) * 1e6)
                            t = time.monotonic()
                            if t - window_t >= 1:
                                rate = window_b / (t - window_t)
                                self.active["speed"] = rate if not self.active["speed"] else 0.7 * self.active["speed"] + 0.3 * rate
                                window_t, window_b = t, 0
                                with self.store.lock:  # live progress for the UI (saved at file end)
                                    m = self.store.model(repo)
                                    if m and name in m["artifacts"]:
                                        art = m["artifacts"][name]
                                        art["done_bytes"] = sum(x["size"] for x in art["files"] if x["done"]) + have
        actual = part.stat().st_size
        if actual != size:
            raise ValueError(f"size mismatch for {f['path']}: got {actual}, expected {size}")
        if h and h.hexdigest() != want_sha:
            part.unlink()
            raise ValueError(f"checksum mismatch for {f['path']}")
        os.replace(part, final)

    # -- archive manifest ---------------------------------------------------------------
    def _write_manifest(self, repo: str) -> None:
        """Write <org>/<repo>/supermodel.json describing every completed artifact, so the
        archive is self-describing without this app."""
        with self.store.lock:
            m = self.store.model(repo)
            if not m:
                return
            doc = {"repo": m["repo"], "artifacts": {
                n: {"source": a["source"], "commit": a["commit"], "bytes": a["bytes"],
                    "completed": a["updated"],
                    "files": [{k: f[k] for k in ("path", "size", "sha256")} for f in a["files"]]}
                for n, a in m["artifacts"].items() if a["status"] == st.DONE}}
        d = model_dir(self.root, repo)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / ".supermodel.json.tmp"
        tmp.write_text(json.dumps(doc, indent=1))
        os.replace(tmp, d / "supermodel.json")
