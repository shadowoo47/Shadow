"""HTTP routes for Power Up and the first-run setup (logic: ``powerup.py``).

First-run setup — ``/api/setup/*``
    GET  /api/setup/status          public; details only inside the setup window
    POST /api/setup/provider        save a provider key and activate it (one step)
    POST /api/setup/supabase        verify + save the Supabase project, or skip it
    POST /api/setup/stage           go back to the provider steps
    POST /api/setup/system-prompt   save (or keep) the AI system prompt
    POST /api/setup/complete        finish setup (local mode: pairs this browser)
    GET  /api/setup/supabase-sql    the database SQL to run in Supabase

    Until setup is finished these routes also accept callers WITHOUT
    credentials, but only from the computer running Shadow (see
    ``security.setup_window_open``). Once finished, every write here is
    refused and the settings move to Power Up.

Power Up (always authenticated)
    GET/POST /api/credentials               provider API keys
    GET/POST /api/powerup/supabase          the Supabase project (or local mode)
    GET/POST /api/powerup/system-prompt     the AI system prompt

Refusals use the coded envelope ``{"ok": false, "detail", "error": {"code",
"message"}}``; the dashboard shows its own wording for each code
(Frontend/src/lib/errors.ts). Submitted values are never echoed.
"""

from __future__ import annotations

import functools
import logging
from typing import Any, Callable, Literal

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

import app_config
import powerup
import security

log = logging.getLogger("shadow.powerup.api")

router = APIRouter()

_ID = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"


class CredentialsBody(BaseModel):
    keys: dict[str, str] = Field(max_length=20)


class SetupProviderBody(BaseModel):
    category: Literal["llm", "tts", "stt", "classifier", "function"]
    provider_id: str = Field(max_length=40, pattern=_ID)
    function: str | None = Field(default=None, max_length=40, pattern=_ID)
    key: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, max_length=200)


class SupabaseBody(BaseModel):
    url: str = Field(default="", max_length=300)
    publishable_key: str = Field(default="", max_length=4096)
    #: Setup: continue without accounts (local mode).
    skip: bool = False


class PowerUpSupabaseBody(BaseModel):
    url: str = Field(default="", max_length=300)
    publishable_key: str = Field(default="", max_length=4096)
    #: Power Up: stop using Supabase and switch to local mode.
    disable: bool = False


class SetupStageBody(BaseModel):
    stage: Literal["providers"]


class SystemPromptBody(BaseModel):
    text: str = Field(default="", max_length=app_config.SYSTEM_PROMPT_MAX_CHARS + 5000)
    #: Setup: keep the prompt that is already configured.
    keep: bool = False


def _coded(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn refusals into the coded error envelope."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except powerup.SetupError as exc:
            return security.error_response(exc.status, exc.code, exc.message)
        except app_config.ConfigValueError as exc:
            return security.error_response(422, exc.code, str(exc))
        except OSError:
            log.exception("powerup: could not save")
            return security.error_response(500, "save_failed", "Could not save the settings on the server.")

    return wrapper


def _signed_in(request: Request) -> bool:
    return security.current_user(request).get("kind") in ("user", "service")


def _require_setup_open() -> None:
    if powerup.setup_complete():
        raise powerup.SetupError("setup_complete", "Setup is already finished. Change settings in Power Up instead.", 409)


def _require_signed_in(request: Request, what: str) -> None:
    # 403, not 401: "sign in first" must not look like an expired session.
    if powerup.auth_mode() == "supabase" and not _signed_in(request):
        raise powerup.SetupError("sign_in_first", f"Sign in first, then {what}.", 403)


def _invalidate_tts() -> None:
    try:
        from tts_providers import registry as tts_registry

        tts_registry.invalidate()
    except Exception:
        log.debug("powerup: TTS registry not invalidated", exc_info=True)


def _status(request: Request) -> dict[str, Any]:
    state = powerup.setup_state()
    window = security.setup_window_open(request.scope)
    detail = window
    if not detail:
        # A public route: signed-in callers are recognised here, not by the middleware.
        try:
            security.authenticate({k.lower(): v for k, v in request.headers.items()})
            detail = True
        except security.AuthError:
            detail = False
    payload: dict[str, Any] = {
        "complete": state["complete"],
        "stage": state["stage"],
        "auth_mode": powerup.auth_mode(),
        "supabase": powerup.supabase_public_config(),
        "default_username": app_config.default_username(),
        "site_url": app_config.site_url(),
        "setup_open": window,
    }
    if detail and not state["complete"]:
        payload["catalog"] = powerup.setup_catalog()
        payload["active"] = powerup.active_providers()
        payload["system_prompt"] = powerup.system_prompt_info()
    return payload


# ---------------------------------------------------------------------------
# First-run setup
# ---------------------------------------------------------------------------


@router.get("/setup/status")
def setup_status(request: Request) -> Any:
    return _status(request)


@router.post("/setup/provider")
@_coded
def setup_provider(body: SetupProviderBody, request: Request) -> Any:
    _require_setup_open()
    advisory = powerup.apply_setup_choice(body.category, body.provider_id, key=body.key,
                                          model=body.model, function=body.function)
    _invalidate_tts()
    return {**_status(request), "advisory": advisory or ""}


@router.post("/setup/supabase")
@_coded
def setup_supabase(body: SupabaseBody, request: Request) -> Any:
    _require_setup_open()
    checks: dict[str, bool] = {}
    if body.skip:
        powerup.clear_supabase()
        powerup.set_stage("persona")
    else:
        checks = powerup.save_supabase(body.url, body.publishable_key)
        powerup.set_stage("account")
    return {**_status(request), "checks": checks}


@router.post("/setup/stage")
@_coded
def setup_stage(body: SetupStageBody, request: Request) -> Any:
    _require_setup_open()
    powerup.set_stage(body.stage)
    return _status(request)


@router.post("/setup/system-prompt")
@_coded
def setup_system_prompt(body: SystemPromptBody, request: Request) -> Any:
    _require_setup_open()
    _require_signed_in(request, "add the system prompt")
    if body.keep:
        if not powerup.system_prompt_info()["configured"]:
            raise powerup.SetupError("system_prompt_empty", "Paste a system prompt first.")
    else:
        powerup.save_system_prompt(body.text)
    return _status(request)


@router.post("/setup/complete")
@_coded
def setup_complete(request: Request) -> Any:
    _require_setup_open()
    if powerup.setup_state()["stage"] == "providers":
        raise powerup.SetupError("setup_step_pending", "Choose whether to use Supabase sign-in first.", 409)
    _require_signed_in(request, "finish setup")
    if not powerup.system_prompt_info()["configured"]:
        raise powerup.SetupError("system_prompt_empty", "Paste a system prompt first.", 409)
    mode = powerup.auth_mode()
    powerup.mark_complete()
    payload = _status(request)
    if mode == "local":
        # Pair the browser that finished setup (setup window or signed-in caller).
        payload["local_token"] = security.POLICY.token
    return payload


@router.get("/setup/supabase-sql", response_class=PlainTextResponse)
@_coded
def setup_supabase_sql() -> Any:
    return PlainTextResponse(powerup.migration_sql())


# ---------------------------------------------------------------------------
# Power Up (authenticated)
# ---------------------------------------------------------------------------


@router.get("/credentials")
def get_credentials() -> Any:
    return powerup.credential_status()


@router.post("/credentials")
@_coded
def save_credentials(body: CredentialsBody) -> Any:
    """Save provider keys server-side in .env.local (never config.json).

    Keys are validated, written atomically, applied to this process at once,
    and never echoed back: the response only says which are set.
    """
    powerup.save_provider_keys(body.keys)
    _invalidate_tts()
    return powerup.credential_status()


def _supabase_payload() -> dict[str, Any]:
    config = powerup.supabase_public_config()
    return {
        "auth_mode": powerup.auth_mode(),
        "configured": config is not None,
        "url": (config or {}).get("url", ""),
        "publishable_key": (config or {}).get("publishable_key", ""),
    }


@router.get("/powerup/supabase")
def powerup_supabase() -> Any:
    return _supabase_payload()


@router.post("/powerup/supabase")
@_coded
def powerup_save_supabase(body: PowerUpSupabaseBody) -> Any:
    checks: dict[str, bool] = {}
    if body.disable:
        powerup.clear_supabase()
    else:
        checks = powerup.save_supabase(body.url, body.publishable_key)
    payload = {**_supabase_payload(), "checks": checks}
    if payload["auth_mode"] == "local":
        # The caller is authenticated; hand over the local access token so this
        # browser stays signed in once Supabase sessions stop being accepted.
        payload["local_token"] = security.POLICY.token
    return payload


@router.get("/powerup/system-prompt")
def powerup_system_prompt() -> Any:
    return {"text": app_config.system_prompt(), **powerup.system_prompt_info()}


@router.post("/powerup/system-prompt")
@_coded
def powerup_save_system_prompt(body: SystemPromptBody) -> Any:
    info = powerup.save_system_prompt(body.text)
    return {"text": app_config.system_prompt(), **info}
