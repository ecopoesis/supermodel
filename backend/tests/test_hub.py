import pytest

from supermodel import hub as h


@pytest.mark.parametrize("text,repo", [
    ("Qwen/Qwen4-35B-A3B", "Qwen/Qwen4-35B-A3B"),
    ("https://huggingface.co/Qwen/Qwen4-35B-A3B", "Qwen/Qwen4-35B-A3B"),
    ("https://huggingface.co/zai-org/GLM-5.3-Flash/tree/main", "zai-org/GLM-5.3-Flash"),
    ("hf.co/deepseek-ai/DeepSeek-V4.1-Flash", "deepseek-ai/DeepSeek-V4.1-Flash"),
    ("  Qwen/Qwen3.8-Flash-Next  ", "Qwen/Qwen3.8-Flash-Next"),
])
def test_parse_repo(text, repo):
    assert h.parse_repo(text) == repo


@pytest.mark.parametrize("text", ["Qwen", "https://huggingface.co/datasets/foo/bar", "a/b c", ""])
def test_parse_repo_rejects(text):
    with pytest.raises(ValueError):
        h.parse_repo(text)


@pytest.mark.parametrize("name,gguf", [
    ("Q8_0", True), ("q4_k_m", True), ("UD-Q4_K_XL", True), ("IQ4_XS", True), ("BF16", True),
    ("MXFP4_MOE", True), ("FP8", False), ("AWQ", False), ("GPTQ-Int8", False), ("MLX-8bit", False),
])
def test_is_gguf_quant(name, gguf):
    assert h.is_gguf_quant(name) is gguf


@pytest.mark.parametrize("path,match", [
    ("Qwen4-35B-A3B-Q8_0.gguf", True),
    ("Q8_0/Qwen3.8-Flash-Next-Q8_0-00001-of-00004.gguf", True),
    ("mmproj-Q8_0.gguf", True),
    ("Qwen4-35B-A3B-UD-Q8_K_XL.gguf", False),
    ("Qwen4-35B-A3B-Q8_0_L.gguf", False),
    ("Qwen4-35B-A3B-IQ8_0.gguf", False),
])
def test_quant_in_path(path, match):
    assert h.quant_in_path("Q8_0", path) is match


class FakeHub(h.Hub):
    """Hub with canned API responses instead of network calls."""

    def __init__(self, infos, derived):
        super().__init__()
        self.infos, self.derived = infos, derived

    def model_info(self, repo, revision="main"):
        if repo not in self.infos:
            raise h.Unavailable(repo)
        return {"id": repo, "sha": "c0ffee" + repo.replace("/", ""), "siblings": self.infos[repo]}

    def exists(self, repo):
        return repo in self.infos

    def derived_quants(self, repo):
        return [{"id": i} for i in self.derived]


def sib(path, size=10, sha=None):
    return {"rfilename": path, "size": size, "lfs": {"sha256": sha, "size": size} if sha else None}


def test_full_skips_duplicate_formats_when_safetensors_exist():
    hub = FakeHub({"o/m": [sib("model-00001.safetensors", 5, "aa"), sib("pytorch_model.bin", 5, "bb"),
                           sib("original/consolidated.00.pth", 5, "cc"), sib("config.json")]}, [])
    r = hub.resolve_full("o/m")
    assert [f["path"] for f in r.files] == ["model-00001.safetensors", "config.json"]
    assert r.files[0]["sha256"] == "aa"


def test_full_keeps_bin_when_no_safetensors():
    hub = FakeHub({"o/m": [sib("pytorch_model.bin", 5, "bb"), sib("config.json")]}, [])
    assert [f["path"] for f in hub.resolve_full("o/m").files] == ["pytorch_model.bin", "config.json"]


def test_gguf_quant_prefers_publisher_order_and_picks_matching_files():
    infos = {
        "random/m-GGUF": [sib("m-Q8_0.gguf")],
        "bartowski/m-GGUF": [sib("m-Q8_0.gguf", 7), sib("m-Q4_K_M.gguf")],
        "unsloth/m-GGUF": [sib("m-Q4_K_M.gguf"), sib("Q8_0/m-Q8_0-00001-of-00002.gguf", 3),
                           sib("Q8_0/m-Q8_0-00002-of-00002.gguf", 3), sib("m-UD-Q8_K_XL.gguf"),
                           sib("README.md", 1), sib("big.safetensors", 99)],
    }
    # Hub order is by downloads; publisher preference must win over it.
    hub = FakeHub(infos, ["random/m-GGUF", "bartowski/m-GGUF", "unsloth/m-GGUF"])
    r = hub.resolve_quant("o/m", "Q8_0", ["unsloth", "bartowski"])
    assert r.source == "unsloth/m-GGUF"
    assert [f["path"] for f in r.files] == ["Q8_0/m-Q8_0-00001-of-00002.gguf",
                                            "Q8_0/m-Q8_0-00002-of-00002.gguf", "README.md"]


def test_gguf_quant_falls_through_to_next_publisher():
    infos = {"unsloth/m-GGUF": [sib("m-Q4_K_M.gguf")], "bartowski/m-GGUF": [sib("m-Q8_0.gguf")]}
    hub = FakeHub(infos, ["unsloth/m-GGUF", "bartowski/m-GGUF"])
    assert hub.resolve_quant("o/m", "Q8_0", ["unsloth", "bartowski"]).source == "bartowski/m-GGUF"


def test_gguf_quant_unavailable_from_untrusted_only():
    hub = FakeHub({"random/m-GGUF": [sib("m-Q8_0.gguf")]}, ["random/m-GGUF"])
    with pytest.raises(h.Unavailable):
        hub.resolve_quant("o/m", "Q8_0", ["unsloth"])


def test_gguf_quant_override_repo():
    hub = FakeHub({"random/m-GGUF": [sib("m-Q8_0.gguf")]}, [])
    assert hub.resolve_quant("o/m", "Q8_0", ["unsloth"], override="random/m-GGUF").source == "random/m-GGUF"


def test_named_quant_prefers_official_repo():
    infos = {"o/m-FP8": [sib("model.safetensors", 4, "ff")], "unsloth/m-FP8": [sib("x.safetensors")]}
    hub = FakeHub(infos, ["unsloth/m-FP8"])
    assert hub.resolve_quant("o/m", "FP8", ["unsloth"]).source == "o/m-FP8"
