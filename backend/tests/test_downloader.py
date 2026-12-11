import hashlib
import time

import httpx

from supermodel import store as st
from supermodel.downloader import Throttle, Worker
from supermodel.hub import Hub, Resolved


def test_throttle_limits_rate():
    t = Throttle()
    rate = 4_000_000  # 4 MB/s
    start = time.monotonic()
    t.consume(1, rate)  # prime
    for _ in range(12):
        t.consume(1_000_000, rate)  # 12 MB
    elapsed = time.monotonic() - start
    # 1 s of burst allowed, so ~2 s minimum for 12 MB at 4 MB/s.
    assert elapsed >= 1.8


def test_throttle_unlimited_does_not_sleep():
    t = Throttle()
    start = time.monotonic()
    for _ in range(100):
        t.consume(10_000_000, 0)
    assert time.monotonic() - start < 0.1


class StubHub(Hub):
    def __init__(self, files):
        super().__init__()
        self.files = files

    def resolve_full(self, repo):
        return Resolved(source=repo, commit="abc123", files=self.files)


def make_worker(tmp_path, content: dict[str, bytes], break_hash=False):
    files = [{"path": p, "size": len(b),
              "sha256": hashlib.sha256(b"x" if break_hash else b).hexdigest()} for p, b in content.items()]

    def handler(request: httpx.Request):
        path = request.url.path.split("/resolve/abc123/", 1)[1]
        body = content[path]
        rng = request.headers.get("range")
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
            return httpx.Response(206, content=body[start:])
        return httpx.Response(200, content=body)

    store = st.Store(tmp_path / "data")
    store.settings["default_quants"] = []
    store.state["models"].append({"repo": "o/m", "added": st.now(), "include_full": True,
                                  "quants": None, "quant_repo": None, "artifacts": {}})
    store.reconcile()
    w = Worker(store, tmp_path / "models", hub=StubHub(files))
    w.client = httpx.Client(transport=httpx.MockTransport(handler))
    return store, w


def test_downloads_verifies_and_writes_manifest(tmp_path):
    content = {"config.json": b"{}", "sub/model.safetensors": b"w" * 300_000}
    store, w = make_worker(tmp_path, content)
    w.process("o/m", "full")
    a = store.model("o/m")["artifacts"]["full"]
    assert a["status"] == st.DONE, a["error"]
    assert a["done_bytes"] == 300_002
    assert (tmp_path / "models/o/m/full/sub/model.safetensors").read_bytes() == content["sub/model.safetensors"]
    assert (tmp_path / "models/o/m/supermodel.json").exists()


def test_resumes_from_part_file(tmp_path):
    content = {"model.safetensors": bytes(range(256)) * 1000}
    store, w = make_worker(tmp_path, content)
    part = tmp_path / "models/o/m/full/model.safetensors.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(content["model.safetensors"][:100_000])
    w.process("o/m", "full")
    assert store.model("o/m")["artifacts"]["full"]["status"] == st.DONE
    assert (tmp_path / "models/o/m/full/model.safetensors").read_bytes() == content["model.safetensors"]


def test_checksum_mismatch_fails_and_keeps_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr("supermodel.downloader.RETRIES", 1)
    store, w = make_worker(tmp_path, {"model.safetensors": b"abc"}, break_hash=True)
    w.process("o/m", "full")
    a = store.model("o/m")["artifacts"]["full"]
    assert a["status"] == st.FAILED and "checksum" in a["error"]
    assert not (tmp_path / "models/o/m/full/model.safetensors").exists()
