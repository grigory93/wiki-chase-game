"""Authoritative in-memory room engine, state machine, trace tree, and alert evaluator."""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from wiki_chase.awards import compute_awards
from wiki_chase.config import Settings
from wiki_chase.models import (
    CHESS_TIME_CONTROLS,
    ArticleData,
    Award,
    ChessOutcome,
    ChessTimeControl,
    ChessVisibility,
    DramaAlert,
    GameMode,
    LinkSuggestion,
    NodeStatus,
    Player,
    RoomPhase,
    TeamId,
    TeamState,
    TraceEvent,
    TraceNode,
)
from wiki_chase.wiki_client import (
    WikiClientError,
    WikiClientProtocol,
    WikiEligibilityError,
    extract_clean_wiki_title,
)
from wiki_chase.wiki_sanitizer import has_match_point, normalize_wiki_title

_ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_ACTIVE_TEAM_PHASES = frozenset(
    {
        RoomPhase.TEAM_ASSIGNMENT,
        RoomPhase.PAGE_PICK,
        RoomPhase.COUNTDOWN,
        RoomPhase.RACING,
        RoomPhase.WINNER_DECLARED,
        RoomPhase.FINISHED_CONTINUE,
    }
)


class RoomError(Exception):
    """Structured domain error returned cleanly to clients.

    ``clock_resynced`` marks chess errors raised after the active clock was paused and
    resumed, so callers know every client must re-anchor its clock display.
    """

    def __init__(self, code: str, message: str, *, clock_resynced: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.clock_resynced = clock_resynced


def _pick_error(exc: WikiClientError) -> RoomError:
    """Ineligible articles are a user error; anything else is a retryable upstream failure."""
    if isinstance(exc, WikiEligibilityError):
        return RoomError("INELIGIBLE_ARTICLE", str(exc))
    return RoomError("WIKI_FETCH_FAILED", "Could not reach Wikipedia. Please retry.")


@dataclass
class NavigationResult:
    team_id: TeamId
    node: TraceNode
    article: ArticleData
    own_alerts: list[DramaAlert] = field(default_factory=list)
    opponent_alerts: list[DramaAlert] = field(default_factory=list)
    both_alerts: list[DramaAlert] = field(default_factory=list)
    won: bool = False
    reached_target: bool = False
    flagged: bool = False
    rival_links_changed: bool = False


@dataclass
class RollbackResult:
    team_id: TeamId
    node: TraceNode
    article: ArticleData
    steps_rolled_back: int
    opponent_alerts: list[DramaAlert] = field(default_factory=list)
    both_alerts: list[DramaAlert] = field(default_factory=list)
    flagged: bool = False


@dataclass
class Room:
    room_code: str
    mode: GameMode
    time_limit_seconds: int | None
    phase: RoomPhase = RoomPhase.LOBBY
    host_player_id: str | None = None
    players: dict[str, Player] = field(default_factory=dict)
    teams: dict[TeamId, TeamState] = field(default_factory=dict)
    start_title: str | None = None
    start_alias_norm: str | None = None
    target_title: str | None = None
    target_aliases: set[str] = field(default_factory=set)
    winner_team_id: TeamId | None = None
    crossed_titles: set[str] = field(default_factory=set)
    events: list[TraceEvent] = field(default_factory=list)
    node_articles: dict[str, ArticleData] = field(default_factory=dict)
    race_started_monotonic: float | None = None
    race_started_epoch_ms: int | None = None
    countdown_ends_monotonic: float | None = None
    end_reason: str | None = None
    chess_time_control: ChessTimeControl | None = None
    chess_visibility: ChessVisibility = ChessVisibility.FOG
    chess_first_mover: TeamId | None = None
    chess_active_turn: TeamId | None = None
    chess_turn_number: int = 0
    chess_turn_started_monotonic: float | None = None
    chess_clock_paused_at_monotonic: float | None = None
    chess_turn_pause_refunds_ms: int = 0
    chess_move_in_flight: bool = False
    chess_final_move_team_id: TeamId | None = None
    chess_last_move: dict[str, Any] | None = None
    chess_outcome: ChessOutcome | None = None
    shared_resolved_redirects: dict[str, str] = field(default_factory=dict)
    last_activity_monotonic: float = field(default_factory=time.monotonic)
    _join_seq: int = 0
    _event_seq: int = 0

    @property
    def is_two_team(self) -> bool:
        return self.mode in {GameMode.TWO_TEAM, GameMode.TWO_TEAM_CHESS}

    @property
    def is_chess(self) -> bool:
        return self.mode == GameMode.TWO_TEAM_CHESS

    def is_start_or_target(self, norm_title: str) -> bool:
        start_norm = normalize_wiki_title(self.start_title or "")
        target_norm = normalize_wiki_title(self.target_title or "")
        return (
            norm_title == start_norm
            or norm_title == target_norm
            or norm_title in self.target_aliases
        )

    def resolve_target_norm(self, team: TeamState, raw_target_title: str) -> str:
        raw_norm = normalize_wiki_title(raw_target_title)
        if raw_norm in self.shared_resolved_redirects:
            return self.shared_resolved_redirects[raw_norm]
        return team.resolved_redirects.get(raw_norm, raw_norm)

    def is_link_blocked_for_team(self, team_id: TeamId, raw_target_title: str) -> bool:
        """Return True iff raw_target_title resolves to a page permanently claimed by the rival."""
        if not self.is_chess:
            return False
        rival_id = TeamId.B if team_id == TeamId.A else TeamId.A
        rival = self.teams.get(rival_id)
        if rival is None or not rival.claimed_canonical_titles:
            return False
        resolved = self.resolve_target_norm(self.teams[team_id], raw_target_title)
        if self.is_start_or_target(resolved):
            return False
        return resolved in rival.claimed_canonical_titles

    def touch(self) -> None:
        self.last_activity_monotonic = time.monotonic()

    def elapsed_ms(self) -> int:
        if self.race_started_monotonic is None:
            return 0
        return max(0, int((time.monotonic() - self.race_started_monotonic) * 1000))

    def countdown_remaining_ms(self) -> int | None:
        if self.phase != RoomPhase.COUNTDOWN or self.countdown_ends_monotonic is None:
            return None
        return max(0, int((self.countdown_ends_monotonic - time.monotonic()) * 1000))

    def next_event_seq(self) -> int:
        self._event_seq += 1
        return self._event_seq


class RoomManager:
    """Manages active in-memory Wiki Chase rooms and enforces all game rules authoritatively."""

    def __init__(self, settings: Settings, wiki_client: WikiClientProtocol) -> None:
        self._settings = settings
        self._wiki = wiki_client
        self._rooms: dict[str, Room] = {}
        self.chess_fetch_timeout_seconds: float = 15.0
        self.chess_max_pause_refund_ms_per_turn: int = 30_000

    @property
    def room_count(self) -> int:
        return len(self._rooms)

    def _generate_room_code(self) -> str:
        for _ in range(32):
            code = "".join(secrets.choice(_ROOM_CODE_ALPHABET) for _ in range(6))
            if code not in self._rooms:
                return code
        raise RoomError("CAPACITY_EXCEEDED", "Unable to allocate a room code.")

    def create_room(
        self,
        mode: GameMode = GameMode.TWO_TEAM,
        time_limit_seconds: int | None = None,
        chess_time_control: ChessTimeControl | None = None,
        chess_visibility: ChessVisibility | None = None,
    ) -> Room:
        self.evict_idle_rooms()
        if len(self._rooms) >= self._settings.max_rooms:
            raise RoomError("CAPACITY_EXCEEDED", "Server room limit reached. Try again later.")

        code = self._generate_room_code()
        is_two_team = mode in {GameMode.TWO_TEAM, GameMode.TWO_TEAM_CHESS}
        teams: dict[TeamId, TeamState] = {TeamId.A: TeamState(team_id=TeamId.A, name="Team A")}
        if is_two_team:
            teams[TeamId.B] = TeamState(team_id=TeamId.B, name="Team B")

        if mode == GameMode.TWO_TEAM_CHESS:
            resolved_tc = chess_time_control or ChessTimeControl.RAPID_5_5
            resolved_vis = chess_visibility or ChessVisibility.FOG
            resolved_limit = None
        else:
            resolved_tc = None
            resolved_vis = ChessVisibility.FOG
            resolved_limit = time_limit_seconds

        room = Room(
            room_code=code,
            mode=mode,
            time_limit_seconds=resolved_limit,
            phase=RoomPhase.LOBBY,
            teams=teams,
            chess_time_control=resolved_tc,
            chess_visibility=resolved_vis,
        )
        self._rooms[code] = room
        return room

    def get_room(self, room_code: str) -> Room:
        room = self._rooms.get(room_code.upper())
        if room is None:
            raise RoomError("ROOM_NOT_FOUND", "Room does not exist or has expired.")
        return room

    def has_active_room(self, room_code: str) -> bool:
        """Return True iff room_code refers to an active (non-ENDED) room."""
        room = self._rooms.get(room_code.upper())
        return room is not None and room.phase != RoomPhase.ENDED

    def evict_idle_rooms(self) -> list[str]:
        """Evict idle, ended, or abandoned empty rooms and return evicted room codes."""
        now = time.monotonic()
        stale_codes = [
            code
            for code, room in self._rooms.items()
            if (now - room.last_activity_monotonic) > self._settings.room_idle_ttl_seconds
            or (room.phase == RoomPhase.ENDED and (now - room.last_activity_monotonic) > 300)
            or (
                len(room.players) == 0
                and (now - room.last_activity_monotonic) > self._settings.empty_room_ttl_seconds
            )
        ]
        for code in stale_codes:
            self._rooms.pop(code, None)
        return stale_codes

    @staticmethod
    def _select_late_join_team(room: Room) -> TeamId:
        """Assign latecomer to the team with fewer connected players, or randomly on a tie."""
        conn_a = sum(1 for p in room.players.values() if p.team_id == TeamId.A and p.connected)
        conn_b = sum(1 for p in room.players.values() if p.team_id == TeamId.B and p.connected)
        if conn_a < conn_b:
            return TeamId.A
        if conn_b < conn_a:
            return TeamId.B
        return TeamId.A if secrets.randbelow(2) == 0 else TeamId.B

    def join_room(self, room_code: str, nickname: str, client_token: str) -> Player:
        player, _is_late = self.join_room_with_meta(
            room_code, nickname=nickname, client_token=client_token
        )
        return player

    def join_room_with_meta(
        self,
        room_code: str,
        nickname: str,
        client_token: str,
    ) -> tuple[Player, bool]:
        room = self.get_room(room_code)
        room.touch()

        if room.phase == RoomPhase.ENDED:
            raise RoomError("ROOM_ENDED", "This match has already ended.")

        clean_token = client_token.strip()
        if not clean_token or len(clean_token) > 128 or not clean_token.isascii():
            raise RoomError(
                "INVALID_TOKEN",
                "Client session token must be 1 to 128 ASCII characters.",
            )

        # Reconnect existing player seamlessly (and restore Driver if team had no active Driver)
        clean_token_bytes = clean_token.encode("ascii")
        for existing in room.players.values():
            if secrets.compare_digest(existing.client_token.encode("ascii"), clean_token_bytes):
                existing.connected = True
                if existing.team_id is not None:
                    team = room.teams.get(existing.team_id)
                    if team is not None and team.driver_player_id is None:
                        team.driver_player_id = existing.player_id
                return existing, False

        if room.mode == GameMode.SOLO and len(room.players) >= 1:
            raise RoomError("ROOM_FULL", "Solo Time-Trial rooms accept only one player.")

        if len(room.players) >= self._settings.max_players_per_room:
            raise RoomError("ROOM_FULL", "This room is full.")

        clean_nick = " ".join(nickname.strip().split())
        if not clean_nick or len(clean_nick) > 32:
            raise RoomError("INVALID_NICKNAME", "Nickname must be 1 to 32 characters.")

        if any(p.nickname.lower() == clean_nick.lower() for p in room.players.values()):
            raise RoomError("DUPLICATE_NICKNAME", "Nickname is already taken in this room.")

        room._join_seq += 1
        is_host = room.host_player_id is None
        player = Player(
            player_id=f"p_{secrets.token_hex(6)}",
            client_token=clean_token,
            nickname=clean_nick,
            is_host=is_host,
            connected=True,
            join_order=room._join_seq,
        )
        room.players[player.player_id] = player
        if is_host:
            room.host_player_id = player.player_id

        # Solo mode skips team split and goes directly to PAGE_PICK
        if room.mode == GameMode.SOLO:
            player.team_id = TeamId.A
            room.teams[TeamId.A].driver_player_id = player.player_id
            room.teams[TeamId.A].name = clean_nick
            room.phase = RoomPhase.PAGE_PICK
            return player, False

        # Late join in any active 2-Team phase (TEAM_ASSIGNMENT through REVEAL)
        if room.phase != RoomPhase.LOBBY:
            assigned_team_id = self._select_late_join_team(room)
            player.team_id = assigned_team_id
            team = room.teams[assigned_team_id]
            current_driver = (
                room.players.get(team.driver_player_id) if team.driver_player_id else None
            )
            if current_driver is None or not current_driver.connected:
                team.driver_player_id = player.player_id
            return player, True

        return player, False

    def _require_host(self, room: Room, player_id: str) -> None:
        if room.host_player_id != player_id:
            raise RoomError("NOT_HOST", "Only the host can perform this action.")

    def _split_players_randomly(self, room: Room) -> None:
        # Prune disconnected non-host players so unassigned ghosts cannot linger in teams
        room.players = {pid: p for pid, p in room.players.items() if p.connected or p.is_host}
        connected_players = [p for p in room.players.values() if p.connected]
        if len(connected_players) < 2:
            raise RoomError("NOT_ENOUGH_PLAYERS", "At least 2 connected players are required.")

        for p in room.players.values():
            p.team_id = None

        # Fisher-Yates shuffle using CSPRNG
        shuffled = list(connected_players)
        for idx in range(len(shuffled) - 1, 0, -1):
            swap_idx = secrets.randbelow(idx + 1)
            shuffled[idx], shuffled[swap_idx] = shuffled[swap_idx], shuffled[idx]

        midpoint = (len(shuffled) + 1) // 2
        group_a = shuffled[:midpoint]
        group_b = shuffled[midpoint:]

        for p in group_a:
            p.team_id = TeamId.A
        for p in group_b:
            p.team_id = TeamId.B

        room.teams[TeamId.A].driver_player_id = group_a[0].player_id
        room.teams[TeamId.B].driver_player_id = group_b[0].player_id

    def assign_teams(self, room_code: str, player_id: str) -> Room:
        room = self.get_room(room_code)
        self._require_host(room, player_id)
        if not room.is_two_team:
            raise RoomError("INVALID_PHASE", "Team assignment only applies to 2-Team modes.")
        if room.phase != RoomPhase.LOBBY:
            raise RoomError("INVALID_PHASE", "Teams can only be assigned from the lobby.")
        self._split_players_randomly(room)
        room.phase = RoomPhase.TEAM_ASSIGNMENT
        room.touch()
        return room

    def reshuffle_teams(self, room_code: str, player_id: str) -> Room:
        room = self.get_room(room_code)
        self._require_host(room, player_id)
        if room.phase != RoomPhase.TEAM_ASSIGNMENT:
            raise RoomError("INVALID_PHASE", "Teams can only be reshuffled before confirmation.")
        self._split_players_randomly(room)
        room.touch()
        return room

    @staticmethod
    def _normalize_team_name(raw_name: str, default_name: str) -> str:
        clean = " ".join(raw_name.strip().split())
        if not clean:
            return default_name
        if len(clean) > 24:
            raise RoomError("INVALID_TEAM_NAME", "Team name must be 1 to 24 characters.")
        return clean

    @staticmethod
    def _normalize_meeting_url(raw_url: str) -> str | None:
        clean = raw_url.strip()
        if not clean:
            return None
        if len(clean) > 500:
            raise RoomError("INVALID_TEAM_LINK", "Team call link must be 500 characters or fewer.")
        if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in clean) or "\\" in clean:
            raise RoomError(
                "INVALID_TEAM_LINK",
                "Team call link must be a valid http:// or https:// URL without spaces.",
            )
        parsed = urlparse(clean)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise RoomError(
                "INVALID_TEAM_LINK",
                "Team call link must be a valid http:// or https:// URL.",
            )
        try:
            _ = parsed.port
        except ValueError as exc:
            raise RoomError(
                "INVALID_TEAM_LINK",
                "Team call link must have a valid port number.",
            ) from exc
        return clean

    @staticmethod
    def _normalize_team_notes(raw_notes: str) -> str | None:
        normalized = raw_notes.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = "".join(ch for ch in normalized if ch == "\n" or ord(ch) >= 32).strip()
        if not cleaned:
            return None
        if len(cleaned) > 200:
            raise RoomError("INVALID_TEAM_NOTES", "Team notes must be 200 characters or fewer.")
        return cleaned

    def _apply_team_customizations(
        self,
        room: Room,
        *,
        team_a_name: str | None = None,
        team_b_name: str | None = None,
        team_a_meeting_url: str | None = None,
        team_b_meeting_url: str | None = None,
        team_a_notes: str | None = None,
        team_b_notes: str | None = None,
    ) -> None:
        # Validate all provided inputs before mutating state so partial failures never stick
        specs = (
            (TeamId.A, "Team A", team_a_name, team_a_meeting_url, team_a_notes),
            (TeamId.B, "Team B", team_b_name, team_b_meeting_url, team_b_notes),
        )
        validated: list[tuple[TeamId, str | None, str | None, bool, str | None, bool]] = []
        for tid, default_name, raw_name, raw_url, raw_notes in specs:
            next_name = (
                self._normalize_team_name(raw_name, default_name) if raw_name is not None else None
            )
            next_url = self._normalize_meeting_url(raw_url) if raw_url is not None else None
            next_notes = self._normalize_team_notes(raw_notes) if raw_notes is not None else None
            validated.append(
                (tid, next_name, next_url, raw_url is not None, next_notes, raw_notes is not None)
            )

        for tid, next_name, next_url, has_url, next_notes, has_notes in validated:
            team = room.teams[tid]
            if next_name is not None:
                team.name = next_name
            if has_url:
                team.meeting_url = next_url
            if has_notes:
                team.notes = next_notes

    def rename_teams(
        self,
        room_code: str,
        player_id: str,
        team_a_name: str | None = None,
        team_b_name: str | None = None,
        team_a_meeting_url: str | None = None,
        team_b_meeting_url: str | None = None,
        team_a_notes: str | None = None,
        team_b_notes: str | None = None,
    ) -> Room:
        room = self.get_room(room_code)
        self._require_host(room, player_id)
        if not room.is_two_team or room.phase != RoomPhase.TEAM_ASSIGNMENT:
            raise RoomError(
                "INVALID_PHASE", "Team settings can only be customized during team assignment."
            )
        self._apply_team_customizations(
            room,
            team_a_name=team_a_name,
            team_b_name=team_b_name,
            team_a_meeting_url=team_a_meeting_url,
            team_b_meeting_url=team_b_meeting_url,
            team_a_notes=team_a_notes,
            team_b_notes=team_b_notes,
        )
        room.touch()
        return room

    def confirm_teams(
        self,
        room_code: str,
        player_id: str,
        team_a_name: str | None = None,
        team_b_name: str | None = None,
        team_a_meeting_url: str | None = None,
        team_b_meeting_url: str | None = None,
        team_a_notes: str | None = None,
        team_b_notes: str | None = None,
    ) -> Room:
        room = self.get_room(room_code)
        self._require_host(room, player_id)
        if room.phase != RoomPhase.TEAM_ASSIGNMENT:
            raise RoomError("INVALID_PHASE", "Teams are not awaiting confirmation.")
        for tid in (TeamId.A, TeamId.B):
            driver_id = room.teams[tid].driver_player_id
            driver = room.players.get(driver_id) if driver_id else None
            if driver is None or not driver.connected:
                raise RoomError(
                    "NOT_ENOUGH_PLAYERS",
                    "Both teams must have at least one connected player before starting.",
                )
        self._apply_team_customizations(
            room,
            team_a_name=team_a_name,
            team_b_name=team_b_name,
            team_a_meeting_url=team_a_meeting_url,
            team_b_meeting_url=team_b_meeting_url,
            team_a_notes=team_a_notes,
            team_b_notes=team_b_notes,
        )
        for team in room.teams.values():
            team.draft_pick_title = None
        room.phase = RoomPhase.PAGE_PICK
        room.touch()
        return room

    def handoff_driver(self, room_code: str, player_id: str, target_player_id: str) -> Room:
        room = self.get_room(room_code)
        if room.phase not in _ACTIVE_TEAM_PHASES:
            raise RoomError("INVALID_PHASE", "Driver handoff is not available right now.")
        actor = room.players.get(player_id)
        target = room.players.get(target_player_id)
        if actor is None or actor.team_id is None:
            raise RoomError("NOT_IN_TEAM", "Player is not assigned to a team.")
        team = room.teams[actor.team_id]
        if team.driver_player_id != player_id:
            raise RoomError("NOT_DRIVER", "Only the current driver can hand off driver control.")
        if room.is_chess and room.chess_move_in_flight:
            raise RoomError(
                "MOVE_IN_PROGRESS",
                "Wait for the current move to finish before passing Driver.",
            )
        if target is None or target.team_id != actor.team_id or not target.connected:
            raise RoomError("INVALID_TARGET", "Target must be a connected teammate.")
        team.driver_player_id = target.player_id
        room.touch()
        return room

    def _require_driver(self, room: Room, player_id: str) -> TeamState:
        player = room.players.get(player_id)
        if player is None or player.team_id is None:
            raise RoomError("NOT_IN_TEAM", "Player is not assigned to a team.")
        team = room.teams[player.team_id]
        if team.driver_player_id != player_id:
            raise RoomError("NOT_DRIVER", "Only your team's active driver can perform this action.")
        return team

    def set_draft_pick(
        self, room_code: str, player_id: str, title: str
    ) -> tuple[Room, TeamId, bool]:
        """Store a team-private unlocked draft article title chosen by the Driver."""
        room = self.get_room(room_code)
        if not room.is_two_team or room.phase != RoomPhase.PAGE_PICK:
            raise RoomError("INVALID_PHASE", "Page picking is not active.")
        team = self._require_driver(room, player_id)
        if team.picked_title is not None:
            return room, team.team_id, False
        cleaned = " ".join(title.strip().split())[:200] or None
        if cleaned == team.draft_pick_title:
            return room, team.team_id, False
        team.draft_pick_title = cleaned
        room.touch()
        return room, team.team_id, True

    async def pick_page(self, room_code: str, player_id: str, title: str) -> Room:
        """2-Team secret article pick; flips Start/Target coin once both teams lock in."""
        room = self.get_room(room_code)
        if not room.is_two_team or room.phase != RoomPhase.PAGE_PICK:
            raise RoomError("INVALID_PHASE", "Page picking is not active.")
        self._require_driver(room, player_id)

        try:
            article = await self._wiki.validate_article(title)
        except WikiClientError as exc:
            raise _pick_error(exc) from exc

        # Re-verify phase and driver after async await (prevents TOCTOU & dead-room resurrection)
        if room.phase != RoomPhase.PAGE_PICK:
            raise RoomError("INVALID_PHASE", "Page picking is no longer active.")
        team = self._require_driver(room, player_id)

        team.draft_pick_title = None
        team.picked_title = article.canonical_title
        team.picked_display_title = article.display_title
        team.picked_raw_norm = normalize_wiki_title(extract_clean_wiki_title(title))
        room.touch()

        pick_a = room.teams[TeamId.A].picked_title
        pick_b = room.teams[TeamId.B].picked_title
        if pick_a and pick_b:
            if secrets.randbelow(2) == 0:
                start_title, target_title = pick_a, pick_b
                start_alias = room.teams[TeamId.A].picked_raw_norm
            else:
                start_title, target_title = pick_b, pick_a
                start_alias = room.teams[TeamId.B].picked_raw_norm
            await self._prepare_countdown(
                room, start_title, target_title, start_alias_norm=start_alias
            )
        return room

    async def pick_solo_pages(
        self,
        room_code: str,
        player_id: str,
        start_title: str,
        target_title: str,
    ) -> Room:
        """Solo Time-Trial pick for Start and Target articles."""
        room = self.get_room(room_code)
        if room.mode != GameMode.SOLO or room.phase != RoomPhase.PAGE_PICK:
            raise RoomError("INVALID_PHASE", "Solo page picking is not active.")
        self._require_driver(room, player_id)

        try:
            start_art = await self._wiki.validate_article(start_title)
            target_art = await self._wiki.validate_article(target_title)
        except WikiClientError as exc:
            raise _pick_error(exc) from exc

        if room.phase != RoomPhase.PAGE_PICK:
            raise RoomError("INVALID_PHASE", "Solo page picking is no longer active.")
        self._require_driver(room, player_id)

        if normalize_wiki_title(start_art.canonical_title) == normalize_wiki_title(
            target_art.canonical_title
        ):
            raise RoomError("SAME_ARTICLE", "Starting and Target articles must be different.")

        start_alias = normalize_wiki_title(extract_clean_wiki_title(start_title))
        await self._prepare_countdown(
            room,
            start_art.canonical_title,
            target_art.canonical_title,
            start_alias_norm=start_alias,
        )
        return room

    async def _prepare_countdown(
        self,
        room: Room,
        start_title: str,
        target_title: str,
        *,
        start_alias_norm: str | None = None,
    ) -> None:
        """Transition atomically to COUNTDOWN before awaiting target redirect aliases."""
        room.start_title = start_title
        room.start_alias_norm = start_alias_norm
        room.target_title = target_title
        room.phase = RoomPhase.COUNTDOWN
        room.countdown_ends_monotonic = time.monotonic() + self._settings.countdown_seconds
        room.touch()

        aliases = await self._wiki.fetch_target_aliases(target_title)
        if room.phase == RoomPhase.COUNTDOWN and room.target_title == target_title:
            room.target_aliases = aliases

    def revert_countdown_to_pick(self, room_code: str) -> Room:
        """Recover gracefully back to PAGE_PICK if starting article fetch fails after countdown."""
        room = self.get_room(room_code)
        if room.phase == RoomPhase.COUNTDOWN:
            room.phase = RoomPhase.PAGE_PICK
            room.start_title = None
            room.start_alias_norm = None
            room.target_title = None
            room.target_aliases.clear()
            room.countdown_ends_monotonic = None
            for team in room.teams.values():
                team.draft_pick_title = None
                team.picked_title = None
                team.picked_display_title = None
                team.picked_raw_norm = None
            room.touch()
        return room

    async def start_race(self, room_code: str) -> dict[TeamId, ArticleData]:
        """Transition COUNTDOWN -> RACING and place active teams onto the Starting article."""
        room = self.get_room(room_code)
        if room.phase != RoomPhase.COUNTDOWN or not room.start_title or not room.target_title:
            raise RoomError("INVALID_PHASE", "Room is not ready to start racing.")

        start_title = room.start_title
        target_title = room.target_title

        try:
            start_article = await self._wiki.fetch_article(start_title)
        except WikiClientError as exc:
            raise RoomError("WIKI_FETCH_FAILED", str(exc)) from exc

        # Re-verify phase after await (prevent resurrecting an ENDED room)
        if room.phase != RoomPhase.COUNTDOWN:
            raise RoomError("INVALID_PHASE", "Match state changed before race start.")

        if normalize_wiki_title(target_title) not in room.target_aliases:
            room.target_aliases = await self._wiki.fetch_target_aliases(target_title)
            if room.phase != RoomPhase.COUNTDOWN:
                raise RoomError("INVALID_PHASE", "Match state changed before race start.")

        room.start_title = start_article.canonical_title
        room.race_started_monotonic = time.monotonic()
        room.race_started_epoch_ms = int(time.time() * 1000)
        room.countdown_ends_monotonic = None
        room.winner_team_id = None
        room.crossed_titles.clear()
        room.events.clear()
        room.node_articles.clear()
        room.shared_resolved_redirects.clear()
        room.chess_final_move_team_id = None
        room.chess_last_move = None
        room.chess_outcome = None
        room.chess_move_in_flight = False
        room.chess_clock_paused_at_monotonic = None
        room.chess_turn_pause_refunds_ms = 0

        chess_initial_ms: int | None = None
        if room.is_chess:
            tc = room.chess_time_control or ChessTimeControl.RAPID_5_5
            chess_initial_ms = CHESS_TIME_CONTROLS[tc][0]

        articles_by_team: dict[TeamId, ArticleData] = {}
        start_norm = normalize_wiki_title(start_article.canonical_title)
        raw_start_norm = normalize_wiki_title(extract_clean_wiki_title(start_title))
        for team_id, team in room.teams.items():
            node_id = f"{team_id.value}_n0"
            root = TraceNode(
                node_id=node_id,
                parent_id=None,
                canonical_title=start_article.canonical_title,
                display_title=start_article.display_title,
                depth=0,
                status=NodeStatus.ACTIVE,
                entered_at_ms=0,
            )
            team.nodes = {node_id: root}
            team.current_node_id = node_id
            team.node_counter = 0
            team.visited_canonical_titles = {start_norm}
            team.claimed_canonical_titles = set()
            team.resolved_redirects = {}
            team.suggestions = []
            if room.start_alias_norm and room.start_alias_norm != start_norm:
                team.resolved_redirects[room.start_alias_norm] = start_norm
                room.shared_resolved_redirects[room.start_alias_norm] = start_norm
            if raw_start_norm and raw_start_norm != start_norm:
                team.resolved_redirects[raw_start_norm] = start_norm
                room.shared_resolved_redirects[raw_start_norm] = start_norm
            team.total_moves = 0
            team.rollback_count = 0
            team.last_move_at_ms = None
            team.finished_at_ms = None
            team.chess_remaining_ms = chess_initial_ms
            room.node_articles[node_id] = start_article
            articles_by_team[team_id] = start_article

        room.phase = RoomPhase.RACING
        if room.is_chess:
            first_mover = secrets.choice([TeamId.A, TeamId.B])
            room.chess_first_mover = first_mover
            room.chess_active_turn = first_mover
            room.chess_turn_number = 1
            room.chess_turn_started_monotonic = time.monotonic()
        else:
            room.chess_first_mover = None
            room.chess_active_turn = None
            room.chess_turn_number = 0
            room.chess_turn_started_monotonic = None
        room.touch()
        return articles_by_team

    @staticmethod
    def other_team_id(team_id: TeamId) -> TeamId:
        return TeamId.B if team_id == TeamId.A else TeamId.A

    def effective_chess_remaining_ms(self, room: Room, team_id: TeamId) -> int:
        """Return authoritative remaining chess clock milliseconds for team_id."""
        team = room.teams[team_id]
        base_ms = team.chess_remaining_ms or 0
        if (
            not room.is_chess
            or room.phase != RoomPhase.RACING
            or room.chess_active_turn != team_id
            or room.chess_turn_started_monotonic is None
        ):
            return base_ms
        ref = (
            room.chess_clock_paused_at_monotonic
            if room.chess_clock_paused_at_monotonic is not None
            else time.monotonic()
        )
        spent_ms = max(0, int((ref - room.chess_turn_started_monotonic) * 1000))
        return max(0, base_ms - spent_ms)

    def _has_any_legal_chess_move(self, room: Room, team_id: TeamId) -> bool:
        team = room.teams[team_id]
        if not team.current_node_id or team.current_node_id not in team.nodes:
            return False
        current_node = team.nodes[team.current_node_id]
        if current_node.parent_id is not None:
            return True
        article = room.node_articles.get(team.current_node_id)
        if article is None:
            return False
        return any(
            not room.is_link_blocked_for_team(team_id, raw_target)
            for raw_target in article.link_map.values()
        )

    def _finalize_chess_reveal(
        self,
        room: Room,
        *,
        winner_team_id: TeamId | None,
        outcome: ChessOutcome,
        end_reason: str,
    ) -> None:
        room.winner_team_id = winner_team_id
        room.chess_outcome = outcome
        room.end_reason = end_reason
        room.chess_move_in_flight = False
        room.chess_clock_paused_at_monotonic = None
        room.chess_active_turn = None
        room.chess_turn_started_monotonic = None
        room.chess_final_move_team_id = None
        room.phase = RoomPhase.REVEAL
        room.node_articles.clear()
        room.touch()

    def _finalize_chess_flag_loss(self, room: Room, flagged_team_id: TeamId) -> None:
        flagged = room.teams[flagged_team_id]
        rival_id = self.other_team_id(flagged_team_id)
        flagged.chess_remaining_ms = 0
        on_final = room.chess_final_move_team_id == flagged_team_id
        reason = (
            f"{flagged.name} ran out of time on the final move."
            if on_final
            else f"{flagged.name} ran out of time."
        )
        self._finalize_chess_reveal(
            room,
            winner_team_id=rival_id,
            outcome="win_on_time",
            end_reason=reason,
        )

    def check_chess_clock(self, room_code: str) -> bool:
        """Finalize a flag loss if the active chess clock has reached 0 ms."""
        room = self.get_room(room_code)
        if (
            not room.is_chess
            or room.phase != RoomPhase.RACING
            or room.chess_move_in_flight
            or room.chess_active_turn is None
        ):
            return False
        if self.effective_chess_remaining_ms(room, room.chess_active_turn) <= 0:
            self._finalize_chess_flag_loss(room, room.chess_active_turn)
            return True
        return False

    def _resume_chess_clock_after_pause(self, room: Room, pause_monotonic: float) -> None:
        if room.chess_turn_started_monotonic is not None:
            pause_ms = max(0, int((time.monotonic() - pause_monotonic) * 1000))
            remaining_budget = max(
                0, self.chess_max_pause_refund_ms_per_turn - room.chess_turn_pause_refunds_ms
            )
            refund_ms = min(pause_ms, remaining_budget)
            room.chess_turn_pause_refunds_ms += refund_ms
            room.chess_turn_started_monotonic += refund_ms / 1000.0
        room.chess_move_in_flight = False
        room.chess_clock_paused_at_monotonic = None

    async def _fetch_article_with_chess_pause(
        self,
        room: Room,
        title: str,
        *,
        error_message: str,
    ) -> tuple[ArticleData, float | None]:
        """Fetch an article, pausing the chess clock with a capped timeout when in chess mode."""
        pause_monotonic: float | None = None
        if room.is_chess:
            pause_monotonic = time.monotonic()
            room.chess_move_in_flight = True
            room.chess_clock_paused_at_monotonic = pause_monotonic

        try:
            if room.is_chess:
                article = await asyncio.wait_for(
                    self._wiki.fetch_article(title),
                    timeout=self.chess_fetch_timeout_seconds,
                )
            else:
                article = await self._wiki.fetch_article(title)
        except (TimeoutError, WikiClientError) as exc:
            if room.is_chess and pause_monotonic is not None:
                self._resume_chess_clock_after_pause(room, pause_monotonic)
            raise RoomError(
                "WIKI_FETCH_FAILED", error_message, clock_resynced=room.is_chess
            ) from exc
        except BaseException:
            if room.is_chess and pause_monotonic is not None and room.chess_move_in_flight:
                self._resume_chess_clock_after_pause(room, pause_monotonic)
            raise
        return article, pause_monotonic

    def _commit_chess_clock_and_increment(
        self,
        room: Room,
        team: TeamState,
        pause_monotonic: float,
    ) -> None:
        base_ms = team.chess_remaining_ms or 0
        spent_ms = 0
        if room.chess_turn_started_monotonic is not None:
            spent_ms = max(0, int((pause_monotonic - room.chess_turn_started_monotonic) * 1000))
        tc = room.chess_time_control or ChessTimeControl.RAPID_5_5
        increment_ms = CHESS_TIME_CONTROLS[tc][1]
        team.chess_remaining_ms = max(0, base_ms - spent_ms) + increment_ms
        room.chess_move_in_flight = False
        room.chess_clock_paused_at_monotonic = None

    def _prune_blocked_suggestions(self, room: Room, team_id: TeamId) -> None:
        team = room.teams[team_id]
        if not team.suggestions:
            return
        team.suggestions = [
            s
            for s in team.suggestions
            if not room.is_link_blocked_for_team(team_id, s.target_title)
        ]

    def _complete_chess_turn(
        self,
        room: Room,
        mover_id: TeamId,
        *,
        reached_target: bool,
        now_ms: int,
    ) -> bool:
        """Advance chess turn or finalize REVEAL per SPEC §6.3. Returns True if mover won."""
        mover = room.teams[mover_id]
        first = room.chess_first_mover or TeamId.A
        second = self.other_team_id(first)
        target_label = room.target_title or "the target"

        # Case: Final Move by the second mover
        if room.chess_final_move_team_id == mover_id:
            if reached_target:
                mover.finished_at_ms = now_ms
                move_word = "move" if mover.total_moves == 1 else "moves"
                self._finalize_chess_reveal(
                    room,
                    winner_team_id=None,
                    outcome="draw",
                    end_reason=(
                        f"Both teams reached {target_label} in {mover.total_moves} {move_word}."
                    ),
                )
                return False
            first_team = room.teams[first]
            move_word = "move" if first_team.total_moves == 1 else "moves"
            self._finalize_chess_reveal(
                room,
                winner_team_id=first,
                outcome="win",
                end_reason=(
                    f"{first_team.name} reached {target_label} in "
                    f"{first_team.total_moves} {move_word}."
                ),
            )
            return False

        # Case: First mover reaches Target -> trigger Final Move equalizer for second mover
        if reached_target and mover_id == first:
            mover.finished_at_ms = now_ms
            if not self._has_any_legal_chess_move(room, second):
                move_word = "move" if mover.total_moves == 1 else "moves"
                self._finalize_chess_reveal(
                    room,
                    winner_team_id=first,
                    outcome="win",
                    end_reason=(
                        f"{mover.name} reached {target_label} in {mover.total_moves} {move_word}."
                    ),
                )
                return True
            room.chess_final_move_team_id = second
            room.chess_active_turn = second
            room.chess_turn_started_monotonic = time.monotonic()
            room.chess_turn_pause_refunds_ms = 0
            return False

        # Case: Second mover reaches Target first -> immediate win
        if reached_target and mover_id == second:
            mover.finished_at_ms = now_ms
            move_word = "move" if mover.total_moves == 1 else "moves"
            self._finalize_chess_reveal(
                room,
                winner_team_id=second,
                outcome="win",
                end_reason=(
                    f"{mover.name} reached {target_label} in {mover.total_moves} {move_word}."
                ),
            )
            return True

        # Case: Normal turn handoff
        next_team_id = self.other_team_id(mover_id)
        next_team = room.teams[next_team_id]
        if next_team_id == first:
            room.chess_turn_number += 1

        if not self._has_any_legal_chess_move(room, next_team_id):
            self._finalize_chess_reveal(
                room,
                winner_team_id=None,
                outcome="draw",
                end_reason=f"Stalemate — {next_team.name} has no legal moves.",
            )
            return False

        if next_team.total_moves >= self._settings.max_moves_per_team:
            self._finalize_chess_reveal(
                room,
                winner_team_id=None,
                outcome="draw",
                end_reason="Move limit reached.",
            )
            return False

        room.chess_active_turn = next_team_id
        room.chess_turn_started_monotonic = time.monotonic()
        room.chess_turn_pause_refunds_ms = 0
        return False

    def _reset_chess_state(self, room: Room) -> None:
        room.chess_first_mover = None
        room.chess_active_turn = None
        room.chess_turn_number = 0
        room.chess_turn_started_monotonic = None
        room.chess_clock_paused_at_monotonic = None
        room.chess_turn_pause_refunds_ms = 0
        room.chess_move_in_flight = False
        room.chess_final_move_team_id = None
        room.chess_last_move = None
        room.chess_outcome = None
        room.shared_resolved_redirects.clear()
        for team in room.teams.values():
            team.chess_remaining_ms = None
            team.claimed_canonical_titles.clear()

    def _can_team_navigate(self, room: Room, team_id: TeamId) -> bool:
        if room.phase == RoomPhase.RACING:
            if room.is_chess and room.teams[team_id].finished_at_ms is not None:
                return False
            return True
        if room.phase == RoomPhase.FINISHED_CONTINUE and room.winner_team_id != team_id:
            return True
        return False

    def _require_active_node(self, room: Room, player_id: str, expected_node_id: str) -> TeamState:
        """Driver + phase + single-path checks; re-run after every await before mutating state."""
        team = self._require_driver(room, player_id)
        if not self._can_team_navigate(room, team.team_id):
            raise RoomError("INVALID_PHASE", "This action is not allowed in the current phase.")
        if team.current_node_id != expected_node_id:
            raise RoomError("STALE_NODE", "Stale page state; resyncing to current active article.")
        return team

    def _require_chess_turn(self, room: Room, team: TeamState) -> None:
        if room.chess_active_turn != team.team_id:
            raise RoomError("NOT_YOUR_TURN", "Wait for the other team to finish their move.")
        if room.chess_move_in_flight:
            raise RoomError("MOVE_IN_PROGRESS", "A move is already loading.")

    async def navigate(
        self,
        room_code: str,
        player_id: str,
        expected_node_id: str,
        link_id: str,
    ) -> NavigationResult:
        """Server-authoritative forward navigation via link_id on the current active article."""
        room = self.get_room(room_code)
        team = self._require_active_node(room, player_id, expected_node_id)

        if room.is_chess:
            self._require_chess_turn(room, team)
            if self.effective_chess_remaining_ms(room, team.team_id) <= 0:
                current_node = team.nodes[expected_node_id]
                current_art = room.node_articles.get(expected_node_id)
                self._finalize_chess_flag_loss(room, team.team_id)
                return NavigationResult(
                    team_id=team.team_id,
                    node=current_node,
                    article=current_art
                    or ArticleData(
                        canonical_title=current_node.canonical_title,
                        display_title=current_node.display_title,
                        source_url="",
                        own_html="",
                    ),
                    flagged=True,
                )
        elif team.total_moves >= self._settings.max_moves_per_team:
            raise RoomError("MOVE_LIMIT", "Maximum move limit reached for this match.")

        current_article = room.node_articles.get(expected_node_id)
        if current_article is None:
            raise RoomError("STATE_ERROR", "Current article is missing from server state.")

        raw_target = current_article.link_map.get(link_id)
        if raw_target is None:
            raise RoomError("INVALID_LINK", "Invalid link selected for the current article.")

        if room.is_chess and room.is_link_blocked_for_team(team.team_id, raw_target):
            rival = room.teams[self.other_team_id(team.team_id)]
            msg = (
                f"That link leads to {raw_target}, claimed by {rival.name}."
                if room.chess_visibility == ChessVisibility.OPEN
                else "That link leads to an unavailable page. Pick another move."
            )
            raise RoomError("LINK_BLOCKED", msg)

        next_article, pause_monotonic = await self._fetch_article_with_chess_pause(
            room,
            raw_target,
            error_message="Could not load Wikipedia article. Please retry.",
        )

        committed = False
        try:
            team = self._require_active_node(room, player_id, expected_node_id)
            if room.is_chess and room.chess_active_turn != team.team_id:
                raise RoomError("NOT_YOUR_TURN", "Wait for the other team to finish their move.")

            raw_target_norm = normalize_wiki_title(raw_target)
            target_norm = normalize_wiki_title(room.target_title or "")
            next_norm = normalize_wiki_title(next_article.canonical_title)
            reached_target = next_norm == target_norm

            redirect_added = False
            if (
                room.is_chess
                and raw_target_norm
                and raw_target_norm != next_norm
                and raw_target_norm not in room.shared_resolved_redirects
                and len(room.shared_resolved_redirects) < 2000
            ):
                room.shared_resolved_redirects[raw_target_norm] = next_norm
                redirect_added = True

            # Post-fetch uncached redirect bounce in Chess mode
            if room.is_chess:
                rival_id = self.other_team_id(team.team_id)
                rival = room.teams[rival_id]
                if (
                    not room.is_start_or_target(next_norm)
                    and next_norm in rival.claimed_canonical_titles
                ):
                    if pause_monotonic is not None:
                        self._resume_chess_clock_after_pause(room, pause_monotonic)
                    self._prune_blocked_suggestions(room, team.team_id)
                    if not self._has_any_legal_chess_move(room, team.team_id):
                        if room.chess_final_move_team_id == team.team_id:
                            first_id = room.chess_first_mover or rival_id
                            first_team = room.teams[first_id]
                            move_word = "move" if first_team.total_moves == 1 else "moves"
                            self._finalize_chess_reveal(
                                room,
                                winner_team_id=first_id,
                                outcome="win",
                                end_reason=(
                                    f"{first_team.name} reached "
                                    f"{room.target_title or 'the target'} "
                                    f"in {first_team.total_moves} {move_word}."
                                ),
                            )
                        else:
                            self._finalize_chess_reveal(
                                room,
                                winner_team_id=None,
                                outcome="draw",
                                end_reason=f"Stalemate — {team.name} has no legal moves.",
                            )
                    msg = (
                        f"That link leads to {next_article.display_title}, claimed by {rival.name}."
                        if room.chess_visibility == ChessVisibility.OPEN
                        else "That link leads to an unavailable page. Pick another move."
                    )
                    raise RoomError("LINK_BLOCKED", msg)

            now_ms = room.elapsed_ms()
            prev_node = team.nodes[expected_node_id]
            prev_node.status = NodeStatus.ANCESTOR
            prev_node.left_at_ms = now_ms

            team.node_counter += 1
            new_node_id = f"{team.team_id.value}_n{team.node_counter}"
            new_node = TraceNode(
                node_id=new_node_id,
                parent_id=expected_node_id,
                canonical_title=next_article.canonical_title,
                display_title=next_article.display_title,
                depth=prev_node.depth + 1,
                status=NodeStatus.TARGET if reached_target else NodeStatus.ACTIVE,
                entered_at_ms=now_ms,
                clicked_link_id=link_id,
            )
            team.nodes[new_node_id] = new_node
            team.current_node_id = new_node_id
            team.suggestions.clear()
            team.visited_canonical_titles.add(next_norm)
            if raw_target_norm and raw_target_norm != next_norm:
                team.resolved_redirects[raw_target_norm] = next_norm
            team.total_moves += 1
            team.last_move_at_ms = now_ms
            room.node_articles[new_node_id] = next_article

            room.events.append(
                TraceEvent(
                    seq=room.next_event_seq(),
                    timestamp_ms=now_ms,
                    team_id=team.team_id,
                    kind="win" if reached_target else "move",
                    from_node_id=expected_node_id,
                    to_node_id=new_node_id,
                    clicked_link_id=link_id,
                )
            )

            own_alerts: list[DramaAlert] = []
            opponent_alerts: list[DramaAlert] = []
            both_alerts: list[DramaAlert] = []
            won = False
            rival_links_changed = False

            if room.is_chess:
                if pause_monotonic is not None:
                    self._commit_chess_clock_and_increment(room, team, pause_monotonic)
                if not room.is_start_or_target(next_norm):
                    newly_claimed = next_norm not in team.claimed_canonical_titles
                    if newly_claimed:
                        team.claimed_canonical_titles.add(next_norm)
                    if newly_claimed or (
                        redirect_added and next_norm in team.claimed_canonical_titles
                    ):
                        rival_links_changed = True
                    rival_id = self.other_team_id(team.team_id)
                    self._prune_blocked_suggestions(room, rival_id)
                room.chess_last_move = {
                    "team_id": team.team_id.value,
                    "kind": "move",
                    "steps": 0,
                    "move_number": room.chess_turn_number,
                    "canonical_title": next_article.canonical_title,
                    "display_title": next_article.display_title,
                }
                won = self._complete_chess_turn(
                    room, team.team_id, reached_target=reached_target, now_ms=now_ms
                )
            else:
                if room.mode == GameMode.TWO_TEAM:
                    opponent_alerts.append(
                        DramaAlert(
                            kind="move",
                            team_id=team.team_id,
                            message=f"{team.name} moved to a new page.",
                        )
                    )

                    other_id = self.other_team_id(team.team_id)
                    other_team = room.teams[other_id]
                    start_norm = normalize_wiki_title(room.start_title or "")
                    if (
                        not reached_target
                        and next_norm != start_norm
                        and next_norm in other_team.visited_canonical_titles
                        and next_norm not in room.crossed_titles
                    ):
                        room.crossed_titles.add(next_norm)
                        both_alerts.append(
                            DramaAlert(
                                kind="paths_crossed",
                                team_id=team.team_id,
                                message="Paths crossed! Both teams hit the same page.",
                            )
                        )

                    if not reached_target and has_match_point(next_article, room.target_aliases):
                        opponent_alerts.append(
                            DramaAlert(
                                kind="match_point",
                                team_id=team.team_id,
                                message=f"Match point — {team.name} is 1 click away!",
                            )
                        )

                if reached_target:
                    team.finished_at_ms = now_ms
                    if room.mode == GameMode.SOLO:
                        won = True
                        room.winner_team_id = team.team_id
                        room.phase = RoomPhase.REVEAL
                        room.node_articles.clear()
                    elif room.winner_team_id is None:
                        won = True
                        room.winner_team_id = team.team_id
                        room.phase = RoomPhase.WINNER_DECLARED
                    else:
                        # Runner-up finished during FINISHED_CONTINUE
                        room.phase = RoomPhase.REVEAL
                        room.node_articles.clear()

            committed = True
        except RoomError as exc:
            # Any error after the fetch follows a clock pause; clients must re-anchor.
            exc.clock_resynced = room.is_chess
            raise
        finally:
            if (
                not committed
                and room.is_chess
                and pause_monotonic is not None
                and room.chess_move_in_flight
            ):
                self._resume_chess_clock_after_pause(room, pause_monotonic)

        room.touch()
        return NavigationResult(
            team_id=team.team_id,
            node=new_node,
            article=next_article,
            own_alerts=own_alerts,
            opponent_alerts=opponent_alerts,
            both_alerts=both_alerts,
            won=won,
            reached_target=reached_target,
            rival_links_changed=rival_links_changed,
        )

    async def rollback(
        self,
        room_code: str,
        player_id: str,
        expected_node_id: str,
        target_ancestor_id: str | None = None,
    ) -> RollbackResult:
        """Roll back 1 step (target_ancestor_id=None) or directly to any strict active ancestor."""
        room = self.get_room(room_code)
        team = self._require_active_node(room, player_id, expected_node_id)

        if room.is_chess:
            self._require_chess_turn(room, team)
            if self.effective_chess_remaining_ms(room, team.team_id) <= 0:
                current_node = team.nodes[expected_node_id]
                current_art = room.node_articles.get(expected_node_id)
                self._finalize_chess_flag_loss(room, team.team_id)
                return RollbackResult(
                    team_id=team.team_id,
                    node=current_node,
                    article=current_art
                    or ArticleData(
                        canonical_title=current_node.canonical_title,
                        display_title=current_node.display_title,
                        source_url="",
                        own_html="",
                    ),
                    steps_rolled_back=0,
                    flagged=True,
                )
        elif team.total_moves >= self._settings.max_moves_per_team:
            raise RoomError("MOVE_LIMIT", "Maximum move limit reached for this match.")

        current_node = team.nodes[expected_node_id]
        if current_node.parent_id is None:
            raise RoomError("AT_START", "Already at the Starting article; cannot roll back.")

        ancestor_id = target_ancestor_id or current_node.parent_id

        # Walk up from current_node to verify ancestor_id is a strict ancestor
        abandoned: list[TraceNode] = []
        cursor: TraceNode | None = current_node
        found_ancestor: TraceNode | None = None
        while cursor is not None:
            if cursor.node_id == ancestor_id:
                found_ancestor = cursor
                break
            abandoned.append(cursor)
            cursor = team.nodes.get(cursor.parent_id) if cursor.parent_id else None

        if found_ancestor is None or not abandoned:
            raise RoomError(
                "INVALID_ANCESTOR",
                "Rollback target must be a strict ancestor on your current active path.",
            )

        pause_monotonic: float | None = time.monotonic() if room.is_chess else None
        ancestor_article = room.node_articles.get(found_ancestor.node_id)
        fetched = ancestor_article is None
        if ancestor_article is None:
            ancestor_article, pause_monotonic = await self._fetch_article_with_chess_pause(
                room,
                found_ancestor.canonical_title,
                error_message="Could not reload Wikipedia article. Please retry.",
            )

        committed = False
        try:
            team = self._require_active_node(room, player_id, expected_node_id)
            if room.is_chess and room.chess_active_turn != team.team_id:
                raise RoomError("NOT_YOUR_TURN", "Wait for the other team to finish their move.")
            room.node_articles[found_ancestor.node_id] = ancestor_article

            now_ms = room.elapsed_ms()
            for node in abandoned:
                node.status = NodeStatus.DEAD_END
                if node.left_at_ms is None:
                    node.left_at_ms = now_ms
                # Release full HTML of abandoned dead-end nodes to bound memory
                room.node_articles.pop(node.node_id, None)

            found_ancestor.status = NodeStatus.ACTIVE
            found_ancestor.left_at_ms = None
            team.current_node_id = found_ancestor.node_id
            team.suggestions.clear()
            team.total_moves += 1
            team.rollback_count += 1
            team.last_move_at_ms = now_ms
            steps = len(abandoned)

            room.events.append(
                TraceEvent(
                    seq=room.next_event_seq(),
                    timestamp_ms=now_ms,
                    team_id=team.team_id,
                    kind="rollback",
                    from_node_id=expected_node_id,
                    to_node_id=found_ancestor.node_id,
                    steps_rolled_back=steps,
                )
            )

            opponent_alerts: list[DramaAlert] = []
            if room.is_chess:
                if pause_monotonic is not None:
                    self._commit_chess_clock_and_increment(room, team, pause_monotonic)
                room.chess_last_move = {
                    "team_id": team.team_id.value,
                    "kind": "rollback",
                    "steps": steps,
                    "move_number": room.chess_turn_number,
                    "canonical_title": found_ancestor.canonical_title,
                    "display_title": found_ancestor.display_title,
                }
                self._complete_chess_turn(room, team.team_id, reached_target=False, now_ms=now_ms)
            elif room.mode == GameMode.TWO_TEAM:
                step_word = "step" if steps == 1 else "steps"
                opponent_alerts.append(
                    DramaAlert(
                        kind="rollback",
                        team_id=team.team_id,
                        message=f"{team.name} went back {steps} {step_word}.",
                        steps=steps,
                    )
                )
                if has_match_point(ancestor_article, room.target_aliases):
                    opponent_alerts.append(
                        DramaAlert(
                            kind="match_point",
                            team_id=team.team_id,
                            message=f"Match point — {team.name} is 1 click away!",
                        )
                    )
            committed = True
        except RoomError as exc:
            # Only a fetched ancestor paused the clock; cached rollbacks change nothing.
            exc.clock_resynced = room.is_chess and fetched
            raise
        finally:
            if (
                not committed
                and room.is_chess
                and pause_monotonic is not None
                and room.chess_move_in_flight
            ):
                self._resume_chess_clock_after_pause(room, pause_monotonic)

        room.touch()
        return RollbackResult(
            team_id=team.team_id,
            node=found_ancestor,
            article=ancestor_article,
            steps_rolled_back=steps,
            opponent_alerts=opponent_alerts,
            both_alerts=[],
        )

    def suggest_link(
        self,
        room_code: str,
        player_id: str,
        expected_node_id: str,
        link_id: str,
    ) -> LinkSuggestion | None:
        """Record a teammate link suggestion on the active node (benign no-op if stale/post-win)."""
        room = self.get_room(room_code)
        player = room.players.get(player_id)
        if player is None or player.team_id is None:
            raise RoomError("NOT_IN_TEAM", "Player is not assigned to a team.")
        team = room.teams[player.team_id]
        if (
            not room.is_two_team
            or team.driver_player_id == player_id
            or not self._can_team_navigate(room, team.team_id)
            or team.current_node_id is None
            or team.current_node_id != expected_node_id
        ):
            return None

        current_article = room.node_articles.get(team.current_node_id)
        if current_article is None:
            return None

        target_title = current_article.link_map.get(link_id)
        if target_title is None:
            raise RoomError("INVALID_LINK", "Invalid link selected for the current article.")

        if room.is_chess and room.is_link_blocked_for_team(team.team_id, target_title):
            raise RoomError("LINK_BLOCKED", "That link is unavailable.")

        target_norm = normalize_wiki_title(target_title)
        section_id = current_article.link_section_ids.get(link_id, "sec-overview")
        sec_key = f"{section_id}:{target_norm}"
        nav_link_id = current_article.section_primary_links.get(sec_key, link_id)
        prose_link_ids = list(current_article.section_prose_links.get(sec_key, [link_id]))
        label = (
            current_article.link_labels.get(link_id)
            or current_article.link_labels.get(nav_link_id)
            or target_title
        )

        suggestion = LinkSuggestion(
            nav_link_id=nav_link_id,
            clicked_link_id=link_id,
            prose_link_ids=prose_link_ids,
            label=label,
            target_title=target_title,
            section_id=section_id,
            suggested_by=player.nickname,
        )
        team.suggestions = [s for s in team.suggestions if s.nav_link_id != nav_link_id]
        team.suggestions.append(suggestion)
        if len(team.suggestions) > 8:
            team.suggestions = team.suggestions[-8:]
        room.touch()
        return suggestion

    def runner_up_action(
        self,
        room_code: str,
        player_id: str,
        action: Literal["continue", "reveal"],
    ) -> Room:
        room = self.get_room(room_code)
        if room.phase not in {RoomPhase.WINNER_DECLARED, RoomPhase.FINISHED_CONTINUE}:
            raise RoomError("INVALID_PHASE", "Runner-up action is not available right now.")
        team = self._require_driver(room, player_id)
        if team.team_id == room.winner_team_id:
            raise RoomError("NOT_RUNNER_UP", "Only the runner-up team can make this choice.")

        if action == "continue":
            if room.phase != RoomPhase.WINNER_DECLARED:
                raise RoomError("INVALID_PHASE", "Already continuing.")
            room.phase = RoomPhase.FINISHED_CONTINUE
        else:
            room.phase = RoomPhase.REVEAL
            room.node_articles.clear()
        room.touch()
        return room

    def check_time_limit(self, room_code: str) -> bool:
        """Transition active match to REVEAL if configured time limit has elapsed."""
        room = self.get_room(room_code)
        if room.time_limit_seconds is None:
            return False
        if room.phase not in {
            RoomPhase.RACING,
            RoomPhase.WINNER_DECLARED,
            RoomPhase.FINISHED_CONTINUE,
        }:
            return False
        if room.elapsed_ms() >= room.time_limit_seconds * 1000:
            room.phase = RoomPhase.REVEAL
            room.node_articles.clear()
            room.touch()
            return True
        return False

    def handle_disconnect(self, room_code: str, player_id: str) -> bool:
        """Mark player disconnected. Ends room if Host; fails over Driver if non-Host Driver."""
        room = self._rooms.get(room_code.upper())
        if room is None:
            return False
        player = room.players.get(player_id)
        if player is None:
            return False

        player.connected = False
        room.touch()

        if player.is_host and room.phase != RoomPhase.ENDED:
            room.phase = RoomPhase.ENDED
            room.end_reason = "Host disconnected. Game over."
            room.node_articles.clear()
            return True

        # Automatic Driver failover to next connected teammate in join order
        if player.team_id is not None:
            team = room.teams.get(player.team_id)
            if team is not None and team.driver_player_id == player_id:
                candidates = sorted(
                    (
                        p
                        for p in room.players.values()
                        if p.team_id == player.team_id and p.connected and p.player_id != player_id
                    ),
                    key=lambda p: p.join_order,
                )
                team.driver_player_id = candidates[0].player_id if candidates else None

        return False

    def play_again(self, room_code: str, player_id: str) -> Room:
        room = self.get_room(room_code)
        self._require_host(room, player_id)
        if room.phase != RoomPhase.REVEAL:
            raise RoomError("INVALID_PHASE", "Can only restart after the reveal screen.")

        # Remove disconnected non-host players so the next lobby starts clean
        room.players = {pid: p for pid, p in room.players.items() if p.connected or p.is_host}
        room.start_title = None
        room.start_alias_norm = None
        room.target_title = None
        room.target_aliases.clear()
        room.winner_team_id = None
        room.crossed_titles.clear()
        room.events.clear()
        room.node_articles.clear()
        room.race_started_monotonic = None
        room.race_started_epoch_ms = None
        room.countdown_ends_monotonic = None
        room.end_reason = None
        self._reset_chess_state(room)

        for team in room.teams.values():
            team.draft_pick_title = None
            team.picked_title = None
            team.picked_display_title = None
            team.picked_raw_norm = None
            team.current_node_id = None
            team.nodes.clear()
            team.visited_canonical_titles.clear()
            team.resolved_redirects.clear()
            team.suggestions.clear()
            team.total_moves = 0
            team.rollback_count = 0
            team.last_move_at_ms = None
            team.finished_at_ms = None
            team.node_counter = 0
            if room.is_two_team:
                team.driver_player_id = None
            else:
                team.driver_player_id = room.host_player_id

        if room.is_two_team:
            for p in room.players.values():
                p.team_id = None
            room.phase = RoomPhase.LOBBY
        else:
            room.phase = RoomPhase.PAGE_PICK

        room.touch()
        return room

    def get_awards(self, room_code: str) -> list[Award]:
        room = self.get_room(room_code)
        return compute_awards(
            room.teams,
            room.winner_team_id,
            mode=room.mode,
            chess_outcome=room.chess_outcome,
        )
