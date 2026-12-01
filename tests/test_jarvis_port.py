"""Jarvis port: classifier, per-function keys, Tavily-first search, vision safety."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "NLUI", ROOT / "NLUI" / "Nexus"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import function_providers as fp  # type: ignore  # noqa: E402
import jarvis_classifier as jc  # type: ignore  # noqa: E402


def _cat(q):
    return jc.classify(q, remember=False).category


def test_classifier_routes_like_the_brief():
    assert _cat("what's on my screen") == "screen"
    assert _cat("can you see my screen") == "screen"
    assert _cat("screen analysis") == "screen"
    # image generation was removed: picture requests are no longer a category
    assert "image" not in jc.CATEGORIES
    assert _cat("generate car image") != "image"
    assert _cat("write a poem on wind") == "creation"
    assert _cat("generate python code") == "creation"
    assert _cat("open youtube") == "automation"
    assert _cat("current bitcoin price") == "realtime"
    assert _cat("who is indian prime minister") == "realtime"
    assert _cat("what is my favorite color?") == "personal"
    assert _cat("who was akbar?") == "general"
    assert _cat("what's the time?") == "general"
    # prompt rule: no proper noun → general even if it needs live data
    assert _cat("what's his networth?") == "general"


def test_classifier_extracts_entity():
    assert jc.classify("tell me about ironman", remember=False).entity == "ironman"
    assert jc.classify("who was akbar?", remember=False).entity == "akbar"


def test_confidence_meter_moves_with_corrections(tmp_path, monkeypatch):
    monkeypatch.setattr(jc, "_STATE_PATH", tmp_path / "conf.json")
    jc.classify("open youtube")
    before = jc._meter("automation")
    jc.feedback("thanks")            # let stand → up
    assert jc._meter("automation") > before
    jc.classify("open youtube")
    up = jc._meter("automation")
    jc.feedback("no, not that")      # correction → down
    assert jc._meter("automation") < up
    assert jc.is_correction("i didnot said that")
    assert jc.is_correction("wrong")
    assert not jc.is_correction("open the wrong folder please")


def test_per_function_keys_do_not_collide(tmp_path, monkeypatch):
    import app_config  # type: ignore

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({}))
    env_file = tmp_path / ".env.local"
    monkeypatch.setattr(fp, "CONFIG_PATH", cfg)
    monkeypatch.setattr(app_config, "ENV_LOCAL_FILE", env_file)
    for name in ("GROQ_API_KEY", "FN_AUTOMATION_API_KEY", "FN_CLASSIFIER_API_KEY", "FN_SCREEN_ANALYSIS_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "shared-groq-key")
    fp.save("automation", {"provider": "groq", "api_key": "auto-key-123"})
    fp.save("classifier", {"provider": "groq", "api_key": "class-key-456", "model": "m-small"})
    assert fp.settings("automation")["api_key"] == "auto-key-123"
    assert fp.settings("classifier")["api_key"] == "class-key-456"
    assert fp.settings("classifier")["model"] == "m-small"
    # no own key → the shared provider key
    fp.save("screen_analysis", {"provider": "groq"})
    assert fp.settings("screen_analysis")["api_key"] == "shared-groq-key"
    # blank key on save keeps the stored one
    fp.save("automation", {"api_key": ""})
    assert fp.settings("automation")["api_key"] == "auto-key-123"
    # keys live in .env.local, never in config.json, and the UI never sees one
    assert "auto-key-123" not in cfg.read_text()
    assert 'FN_AUTOMATION_API_KEY="auto-key-123"' in env_file.read_text()
    assert "auto-key-123" not in json.dumps(fp.public_settings())


def test_tavily_runs_first_then_duckduckgo(monkeypatch):
    import realtime_search as rs  # type: ignore

    calls = []
    monkeypatch.setattr(rs, "_cache_get", lambda q: None)
    monkeypatch.setattr(rs, "_cache_put", lambda q, v: None)
    monkeypatch.setattr(rs, "_tavily", lambda q, n: calls.append("tavily") or [])
    monkeypatch.setattr(rs, "_duckduckgo", lambda q, n: calls.append("ddg") or [rs.SearchResult("t", "s")])
    monkeypatch.setattr(rs, "_wikipedia", lambda q, n: calls.append("wiki") or [])
    assert rs.search("bitcoin price")
    assert calls == ["tavily", "ddg"]


def test_one_classifier_per_turn_for_plain_questions():
    # plain questions stay local; tools / chains / unsure turns use the router
    assert not jc.needs_router(jc.classify("who was akbar?", remember=False))
    assert not jc.needs_router(jc.classify("write a poem on wind", remember=False))
    assert jc.needs_router(jc.classify("open chrome and tell me about gandhi", remember=False))
    assert jc.needs_router(jc.classify("current bitcoin price", remember=False))


if __name__ == "__main__":  # runs without pytest
    import tempfile
    import types

    class _MP:
        def __init__(self):
            self.undo = []

        def setattr(self, obj, name, val):
            self.undo.append((obj, name, getattr(obj, name)))
            setattr(obj, name, val)

        def close(self):
            for o, n, v in reversed(self.undo):
                setattr(o, n, v)

    for name, fn in list(globals().items()):
        if name.startswith("test_") and isinstance(fn, types.FunctionType):
            mp = _MP()
            args = []
            if "tmp_path" in fn.__code__.co_varnames[: fn.__code__.co_argcount]:
                args.append(Path(tempfile.mkdtemp()))
            if "monkeypatch" in fn.__code__.co_varnames[: fn.__code__.co_argcount]:
                args.append(mp)
            try:
                fn(*args)
                print("PASS", name)
            finally:
                mp.close()
