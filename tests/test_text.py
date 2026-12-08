"""Fast tests for the text logic: no models, mic or network.  Run: uv run pytest"""
import pytest

from sayo import config, models
from sayo.engine import FEW_SHOT, Engine, apply_snippets, basic_tidy, looks_like_edit


# ---------------------------------------------------------------- cleanup guard
@pytest.mark.parametrize("raw,out", FEW_SHOT)
def test_guard_accepts_the_examples(raw, out):
    assert looks_like_edit(raw, out)


@pytest.mark.parametrize("raw,out", [
    ("def foo open paren x comma y close paren colon", "def foo(x, y):"),
    ("tell the team the build is broken again", "Tell the team the build is broken again."),
    ("um I think the meeting is at 3 no wait 4 pm", "I think the meeting is at 4 PM."),
    ("what a great day", "What a great day!"),
    ("what is the capital of France", "What is the capital of France?"),
])
def test_guard_accepts_edits(raw, out):
    assert looks_like_edit(raw, out)


@pytest.mark.parametrize("raw,out", [
    ("Reply to Sarah saying thanks for the update", "Thanks for the update!"),
    ("Tell the team the build is broken again", "The build is broken again."),
    ("Is it going to rain tomorrow", "It might rain tomorrow."),
    ("what is the capital of France", "The capital of France is Paris."),
    ("can you write me a poem about the ocean",
     "Waves roll in under a silver moon, the tide hums softly."),
    ("hello", ""),
])
def test_guard_rejects_answers_and_rewrites(raw, out):
    assert not looks_like_edit(raw, out)


# ---------------------------------------------------------------- fallback tidy
@pytest.mark.parametrize("raw,want", [
    ("um i think so", "I think so."),
    ("do it now", "Do it now."),
    ("can you send it", "Can you send it?"),
    ("is it raining", "Is it raining?"),
    ("what time is it", "What time is it?"),
    ("Er sagt, er kommt morgen", "Er sagt, er kommt morgen."),   # "er" is German, not a filler
    ("ho visto i ragazzi", "Ho visto i ragazzi."),               # no English "I" in Italian
    ("我明天去", "我明天去"),                                        # no ASCII period on CJK
    ("Already done.", "Already done."),
])
def test_basic_tidy(raw, want):
    assert basic_tidy(raw) == want


# ---------------------------------------------------------------- replacements, snippets
def test_replacement_with_backslashes_is_literal():
    e = Engine(dict(config.DEFAULTS, replacements={"home": r"C:\Users\todd"}))
    assert e._apply_replacements("my home dir") == r"my C:\Users\todd dir"


def test_snippet_whole_utterance_and_inline():
    cfg = {"snippets": {"my address": "1 Main St", "sig": "— T"}}
    assert apply_snippets(cfg, "My address.") == "1 Main St"
    assert apply_snippets(cfg, "Ship it to my address please") == "Ship it to 1 Main St please"
    assert apply_snippets(cfg, "the sig is fine") == "the sig is fine"   # one-word: whole only


def test_no_placeholder_snippet_by_default():
    assert config.DEFAULT_SNIPPETS == {}


def test_style_for():
    cfg = {"styles": {"code": ["com.microsoft.VSCode", "com.jetbrains.*"]}}
    assert config.style_for(cfg, "com.jetbrains.pycharm") == "code"
    assert config.style_for(cfg, "com.apple.Notes") == "default"
    assert config.style_for(cfg, None) == "default"


# ---------------------------------------------------------------- model files
def _fake_snapshot(root, repo, files):
    d = root / ("models--" + repo.replace("/", "--"))
    (d / "refs").mkdir(parents=True)
    (d / "refs" / "main").write_text("abc")
    snap = d / "snapshots" / "abc"
    snap.mkdir(parents=True)
    for name, text in files.items():
        (snap / name).write_text(text)
    return snap


def test_local_path_rejects_missing_shards(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "MODELS_DIR", tmp_path)
    index = '{"weight_map": {"a": "model-1.safetensors", "b": "model-2.safetensors"}}'
    _fake_snapshot(tmp_path, "x/partial", {"config.json": "{}", "model-1.safetensors": "w",
                                           "model.safetensors.index.json": index})
    _fake_snapshot(tmp_path, "x/whole", {"config.json": "{}", "model-1.safetensors": "w",
                                         "model-2.safetensors": "w",
                                         "model.safetensors.index.json": index})
    assert models.local_path("x/partial") is None
    assert models.local_path("x/whole")


def test_sweep_only_deletes_unused_blobs(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "MODELS_DIR", tmp_path)
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    orphan = blobs / ("a" * 64)
    orphan.write_text("x")
    marker = blobs / ".huggingface-shared-blobs"
    marker.write_text("")
    lock = blobs / "something.lock"
    lock.write_text("")
    models.sweep()
    assert not orphan.exists()
    assert marker.exists() and lock.exists()


def test_builtin_and_cloud_engines_need_no_files():
    for m in models.CATALOG:
        if not models.downloadable(m["id"]):
            assert models.local_path(m["id"]) == m["id"]
            assert models.disk_size(m["id"]) == 0
