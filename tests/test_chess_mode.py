"""Unit and integration tests for Team Chess mode (Spec 011, Issue #21)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.fakes import FakeWikiClient
from wiki_chase.awards import compute_awards
from wiki_chase.config import Settings
from wiki_chase.models import (
    CHESS_TIME_CONTROLS,
    ChessTimeControl,
    ChessVisibility,
    CreateRoomRequest,
    GameMode,
    RoomPhase,
    TeamId,
)
from wiki_chase.room_manager import RoomError, RoomManager


def _make_manager(
    wiki: FakeWikiClient | None = None,
    *,
    max_moves_per_team: int = 500,
) -> RoomManager:
    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        max_moves_per_team=max_moves_per_team,
    )
    return RoomManager(settings=settings, wiki_client=wiki or FakeWikiClient())


def _link_id_for(article: Any, target_title: str) -> str:
    for lid, target in article.link_map.items():
        if target.lower() == target_title.lower():
            return lid
    raise AssertionError(f"Link to {target_title!r} not found in {article.link_map}")


async def _start_chess_match(
    mgr: RoomManager,
    *,
    start_title: str = "Roger Federer",
    target_title: str = "Banana",
    time_control: ChessTimeControl = ChessTimeControl.RAPID_5_5,
    visibility: ChessVisibility = ChessVisibility.FOG,
    with_viewers: bool = False,
) -> tuple[str, dict[TeamId, str], dict[TeamId, str]]:
    """Create a chess room, assign deterministic teams/drivers, and start racing.

    Returns (room_code, drivers_by_team, viewers_by_team).
    """
    room = mgr.create_room(
        mode=GameMode.TWO_TEAM_CHESS,
        chess_time_control=time_control,
        chess_visibility=visibility,
    )
    code = room.room_code
    p1 = mgr.join_room(code, "Alice", "tok-1")
    mgr.join_room(code, "Bob", "tok-2")
    if with_viewers:
        mgr.join_room(code, "Carol", "tok-3")
        mgr.join_room(code, "Dave", "tok-4")

    mgr.assign_teams(code, p1.player_id)
    mgr.confirm_teams(code, p1.player_id)

    drivers: dict[TeamId, str] = {
        TeamId.A: room.teams[TeamId.A].driver_player_id or "",
        TeamId.B: room.teams[TeamId.B].driver_player_id or "",
    }
    viewers: dict[TeamId, str] = {}
    for p in room.players.values():
        if p.team_id and drivers[p.team_id] != p.player_id:
            viewers[p.team_id] = p.player_id

    # Deterministically set Start -> Target via _prepare_countdown (no coin-flip flake)
    await mgr._prepare_countdown(room, start_title, target_title)
    await mgr.start_race(code)
    return code, drivers, viewers


# ---------------------------------------------------------------------------
# Task 1: Models, presets, 2-team flows, rematch, awards
# ---------------------------------------------------------------------------


def test_create_room_request_chess_defaults_and_non_chess_stripping() -> None:
    req_default = CreateRoomRequest(mode=GameMode.TWO_TEAM_CHESS)
    assert req_default.chess_time_control == ChessTimeControl.RAPID_5_5
    assert req_default.chess_visibility == ChessVisibility.FOG
    assert req_default.time_limit_seconds is None

    req_explicit = CreateRoomRequest(
        mode=GameMode.TWO_TEAM_CHESS,
        time_limit_seconds=600,
        chess_time_control=ChessTimeControl.CLASSICAL_20_20,
        chess_visibility=ChessVisibility.OPEN,
    )
    assert req_explicit.chess_time_control == ChessTimeControl.CLASSICAL_20_20
    assert req_explicit.chess_visibility == ChessVisibility.OPEN
    assert req_explicit.time_limit_seconds is None

    req_race = CreateRoomRequest(
        mode=GameMode.TWO_TEAM,
        time_limit_seconds=300,
        chess_time_control=ChessTimeControl.BLITZ_3_3,
        chess_visibility=ChessVisibility.OPEN,
    )
    assert req_race.chess_time_control is None
    assert req_race.chess_visibility is None
    assert req_race.time_limit_seconds == 300

    assert CHESS_TIME_CONTROLS[ChessTimeControl.BLITZ_3_3] == (180_000, 3_000)
    assert CHESS_TIME_CONTROLS[ChessTimeControl.RAPID_5_5] == (300_000, 5_000)
    assert CHESS_TIME_CONTROLS[ChessTimeControl.RAPID_10_10] == (600_000, 10_000)
    assert CHESS_TIME_CONTROLS[ChessTimeControl.CLASSICAL_20_20] == (1_200_000, 20_000)


@pytest.mark.asyncio
async def test_chess_shared_two_team_lifecycle_and_rematch() -> None:
    mgr = _make_manager()
    room = mgr.create_room(
        mode=GameMode.TWO_TEAM_CHESS,
        chess_time_control=ChessTimeControl.BLITZ_3_3,
        chess_visibility=ChessVisibility.OPEN,
    )
    assert room.is_two_team is True
    assert room.is_chess is True
    assert set(room.teams.keys()) == {TeamId.A, TeamId.B}

    host = mgr.join_room(room.room_code, "Alice", "tok-a")
    mgr.join_room(room.room_code, "Bob", "tok-b")
    mgr.assign_teams(room.room_code, host.player_id)
    mgr.rename_teams(
        room.room_code,
        host.player_id,
        team_a_name="Knights",
        team_b_name="Rooks",
        team_a_notes="Voice A",
    )
    mgr.confirm_teams(room.room_code, host.player_id)
    assert room.phase == RoomPhase.PAGE_PICK

    da = room.teams[TeamId.A].driver_player_id or ""
    db = room.teams[TeamId.B].driver_player_id or ""
    _, tid, changed = mgr.set_draft_pick(room.room_code, da, "Roger")
    assert tid == TeamId.A and changed is True

    await mgr.pick_page(room.room_code, da, "Roger Federer")
    await mgr.pick_page(room.room_code, db, "Banana")
    assert room.phase == RoomPhase.COUNTDOWN

    await mgr.start_race(room.room_code)
    assert room.phase == RoomPhase.RACING
    assert room.chess_first_mover in {TeamId.A, TeamId.B}
    assert room.chess_active_turn == room.chess_first_mover
    assert room.teams[TeamId.A].chess_remaining_ms == 180_000
    assert room.teams[TeamId.B].chess_remaining_ms == 180_000

    # Late joiner balances cleanly
    late, is_late = mgr.join_room_with_meta(room.room_code, "Carol", "tok-c")
    assert is_late is True
    assert late.team_id in {TeamId.A, TeamId.B}

    # Force REVEAL and test play_again rematch
    room.phase = RoomPhase.REVEAL
    room.winner_team_id = TeamId.A
    room.chess_outcome = "win"
    room.teams[TeamId.A].claimed_canonical_titles.add("switzerland")
    room.shared_resolved_redirects["bananas"] = "banana"

    restarted = mgr.play_again(room.room_code, host.player_id)
    assert restarted.phase == RoomPhase.LOBBY
    assert restarted.chess_time_control == ChessTimeControl.BLITZ_3_3
    assert restarted.chess_visibility == ChessVisibility.OPEN
    assert restarted.chess_first_mover is None
    assert restarted.chess_active_turn is None
    assert restarted.chess_final_move_team_id is None
    assert restarted.chess_outcome is None
    assert restarted.chess_last_move is None
    assert restarted.shared_resolved_redirects == {}
    for team in restarted.teams.values():
        assert team.driver_player_id is None
        assert team.chess_remaining_ms is None
        assert team.claimed_canonical_titles == set()
    for p in restarted.players.values():
        assert p.team_id is None


@pytest.mark.asyncio
async def test_chess_awards_for_win_time_and_draw() -> None:
    mgr = _make_manager()
    code, _, _ = await _start_chess_match(mgr)
    room = mgr.get_room(code)
    room.teams[TeamId.A].total_moves = 4
    room.teams[TeamId.A].chess_remaining_ms = 245_000
    room.teams[TeamId.A].finished_at_ms = 12_000

    win_awards = compute_awards(
        room.teams,
        TeamId.A,
        mode=GameMode.TWO_TEAM_CHESS,
        chess_outcome="win",
    )
    assert win_awards[0].key == "winner"
    assert "4 moves" in win_awards[0].detail
    assert "4:05" in win_awards[0].detail

    time_awards = compute_awards(
        room.teams,
        TeamId.A,
        mode=GameMode.TWO_TEAM_CHESS,
        chess_outcome="win_on_time",
    )
    assert time_awards[0].key == "winner"
    assert "on time" in time_awards[0].detail

    draw_awards = compute_awards(
        room.teams,
        None,
        mode=GameMode.TWO_TEAM_CHESS,
        chess_outcome="draw",
    )
    assert all(a.key != "winner" for a in draw_awards)


# ---------------------------------------------------------------------------
# Task 2: Turns, clocks, blocking, redirects, rollback, endgame & stalemate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_turn_enforcement_increment_and_scorched_earth_permanent_block() -> None:
    mgr = _make_manager()
    code, drivers, viewers = await _start_chess_match(
        mgr,
        time_control=ChessTimeControl.BLITZ_3_3,
        with_viewers=True,
    )
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    second = TeamId.B if first == TeamId.A else TeamId.A

    first_node = room.teams[first].current_node_id or ""
    second_node = room.teams[second].current_node_id or ""
    start_art = room.node_articles[first_node]

    # Out-of-turn navigate rejected with NOT_YOUR_TURN
    with pytest.raises(RoomError) as exc_info:
        await mgr.navigate(code, drivers[second], second_node, _link_id_for(start_art, "Tennis"))
    assert exc_info.value.code == "NOT_YOUR_TURN"

    # Waiting Viewer CAN suggest an unblocked link during rival's turn
    waiting_sug = mgr.suggest_link(
        code, viewers[second], second_node, _link_id_for(start_art, "Switzerland")
    )
    assert waiting_sug is not None
    assert waiting_sug.target_title == "Switzerland"

    # Move 1a: First mover hops to Switzerland
    res1 = await mgr.navigate(
        code, drivers[first], first_node, _link_id_for(start_art, "Switzerland")
    )
    assert res1.own_alerts == []
    assert res1.opponent_alerts == []
    assert res1.both_alerts == []
    assert room.chess_active_turn == second
    assert room.chess_turn_number == 1
    assert "switzerland" in room.teams[first].claimed_canonical_titles
    # Fischer +3s increment added (clock started at 180_000 and move took ~0ms)
    assert (room.teams[first].chess_remaining_ms or 0) >= 182_000
    # Rival's stale suggestion pointing to Switzerland was pruned
    assert room.teams[second].suggestions == []

    # Second mover cannot click Switzerland (blocked!) and Viewer cannot suggest it
    with pytest.raises(RoomError) as exc_block:
        await mgr.navigate(
            code, drivers[second], second_node, _link_id_for(start_art, "Switzerland")
        )
    assert exc_block.value.code == "LINK_BLOCKED"
    assert room.chess_active_turn == second  # Turn preserved!

    with pytest.raises(RoomError) as exc_sug_block:
        mgr.suggest_link(code, viewers[second], second_node, _link_id_for(start_art, "Switzerland"))
    assert exc_sug_block.value.code == "LINK_BLOCKED"

    # Move 1b: Second mover hops to Tennis
    await mgr.navigate(code, drivers[second], second_node, _link_id_for(start_art, "Tennis"))
    assert room.chess_active_turn == first
    assert room.chess_turn_number == 2
    assert "tennis" in room.teams[second].claimed_canonical_titles

    # Move 2a: First mover hops to Europe (depth 2)
    switz_node = room.teams[first].current_node_id or ""
    switz_art = room.node_articles[switz_node]
    await mgr.navigate(code, drivers[first], switz_node, _link_id_for(switz_art, "Europe"))
    assert room.chess_active_turn == second

    # Move 2b: Second mover hops to Sport
    tennis_node = room.teams[second].current_node_id or ""
    tennis_art = room.node_articles[tennis_node]
    await mgr.navigate(code, drivers[second], tennis_node, _link_id_for(tennis_art, "Sport"))
    assert room.chess_active_turn == first
    assert room.chess_turn_number == 3

    # Move 3a: First mover does a 2-hop Trace rollback all the way back to Start in ONE move
    europe_node = room.teams[first].current_node_id or ""
    rb = await mgr.rollback(code, drivers[first], europe_node, target_ancestor_id=first_node)
    assert rb.steps_rolled_back == 2
    assert rb.opponent_alerts == []
    assert rb.both_alerts == []
    assert room.teams[first].total_moves == 3
    assert room.teams[first].rollback_count == 1
    assert room.chess_active_turn == second
    # Scorched-Earth: Switzerland and Europe STAY permanently claimed even after rollback!
    assert "switzerland" in room.teams[first].claimed_canonical_titles
    assert "europe" in room.teams[first].claimed_canonical_titles
    # Start is never claimed
    assert "roger federer" not in room.teams[first].claimed_canonical_titles

    # Move 3b: Second mover rolls back 1 step to Tennis
    sport_node = room.teams[second].current_node_id or ""
    await mgr.rollback(code, drivers[second], sport_node, target_ancestor_id=None)
    assert room.chess_active_turn == first

    # Move 4a: First mover CAN revisit its OWN previously claimed Switzerland (opponent-only block)
    await mgr.navigate(code, drivers[first], first_node, _link_id_for(start_art, "Switzerland"))
    assert room.chess_active_turn == second


@pytest.mark.asyncio
async def test_redirect_bounce_preserves_turn_and_respects_fog_vs_open() -> None:
    pages = {
        "StartPage": ["Hub", "AliasHub", "Other"],
        "Hub": ["TargetPage"],
        "Other": ["AliasHub", "TargetPage"],
        "TargetPage": ["StartPage"],
    }
    redirects = {"AliasHub": "Hub"}

    for visibility in (ChessVisibility.FOG, ChessVisibility.OPEN):
        mgr = _make_manager(FakeWikiClient(pages=pages, redirects=redirects))
        code, drivers, _ = await _start_chess_match(
            mgr,
            start_title="StartPage",
            target_title="TargetPage",
            visibility=visibility,
        )
        room = mgr.get_room(code)
        first = room.chess_first_mover
        assert first is not None
        second = TeamId.B if first == TeamId.A else TeamId.A

        first_node = room.teams[first].current_node_id or ""
        second_node = room.teams[second].current_node_id or ""
        start_art = room.node_articles[first_node]

        # First mover claims Hub directly
        await mgr.navigate(code, drivers[first], first_node, _link_id_for(start_art, "Hub"))
        assert "hub" in room.teams[first].claimed_canonical_titles
        assert "aliashub" not in room.shared_resolved_redirects

        # Second mover clicks uncached redirect AliasHub -> resolves to Hub -> bounced!
        before_ms = room.teams[second].chess_remaining_ms
        with pytest.raises(RoomError) as exc_info:
            await mgr.navigate(
                code, drivers[second], second_node, _link_id_for(start_art, "AliasHub")
            )
        assert exc_info.value.code == "LINK_BLOCKED"
        if visibility == ChessVisibility.FOG:
            assert "Hub" not in exc_info.value.message
        else:
            assert "Hub" in exc_info.value.message
        # Turn preserved, clock not decremented by bounce, redirect cached room-wide
        assert room.chess_active_turn == second
        assert room.teams[second].chess_remaining_ms == before_ms
        assert room.shared_resolved_redirects.get("aliashub") == "hub"


@pytest.mark.asyncio
async def test_fetch_pause_fairness_concurrency_guard_and_15s_cap() -> None:
    class SlowFakeWiki(FakeWikiClient):
        def __init__(self, delay_seconds: float) -> None:
            super().__init__()
            self.delay_seconds = delay_seconds
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def fetch_article(self, title: str) -> Any:
            if title == "Switzerland":
                self.started.set()
                if self.delay_seconds > 0:
                    await asyncio.sleep(self.delay_seconds)
                else:
                    await self.release.wait()
            return await super().fetch_article(title)

    # 1. Slow fetch pauses clock + rejects concurrent move with MOVE_IN_PROGRESS
    wiki = SlowFakeWiki(delay_seconds=0)
    mgr = _make_manager(wiki)
    code, drivers, _ = await _start_chess_match(mgr, time_control=ChessTimeControl.BLITZ_3_3)
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    first_node = room.teams[first].current_node_id or ""
    start_art = room.node_articles[first_node]

    move_task = asyncio.create_task(
        mgr.navigate(code, drivers[first], first_node, _link_id_for(start_art, "Switzerland"))
    )
    await wiki.started.wait()
    assert room.chess_move_in_flight is True

    # Concurrent move rejected immediately
    with pytest.raises(RoomError) as exc_inflight:
        await mgr.navigate(code, drivers[first], first_node, _link_id_for(start_art, "Tennis"))
    assert exc_inflight.value.code == "MOVE_IN_PROGRESS"

    # Even after sleeping 120ms while paused, effective clock does not tick down
    paused_ms = mgr.effective_chess_remaining_ms(room, first)
    await asyncio.sleep(0.12)
    assert mgr.effective_chess_remaining_ms(room, first) == paused_ms

    wiki.release.set()
    await move_task
    assert room.chess_move_in_flight is False
    # Remaining ms should reflect ~0ms spent + 3000ms increment (not the 120ms wait!)
    assert (room.teams[first].chess_remaining_ms or 0) >= paused_ms + 2900

    # 2. Fetch exceeding cap fails with WIKI_FETCH_FAILED, zero time lost, turn kept
    wiki2 = SlowFakeWiki(delay_seconds=0.3)
    mgr2 = _make_manager(wiki2)
    mgr2.chess_fetch_timeout_seconds = 0.05
    code2, drivers2, _ = await _start_chess_match(mgr2, time_control=ChessTimeControl.BLITZ_3_3)
    room2 = mgr2.get_room(code2)
    first2 = room2.chess_first_mover
    assert first2 is not None
    node2 = room2.teams[first2].current_node_id or ""
    art2 = room2.node_articles[node2]

    with pytest.raises(RoomError) as exc_timeout:
        await mgr2.navigate(code2, drivers2[first2], node2, _link_id_for(art2, "Switzerland"))
    assert exc_timeout.value.code == "WIKI_FETCH_FAILED"
    assert room2.chess_active_turn == first2
    assert room2.chess_move_in_flight is False
    # Zero clock lost to the timed-out fetch (well above 179_900 ms)
    assert mgr2.effective_chess_remaining_ms(room2, first2) > 179_800


@pytest.mark.asyncio
async def test_final_move_equalizer_draw_win_flag_and_second_mover_immediate_win() -> None:
    pages = {
        "Start": ["BridgeA", "BridgeB"],
        "BridgeA": ["Target", "Detour"],
        "BridgeB": ["Target", "Detour"],
        "Detour": ["Start"],
        "Target": ["Start"],
    }

    # Case A: First mover hits Target on move 2 -> Second mover also hits Target -> DRAW
    mgr = _make_manager(FakeWikiClient(pages=pages))
    code, drivers, _ = await _start_chess_match(mgr, start_title="Start", target_title="Target")
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    second = TeamId.B if first == TeamId.A else TeamId.A

    s_art = room.node_articles[room.teams[first].current_node_id or ""]
    await mgr.navigate(
        code,
        drivers[first],
        room.teams[first].current_node_id or "",
        _link_id_for(s_art, "BridgeA"),
    )
    await mgr.navigate(
        code,
        drivers[second],
        room.teams[second].current_node_id or "",
        _link_id_for(s_art, "BridgeB"),
    )

    ba_art = room.node_articles[room.teams[first].current_node_id or ""]
    await mgr.navigate(
        code,
        drivers[first],
        room.teams[first].current_node_id or "",
        _link_id_for(ba_art, "Target"),
    )
    # Match MUST stay RACING for second mover's Final Move
    assert room.phase == RoomPhase.RACING
    assert room.chess_final_move_team_id == second
    assert room.chess_active_turn == second

    bb_art = room.node_articles[room.teams[second].current_node_id or ""]
    await mgr.navigate(
        code,
        drivers[second],
        room.teams[second].current_node_id or "",
        _link_id_for(bb_art, "Target"),
    )
    assert room.phase == RoomPhase.REVEAL
    assert room.winner_team_id is None
    assert room.chess_outcome == "draw"

    # Case B: Final Move where second mover fails to hit Target -> First mover WINS
    mgr_b = _make_manager(FakeWikiClient(pages=pages))
    code_b, drivers_b, _ = await _start_chess_match(
        mgr_b, start_title="Start", target_title="Target"
    )
    room_b = mgr_b.get_room(code_b)
    first_b = room_b.chess_first_mover
    assert first_b is not None
    second_b = TeamId.B if first_b == TeamId.A else TeamId.A

    s_art_b = room_b.node_articles[room_b.teams[first_b].current_node_id or ""]
    await mgr_b.navigate(
        code_b,
        drivers_b[first_b],
        room_b.teams[first_b].current_node_id or "",
        _link_id_for(s_art_b, "BridgeA"),
    )
    await mgr_b.navigate(
        code_b,
        drivers_b[second_b],
        room_b.teams[second_b].current_node_id or "",
        _link_id_for(s_art_b, "BridgeB"),
    )
    ba_art_b = room_b.node_articles[room_b.teams[first_b].current_node_id or ""]
    await mgr_b.navigate(
        code_b,
        drivers_b[first_b],
        room_b.teams[first_b].current_node_id or "",
        _link_id_for(ba_art_b, "Target"),
    )
    bb_art_b = room_b.node_articles[room_b.teams[second_b].current_node_id or ""]
    await mgr_b.navigate(
        code_b,
        drivers_b[second_b],
        room_b.teams[second_b].current_node_id or "",
        _link_id_for(bb_art_b, "Detour"),
    )
    assert room_b.phase == RoomPhase.REVEAL
    assert room_b.winner_team_id == first_b
    assert room_b.chess_outcome == "win"

    # Case C: Second mover reaches Target FIRST -> immediate WIN (no extra move for first)
    mgr_c = _make_manager(FakeWikiClient(pages=pages))
    code_c, drivers_c, _ = await _start_chess_match(
        mgr_c, start_title="Start", target_title="Target"
    )
    room_c = mgr_c.get_room(code_c)
    first_c = room_c.chess_first_mover
    assert first_c is not None
    second_c = TeamId.B if first_c == TeamId.A else TeamId.A

    s_art_c = room_c.node_articles[room_c.teams[first_c].current_node_id or ""]
    await mgr_c.navigate(
        code_c,
        drivers_c[first_c],
        room_c.teams[first_c].current_node_id or "",
        _link_id_for(s_art_c, "BridgeA"),
    )
    await mgr_c.navigate(
        code_c,
        drivers_c[second_c],
        room_c.teams[second_c].current_node_id or "",
        _link_id_for(s_art_c, "BridgeB"),
    )
    # First mover detours instead of hitting Target
    ba_art_c = room_c.node_articles[room_c.teams[first_c].current_node_id or ""]
    await mgr_c.navigate(
        code_c,
        drivers_c[first_c],
        room_c.teams[first_c].current_node_id or "",
        _link_id_for(ba_art_c, "Detour"),
    )
    # Second mover hits Target on move 2 -> wins immediately!
    bb_art_c = room_c.node_articles[room_c.teams[second_c].current_node_id or ""]
    await mgr_c.navigate(
        code_c,
        drivers_c[second_c],
        room_c.teams[second_c].current_node_id or "",
        _link_id_for(bb_art_c, "Target"),
    )
    assert room_c.phase == RoomPhase.REVEAL
    assert room_c.winner_team_id == second_c
    assert room_c.chess_outcome == "win"


@pytest.mark.asyncio
async def test_stalemate_final_move_trapped_flag_and_move_limit() -> None:
    # 1. Stalemate: Start has only 1 outgoing link; first mover claims it -> second trapped -> DRAW
    pages_one_exit = {
        "Start": ["OnlyBridge"],
        "OnlyBridge": ["Target"],
        "Target": ["Start"],
    }
    mgr = _make_manager(FakeWikiClient(pages=pages_one_exit))
    code, drivers, _ = await _start_chess_match(mgr, start_title="Start", target_title="Target")
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    s_art = room.node_articles[room.teams[first].current_node_id or ""]
    await mgr.navigate(
        code,
        drivers[first],
        room.teams[first].current_node_id or "",
        _link_id_for(s_art, "OnlyBridge"),
    )
    assert room.phase == RoomPhase.REVEAL
    assert room.winner_team_id is None
    assert room.chess_outcome == "draw"

    # 2. Final Move trapped on Start -> FIRST MOVER WINS (per §6.3)
    pages_trapped_final = {
        "Start": ["A1", "B1"],
        "A1": ["Target", "B1"],
        "B1": ["Start"],
        "Target": ["Start"],
    }
    mgr_ft = _make_manager(FakeWikiClient(pages=pages_trapped_final))
    code_ft, drivers_ft, _ = await _start_chess_match(
        mgr_ft, start_title="Start", target_title="Target"
    )
    room_ft = mgr_ft.get_room(code_ft)
    first_ft = room_ft.chess_first_mover
    assert first_ft is not None
    second_ft = TeamId.B if first_ft == TeamId.A else TeamId.A
    s_art_ft = room_ft.node_articles[room_ft.teams[first_ft].current_node_id or ""]

    await mgr_ft.navigate(
        code_ft,
        drivers_ft[first_ft],
        room_ft.teams[first_ft].current_node_id or "",
        _link_id_for(s_art_ft, "A1"),
    )
    await mgr_ft.navigate(
        code_ft,
        drivers_ft[second_ft],
        room_ft.teams[second_ft].current_node_id or "",
        _link_id_for(s_art_ft, "B1"),
    )
    # Exercise the exact Final Move zero-legal-moves guard with second back on Start
    room_ft.teams[first_ft].claimed_canonical_titles.update({"a1", "b1"})
    start_node_second = f"{second_ft.value}_n0"
    room_ft.teams[second_ft].current_node_id = start_node_second
    room_ft.teams[second_ft].nodes[start_node_second].parent_id = None
    a1_art = room_ft.node_articles[room_ft.teams[first_ft].current_node_id or ""]
    await mgr_ft.navigate(
        code_ft,
        drivers_ft[first_ft],
        room_ft.teams[first_ft].current_node_id or "",
        _link_id_for(a1_art, "Target"),
    )
    assert room_ft.phase == RoomPhase.REVEAL
    assert room_ft.winner_team_id == first_ft
    assert room_ft.chess_outcome == "win"

    # 3. Flagging (0:00) via check_chess_clock -> win_on_time
    mgr_flag = _make_manager()
    code_flag, _, _ = await _start_chess_match(mgr_flag)
    room_flag = mgr_flag.get_room(code_flag)
    active = room_flag.chess_active_turn
    assert active is not None
    rival = TeamId.B if active == TeamId.A else TeamId.A
    room_flag.teams[active].chess_remaining_ms = 0
    assert mgr_flag.check_chess_clock(code_flag) is True
    assert room_flag.phase == RoomPhase.REVEAL
    assert room_flag.winner_team_id == rival
    assert room_flag.chess_outcome == "win_on_time"

    # 4. Move limit reached on incoming turn -> DRAW
    mgr_lim = _make_manager(max_moves_per_team=10)
    code_lim, drivers_lim, _ = await _start_chess_match(mgr_lim)
    room_lim = mgr_lim.get_room(code_lim)
    first_lim = room_lim.chess_first_mover
    assert first_lim is not None
    second_lim = TeamId.B if first_lim == TeamId.A else TeamId.A
    room_lim.teams[second_lim].total_moves = 10
    art_lim = room_lim.node_articles[room_lim.teams[first_lim].current_node_id or ""]
    await mgr_lim.navigate(
        code_lim,
        drivers_lim[first_lim],
        room_lim.teams[first_lim].current_node_id or "",
        _link_id_for(art_lim, "Switzerland"),
    )
    assert room_lim.phase == RoomPhase.REVEAL
    assert room_lim.winner_team_id is None
    assert room_lim.chess_outcome == "draw"


# ---------------------------------------------------------------------------
# Task 3: HTTP API, WebSocket projection, link_states_update, Fog/Open security, Flag timer
# ---------------------------------------------------------------------------


def _drain_ws(ws: Any, predicate: Any, max_messages: int = 30) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for _ in range(max_messages):
        msg = ws.receive_json()
        collected.append(msg)
        if predicate(msg):
            return collected
    raise AssertionError(f"Expected message not received. Got: {collected}")


def test_ws_chess_fog_vs_open_blocking_link_states_update_and_rematch() -> None:
    import json

    from fastapi.testclient import TestClient

    from wiki_chase.main import create_app

    # Symmetric graph so BOTH coin-flip outcomes (Start->Target and Target->Start)
    # execute 100% of assertions deterministically on every run.
    pages = {
        "Start": ["BridgeA", "BridgeB", "AliasA"],
        "Target": ["BridgeA", "BridgeB", "AliasA"],
        "BridgeA": ["Start", "Target", "Detour"],
        "BridgeB": ["Start", "Target", "Detour"],
        "Detour": ["Start", "Target"],
    }
    redirects = {"AliasA": "BridgeA"}

    def find_lid(own: dict[str, Any], target: str) -> str:
        for sec in own["link_sections"]:
            for item in sec["links"]:
                if item["target_title"] == target:
                    return item["link_id"]
        raise AssertionError(target)

    for visibility in ("fog", "open"):
        settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
        app = create_app(
            settings=settings, wiki_client=FakeWikiClient(pages=pages, redirects=redirects)
        )
        with TestClient(app) as client:
            resp = client.post(
                "/api/rooms",
                json={
                    "mode": "two_team_chess",
                    "chess_time_control": "blitz_3_3",
                    "chess_visibility": visibility,
                },
            )
            assert resp.status_code == 201
            code = resp.json()["room_code"]

            with (
                client.websocket_connect(f"/ws/{code}") as ws1,
                client.websocket_connect(f"/ws/{code}") as ws2,
            ):
                ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "tok-1"})
                s1 = ws1.receive_json()
                assert s1["mode"] == "two_team_chess"
                assert s1["chess"]["time_control"] == "blitz_3_3"
                assert s1["chess"]["initial_ms"] == 180_000
                assert s1["chess"]["increment_ms"] == 3_000
                assert s1["chess"]["visibility"] == visibility

                ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "tok-2"})
                ws1.receive_json()
                ws2.receive_json()

                ws1.send_json({"type": "host_assign_teams"})
                ws1.receive_json()
                ws2.receive_json()

                # Private team notes & meeting links must stay private in BOTH fog and open modes
                ws1.send_json(
                    {
                        "type": "host_confirm_teams",
                        "team_a_notes": "SecretA",
                        "team_b_notes": "SecretB",
                        "team_a_meeting_url": "https://meet.example.com/team-a",
                        "team_b_meeting_url": "https://meet.example.com/team-b",
                    }
                )
                p1_state = ws1.receive_json()
                p2_state = ws2.receive_json()
                team1 = p1_state["self"]["team_id"]
                team2 = p2_state["self"]["team_id"]
                ws_by_team = {team1: ws1, team2: ws2}

                ws_by_team["A"].send_json({"type": "pick_draft", "title": "SecretDraftA"})
                ws_by_team["A"].send_json({"type": "pick_page", "title": "Start"})
                st_a_after_pick = ws_by_team["A"].receive_json()
                st_b_after_pick = ws_by_team["B"].receive_json()
                assert st_b_after_pick["teams"]["A"]["draft_pick_title"] is None
                assert st_b_after_pick["teams"]["A"]["notes"] is None
                assert st_b_after_pick["teams"]["A"]["meeting_url"] is None
                assert st_a_after_pick["teams"]["B"]["notes"] is None
                assert st_a_after_pick["teams"]["B"]["meeting_url"] is None

                ws_by_team["B"].send_json({"type": "pick_page", "title": "Target"})

                msgs_a = _drain_ws(ws_by_team["A"], lambda m: m["type"] == "own_article")
                msgs_b = _drain_ws(ws_by_team["B"], lambda m: m["type"] == "own_article")
                own_a = msgs_a[-1]
                own_b = msgs_b[-1]
                race_state_a = [m for m in msgs_a if m["type"] == "room_state"][-1]
                assert race_state_a["phase"] == "RACING"
                first = race_state_a["chess"]["first_mover_team_id"]
                second = "B" if first == "A" else "A"
                target_title = race_state_a["target_title"]
                assert race_state_a["chess"]["active_turn_team_id"] == first

                own_by_team = {"A": own_a, "B": own_b}
                bridge_a_lid = find_lid(own_by_team[first], "BridgeA")
                ws_by_team[first].send_json(
                    {
                        "type": "navigate",
                        "expected_node_id": own_by_team[first]["node_id"],
                        "link_id": bridge_a_lid,
                    }
                )
                first_msgs = _drain_ws(ws_by_team[first], lambda m: m["type"] == "own_article")
                second_msgs = _drain_ws(
                    ws_by_team[second], lambda m: m["type"] == "link_states_update"
                )
                assert not any(m["type"] == "drama_alert" for m in first_msgs + second_msgs)

                sec_state = [m for m in second_msgs if m["type"] == "room_state"][-1]
                sec_lsu = second_msgs[-1]
                assert sec_state["chess"]["active_turn_team_id"] == second
                assert sec_state["teams"][first]["claimed_count"] == 1
                assert (
                    sec_lsu["link_states"].get(find_lid(own_by_team[second], "BridgeA"))
                    == "blocked"
                )

                if visibility == "fog":
                    assert sec_state["chess"]["last_move"]["display_title"] is None
                    assert "BridgeA" not in json.dumps(sec_state)
                else:
                    assert sec_state["chess"]["last_move"]["display_title"] == "BridgeA"
                    assert "BridgeA" in json.dumps(sec_state)
                    assert sec_state["teams"][first]["notes"] is None
                    assert sec_state["teams"][first]["meeting_url"] is None

                # Redirect bounce on AliasA -> room_state + link_states_update + error
                alias_lid = find_lid(own_by_team[second], "AliasA")
                ws_by_team[second].send_json(
                    {
                        "type": "navigate",
                        "expected_node_id": own_by_team[second]["node_id"],
                        "link_id": alias_lid,
                    }
                )
                bounce_msgs = _drain_ws(ws_by_team[second], lambda m: m["type"] == "error")
                err_msg = bounce_msgs[-1]
                lsu_after = [m for m in bounce_msgs if m["type"] == "link_states_update"][-1]
                assert err_msg["code"] == "LINK_BLOCKED"
                assert lsu_after["link_states"].get(alias_lid) == "blocked"
                if visibility == "fog":
                    assert "BridgeA" not in err_msg["message"]
                else:
                    assert "BridgeA" in err_msg["message"]
                _drain_ws(ws_by_team[first], lambda m: m["type"] == "room_state")

                # Second -> BridgeB; First -> Target; Second rolls back -> First wins
                ws_by_team[second].send_json(
                    {
                        "type": "navigate",
                        "expected_node_id": own_by_team[second]["node_id"],
                        "link_id": find_lid(own_by_team[second], "BridgeB"),
                    }
                )
                _drain_ws(ws_by_team[second], lambda m: m["type"] == "own_article")
                own_b_bridge = _drain_ws(
                    ws_by_team[first], lambda m: m["type"] == "link_states_update"
                )[-1]
                assert own_b_bridge["type"] == "link_states_update"

                first_own_new = first_msgs[-1]
                ws_by_team[first].send_json(
                    {
                        "type": "navigate",
                        "expected_node_id": first_own_new["node_id"],
                        "link_id": find_lid(first_own_new, target_title),
                    }
                )
                fm_msgs_second = _drain_ws(
                    ws_by_team[second],
                    lambda m, expected=second: (
                        m["type"] == "room_state" and m["chess"]["final_move_team_id"] == expected
                    ),
                )
                assert fm_msgs_second[-1]["phase"] == "RACING"
                if visibility == "fog":
                    assert "BridgeA" not in json.dumps(fm_msgs_second[-1])
                _drain_ws(ws_by_team[first], lambda m: m["type"] == "own_article")

                ws_by_team[second].send_json(
                    {
                        "type": "rollback",
                        "expected_node_id": f"{second}_n1",
                        "target_ancestor_id": None,
                    }
                )
                rev_first = _drain_ws(
                    ws_by_team[first],
                    lambda m: m["type"] == "room_state" and m["phase"] == "REVEAL",
                )[-1]
                rev_second = _drain_ws(
                    ws_by_team[second],
                    lambda m: m["type"] == "room_state" and m["phase"] == "REVEAL",
                )[-1]
                assert rev_first["winner_team_id"] == first
                assert rev_first["chess"]["outcome"] == "win"
                assert rev_second["winner_team_id"] == first

                # Rematch returns to LOBBY preserving chess settings
                ws1.send_json({"type": "host_play_again"})
                lob1 = _drain_ws(
                    ws1, lambda m: m["type"] == "room_state" and m["phase"] == "LOBBY"
                )[-1]
                assert lob1["chess"]["time_control"] == "blitz_3_3"
                assert lob1["chess"]["visibility"] == visibility
                assert lob1["chess"]["active_turn_team_id"] is None


@pytest.mark.asyncio
async def test_handoff_blocked_in_flight_exception_cleanup_and_refund_cap() -> None:
    class FailingAndSlowWiki(FakeWikiClient):
        def __init__(self) -> None:
            super().__init__()
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.mode = "slow"

        async def fetch_article(self, title: str) -> Any:
            if title == "Switzerland":
                if self.mode == "slow":
                    self.started.set()
                    await self.release.wait()
                    raise RuntimeError("unexpected boom")
                if self.mode == "fail_delay":
                    await asyncio.sleep(0.06)
                    from wiki_chase.wiki_client import WikiClientError

                    raise WikiClientError("transient failure")
            return await super().fetch_article(title)

    wiki = FailingAndSlowWiki()
    mgr = _make_manager(wiki)
    mgr.chess_max_pause_refund_ms_per_turn = 40
    code, drivers, viewers = await _start_chess_match(mgr, with_viewers=True)
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    node = room.teams[first].current_node_id or ""
    art = room.node_articles[node]

    task = asyncio.create_task(
        mgr.navigate(code, drivers[first], node, _link_id_for(art, "Switzerland"))
    )
    await wiki.started.wait()
    with pytest.raises(RoomError) as exc_ho:
        mgr.handoff_driver(code, drivers[first], viewers[first])
    assert exc_ho.value.code == "MOVE_IN_PROGRESS"

    wiki.release.set()
    with pytest.raises(RuntimeError):
        await task
    assert room.chess_move_in_flight is False
    assert room.chess_clock_paused_at_monotonic is None

    wiki.mode = "fail_delay"
    room.chess_turn_pause_refunds_ms = 0
    before = mgr.effective_chess_remaining_ms(room, first)
    for _ in range(3):
        with pytest.raises(RoomError) as exc_fail:
            await mgr.navigate(code, drivers[first], node, _link_id_for(art, "Switzerland"))
        assert exc_fail.value.code == "WIKI_FETCH_FAILED"
    after = mgr.effective_chess_remaining_ms(room, first)
    assert room.chess_turn_pause_refunds_ms == 40
    assert before - after >= 80


@pytest.mark.asyncio
async def test_revisit_claimed_via_new_redirect_marks_rival_links_changed() -> None:
    pages = {
        "Start": ["Hub", "AliasHub", "Other"],
        "Hub": ["Start", "Target"],
        "Other": ["Start", "Target"],
        "Target": ["Start"],
    }
    redirects = {"AliasHub": "Hub"}
    mgr = _make_manager(FakeWikiClient(pages=pages, redirects=redirects))
    code, drivers, _ = await _start_chess_match(mgr, start_title="Start", target_title="Target")
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    second = TeamId.B if first == TeamId.A else TeamId.A
    s_art = room.node_articles[room.teams[first].current_node_id or ""]

    await mgr.navigate(
        code, drivers[first], room.teams[first].current_node_id or "", _link_id_for(s_art, "Hub")
    )
    await mgr.navigate(
        code,
        drivers[second],
        room.teams[second].current_node_id or "",
        _link_id_for(s_art, "Other"),
    )
    await mgr.rollback(code, drivers[first], room.teams[first].current_node_id or "", None)
    await mgr.rollback(code, drivers[second], room.teams[second].current_node_id or "", None)

    res = await mgr.navigate(
        code,
        drivers[first],
        room.teams[first].current_node_id or "",
        _link_id_for(s_art, "AliasHub"),
    )
    assert res.rival_links_changed is True
    assert room.shared_resolved_redirects.get("aliashub") == "hub"


@pytest.mark.asyncio
async def test_ws_manager_chess_flag_timer_auto_expires() -> None:
    from wiki_chase.ws_manager import RoomConnectionManager

    mgr = _make_manager()
    ws_mgr = RoomConnectionManager(room_manager=mgr)
    code, _, _ = await _start_chess_match(mgr)
    room = mgr.get_room(code)
    active = room.chess_active_turn
    assert active is not None
    rival = mgr.other_team_id(active)
    room.teams[active].chess_remaining_ms = 40

    ws_mgr.schedule_chess_flag_timer(code)
    await asyncio.sleep(0.12)
    assert room.phase == RoomPhase.REVEAL
    assert room.winner_team_id == rival
    assert room.chess_outcome == "win_on_time"
    await ws_mgr.cancel_all_tasks()


def test_non_chess_room_state_has_null_chess_field() -> None:
    from fastapi.testclient import TestClient

    from wiki_chase.main import create_app

    settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
    app = create_app(settings=settings, wiki_client=FakeWikiClient())
    with TestClient(app) as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with client.websocket_connect(f"/ws/{code}") as ws:
            ws.send_json({"type": "join", "nickname": "Alice", "client_token": "tok-1"})
            state = ws.receive_json()
            assert state["type"] == "room_state"
            assert state["chess"] is None


# ---------------------------------------------------------------------------
# Code-review regression tests (flag timer survival, resync scoping, pruning)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_flag_timer_survives_unexpected_fetch_error() -> None:
    from wiki_chase.ws_manager import RoomConnectionManager

    class BoomWiki(FakeWikiClient):
        async def fetch_article(self, title: str) -> Any:
            if title == "Switzerland":
                await asyncio.sleep(0.3)
                raise RuntimeError("parser blew up")
            return await super().fetch_article(title)

    mgr = _make_manager(BoomWiki())
    ws_mgr = RoomConnectionManager(room_manager=mgr)
    code, drivers, _ = await _start_chess_match(mgr)
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    room.teams[first].chess_remaining_ms = 200
    ws_mgr.schedule_chess_flag_timer(code)

    node = room.teams[first].current_node_id or ""
    art = room.node_articles[node]
    with pytest.raises(RuntimeError):
        await mgr.navigate(code, drivers[first], node, _link_id_for(art, "Switzerland"))

    # The timer woke mid-fetch, kept polling, and still flags once the clock hits 0.
    await asyncio.sleep(0.6)
    assert room.phase == RoomPhase.REVEAL
    assert room.chess_outcome == "win_on_time"
    assert room.winner_team_id == mgr.other_team_id(first)
    await ws_mgr.cancel_all_tasks()


@pytest.mark.asyncio
async def test_only_post_pause_move_errors_resync_the_room() -> None:
    from wiki_chase.main import _dispatch_ws_message, _SimpleRateLimiter
    from wiki_chase.ws_manager import RoomConnectionManager

    wiki = FakeWikiClient()
    mgr = _make_manager(wiki)
    ws_mgr = RoomConnectionManager(room_manager=mgr)
    broadcasts: list[str] = []

    async def counting_broadcast(room: Any, exclude_player_id: str | None = None) -> None:
        broadcasts.append(room.phase.value)

    ws_mgr.broadcast_room_state = counting_broadcast  # type: ignore[method-assign]
    code, drivers, viewers = await _start_chess_match(mgr, with_viewers=True)
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    second = mgr.other_team_id(first)
    node = room.teams[first].current_node_id or ""
    link_id = _link_id_for(room.node_articles[node], "Switzerland")

    async def send(player_id: str, expected: str) -> RoomError:
        with pytest.raises(RoomError) as exc_info:
            await _dispatch_ws_message(
                msg_type="navigate",
                raw={"type": "navigate", "expected_node_id": expected, "link_id": link_id},
                code=code,
                player_id=player_id,
                room_manager=mgr,
                ws_manager=ws_mgr,
                websocket=None,  # type: ignore[arg-type]
                pick_limiter=_SimpleRateLimiter(max_requests=100, window_seconds=60.0),
                action_limiter=_SimpleRateLimiter(max_requests=100, window_seconds=60.0),
            )
        return exc_info.value

    # Cheap rejections (no clock pause) stay private to the sender.
    assert (await send(viewers[first], node)).code == "NOT_DRIVER"
    second_node = room.teams[second].current_node_id or ""
    assert (await send(drivers[second], second_node)).code == "NOT_YOUR_TURN"
    assert broadcasts == []

    # A failed fetch paused and resumed the clock, so every client must re-anchor.
    wiki.fail_on_titles.add("Switzerland")
    err = await send(drivers[first], node)
    assert err.code == "WIKI_FETCH_FAILED"
    assert err.clock_resynced is True
    assert broadcasts == ["RACING"]
    await ws_mgr.cancel_all_tasks()


@pytest.mark.asyncio
async def test_redirect_bounce_prunes_the_bouncing_teams_stale_suggestion() -> None:
    pages = {
        "Start": ["Hub", "AliasHub", "Other"],
        "Hub": ["Start", "Target"],
        "Other": ["Start", "Target"],
        "Target": ["Start"],
    }
    mgr = _make_manager(FakeWikiClient(pages=pages, redirects={"AliasHub": "Hub"}))
    code, drivers, viewers = await _start_chess_match(
        mgr, start_title="Start", target_title="Target", with_viewers=True
    )
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    second = mgr.other_team_id(first)
    start_art = room.node_articles[room.teams[first].current_node_id or ""]
    second_node = room.teams[second].current_node_id or ""

    # Second team's Viewer suggests the (not yet known) redirect before the rival claims Hub.
    alias_lid = _link_id_for(start_art, "AliasHub")
    assert mgr.suggest_link(code, viewers[second], second_node, alias_lid) is not None
    await mgr.navigate(
        code,
        drivers[first],
        room.teams[first].current_node_id or "",
        _link_id_for(start_art, "Hub"),
    )
    assert len(room.teams[second].suggestions) == 1  # alias not yet resolved

    with pytest.raises(RoomError) as exc_info:
        await mgr.navigate(code, drivers[second], second_node, alias_lid)
    assert exc_info.value.code == "LINK_BLOCKED"
    assert exc_info.value.clock_resynced is True
    assert room.teams[second].suggestions == []


@pytest.mark.asyncio
async def test_finished_first_mover_cannot_suggest_during_final_move() -> None:
    pages = {
        "Start": ["BridgeA", "BridgeB"],
        "BridgeA": ["Target"],
        "BridgeB": ["Target"],
        "Target": ["Start"],
    }
    mgr = _make_manager(FakeWikiClient(pages=pages))
    code, drivers, viewers = await _start_chess_match(
        mgr, start_title="Start", target_title="Target", with_viewers=True
    )
    room = mgr.get_room(code)
    first = room.chess_first_mover
    assert first is not None
    second = mgr.other_team_id(first)
    start_art = room.node_articles[room.teams[first].current_node_id or ""]

    await mgr.navigate(
        code,
        drivers[first],
        room.teams[first].current_node_id or "",
        _link_id_for(start_art, "BridgeA"),
    )
    await mgr.navigate(
        code,
        drivers[second],
        room.teams[second].current_node_id or "",
        _link_id_for(start_art, "BridgeB"),
    )
    bridge_node = room.teams[first].current_node_id or ""
    await mgr.navigate(
        code, drivers[first], bridge_node, _link_id_for(room.node_articles[bridge_node], "Target")
    )
    assert room.chess_final_move_team_id == second

    target_node = room.teams[first].current_node_id or ""
    target_art = room.node_articles[target_node]
    assert (
        mgr.suggest_link(code, viewers[first], target_node, next(iter(target_art.link_map))) is None
    )
