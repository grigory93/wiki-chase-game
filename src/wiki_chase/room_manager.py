"""Authoritative in-memory room engine, state machine, trace tree, and alert evaluator."""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from wiki_chase import chess_rules
from wiki_chase.awards import compute_awards
from wiki_chase.config import Settings
from wiki_chase.models import (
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
    article: ArticleData | None = None  # None when the mover flagged before moving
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
    steps_rolled_back: int
    article: ArticleData | None = None  # None when the mover flagged before moving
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
        chess_rules.reset(room)

        articles_by_team: dict[TeamId, ArticleData] = {}
        start_norm = normalize_wiki_title(start_article.canonical_title)
        raw_start_norm = normalize_wiki_title(extract_clean_wiki_title(start_title))
        start_aliases = {
            alias: start_norm
            for alias in (room.start_alias_norm, raw_start_norm)
            if alias and alias != start_norm
        }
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
            team.resolved_redirects = dict(start_aliases)
            team.suggestions = []
            team.total_moves = 0
            team.rollback_count = 0
            team.last_move_at_ms = None
            team.finished_at_ms = None
            room.node_articles[node_id] = start_article
            articles_by_team[team_id] = start_article

        room.phase = RoomPhase.RACING
        if room.is_chess:
            chess_rules.begin(room, start_aliases)
        room.touch()
        return articles_by_team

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
        return chess_rules.flag_if_expired(room, room.chess_active_turn)

    def _resume_chess_clock(self, room: Room, pause_monotonic: float) -> None:
        chess_rules.resume_clock(
            room,
            pause_monotonic,
            max_refund_ms=self._settings.chess_max_pause_refund_ms_per_turn,
        )

    async def _fetch_article_with_chess_pause(
        self,
        room: Room,
        title: str,
        *,
        error_message: str,
    ) -> tuple[ArticleData, float]:
        """Fetch an article; in chess the clock is paused and the fetch time is capped.

        Returns the article and the pause point (fetch start) used to charge the mover.
        """
        if not room.is_chess:
            try:
                return await self._wiki.fetch_article(title), time.monotonic()
            except WikiClientError as exc:
                raise RoomError("WIKI_FETCH_FAILED", error_message) from exc

        pause_monotonic = chess_rules.pause_clock(room)
        try:
            article = await asyncio.wait_for(
                self._wiki.fetch_article(title),
                timeout=self._settings.chess_fetch_timeout_seconds,
            )
        except (TimeoutError, WikiClientError) as exc:
            self._resume_chess_clock(room, pause_monotonic)
            raise RoomError("WIKI_FETCH_FAILED", error_message, clock_resynced=True) from exc
        except BaseException:
            if room.chess_move_in_flight:
                self._resume_chess_clock(room, pause_monotonic)
            raise
        return article, pause_monotonic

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

    @staticmethod
    def _require_chess_turn(room: Room, team: TeamState) -> None:
        if room.chess_active_turn != team.team_id:
            raise RoomError("NOT_YOUR_TURN", "Wait for the other team to finish their move.")

    def _chess_preflight(self, room: Room, team: TeamState) -> bool:
        """Enforce turn order before a chess move. Returns True if the mover just flagged."""
        self._require_chess_turn(room, team)
        if room.chess_move_in_flight:
            raise RoomError("MOVE_IN_PROGRESS", "A move is already loading.")
        return chess_rules.flag_if_expired(room, team.team_id)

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
            if self._chess_preflight(room, team):
                return NavigationResult(
                    team_id=team.team_id, node=team.nodes[expected_node_id], flagged=True
                )
        elif team.total_moves >= self._settings.max_moves_per_team:
            raise RoomError("MOVE_LIMIT", "Maximum move limit reached for this match.")

        current_article = room.node_articles.get(expected_node_id)
        if current_article is None:
            raise RoomError("STATE_ERROR", "Current article is missing from server state.")

        raw_target = current_article.link_map.get(link_id)
        if raw_target is None:
            raise RoomError("INVALID_LINK", "Invalid link selected for the current article.")

        if chess_rules.is_link_blocked(room, team.team_id, raw_target):
            raise RoomError(
                "LINK_BLOCKED", chess_rules.blocked_link_message(room, team.team_id, raw_target)
            )

        # Fetch BEFORE mutating any state so upstream errors leave state untouched
        next_article, pause_monotonic = await self._fetch_article_with_chess_pause(
            room, raw_target, error_message="Could not load Wikipedia article. Please retry."
        )

        committed = False
        try:
            team = self._require_active_node(room, player_id, expected_node_id)
            if room.is_chess:
                self._require_chess_turn(room, team)

            raw_target_norm = normalize_wiki_title(raw_target)
            next_norm = normalize_wiki_title(next_article.canonical_title)
            reached_target = next_norm == normalize_wiki_title(room.target_title or "")

            redirect_added = False
            if room.is_chess:
                redirect_added = chess_rules.record_redirect(room, raw_target_norm, next_norm)
                if chess_rules.is_claimed_by_rival(room, team.team_id, next_norm):
                    self._bounce_claimed_redirect(room, team, next_article, pause_monotonic)

            new_node, now_ms = self._append_forward_node(
                room,
                team,
                expected_node_id=expected_node_id,
                link_id=link_id,
                next_article=next_article,
                raw_target_norm=raw_target_norm,
                next_norm=next_norm,
                reached_target=reached_target,
            )

            alerts: tuple[list[DramaAlert], list[DramaAlert], list[DramaAlert]] = ([], [], [])
            rival_links_changed = False
            if room.is_chess:
                won, rival_links_changed = chess_rules.apply_move(
                    room,
                    team,
                    next_article=next_article,
                    next_norm=next_norm,
                    redirect_added=redirect_added,
                    reached_target=reached_target,
                    pause_monotonic=pause_monotonic,
                    now_ms=now_ms,
                    max_moves=self._settings.max_moves_per_team,
                )
            else:
                won, alerts = self._apply_race_move(
                    room, team, next_article, next_norm, reached_target, now_ms
                )
            committed = True
        except RoomError as exc:
            # Any error after the fetch follows a clock pause; clients must re-anchor.
            exc.clock_resynced = room.is_chess
            raise
        finally:
            if not committed and room.chess_move_in_flight:
                self._resume_chess_clock(room, pause_monotonic)

        room.touch()
        own_alerts, opponent_alerts, both_alerts = alerts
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

    def _bounce_claimed_redirect(
        self,
        room: Room,
        team: TeamState,
        next_article: ArticleData,
        pause_monotonic: float,
    ) -> None:
        """An uncached redirect led to a rival-claimed page: refund the fetch and reject."""
        self._resume_chess_clock(room, pause_monotonic)
        chess_rules.prune_blocked_suggestions(room, team.team_id)
        if not chess_rules.has_any_legal_move(room, team.team_id):
            chess_rules.resolve_no_legal_moves(room, team.team_id)
        raise RoomError(
            "LINK_BLOCKED",
            chess_rules.blocked_link_message(room, team.team_id, next_article.display_title),
        )

    @staticmethod
    def _append_forward_node(
        room: Room,
        team: TeamState,
        *,
        expected_node_id: str,
        link_id: str,
        next_article: ArticleData,
        raw_target_norm: str,
        next_norm: str,
        reached_target: bool,
    ) -> tuple[TraceNode, int]:
        """Record a forward hop in the team's trace tree (shared by every game mode)."""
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
        return new_node, now_ms

    @staticmethod
    def _apply_race_move(
        room: Room,
        team: TeamState,
        next_article: ArticleData,
        next_norm: str,
        reached_target: bool,
        now_ms: int,
    ) -> tuple[bool, tuple[list[DramaAlert], list[DramaAlert], list[DramaAlert]]]:
        """Real-time Team Race / Solo: drama alerts and first-to-Target finish handling."""
        opponent_alerts: list[DramaAlert] = []
        both_alerts: list[DramaAlert] = []
        won = False

        if room.mode == GameMode.TWO_TEAM:
            opponent_alerts.append(
                DramaAlert(
                    kind="move",
                    team_id=team.team_id,
                    message=f"{team.name} moved to a new page.",
                )
            )

            other_team = room.teams[team.team_id.other]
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

        return won, ([], opponent_alerts, both_alerts)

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
            if self._chess_preflight(room, team):
                return RollbackResult(
                    team_id=team.team_id,
                    node=team.nodes[expected_node_id],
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

        # A cached ancestor needs no fetch: the clock is charged up to this instant.
        pause_monotonic = time.monotonic()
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
            if room.is_chess:
                self._require_chess_turn(room, team)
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
                chess_rules.apply_rollback(
                    room,
                    team,
                    found_ancestor,
                    steps=steps,
                    pause_monotonic=pause_monotonic,
                    now_ms=now_ms,
                    max_moves=self._settings.max_moves_per_team,
                )
            elif room.mode == GameMode.TWO_TEAM:
                opponent_alerts = self._race_rollback_alerts(room, team, ancestor_article, steps)
            committed = True
        except RoomError as exc:
            # Only a fetched ancestor paused the clock; cached rollbacks change nothing.
            exc.clock_resynced = room.is_chess and fetched
            raise
        finally:
            if not committed and room.chess_move_in_flight:
                self._resume_chess_clock(room, pause_monotonic)

        room.touch()
        return RollbackResult(
            team_id=team.team_id,
            node=found_ancestor,
            article=ancestor_article,
            steps_rolled_back=steps,
            opponent_alerts=opponent_alerts,
            both_alerts=[],
        )

    @staticmethod
    def _race_rollback_alerts(
        room: Room, team: TeamState, ancestor_article: ArticleData, steps: int
    ) -> list[DramaAlert]:
        step_word = "step" if steps == 1 else "steps"
        alerts = [
            DramaAlert(
                kind="rollback",
                team_id=team.team_id,
                message=f"{team.name} went back {steps} {step_word}.",
                steps=steps,
            )
        ]
        if has_match_point(ancestor_article, room.target_aliases):
            alerts.append(
                DramaAlert(
                    kind="match_point",
                    team_id=team.team_id,
                    message=f"Match point — {team.name} is 1 click away!",
                )
            )
        return alerts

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

        if chess_rules.is_link_blocked(room, team.team_id, target_title):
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
        chess_rules.reset(room)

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
