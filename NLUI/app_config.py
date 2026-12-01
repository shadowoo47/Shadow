"""Central configuration for the Shadow backend.

Every API key, API endpoint, the default username and the AI system prompt
come from the environment, read through this one module:

* real process environment variables win;
* then ``.env.local`` at the project root (gitignored — your real values);
* then ``.env`` at the project root (optional shared defaults).

``config.json`` holds only non-sensitive settings (selected providers, models,
voices, UI state). Secrets are never written there, never logged and never
returned to the browser; the dashboard only learns whether a key is set.

The only values the browser may ever see are the Supabase URL and its
publishable (anon) key (``VITE_SUPABASE_URL`` / ``VITE_SUPABASE_PUBLISHABLE_KEY``).
The server hands them to the dashboard at runtime (``GET /api/setup/status``),
so changing them in the first-run setup or in Power Up needs no rebuild.

Every write into ``.env.local`` goes through :func:`save_secrets` (API keys)
or :func:`save_settings` (Supabase project, system prompt); both are called
only from the Power Up module (``NLUI/powerup.py``).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import stat
import tempfile
import threading
from pathlib import Path
from typing import Iterable, Mapping
from urllib.parse import urlsplit

log = logging.getLogger("shadow.config")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
ENV_LOCAL_FILE = PROJECT_ROOT / ".env.local"

# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

_loaded = False
_load_lock = threading.Lock()
#: Keys that came from the real process environment (never overwritten).
_PROCESS_ENV_KEYS = frozenset(os.environ)

_ENV_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "r": "\r", "t": "\t"}


def _decode_double_quoted(body: str) -> str:
    """Undo the escapes allowed inside a double-quoted dotenv value."""

    return re.sub(r'\\([\\"nrt])', lambda m: _ENV_ESCAPES[m.group(1)], body)


def _encode_env_value(value: str) -> str:
    """Quote a value as ONE physical line that every dotenv parser reads back
    exactly: python-dotenv, Vite's dotenv and the fallback parser below.
    Backslashes, double quotes and line breaks are escaped."""

    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{text}"'


def _closing_quote_re(quote: str) -> re.Pattern[str]:
    # A closing quote is preceded by an EVEN number of backslashes (each pair
    # is one escaped backslash), then optional whitespace and a comment.
    return re.compile(r"(?<!\\)((?:\\\\)*)" + re.escape(quote) + r"\s*(#.*)?$")


def _closes(text: str, quote: str) -> bool:
    return _closing_quote_re(quote).search(text) is not None


def _strip_closing_quote(text: str, quote: str) -> str:
    return _closing_quote_re(quote).sub(lambda m: m.group(1), text, count=1)


def _parse_env_file(path: Path) -> dict[str, str]:
    """Parse a dotenv file. Uses python-dotenv when installed (multiline-safe
    double/single quoted values, ``\\n`` escapes); a small compatible parser
    otherwise so the backend still starts without it."""

    if not path.is_file():
        return {}
    try:
        from dotenv import dotenv_values

        values = dotenv_values(path, interpolate=False)
        return {k: v for k, v in values.items() if k and v is not None}
    except ImportError:
        pass

    out: dict[str, str] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.replace("export ", "", 1).strip()
        value = value.strip()
        if value[:1] in ('"', "'"):
            quote = value[0]
            body = value[1:]
            parts = []
            while not _closes(body, quote):
                parts.append(body)
                if i >= len(lines):
                    body = ""
                    break
                body = lines[i]
                i += 1
            body = _strip_closing_quote(body, quote)
            parts.append(body)
            value = "\n".join(parts)
            if quote == '"':
                value = _decode_double_quoted(value)
        else:
            value = value.split(" #", 1)[0].strip()
        out[key] = value
    return out


def load_env(force: bool = False) -> None:
    """Load ``.env`` then ``.env.local`` into ``os.environ`` (process env wins)."""

    global _loaded
    with _load_lock:
        if _loaded and not force:
            return
        merged: dict[str, str] = {}
        merged.update(_parse_env_file(ENV_FILE))
        merged.update(_parse_env_file(ENV_LOCAL_FILE))
        for key, value in merged.items():
            if key in _PROCESS_ENV_KEYS:
                continue
            os.environ[key] = value
        _loaded = True


load_env()

# --------------------------------------------------------------------------
# Generic accessors
# --------------------------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"^(your[_-]|<|replace[_-]?me|changeme|xxx+|\.\.\.$)", re.I)


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or "").strip() or default


def env_float(name: str, default: float) -> float:
    try:
        return float(env(name) or default)
    except ValueError:
        return default


def is_placeholder(value: str) -> bool:
    value = (value or "").strip()
    return not value or bool(_PLACEHOLDER_RE.search(value))


def secret(name: str) -> str:
    """A secret from the environment, or "" when unset or still a placeholder."""

    value = env(name)
    return "" if is_placeholder(value) else value


# --------------------------------------------------------------------------
# Provider keys and endpoints
# --------------------------------------------------------------------------

#: Provider id -> environment variable holding its API key.
PROVIDER_KEY_ENV: dict[str, str] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "groq": "GROQ_API_KEY",
    "xai": "XAI_API_KEY",
    "xkiro": "XKIRO_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "cohere": "COHERE_API_KEY",
    "elevenlabs": "ELEVENLABS_API_KEY",
    "tavily": "TAVILY_API_KEY",
    # Pocket-TTS voice cloning: the gated kyutai/pocket-tts weights.
    "huggingface": "HF_TOKEN",
}

#: Provider id -> (environment variable, default endpoint). The defaults are
#: the providers' public endpoints; override them in .env.local (for a proxy
#: or a compatible gateway) without touching code.
PROVIDER_URL_ENV: dict[str, tuple[str, str]] = {
    "openai": ("OPENAI_API_URL", "https://api.openai.com/v1"),
    "anthropic": ("ANTHROPIC_API_URL", "https://api.anthropic.com/v1"),
    "groq": ("GROQ_API_URL", "https://api.groq.com/openai/v1"),
    "xai": ("XAI_API_URL", "https://api.x.ai/v1"),
    "xkiro": ("XKIRO_API_URL", "https://api.xkiro.com/v1"),
    "openrouter": ("OPENROUTER_API_URL", "https://openrouter.ai/api/v1"),
    "nvidia": ("NVIDIA_API_URL", "https://integrate.api.nvidia.com/v1"),
    "cohere": ("COHERE_API_URL", "https://api.cohere.com"),
    "gemini": ("GEMINI_API_URL", "https://generativelanguage.googleapis.com/v1beta"),
    "elevenlabs": ("ELEVENLABS_API_URL", "https://api.elevenlabs.io/v1"),
    "tavily": ("TAVILY_API_URL", "https://api.tavily.com"),
    "ollama": ("OLLAMA_HOST", "http://127.0.0.1:11434"),
}

#: Older variable names still honoured so existing setups keep working.
_URL_ALIASES = {"XKIRO_API_URL": ("XKIRO_BASE_URL",)}

#: Per-function override keys (Power Up function tabs).
FUNCTION_KEY_ENV: dict[str, str] = {
    "classifier": "FN_CLASSIFIER_API_KEY",
    "automation": "FN_AUTOMATION_API_KEY",
    "screen_analysis": "FN_SCREEN_ANALYSIS_API_KEY",
    "realtime_search": "FN_REALTIME_SEARCH_API_KEY",
}


def provider_key(provider_id: str) -> str:
    name = PROVIDER_KEY_ENV.get((provider_id or "").lower())
    return secret(name) if name else ""


def provider_url(provider_id: str) -> str:
    name, default = PROVIDER_URL_ENV[(provider_id or "").lower()]
    value = env(name)
    for alias in _URL_ALIASES.get(name, ()):
        value = value or env(alias)
    value = value or default
    if not re.match(r"^https?://", value):
        log.warning("config: %s is not an http(s) URL; using the default", name)
        value = default
    return value.rstrip("/")


# --------------------------------------------------------------------------
# Identity: default username and the AI system prompt
# --------------------------------------------------------------------------

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")
_FALLBACK_USERNAME = "sir"


def default_username() -> str:
    value = env("DEFAULT_USERNAME")
    return value if USERNAME_RE.match(value) else _FALLBACK_USERNAME


def safe_username(value: str | None) -> str:
    """A validated username (letters, digits, underscore, 3-20 chars) or the default.

    Strict validation also keeps the name from smuggling instructions into
    the system prompt."""

    value = (value or "").strip()
    return value if USERNAME_RE.match(value) else default_username()


_ADDRESS_RE = re.compile(r"(?<![A-Za-z'])(sir|Sir|SIR)(?=\s*(?:[.,!?;:\u2026)\]]|$))")


def address(text: str, username: str | None) -> str:
    """Swap the butler's "sir" for the user's name in a spoken line.

    Only the form of address is replaced ("Opening Spotify, sir." /
    "Sir, ..."): "sir" must be followed by punctuation or the end of the
    text, so names like "Sir Isaac Newton" are left alone.
    """

    name = safe_username(username)
    if not text or name.lower() == "sir":
        return text

    def _sub(m: re.Match) -> str:
        word = m.group(1)
        if word[0].isupper() and name[0].islower():
            return name[0].upper() + name[1:]
        return name

    return _ADDRESS_RE.sub(_sub, text)


def system_prompt() -> str:
    """The behavioural system prompt (persona) from SYSTEM_PROMPT.

    Multiline values work in .env.local inside double quotes (with ``\\n``
    escapes or real line breaks). A value set in the process environment with
    literal ``\\n`` sequences is unescaped too.
    """

    value = os.environ.get("SYSTEM_PROMPT", "")
    if "\\n" in value and "\n" not in value:
        value = value.replace("\\n", "\n")
    return value.strip()


# --------------------------------------------------------------------------
# Supabase (authentication)
# --------------------------------------------------------------------------


def supabase_url() -> str:
    return (env("SUPABASE_URL") or env("VITE_SUPABASE_URL")).rstrip("/")


def supabase_public_key() -> str:
    """The publishable (or legacy anon) key: public by design, used as ``apikey``."""

    return (
        env("SUPABASE_PUBLISHABLE_KEY")
        or env("SUPABASE_ANON_KEY")
        or env("VITE_SUPABASE_PUBLISHABLE_KEY")
        or env("VITE_SUPABASE_ANON_KEY")
    )


def supabase_jwt_secret() -> str:
    """Legacy HS256 JWT secret (optional; projects on signing keys use JWKS)."""

    return secret("SUPABASE_JWT_SECRET")


def site_url() -> str:
    """Public URL of the dashboard for auth redirects ("" = the address it is opened from)."""

    value = (env("SHADOW_SITE_URL") or env("VITE_SITE_URL")).rstrip("/")
    return value if re.match(r"^https?://[^\s/]+$", value) else ""


def allowed_emails() -> frozenset[str]:
    raw = env("SHADOW_ALLOWED_EMAILS")
    return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())


def allowed_origins() -> list[str]:
    """Browser origins allowed to call the API (CORS + CSRF origin check)."""

    raw = env("SHADOW_ALLOWED_ORIGINS")
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()] if raw else []
    defaults = ["http://localhost:8443", "http://127.0.0.1:8443", "http://localhost:7860", "http://127.0.0.1:7860"]
    dev = env("NLUI_DEV_ORIGIN")
    if dev:
        defaults.append(dev.rstrip("/"))
    return sorted(set(origins or defaults))


# --------------------------------------------------------------------------
# Writing to .env.local (Power Up and the first-run setup only)
# --------------------------------------------------------------------------

_SECRET_VALUE_RE = re.compile(r"^[A-Za-z0-9._\-~+/=:@]{8,512}$")
_write_lock = threading.Lock()


def writable_secret_names() -> frozenset[str]:
    return frozenset(PROVIDER_KEY_ENV.values()) | frozenset(FUNCTION_KEY_ENV.values())


class ConfigValueError(ValueError):
    """A submitted value failed validation (the message never contains the value).

    ``code`` is a stable machine code the dashboard maps to its own wording.
    """

    def __init__(self, message: str, code: str = "validation") -> None:
        super().__init__(message)
        self.code = code


class SecretValueError(ConfigValueError):
    """A submitted API key failed validation."""


def _assignment_spans(lines: list[str]) -> dict[str, tuple[int, int]]:
    """Map KEY -> (first line, last line) for every assignment, multiline aware."""

    spans: dict[str, tuple[int, int]] = {}
    i = 0
    while i < len(lines):
        raw = lines[i]
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", raw)
        if not m:
            i += 1
            continue
        key, value = m.group(1), m.group(2)
        start = i
        if value[:1] in ('"', "'"):
            quote = value[0]
            rest = value[1:]
            while not _closes(rest, quote) and i + 1 < len(lines):
                i += 1
                rest = lines[i]
        spans[key] = (start, i)
        i += 1
    return spans


def save_secrets(updates: Mapping[str, str]) -> list[str]:
    """Persist API keys to ``.env.local`` (server side) and apply them now.

    An empty value removes the key. Returns the names that changed. Raises
    ``SecretValueError`` for unknown names or malformed values.
    """

    allowed = writable_secret_names()
    clean: dict[str, str] = {}
    for name, value in updates.items():
        if name not in allowed:
            raise SecretValueError(f"{name} cannot be set from the dashboard.")
        value = (value or "").strip()
        if value and not _SECRET_VALUE_RE.match(value):
            raise SecretValueError(f"The value for {name} contains characters an API key never has.", "api_key_invalid")
        clean[name] = value
    return _write_env(clean)


# -- Non-secret settings: the Supabase project and the system prompt ----------

SYSTEM_PROMPT_MAX_CHARS = 20000

#: Older spellings cleared whenever the Supabase settings are saved, so the
#: values from setup / Power Up are the ones in effect.
_SETTING_ALIASES: dict[str, tuple[str, ...]] = {
    "VITE_SUPABASE_URL": ("SUPABASE_URL",),
    "VITE_SUPABASE_PUBLISHABLE_KEY": ("SUPABASE_PUBLISHABLE_KEY", "SUPABASE_ANON_KEY", "VITE_SUPABASE_ANON_KEY"),
}

_JWT_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def clean_supabase_url(value: str | None) -> str:
    """``https://<ref>.supabase.co`` (or a self-hosted origin); "" clears it."""

    value = (value or "").strip()
    if not value:
        return ""
    if len(value) > 200:
        raise ConfigValueError("That Supabase URL is too long.", "supabase_url_invalid")
    parts = urlsplit(value)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" and not (parts.scheme == "http" and host in _LOCAL_HOSTS):
        raise ConfigValueError("The Supabase URL must start with https:// (for example https://your-project.supabase.co).",
                               "supabase_url_invalid")
    path = parts.path.rstrip("/")
    if not host or parts.username or parts.password or parts.query or parts.fragment or path not in ("", "/rest/v1", "/auth/v1"):
        raise ConfigValueError("Use the project URL only, like https://your-project.supabase.co.", "supabase_url_invalid")
    return f"{parts.scheme}://{parts.netloc.lower()}"


def _jwt_role(token: str) -> str:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return str(json.loads(base64.urlsafe_b64decode(payload)).get("role") or "")
    except (ValueError, IndexError, AttributeError):
        return ""


def clean_supabase_key(value: str | None) -> str:
    """The publishable key (``sb_publishable_…``) or a legacy anon JWT; "" clears it.

    Secret / service-role keys are refused: this value is sent to browsers."""

    value = (value or "").strip()
    if not value:
        return ""
    if value.startswith("sb_secret_"):
        raise ConfigValueError("That is a secret key. Shadow needs the publishable key (sb_publishable_…); "
                               "a secret key must never reach a browser.", "supabase_secret_key")
    if re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]{10,200}", value):
        return value
    if len(value) < 4096 and _JWT_RE.match(value):
        role = _jwt_role(value)
        if role == "anon":
            return value
        if role == "service_role":
            raise ConfigValueError("That is the service-role key. Use the anon (public) key instead; "
                                   "the service-role key must never reach a browser.", "supabase_secret_key")
    raise ConfigValueError("That doesn't look like a Supabase publishable key. Copy the one that starts with "
                           "sb_publishable_ (or the legacy anon key).", "supabase_key_invalid")


def clean_system_prompt(value: str | None) -> str:
    """Normalise line breaks and drop control characters; enforce the size limit."""

    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or (ord(ch) >= 32 and ord(ch) != 127)).strip()
    if len(text) > SYSTEM_PROMPT_MAX_CHARS:
        raise ConfigValueError(f"The system prompt is {len(text):,} characters; the limit is {SYSTEM_PROMPT_MAX_CHARS:,}.",
                               "system_prompt_too_long")
    return text


_SETTING_CLEANERS = {
    "VITE_SUPABASE_URL": clean_supabase_url,
    "VITE_SUPABASE_PUBLISHABLE_KEY": clean_supabase_key,
    "SYSTEM_PROMPT": clean_system_prompt,
}


def save_settings(updates: Mapping[str, str]) -> list[str]:
    """Persist the Supabase project and/or the system prompt to ``.env.local``.

    Multiline values are stored as one escaped line. An empty value removes
    the setting. Raises ``ConfigValueError`` for unknown names or bad values.
    """

    clean: dict[str, str] = {}
    for name, value in updates.items():
        cleaner = _SETTING_CLEANERS.get(name)
        if cleaner is None:
            raise ConfigValueError(f"{name} cannot be set from the dashboard.")
        clean[name] = cleaner(value)
        for alias in _SETTING_ALIASES.get(name, ()):
            if alias not in _PROCESS_ENV_KEYS:  # the real process environment always wins
                clean.setdefault(alias, "")
    return _write_env(clean)


def _write_env(clean: Mapping[str, str]) -> list[str]:
    """Atomically rewrite ``.env.local`` with these assignments (``""`` removes)."""

    if not clean:
        return []

    with _write_lock:
        lines = ENV_LOCAL_FILE.read_text(encoding="utf-8").splitlines() if ENV_LOCAL_FILE.is_file() else []
        for name, value in clean.items():
            spans = _assignment_spans(lines)
            new = [f"{name}={_encode_env_value(value)}"] if value else []
            if name in spans:
                a, b = spans[name]
                lines[a:b + 1] = new
            elif new:
                if lines and lines[-1].strip():
                    lines.append("")
                lines.extend(new)
        text = "\n".join(lines).rstrip("\n") + "\n"
        ENV_LOCAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(ENV_LOCAL_FILE.parent), prefix=".env.local.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            try:
                os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass
            os.replace(tmp, ENV_LOCAL_FILE)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    for name, value in clean.items():
        if value:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)
    log.info("config: updated %s in .env.local", ", ".join(sorted(clean)))
    return sorted(clean)


def configured(names: Iterable[str]) -> dict[str, bool]:
    """Which of these secrets are set (booleans only — safe for the browser)."""

    return {name: bool(secret(name)) for name in names}
