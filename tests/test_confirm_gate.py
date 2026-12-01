"""Per-conversation confirmation gate (JARVIS Prompt Pack: delete/send ask first)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "NLUI" / "Nexus"))

import confirm_gate  # type: ignore  # noqa: E402
from confirm_gate import ConfirmGate, ask_line, call_hash, classify  # type: ignore  # noqa: E402

RM = {"command": "rm -rf /tmp/x"}


def test_high_risk_commands_classify():
    assert classify("hands.run", RM) == "delete files"
    assert classify("hands.run", {"command": "Remove-Item C:\\x"}) == "delete files"
    assert classify("hands.run", {"command": "echo hi > notes.txt"}) == "overwrite a file"
    assert classify("hands.run", {"command": "git push origin main"}) == "push to the remote"
    assert classify("hands.run", {"command": "npm publish"}) == "publish"
    assert classify("hands.run", {"command": "curl -X POST https://x.io"}) == "send data out"
    assert classify("hands.run", {"command": "sudo apt install x"}) == "run with elevated rights"


def test_safe_calls_never_gate():
    for cmd in ("ls -la", "git status", "python -m pytest", "echo hi >> log.txt", "cat a 2>&1"):
        assert classify("hands.run", {"command": cmd}) is None, cmd
    for tool in ("hands.read", "hands.search", "hands.fetch", "self_query"):
        assert classify(tool, {}) is None


def test_yes_returns_the_exact_held_call_once():
    g = ConfirmGate()
    g.hold("c1", "hands.run", RM)
    verdict, p = g.resolve("c1", "yes")
    assert verdict == "yes" and p.args == RM and p.digest == call_hash("hands.run", RM)
    assert g.resolve("c1", "yes") == ("none", None)


def test_no_declines():
    g = ConfirmGate()
    g.hold("c1", "hands.run", RM)
    verdict, _ = g.resolve("c1", "no")
    assert verdict == "no"
    assert g.pending("c1") is None


def test_topic_change_drops_the_call():
    g = ConfirmGate()
    g.hold("c1", "hands.run", RM)
    assert g.resolve("c1", "what is the weather") == ("none", None)
    assert g.pending("c1") is None


def test_conversations_are_isolated():
    g = ConfirmGate()
    g.hold("tab-a", "hands.run", RM)
    assert g.resolve("tab-b", "yes") == ("none", None)
    assert g.pending("tab-a") is not None


def test_ttl_expiry(monkeypatch):
    g = ConfirmGate()
    t = {"now": 1000.0}
    monkeypatch.setattr(confirm_gate.time, "monotonic", lambda: t["now"])
    g.hold("c1", "hands.run", RM)
    t["now"] += confirm_gate.TTL_S + 1
    assert g.resolve("c1", "yes") == ("none", None)


def test_approval_is_single_use_and_exact():
    g = ConfirmGate()
    g.approve("c1", "hands.run", RM)
    assert g.consume_approval("c1", "hands.run", {"command": "rm -rf /"}) is False
    assert g.consume_approval("c1", "hands.run", RM) is True
    assert g.consume_approval("c1", "hands.run", RM) is False


def test_ask_line_is_one_sentence_question():
    line = ask_line("hands.run", RM, "delete files")
    assert line.startswith("That would delete files") and line.endswith("Shall I go ahead, sir?")
    assert "\n" not in line
