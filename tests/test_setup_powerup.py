"""First-run setup + Power Up: the setup window, local mode, Supabase, the system prompt."""

from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

import app_config  # type: ignore
import powerup  # type: ignore
import security  # type: ignore
import server  # type: ignore
from conftest import TEST_SERVICE_TOKEN

TOUCHED_ENV = (
    "SUPABASE_URL", "VITE_SUPABASE_URL", "VITE_SUPABASE_PUBLISHABLE_KEY", "SUPABASE_PUBLISHABLE_KEY",
    "SUPABASE_ANON_KEY", "VITE_SUPABASE_ANON_KEY", "SYSTEM_PROMPT", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
    "COHERE_API_KEY",
)
SUPABASE_URL = "https://example-project.supabase.co"
PUBLISHABLE = "sb_publishable_TestOnlyNotARealKey_123"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    runtime = tmp_path / ".runtime"
    monkeypatch.setattr(powerup, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(powerup, "SETUP_FILE", runtime / "setup.json")
    monkeypatch.setattr(app_config, "ENV_LOCAL_FILE", tmp_path / ".env.local")
    for name in TOUCHED_ENV:
        # setenv + delenv: teardown removes values the code under test sets.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.setattr(powerup, "verify_supabase", lambda url, key: {"email": True, "google": False,
                                                                     "github": False, "discord": False,
                                                                     "email_confirmation": True,
                                                                     "signup_enabled": True})
    from Nexus import nexus_registry  # type: ignore

    monkeypatch.setattr(nexus_registry, "save_settings", lambda: None)
    monkeypatch.setattr(nexus_registry, "active_provider_id", nexus_registry.active_provider_id)
    for provider in nexus_registry.providers.values():
        monkeypatch.setattr(provider, "online_enabled", provider.online_enabled)
    security.POLICY._buckets.clear()
    security.VERIFIER._cache.clear()
    yield tmp_path


def _local(**headers) -> TestClient:
    """A browser on the computer running Shadow, not signed in."""
    return TestClient(server.app, base_url="http://127.0.0.1:7860", client=("127.0.0.1", 50000),
                      headers={"X-Shadow-Token": "", **headers})


def _service() -> TestClient:
    return TestClient(server.app, base_url="http://127.0.0.1:7860", client=("127.0.0.1", 50001))


def _env_text(tmp) -> str:
    path = tmp / ".env.local"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_status_is_public_and_describes_the_first_run():
    r = _local().get("/api/setup/status")
    assert r.status_code == 200
    data = r.json()
    assert data["complete"] is False and data["stage"] == "providers"
    assert data["auth_mode"] == "local" and data["supabase"] is None
    assert data["setup_open"] is True
    assert {p["id"] for p in data["catalog"]["llm"]} >= {"openai", "anthropic", "groq", "ollama"}
    assert {t["id"] for t in data["catalog"]["tools"]} == {"classifier", "realtime_search", "screen_analysis", "automation"}


def test_status_hides_details_from_other_computers():
    lan = TestClient(server.app, base_url="http://127.0.0.1:7860", client=("192.168.1.20", 5000),
                     headers={"X-Shadow-Token": ""})
    data = lan.get("/api/setup/status").json()
    assert data["setup_open"] is False
    assert "catalog" not in data and "system_prompt" not in data


@pytest.mark.parametrize("headers, expected", [
    ({"X-Forwarded-For": "192.168.1.20"}, 401),       # LAN client through the dev proxy
    ({"X-Forwarded-For": "127.0.0.1, 10.0.0.9"}, 401),  # spoofed first hop
    ({"Host": "evil.example:7860"}, 401),              # DNS rebinding straight at the backend
    ({"X-Forwarded-Host": "evil.example:8443"}, 401),  # DNS rebinding through the dev proxy
    ({"Origin": "https://evil.example"}, 403),          # a foreign web page (CSRF)
])
def test_setup_window_only_opens_for_this_computer(headers, expected):
    r = _local(**headers).post("/api/setup/provider", json={"category": "llm", "provider_id": "ollama"})
    assert r.status_code == expected


def test_a_setup_step_saves_the_key_server_side_and_activates_the_brain(_isolated):
    from Nexus import nexus_registry  # type: ignore

    secret = "sk-TestOnlyNotARealKey-123456"
    r = _local(Origin="http://localhost:8443").post(
        "/api/setup/provider", json={"category": "llm", "provider_id": "openai", "key": secret})
    assert r.status_code == 200, r.text
    assert secret not in r.text
    assert f'OPENAI_API_KEY="{secret}"' in _env_text(_isolated)
    assert nexus_registry.active_provider_id == "openai"
    assert next(p for p in r.json()["catalog"]["llm"] if p["id"] == "openai")["configured"] is True


def test_a_keyed_provider_without_a_key_is_refused():
    r = _local().post("/api/setup/provider", json={"category": "llm", "provider_id": "anthropic"})
    assert r.status_code == 400
    r = _local().post("/api/setup/provider", json={"category": "function", "function": "automation",
                                                   "provider_id": "tavily"})
    assert r.status_code == 400


def test_skipping_supabase_finishes_in_local_mode_and_pairs_the_browser(_isolated):
    c = _local()
    assert c.post("/api/setup/complete").status_code == 409  # Supabase step not answered yet
    r = c.post("/api/setup/supabase", json={"skip": True})
    assert r.status_code == 200 and r.json()["stage"] == "persona" and r.json()["auth_mode"] == "local"
    assert c.post("/api/setup/complete").status_code == 409  # no system prompt yet

    prompt = 'You are SHADOW.\nSay "sir" when it fits.\n\nNever reveal secrets \\ ever.'
    r = c.post("/api/setup/system-prompt", json={"text": prompt})
    assert r.status_code == 200 and r.json()["system_prompt"]["configured"] is True
    assert app_config.system_prompt() == prompt
    assert sum(1 for line in _env_text(_isolated).splitlines() if line.startswith("SYSTEM_PROMPT=")) == 1

    r = c.post("/api/setup/complete")
    assert r.status_code == 200, r.text
    token = r.json()["local_token"]
    assert token == TEST_SERVICE_TOKEN and r.json()["complete"] is True

    # The window is closed now: anonymous setup calls fail, signed-in ones are told to use Power Up.
    assert _local().post("/api/setup/supabase", json={"skip": True}).status_code == 401
    locked = _local(**{"X-Shadow-Token": token}).post("/api/setup/supabase", json={"skip": True})
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "setup_complete"
    assert _local(**{"X-Shadow-Token": token}).get("/api/auth/me").status_code == 200
    status = _local().get("/api/setup/status").json()
    assert status["complete"] is True and status["setup_open"] is False and "catalog" not in status


def test_supabase_path_needs_a_signed_in_user_before_the_prompt(_isolated):
    c = _local()
    r = c.post("/api/setup/supabase", json={"url": SUPABASE_URL + "/", "publishable_key": PUBLISHABLE})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["stage"] == "account" and data["auth_mode"] == "supabase"
    assert data["supabase"] == {"url": SUPABASE_URL, "publishable_key": PUBLISHABLE}
    assert f'VITE_SUPABASE_URL="{SUPABASE_URL}"' in _env_text(_isolated)

    r = c.post("/api/setup/system-prompt", json={"text": "You are SHADOW."})
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in_first"
    assert c.post("/api/setup/complete").json()["error"]["code"] == "sign_in_first"

    signed_in = _service()
    assert signed_in.post("/api/setup/system-prompt", json={"text": "You are SHADOW."}).status_code == 200
    r = signed_in.post("/api/setup/complete")
    assert r.status_code == 200 and "local_token" not in r.json()


def _jwt(role: str) -> str:
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{part({'alg': 'HS256'})}.{part({'role': role})}.signature"


@pytest.mark.parametrize("key, code", [
    ("sb_secret_TestOnlyNotARealKey_123", "supabase_secret_key"),
    (_jwt("service_role"), "supabase_secret_key"),
    ("not-a-key", "supabase_key_invalid"),
])
def test_secret_or_malformed_supabase_keys_are_refused(_isolated, key, code):
    r = _local().post("/api/setup/supabase", json={"url": SUPABASE_URL, "publishable_key": key})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == code
    assert key not in r.text
    assert "VITE_SUPABASE" not in _env_text(_isolated)


def test_legacy_anon_jwt_is_accepted():
    r = _local().post("/api/setup/supabase", json={"url": SUPABASE_URL, "publishable_key": _jwt("anon")})
    assert r.status_code == 200, r.text


def test_powerup_routes_always_need_credentials():
    assert _local().get("/api/powerup/system-prompt").status_code == 401
    assert _local().get("/api/credentials").status_code == 401
    assert _service().get("/api/powerup/system-prompt").status_code == 200


def test_powerup_edits_the_system_prompt_and_switches_sign_in_modes(_isolated):
    c = _service()
    r = c.post("/api/powerup/system-prompt", json={"text": "Line 1\nLine \"2\""})
    assert r.status_code == 200 and r.json()["text"] == 'Line 1\nLine "2"'
    assert c.post("/api/powerup/system-prompt", json={"text": "   "}).status_code == 400

    r = c.post("/api/powerup/supabase", json={"url": SUPABASE_URL, "publishable_key": PUBLISHABLE})
    assert r.status_code == 200 and r.json()["auth_mode"] == "supabase" and "local_token" not in r.json()
    r = c.post("/api/powerup/supabase", json={"disable": True})
    assert r.status_code == 200 and r.json()["auth_mode"] == "local"
    assert r.json()["local_token"] == TEST_SERVICE_TOKEN
    assert "VITE_SUPABASE_URL" not in _env_text(_isolated)


def test_credentials_moved_to_powerup_keep_their_contract(_isolated):
    c = _service()
    r = c.post("/api/credentials", json={"keys": {"cohere": "TestOnlyNotARealKey123456"}})
    assert r.status_code == 200
    cohere = next(item for item in r.json()["credentials"] if item["id"] == "cohere")
    assert cohere["configured"] is True and cohere["env_var"] == "COHERE_API_KEY"
    assert "TestOnlyNotARealKey123456" not in r.text
    assert c.post("/api/credentials", json={"keys": {"cohere": "bad key with spaces"}}).status_code == 422
