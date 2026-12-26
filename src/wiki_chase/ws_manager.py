"""Per-room WebSocket connection manager with strict recipient-scoped projection."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import OrderedDict
from typing import Any

from fastapi import WebSocket

from wiki_chase.models import (
    CHESS_TIME_CONTROLS,
    ArticleData,
    ChessTimeControl,
    ChessVisibility,
    DramaAlert,
    LinkSuggestion,
    NodeStatus,
    Player,
    RoomPhase,
    TeamId,
    TeamState,
)
from wiki_chase.room_manager import Room, RoomError, RoomManager
from wiki_chase.wiki_sanitizer import build_source_url, normalize_wiki_title

logger = logging.getLogger(__name__)

# Close code sent to a socket replaced by a newer connection with the same session token
# (e.g. a duplicated browser tab). Clients must not auto-reconnect on this code.
SUPERSEDED_CLOSE_CODE = 4001
MAX_WS_UNJOINED_PER_ROOM = 8
MAX_WS_UNJOINED_GLOBAL = 24
_CHESS_IN_FLIGHT_POLL_SECONDS = 0.25

_SCROLL_ALLOWED_PHASES = frozenset(
    {RoomPhase.RACING, RoomPhase.WINNER_DECLARED, RoomPhase.FINISHED_CONTINUE}
)


def _serialize_nodes(
    room: Room,
    team_id: TeamId,
    include_titles: bool,
) -> list[dict[str, Any]]:
    team = room.teams[team_id]
    serialized: list[dict[str, Any]] = []
    for node in team.nodes.values():
        entry: dict[str, Any] = {
            "node_id": node.node_id,
            "parent_id": node.parent_id,
            "depth": node.depth,
            "status": node.status.value,
            "entered_at_ms": node.entered_at_ms,
            "left_at_ms": node.left_at_ms,
        }
        if include_titles or node.depth == 0 or node.status == NodeStatus.TARGET:
            # Start and Target articles are public knowledge once the race begins
            entry["canonical_title"] = node.canonical_title
            entry["display_title"] = node.display_title
            entry["source_url"] = build_source_url(node.canonical_title)
        else:
            entry["canonical_title"] = None
            entry["display_title"] = None
            entry["source_url"] = None
        serialized.append(entry)
    return serialized


def project_room_state(room: Room, viewer: Player, manager: RoomManager) -> dict[str, Any]:
    """Build a recipient-scoped room_state payload with zero leakage of opponent secrets."""
    is_reveal = room.phase == RoomPhase.REVEAL
    show_start_target = room.phase not in {
        RoomPhase.LOBBY,
        RoomPhase.TEAM_ASSIGNMENT,
        RoomPhase.PAGE_PICK,
    }

    players_payload = [
        {
            "player_id": p.player_id,
            "nickname": p.nickname,
            "is_host": p.is_host,
            "team_id": p.team_id.value if p.team_id else None,
            "connected": p.connected,
        }
        for p in sorted(room.players.values(), key=lambda x: x.join_order)
    ]

    teams_payload: dict[str, Any] = {}
    viewer_team = room.teams.get(viewer.team_id) if viewer.team_id else None
    viewer_finished = viewer_team is not None and viewer_team.finished_at_ms is not None
    is_open_chess_racing = (
        room.is_chess
        and room.chess_visibility == ChessVisibility.OPEN
        and room.phase == RoomPhase.RACING
    )
    for team_id, team in room.teams.items():
        is_own = viewer.team_id == team_id
        # A finished team (or Open Board Chess while racing) sees rival titles
        include_titles = is_own or is_reveal or viewer_finished or is_open_chess_racing
        # Private team call links & notes stay scoped to that team (plus Host during setup)
        include_private_info = is_own or (
            room.phase == RoomPhase.TEAM_ASSIGNMENT and viewer.is_host
        )
        teams_payload[team_id.value] = {
            "team_id": team_id.value,
            "name": team.name,
            "meeting_url": team.meeting_url if include_private_info else None,
            "notes": team.notes if include_private_info else None,
            "driver_player_id": team.driver_player_id,
            "draft_pick_title": (
                team.draft_pick_title if (is_own and room.phase == RoomPhase.PAGE_PICK) else None
            ),
            "has_picked": team.picked_title is not None,
            "picked_display_title": team.picked_display_title if include_titles else None,
            "current_node_id": team.current_node_id,
            "active_hops": team.active_hops,
            "total_moves": team.total_moves,
            "rollback_count": team.rollback_count,
            "dead_end_count": team.dead_end_count,
            "last_move_at_ms": team.last_move_at_ms,
            "avg_move_ms": team.avg_move_ms,
            "finished_at_ms": team.finished_at_ms,
            "claimed_count": len(team.claimed_canonical_titles),
            "nodes": _serialize_nodes(room, team_id, include_titles=include_titles),
        }

    awards_payload = (
        [a.model_dump(mode="json") for a in manager.get_awards(room.room_code)] if is_reveal else []
    )

    chess_payload: dict[str, Any] | None = None
    if room.is_chess:
        tc = room.chess_time_control or ChessTimeControl.RAPID_5_5
        initial_ms, increment_ms = CHESS_TIME_CONTROLS[tc]
        clocks_ms = {
            tid.value: (
                manager.effective_chess_remaining_ms(room, tid)
                if team.chess_remaining_ms is not None
                else initial_ms
            )
            for tid, team in room.teams.items()
        }
        last_move_payload: dict[str, Any] | None = None
        if room.chess_last_move is not None:
            lm_team_id = room.chess_last_move["team_id"]
            show_lm_title = (
                (viewer.team_id is not None and viewer.team_id.value == lm_team_id)
                or room.chess_visibility == ChessVisibility.OPEN
                or is_reveal
                or viewer_finished
            )
            last_move_payload = {
                "team_id": lm_team_id,
                "kind": room.chess_last_move["kind"],
                "steps": room.chess_last_move["steps"],
                "move_number": room.chess_last_move["move_number"],
                "display_title": (room.chess_last_move["display_title"] if show_lm_title else None),
            }
        chess_payload = {
            "time_control": tc.value,
            "initial_ms": initial_ms,
            "increment_ms": increment_ms,
            "visibility": room.chess_visibility.value,
            "first_mover_team_id": (
                room.chess_first_mover.value if room.chess_first_mover else None
            ),
            "active_turn_team_id": (
                room.chess_active_turn.value if room.chess_active_turn else None
            ),
            "turn_number": room.chess_turn_number,
            "final_move_team_id": (
                room.chess_final_move_team_id.value if room.chess_final_move_team_id else None
            ),
            "outcome": room.chess_outcome,
            "move_in_flight": room.chess_move_in_flight,
            "clocks_ms": clocks_ms,
            "last_move": last_move_payload,
        }

    return {
        "type": "room_state",
        "room_code": room.room_code,
        "mode": room.mode.value,
        "phase": room.phase.value,
        "time_limit_seconds": room.time_limit_seconds,
        "start_title": room.start_title if show_start_target else None,
        "target_title": room.target_title if show_start_target else None,
        "winner_team_id": room.winner_team_id.value if room.winner_team_id else None,
        "race_started_epoch_ms": room.race_started_epoch_ms,
        "elapsed_ms": room.elapsed_ms(),
        "countdown_remaining_ms": room.countdown_remaining_ms(),
        "end_reason": room.end_reason,
        "chess": chess_payload,
        "self": {
            "player_id": viewer.player_id,
            "nickname": viewer.nickname,
            "is_host": viewer.is_host,
            "team_id": viewer.team_id.value if viewer.team_id else None,
            "is_driver": (
                viewer.team_id is not None
                and room.teams[viewer.team_id].driver_player_id == viewer.player_id
            ),
        },
        "players": players_payload,
        "teams": teams_payload,
        "awards": awards_payload,
    }


_ACTIVE_PATH_STATUSES = frozenset({NodeStatus.ACTIVE, NodeStatus.ANCESTOR, NodeStatus.TARGET})


def _compute_link_states(
    room: Room,
    team: TeamState,
    article: ArticleData,
) -> dict[str, str]:
    """Classify outgoing links as 'blocked' (chess rival claim), 'visited', or 'dead_end'."""
    active_norms: set[str] = set()
    dead_norms: set[str] = set()
    active_direct_ids: set[str] = set()
    dead_direct_ids: set[str] = set()

    for node in team.nodes.values():
        norm = normalize_wiki_title(node.canonical_title)
        if node.status in _ACTIVE_PATH_STATUSES:
            active_norms.add(norm)
            if node.parent_id == team.current_node_id and node.clicked_link_id:
                active_direct_ids.add(node.clicked_link_id)
        elif node.status == NodeStatus.DEAD_END:
            dead_norms.add(norm)
            if node.parent_id == team.current_node_id and node.clicked_link_id:
                dead_direct_ids.add(node.clicked_link_id)

    dead_norms -= active_norms

    link_states: dict[str, str] = {}
    for link_id, target_title in article.link_map.items():
        if room.is_chess and room.is_link_blocked_for_team(team.team_id, target_title):
            link_states[link_id] = "blocked"
            continue
        raw_norm = normalize_wiki_title(target_title)
        resolved = team.resolved_redirects.get(raw_norm, raw_norm)
        if link_id in active_direct_ids or resolved in active_norms:
            link_states[link_id] = "visited"
        elif link_id in dead_direct_ids or resolved in dead_norms:
            link_states[link_id] = "dead_end"
    return link_states


def _own_article_payload(
    room: Room,
    team_id: TeamId,
    article: ArticleData,
) -> dict[str, Any]:
    team = room.teams[team_id]
    active_path = [
        {
            "node_id": n.node_id,
            "display_title": n.display_title,
            "depth": n.depth,
        }
        for n in team.active_path()
    ]
    return {
        "type": "own_article",
        "node_id": team.current_node_id,
        "canonical_title": article.canonical_title,
        "display_title": article.display_title,
        "source_url": article.source_url,
        "html": article.own_html,
        "link_sections": [section.model_dump(mode="json") for section in article.link_sections],
        "link_states": _compute_link_states(room, team, article),
        "suggestions": [s.model_dump(mode="json") for s in team.suggestions],
        "outgoing_link_count": article.outgoing_link_count,
        "unique_link_count": len(article.normalized_targets),
        "active_path": active_path,
    }


class RoomConnectionManager:
    """Tracks WebSocket connections per room and handles projected fan-out and timers.

    Source: https://fastapi.tiangolo.com/advanced/websockets/
    """

    def __init__(self, room_manager: RoomManager) -> None:
        self._rooms = room_manager
        self._connections: dict[str, dict[str, WebSocket]] = {}
        self._unjoined: OrderedDict[WebSocket, str] = OrderedDict()
        self._tasks: dict[str, list[asyncio.Task[None]]] = {}
        self._chess_flag_tasks: dict[str, asyncio.Task[None]] = {}
        self._last_scroll_at: dict[str, float] = {}

    async def _close_evicted_socket(self, evicted_ws: WebSocket, evicted_code: str) -> None:
        try:
            await evicted_ws.close(code=1008)
        except Exception:  # noqa: BLE001
            logger.debug("Ignored error closing evicted unjoined WebSocket in %s", evicted_code)

    def is_room_at_joined_cap(self, room_code: str, *, max_per_room: int) -> bool:
        """Return True when all per-room slots are already occupied by joined players."""
        return len(self._connections.get(room_code.upper(), {})) >= max_per_room

    def is_active_unjoined(self, websocket: WebSocket) -> bool:
        """Return True while an accepted handshaking socket still holds its unjoined slot."""
        return websocket in self._unjoined

    async def acquire_unjoined_socket(
        self,
        room_code: str,
        websocket: WebSocket,
        *,
        max_per_room: int,
    ) -> bool:
        """Admit an accepted handshaking socket, evicting oldest unjoined sockets first."""
        code = room_code.upper()
        joined_count = len(self._connections.get(code, {}))
        if joined_count >= max_per_room:
            return False

        per_room_budget = min(MAX_WS_UNJOINED_PER_ROOM, max_per_room - joined_count)
        to_evict: list[tuple[WebSocket, str]] = []
        room_unjoined = [ws for ws, c in self._unjoined.items() if c == code]
        while room_unjoined and len(room_unjoined) >= per_room_budget:
            evicted_ws = room_unjoined.pop(0)
            self._unjoined.pop(evicted_ws, None)
            to_evict.append((evicted_ws, code))

        while self._unjoined and len(self._unjoined) >= MAX_WS_UNJOINED_GLOBAL:
            oldest_ws, oldest_code = self._unjoined.popitem(last=False)
            to_evict.append((oldest_ws, oldest_code))

        self._unjoined[websocket] = code
        for evicted_ws, evicted_code in to_evict:
            await self._close_evicted_socket(evicted_ws, evicted_code)
        return True

    def release_unjoined_socket(self, websocket: WebSocket) -> None:
        self._unjoined.pop(websocket, None)

    async def register(self, room_code: str, player_id: str, websocket: WebSocket) -> None:
        code = room_code.upper()
        self.release_unjoined_socket(websocket)
        room_conns = self._connections.setdefault(code, {})
        # Remove any stray binding of this websocket to another player_id
        for pid, existing_ws in list(room_conns.items()):
            if existing_ws is websocket and pid != player_id:
                room_conns.pop(pid, None)
        # Update mapping synchronously BEFORE awaiting close so concurrent same-token joins
        # supersede each other in chain without leaking untracked sockets.
        prior = room_conns.get(player_id)
        room_conns[player_id] = websocket
        if prior is not None and prior is not websocket:
            try:
                await prior.close(code=SUPERSEDED_CLOSE_CODE)
            except Exception:  # noqa: BLE001
                logger.debug("Ignored error closing superseded WebSocket for %s", player_id)

    def unregister(self, room_code: str, player_id: str, websocket: WebSocket) -> bool:
        code = room_code.upper()
        room_conns = self._connections.get(code)
        self._last_scroll_at.pop(player_id, None)
        if not room_conns:
            return False
        if room_conns.get(player_id) is websocket:
            room_conns.pop(player_id, None)
            if not room_conns:
                self._connections.pop(code, None)
            return True
        return False

    def cancel_chess_flag_timer(self, room_code: str) -> None:
        code = room_code.upper()
        current = asyncio.current_task()
        task = self._chess_flag_tasks.pop(code, None)
        if task is not None and task is not current and not task.done():
            task.cancel()

    def cancel_room_tasks(self, room_code: str) -> None:
        code = room_code.upper()
        current = asyncio.current_task()
        self.cancel_chess_flag_timer(code)
        for task in self._tasks.pop(code, []):
            # A room task (e.g. the time-limit watcher) may itself trigger the REVEAL
            # broadcast that cancels room tasks; never cancel the task doing the work.
            if task is not current and not task.done():
                task.cancel()

    async def cancel_all_tasks(self) -> None:
        for code in set(self._tasks.keys()) | set(self._chess_flag_tasks.keys()):
            self.cancel_room_tasks(code)

    async def _safe_send(self, websocket: WebSocket, payload: dict[str, Any]) -> None:
        try:
            await websocket.send_json(payload)
        except Exception:  # noqa: BLE001
            logger.debug("Failed to deliver WebSocket frame; client likely disconnected.")

    async def send_error(self, websocket: WebSocket, code: str, message: str) -> None:
        await self._safe_send(websocket, {"type": "error", "code": code, "message": message})

    async def broadcast_room_state(
        self,
        room: Room,
        exclude_player_id: str | None = None,
    ) -> None:
        if room.phase == RoomPhase.REVEAL:
            self.cancel_room_tasks(room.room_code)
        room_conns = dict(self._connections.get(room.room_code, {}))
        for player_id, ws in room_conns.items():
            if exclude_player_id is not None and player_id == exclude_player_id:
                continue
            player = room.players.get(player_id)
            if player is not None:
                await self._safe_send(ws, project_room_state(room, player, self._rooms))

    async def broadcast_team_room_state(
        self,
        room: Room,
        team_id: TeamId,
        exclude_player_id: str | None = None,
    ) -> None:
        room_conns = dict(self._connections.get(room.room_code, {}))
        for player_id, ws in room_conns.items():
            if exclude_player_id is not None and player_id == exclude_player_id:
                continue
            player = room.players.get(player_id)
            if player is not None and player.team_id == team_id:
                await self._safe_send(ws, project_room_state(room, player, self._rooms))

    async def send_resync_to_player(self, room: Room, player: Player) -> None:
        ws = self._connections.get(room.room_code, {}).get(player.player_id)
        if ws is None:
            return
        await self._safe_send(ws, project_room_state(room, player, self._rooms))

        if (
            room.phase
            in {
                RoomPhase.RACING,
                RoomPhase.WINNER_DECLARED,
                RoomPhase.FINISHED_CONTINUE,
            }
            and player.team_id is not None
        ):
            own_team = room.teams[player.team_id]
            if own_team.current_node_id and own_team.current_node_id in room.node_articles:
                own_art = room.node_articles[own_team.current_node_id]
                await self._safe_send(ws, _own_article_payload(room, player.team_id, own_art))

    async def broadcast_team_article(
        self,
        room: Room,
        team_id: TeamId,
        article: ArticleData,
    ) -> None:
        room_conns = dict(self._connections.get(room.room_code, {}))
        own_msg = _own_article_payload(room, team_id, article)

        for player_id, ws in room_conns.items():
            player = room.players.get(player_id)
            if player is not None and player.team_id == team_id:
                await self._safe_send(ws, own_msg)

    async def broadcast_link_states_update(
        self,
        room: Room,
        team_id: TeamId,
    ) -> None:
        """Push in-place link_states and pruned suggestions without reloading article HTML."""
        if room.phase != RoomPhase.RACING:
            return
        team = room.teams.get(team_id)
        if team is None or not team.current_node_id:
            return
        article = room.node_articles.get(team.current_node_id)
        if article is None:
            return
        payload = {
            "type": "link_states_update",
            "node_id": team.current_node_id,
            "link_states": _compute_link_states(room, team, article),
            "suggestions": [s.model_dump(mode="json") for s in team.suggestions],
        }
        room_conns = dict(self._connections.get(room.room_code, {}))
        for player_id, ws in room_conns.items():
            player = room.players.get(player_id)
            if player is not None and player.team_id == team_id:
                await self._safe_send(ws, payload)

    async def broadcast_alerts(
        self,
        room: Room,
        source_team_id: TeamId,
        own_alerts: list[DramaAlert],
        opponent_alerts: list[DramaAlert],
        both_alerts: list[DramaAlert],
    ) -> None:
        room_conns = dict(self._connections.get(room.room_code, {}))
        for player_id, ws in room_conns.items():
            player = room.players.get(player_id)
            if player is None or player.team_id is None:
                continue
            to_send: list[DramaAlert] = list(both_alerts)
            if player.team_id == source_team_id:
                to_send.extend(own_alerts)
            else:
                to_send.extend(opponent_alerts)
            for alert in to_send:
                await self._safe_send(
                    ws,
                    {
                        "type": "drama_alert",
                        "kind": alert.kind,
                        "team_id": alert.team_id.value,
                        "message": alert.message,
                        "steps": alert.steps,
                    },
                )

    async def relay_scroll(self, room: Room, sender: Player, scroll_ratio: float) -> None:
        if room.phase not in _SCROLL_ALLOWED_PHASES or sender.team_id is None:
            return
        team = room.teams[sender.team_id]
        if team.driver_player_id != sender.player_id:
            return
        if not math.isfinite(scroll_ratio):
            return

        now = time.monotonic()
        if (now - self._last_scroll_at.get(sender.player_id, 0.0)) < 0.08:
            return
        self._last_scroll_at[sender.player_id] = now

        clamped = max(0.0, min(1.0, float(scroll_ratio)))
        room_conns = dict(self._connections.get(room.room_code, {}))
        for player_id, ws in room_conns.items():
            if player_id == sender.player_id:
                continue
            peer = room.players.get(player_id)
            if peer is None or peer.team_id is None:
                continue
            if peer.team_id == sender.team_id:
                await self._safe_send(ws, {"type": "teammate_scroll", "scroll_ratio": clamped})

    async def broadcast_team_link_ping(
        self,
        room: Room,
        team_id: TeamId,
        suggestion: LinkSuggestion,
    ) -> None:
        """Broadcast a teammate link suggestion strictly to connected members of the same team."""
        team = room.teams.get(team_id)
        if team is None or team.current_node_id is None:
            return
        payload = {
            "type": "teammate_link_ping",
            "node_id": team.current_node_id,
            "ping": suggestion.model_dump(mode="json"),
            "suggestions": [s.model_dump(mode="json") for s in team.suggestions],
        }
        room_conns = dict(self._connections.get(room.room_code, {}))
        for player_id, ws in room_conns.items():
            peer = room.players.get(player_id)
            if peer is not None and peer.team_id == team_id:
                await self._safe_send(ws, payload)

    async def broadcast_player_joined(self, room: Room, player: Player) -> None:
        """Notify connected peers when a latecomer joins an active 2-Team match."""
        if player.team_id is None:
            return
        team = room.teams.get(player.team_id)
        if team is None:
            return
        payload = {
            "type": "player_joined",
            "nickname": player.nickname,
            "team_id": player.team_id.value,
            "team_name": team.name,
        }
        room_conns = dict(self._connections.get(room.room_code, {}))
        for pid, ws in room_conns.items():
            if pid != player.player_id:
                await self._safe_send(ws, payload)

    async def broadcast_room_ended(self, room: Room) -> None:
        self.cancel_room_tasks(room.room_code)
        room_conns = dict(self._connections.get(room.room_code, {}))
        payload = {"type": "room_ended", "reason": room.end_reason or "Game over."}
        for ws in room_conns.values():
            await self._safe_send(ws, payload)

    def schedule_countdown(self, room_code: str) -> None:
        code = room_code.upper()
        self.cancel_room_tasks(code)

        async def _run_countdown() -> None:
            # Sleep until the deadline clients were shown, not a fresh full countdown.
            try:
                remaining_ms = self._rooms.get_room(code).countdown_remaining_ms() or 0
            except RoomError:
                return
            if remaining_ms > 0:
                await asyncio.sleep(remaining_ms / 1000)
            try:
                room = self._rooms.get_room(code)
                if room.phase != RoomPhase.COUNTDOWN:
                    return
                await self._rooms.start_race(code)
            except RoomError as exc:
                logger.warning("Countdown failed for room %s: %s", code, exc.message)
                try:
                    room = self._rooms.revert_countdown_to_pick(code)
                    await self.broadcast_room_state(room)
                    room_conns = dict(self._connections.get(code, {}))
                    for ws in room_conns.values():
                        await self.send_error(
                            ws,
                            exc.code,
                            f"Could not start race ({exc.message}). Please pick again.",
                        )
                except RoomError:
                    return
                return
            except Exception:
                logger.exception("Unexpected error during countdown for room %s", code)
                return

            for player_id in list(self._connections.get(code, {}).keys()):
                player = room.players.get(player_id)
                if player is not None:
                    await self.send_resync_to_player(room, player)

            if room.is_chess:
                self.schedule_chess_flag_timer(code)
            elif room.time_limit_seconds is not None:
                self._schedule_time_limit(code, room.time_limit_seconds)

        task = asyncio.create_task(_run_countdown())
        self._tasks.setdefault(code, []).append(task)

    def schedule_chess_flag_timer(self, room_code: str) -> None:
        """Schedule a single server-side flag timer for the active chess turn."""
        code = room_code.upper()
        self.cancel_chess_flag_timer(code)
        try:
            room = self._rooms.get_room(code)
        except RoomError:
            return
        if (
            not room.is_chess
            or room.phase != RoomPhase.RACING
            or room.chess_move_in_flight
            or room.chess_active_turn is None
        ):
            return

        async def _watch_chess_flag() -> None:
            while True:
                try:
                    current_room = self._rooms.get_room(code)
                except RoomError:
                    return
                if (
                    not current_room.is_chess
                    or current_room.phase != RoomPhase.RACING
                    or current_room.chess_active_turn is None
                ):
                    return
                if current_room.chess_move_in_flight:
                    # The clock is frozen during a fetch; keep watching so a failed move
                    # (expected or not) never leaves the turn without a flag timer.
                    await asyncio.sleep(_CHESS_IN_FLIGHT_POLL_SECONDS)
                    continue
                remaining_ms = self._rooms.effective_chess_remaining_ms(
                    current_room, current_room.chess_active_turn
                )
                if remaining_ms <= 0:
                    if self._rooms.check_chess_clock(code):
                        await self.broadcast_room_state(current_room)
                    return
                await asyncio.sleep(max(0.005, (remaining_ms + 10) / 1000.0))

        self._chess_flag_tasks[code] = asyncio.create_task(_watch_chess_flag())

    def _schedule_time_limit(self, room_code: str, limit_seconds: int) -> None:
        async def _watch_limit() -> None:
            await asyncio.sleep(limit_seconds)
            try:
                if self._rooms.check_time_limit(room_code):
                    room = self._rooms.get_room(room_code)
                    await self.broadcast_room_state(room)
            except RoomError:
                return
            except Exception:
                logger.exception("Unexpected error in time-limit watcher for %s", room_code)

        task = asyncio.create_task(_watch_limit())
        self._tasks.setdefault(room_code, []).append(task)
