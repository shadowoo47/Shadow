"""Power Up: the one place that stores keys and setup.

Everything the dashboard can configure about providers and accounts goes
through this module, so there is a single audited path into ``.env.local``:

* provider API keys (LLM brains, voice, speech, tools) — :func:`save_provider_keys`;
* the Supabase project behind sign-in — :func:`save_supabase` / :func:`clear_supabase`;
* the AI system prompt (persona) — :func:`save_system_prompt`;
* which provider is active for the brain, voice and speech recognition;
* the first-run setup state (``.runtime/setup.json``).

Both the first-run setup screens (``/api/setup/*``) and the Power Up panel
(``/api/credentials``, ``/api/powerup/*``) call these functions; the HTTP
layer lives in ``powerup_api.py``. Values are validated in ``app_config``;
secrets are never logged or returned.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from typing import Any, Mapping

import app_config

log = logging.getLogger("shadow.powerup")

RUNTIME_DIR = app_config.PROJECT_ROOT / ".runtime"
SETUP_FILE = RUNTIME_DIR / "setup.json"
MIGRATION_FILE = app_config.PROJECT_ROOT / "supabase" / "migrations" / "0001_profiles.sql"

#: Setup stages before completion: provider steps, then either the account
#: step (Supabase configured: sign up / log in, then the system prompt) or the
#: system-prompt step (no Supabase: local mode).
STAGES = ("providers", "account", "persona")


class SetupError(Exception):
    """A setup/Power Up request that cannot be done; the message is safe to show."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Credential catalog
# ---------------------------------------------------------------------------

PROVIDER_NAMES = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "groq": "Groq",
    "xai": "xAI Grok",
    "xkiro": "xKiro",
    "openrouter": "OpenRouter",
    "nvidia": "NVIDIA NIM",
    "gemini": "Google Gemini",
    "cohere": "Cohere",
    "elevenlabs": "ElevenLabs",
    "tavily": "Tavily",
    "ollama": "Ollama",
    "local": "Local rules",
}

KEY_URLS = {
    "elevenlabs": "https://elevenlabs.io/app/settings/api-keys",
    "openai": "https://platform.openai.com/api-keys",
    "anthropic": "https://console.anthropic.com/settings/keys",
    "groq": "https://console.groq.com/keys",
    "xai": "https://console.x.ai/",
    "xkiro": "https://xkiro.com",
    "openrouter": "https://openrouter.ai/keys",
    "nvidia": "https://build.nvidia.com/",
    "gemini": "https://aistudio.google.com/app/apikey",
    "cohere": "https://dashboard.cohere.com/api-keys",
    "tavily": "https://app.tavily.com/home",
}

#: The key cards Power Up shows (and counts as "keys waiting").
CREDENTIALS: tuple[dict[str, str], ...] = (
    {"id": "elevenlabs", "name": "ElevenLabs", "description": "Ultra-realistic cloud neural speech synthesis", "tag": "VOICE SYNTHESIS"},
    {"id": "openai", "name": "OpenAI", "description": "GPT-4o, GPT-4o-mini, and OpenAI reasoning models", "tag": "LLM BRAIN"},
    {"id": "anthropic", "name": "Anthropic", "description": "Claude 3.5 Sonnet, Haiku, and Opus models", "tag": "LLM BRAIN"},
    {"id": "groq", "name": "Groq", "description": "Ultra-fast low-latency Llama & Whisper on LPUs", "tag": "LLM / STT"},
    {"id": "xai", "name": "xAI Grok", "description": "Grok models from xAI with realtime reasoning", "tag": "LLM BRAIN"},
    {"id": "xkiro", "name": "xKiro", "description": "xKiro high-efficiency intelligence models", "tag": "LLM BRAIN"},
    {"id": "openrouter", "name": "OpenRouter", "description": "Access to 100+ models via single endpoint", "tag": "LLM BRAIN"},
    {"id": "nvidia", "name": "NVIDIA NIM", "description": "Enterprise-grade GPU accelerated AI endpoints", "tag": "LLM BRAIN"},
    {"id": "gemini", "name": "Gemini", "description": "Google Gemini multimodal speech & AI models", "tag": "MULTIMODAL"},
    # NOT a chat brain: this key powers the query classifier, which decides
    # WHICH tool a message belongs to before the brain writes anything.
    {"id": "cohere", "name": "Cohere — Query Classifier",
     "description": "Classifies each message and routes it to the right tool. Separate from the LLM brain: "
                    "you can use any brain and still classify with Cohere.",
     "tag": "QUERY CLASSIFIER"},
)


def key_env_for(provider_id: str) -> str | None:
    """The environment variable holding a provider's key (``groq-stt`` → GROQ_API_KEY)."""

    base = (provider_id or "").strip().lower()
    for suffix in ("-stt", "-tts"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return app_config.PROVIDER_KEY_ENV.get(base)


def key_configured(provider_id: str) -> bool:
    name = key_env_for(provider_id)
    return bool(name and app_config.secret(name))


def credential_status() -> dict[str, Any]:
    """Power Up key cards: configured flags only, never values."""

    result = []
    waiting = 0
    for item in CREDENTIALS:
        env_var = app_config.PROVIDER_KEY_ENV[item["id"]]
        configured = bool(app_config.secret(env_var))
        waiting += 0 if configured else 1
        result.append({
            **item,
            "env_var": env_var,
            "get_key_url": KEY_URLS.get(item["id"], ""),
            "configured": configured,
            "masked": "configured" if configured else "",
        })
    return {"credentials": result, "waiting_count": waiting}


def save_provider_keys(keys: Mapping[str, str]) -> list[str]:
    """Save keys given by provider id (``{"openai": "sk-…"}``) to ``.env.local``.

    Unknown ids, empty values and placeholders are ignored. Raises
    ``app_config.ConfigValueError`` for a malformed key.
    """

    updates: dict[str, str] = {}
    for key_id, raw in keys.items():
        env_var = key_env_for(str(key_id))
        value = (raw or "").strip()
        if not env_var or not value or app_config.is_placeholder(value):
            continue
        updates[env_var] = value
    return app_config.save_secrets(updates)


# ---------------------------------------------------------------------------
# Active providers (brain, voice, speech recognition)
# ---------------------------------------------------------------------------

TTS_PROVIDERS = ("edge-tts", "piper", "pocket-tts", "elevenlabs", "gemini")
#: Microphone engines only; the Whisper file engine is internal.
STT_COMMANDS = {"realtimestt": "/realtimestt", "groq-stt": "/groq-stt", "gemini-stt": "/gemini-stt"}


def set_llm_provider(provider_id: str, model: str | None = None) -> str | None:
    """Make ``provider_id`` the active brain (enabled). Returns an advisory, if any."""

    from Nexus import nexus_registry

    if provider_id not in nexus_registry.providers:
        raise SetupError("unknown_provider", "That AI provider is not available.", 404)
    ok, message = nexus_registry.update_provider_settings(provider_id, model=model or None, online_enabled=True)
    if not ok:
        raise SetupError("invalid_model", message or "That model can't be used with this provider.")
    nexus_registry.set_active_provider(provider_id)
    return message


def set_tts_provider(provider_id: str, *, make_active: bool = True, online_enabled: bool | None = None) -> dict[str, Any]:
    """Select the voice engine (shared by setup and the Power Up TTS toggle)."""

    from tts_config import load_config, save_config, set_default_provider

    cfg = load_config()
    tts_cfg = cfg.setdefault("tts", {})
    if make_active:
        tts_cfg["active_provider"] = provider_id
        cfg["default_provider"] = provider_id
        try:
            set_default_provider(provider_id)
        except Exception:
            pass
    if online_enabled is not None:
        tts_cfg.setdefault("providers", {}).setdefault(provider_id, {})["online_enabled"] = online_enabled
    save_config(cfg)
    return {"success": True, "active_provider": cfg.get("default_provider", "edge-tts"), "config": tts_cfg}


def set_stt_provider(provider_id: str, *, make_active: bool = True, online_enabled: bool | None = None) -> dict[str, Any]:
    """Select the microphone engine (shared by setup and the Power Up STT toggle)."""

    from tts_config import load_config, save_config

    cfg = load_config()
    stt_cfg = cfg.setdefault("stt", {})
    if make_active:
        stt_cfg["active_provider"] = provider_id
        if provider_id in STT_COMMANDS:
            import auditory_engine

            auditory_engine.set_stt_provider(STT_COMMANDS[provider_id])
    if online_enabled is not None:
        stt_cfg.setdefault("providers", {}).setdefault(provider_id, {})["online_enabled"] = online_enabled
    save_config(cfg)
    return {"success": True, "active_provider": stt_cfg.get("active_provider", "realtimestt"), "config": stt_cfg}


# ---------------------------------------------------------------------------
# Supabase (sign-in) and the system prompt
# ---------------------------------------------------------------------------


def auth_mode() -> str:
    """``supabase`` when a project is configured, else ``local`` (paired browsers)."""

    return "supabase" if app_config.supabase_url() and app_config.supabase_public_key() else "local"


def supabase_public_config() -> dict[str, str] | None:
    if auth_mode() != "supabase":
        return None
    return {"url": app_config.supabase_url(), "publishable_key": app_config.supabase_public_key()}


def verify_supabase(url: str, key: str, timeout: float = 8.0) -> dict[str, bool]:
    """Check the URL + publishable key against Supabase Auth; report what is enabled."""

    import httpx

    try:
        res = httpx.get(f"{url}/auth/v1/settings", headers={"apikey": key}, timeout=timeout)
    except httpx.HTTPError:
        raise SetupError("supabase_unreachable",
                         "Couldn't reach that Supabase project. Check the URL and your internet connection.", 502)
    if res.status_code in (401, 403):
        raise SetupError("supabase_key_rejected",
                         "Supabase rejected that key. Copy the publishable key from Project Settings → API Keys.")
    if res.status_code == 404:
        raise SetupError("supabase_not_found", "That URL doesn't look like a Supabase project.")
    if res.status_code != 200:
        raise SetupError("supabase_unavailable", "Supabase answered with an error. Try again in a moment.", 502)
    try:
        data = res.json()
    except ValueError:
        raise SetupError("supabase_not_found", "That URL doesn't look like a Supabase project.")
    external = data.get("external") if isinstance(data, dict) else None
    external = external if isinstance(external, dict) else {}
    return {
        "email": bool(external.get("email", True)),
        "google": bool(external.get("google")),
        "github": bool(external.get("github")),
        "discord": bool(external.get("discord")),
        "email_confirmation": not bool(data.get("mailer_autoconfirm")),
        "signup_enabled": not bool(data.get("disable_signup")),
    }


def save_supabase(url: str, key: str, *, verify: bool = True) -> dict[str, bool]:
    """Validate, verify and store the Supabase project. Returns its auth settings."""

    clean_url = app_config.clean_supabase_url(url)
    clean_key = app_config.clean_supabase_key(key)
    if not clean_url or not clean_key:
        raise SetupError("supabase_incomplete", "Enter both the project URL and the publishable key.")
    checks = verify_supabase(clean_url, clean_key) if verify else {}
    app_config.save_settings({"VITE_SUPABASE_URL": clean_url, "VITE_SUPABASE_PUBLISHABLE_KEY": clean_key})
    return checks


def clear_supabase() -> None:
    """Stop using Supabase: Shadow switches to local mode (paired browsers)."""

    app_config.save_settings({"VITE_SUPABASE_URL": "", "VITE_SUPABASE_PUBLISHABLE_KEY": ""})


def system_prompt_info() -> dict[str, Any]:
    text = app_config.system_prompt()
    return {"configured": bool(text), "chars": len(text)}


def save_system_prompt(text: str) -> dict[str, Any]:
    clean = app_config.clean_system_prompt(text)
    if not clean:
        raise SetupError("system_prompt_empty", "Paste a system prompt first.")
    app_config.save_settings({"SYSTEM_PROMPT": clean})
    return system_prompt_info()


def migration_sql() -> str:
    try:
        return MIGRATION_FILE.read_text(encoding="utf-8")
    except OSError:
        raise SetupError("not_found", "The database setup file is missing (supabase/migrations/0001_profiles.sql).", 404)


# ---------------------------------------------------------------------------
# First-run setup state
# ---------------------------------------------------------------------------

_state_lock = threading.Lock()


def _read_setup() -> dict[str, Any]:
    try:
        data = json.loads(SETUP_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_setup(data: dict[str, Any]) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(RUNTIME_DIR), prefix=".setup.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, SETUP_FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def setup_state() -> dict[str, Any]:
    data = _read_setup()
    if data.get("complete"):
        return {"complete": True, "stage": "done", "completed_at": data.get("completed_at")}
    stage = data.get("stage")
    return {"complete": False, "stage": stage if stage in STAGES else "providers", "completed_at": None}


def setup_complete() -> bool:
    return bool(_read_setup().get("complete"))


def set_stage(stage: str) -> dict[str, Any]:
    if stage not in STAGES:
        raise SetupError("invalid_stage", "Unknown setup step.")
    with _state_lock:
        data = _read_setup()
        if data.get("complete"):
            raise SetupError("setup_complete", "Setup is already finished. Change settings in Power Up.", 409)
        data["stage"] = stage
        _write_setup(data)
    return setup_state()


def mark_complete() -> dict[str, Any]:
    with _state_lock:
        data = _read_setup()
        data.update({"complete": True, "stage": "done", "completed_at": int(time.time()), "auth_mode": auth_mode()})
        _write_setup(data)
    log.info("setup: first-run setup finished (auth mode: %s)", auth_mode())
    return setup_state()


# ---------------------------------------------------------------------------
# What the setup screens offer
# ---------------------------------------------------------------------------

_LLM_CHOICES = (
    ("openai", "GPT-4o and the o-series reasoning models."),
    ("anthropic", "Claude models."),
    ("groq", "Very fast Llama models, with a free tier."),
    ("openrouter", "Hundreds of models behind one key."),
    ("xai", "Grok models from xAI."),
    ("nvidia", "Open models hosted on NVIDIA NIM."),
    ("xkiro", "xKiro intelligence models."),
    ("ollama", "Runs on this computer — no key. Install Ollama and pull a model first."),
)
_TTS_CHOICES = (
    ("edge-tts", "Microsoft Edge-TTS", "Natural Microsoft voices. Free, no key needed.", False),
    ("elevenlabs", "ElevenLabs", "The most lifelike cloud voices.", True),
    ("gemini", "Gemini TTS", "Google's expressive cloud voices.", True),
    ("piper", "Piper (offline)", "Runs on this computer. Install a voice later in Power Up → TTS.", False),
    ("pocket-tts", "Pocket-TTS (offline)", "Runs on this computer. Install the ~150 MB model later in Power Up → TTS.", False),
)
_STT_CHOICES = (
    ("realtimestt", "Offline (RealtimeSTT)", "Runs on this computer. Install the ~290 MB models later in Power Up → STT.", False),
    ("groq-stt", "Groq Whisper", "Sub-second cloud transcription.", True),
    ("gemini-stt", "Gemini", "Google's multimodal speech recognition.", True),
)
_TOOL_CHOICES = (
    ("classifier", "Query classifier", "Routes each message to the right tool. Optional: local rules work without it.", ("cohere",)),
    ("realtime_search", "Web search", "Live results for questions about today.", ("tavily",)),
    ("screen_analysis", "Screen analysis", "Describes what is on your screen when you ask.", ("gemini", "openai", "openrouter", "groq")),
    ("automation", "Automation", "Plans multi-step actions on your computer.", ("groq", "gemini", "xkiro", "openrouter", "openai", "cohere")),
)


def _key_option(provider_id: str) -> dict[str, Any]:
    env_var = key_env_for(provider_id)
    return {
        "id": provider_id,
        "name": PROVIDER_NAMES.get(provider_id, provider_id),
        "env_var": env_var or "",
        "needs_key": bool(env_var),
        "configured": key_configured(provider_id) if env_var else True,
        "key_url": KEY_URLS.get(provider_id.split("-")[0], ""),
    }


def setup_catalog() -> dict[str, Any]:
    """Provider choices for the setup screens, with key status (booleans only)."""

    models: dict[str, str] = {}
    try:
        from Nexus import nexus_registry

        for info in nexus_registry.get_all_providers_info():
            models[info.id] = info.current_model or info.default_model
    except Exception:  # the registry is optional for this listing
        log.debug("setup: Nexus registry unavailable for the catalog", exc_info=True)

    llm = [{**_key_option(pid), "description": desc, "default_model": models.get(pid, "")} for pid, desc in _LLM_CHOICES]
    tts = [{**_key_option(pid), "name": name, "description": desc, "needs_key": needs_key,
            "configured": key_configured(pid) if needs_key else True} for pid, name, desc, needs_key in _TTS_CHOICES]
    stt = [{**_key_option(pid), "name": name, "description": desc, "needs_key": needs_key,
            "configured": key_configured(pid) if needs_key else True} for pid, name, desc, needs_key in _STT_CHOICES]
    tools = [{"id": fn, "name": name, "description": desc, "providers": [_key_option(p) for p in providers]}
             for fn, name, desc, providers in _TOOL_CHOICES]
    return {"llm": llm, "tts": tts, "stt": stt, "tools": tools}


def active_providers() -> dict[str, Any]:
    active: dict[str, Any] = {"llm": "", "tts": "edge-tts", "stt": "realtimestt", "functions": {}}
    try:
        from Nexus import nexus_registry

        active["llm"] = nexus_registry.active_provider_id
    except Exception:
        pass
    try:
        from tts_config import load_config

        cfg = load_config()
        active["tts"] = cfg.get("default_provider") or "edge-tts"
        active["stt"] = (cfg.get("stt") or {}).get("active_provider") or "realtimestt"
    except Exception:
        pass
    try:
        import function_providers

        active["functions"] = {fn: s.get("provider") for fn, s in function_providers.public_settings().items()}
    except Exception:
        pass
    return active


def apply_setup_choice(category: str, provider_id: str, *, key: str | None = None,
                       model: str | None = None, function: str | None = None) -> str | None:
    """One setup step: optionally save the provider's key, then activate it.

    Returns an advisory message (for example about the model), if any.
    """

    provider_id = (provider_id or "").strip().lower()
    choices = {
        "llm": {pid for pid, _ in _LLM_CHOICES},
        "tts": {pid for pid, *_ in _TTS_CHOICES},
        "stt": {pid for pid, *_ in _STT_CHOICES},
    }
    if category in choices:
        if provider_id not in choices[category]:
            raise SetupError("unknown_provider", "That provider is not available here.")
    elif category in ("classifier", "function"):
        tool = next((t for t in _TOOL_CHOICES if t[0] == (function or "classifier")), None)
        if tool is None or provider_id not in tool[3]:
            raise SetupError("unknown_provider", "That provider is not available for this tool.")
    else:
        raise SetupError("invalid_category", "Unknown setup step.")

    if key and key.strip():
        if not key_env_for(provider_id):
            raise SetupError("no_key_needed", "This provider doesn't use an API key.")
        save_provider_keys({provider_id: key})
    elif key_env_for(provider_id) and not key_configured(provider_id):
        raise SetupError("missing_api_key", "Paste the API key for this provider, or skip this step.")

    advisory = None
    if category == "llm":
        advisory = set_llm_provider(provider_id, model)
    elif category == "tts":
        set_tts_provider(provider_id, make_active=True, online_enabled=True)
    elif category == "stt":
        set_stt_provider(provider_id, make_active=True, online_enabled=True)
    elif category == "function" and function != "classifier":
        import function_providers

        try:
            function_providers.save(function or "", {"provider": provider_id})
        except function_providers.FunctionError as exc:
            raise SetupError("invalid_provider", str(exc))
    return advisory
