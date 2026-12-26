"""FastAPI application factory, HTTP routes, WebSocket endpoint, and security middleware."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import math
import re
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.websockets import WebSocketDisconnected, WebSocketState

from wiki_chase.access_gate import AccessGateConfig, install_access_gate
from wiki_chase.config import Settings
from wiki_chase.models import (
    ArticlePreview,
    CreateRoomRequest,
    CreateRoomResponse,
    GameMode,
    RoomPhase,
)
from wiki_chase.room_manager import RoomError, RoomManager
from wiki_chase.wiki_client import (
    MediaWikiClient,
    WikiClientError,
    WikiClientProtocol,
    WikiNotFoundError,
)
from wiki_chase.ws_manager import RoomConnectionManager

logger = logging.getLogger(__name__)

_BASE_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _BASE_DIR / "templates"
_STATIC_DIR = _BASE_DIR / "static"

_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' https://upload.wikimedia.org; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

_RESYNC_ERROR_CODES = frozenset({"STALE_NODE", "NOT_DRIVER", "INVALID_LINK"})


def _compute_asset_version(static_dir: Path) -> str:
    """Content hash of all static assets so every change yields new, cache-busting URLs."""
    digest = hashlib.sha256()
    for path in sorted(p for p in static_dir.rglob("*") if p.is_file()):
        digest.update(path.relative_to(static_dir).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


class _SimpleRateLimiter:
    """Bounded sliding-window in-memory rate limiter with expired-key pruning."""

    def __init__(
        self,
        max_requests: int = 30,
        window_seconds: float = 60.0,
        max_keys: int = 2000,
    ) -> None:
        self._max = max_requests
        self._window = window_seconds
        self._max_keys = max_keys
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._hits.get(key)
        if bucket is None:
            bucket = deque()
            self._hits[key] = bucket
        else:
            self._hits.move_to_end(key)

        while bucket and (now - bucket[0]) > self._window:
            bucket.popleft()

        if len(bucket) >= self._max:
            return False

        bucket.append(now)
        self._prune(now)
        return True

    def _prune(self, now: float) -> None:
        while len(self._hits) > self._max_keys:
            self._hits.popitem(last=False)
        for stale_key in list(self._hits.keys())[:32]:
            bucket = self._hits[stale_key]
            if not bucket or (now - bucket[-1]) > self._window:
                self._hits.pop(stale_key, None)


def _normalize_client_ip(raw_ip: str) -> str:
    """Normalize IPv4/IPv6 rate-limit keys (unwrap IPv4-mapped IPv6 and mask IPv6 to /64)."""
    if not raw_ip:
        return "unknown"
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return raw_ip[:64]
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return addr.ipv4_mapped.compressed
        return str(ipaddress.ip_network(f"{addr.compressed}/64", strict=False))
    return addr.compressed


def _extract_client_ip(conn: Request | WebSocket) -> str:
    """Extract client IP safely (coalescing multiple X-Forwarded-For headers behind GFE)."""
    forwarded = ", ".join(conn.headers.getlist("x-forwarded-for"))
    if forwarded:
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            return _normalize_client_ip(parts[-1])
    raw_host = conn.client.host if conn.client else "unknown"
    return _normalize_client_ip(raw_host)


def _is_allowed_ws_origin(websocket: WebSocket) -> bool:
    """Prevent Cross-Site WebSocket Hijacking by validating Origin matches Host."""
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    host = websocket.headers.get("host")
    if not host:
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    return parsed.netloc.lower() == host.lower()


def _error_json(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def _parse_scroll_ratio(value: Any) -> float | None:
    """Return a finite float scroll ratio, or None for bools, non-numbers, and overflow."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        ratio = float(value)
    except OverflowError:
        return None
    return ratio if math.isfinite(ratio) else None


def _extract_team_settings(raw: dict[str, Any]) -> dict[str, str | None]:
    """Extract optional Host team customization fields from a WebSocket payload."""
    keys = (
        "team_a_name",
        "team_b_name",
        "team_a_meeting_url",
        "team_b_meeting_url",
        "team_a_notes",
        "team_b_notes",
    )
    return {key: str(raw[key]) if raw.get(key) is not None else None for key in keys}


def _parse_ws_json(
    raw_text: str, max_bytes: int
) -> tuple[dict[str, Any] | None, tuple[str, str] | None]:
    """Validate and decode a JSON object WebSocket frame with a string 'type' field."""
    if len(raw_text.encode("utf-8")) > max_bytes:
        return None, ("MESSAGE_TOO_LARGE", "Message exceeds size limit.")
    try:
        parsed = json.loads(raw_text)
    except ValueError:
        return None, ("INVALID_MESSAGE", "Malformed JSON.")
    if not isinstance(parsed, dict):
        return None, ("INVALID_MESSAGE", "Expected JSON object.")
    if not isinstance(parsed.get("type"), str):
        return None, ("INVALID_MESSAGE", "Missing message type.")
    return parsed, None


async def _resync_after_chess_move_error(
    exc: RoomError,
    code: str,
    player_id: str,
    room_manager: RoomManager,
    ws_manager: RoomConnectionManager,
) -> bool:
    """Re-anchor clients after a chess move failed post-pause.

    Errors raised before any clock pause (wrong role, out of turn, invalid link) change
    no shared state, so they are reported only to the sender. Returns True when the
    error must be swallowed because the failed move already ended the match.
    """
    if not exc.clock_resynced:
        return False
    try:
        room = room_manager.get_room(code)
    except RoomError:
        return False
    await ws_manager.broadcast_room_state(room)
    if room.phase == RoomPhase.REVEAL:
        return exc.code == "LINK_BLOCKED"
    if exc.code == "LINK_BLOCKED":
        sender = room.players.get(player_id)
        if sender is not None and sender.team_id is not None:
            await ws_manager.broadcast_link_states_update(room, sender.team_id)
    ws_manager.schedule_chess_flag_timer(code)
    return False


async def _dispatch_ws_message(
    msg_type: str,
    raw: dict[str, Any],
    code: str,
    player_id: str,
    room_manager: RoomManager,
    ws_manager: RoomConnectionManager,
    websocket: WebSocket,
    pick_limiter: _SimpleRateLimiter,
    action_limiter: _SimpleRateLimiter,
) -> None:
    """Dispatch an authenticated WebSocket message for a joined player."""
    if msg_type in {
        "navigate",
        "rollback",
        "suggest_link",
        "host_reshuffle_teams",
        "host_rename_teams",
        "team_handoff_driver",
        "pick_draft",
    }:
        if not action_limiter.allow(player_id):
            raise RoomError("RATE_LIMITED", "Too many rapid actions. Please slow down.")

    if msg_type == "host_assign_teams":
        room = room_manager.assign_teams(code, player_id)
        await ws_manager.broadcast_room_state(room)

    elif msg_type == "host_reshuffle_teams":
        room = room_manager.reshuffle_teams(code, player_id)
        await ws_manager.broadcast_room_state(room)

    elif msg_type == "host_rename_teams":
        room = room_manager.rename_teams(code, player_id, **_extract_team_settings(raw))
        await ws_manager.broadcast_room_state(room)

    elif msg_type == "host_confirm_teams":
        room = room_manager.confirm_teams(code, player_id, **_extract_team_settings(raw))
        await ws_manager.broadcast_room_state(room)

    elif msg_type == "team_handoff_driver":
        target_pid = str(raw.get("target_player_id") or "")[:64]
        room = room_manager.handoff_driver(code, player_id, target_pid)
        await ws_manager.broadcast_room_state(room)

    elif msg_type == "pick_draft":
        room, team_id, changed = room_manager.set_draft_pick(
            code,
            player_id,
            str(raw.get("title") or "")[:512],
        )
        if changed:
            await ws_manager.broadcast_team_room_state(room, team_id, exclude_player_id=player_id)

    elif msg_type == "pick_page":
        # Each pick costs upstream Wikipedia calls; throttle per player like the HTTP endpoints.
        if not pick_limiter.allow(player_id):
            raise RoomError("RATE_LIMITED", "Too many picks. Please wait a moment.")
        if room_manager.get_room(code).mode == GameMode.SOLO:
            start_title = str(raw.get("start_title") or "")[:256]
            target_title = str(raw.get("target_title") or "")[:256]
            if not start_title or not target_title:
                raise RoomError(
                    "INVALID_PICK", "Solo mode needs both a Starting and a Target article."
                )
            room = await room_manager.pick_solo_pages(code, player_id, start_title, target_title)
        else:
            room = await room_manager.pick_page(
                code,
                player_id,
                str(raw.get("title") or "")[:256],
            )
        await ws_manager.broadcast_room_state(room)
        if room.phase == RoomPhase.COUNTDOWN:
            ws_manager.schedule_countdown(code)

    elif msg_type == "navigate":
        expected_node_id = str(raw.get("expected_node_id") or "")[:64]
        link_id = str(raw.get("link_id") or "")[:32]
        try:
            result = await room_manager.navigate(code, player_id, expected_node_id, link_id)
        except RoomError as exc:
            if await _resync_after_chess_move_error(exc, code, player_id, room_manager, ws_manager):
                return
            raise
        room = room_manager.get_room(code)
        await ws_manager.broadcast_room_state(room)
        if result.article is not None:  # None when the mover flagged instead of moving
            await ws_manager.broadcast_team_article(
                room,
                result.team_id,
                result.article,
            )
            if room.is_chess:
                if result.rival_links_changed and room.phase == RoomPhase.RACING:
                    rival_id = result.team_id.other
                    await ws_manager.broadcast_link_states_update(room, rival_id)
                if room.phase == RoomPhase.RACING:
                    ws_manager.schedule_chess_flag_timer(code)
            if result.own_alerts or result.opponent_alerts or result.both_alerts:
                await ws_manager.broadcast_alerts(
                    room,
                    result.team_id,
                    result.own_alerts,
                    result.opponent_alerts,
                    result.both_alerts,
                )

    elif msg_type == "rollback":
        expected_node_id = str(raw.get("expected_node_id") or "")[:64]
        raw_ancestor = raw.get("target_ancestor_id")
        target_ancestor_id = str(raw_ancestor)[:64] if raw_ancestor else None
        try:
            rb = await room_manager.rollback(code, player_id, expected_node_id, target_ancestor_id)
        except RoomError as exc:
            if await _resync_after_chess_move_error(exc, code, player_id, room_manager, ws_manager):
                return
            raise
        room = room_manager.get_room(code)
        await ws_manager.broadcast_room_state(room)
        if rb.article is not None:  # None when the mover flagged instead of moving
            await ws_manager.broadcast_team_article(room, rb.team_id, rb.article)
            if room.is_chess and room.phase == RoomPhase.RACING:
                ws_manager.schedule_chess_flag_timer(code)
            if rb.opponent_alerts or rb.both_alerts:
                await ws_manager.broadcast_alerts(
                    room, rb.team_id, [], rb.opponent_alerts, rb.both_alerts
                )

    elif msg_type == "suggest_link":
        expected_node_id = str(raw.get("expected_node_id") or "")[:64]
        link_id = str(raw.get("link_id") or "")[:32]
        suggestion = room_manager.suggest_link(code, player_id, expected_node_id, link_id)
        if suggestion is not None:
            room = room_manager.get_room(code)
            sender = room.players.get(player_id)
            if sender is not None and sender.team_id is not None:
                await ws_manager.broadcast_team_link_ping(room, sender.team_id, suggestion)

    elif msg_type == "scroll_sync":
        room = room_manager.get_room(code)
        player = room.players.get(player_id)
        ratio = _parse_scroll_ratio(raw.get("scroll_ratio"))
        if player is not None and ratio is not None:
            await ws_manager.relay_scroll(room, player, ratio)

    elif msg_type == "runner_up_action":
        action = raw.get("action")
        if action not in {"continue", "reveal"}:
            raise RoomError("INVALID_ACTION", "Action must be continue or reveal.")
        room = room_manager.runner_up_action(code, player_id, action)
        await ws_manager.broadcast_room_state(room)

    elif msg_type == "host_play_again":
        # Authorize Host & REVEAL phase BEFORE cancelling room tasks
        room = room_manager.play_again(code, player_id)
        ws_manager.cancel_room_tasks(code)
        await ws_manager.broadcast_room_state(room)

    else:
        await ws_manager.send_error(websocket, "UNKNOWN_MESSAGE", "Unknown message type.")


def create_app(
    settings: Settings | None = None,
    wiki_client: WikiClientProtocol | None = None,
) -> FastAPI:
    """Create and configure the Wiki Chase FastAPI application."""
    cfg = settings or Settings()
    managed_wiki: MediaWikiClient | None = None
    active_wiki: WikiClientProtocol
    if wiki_client is None:
        managed_wiki = MediaWikiClient(cfg)
        active_wiki = managed_wiki
    else:
        active_wiki = wiki_client

    room_manager = RoomManager(settings=cfg, wiki_client=active_wiki)
    ws_manager = RoomConnectionManager(room_manager=room_manager)
    room_rate_limiter = _SimpleRateLimiter(max_requests=30, window_seconds=60.0)
    search_rate_limiter = _SimpleRateLimiter(max_requests=60, window_seconds=60.0)
    preview_rate_limiter = _SimpleRateLimiter(max_requests=120, window_seconds=60.0)
    random_rate_limiter = _SimpleRateLimiter(max_requests=20, window_seconds=60.0)
    pick_rate_limiter = _SimpleRateLimiter(max_requests=20, window_seconds=60.0)
    action_rate_limiter = _SimpleRateLimiter(max_requests=60, window_seconds=10.0)
    ws_connect_rate_limiter = _SimpleRateLimiter(max_requests=60, window_seconds=60.0)

    # FastAPI lifespan for clean startup/shutdown of background tasks & HTTP client
    # Source: https://fastapi.tiangolo.com/advanced/events/
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async def _evict_loop() -> None:
            while True:
                await asyncio.sleep(cfg.room_cleanup_interval_seconds)
                for evicted_code in room_manager.evict_idle_rooms():
                    ws_manager.cancel_room_tasks(evicted_code)

        evict_task = asyncio.create_task(_evict_loop())
        try:
            yield
        finally:
            evict_task.cancel()
            await ws_manager.cancel_all_tasks()
            if managed_wiki is not None:
                await managed_wiki.close()

    docs_url = "/docs" if cfg.enable_openapi_docs else None
    redoc_url = "/redoc" if cfg.enable_openapi_docs else None
    openapi_url = "/openapi.json" if cfg.enable_openapi_docs else None

    app = FastAPI(
        title="Wiki Chase",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
    )
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    asset_version = _compute_asset_version(_STATIC_DIR)
    asset_base = f"/assets/{asset_version}"
    # Versioned mount: relative ES module imports resolve inside the same hashed path,
    # so browsers can never mix a fresh page with stale cached JS/CSS.
    app.mount(asset_base, StaticFiles(directory=str(_STATIC_DIR)), name="assets")
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    # Isolated passcode access gate (registered BEFORE security_headers_middleware so
    # Starlette's LIFO ordering ensures strict security headers wrap all gate responses).
    install_access_gate(
        app,
        config=AccessGateConfig(
            access_code=cfg.access_code,
            access_code_file=cfg.access_code_file,
            access_cookie_ttl_seconds=cfg.access_cookie_ttl_seconds,
            room_access_cookie_ttl_seconds=cfg.room_access_cookie_ttl_seconds,
        ),
        templates=templates,
        asset_base=asset_base,
        room_exists=room_manager.has_active_room,
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP_HEADER
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if (
            request.url.path.startswith("/assets/")
            and response.status_code == 200
            and request.method in {"GET", "HEAD"}
        ):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-cache"
        forwarded_proto = [
            p.strip().lower()
            for p in ", ".join(request.headers.getlist("x-forwarded-proto")).split(",")
            if p.strip()
        ]
        if request.url.scheme == "https" or (forwarded_proto and forwarded_proto[-1] == "https"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request,
        _exc: RequestValidationError,
    ) -> JSONResponse:
        return _error_json(422, "VALIDATION_ERROR", "Invalid request payload.")

    @app.exception_handler(RoomError)
    async def room_error_handler(_request: Request, exc: RoomError) -> JSONResponse:
        status = 404 if exc.code == "ROOM_NOT_FOUND" else 400
        return _error_json(status, exc.code, exc.message)

    @app.exception_handler(WikiNotFoundError)
    async def wiki_not_found_handler(_request: Request, exc: WikiNotFoundError) -> JSONResponse:
        return _error_json(404, "ARTICLE_NOT_FOUND", str(exc))

    @app.exception_handler(WikiClientError)
    async def wiki_error_handler(_request: Request, exc: WikiClientError) -> JSONResponse:
        return _error_json(502, "WIKI_UPSTREAM_ERROR", str(exc))

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled HTTP exception", exc_info=exc)
        return _error_json(500, "INTERNAL_ERROR", "An unexpected error occurred.")

    @app.get("/health")
    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        # /health is safe through Google Cloud Run GFE (which reserves /healthz externally).
        return {"status": "ok"}

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(_STATIC_DIR / "favicon.svg", media_type="image/svg+xml")

    @app.get("/", response_class=HTMLResponse)
    async def index_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "index.html", {"asset_base": asset_base})

    @app.get("/room/{room_code}", response_class=HTMLResponse)
    async def room_page(request: Request, room_code: str) -> HTMLResponse:
        clean_code = re.sub(r"[^A-Z0-9]", "", room_code.upper())[:12]
        return templates.TemplateResponse(
            request, "room.html", {"room_code": clean_code, "asset_base": asset_base}
        )

    @app.post("/api/rooms", response_model=CreateRoomResponse, status_code=201)
    async def create_room_endpoint(
        request: Request,
        payload: CreateRoomRequest,
    ) -> Any:
        client_ip = _extract_client_ip(request)
        if not room_rate_limiter.allow(client_ip):
            return _error_json(429, "RATE_LIMITED", "Too many rooms created. Please wait.")
        room = room_manager.create_room(
            mode=payload.mode,
            time_limit_seconds=payload.time_limit_seconds,
            chess_time_control=payload.chess_time_control,
            chess_visibility=payload.chess_visibility,
        )
        return CreateRoomResponse(room_code=room.room_code, join_url=f"/room/{room.room_code}")

    @app.get("/api/wiki/search")
    async def wiki_search(
        request: Request,
        q: str = Query(default="", max_length=120),
        limit: int = Query(default=10, ge=1, le=15),
    ) -> Any:
        if not search_rate_limiter.allow(_extract_client_ip(request)):
            return _error_json(429, "RATE_LIMITED", "Too many search requests. Please slow down.")
        results = await active_wiki.search_titles(q, limit=limit)
        return {"results": results}

    @app.get("/api/wiki/preview")
    async def wiki_preview(
        request: Request,
        title: str = Query(min_length=1, max_length=256),
    ) -> Any:
        if not preview_rate_limiter.allow(_extract_client_ip(request)):
            return _error_json(429, "RATE_LIMITED", "Too many preview requests. Please slow down.")
        preview = await active_wiki.fetch_preview(title)
        return preview.model_dump(mode="json")

    @app.get("/api/wiki/random")
    async def wiki_random(request: Request) -> Any:
        if not random_rate_limiter.allow(_extract_client_ip(request)):
            return _error_json(
                429, "RATE_LIMITED", "Too many random article requests. Please wait."
            )
        article = await active_wiki.fetch_random_eligible()
        try:
            preview = await active_wiki.fetch_preview(article.canonical_title)
        except WikiClientError:
            preview = ArticlePreview(
                title=article.canonical_title,
                display_title=article.display_title,
            )
        return {
            "title": article.canonical_title,
            "display_title": article.display_title,
            "preview": preview.model_dump(mode="json"),
        }

    @app.websocket("/ws/{room_code}")
    async def websocket_endpoint(websocket: WebSocket, room_code: str) -> None:
        if not _is_allowed_ws_origin(websocket):
            await websocket.close(code=1008)
            return

        code = room_code.upper()
        if (
            not code
            or not re.fullmatch(r"[A-Z0-9]{1,12}", code)
            or not room_manager.has_active_room(code)
        ):
            await websocket.close(code=1008)
            return

        if not ws_connect_rate_limiter.allow(_extract_client_ip(websocket)):
            await websocket.close(code=1008)
            return

        if ws_manager.is_room_at_joined_cap(code, max_per_room=cfg.max_ws_connections_per_room):
            await websocket.close(code=1008)
            return

        async def _safe_close_ws(close_code: int = 1008) -> None:
            if websocket.application_state != WebSocketState.DISCONNECTED:
                try:
                    await websocket.close(code=close_code)
                except (WebSocketDisconnect, WebSocketDisconnected, RuntimeError):
                    pass

        async def _reject_prejoin(err_code: str, err_msg: str) -> None:
            await ws_manager.send_error(websocket, err_code, err_msg)
            await _safe_close_ws(1008)

        async def _await_ws_join() -> str | None:
            """Require a valid 'join' as the first frame within ws_join_timeout_seconds."""
            try:
                raw_text = await asyncio.wait_for(
                    websocket.receive_text(), timeout=cfg.ws_join_timeout_seconds
                )
            except TimeoutError:
                await _reject_prejoin("JOIN_TIMEOUT", "Timed out waiting for room join.")
                return None
            except KeyError:
                await _reject_prejoin("INVALID_MESSAGE", "Text JSON frames are required.")
                return None

            if (
                websocket.application_state != WebSocketState.CONNECTED
                or websocket.client_state == WebSocketState.DISCONNECTED
                or not ws_manager.is_active_unjoined(websocket)
            ):
                return None

            raw, parse_err = _parse_ws_json(raw_text, cfg.max_ws_message_bytes)
            if parse_err is not None or raw is None:
                err_code, err_msg = parse_err or ("INVALID_MESSAGE", "Invalid message.")
                await _reject_prejoin(err_code, err_msg)
                return None

            if raw["type"] != "join":
                await _reject_prejoin("NOT_JOINED", "Join the room before sending actions.")
                return None

            try:
                player, is_late_join = room_manager.join_room_with_meta(
                    code,
                    nickname=str(raw.get("nickname") or ""),
                    client_token=str(raw.get("client_token") or ""),
                )
            except RoomError as exc:
                await _reject_prejoin(exc.code, exc.message)
                return None

            await ws_manager.register(code, player.player_id, websocket)
            room = room_manager.get_room(code)
            await ws_manager.broadcast_room_state(room, exclude_player_id=player.player_id)
            await ws_manager.send_resync_to_player(room, player)
            if is_late_join:
                await ws_manager.broadcast_player_joined(room, player)
            return player.player_id

        player_id: str | None = None
        try:
            await websocket.accept()
            acquired = await ws_manager.acquire_unjoined_socket(
                code,
                websocket,
                max_per_room=cfg.max_ws_connections_per_room,
            )
            if not acquired:
                await _safe_close_ws(1008)
                return

            player_id = await _await_ws_join()
            if player_id is None:
                return

            while True:
                try:
                    raw_text = await websocket.receive_text()
                except KeyError:
                    await ws_manager.send_error(
                        websocket, "INVALID_MESSAGE", "Text JSON frames are required."
                    )
                    continue

                raw, parse_err = _parse_ws_json(raw_text, cfg.max_ws_message_bytes)
                if parse_err is not None or raw is None:
                    err_code, err_msg = parse_err or ("INVALID_MESSAGE", "Invalid message.")
                    await ws_manager.send_error(websocket, err_code, err_msg)
                    continue

                msg_type = raw["type"]
                if msg_type == "join":
                    await ws_manager.send_error(
                        websocket, "ALREADY_JOINED", "Already joined this room."
                    )
                    continue

                try:
                    await _dispatch_ws_message(
                        msg_type=msg_type,
                        raw=raw,
                        code=code,
                        player_id=player_id,
                        room_manager=room_manager,
                        ws_manager=ws_manager,
                        websocket=websocket,
                        pick_limiter=pick_rate_limiter,
                        action_limiter=action_rate_limiter,
                    )
                except RoomError as exc:
                    await ws_manager.send_error(websocket, exc.code, exc.message)
                    if exc.code in _RESYNC_ERROR_CODES:
                        try:
                            room = room_manager.get_room(code)
                            player = room.players.get(player_id)
                            if player is not None:
                                await ws_manager.send_resync_to_player(room, player)
                        except RoomError:
                            pass
                except (WebSocketDisconnect, WebSocketDisconnected):
                    raise
                except Exception:
                    # One bad message must not drop the socket (which would end the room
                    # if the sender is the host); report it and keep serving.
                    logger.exception("Unhandled error processing %r in room %s", msg_type, code)
                    await ws_manager.send_error(
                        websocket, "INTERNAL_ERROR", "Something went wrong. Please retry."
                    )

        except (WebSocketDisconnect, WebSocketDisconnected):
            pass
        except Exception:
            logger.exception("Unexpected WebSocket error in room %s", code)
        finally:
            ws_manager.release_unjoined_socket(websocket)
            if player_id is not None:
                removed = ws_manager.unregister(code, player_id, websocket)
                if removed:
                    ended = room_manager.handle_disconnect(code, player_id)
                    try:
                        room = room_manager.get_room(code)
                    except RoomError:
                        room = None
                    if room is not None:
                        if ended:
                            await ws_manager.broadcast_room_ended(room)
                        else:
                            await ws_manager.broadcast_room_state(room)

    return app


app = create_app()
