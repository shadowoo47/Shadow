"""Shadow's single, explicit HTTP/WebSocket security model.

Authentication
--------------
Every ``/api`` and ``/ws`` route except a short public list needs ONE of:

* a **Supabase access token** (the signed-in user's session), sent as
  ``Authorization: Bearer <jwt>`` — or, for WebSockets (browsers cannot set
  headers there), as the subprotocol pair ``["shadow-auth", <jwt>]``.
  Tokens are verified on the server against the project's published signing
  keys (JWKS: ES256/RS256), or the legacy HS256 secret when
  ``SUPABASE_JWT_SECRET`` is set, falling back to asking Supabase
  (``/auth/v1/user``). Audience, issuer, expiry and role are checked;
  ``SHADOW_ALLOWED_EMAILS`` can restrict access to specific accounts.
* the **service token** for your own local scripts: ``X-Shadow-Token``
  header (or subprotocols ``["shadow-token", <token>]``). It comes from
  ``SHADOW_API_TOKEN`` or is generated once into ``.runtime/api_token``.

There is no "trusted localhost": any web page in your browser can reach
127.0.0.1, so loopback is not an identity.

Local mode
----------
When no Supabase project is configured (the first-run setup's Supabase step
was skipped), there are no accounts: the browser that finishes setup is
*paired* — it receives the service token as its local access token. Any
other browser must paste that token (``.runtime/api_token``) on the
local-access screen.

First-run setup window
----------------------
Until setup is finished (``.runtime/setup.json``), the ``/api/setup/*``
routes also accept callers without credentials, but only when the request
really comes from this computer: a loopback client address, no non-loopback
``X-Forwarded-For`` hop (the dashboard's dev proxy forwards the real client),
a ``Host`` / ``X-Forwarded-Host`` naming this machine or an allowed origin
(DNS-rebinding defence) and an allowed ``Origin``. Once setup is finished
the window closes for good.

CSRF
----
Credentials travel only in headers (never cookies), which browsers do not
attach to cross-site requests; CORS only allows the configured origins. As
defence in depth, state-changing requests from a browser origin that is not
allowed are refused (``SHADOW_ALLOWED_ORIGINS``; loopback origins are always
allowed). The backend sets no cookies.

Other protections
-----------------
Per-IP and per-user rate limits (stricter on auth and AI routes), request
body limits on every route, security headers (CSP, frame denial, nosniff,
referrer and permissions policies, COOP/CORP, HSTS over HTTPS) and
``Cache-Control: no-store`` on API responses.

Failures never leak internals:
401 unauthenticated / session_expired · 403 forbidden / origin_not_allowed ·
411 length_required · 413 payload_too_large · 429 rate_limited (retry_after).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import JSONResponse

import app_config

log = logging.getLogger("shadow.security")

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"}

# Paths that never need credentials (no secrets, no state change).
PUBLIC_EXACT = {"/api/health", "/api/version", "/api/auth/config", "/api/setup/status",
                "/openapi.json", "/docs", "/redoc", "/favicon.ico"}
PUBLIC_PREFIXES = ("/docs/", "/redoc/")
#: First-run setup routes (anonymous only inside the setup window).
SETUP_PREFIX = "/api/setup/"

# --- request size limits (bytes) -----------------------------------------------
DEFAULT_BODY_LIMIT = 2 * 1024 * 1024
BODY_LIMIT_OVERRIDES = (
    ("/api/stt/transcribe", 30 * 1024 * 1024),
    ("/api/tts/pocket/clone/upload", 27 * 1024 * 1024),  # 25 MB WAV + form overhead
    ("/api/screen/", 8 * 1024 * 1024),       # shared screen frames (JPEG, base64)
)

# --- rate limits (requests per 60 s window) -------------------------------------
RATE_LIMITS = (
    ("/api/auth/", 20),
    ("/api/nexus/chat", 40),
    ("/api/synthesize", 30),
    ("/api/stt/transcribe", 10),
    ("/api/screen/analyze", 20),
    ("/api/classify", 30),
    ("/api/classifier/learning", 120),
    ("/api/credentials", 20),
    ("/api/setup/", 60),
    ("/api/powerup/", 30),
    ("/api/models/download", 10),
    ("/api/tools", 60),
    ("/ws/", 30),  # WebSocket connection attempts
)
RATE_LIMIT_DEFAULT = 240
RATE_WINDOW_S = 60.0
#: Unauthenticated callers get a tighter global budget.
ANON_RATE_LIMIT = 60

_SECRET_KEY_RE = re.compile(r"(key|token|secret|password|credential)", re.I)
_STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ------------------------------------------------------------------------------
# Supabase token verification
# ------------------------------------------------------------------------------


class SupabaseVerifier:
    """Verifies Supabase access tokens; results are cached briefly."""

    CACHE_TTL_S = 60.0
    CACHE_MAX = 512

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._jwks_client: Any = None
        self._jwks_url = ""

    @property
    def configured(self) -> bool:
        return bool(app_config.supabase_url())

    def _issuer(self) -> str:
        return f"{app_config.supabase_url()}/auth/v1"

    def _jwks(self):
        url = f"{self._issuer()}/.well-known/jwks.json"
        if self._jwks_client is None or self._jwks_url != url:
            import jwt  # PyJWT

            self._jwks_client = jwt.PyJWKClient(url, cache_keys=True, lifespan=600, timeout=5)
            self._jwks_url = url
        return self._jwks_client

    def _decode_locally(self, token: str) -> dict[str, Any] | None:
        """Verify signature + claims with PyJWT. ``None`` = cannot decide locally."""

        try:
            import jwt
        except ImportError:
            return None
        options = {"require": ["exp", "sub", "aud"]}
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise AuthError("unauthenticated", "Your session token is not valid.")
        alg = str(header.get("alg") or "")
        try:
            if alg == "HS256":
                key = app_config.supabase_jwt_secret()
                if not key:
                    return None  # legacy project without the secret configured
                return jwt.decode(token, key, algorithms=["HS256"], audience="authenticated",
                                  issuer=self._issuer(), options=options, leeway=30)
            if alg in ("ES256", "RS256", "EdDSA"):
                signing_key = self._jwks().get_signing_key_from_jwt(token)
                return jwt.decode(token, signing_key.key, algorithms=[alg], audience="authenticated",
                                  issuer=self._issuer(), options=options, leeway=30)
        except jwt.ExpiredSignatureError:
            raise AuthError("session_expired", "Your session has expired. Please sign in again.")
        except (jwt.PyJWKClientError, jwt.exceptions.PyJWKError, jwt.exceptions.InvalidAlgorithmError):
            # JWKS unreachable, key not found, or this Python lacks the crypto
            # backend for the key type: let Supabase verify the token instead.
            return None
        except jwt.PyJWTError:
            raise AuthError("unauthenticated", "Your session token is not valid.")
        raise AuthError("unauthenticated", "Your session token uses an unsupported algorithm.")

    def _ask_supabase(self, token: str) -> dict[str, Any]:
        """Last resort: let Supabase validate the token (needs network)."""

        import httpx

        try:
            res = httpx.get(
                f"{self._issuer()}/user",
                headers={"apikey": app_config.supabase_public_key(), "Authorization": f"Bearer {token}"},
                timeout=8,
            )
        except httpx.HTTPError:
            raise AuthError("auth_unavailable", "Could not reach the sign-in service. Check your connection.", 503)
        if res.status_code != 200:
            raise AuthError("unauthenticated", "Your session is no longer valid. Please sign in again.")
        user = res.json()
        return {
            "sub": user.get("id"),
            "email": user.get("email"),
            "role": user.get("role") or "authenticated",
            "is_anonymous": bool(user.get("is_anonymous")),
            "exp": time.time() + self.CACHE_TTL_S,
        }

    def verify(self, token: str) -> dict[str, Any]:
        if not self.configured:
            raise AuthError("auth_not_configured",
                            "Sign-in with Supabase is not set up on this server (Power Up → Sign-in).", 503)
        if not token or token.count(".") != 2 or len(token) > 8192:
            raise AuthError("unauthenticated", "Please sign in to continue.")
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.time()
        with self._lock:
            hit = self._cache.get(digest)
            if hit and hit[0] > now:
                return hit[1]
        claims = self._decode_locally(token)
        if claims is None:
            claims = self._ask_supabase(token)
        if claims.get("role") != "authenticated" or claims.get("is_anonymous"):
            raise AuthError("forbidden", "This account cannot use Shadow.", 403)
        user = {
            "id": str(claims.get("sub") or ""),
            "email": str(claims.get("email") or "").lower(),
            "session_id": str(claims.get("session_id") or ""),
        }
        if not user["id"]:
            raise AuthError("unauthenticated", "Your session token is not valid.")
        allowed = app_config.allowed_emails()
        if allowed and user["email"] not in allowed:
            raise AuthError("forbidden", "This account is not allowed to use this Shadow server.", 403)
        expires = min(float(claims.get("exp") or now), now + self.CACHE_TTL_S)
        with self._lock:
            if len(self._cache) >= self.CACHE_MAX:
                for k in [k for k, (exp, _) in self._cache.items() if exp <= now] or list(self._cache)[: self.CACHE_MAX // 4]:
                    self._cache.pop(k, None)
            self._cache[digest] = (expires, user)
        return user


VERIFIER = SupabaseVerifier()


# ------------------------------------------------------------------------------
# Policy: service token, origins, limits
# ------------------------------------------------------------------------------


class SecurityPolicy:
    """Process-wide security state, initialised once by ``init_policy``."""

    def __init__(self) -> None:
        self.mode: str = "loopback"
        self.token: str = ""
        self._buckets: dict[tuple[str, str], list[float]] = {}
        self._bucket_lock = threading.Lock()
        self._last_prune = time.monotonic()

    # -- service token ------------------------------------------------------------

    def load_or_create_token(self, runtime_file: Path) -> str:
        env_token = app_config.secret("SHADOW_API_TOKEN")
        if env_token:
            self.token = env_token
            return env_token
        token = ""
        if runtime_file.is_file():
            try:
                token = runtime_file.read_text(encoding="utf-8").strip()
            except OSError:
                token = ""
        if not token:
            token = secrets.token_urlsafe(32)
            try:
                runtime_file.parent.mkdir(parents=True, exist_ok=True)
                runtime_file.write_text(token + "\n", encoding="utf-8")
                os.chmod(runtime_file, 0o600)
            except OSError as exc:
                log.warning("security: could not persist the service token to %s: %s", runtime_file, exc)
        self.token = token
        return token

    def token_ok(self, candidate: str) -> bool:
        return bool(candidate) and bool(self.token) and hmac.compare_digest(candidate, self.token)

    # -- classification -----------------------------------------------------------

    def is_public(self, path: str) -> bool:
        if path in PUBLIC_EXACT or path.startswith(PUBLIC_PREFIXES):
            return True
        # Dashboard static assets (anything that is not API or WebSocket traffic).
        return not path.startswith(("/api", "/ws"))

    def origin_allowed(self, origin: str) -> bool:
        origin = (origin or "").rstrip("/")
        if not origin or origin == "null":
            return False
        if origin in app_config.allowed_origins():
            return True
        host = (urlsplit(origin).hostname or "").lower()
        return host in LOOPBACK_HOSTS

    # -- limits -------------------------------------------------------------------

    def body_limit_for(self, path: str) -> int:
        for prefix, limit in BODY_LIMIT_OVERRIDES:
            if path.startswith(prefix):
                return limit
        return DEFAULT_BODY_LIMIT

    def rate_limit_for(self, path: str) -> int:
        for prefix, limit in RATE_LIMITS:
            if path.startswith(prefix):
                return limit
        return RATE_LIMIT_DEFAULT

    def rate_limited(self, subject: str, path: str, limit: int | None = None) -> tuple[bool, int]:
        """Fixed-window limiter keyed by (subject, route class). Returns (blocked, retry_after)."""
        limit = limit or self.rate_limit_for(path)
        cls = next((p for p, _ in RATE_LIMITS if path.startswith(p)), "default")
        now = time.monotonic()
        key = (subject, cls)
        with self._bucket_lock:
            if now - self._last_prune > RATE_WINDOW_S:
                # Drop finished windows so the table cannot grow without bound.
                for k in [k for k, w in self._buckets.items() if not w or now - w[0] >= RATE_WINDOW_S]:
                    self._buckets.pop(k, None)
                self._last_prune = now
            window = self._buckets.get(key)
            if not window or now - window[0] >= RATE_WINDOW_S:
                self._buckets[key] = [now]
                return False, 0
            if len(window) >= limit:
                return True, int(RATE_WINDOW_S - (now - window[0])) + 1
            window.append(now)
            return False, 0


POLICY = SecurityPolicy()


def error_response(status: int, code: str, message: str, extra: dict[str, Any] | None = None) -> JSONResponse:
    payload: dict[str, Any] = {"ok": False, "detail": message, "error": {"code": code, "message": message}}
    if extra:
        payload["error"].update(extra)
    return JSONResponse(status_code=status, content=payload)


def _bearer(value: str) -> str:
    value = (value or "").strip()
    return value[7:].strip() if value.lower().startswith("bearer ") else ""


def authenticate(headers: dict[str, str], subprotocols: list[str] | None = None) -> dict[str, Any]:
    """Resolve the caller from headers (and WebSocket subprotocols).

    Returns a user dict ``{"id", "email", "kind"}``; raises ``AuthError``.
    """

    service = headers.get("x-shadow-token", "").strip()
    jwt_token = _bearer(headers.get("authorization", ""))
    subs = subprotocols or []
    if len(subs) >= 2 and subs[0] == "shadow-token":
        service = service or subs[1]
    if len(subs) >= 2 and subs[0] == "shadow-auth":
        jwt_token = jwt_token or subs[1]
    if service:
        if POLICY.token_ok(service):
            return {"id": "service", "email": "", "kind": "service"}
        raise AuthError("unauthenticated", "The service token is not valid.")
    if jwt_token:
        user = VERIFIER.verify(jwt_token)
        return {**user, "kind": "user"}
    raise AuthError("unauthenticated", "Please sign in to continue.")


def ws_authenticate(scope: dict) -> tuple[dict[str, Any] | None, str | None]:
    """Auth for WebSocket upgrades: ``(user, subprotocol_to_echo)``; ``(None, None)`` when refused."""

    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    origin = headers.get("origin", "")
    if origin and not POLICY.origin_allowed(origin):
        return None, None
    client = scope.get("client") or ("?", 0)
    blocked, _ = POLICY.rate_limited(f"ip:{client[0]}", "/ws/")
    if blocked:
        return None, None
    subs = list(scope.get("subprotocols") or [])
    try:
        user = authenticate(headers, subs)
    except AuthError:
        return None, None
    echo = subs[0] if subs and subs[0] in ("shadow-auth", "shadow-token") else None
    return user, echo


# ------------------------------------------------------------------------------
# First-run setup window
# ------------------------------------------------------------------------------

#: The identity given to anonymous callers inside the setup window.
SETUP_CALLER = {"id": "setup", "email": "", "kind": "setup"}


def _is_loopback_address(value: str) -> bool:
    value = (value or "").strip().strip("[]")
    if value.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or bool(mapped and mapped.is_loopback)


def _host_allowed(host_header: str) -> bool:
    host = (urlsplit(f"//{(host_header or '').strip()}").hostname or "").lower()
    if not host:
        return False
    if host in LOOPBACK_HOSTS:
        return True
    return host in {(urlsplit(o).hostname or "").lower() for o in app_config.allowed_origins()}


def setup_window_open(scope: dict) -> bool:
    """True while first-run setup is unfinished AND this request comes from this computer."""

    import powerup  # lazy: powerup -> app_config only, no cycle

    if powerup.setup_complete():
        return False
    client = scope.get("client") or ("", 0)
    if not _is_loopback_address(str(client[0])):
        return False
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    for name in ("x-forwarded-for", "x-real-ip"):
        for hop in headers.get(name, "").split(","):
            if hop.strip() and not _is_loopback_address(hop.strip()):
                return False
    if not _host_allowed(headers.get("host", "")):
        return False
    for forwarded_host in headers.get("x-forwarded-host", "").split(","):
        if forwarded_host.strip() and not _host_allowed(forwarded_host.strip()):
            return False
    origin = headers.get("origin", "")
    if origin and not POLICY.origin_allowed(origin):
        return False
    return True


# ------------------------------------------------------------------------------
# Security headers
# ------------------------------------------------------------------------------


def _supabase_origins() -> str:
    url = app_config.supabase_url()
    if not url:
        return ""
    host = urlsplit(url).netloc
    return f"https://{host} wss://{host}"


def dashboard_csp() -> str:
    supa = _supabase_origins()
    avatars = "https://*.supabase.co https://avatars.githubusercontent.com https://lh3.googleusercontent.com https://cdn.discordapp.com"
    return "; ".join([
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        f"img-src 'self' data: blob: {avatars}",
        "media-src 'self' blob: data:",
        f"connect-src 'self' ws: wss: {supa}".strip(),
        "worker-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


_API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
_DOCS_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
             "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; "
             "frame-ancestors 'none'")


def security_headers(path: str, https: bool) -> list[tuple[bytes, bytes]]:
    if path.startswith(("/docs", "/redoc")):
        csp = _DOCS_CSP
    elif path.startswith(("/api", "/ws", "/openapi.json")):
        csp = _API_CSP
    else:
        csp = dashboard_csp()
    headers = [
        (b"content-security-policy", csp.encode()),
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
        (b"permissions-policy", b"camera=(), geolocation=(), payment=(), usb=(), microphone=(self), display-capture=(self)"),
        (b"cross-origin-opener-policy", b"same-origin"),
        (b"cross-origin-resource-policy", b"same-origin"),
    ]
    if path.startswith("/api"):
        headers.append((b"cache-control", b"no-store"))
    elif not path.startswith(("/assets/", "/docs", "/redoc", "/openapi.json", "/ws")):
        # Dashboard pages carry a per-request CSP (it names the Supabase project
        # once one is configured). A cached page would keep the old policy and
        # block every Supabase request after setup, so pages are never cached.
        # Hashed /assets/ files stay cacheable.
        headers.append((b"cache-control", b"no-store"))
    if https:
        headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
    return headers


# ------------------------------------------------------------------------------
# Middleware
# ------------------------------------------------------------------------------


class SecurityMiddleware:
    """The single enforcement point for the HTTP security model.

    A pure ASGI middleware (not BaseHTTPMiddleware) so it never re-frames
    response bodies and composes with the buffering ApiV1Middleware.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        started = time.monotonic()
        seen = {"status": 0}
        https = scope.get("scheme") == "https" or request.headers.get("x-forwarded-proto", "") == "https"
        extra_headers = security_headers(path, https)

        async def send_wrap(message) -> None:
            if message.get("type") == "http.response.start":
                seen["status"] = int(message.get("status", 0))
                existing = {k.lower() for k, _ in message.get("headers", [])}
                message = {**message, "headers": list(message.get("headers", [])) + [
                    (k, v) for k, v in extra_headers if k not in existing
                ]}
            await send(message)

        def log_request(status: int) -> None:
            # Method/path/status/elapsed only — never bodies, queries, tokens or payloads.
            try:
                if not path.startswith("/api") or path in _QUIET_PATHS:
                    return
                import activity as _activity

                elapsed = int((time.monotonic() - started) * 1000)
                client_class = "user" if scope.get("state", {}).get("user") else "anonymous"
                _activity.http_record(method, path, status, elapsed, client_class)
                try:
                    import admin_log as _admin

                    _admin.http(method, path, status, elapsed, client_class)
                except Exception:
                    pass
            except Exception:
                pass

        async def reject(response, status: int) -> None:
            log_request(status)
            await response(scope, receive, send_wrap)

        client_ip = request.client.host if request.client else "?"

        # Rate limit by IP BEFORE any auth work or body read.
        blocked, retry = POLICY.rate_limited(f"ip:{client_ip}", path)
        if blocked:
            await reject(error_response(429, "rate_limited", "Too many requests. Please slow down.", {"retry_after": retry}), 429)
            return

        if not POLICY.is_public(path):
            # CSRF defence in depth: refuse state changes from foreign browser origins.
            origin = request.headers.get("origin", "")
            if method in _STATE_CHANGING and origin and not POLICY.origin_allowed(origin):
                await reject(error_response(403, "origin_not_allowed", "Requests from this site are not allowed."), 403)
                return
            if method in _STATE_CHANGING:
                length = request.headers.get("content-length")
                if length is None and "chunked" in request.headers.get("transfer-encoding", "").lower():
                    await reject(error_response(411, "length_required", "A request body length is required."), 411)
                    return
                if length and (not length.isdigit() or int(length) > POLICY.body_limit_for(path)):
                    limit_mb = POLICY.body_limit_for(path) // (1024 * 1024)
                    await reject(error_response(413, "payload_too_large", f"That request is too large (limit {limit_mb} MB)."), 413)
                    return
            try:
                user = authenticate({k.lower(): v for k, v in request.headers.items()})
            except AuthError as exc:
                blocked, retry = POLICY.rate_limited(f"anon:{client_ip}", "/api/auth/", ANON_RATE_LIMIT)
                if blocked:
                    await reject(error_response(429, "rate_limited", "Too many requests. Please slow down.", {"retry_after": retry}), 429)
                    return
                if path.startswith(SETUP_PREFIX) and setup_window_open(scope):
                    user = dict(SETUP_CALLER)
                else:
                    await reject(error_response(exc.status, exc.code, exc.message), exc.status)
                    return
            scope.setdefault("state", {})["user"] = user
            # Per-user budget for the expensive routes (the IP is shared behind the dev proxy).
            blocked, retry = POLICY.rate_limited(f"user:{user['id']}", path)
            if blocked:
                await reject(error_response(429, "rate_limited", "Too many requests. Please slow down.", {"retry_after": retry}), 429)
                return

        try:
            await self.app(scope, receive, send_wrap)
        finally:
            log_request(seen["status"])


# Requests that are pure self-observation (health polls, the admin panel
# re-reading its own log). Recording them drowns the real activity.
_QUIET_PATHS = (
    "/api/health",
    "/api/admin/log",
    "/api/admin/stats",
    "/api/admin/meta",
)


def init_policy(bind_host: str, runtime_file: Path) -> SecurityPolicy:
    """Called once from create_app(); returns the configured policy."""
    host = (bind_host or os.environ.get("SHADOW_BIND_HOST") or "127.0.0.1").strip().lower()
    POLICY.mode = "loopback" if host in LOOPBACK_HOSTS else "network"
    POLICY.load_or_create_token(runtime_file)
    if not VERIFIER.configured:
        log.warning("security: no Supabase project configured — local mode: browsers need the local "
                    "access token (%s or SHADOW_API_TOKEN)", runtime_file)
    log.warning("security: bind=%s mode=%s auth=%s origins=%s", host, POLICY.mode,
                "supabase+service-token" if VERIFIER.configured else "local-token",
                ",".join(app_config.allowed_origins()))
    return POLICY


def current_user(request: Request) -> dict[str, Any]:
    """The authenticated caller for a route handler (set by the middleware)."""
    return getattr(request.state, "user", None) or {}


# --- secret redaction helpers ---------------------------------------------------


def redact_mapping(data: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy a mapping with anything credential-shaped masked."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            out[key] = redact_mapping(value)
        elif isinstance(value, str) and (_SECRET_KEY_RE.search(str(key)) or value.startswith(("sk-", "sk_ant_", "Bearer ", "eyJ"))) and len(value) > 12:
            out[key] = f"{value[:4]}…{value[-4:]} ({len(value)} chars)"
        else:
            out[key] = value
    return out


def seems_secret(value: str) -> bool:
    return bool(value) and len(value) > 16 and (value.startswith(("sk-", "sk_ant_", "eyJ")) or re.fullmatch(r"[A-Za-z0-9_\-]{28,}", value) is not None)
