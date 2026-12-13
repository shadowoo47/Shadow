"""Per-function provider settings (jarvis port).

Each Shadow *function* — classifier, automation, screen analysis, realtime
search — can use its own provider, model and API key.
Non-secret settings live in ``config.json["functions"][<fn>]``::

    {"provider": "groq", "model": "llama-3.3-70b-versatile",
     "realtime": false, "tts": "shadow", "stt": "shadow"}

Keys live in ``.env.local`` (read through ``app_config``): a per-function key
(``FN_<FUNCTION>_API_KEY``) wins over the provider's shared key (for example
``GROQ_API_KEY``), so two keys from the same provider (one for automation,
one for the classifier) never collide.

Keys are never logged, returned to the UI, or put in model context.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx

import app_config

logger = logging.getLogger("shadow.functions")

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
TIMEOUT_S = float(os.environ.get("SHADOW_FUNCTION_TIMEOUT", "40"))

#: Providers with an OpenAI-compatible chat endpoint (URLs from app_config).
OPENAI_COMPAT = ("groq", "xkiro", "openrouter", "openai", "xai", "nvidia")

#: What each function may use, and its defaults.
FUNCTIONS: dict[str, dict[str, Any]] = {
    "classifier": {
        "label": "Query-Classifier",
        "providers": ["local", "cohere", "xkiro", "groq", "gemini", "openrouter", "openai"],
        "default": {"provider": "local", "model": ""},
        "models": {"cohere": "command-a-03-2025", "groq": "llama-3.3-70b-versatile",
                   "xkiro": "gpt-4o-mini", "gemini": "gemini-2.5-flash",
                   "openrouter": "openai/gpt-4o-mini", "openai": "gpt-4o-mini"},
    },
    "automation": {
        "label": "Automation",
        "providers": ["groq", "gemini", "xkiro", "openrouter", "openai", "cohere"],
        "default": {"provider": "groq", "model": ""},
        "models": {"groq": "llama-3.3-70b-versatile", "gemini": "gemini-2.5-flash",
                   "xkiro": "gpt-4o-mini", "openrouter": "openai/gpt-4o-mini",
                   "openai": "gpt-4o-mini", "cohere": "command-a-03-2025"},
    },
    "screen_analysis": {
        "label": "Screen-Analysis",
        "providers": ["gemini", "openai", "openrouter", "groq"],
        "default": {"provider": "gemini", "model": "", "realtime": False,
                    "tts": "shadow", "stt": "shadow"},
        "models": {"gemini": "gemini-2.5-flash", "openai": "gpt-4o-mini",
                   "openrouter": "google/gemini-2.5-flash",
                   "groq": "meta-llama/llama-4-scout-17b-16e-instruct"},
    },
    "realtime_search": {
        "label": "Realtime-Search",
        "providers": ["tavily"],
        "default": {"provider": "tavily", "model": ""},
        "models": {"tavily": "basic"},
    },
}




class FunctionError(RuntimeError):
    """A function provider failed. The message is safe to show (no keys)."""


def _read_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_config(data: dict) -> None:
    # Never persist keys here: strip any legacy per-function api_key first.
    for block in (data.get("functions") or {}).values():
        if isinstance(block, dict):
            block.pop("api_key", None)
    data.pop("api_keys", None)
    CONFIG_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _own_key(fn: str) -> str:
    name = app_config.FUNCTION_KEY_ENV.get(fn)
    return app_config.secret(name) if name else ""


def settings(fn: str) -> dict:
    """Resolved settings for one function (includes the key — server-side only)."""

    spec = FUNCTIONS[fn]
    cfg = _read_config()
    stored = ((cfg.get("functions") or {}).get(fn) or {})
    out = dict(spec["default"])
    out.update({k: v for k, v in stored.items() if v not in (None, "")})
    provider = out.get("provider") or spec["default"]["provider"]
    if provider not in spec["providers"]:
        provider = spec["default"]["provider"]
    out["provider"] = provider
    out["model"] = out.get("model") or spec["models"].get(provider, "")
    out.pop("api_key", None)
    out["api_key"] = _own_key(fn) or app_config.provider_key(provider)
    return out


def public_settings() -> dict:
    """Every function's settings for the UI: keys reduced to a has-key flag."""

    result = {}
    for fn, spec in FUNCTIONS.items():
        s = settings(fn)
        result[fn] = {
            "label": spec["label"],
            "providers": spec["providers"],
            "default_models": spec["models"],
            "provider": s["provider"],
            "model": s["model"],
            "has_key": bool(s["api_key"]) or s["provider"] == "local",
            "has_own_key": bool(_own_key(fn)),
            "realtime": bool(s.get("realtime", False)),
            "tts": s.get("tts", "shadow"),
            "stt": s.get("stt", "shadow"),
        }
    return result


def save(fn: str, patch: dict) -> dict:
    """Persist a function's settings. An empty api_key leaves the old one.

    The key goes to .env.local (FN_<FUNCTION>_API_KEY); everything else to
    config.json.
    """

    if fn not in FUNCTIONS:
        raise FunctionError(f"Unknown function: {fn}")
    spec = FUNCTIONS[fn]
    cfg = _read_config()
    block = cfg.setdefault("functions", {}).setdefault(fn, {})
    provider = patch.get("provider")
    if provider is not None:
        if provider not in spec["providers"]:
            raise FunctionError(f"{provider} is not available for {spec['label']}.")
        block["provider"] = provider
    model = patch.get("model")
    if isinstance(model, str):
        block["model"] = model.strip()[:200]
    for k in ("realtime",):
        if k in patch and patch[k] is not None:
            block[k] = bool(patch[k])
    for k in ("tts", "stt"):
        if isinstance(patch.get(k), str):
            block[k] = patch[k].strip()[:40]
    key = patch.get("api_key")
    env_name = app_config.FUNCTION_KEY_ENV[fn]
    try:
        if isinstance(key, str) and key.strip():
            app_config.save_secrets({env_name: key.strip()})
        if patch.get("clear_key"):
            app_config.save_secrets({env_name: ""})
    except app_config.SecretValueError as exc:
        raise FunctionError(str(exc)) from None
    _write_config(cfg)
    return public_settings()[fn]


# ---- Calling providers -------------------------------------------------

def chat_once(fn: str, system: str, user: str, *, image_b64: str | None = None,
              mime: str = "image/png", max_tokens: int = 600,
              temperature: float = 0.4) -> str:
    """One non-streaming completion through a function's provider."""

    s = settings(fn)
    provider, model, key = s["provider"], s["model"], s["api_key"]
    if provider == "local":
        raise FunctionError("This function is set to local.")
    if not key:
        raise FunctionError(f"No API key set for {FUNCTIONS[fn]['label']} ({provider}).")
    try:
        return _call(provider, model, key, system, user, image_b64, mime, max_tokens, temperature)
    except httpx.TransportError:
        pass  # one retry: a dropped connection is usually transient
    try:
        return _call(provider, model, key, system, user, image_b64, mime, max_tokens, temperature)
    except FunctionError:
        raise
    except httpx.HTTPStatusError as exc:
        raise FunctionError(f"{provider} returned HTTP {exc.response.status_code}.") from None
    except Exception as exc:  # network etc. — never echo request bodies
        raise FunctionError(f"{provider} request failed: {type(exc).__name__}.") from None


def _call(provider, model, key, system, user, image_b64, mime, max_tokens, temperature) -> str:
    if provider == "gemini":
        return _gemini(model, key, system, user, image_b64, mime, max_tokens, temperature)
    if provider == "cohere":
        if image_b64:
            raise FunctionError("Cohere cannot read images.")
        return _cohere(model, key, system, user, max_tokens, temperature)
    if provider in OPENAI_COMPAT:
        return _openai(app_config.provider_url(provider), model, key, system, user,
                       image_b64, mime, max_tokens, temperature)
    raise FunctionError(f"Provider {provider} is not supported for this function.")


def _openai(base, model, key, system, user, image_b64, mime, max_tokens, temperature) -> str:
    content: Any = user
    if image_b64:
        content = [{"type": "text", "text": user},
                   {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}"}}]
    r = httpx.post(f"{base}/chat/completions",
                   headers={"Authorization": f"Bearer {key}"},
                   json={"model": model, "max_tokens": max_tokens, "temperature": temperature,
                         "messages": [{"role": "system", "content": system},
                                      {"role": "user", "content": content}]},
                   timeout=TIMEOUT_S)
    r.raise_for_status()
    return (r.json()["choices"][0]["message"].get("content") or "").strip()


def _cohere(model, key, system, user, max_tokens, temperature) -> str:
    r = httpx.post(f"{app_config.provider_url('cohere')}/v2/chat",
                   headers={"Authorization": f"Bearer {key}"},
                   json={"model": model, "max_tokens": max_tokens, "temperature": temperature,
                         "messages": [{"role": "system", "content": system},
                                      {"role": "user", "content": user}]},
                   timeout=TIMEOUT_S)
    r.raise_for_status()
    parts = r.json().get("message", {}).get("content", []) or []
    return "".join(p.get("text", "") for p in parts).strip()


def _gemini(model, key, system, user, image_b64, mime, max_tokens, temperature) -> str:
    parts: list = [{"text": user}]
    if image_b64:
        parts.append({"inline_data": {"mime_type": mime, "data": image_b64}})
    gen: dict = {"maxOutputTokens": max_tokens, "temperature": temperature}
    if "flash" in model:  # pro models cannot switch thinking off
        gen["thinkingConfig"] = {"thinkingBudget": 0}
    r = httpx.post(
        f"{app_config.provider_url('gemini')}/models/{model}:generateContent",
        headers={"x-goog-api-key": key},
        json={"system_instruction": {"parts": [{"text": system}]},
              "contents": [{"role": "user", "parts": parts}],
              # 2.5 models "think" by default and the thinking tokens eat the
              # output budget — answers came back cut mid-sentence.
              "generationConfig": gen},
        timeout=TIMEOUT_S)
    r.raise_for_status()
    cands = r.json().get("candidates") or []
    if not cands:
        raise FunctionError("Gemini returned no answer.")
    return "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", [])).strip()


def tavily_search(query: str, n: int = 5) -> list[dict]:
    """Tavily search. Returns [] when no key is set or on any failure."""

    s = settings("realtime_search")
    if not s["api_key"]:
        return []
    try:
        r = httpx.post(f"{app_config.provider_url('tavily')}/search",
                       headers={"Authorization": f"Bearer {s['api_key']}"},
                       json={"query": query, "max_results": n,
                             "search_depth": s["model"] if s["model"] in ("basic", "advanced") else "basic"},
                       timeout=4)  # leaves room for the fallbacks
        if r.status_code != 200:
            return []
        return [{"title": x.get("title", ""), "snippet": (x.get("content") or "")[:400],
                 "url": x.get("url", "")} for x in r.json().get("results", [])[:n]]
    except Exception as exc:
        logger.debug("tavily failed: %s", type(exc).__name__)
        return []


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")
