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
import os
import re
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

HOST_COOKIE_NAME = "wiki_chase_access"
ROOM_COOKIE_NAME = "wiki_chase_room_access"

_UNLOCK_PATH = "/access/unlock"
_MAX_UNLOCK_BODY_BYTES = 4096
_MAX_COOKIE_TOKEN_LEN = 512
_MAX_EXP_DIGITS = 16
_MAX_ROOM_COOKIE_CODES = 3
_ROOM_PATH_RE = re.compile(r"^/room/([^/]+)$")
_WS_PATH_RE = re.compile(r"^/ws/([^/]+)$")
_ROOM_CODE_CLEAN_RE = re.compile(r"[^A-Z0-9]")

_ALWAYS_OPEN_EXACT = frozenset({"/health", "/healthz", "/favicon.ico"})
_ALWAYS_OPEN_PREFIXES = ("/assets/", "/static/")
_WIKI_API_PATHS = frozenset({"/api/wiki/search", "/api/wiki/random", "/api/wiki/preview"})


@dataclass(frozen=True)
class AccessGateConfig:
    """Configuration boundary for the isolated passcode access gate."""

    access_code: str = ""
    access_code_file: str = ""
    allow_query_code_unlock: bool = False
    access_cookie_ttl_seconds: int = 2592000  # 30 days
    room_access_cookie_ttl_seconds: int = 14400  # 4 hours
    secret_cache_ttl_seconds: float = 5.0
    secret_refresh_cooldown_seconds: float = 2.0
    max_failed_attempts_per_ip: int = 10
    max_failed_attempts_per_coarse_subnet: int = 20
    failed_attempt_window_seconds: float = 300.0
    global_max_failed_attempts: int = 100
    global_failure_window_seconds: float = 60.0
    max_room_404_per_ip: int = 20
    room_404_window_seconds: float = 60.0

    @property
    def is_configured(self) -> bool:
        return bool(self.access_code.strip() or self.access_code_file.strip())


def normalize_room_code(raw: str) -> str:
    """Normalize a raw room code path segment identically to the room route."""
    return _ROOM_CODE_CLEAN_RE.sub("", raw.upper())[:12]


def _normalize_ip_key(raw_ip: str) -> str:
    """Normalize IP strings; preserve IPv4-mapped IPv6 as IPv4 and mask native IPv6 to /64."""
    if not raw_ip:
        return "unknown"
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return raw_ip[:64]

    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return addr.ipv4_mapped.compressed
        net = ipaddress.ip_network(f"{addr.compressed}/64", strict=False)
        return str(net)
    return addr.compressed


def _normalize_surge_subnet_key(raw_ip: str) -> str:
    """Coarse subnet key (IPv4 /24, native IPv6 /48) for 1-strike global brute-force surge caps."""
    if not raw_ip:
        return "unknown"
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return raw_ip[:64]

    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            v4_net = ipaddress.ip_network(f"{addr.ipv4_mapped.compressed}/24", strict=False)
            return str(v4_net)
        v6_net = ipaddress.ip_network(f"{addr.compressed}/48", strict=False)
        return str(v6_net)
    return str(ipaddress.ip_network(f"{addr.compressed}/24", strict=False))


def _extract_raw_client_ip(headers: dict[str, str], client_host: str | None) -> str:
    forwarded = headers.get("x-forwarded-for", "")
    raw_ip = ""
    if forwarded:
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            raw_ip = parts[-1]
    if not raw_ip and client_host:
        raw_ip = client_host
    return raw_ip


def _extract_client_key_from_headers(
    headers: dict[str, str],
    client_host: str | None,
) -> str:
    return _normalize_ip_key(_extract_raw_client_ip(headers, client_host))


def _extract_client_key(request: Request) -> str:
    headers = {"x-forwarded-for": ", ".join(request.headers.getlist("x-forwarded-for"))}
    client_host = request.client.host if request.client else None
    return _extract_client_key_from_headers(headers, client_host)


def _extract_client_and_surge_keys(request: Request) -> tuple[str, str]:
    headers = {"x-forwarded-for": ", ".join(request.headers.getlist("x-forwarded-for"))}
    client_host = request.client.host if request.client else None
    raw_ip = _extract_raw_client_ip(headers, client_host)
    return _normalize_ip_key(raw_ip), _normalize_surge_subnet_key(raw_ip)


def _is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    proto = ", ".join(request.headers.getlist("x-forwarded-proto"))
    if not proto:
        return False
    parts = [part.strip().lower() for part in proto.split(",") if part.strip()]
    return bool(parts and parts[-1] == "https")


def _is_same_origin_post(request: Request) -> bool:
    """Prevent cross-site form/fetch lockout DoS via Sec-Fetch-Site and Origin+scheme checks."""
    sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    origin = request.headers.get("origin", "").strip()
    if sec_fetch_site:
        if sec_fetch_site not in {"same-origin", "none"}:
            return False
        # Browsers such as Firefox send Sec-Fetch-Site: same-origin alongside Origin: null
        # when submitting a same-origin HTML form from a Referrer-Policy: no-referrer page.
        if not origin or origin.lower() == "null":
            return True
    elif not origin:
        return True

    host = request.headers.get("host", "").strip()
    if not host:
        return False
    parsed = urlparse(origin)
    expected_scheme = "https" if _is_https_request(request) else "http"
    if parsed.scheme != expected_scheme or not parsed.netloc:
        return False
    return parsed.netloc.lower() == host.lower()


def _is_allowed_magic_link_get(request: Request) -> bool:
    """Allow top-level browser navigations to GET /?code=..., block cross-site subresource DoS."""
    sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if sec_fetch_site != "cross-site":
        return True
    sec_fetch_mode = request.headers.get("sec-fetch-mode", "").strip().lower()
    sec_fetch_dest = request.headers.get("sec-fetch-dest", "").strip().lower()
    return sec_fetch_mode == "navigate" and sec_fetch_dest == "document"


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
    """Bounded sliding-window failure limiter prioritizing sub-threshold eviction before FIFO."""

    def __init__(
        self,
        max_failures: int,
        window_seconds: float,
        global_max: int = 0,
        global_window_seconds: float = 60.0,
        max_keys: int = 10000,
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

    def recent_global_failures(self) -> int:
        """Return count of unexpired global failure events."""
        if self._global_max <= 0:
            return 0
        now = time.monotonic()
        self._trim(self._global_hits, now, self._global_window)
        return len(self._global_hits)

    def global_retry_after_seconds(self) -> int:
        """Return seconds until global failure rate drops below global_max, or 0 if inactive."""
        if self._global_max <= 0:
            return 0
        now = time.monotonic()
        self._trim(self._global_hits, now, self._global_window)
        if len(self._global_hits) < self._global_max:
            return 0
        pivot = self._global_hits[-self._global_max]
        remaining = self._global_window - (now - pivot)
        return max(1, int(remaining) + 1)

    def ip_retry_after_seconds(self, key: str) -> int:
        """Return seconds until per-key failure bucket drops below max_failures, or 0."""
        now = time.monotonic()
        bucket = self._buckets.get(key)
        if bucket is None:
            return 0
        self._trim(bucket, now, self._window)
        if not bucket:
            self._buckets.pop(key, None)
            return 0
        if len(bucket) < self._max:
            return 0
        pivot = bucket[-self._max]
        remaining = self._window - (now - pivot)
        return max(1, int(remaining) + 1)

    def has_recent_failure(self, key: str) -> bool:
        """Return True if key has at least one unexpired failure recorded."""
        now = time.monotonic()
        bucket = self._buckets.get(key)
        if bucket is None:
            return False
        self._trim(bucket, now, self._window)
        if not bucket:
            self._buckets.pop(key, None)
            return False
        return True

    def retry_after_seconds(self, key: str) -> int:
        """Return max retry-after seconds across global and per-IP buckets, or 0 if not locked."""
        return max(self.global_retry_after_seconds(), self.ip_retry_after_seconds(key))

    def record_failure(self, key: str) -> int:
        """Record a failed attempt and return per-key retry-after seconds if key is now locked."""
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
        return self.ip_retry_after_seconds(key)

    def _prune(self, now: float) -> None:
        while self._buckets:
            oldest_key = next(iter(self._buckets))
            oldest_bucket = self._buckets[oldest_key]
            if not oldest_bucket or (now - oldest_bucket[-1]) > self._window:
                self._buckets.popitem(last=False)
            else:
                break

        if len(self._buckets) < self._max_keys:
            return

        for k, b in list(self._buckets.items()):
            self._trim(b, now, self._window)
            if len(b) < self._max:
                self._buckets.pop(k, None)
                if len(self._buckets) < self._max_keys:
                    return

        while len(self._buckets) >= self._max_keys:
            self._buckets.popitem(last=False)


class _PasscodeProvider:
    """Async, single-flight, fail-closed passcode provider for config or mounted secret file."""

    def __init__(self, config: AccessGateConfig) -> None:
        self._config = config
        self._direct_code = config.access_code.strip()
        self._file_path = config.access_code_file.strip()
        if self._direct_code and self._file_path:
            logger.warning(
                "Both access_code and access_code_file are set; access_code takes precedence."
            )
        self._lock = asyncio.Lock()
        self._cached_code: str | None = self._direct_code or None
        self._cached_stat: tuple[int, int, int] | None = None
        self._last_attempt_at: float = float("-inf")
        self._last_forced_refresh_at: float = float("-inf")

    @property
    def is_enabled(self) -> bool:
        return bool(self._direct_code or self._file_path)

    def _read_secret_file_sync(
        self, *, bypass_stat_cache: bool = False
    ) -> tuple[str | None, tuple[int, int, int] | None]:
        """Blocking helper executed off the event loop via asyncio.to_thread."""
        st = os.stat(self._file_path)
        sig = (st.st_mtime_ns, st.st_ino, st.st_size)
        if not bypass_stat_cache and sig == self._cached_stat and self._cached_code is not None:
            return self._cached_code, sig
        raw = Path(self._file_path).read_text(encoding="utf-8")
        cleaned = raw.strip()
        if not cleaned:
            return None, sig
        return cleaned, sig

    async def get_active_code(self, *, force_refresh: bool = False) -> str | None:
        """Return active passcode, or None if configured secret is unavailable (fail-closed)."""
        if self._direct_code:
            return self._direct_code
        if not self._file_path:
            return None

        now = time.monotonic()
        if not force_refresh:
            # Fast path: reuse cached result within TTL (or short error retry window)
            window = (
                self._config.secret_cache_ttl_seconds
                if self._cached_code is not None
                else self._config.secret_refresh_cooldown_seconds
            )
            if (now - self._last_attempt_at) < window:
                # Quick stat check only if cache is older than cooldown? No, avoid sync stat on
                # event loop; check via force_refresh on cookie/passcode mismatch.
                return self._cached_code
        elif (now - self._last_forced_refresh_at) < self._config.secret_refresh_cooldown_seconds:
            return self._cached_code

        async with self._lock:
            now = time.monotonic()
            if not force_refresh:
                window = (
                    self._config.secret_cache_ttl_seconds
                    if self._cached_code is not None
                    else self._config.secret_refresh_cooldown_seconds
                )
                if (now - self._last_attempt_at) < window:
                    return self._cached_code
            else:
                if (
                    now - self._last_forced_refresh_at
                ) < self._config.secret_refresh_cooldown_seconds:
                    return self._cached_code
                self._last_forced_refresh_at = now

            self._last_attempt_at = now
            try:
                loaded, sig = await asyncio.to_thread(
                    self._read_secret_file_sync, bypass_stat_cache=force_refresh
                )
            except (OSError, UnicodeDecodeError):
                logger.warning("Failed reading access code secret file; failing closed.")
                self._cached_code = None
                self._cached_stat = None
                return None

            if loaded is None:
                logger.warning("Access code secret file is empty; failing closed.")
                self._cached_code = None
                self._cached_stat = sig
                return None

            self._cached_code = loaded
            self._cached_stat = sig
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
        # Baseline coarse-subnet (/24 IPv4, /48 IPv6) ceiling enforced at all times to cap
        # sub-threshold pacing across 65,536 /64s inside a single VPS IPv6 /48 allocation.
        self._coarse_subnet_limiter = _FailureRateLimiter(
            max_failures=config.max_failed_attempts_per_coarse_subnet,
            window_seconds=config.failed_attempt_window_seconds,
            max_keys=65536,
        )
        # Coarse-subnet (/24 IPv4, /48 IPv6) 1-strike limiter enforced during global surges:
        # prevents single-VPS /48 rotation & botnets while never locking out clean host subnets.
        self._surge_subnet_limiter = _FailureRateLimiter(
            max_failures=1,
            window_seconds=config.global_failure_window_seconds,
            max_keys=65536,
        )
        self._in_flight_surge_subnets: set[str] = set()
        self._in_flight_verifications: int = 0
        self._room_404_limiter = _FailureRateLimiter(
            max_failures=config.max_room_404_per_ip,
            window_seconds=config.room_404_window_seconds,
        )

    @property
    def is_enabled(self) -> bool:
        return self._provider.is_enabled

    def allow_websocket_scope(self, scope: Scope) -> bool:
        """Gate WebSocket connections at ASGI layer before accept()."""
        path = scope.get("path", "")
        ws_match = _WS_PATH_RE.match(path)
        if ws_match is None:
            return False

        xff_values = [
            v.decode("latin-1")
            for k, v in scope.get("headers", [])
            if k.decode("latin-1").lower() == "x-forwarded-for"
        ]
        raw_headers = {"x-forwarded-for": ", ".join(xff_values)}
        client = scope.get("client")
        client_host = client[0] if client else None
        client_key = _extract_client_key_from_headers(raw_headers, client_host)

        if self._room_404_limiter.retry_after_seconds(client_key) > 0:
            return False

        raw_code = ws_match.group(1)
        code = raw_code.upper()
        # Match websocket_endpoint exactly (reject trailing junk like ABC123-junk)
        if not code or normalize_room_code(code) != code or not self._room_exists(code):
            self._room_404_limiter.record_failure(client_key)
            return False
        return True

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
        if not token or len(token) > _MAX_COOKIE_TOKEN_LEN or not token.isascii():
            return False
        parts = token.split(".")
        if len(parts) != 2:
            return False
        exp_str, sig = parts
        if not exp_str or len(exp_str) > _MAX_EXP_DIGITS or not exp_str.isdigit() or len(sig) != 64:
            return False
        # Authenticate BEFORE parsing int(exp_str)
        expected = hmac.new(
            self._host_signing_key(active_code),
            exp_str.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        return int(exp_str) >= int(time.time())

    def _extract_valid_room_codes(self, token: str | None) -> list[str]:
        if not token or len(token) > _MAX_COOKIE_TOKEN_LEN or not token.isascii():
            return []
        parts = token.split(".")
        if len(parts) != 3:
            return []
        codes_csv, exp_str, sig = parts
        if (
            not codes_csv
            or not exp_str
            or len(exp_str) > _MAX_EXP_DIGITS
            or not exp_str.isdigit()
            or len(sig) != 64
        ):
            return []
        # Authenticate BEFORE parsing int(exp_str)
        payload = f"{codes_csv}.{exp_str}"
        expected = hmac.new(
            self._room_cookie_key,
            payload.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return []
        if int(exp_str) < int(time.time()):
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
        """Verify submitted passcode, refreshing mounted secret file on non-empty mismatch."""
        active = await self._provider.get_active_code(force_refresh=False)
        if active is None:
            return False, None
        if not submitted:
            return False, active
        if _passcodes_match(submitted, active):
            return True, active

        refreshed = await self._provider.get_active_code(force_refresh=True)
        if refreshed is None:
            return False, None
        if _passcodes_match(submitted, refreshed):
            return True, refreshed
        return False, refreshed

    async def _check_host_cookie(
        self, request: Request, active_code: str
    ) -> tuple[bool, str | None]:
        """Verify host cookie; on mismatch, allow cooldown-gated secret refresh."""
        cookie_val = request.cookies.get(HOST_COOKIE_NAME)
        if not cookie_val:
            return False, active_code
        if self._verify_host_cookie(cookie_val, active_code):
            return True, active_code

        refreshed = await self._provider.get_active_code(force_refresh=True)
        if refreshed is None:
            return False, None
        return self._verify_host_cookie(cookie_val, refreshed), refreshed

    async def _process_unlock_attempt(
        self,
        request: Request,
        submitted_code: str,
        *,
        as_json: bool,
    ) -> Response:
        client_key, surge_subnet = _extract_client_and_surge_keys(request)
        ip_locked_for = self._unlock_limiter.ip_retry_after_seconds(client_key)
        coarse_locked_for = self._coarse_subnet_limiter.ip_retry_after_seconds(surge_subnet)
        hard_locked_for = max(ip_locked_for, coarse_locked_for)
        if hard_locked_for > 0:
            msg = "Too many invalid access code attempts. Please try again later."
            if as_json:
                return self._api_error(429, "RATE_LIMITED", msg, retry_after=hard_locked_for)
            return self._render_gate(
                request, status_code=429, error_message=msg, retry_after=hard_locked_for
            )

        global_surge_for = self._unlock_limiter.global_retry_after_seconds()
        effective_surge = global_surge_for > 0 or (
            self._config.global_max_failed_attempts > 0
            and (self._unlock_limiter.recent_global_failures() + self._in_flight_verifications)
            >= self._config.global_max_failed_attempts
        )
        if effective_surge:
            retry_window = (
                global_surge_for
                if global_surge_for > 0
                else max(1, int(self._config.global_failure_window_seconds))
            )
            subnet_locked = self._surge_subnet_limiter.ip_retry_after_seconds(surge_subnet) > 0
            if (
                self._unlock_limiter.has_recent_failure(client_key)
                or subnet_locked
                or surge_subnet in self._in_flight_surge_subnets
            ):
                msg = "Too many invalid access code attempts. Please try again later."
                if as_json:
                    return self._api_error(429, "RATE_LIMITED", msg, retry_after=retry_window)
                return self._render_gate(
                    request, status_code=429, error_message=msg, retry_after=retry_window
                )

            self._in_flight_surge_subnets.add(surge_subnet)
            self._in_flight_verifications += 1
            try:
                matched, active_code = await self._verify_passcode(submitted_code.strip())
            finally:
                self._in_flight_verifications -= 1
                self._in_flight_surge_subnets.discard(surge_subnet)
        else:
            self._in_flight_verifications += 1
            try:
                matched, active_code = await self._verify_passcode(submitted_code.strip())
            finally:
                self._in_flight_verifications -= 1

        if active_code is None:
            msg = "Access gate is temporarily unavailable."
            if as_json:
                return self._api_error(503, "ACCESS_GATE_UNAVAILABLE", msg)
            return self._render_gate(request, status_code=503, error_message=msg)

        if not matched:
            ip_retry = self._unlock_limiter.record_failure(client_key)
            coarse_retry = self._coarse_subnet_limiter.record_failure(surge_subnet)
            subnet_retry = self._surge_subnet_limiter.record_failure(surge_subnet)
            global_retry = self._unlock_limiter.global_retry_after_seconds()
            retry_after = max(
                ip_retry,
                coarse_retry,
                max(global_retry, subnet_retry) if global_retry > 0 else 0,
            )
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

        if not _is_same_origin_post(request):
            msg = "Cross-origin unlock requests are not allowed."
            if as_json:
                return self._api_error(403, "FORBIDDEN_ORIGIN", msg)
            return self._render_gate(request, status_code=403, error_message=msg)

        chunks: list[bytes] = []
        total = 0
        try:
            async for chunk in request.stream():
                total += len(chunk)
                if total > _MAX_UNLOCK_BODY_BYTES:
                    msg = "Unlock request body exceeds size limit."
                    if as_json:
                        return self._api_error(413, "PAYLOAD_TOO_LARGE", msg)
                    return self._render_gate(request, status_code=413, error_message=msg)
                chunks.append(chunk)
        except ClientDisconnect:
            return Response(status_code=499)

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

    async def evaluate_http(
        self, request: Request
    ) -> tuple[Response | None, Callable[[Response], None] | None]:
        """Evaluate an HTTP request.

        Returns (immediate_response, response_mutator):
        - If immediate_response is not None, return it without invoking downstream app.
        - Otherwise invoke downstream app and apply optional response_mutator.
        """
        path = request.url.path
        method = request.method.upper()

        # 1. Always-open operational health probes & static assets (reject path traversal)
        if method in {"GET", "HEAD"} and path in _ALWAYS_OPEN_EXACT:
            return None, None
        if (
            method in {"GET", "HEAD"}
            and path.startswith(_ALWAYS_OPEN_PREFIXES)
            and not _has_path_traversal(path)
        ):
            return None, None
        if method == "POST" and path == _UNLOCK_PATH:
            return None, None

        # 2. Load active passcode (fail closed if configured secret is unreadable/empty)
        active_code = await self._provider.get_active_code(force_refresh=False)
        if active_code is None:
            if path.startswith("/api/"):
                return (
                    self._api_error(
                        503, "ACCESS_GATE_UNAVAILABLE", "Access gate is temporarily unavailable."
                    ),
                    None,
                )
            return (
                self._render_gate(
                    request,
                    status_code=503,
                    error_message=(
                        "Access gate is temporarily unavailable. Please try again shortly."
                    ),
                ),
                None,
            )

        # 3. Magic link unlock on GET /?code=... (disabled by default to keep secrets out of logs)
        if method == "GET" and path == "/" and "code" in request.query_params:
            if not _is_allowed_magic_link_get(request):
                return (
                    self._render_gate(
                        request,
                        status_code=403,
                        error_message="Cross-site subresource unlock requests are not allowed.",
                    ),
                    None,
                )
            if not self._config.allow_query_code_unlock:
                return (
                    self._render_gate(
                        request,
                        status_code=400,
                        error_message=(
                            "URL query unlock (?code=...) is disabled to keep access codes out of "
                            "server logs. Use a /#code=... link or enter the code below."
                        ),
                    ),
                    None,
                )
            return (
                await self._process_unlock_attempt(
                    request, request.query_params.get("code", ""), as_json=False
                ),
                None,
            )

        has_host_access, active_code = await self._check_host_cookie(request, active_code)
        if active_code is None:
            if path.startswith("/api/"):
                return (
                    self._api_error(
                        503, "ACCESS_GATE_UNAVAILABLE", "Access gate is temporarily unavailable."
                    ),
                    None,
                )
            return (
                self._render_gate(
                    request,
                    status_code=503,
                    error_message=(
                        "Access gate is temporarily unavailable. Please try again shortly."
                    ),
                ),
                None,
            )

        def _mark_private(resp: Response) -> None:
            resp.headers["Cache-Control"] = "private, no-store"
            resp.headers["Vary"] = "Cookie"

        # 4. Landing page (GET /) & Room creation (POST /api/rooms) — Host access required
        if path == "/" and method == "GET":
            if has_host_access:
                return None, _mark_private
            return self._render_gate(request, status_code=401), None

        if path == "/api/rooms" and method == "POST":
            if has_host_access:
                return None, _mark_private
            return self._api_error(401, "ACCESS_REQUIRED", "Access code required."), None

        # 5. Wikipedia proxy (/api/wiki/*) — Host access OR valid active room guest cookie
        if path in _WIKI_API_PATHS and method == "GET":
            if has_host_access or self._extract_valid_room_codes(
                request.cookies.get(ROOM_COOKIE_NAME)
            ):
                return None, _mark_private
            return self._api_error(401, "ACCESS_REQUIRED", "Access code required."), None

        # 6. Direct room invite links (GET /room/<CODE>)
        room_match = _ROOM_PATH_RE.match(path) if method == "GET" else None
        if room_match is not None:
            clean_code = normalize_room_code(room_match.group(1))
            client_key = _extract_client_key(request)

            # Check enumeration lockout BEFORE checking room existence (for non-hosts)
            if not has_host_access:
                locked_for = self._room_404_limiter.retry_after_seconds(client_key)
                if locked_for > 0:
                    return (
                        self._render_gate(
                            request,
                            status_code=429,
                            mode="room_not_found",
                            room_code=clean_code,
                            error_message=(
                                "Too many invalid room lookups. Please wait and try again."
                            ),
                            retry_after=locked_for,
                        ),
                        None,
                    )

            if clean_code and self._room_exists(clean_code):

                def _grant_room_cookie(resp: Response) -> None:
                    resp.headers["Cache-Control"] = "private, no-store"
                    resp.headers["Vary"] = "Cookie"
                    if resp.status_code == 200:
                        # Attach room cookie for both guests and hosts so rotating the host
                        # passcode never interrupts an active match.
                        self._attach_room_cookie(resp, request, clean_code)

                return None, _grant_room_cookie

            if not has_host_access:
                self._room_404_limiter.record_failure(client_key)
            return (
                self._render_gate(
                    request,
                    status_code=404,
                    mode="room_not_found",
                    room_code=clean_code,
                ),
                None,
            )

        # 7. Default-deny all other routes when gate is active
        if has_host_access:
            return None, _mark_private
        if path.startswith("/api/"):
            return self._api_error(401, "ACCESS_REQUIRED", "Access code required."), None
        return self._render_gate(request, status_code=401), None


class _AccessGateASGIMiddleware:
    """Pure ASGI middleware gating both HTTP and WebSocket scopes behind one hook."""

    def __init__(self, app: ASGIApp, *, gate: _PasscodeAccessGate) -> None:
        self.app = app
        self._gate = gate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]

        if scope_type == "websocket":
            if not self._gate.allow_websocket_scope(scope):
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return

        if scope_type != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        immediate, mutator = await self._gate.evaluate_http(request)
        if immediate is not None:
            await immediate(scope, receive, send)
            return

        if mutator is None:
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                dummy = Response(status_code=message.get("status", 200))
                mutator(dummy)
                headers = list(message.get("headers", []))
                # Replace Cache-Control/Vary if set by mutator, and append Set-Cookie headers
                override_keys = {b"cache-control", b"vary"}
                mutated_overrides = {
                    k.lower().encode("latin-1")
                    for k in dummy.headers.keys()
                    if k.lower().encode("latin-1") in override_keys
                }
                if mutated_overrides:
                    headers = [(k, v) for (k, v) in headers if k.lower() not in mutated_overrides]
                for raw_k, raw_v in dummy.raw_headers:
                    if raw_k.lower() in override_keys or raw_k.lower() == b"set-cookie":
                        headers.append((raw_k, raw_v))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def install_access_gate(
    app: FastAPI,
    *,
    config: AccessGateConfig,
    templates: Jinja2Templates,
    asset_base: str,
    room_exists: Callable[[str], bool],
) -> None:
    """Install the isolated passcode access gate onto a FastAPI app via a single hook.

    When neither access_code nor access_code_file is configured, this is a true no-op
    (zero routes or middleware added). When enabled, call BEFORE registering
    security_headers_middleware so Starlette's LIFO ordering wraps every gate response
    with strict security headers.
    """
    if not config.is_configured:
        return

    gate = _PasscodeAccessGate(
        config=config,
        templates=templates,
        asset_base=asset_base,
        room_exists=room_exists,
    )

    @app.post(_UNLOCK_PATH, include_in_schema=False)
    async def unlock_access(request: Request) -> Response:
        return await gate.handle_unlock_post(request)

    app.add_middleware(_AccessGateASGIMiddleware, gate=gate)
