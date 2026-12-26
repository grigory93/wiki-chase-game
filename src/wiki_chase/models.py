"""Domain models and API schemas for Wiki Chase."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GameMode(StrEnum):
    TWO_TEAM = "two_team"
    TWO_TEAM_CHESS = "two_team_chess"
    SOLO = "solo"


class ChessTimeControl(StrEnum):
    BLITZ_3_3 = "blitz_3_3"
    RAPID_5_5 = "rapid_5_5"
    RAPID_10_10 = "rapid_10_10"
    CLASSICAL_20_20 = "classical_20_20"


class ChessVisibility(StrEnum):
    FOG = "fog"
    OPEN = "open"


ChessOutcome = Literal["win", "win_on_time", "draw"]

# (initial_ms, increment_ms) per Fischer chess preset
CHESS_TIME_CONTROLS: dict[ChessTimeControl, tuple[int, int]] = {
    ChessTimeControl.BLITZ_3_3: (180_000, 3_000),
    ChessTimeControl.RAPID_5_5: (300_000, 5_000),
    ChessTimeControl.RAPID_10_10: (600_000, 10_000),
    ChessTimeControl.CLASSICAL_20_20: (1_200_000, 20_000),
}


class RoomPhase(StrEnum):
    LOBBY = "LOBBY"
    TEAM_ASSIGNMENT = "TEAM_ASSIGNMENT"
    PAGE_PICK = "PAGE_PICK"
    COUNTDOWN = "COUNTDOWN"
    RACING = "RACING"
    WINNER_DECLARED = "WINNER_DECLARED"
    FINISHED_CONTINUE = "FINISHED_CONTINUE"
    REVEAL = "REVEAL"
    ENDED = "ENDED"


class TeamId(StrEnum):
    A = "A"
    B = "B"

    @property
    def other(self) -> TeamId:
        return TeamId.B if self is TeamId.A else TeamId.A


class NodeStatus(StrEnum):
    ACTIVE = "active"
    ANCESTOR = "ancestor"
    DEAD_END = "dead_end"
    TARGET = "target"


class CreateRoomRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: GameMode = GameMode.TWO_TEAM
    time_limit_seconds: int | None = Field(default=None, ge=60, le=7200)
    chess_time_control: ChessTimeControl | None = None
    chess_visibility: ChessVisibility | None = None

    @model_validator(mode="after")
    def _normalize_mode_options(self) -> CreateRoomRequest:
        if self.mode == GameMode.TWO_TEAM_CHESS:
            if self.chess_time_control is None:
                self.chess_time_control = ChessTimeControl.RAPID_5_5
            if self.chess_visibility is None:
                self.chess_visibility = ChessVisibility.FOG
            self.time_limit_seconds = None
        else:
            self.chess_time_control = None
            self.chess_visibility = None
        return self


class CreateRoomResponse(BaseModel):
    room_code: str
    join_url: str


class ArticlePreview(BaseModel):
    """Sanitized Wikipedia lead thumbnail and 1-line description for topic previews."""

    model_config = ConfigDict(extra="forbid")

    title: str
    display_title: str
    description: str = ""
    thumbnail_url: str | None = None
    thumbnail_width: int | None = None
    thumbnail_height: int | None = None


class ArticleLinkItem(BaseModel):
    """Single deduplicated outgoing Wikipedia link entry within an article section."""

    model_config = ConfigDict(extra="forbid")

    link_id: str
    label: str
    target_title: str
    term_count: int = Field(default=1, ge=1)


class ArticleLinkSection(BaseModel):
    """Section-grouped outgoing Wikipedia links for the Left Link Navigator."""

    model_config = ConfigDict(extra="forbid")

    section_id: str
    title: str
    links: list[ArticleLinkItem] = Field(default_factory=list)


class LinkSuggestion(BaseModel):
    """Teammate-suggested link candidate on the team's current active article."""

    model_config = ConfigDict(extra="forbid")

    nav_link_id: str
    clicked_link_id: str
    prose_link_ids: list[str] = Field(default_factory=list)
    label: str
    target_title: str
    section_id: str
    suggested_by: str


class ArticleData(BaseModel):
    """Sanitized Wikipedia article payload and structured section-grouped link index."""

    model_config = ConfigDict(extra="forbid")

    canonical_title: str
    display_title: str
    source_url: str
    own_html: str
    link_map: dict[str, str] = Field(default_factory=dict)
    link_labels: dict[str, str] = Field(default_factory=dict)
    link_section_ids: dict[str, str] = Field(default_factory=dict)
    section_primary_links: dict[str, str] = Field(default_factory=dict)
    section_prose_links: dict[str, list[str]] = Field(default_factory=dict)
    link_sections: list[ArticleLinkSection] = Field(default_factory=list)
    normalized_targets: set[str] = Field(default_factory=set)

    @property
    def outgoing_link_count(self) -> int:
        return len(self.link_map)


class Player(BaseModel):
    player_id: str
    client_token: str
    nickname: str = Field(min_length=1, max_length=32)
    is_host: bool = False
    team_id: TeamId | None = None
    connected: bool = True
    join_order: int = 0


class TraceNode(BaseModel):
    node_id: str
    parent_id: str | None
    canonical_title: str
    display_title: str
    depth: int = Field(ge=0)
    status: NodeStatus
    entered_at_ms: int = Field(ge=0)
    left_at_ms: int | None = None
    clicked_link_id: str | None = None


class TraceEvent(BaseModel):
    seq: int = Field(ge=1)
    timestamp_ms: int = Field(ge=0)
    team_id: TeamId
    kind: Literal["move", "rollback", "win"]
    from_node_id: str | None
    to_node_id: str
    clicked_link_id: str | None = None
    steps_rolled_back: int = Field(default=0, ge=0)


class TeamState(BaseModel):
    team_id: TeamId
    name: str
    meeting_url: str | None = None
    notes: str | None = None
    driver_player_id: str | None = None
    draft_pick_title: str | None = None
    picked_title: str | None = None
    picked_display_title: str | None = None
    picked_raw_norm: str | None = None
    current_node_id: str | None = None
    nodes: dict[str, TraceNode] = Field(default_factory=dict)
    visited_canonical_titles: set[str] = Field(default_factory=set)
    resolved_redirects: dict[str, str] = Field(default_factory=dict)
    suggestions: list[LinkSuggestion] = Field(default_factory=list)
    total_moves: int = 0
    rollback_count: int = 0
    last_move_at_ms: int | None = None
    finished_at_ms: int | None = None
    node_counter: int = 0
    chess_remaining_ms: int | None = None
    claimed_canonical_titles: set[str] = Field(default_factory=set)

    @property
    def avg_move_ms(self) -> int | None:
        if self.total_moves <= 0 or self.last_move_at_ms is None:
            return None
        return round(self.last_move_at_ms / self.total_moves)

    @property
    def active_hops(self) -> int:
        if not self.current_node_id or self.current_node_id not in self.nodes:
            return 0
        return self.nodes[self.current_node_id].depth

    @property
    def dead_end_count(self) -> int:
        return sum(1 for node in self.nodes.values() if node.status == NodeStatus.DEAD_END)

    def active_path(self) -> list[TraceNode]:
        """Return ordered nodes from Start to current active node."""
        if not self.current_node_id or self.current_node_id not in self.nodes:
            return []
        path: list[TraceNode] = []
        cursor: str | None = self.current_node_id
        seen: set[str] = set()
        while cursor and cursor in self.nodes and cursor not in seen:
            seen.add(cursor)
            node = self.nodes[cursor]
            path.append(node)
            cursor = node.parent_id
        path.reverse()
        return path


class DramaAlert(BaseModel):
    kind: Literal["move", "rollback", "paths_crossed", "match_point"]
    team_id: TeamId
    message: str
    steps: int = 0


class Award(BaseModel):
    key: Literal["winner", "biggest_rabbit_hole", "most_detours"]
    title: str
    team_ids: list[TeamId]
    detail: str
