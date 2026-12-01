"""Small JSON/bytes HTTP helpers for the network providers.

Built on ``urllib`` so a provider module never adds a dependency of its own.
Every failure becomes a :class:`ProviderError` whose message is the service's
own complaint when it sent one, because that text is what the interface shows.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from tts_providers.base import ProviderError

DEFAULT_TIMEOUT = 90.0

# Statuses that mean "slow down", not "your request was malformed". 420 is
# what ElevenLabs returns when a free-tier account exceeds its allowance;
# 429 is the standard equivalent the other services use.
THROTTLE_CODES = frozenset({420, 429})

THROTTLE_HINT = (
    "The service is throttling this account, not rejecting the request. "
    "Wait for the quota to reset (free credits refresh on the provider's "
    "billing cycle) or space the requests out, then try again."
)


def _describe(error: urllib.error.HTTPError, body: bytes) -> str:
    """Pull the most useful sentence out of an error response."""

    text = body.decode("utf-8", errors="replace").strip()
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        payload = None

    message = ""
    if isinstance(payload, dict):
        detail = payload.get("detail") or payload.get("message") or payload.get("error")
        if isinstance(detail, dict):
            detail = detail.get("message") or detail.get("status")
        if isinstance(detail, list) and detail:
            first = detail[0]
            if isinstance(first, dict):
                detail = first.get("msg") or first.get("message")
        if detail:
            message = str(detail)

    if not message:
        message = text[:300] or str(error.reason)

    described = f"HTTP {error.code}: {message}"
    if error.code in THROTTLE_CODES:
        described = f"{described} — {THROTTLE_HINT}"
    return described


def _open(request: urllib.request.Request, timeout: float) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        body = b""
        try:
            body = error.read()
        except Exception:
            pass
        raise ProviderError(_describe(error, body)) from error
    except urllib.error.URLError as error:
        raise ProviderError(f"Could not reach the service: {error.reason}") from error
    except TimeoutError as error:
        raise ProviderError("The service did not answer in time.") from error


def get_json(url: str, headers: dict[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT) -> Any:
    request = urllib.request.Request(url, method="GET")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    raw = _open(request, timeout)
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        raise ProviderError("The service returned a response that is not JSON.") from error


def post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    raw = _open(request, timeout)
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        # Some endpoints answer a binary request with JSON and a JSON request
        # with bytes; hand back the raw payload and let the caller decide.
        return {"raw": raw}


def post_bytes(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "audio/mpeg, audio/wav, audio/ogg, */*")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    return _open(request, timeout)

