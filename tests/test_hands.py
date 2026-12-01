"""hands.py — run/open/read/search/fetch with the deny list (prompt.md §3)."""

import base64
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "NLUI"))

import hands  # type: ignore  # noqa: E402


@pytest.mark.parametrize("cmd,rule", [
    ("tmux new -d -s x", "tmux"),
    ("nohup python server.py", "nohup"),
    ("setsid sleep 100", "setsid"),
    ("sleep 100 &", "background-&"),
    ("launchctl load x.plist", "launchctl"),
    ("crontab -e", "crontab"),
    ("schtasks /create /tn x", "schtasks"),
    ("sc create svc binPath= x", "sc-create"),
    ("Start-Process notepad", "Start-Process"),
    ("claude -p 'do it'", "claude"),
    ("npx @anthropic-ai/claude-code", "claude"),
    ("osascript -e 'tell app \"Terminal\" to do script \"ls\"'", "do-script"),
])
def test_deny_list_hits(cmd, rule):
    out = hands.check_command(cmd)
    assert out and out["denied"] and out["rule"] == rule
    assert out["reason"] == hands.DENY_RULES[rule]


def test_wrapped_and_encoded_forms_are_denied():
    assert hands.check_command("bash -c 'tmux new -d'")["rule"] == "tmux"
    assert hands.check_command("eval nohup x")["rule"] == "nohup"
    enc = base64.b64encode("Start-Process calc".encode("utf-16-le")).decode()
    assert hands.check_command(f"powershell -EncodedCommand {enc}")["rule"] == "Start-Process"
    b64 = base64.b64encode(b"tmux new -d -s hidden").decode()
    assert hands.check_command(f"echo {b64} | base64 -d | sh")["rule"] == "tmux"


def test_ordinary_commands_pass():
    for cmd in ("ls -la", "git status", "python -m pytest -q", "echo a && echo b", "cat x 2>&1"):
        assert hands.check_command(cmd) is None, cmd


def test_denied_run_never_executes():
    out = hands.run("nohup sleep 1")
    assert out["denied"] is True and "exit_code" not in out


def test_run_foreground_and_timeout():
    ok = hands.run(f'"{sys.executable}" -c "print(42)"')
    assert ok["exit_code"] == 0 and "42" in ok["stdout"]
    slow = hands.run(f'"{sys.executable}" -c "import time; time.sleep(30)"', timeout_s=1)
    assert slow["timed_out"] is True


def test_run_output_is_capped():
    out = hands.run(f'"{sys.executable}" -c "print(\'x\' * 40000)"')
    assert out["truncated"] is True
    assert len(out["stdout"]) <= hands.RUN_OUTPUT_CAP


def test_read_refuses_credentials(tmp_path):
    for name in (".env", ".env.local", "id_rsa", "server.pem"):
        assert hands.is_sensitive_path(str(tmp_path / name)), name
    assert hands.is_sensitive_path(str(Path.home() / ".ssh" / "config"))
    assert not hands.is_sensitive_path(str(tmp_path / ".env.example"))
    (tmp_path / ".env").write_text("TOKEN=abc")
    assert hands.read(str(tmp_path / ".env"))["refused"] is True


def test_read_is_bounded(tmp_path):
    f = tmp_path / "big.txt"
    f.write_text("\n".join(f"line {i}" for i in range(1000)))
    out = hands.read(str(f))
    assert out["lines"] == hands.READ_MAX_LINES and out["more"] is True


def test_search_requires_every_word_and_collapses_folders(tmp_path):
    inv = tmp_path / "tax invoices 2024"
    inv.mkdir()
    for i in range(50):
        (inv / f"invoice {i}.pdf").write_text("x")
    (tmp_path / "invoices draft.txt").write_text("x")
    out = hands.search("tax invoices", root=str(tmp_path))
    assert out["partial"] is False
    assert out["count"] == 1 and out["hits"][0]["kind"] == "folder"


def test_search_falls_back_to_flagged_partial(tmp_path):
    (tmp_path / "quarterly report.txt").write_text("x")
    out = hands.search("quarterly budget", root=str(tmp_path))
    assert out["partial"] is True and out["matched_words"] == 1 and out["of_words"] == 2


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:7860/api", "http://localhost/", "http://10.0.0.5/",
    "http://192.168.1.1/", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd",
])
def test_fetch_refuses_private_and_non_http(url):
    out = hands.fetch(url)
    assert out["ok"] is False and out.get("refused") is True
