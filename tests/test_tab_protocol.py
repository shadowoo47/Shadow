"""Tab-bridge protocol tests — Playwright sidecar framing (turn-16).

The owner doctrine under test: Playwright produces FACTS; the LLM is
called AT MOST ONCE, DIRECTLY (no tool schema, no loop), and only when
semantics are genuinely needed.
"""
import json
import os
import sys
import textwrap

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "Tools", "Browser-Query"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NLUI"))

from tab_bridge import Bridge, vision_describe  # noqa: E402


class _FakeSidecar:
    """A stub process speaking the exact sidecar wire protocol."""

    SCRIPT = textwrap.dedent("""
        import json, sys
        TABLE = {
            "status": {"bridge": True, "tabs": 2},
            "tabs": {"tabs": [
                {"ref": 0, "title": "YouTube", "url": "https://www.youtube.com/", "active": True},
                {"ref": 1, "title": "Docs", "url": "https://docs.python.org/", "active": False}]},
            "close": {"closed": True},
            "screenshot": {"b64": "aGVsbG8=", "url": "https://www.youtube.com/",
                            "title": "YouTube", "ref": 0},
            "open": {"ref": 2, "url": "https://example.com/"},
        }
        for line in sys.stdin:
            req = json.loads(line)
            op = req.get("op")
            if op == "close" and req.get("ref") == 99:
                print(json.dumps({"id": req["id"], "ok": False, "error": "no_such_tab"}), flush=True)
                continue
            print(json.dumps({"id": req["id"], "ok": True, "data": TABLE[op]}), flush=True)
    """)

    def __call__(self, tmpdir):
        path = os.path.join(tmpdir, "fake_sidecar.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.SCRIPT)
        return [sys.executable, path]


def test_protocol_roundtrip(tmp_path):
    bridge = Bridge(command=_FakeSidecar()(str(tmp_path)))
    try:
        status = bridge.status()
        assert status["ok"] and status["tabs"] == 2
        tabs = bridge.tabs()
        assert tabs["ok"] and tabs["tabs"][0]["title"] == "YouTube"
        assert tabs["tabs"][0]["active"] is True
        assert bridge.close_ref(1)["ok"] is True
        assert bridge.close_ref(99) == {"ok": False, "reason": "no_such_tab"}
        shot = bridge.screenshot(0)
        assert shot["ok"] and shot["b64"] == "aGVsbG8="
        opened = bridge.open("https://example.com/")
        assert opened["ok"] and opened["ref"] == 2
    finally:
        bridge.stop()


def test_vision_call_has_no_tool_loop():
    """The vision path must be a DIRECT one-shot: no 'tools' key anywhere
    in tab_bridge, no second round, bounded output."""
    import inspect
    src = inspect.getsource(vision_describe)
    assert '"tools"' not in src and "'tools'" not in src
    assert "tool_calls" not in src
    assert '"max_tokens": 150' in src
    assert '"image_url"' in src and "base64" in src


def test_honest_failure_without_key(monkeypatch):
    monkeypatch.delenv("XKIRO_API_KEY", raising=False)
    assert vision_describe("aGVsbG8=") == {"ok": False, "reason": "no_api_key"}
