"""Pocket TTS voice cloning: the wizard's upload, access check, download and clone routes."""

from __future__ import annotations

import io
import struct
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

import app_config  # type: ignore
import model_paths  # type: ignore
import pocket_clone_api  # type: ignore
import security  # type: ignore
import server  # type: ignore
import tts_config  # type: ignore
from tts_providers import registry  # type: ignore
from tts_providers.pocket_tts import CLONE_VOICE, DEFAULT_VOICE, PocketTTSProvider, safe_wav_name  # type: ignore


def _wav(seconds: float = 4.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack("<h", 0) * int(seconds * rate))
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    root = tmp_path / "Shadow"
    pocket = root / "Models" / "pockettts"
    pocket.mkdir(parents=True)
    monkeypatch.setattr(model_paths, "PROJECT_ROOT", root)
    monkeypatch.setattr(model_paths, "TTS_POCKET_DIR", pocket)
    monkeypatch.setattr(tts_config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(app_config, "ENV_LOCAL_FILE", tmp_path / ".env.local")
    for name in ("HF_TOKEN", "HUGGINGFACE_HUB_TOKEN"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    with model_paths._progress_lock:
        model_paths.PROGRESS_MAP.pop("pocket-tts/pocket-tts-clone", None)
    registry.invalidate()
    security.POLICY._buckets.clear()
    yield root
    registry.invalidate()


def _client() -> TestClient:
    return TestClient(server.app, base_url="http://127.0.0.1:7860", client=("127.0.0.1", 50002))


def _upload(client: TestClient, name: str, data: bytes):
    return client.post("/api/tts/pocket/clone/upload", files={"file": (name, data, "audio/wav")})


def _code(response) -> str:
    return response.json()["error"]["code"]


@pytest.mark.parametrize("name, ok", [
    ("my voice.wav", True), ("Take_2 (final).WAV", True), ("../evil.wav", False),
    (".hidden.wav", False), ("voice.mp3", False), ("dir/voice.wav", False), ("", False),
])
def test_safe_wav_name(name, ok):
    assert (safe_wav_name(name) is not None) is ok


def test_upload_saves_the_wav_in_the_project_root(_isolated):
    r = _upload(_client(), "my voice.wav", _wav(4.0))
    assert r.status_code == 200, r.text
    assert r.json()["reference"] == {"name": "my voice.wav", "bytes": len(_wav(4.0)), "seconds": 4.0}
    assert (_isolated / "my voice.wav").read_bytes() == _wav(4.0)
    settings = tts_config.load_config()["providers"]["pocket-tts"]
    assert settings["clone_wav"] == "my voice.wav" and settings["clone_consent"] is False


def test_upload_never_overwrites_another_file(_isolated):
    (_isolated / "voice.wav").write_bytes(b"keep me")
    r = _upload(_client(), "voice.wav", _wav())
    assert r.json()["reference"]["name"] == "voice (2).wav"
    assert (_isolated / "voice.wav").read_bytes() == b"keep me"
    # Re-uploading the current reference replaces it in place.
    r = _upload(_client(), "voice (2).wav", _wav(5.0))
    assert r.json()["reference"]["name"] == "voice (2).wav"


@pytest.mark.parametrize("name, data, status, code", [
    ("voice.mp3", _wav(), 415, "wav_required"),
    ("voice.wav", b"ID3" + b"\0" * 100, 415, "wav_invalid"),
    ("voice.wav", _wav(1.0), 422, "wav_too_short"),
])
def test_upload_refusals(_isolated, name, data, status, code):
    r = _upload(_client(), name, data)
    assert r.status_code == status and _code(r) == code
    assert not list(_isolated.glob("*.wav"))


def test_upload_keeps_only_the_file_name(_isolated):
    r = _upload(_client(), "../../x.wav", _wav())
    assert r.json()["reference"]["name"] == "x.wav"
    assert (_isolated / "x.wav").is_file() and not (_isolated.parent / "x.wav").exists()


def test_upload_size_cap(monkeypatch):
    monkeypatch.setattr(pocket_clone_api, "MAX_WAV_BYTES", 1000)
    r = _upload(_client(), "voice.wav", _wav())
    assert r.status_code == 413 and _code(r) == "wav_too_large"


def _fake_hf(monkeypatch, whoami: int, head: int):
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append(("GET", url, headers))
        return httpx.Response(whoami)

    def head_(url, headers=None, timeout=None, follow_redirects=None):
        calls.append(("HEAD", url, headers))
        assert follow_redirects is False
        return httpx.Response(head)

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "head", head_)
    return calls


@pytest.mark.parametrize("token, whoami, head, state", [
    ("", 200, 302, "needs_token"),
    ("hf_test_placeholder", 401, 302, "invalid_token"),
    ("hf_test_placeholder", 200, 403, "needs_license"),
    ("hf_test_placeholder", 200, 302, "ok"),
])
def test_access_states(monkeypatch, token, whoami, head, state):
    if token:
        monkeypatch.setenv("HF_TOKEN", token)
    _fake_hf(monkeypatch, whoami, head)
    data = _client().get("/api/tts/pocket/clone/access").json()
    assert data["state"] == state
    assert data["license_url"] == "https://huggingface.co/kyutai/pocket-tts"
    assert token == "" or token not in str(data)


def test_access_reports_installed_weights(_isolated):
    (_isolated / "Models" / "pockettts" / "cloning_model.safetensors").write_bytes(b"x")
    assert _client().get("/api/tts/pocket/clone/access").json()["state"] == "installed"


def test_download_refuses_until_the_licence_is_accepted(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_test_placeholder")
    _fake_hf(monkeypatch, 200, 403)
    started = []
    monkeypatch.setattr(model_paths, "download_model_async", lambda *a: started.append(a))
    r = _client().post("/api/tts/pocket/clone/download")
    assert r.status_code == 409 and _code(r) == "hf_license_required"
    assert r.json()["error"]["license_url"] == "https://huggingface.co/kyutai/pocket-tts"
    assert started == []
    _fake_hf(monkeypatch, 200, 302)
    assert _client().post("/api/tts/pocket/clone/download").json()["state"] == "downloading"
    assert started == [("pocket-tts", "pocket-tts-clone")]


def test_huggingface_token_saves_to_env_local(_isolated):
    r = _client().post("/api/credentials", json={"keys": {"huggingface": "hf_test_placeholder"}})
    assert r.status_code == 200, r.text
    assert 'HF_TOKEN="hf_test_placeholder"' in (_isolated.parent / ".env.local").read_text(encoding="utf-8")
    status = _client().get("/api/tts/pocket/clone/status").json()
    assert status["token_saved"] is True and "hf_test_placeholder" not in str(status)


def test_clone_download_sends_the_token_to_huggingface_only(_isolated, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_test_placeholder")
    seen = []

    def fake_download(url, dest, key, file_weight=1.0, base_progress=0.0, headers=None):
        seen.append((url, dest.name, (headers or {}).get("Authorization")))
        dest.write_bytes(b"weights")

    monkeypatch.setattr(model_paths, "_download_url_with_progress", fake_download)
    result = model_paths.download_pocket_tts_model("pocket-tts-clone")
    assert result["success"] is True and result["cloning_enabled"] is True
    assert seen[0][0].startswith("https://huggingface.co/kyutai/pocket-tts/resolve/")
    assert seen[0][1:] == ("cloning_model.safetensors.part", "Bearer hf_test_placeholder")
    assert seen[1][1] == "tokenizer.model"
    pocket = _isolated / "Models" / "pockettts"
    assert (pocket / "cloning_model.safetensors").read_bytes() == b"weights"
    assert not (pocket / "cloning_model.safetensors.part").exists()


def test_clone_download_failure_is_coded(monkeypatch):
    import urllib.error

    monkeypatch.setenv("HF_TOKEN", "hf_test_placeholder")

    def refuse(url, *a, **k):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(model_paths, "_download_url_with_progress", refuse)
    assert model_paths.download_pocket_tts_model("pocket-tts-clone")["success"] is False
    status = _client().get("/api/tts/pocket/clone/status").json()
    assert status["download"] == {"status": "failed", "progress": 0, "code": "hf_license_required"}


def test_authorization_header_is_not_forwarded_on_redirect(monkeypatch, tmp_path):
    import urllib.request

    captured = []

    def fake_urlopen(req, timeout=None):
        captured.append(req)
        raise OSError("stop")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(OSError):
        model_paths._download_url_with_progress("https://huggingface.co/x", tmp_path / "f", "k",
                                                headers={"Authorization": "Bearer t"}, retries=1)
    req = captured[0]
    assert req.unredirected_hdrs.get("Authorization") == "Bearer t"
    assert "Authorization" not in req.headers


def _ready_for_clone(root, monkeypatch, fail: bool = False):
    (root / "Models" / "pockettts" / "cloning_model.safetensors").write_bytes(b"x")
    _upload(_client(), "me.wav", _wav())
    monkeypatch.setattr(PocketTTSProvider, "is_ready", property(lambda self: True))

    def fake_state(self):
        if fail:
            raise RuntimeError("boom")
        return {"state": 1}

    monkeypatch.setattr(PocketTTSProvider, "_clone_state", fake_state)


def test_clone_needs_consent_reference_and_weights(_isolated, monkeypatch):
    monkeypatch.setattr(PocketTTSProvider, "is_ready", property(lambda self: True))
    c = _client()
    assert _code(c.post("/api/tts/pocket/clone/clone", json={"consent": False})) == "clone_consent_required"
    assert _code(c.post("/api/tts/pocket/clone/clone", json={"consent": True})) == "clone_reference_missing"
    _upload(c, "me.wav", _wav())
    assert _code(c.post("/api/tts/pocket/clone/clone", json={"consent": True})) == "clone_weights_missing"


def test_clone_makes_the_cloned_voice_shadows_voice(_isolated, monkeypatch):
    _ready_for_clone(_isolated, monkeypatch)
    r = _client().post("/api/tts/pocket/clone/clone", json={"consent": True})
    assert r.status_code == 200, r.text
    assert r.json()["voiceId"] == CLONE_VOICE
    assert r.json()["status"]["voice_ready"] is True and r.json()["status"]["voice_active"] is True
    config = tts_config.load_config()
    assert config["default_provider"] == "pocket-tts"
    assert config["providers"]["pocket-tts"]["voice"] == CLONE_VOICE
    provider = registry.get_provider("pocket-tts")
    assert provider.voices()[0].id == CLONE_VOICE
    assert provider._normalise_voice("reference") == CLONE_VOICE
    assert provider.voice_cache_tag(None).startswith("me.wav:")


def test_failed_clone_restores_the_previous_voice(_isolated, monkeypatch):
    tts_config.update_provider("pocket-tts", {"voice": "pocket:alba"})
    tts_config.set_default_provider("edge-tts")
    _ready_for_clone(_isolated, monkeypatch, fail=True)
    r = _client().post("/api/tts/pocket/clone/clone", json={"consent": True})
    assert r.status_code == 500 and _code(r) == "clone_failed" and "boom" not in r.text
    config = tts_config.load_config()
    assert config["default_provider"] == "edge-tts"
    assert config["providers"]["pocket-tts"]["voice"] == "pocket:alba"


def test_catalog_voices_unaffected_without_a_clone():
    provider = registry.get_provider("pocket-tts")
    assert CLONE_VOICE not in {v.id for v in provider.voices()}
    assert provider._normalise_voice(CLONE_VOICE) == DEFAULT_VOICE
    assert provider._normalise_voice("pocket:alba") == "pocket:alba"
    assert provider.voice_cache_tag("pocket:alba") == ""
