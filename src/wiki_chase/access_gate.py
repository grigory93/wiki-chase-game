"""Architecturally isolated passcode access gate for Wiki Chase.

This module intentionally has ZERO imports from game logic modules
(room_manager, ws_manager, wiki_client, models, awards). To remove or replace
this security layer (for example, with IAP or OAuth), delete this file and
templates/access_gate.html and remove the single install_access_gate(...) call
in wiki_chase/main.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

logger = logging.getLogger(__name__)

HOST_COOKIE_NAME = "wiki_chase_access"
ROOM_COOKIE_NAME = "wiki_chase_room_access"

_UNLOCK_PATH = "/access/unlock"
_MAX_UNLOCK_BODY_BYTES = 4096
_MAX_ROOM_COOKIE_CODES = 3
_ROOM_PATH_RE = re.compile(r"^/room/([^/]+)$")
_ROOM_CODE_CLEAN_RE = re.compile(r"[^A-Z0-9]")

_ALWAYS_OPEN_EXACT = frozenset({"/health", "/healthz", "/favicon.ico"})
_ALWAYS_OPEN_PREFIXES = ("/assets/", "/static/")
_WIKI_API_PATHS = frozenset({"/api/wiki/search", "/api/wiki/random"})


@dataclass(frozen=True)
class AccessGateConfig:
    """Configuration boundary for the isolated passcode access gate."""

    access_code: str = ""
    access_code_file: str = ""
    access_cookie_ttl_seconds: int = 2592000  # 30 days
    room_access_cookie_ttl_seconds: int = 14400  # 4 hours
    secret_cache_ttl_seconds: float = 30.0
    secret_mismatch_refresh_cooldown_seconds: float = 2.0
    max_failed_attempts_per_ip: int = 10
    failed_attempt_window_seconds: float = 300.0
    global_max_failed_attempts: int = 100
    global_failure_window_seconds: float = 60.0
    max_room_404_per_ip: int = 20
    room_404_window_seconds: float = 60.0

    @property
    def is_configured(self) -> bool:
        return bool(self.access_code.strip() or self.access_code_file.strip())


class AccessGateHandle(Protocol):
    """Minimal surface exposed back to the host application (e.g. for WebSocket pre-check)."""

    @property
    def is_enabled(self) -> bool: ...

    def allow_websocket(self, websocket: WebSocket, room_code: str) -> bool: ...


def normalize_room_code(raw: str) -> str:
    """Normalize a raw room code path segment identically to the room route."""
    return _ROOM_CODE_CLEAN_RE.sub("", raw.upper())[:12]


def _extract_client_key(request: Request) -> str:
    """Extract client IP key, normalizing IPv6 to /64 to prevent subnet bypasses."""
    forwarded = request.headers.get("x-forwarded-for")
    raw_ip = ""
    if forwarded:
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            raw_ip = parts[-1]
    if not raw_ip and request.client:
        raw_ip = request.client.host
    if not raw_ip:
        return "unknown"

    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return raw_ip[:64]

    if isinstance(addr, ipaddress.IPv6Address):
        net = ipaddress.ip_network(f"{addr.compressed}/64", strict=False)
        return str(net)
    return addr.compressed


def _is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    proto = request.headers.get("x-forwarded-proto", "")
    first_hop = proto.split(",", 1)[0].strip().lower()
    return first_hop == "https"


def _is_same_origin_post(request: Request) -> bool:
    """Prevent cross-site form/fetch lockout DoS via Sec-Fetch-Site and Origin checks."""
    sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
        return False

    origin = request.headers.get("origin", "").strip()
    if not origin:
        return True
    host = request.headers.get("host", "").strip()
    if not host:
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    return parsed.netloc.lower() == host.lower()


def _wants_json(request: Request) -> bool:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "application/json":
        return True
    accept = request.headers.get("accept", "").lower()
    return "application/json" in accept and "text/html" not in accept


def _has_path_traversal(path: str) -> bool:
    return ".." in path.split("/") or "%2e" in path.lower()


def _sha256_bytes(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def _passcodes_match(submitted: str, active: str) -> bool:
    """Unicode-safe, length-hiding, constant-time passcode comparison."""
    return hmac.compare_digest(_sha256_bytes(submitted), _sha256_bytes(active))


class _FailureRateLimiter:
    """Bounded sliding-window failure limiter that never evicts active lockouts early."""

    def __init__(
        self,
        max_failures: int,
        window_seconds: float,
        global_max: int = 0,
        global_window_seconds: float = 60.0,
        max_keys: int = 2000,
    ) -> None:
        self._max = max_failures
        self._window = window_seconds
        self._global_max = global_max
        self._global_window = global_window_seconds
        self._max_keys = max_keys
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._global_hits: deque[float] = deque()

    def _trim(self, bucket: deque[float], now: float, window: float) -> None:
        while bucket and (now - bucket[0]) > window:
            bucket.popleft()

    def retry_after_seconds(self, key: str) -> int:
        """Return positive retry-after seconds if key or global budget is locked out, else 0."""
        now = time.monotonic()
        if self._global_max > 0:
            self._trim(self._global_hits, now, self._global_window)
            if len(self._global_hits) >= self._global_max:
                remaining = self._global_window - (now - self._global_hits[0])
                return max(1, int(remaining) + 1)

        bucket = self._buckets.get(key)
        if bucket is None:
            return 0
        self._trim(bucket, now, self._window)
        if not bucket:
            self._buckets.pop(key, None)
            return 0
        if len(bucket) >= self._max:
            remaining = self._window - (now - bucket[0])
            return max(1, int(remaining) + 1)
        return 0

    def record_failure(self, key: str) -> int:
        """Record a failed attempt and return retry-after seconds if now locked out."""
        now = time.monotonic()
        if self._global_max > 0:
            self._trim(self._global_hits, now, self._global_window)
            self._global_hits.append(now)

        bucket = self._buckets.get(key)
        if bucket is None:
            self._prune(now)
            bucket = deque()
            self._buckets[key] = bucket
        else:
            self._buckets.move_to_end(key)
            self._trim(bucket, now, self._window)

        bucket.append(now)
        return self.retry_after_seconds(key)

    def _prune(self, now: float) -> None:
        # First pass: drop expired entries.
        expired = [
            k for k, b in list(self._buckets.items()) if not b or (now - b[-1]) > self._window
        ]
        for k in expired:
            self._buckets.pop(k, None)

        if len(self._buckets) < self._max_keys:
            return

        # Second pass: evict oldest non-locked-out entries before touching locked-out ones.
        for k, b in list(self._buckets.items()):
            self._trim(b, now, self._window)
            if len(b) < self._max:
                self._buckets.pop(k, None)
                if len(self._buckets) < self._max_keys:
                    return

        while len(self._buckets) >= self._max_keys:
            self._buckets.popitem(last=False)


class _PasscodeProvider:
    """Async, single-flight passcode provider supporting direct config or mounted secret file.

    Strictly distinguishes unconfigured (disabled) from configured-but-unreadable (fail-closed).
    """

    def __init__(self, config: AccessGateConfig) -> None:
        self._config = config
        self._direct_code = config.access_code.strip()
        self._file_path = config.access_code_file.strip()
        self._lock = asyncio.Lock()
        self._cached_code: str | None = self._direct_code or None
        self._loaded_at: float = 0.0
        self._last_forced_refresh: float = 0.0

    @property
    def is_enabled(self) -> bool:
        return bool(self._direct_code or self._file_path)

    async def get_active_code(self, *, force_refresh: bool = False) -> str | None:
        """Return active passcode, or None if configured secret cannot be loaded (fail-closed)."""
        if self._direct_code:
            return self._direct_code
        if not self._file_path:
            return None

        now = time.monotonic()
        if not force_refresh and self._cached_code is not None:
            if (now - self._loaded_at) < self._config.secret_cache_ttl_seconds:
                return self._cached_code

        if force_refresh and (
            (now - self._last_forced_refresh)
            < self._config.secret_mismatch_refresh_cooldown_seconds
        ):
            return self._cached_code

        async with self._lock:
            now = time.monotonic()
            if not force_refresh and self._cached_code is not None:
                if (now - self._loaded_at) < self._config.secret_cache_ttl_seconds:
                    return self._cached_code
            if force_refresh:
                if (
                    now - self._last_forced_refresh
                ) < self._config.secret_mismatch_refresh_cooldown_seconds:
                    return self._cached_code
                self._last_forced_refresh = now

            try:
                raw = await asyncio.to_thread(Path(self._file_path).read_text, encoding="utf-8")
                cleaned = raw.strip()
            except OSError:
                logger.warning("Failed reading access code secret file; keeping last-known-good.")
                return self._cached_code

            if not cleaned:
                logger.warning("Access code secret file is empty; keeping last-known-good.")
                return self._cached_code

            self._cached_code = cleaned
            self._loaded_at = now
            return self._cached_code


class _PasscodeAccessGate:
    """Self-contained passcode access gate policy and cookie manager."""

    def __init__(
        self,
        *,
        config: AccessGateConfig,
        templates: Jinja2Templates,
        asset_base: str,
        room_exists: Callable[[str], bool],
    ) -> None:
        self._config = config
        self._templates = templates
        self._asset_base = asset_base
        self._room_exists = room_exists
        self._provider = _PasscodeProvider(config)
        # Per-process 256-bit CSPRNG secret for guest room cookies:
        # prevents offline brute-force of active_passcode and preserves active in-flight
        # games when the host rotates the passcode.
        self._room_cookie_key = secrets.token_bytes(32)
        self._unlock_limiter = _FailureRateLimiter(
            max_failures=config.max_failed_attempts_per_ip,
            window_seconds=config.failed_attempt_window_seconds,
            global_max=config.global_max_failed_attempts,
            global_window_seconds=config.global_failure_window_seconds,
        )
        self._room_404_limiter = _FailureRateLimiter(
            max_failures=config.max_room_404_per_ip,
            window_seconds=config.room_404_window_seconds,
        )

    @property
    def is_enabled(self) -> bool:
        return self._provider.is_enabled

    def allow_websocket(self, websocket: WebSocket, room_code: str) -> bool:
        """Gate WebSocket connections before accept() to prevent concurrency exhaustion."""
        if not self.is_enabled:
            return True
        clean = normalize_room_code(room_code)
        return bool(clean and self._room_exists(clean))

    @staticmethod
    def _host_signing_key(active_code: str) -> bytes:
        return hmac.new(
            active_code.encode("utf-8"),
            b"wiki-chase-access-cookie-v1",
            hashlib.sha256,
        ).digest()

    def _mint_host_cookie(self, active_code: str) -> str:
        exp = int(time.time()) + self._config.access_cookie_ttl_seconds
        payload = str(exp)
        sig = hmac.new(
            self._host_signing_key(active_code),
            payload.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        return f"{payload}.{sig}"

    def _verify_host_cookie(self, token: str | None, active_code: str) -> bool:
        if not token or not token.isascii():
            return False
        parts = token.split(".")
        if len(parts) != 2:
            return False
        exp_str, sig = parts
        if not exp_str.isdigit() or len(sig) != 64:
            return False
        if int(exp_str) < int(time.time()):
            return False
        expected = hmac.new(
            self._host_signing_key(active_code),
            exp_str.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(sig, expected)

    def _extract_valid_room_codes(self, token: str | None) -> list[str]:
        if not token or not token.isascii():
            return []
        parts = token.split(".")
        if len(parts) != 3:
            return []
        codes_csv, exp_str, sig = parts
        if not codes_csv or not exp_str.isdigit() or len(sig) != 64:
            return []
        if int(exp_str) < int(time.time()):
            return []
        payload = f"{codes_csv}.{exp_str}"
        expected = hmac.new(
            self._room_cookie_key,
            payload.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return []
        codes = [c for c in codes_csv.split(",") if c and normalize_room_code(c) == c]
        return [c for c in codes if self._room_exists(c)]

    def _mint_room_cookie(self, existing_token: str | None, new_code: str) -> str:
        active_codes = [c for c in self._extract_valid_room_codes(existing_token) if c != new_code]
        active_codes.append(new_code)
        active_codes = active_codes[-_MAX_ROOM_COOKIE_CODES:]
        exp = int(time.time()) + self._config.room_access_cookie_ttl_seconds
        payload = f"{','.join(active_codes)}.{exp}"
        sig = hmac.new(
            self._room_cookie_key,
            payload.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        return f"{payload}.{sig}"

    def _attach_host_cookie(self, response: Response, request: Request, active_code: str) -> None:
        response.set_cookie(
            key=HOST_COOKIE_NAME,
            value=self._mint_host_cookie(active_code),
            max_age=self._config.access_cookie_ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=_is_https_request(request),
            path="/",
        )

    def _attach_room_cookie(self, response: Response, request: Request, room_code: str) -> None:
        existing = request.cookies.get(ROOM_COOKIE_NAME)
        response.set_cookie(
            key=ROOM_COOKIE_NAME,
            value=self._mint_room_cookie(existing, room_code),
            max_age=self._config.room_access_cookie_ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=_is_https_request(request),
            path="/",
        )

    def _api_error(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        retry_after: int | None = None,
    ) -> JSONResponse:
        headers = {"Cache-Control": "no-store", "Vary": "Cookie"}
        if status_code == 401:
            headers["WWW-Authenticate"] = 'Passcode realm="Wiki Chase"'
        if retry_after is not None:
            headers["Retry-After"] = str(retry_after)
        return JSONResponse(
            status_code=status_code,
            content={"error": {"code": code, "message": message}},
            headers=headers,
        )

    def _render_gate(
        self,
        request: Request,
        *,
        status_code: int = 401,
        error_message: str = "",
        mode: str = "passcode",
        room_code: str = "",
        retry_after: int | None = None,
    ) -> Response:
        response = self._templates.TemplateResponse(
            request,
            "access_gate.html",
            {
                "asset_base": self._asset_base,
                "error_message": error_message,
                "mode": mode,
                "room_code": room_code,
            },
            status_code=status_code,
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Cookie"
        if retry_after is not None:
            response.headers["Retry-After"] = str(retry_after)
        return response

    async def _verify_passcode(self, submitted: str) -> tuple[bool, str | None]:
        """Verify submitted passcode, refreshing mounted secret file on mismatch (rate-limited)."""
        active = await self._provider.get_active_code(force_refresh=False)
        if active is None:
            return False, None
        if submitted and _passcodes_match(submitted, active):
            return True, active

        refreshed = await self._provider.get_active_code(force_refresh=True)
        if refreshed is None:
            return False, None
        if submitted and _passcodes_match(submitted, refreshed):
            return True, refreshed
        return False, refreshed

    async def _process_unlock_attempt(
        self,
        request: Request,
        submitted_code: str,
        *,
        as_json: bool,
    ) -> Response:
        client_key = _extract_client_key(request)
        locked_for = self._unlock_limiter.retry_after_seconds(client_key)
        if locked_for > 0:
            msg = "Too many invalid access code attempts. Please try again later."
            if as_json:
                return self._api_error(429, "RATE_LIMITED", msg, retry_after=locked_for)
            return self._render_gate(
                request, status_code=429, error_message=msg, retry_after=locked_for
            )

        matched, active_code = await self._verify_passcode(submitted_code.strip())
        if active_code is None:
            msg = "Access gate is temporarily unavailable."
            if as_json:
                return self._api_error(503, "ACCESS_GATE_UNAVAILABLE", msg)
            return self._render_gate(request, status_code=503, error_message=msg)

        if not matched:
            retry_after = self._unlock_limiter.record_failure(client_key)
            if retry_after > 0:
                msg = "Too many invalid access code attempts. Please try again later."
                if as_json:
                    return self._api_error(429, "RATE_LIMITED", msg, retry_after=retry_after)
                return self._render_gate(
                    request, status_code=429, error_message=msg, retry_after=retry_after
                )
            msg = "Invalid access code. Please check with the host and try again."
            if as_json:
                return self._api_error(401, "INVALID_ACCESS_CODE", msg)
            return self._render_gate(request, status_code=401, error_message=msg)

        response: Response
        if as_json:
            response = JSONResponse(
                status_code=200,
                content={"unlocked": True},
                headers={"Cache-Control": "no-store", "Vary": "Cookie"},
            )
        else:
            response = RedirectResponse(
                url="/",
                status_code=303,
                headers={"Cache-Control": "no-store", "Vary": "Cookie"},
            )
        self._attach_host_cookie(response, request, active_code)
        return response

    async def handle_unlock_post(self, request: Request) -> Response:
        as_json = _wants_json(request)
        if not self.is_enabled:
            if as_json:
                return JSONResponse(
                    status_code=200,
                    content={"unlocked": True},
                    headers={"Cache-Control": "no-store"},
                )
            return RedirectResponse(url="/", status_code=303, headers={"Cache-Control": "no-store"})

        if not _is_same_origin_post(request):
            msg = "Cross-origin unlock requests are not allowed."
            if as_json:
                return self._api_error(403, "FORBIDDEN_ORIGIN", msg)
            return self._render_gate(request, status_code=403, error_message=msg)

        # Enforce hard 4 KiB streaming body cap to protect 512Mi Cloud Run container.
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > _MAX_UNLOCK_BODY_BYTES:
                msg = "Unlock request body exceeds size limit."
                if as_json:
                    return self._api_error(413, "PAYLOAD_TOO_LARGE", msg)
                return self._render_gate(request, status_code=413, error_message=msg)
            chunks.append(chunk)
        raw_body = b"".join(chunks)

        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        submitted = ""
        if content_type == "application/json":
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return self._api_error(400, "INVALID_REQUEST", "Malformed JSON payload.")
            if not isinstance(parsed, dict) or not isinstance(parsed.get("code"), str):
                return self._api_error(422, "VALIDATION_ERROR", "Field 'code' must be a string.")
            submitted = parsed["code"]
        elif content_type in {"", "application/x-www-form-urlencoded"}:
            try:
                form_data = parse_qs(raw_body.decode("utf-8"), keep_blank_values=True)
            except UnicodeDecodeError:
                msg = "Invalid form encoding."
                if as_json:
                    return self._api_error(400, "INVALID_REQUEST", msg)
                return self._render_gate(request, status_code=400, error_message=msg)
            values = form_data.get("code")
            if values:
                submitted = values[0]
        else:
            msg = "Unsupported content type."
            if as_json:
                return self._api_error(415, "UNSUPPORTED_MEDIA_TYPE", msg)
            return self._render_gate(request, status_code=415, error_message=msg)

        return await self._process_unlock_attempt(request, submitted, as_json=as_json)

    async def middleware(self, request: Request, call_next: Callable[[Request], Any]) -> Response:
        if not self.is_enabled:
            return await call_next(request)

        path = request.url.path
        method = request.method.upper()

        # 1. Always-open operational health probes & static assets (reject path traversal)
        if method in {"GET", "HEAD"} and path in _ALWAYS_OPEN_EXACT:
            return await call_next(request)
        if (
            method in {"GET", "HEAD"}
            and path.startswith(_ALWAYS_OPEN_PREFIXES)
            and not _has_path_traversal(path)
        ):
            return await call_next(request)
        if method == "POST" and path == _UNLOCK_PATH:
            return await call_next(request)

        # 2. Load active passcode (fail closed if configured secret is unreadable/empty)
        active_code = await self._provider.get_active_code(force_refresh=False)
        if active_code is None:
            if path.startswith("/api/"):
                return self._api_error(
                    503, "ACCESS_GATE_UNAVAILABLE", "Access gate is temporarily unavailable."
                )
            return self._render_gate(
                request,
                status_code=503,
                error_message="Access gate is temporarily unavailable. Please try again shortly.",
            )

        # 3. Magic link unlock on GET /?code=... (strips query param via 303 redirect)
        if method == "GET" and path == "/" and "code" in request.query_params:
            return await self._process_unlock_attempt(
                request, request.query_params.get("code", ""), as_json=False
            )

        has_host_access = self._verify_host_cookie(
            request.cookies.get(HOST_COOKIE_NAME), active_code
        )

        # 4. Landing page (GET /) & Room creation (POST /api/rooms) — Host access required
        if path == "/" and method in {"GET", "HEAD"}:
            if has_host_access:
                resp = await call_next(request)
                resp.headers["Cache-Control"] = "private, no-store"
                resp.headers["Vary"] = "Cookie"
                return resp
            return self._render_gate(request, status_code=401)

        if path == "/api/rooms" and method == "POST":
            if has_host_access:
                return await call_next(request)
            return self._api_error(401, "ACCESS_REQUIRED", "Access code required.")

        # 5. Wikipedia proxy (/api/wiki/*) — Host access OR valid active room guest cookie
        if path in _WIKI_API_PATHS and method == "GET":
            if has_host_access or self._extract_valid_room_codes(
                request.cookies.get(ROOM_COOKIE_NAME)
            ):
                return await call_next(request)
            return self._api_error(401, "ACCESS_REQUIRED", "Access code required.")

        # 6. Direct room invite links (GET /room/<CODE>)
        room_match = _ROOM_PATH_RE.match(path) if method in {"GET", "HEAD"} else None
        if room_match is not None:
            clean_code = normalize_room_code(room_match.group(1))
            if has_host_access:
                resp = await call_next(request)
                resp.headers["Cache-Control"] = "private, no-store"
                resp.headers["Vary"] = "Cookie"
                return resp

            if clean_code and self._room_exists(clean_code):
                resp = await call_next(request)
                resp.headers["Cache-Control"] = "private, no-store"
                resp.headers["Vary"] = "Cookie"
                if resp.status_code == 200 and method == "GET":
                    self._attach_room_cookie(resp, request, clean_code)
                return resp

            client_key = _extract_client_key(request)
            locked_for = self._room_404_limiter.retry_after_seconds(client_key)
            if locked_for > 0:
                return self._render_gate(
                    request,
                    status_code=429,
                    mode="room_not_found",
                    room_code=clean_code,
                    error_message="Too many invalid room lookups. Please wait and try again.",
                    retry_after=locked_for,
                )
            self._room_404_limiter.record_failure(client_key)
            return self._render_gate(
                request,
                status_code=404,
                mode="room_not_found",
                room_code=clean_code,
            )

        # 7. Default-deny all other routes when gate is active
        if has_host_access:
            return await call_next(request)
        if path.startswith("/api/"):
            return self._api_error(401, "ACCESS_REQUIRED", "Access code required.")
        return self._render_gate(request, status_code=401)


def install_access_gate(
    app: FastAPI,
    *,
    config: AccessGateConfig,
    templates: Jinja2Templates,
    asset_base: str,
    room_exists: Callable[[str], bool],
) -> AccessGateHandle:
    """Install the isolated passcode access gate onto a FastAPI app.

    Call BEFORE registering security_headers_middleware so that security headers
    wrap every gate response (401/403/404/429/303) cleanly.
    """
    gate = _PasscodeAccessGate(
        config=config,
        templates=templates,
        asset_base=asset_base,
        room_exists=room_exists,
    )

    @app.post(_UNLOCK_PATH, include_in_schema=False)
    async def unlock_access(request: Request) -> Response:
        return await gate.handle_unlock_post(request)

    @app.middleware("http")
    async def access_gate_middleware(request: Request, call_next: Callable[[Request], Any]) -> Any:
        return await gate.middleware(request, call_next)

    return gate
