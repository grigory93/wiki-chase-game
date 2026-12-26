"""Team Chess rules: clocks, Scorched-Earth blocking, and turn/outcome resolution (Spec 011).

Pure functions over ``Room`` state. ``RoomManager`` orchestrates validation, fetches, and
errors; this module owns every chess-specific decision so the shared move flow stays
readable and both move paths (navigate, rollback) resolve outcomes the same way.
"""

from __future__ import annotations

import secrets
import time
from typing import TYPE_CHECKING

from wiki_chase.models import (
    CHESS_TIME_CONTROLS,
    ArticleData,
    ChessOutcome,
    ChessTimeControl,
    ChessVisibility,
    RoomPhase,
    TeamId,
    TeamState,
    TraceNode,
)
from wiki_chase.wiki_sanitizer import normalize_wiki_title

if TYPE_CHECKING:
    from wiki_chase.room_manager import Room

# Bounds the room-wide redirect cache (public Wikipedia facts shared by both teams).
MAX_SHARED_REDIRECTS = 2000


def time_control(room: Room) -> tuple[int, int]:
    """Return ``(initial_ms, increment_ms)`` for the room's Fischer preset."""
    return CHESS_TIME_CONTROLS[room.chess_time_control or ChessTimeControl.RAPID_5_5]


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def reset(room: Room) -> None:
    """Clear all per-match chess state (keeps the Host's time control and board setting)."""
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


def begin(room: Room, start_aliases: dict[str, str]) -> None:
    """Start the clocks and pick the first mover once teams are placed on Start."""
    initial_ms, _ = time_control(room)
    for team in room.teams.values():
        team.chess_remaining_ms = initial_ms
    room.shared_resolved_redirects.update(start_aliases)
    first_mover = secrets.choice([TeamId.A, TeamId.B])
    room.chess_first_mover = first_mover
    room.chess_active_turn = first_mover
    room.chess_turn_number = 1
    _start_turn(room, first_mover)


def _start_turn(room: Room, team_id: TeamId) -> None:
    room.chess_active_turn = team_id
    room.chess_turn_started_monotonic = time.monotonic()
    room.chess_turn_pause_refunds_ms = 0


# ---------------------------------------------------------------------------
# Scorched-Earth blocking
# ---------------------------------------------------------------------------


def is_start_or_target(room: Room, norm_title: str) -> bool:
    return (
        norm_title
        in {
            normalize_wiki_title(room.start_title or ""),
            normalize_wiki_title(room.target_title or ""),
        }
        or norm_title in room.target_aliases
    )


def is_claimed_by_rival(room: Room, team_id: TeamId, norm_title: str) -> bool:
    if is_start_or_target(room, norm_title):
        return False
    return norm_title in room.teams[team_id.other].claimed_canonical_titles


def is_link_blocked(room: Room, team_id: TeamId, raw_target_title: str) -> bool:
    """Return True iff the link resolves to a page permanently claimed by the rival."""
    if not room.is_chess:
        return False
    raw_norm = normalize_wiki_title(raw_target_title)
    resolved = room.shared_resolved_redirects.get(
        raw_norm, room.teams[team_id].resolved_redirects.get(raw_norm, raw_norm)
    )
    return is_claimed_by_rival(room, team_id, resolved)


def blocked_link_message(room: Room, team_id: TeamId, title: str) -> str:
    """Fog of war never names the claimed page; Open board does."""
    if room.chess_visibility == ChessVisibility.OPEN:
        return f"That link leads to {title}, claimed by {room.teams[team_id.other].name}."
    return "That link leads to an unavailable page. Pick another move."


def record_redirect(room: Room, raw_norm: str, next_norm: str) -> bool:
    """Cache a newly discovered redirect room-wide. Returns True if it was new."""
    if (
        not raw_norm
        or raw_norm == next_norm
        or raw_norm in room.shared_resolved_redirects
        or len(room.shared_resolved_redirects) >= MAX_SHARED_REDIRECTS
    ):
        return False
    room.shared_resolved_redirects[raw_norm] = next_norm
    return True


def prune_blocked_suggestions(room: Room, team_id: TeamId) -> None:
    team = room.teams[team_id]
    team.suggestions = [
        s for s in team.suggestions if not is_link_blocked(room, team_id, s.target_title)
    ]


def has_any_legal_move(room: Room, team_id: TeamId) -> bool:
    """Rollback is always legal off Start; on Start at least one link must be unclaimed."""
    team = room.teams[team_id]
    node = team.nodes.get(team.current_node_id or "")
    if node is None:
        return False
    if node.parent_id is not None:
        return True
    article = room.node_articles.get(node.node_id)
    if article is None:
        return False
    return any(not is_link_blocked(room, team_id, t) for t in article.link_map.values())


# ---------------------------------------------------------------------------
# Clocks
# ---------------------------------------------------------------------------


def effective_remaining_ms(room: Room, team_id: TeamId) -> int:
    """Authoritative remaining clock, frozen at the pause point while a fetch is in flight."""
    team = room.teams[team_id]
    base_ms = team.chess_remaining_ms or 0
    if (
        not room.is_chess
        or room.phase != RoomPhase.RACING
        or room.chess_active_turn != team_id
        or room.chess_turn_started_monotonic is None
    ):
        return base_ms
    paused_at = room.chess_clock_paused_at_monotonic
    ref = paused_at if paused_at is not None else time.monotonic()
    spent_ms = max(0, int((ref - room.chess_turn_started_monotonic) * 1000))
    return max(0, base_ms - spent_ms)


def pause_clock(room: Room) -> float:
    pause_monotonic = time.monotonic()
    room.chess_move_in_flight = True
    room.chess_clock_paused_at_monotonic = pause_monotonic
    return pause_monotonic


def resume_clock(room: Room, pause_monotonic: float, *, max_refund_ms: int) -> None:
    """Refund the pause (capped per turn) so Wikipedia latency never burns a clock."""
    if room.chess_turn_started_monotonic is not None:
        pause_ms = max(0, int((time.monotonic() - pause_monotonic) * 1000))
        refund_ms = min(pause_ms, max(0, max_refund_ms - room.chess_turn_pause_refunds_ms))
        room.chess_turn_pause_refunds_ms += refund_ms
        room.chess_turn_started_monotonic += refund_ms / 1000.0
    room.chess_move_in_flight = False
    room.chess_clock_paused_at_monotonic = None


def _commit_clock(room: Room, team: TeamState, pause_monotonic: float) -> None:
    """Deduct time spent up to the pause point and add the Fischer increment."""
    spent_ms = 0
    if room.chess_turn_started_monotonic is not None:
        spent_ms = max(0, int((pause_monotonic - room.chess_turn_started_monotonic) * 1000))
    _, increment_ms = time_control(room)
    team.chess_remaining_ms = max(0, (team.chess_remaining_ms or 0) - spent_ms) + increment_ms
    room.chess_move_in_flight = False
    room.chess_clock_paused_at_monotonic = None


def flag_if_expired(room: Room, team_id: TeamId) -> bool:
    """Finalize a loss on time if ``team_id``'s clock has reached 0."""
    if effective_remaining_ms(room, team_id) > 0:
        return False
    flagged = room.teams[team_id]
    flagged.chess_remaining_ms = 0
    when = " on the final move" if room.chess_final_move_team_id == team_id else ""
    _finalize(
        room,
        winner_team_id=team_id.other,
        outcome="win_on_time",
        end_reason=f"{flagged.name} ran out of time{when}.",
    )
    return True


# ---------------------------------------------------------------------------
# Moves and outcomes (SPEC 011 §6.3)
# ---------------------------------------------------------------------------


def apply_move(
    room: Room,
    team: TeamState,
    *,
    next_article: ArticleData,
    next_norm: str,
    redirect_added: bool,
    reached_target: bool,
    pause_monotonic: float,
    now_ms: int,
    max_moves: int,
) -> tuple[bool, bool]:
    """Commit a forward hop. Returns ``(won, rival_links_changed)``."""
    _commit_clock(room, team, pause_monotonic)
    rival_links_changed = False
    if not is_start_or_target(room, next_norm):
        newly_claimed = next_norm not in team.claimed_canonical_titles
        team.claimed_canonical_titles.add(next_norm)
        # A new redirect alias to an already-claimed page also grays out for the rival.
        rival_links_changed = newly_claimed or redirect_added
        prune_blocked_suggestions(room, team.team_id.other)
    _record_last_move(
        room, team, "move", 0, next_article.canonical_title, next_article.display_title
    )
    won = _complete_turn(
        room, team, reached_target=reached_target, now_ms=now_ms, max_moves=max_moves
    )
    return won, rival_links_changed


def apply_rollback(
    room: Room,
    team: TeamState,
    ancestor: TraceNode,
    *,
    steps: int,
    pause_monotonic: float,
    now_ms: int,
    max_moves: int,
) -> None:
    """Commit a rollback of any depth as a single move (claims are never released)."""
    _commit_clock(room, team, pause_monotonic)
    _record_last_move(
        room, team, "rollback", steps, ancestor.canonical_title, ancestor.display_title
    )
    _complete_turn(room, team, reached_target=False, now_ms=now_ms, max_moves=max_moves)


def resolve_no_legal_moves(room: Room, team_id: TeamId) -> None:
    """A team with no legal move loses its Final Move, otherwise the game is a stalemate."""
    if room.chess_final_move_team_id == team_id:
        first = room.teams[team_id.other]
        _finalize(
            room, winner_team_id=first.team_id, outcome="win", end_reason=_reached(room, first)
        )
    else:
        _finalize(
            room,
            winner_team_id=None,
            outcome="draw",
            end_reason=f"Stalemate — {room.teams[team_id].name} has no legal moves.",
        )


def _complete_turn(
    room: Room,
    mover: TeamState,
    *,
    reached_target: bool,
    now_ms: int,
    max_moves: int,
) -> bool:
    """Hand the turn over or finish the match. Returns True if the mover won."""
    first = room.chess_first_mover or TeamId.A
    second = first.other

    if room.chess_final_move_team_id == mover.team_id:
        if reached_target:
            mover.finished_at_ms = now_ms
            _finalize(
                room,
                winner_team_id=None,
                outcome="draw",
                end_reason=_reached(room, mover, both=True),
            )
        else:
            winner = room.teams[first]
            _finalize(room, winner_team_id=first, outcome="win", end_reason=_reached(room, winner))
        return False

    if reached_target:
        mover.finished_at_ms = now_ms
        if mover.team_id == second:
            # The first mover already played its move N, so reaching Target first wins.
            _finalize(room, winner_team_id=second, outcome="win", end_reason=_reached(room, mover))
            return True
        # First mover reached Target on move N: the second mover gets its matching move.
        room.chess_final_move_team_id = second
        if not has_any_legal_move(room, second):
            resolve_no_legal_moves(room, second)
            return True
        _start_turn(room, second)
        return False

    next_id = mover.team_id.other
    if next_id == first:
        room.chess_turn_number += 1
    if not has_any_legal_move(room, next_id):
        resolve_no_legal_moves(room, next_id)
    elif room.teams[next_id].total_moves >= max_moves:
        _finalize(room, winner_team_id=None, outcome="draw", end_reason="Move limit reached.")
    else:
        _start_turn(room, next_id)
    return False


def _record_last_move(
    room: Room,
    team: TeamState,
    kind: str,
    steps: int,
    canonical_title: str,
    display_title: str,
) -> None:
    room.chess_last_move = {
        "team_id": team.team_id.value,
        "kind": kind,
        "steps": steps,
        "move_number": room.chess_turn_number,
        "canonical_title": canonical_title,
        "display_title": display_title,
    }


def _reached(room: Room, team: TeamState, *, both: bool = False) -> str:
    target = room.target_title or "the target"
    move_word = "move" if team.total_moves == 1 else "moves"
    who = "Both teams" if both else team.name
    return f"{who} reached {target} in {team.total_moves} {move_word}."


def _finalize(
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
