"""HTTP API and static UI for Supermodel.

Environment:
  SUPERMODEL_DATA     state directory (state.json with settings + model list)   default /data
  SUPERMODEL_MODELS   archive root; models land in <root>/<org>/<repo>/<artifact>/ default /models
  SUPERMODEL_PASSWORD optional; if set, every request needs HTTP Basic auth with this password
  SUPERMODEL_STATIC   built web UI directory                                     default /app/static
"""

from __future__ import annotations

import base64
import contextlib
import hmac
import logging
import os
import shutil
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from . import store as st
from .downloader import Worker, artifact_dir, model_dir
from .hub import Hub, Unavailable, parse_repo

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DATA = Path(os.environ.get("SUPERMODEL_DATA", "/data"))
ROOT = Path(os.environ.get("SUPERMODEL_MODELS", "/models"))
STATIC = Path(os.environ.get("SUPERMODEL_STATIC", "/app/static"))
PASSWORD = os.environ.get("SUPERMODEL_PASSWORD", "")

store = st.Store(DATA)
worker = Worker(store, ROOT)
hub = Hub(token_fn=lambda: store.settings.get("hf_token", ""))


@contextlib.asynccontextmanager
async def lifespan(_app):
    ROOT.mkdir(parents=True, exist_ok=True)
    worker.start()
    yield
    worker.stopping = True
    store.notify()


app = FastAPI(title="Supermodel", version=__version__, lifespan=lifespan)


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if PASSWORD and request.url.path != "/healthz":
        ok = False
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("basic "):
            try:
                _, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
                ok = hmac.compare_digest(pw, PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Supermodel"'})
    return await call_next(request)


# -- read ---------------------------------------------------------------------------------
def _dir_bytes(path: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(dirpath, name)).st_blocks * 512
    return total


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/state")
def state():
    snap = store.snapshot()
    settings = snap["settings"]
    token = settings.pop("hf_token", "")
    settings["token_set"] = bool(token)
    models = []
    for m in snap["models"]:
        planned = [n.lower() for n in st.planned_artifacts(m, snap["settings"])]
        arts = []
        for name, a in m["artifacts"].items():
            arts.append({k: v for k, v in a.items() if k != "files"} | {
                "planned": name.lower() in planned,
                "file_count": len(a["files"]),
                "files_done": sum(1 for f in a["files"] if f["done"]),
                "on_disk": artifact_dir(ROOT, m["repo"], name).exists(),
            })
        arts.sort(key=lambda a: (not a["planned"], a["name"] != "full", a["name"].lower()))
        models.append({k: v for k, v in m.items() if k != "artifacts"} | {"artifacts": arts})
    du = shutil.disk_usage(ROOT)
    active = dict(worker.active) if worker.active else None
    return {"version": __version__, "settings": settings, "models": models, "active": active,
            "idle": worker.active is None,
            "disk": {"free": du.free, "total": du.total}}


@app.get("/api/models/size")
def model_size(repo: str):
    """Actual bytes on disk for one model (walks the directory; can take a moment)."""
    return {"repo": repo, "bytes": _dir_bytes(model_dir(ROOT, repo))}


# -- models ---------------------------------------------------------------------------------
class AddModel(BaseModel):
    repo: str


class UpdateModel(BaseModel):
    repo: str
    include_full: bool | None = None
    quants: list[str] | None = None
    use_default_quants: bool = False   # True: reset quants to the default list
    quant_repo: str | None = None
    clear_quant_repo: bool = False


class RepoRef(BaseModel):
    repo: str


class ArtifactRef(BaseModel):
    repo: str
    artifact: str


def _get_model(repo: str) -> dict:
    m = store.model(repo)
    if not m:
        raise HTTPException(404, f"{repo} is not in the list")
    return m


def _clean_quants(qs: list[str]) -> list[str]:
    out = []
    for q in qs:
        q = q.strip()
        if q and q.lower() != "full" and "/" not in q and ".." not in q:
            out.append(q)
    return out


@app.post("/api/models/add")
def add_model(body: AddModel):
    try:
        repo = parse_repo(body.repo)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        info = hub.model_info(repo)
    except Unavailable:
        raise HTTPException(404, f"{repo} not found on Hugging Face (or it's gated and no token is set)")
    repo = info.get("id", repo)  # canonical capitalisation
    with store.lock:
        if store.model(repo):
            raise HTTPException(409, f"{repo} is already in the list")
        store.state["models"].append({"repo": repo, "added": st.now(), "include_full": True,
                                      "quants": None, "quant_repo": None, "artifacts": {}})
        store.reconcile()
        store.save()
    store.notify()
    return {"repo": repo}


@app.post("/api/models/update")
def update_model(body: UpdateModel):
    with store.lock:
        m = _get_model(body.repo)
        old_plan = st.planned_artifacts(m, store.settings)
        old_quant_repo = m.get("quant_repo")
        if body.include_full is not None:
            m["include_full"] = body.include_full
        if body.use_default_quants:
            m["quants"] = None
        elif body.quants is not None:
            m["quants"] = _clean_quants(body.quants)
        if body.clear_quant_repo:
            m["quant_repo"] = None
        elif body.quant_repo is not None:
            try:
                m["quant_repo"] = parse_repo(body.quant_repo) if body.quant_repo.strip() else None
            except ValueError as e:
                raise HTTPException(400, str(e))
        if m.get("quant_repo") != old_quant_repo:
            # Quant source changed: re-resolve quants that haven't finished.
            for name, a in m["artifacts"].items():
                if name != "full" and a["status"] != st.DONE:
                    m["artifacts"][name] = st.new_artifact(name)
        store.reconcile()
        store.save()
        new_plan = st.planned_artifacts(m, store.settings)
    if old_plan != new_plan or m.get("quant_repo") != old_quant_repo:
        worker.request_interrupt(body.repo)
    store.notify()
    return {"ok": True}


@app.post("/api/models/retry")
def retry_model(body: RepoRef):
    with store.lock:
        m = _get_model(body.repo)
        for name, a in m["artifacts"].items():
            if a["status"] in (st.FAILED, st.UNAVAILABLE):
                # Unavailable: look for a source again. Failed: keep the resolved file list.
                m["artifacts"][name] = st.new_artifact(name) if a["status"] == st.UNAVAILABLE else (
                    a | {"status": st.PENDING, "error": None, "updated": st.now()})
        store.save()
    store.notify()
    return {"ok": True}


@app.post("/api/models/move")
def move_model(body: RepoRef, to: str = "top"):
    """Reorder the queue: to=top or to=bottom."""
    with store.lock:
        m = _get_model(body.repo)
        store.state["models"].remove(m)
        if to == "top":
            store.state["models"].insert(0, m)
        else:
            store.state["models"].append(m)
        store.save()
    worker.request_interrupt()  # let the worker pick the new first item
    store.notify()
    return {"ok": True}


@app.post("/api/models/delete")
def delete_model(body: RepoRef):
    """Remove a model from the list and delete all its files from disk."""
    with store.lock:
        m = _get_model(body.repo)
        store.state["models"].remove(m)
        store.save()
    worker.request_interrupt(m["repo"])
    shutil.rmtree(model_dir(ROOT, m["repo"]), ignore_errors=True)
    with contextlib.suppress(OSError):  # tidy an empty org folder
        model_dir(ROOT, m["repo"]).parent.rmdir()
    store.notify()
    return {"ok": True}


@app.post("/api/models/delete-artifact")
def delete_artifact(body: ArtifactRef):
    """Delete one artifact's files (e.g. a quant no longer in the plan). If it's still
    planned it will be downloaded again."""
    with store.lock:
        m = _get_model(body.repo)
        if body.artifact not in m["artifacts"]:
            raise HTTPException(404, "no such artifact")
        planned = body.artifact.lower() in [n.lower() for n in st.planned_artifacts(m, store.settings)]
    if worker.active and worker.active["repo"].lower() == m["repo"].lower() \
            and worker.active["artifact"] == body.artifact:
        worker.request_interrupt(m["repo"])
    shutil.rmtree(artifact_dir(ROOT, m["repo"], body.artifact), ignore_errors=True)
    with store.lock:
        m = store.model(body.repo)
        if m:
            if planned:
                m["artifacts"][body.artifact] = st.new_artifact(body.artifact)
            else:
                m["artifacts"].pop(body.artifact, None)
            store.save()
    if m:
        worker._write_manifest(m["repo"])
    store.notify()
    return {"ok": True}


# -- settings ---------------------------------------------------------------------------------
class SettingsUpdate(BaseModel):
    hf_token: str | None = None          # "" clears it
    default_quants: list[str] | None = None
    speed_limit_mbs: float | None = None
    quant_publishers: list[str] | None = None


class Pause(BaseModel):
    paused: bool


@app.post("/api/settings")
def update_settings(body: SettingsUpdate):
    with store.lock:
        s = store.settings
        if body.hf_token is not None:
            s["hf_token"] = body.hf_token.strip()
        if body.default_quants is not None:
            s["default_quants"] = _clean_quants(body.default_quants)
        if body.speed_limit_mbs is not None:
            if body.speed_limit_mbs < 0:
                raise HTTPException(400, "speed limit can't be negative")
            s["speed_limit_mbs"] = body.speed_limit_mbs
        if body.quant_publishers is not None:
            s["quant_publishers"] = [p.strip() for p in body.quant_publishers if p.strip()]
        store.reconcile()
        store.save()
    store.notify()
    return {"ok": True}


@app.post("/api/token/check")
def check_token():
    """Ask the Hub who the stored token belongs to."""
    tok = store.settings.get("hf_token", "")
    if not tok:
        return {"ok": False, "detail": "no token set"}
    r = hub.client.get("https://huggingface.co/api/whoami-v2", headers={"Authorization": f"Bearer {tok}"})
    if r.status_code != 200:
        return {"ok": False, "detail": f"Hugging Face rejected the token (HTTP {r.status_code})"}
    d = r.json()
    return {"ok": True, "detail": f"valid for {d.get('name')} ({d.get('auth', {}).get('accessToken', {}).get('role', 'unknown')} access)"}


@app.post("/api/pause")
def pause(body: Pause):
    with store.lock:
        store.settings["paused"] = body.paused
        store.save()
    store.notify()
    return {"ok": True}


# Built Svelte UI (index.html + assets). Mounted last so /api routes win.
if STATIC.exists():
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
