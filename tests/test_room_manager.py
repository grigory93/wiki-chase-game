"""Unit tests for in-memory room lifecycle, single-path engine, rollback, alerts & disconnects."""

from __future__ import annotations

import pytest

from tests.fakes import FakeWikiClient
from wiki_chase.config import Settings
from wiki_chase.models import GameMode, NodeStatus, RoomPhase, TeamId
from wiki_chase.room_manager import RoomError, RoomManager


def _make_manager(wiki: FakeWikiClient | None = None) -> RoomManager:
    settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
    return RoomManager(settings=settings, wiki_client=wiki or FakeWikiClient())


@pytest.mark.asyncio
async def test_lobby_team_split_no_late_join_and_reshuffle() -> None:
    mgr = _make_manager()
    room = mgr.create_room(mode=GameMode.TWO_TEAM)

    p1 = mgr.join_room(room.room_code, nickname="Alice", client_token="tok-1")
    p2 = mgr.join_room(room.room_code, nickname="Bob", client_token="tok-2")
    mgr.join_room(room.room_code, nickname="Cara", client_token="tok-3")
    mgr.join_room(room.room_code, nickname="Dan", client_token="tok-4")

    assert p1.is_host is True
    assert p2.is_host is False

    # Duplicate nickname rejected
    with pytest.raises(RoomError, match="Nickname"):
        mgr.join_room(room.room_code, nickname="alice", client_token="tok-5")

    mgr.assign_teams(room.room_code, p1.player_id)
    assert room.phase == RoomPhase.TEAM_ASSIGNMENT
    team_a_players = [p for p in room.players.values() if p.team_id == TeamId.A]
    team_b_players = [p for p in room.players.values() if p.team_id == TeamId.B]
    assert len(team_a_players) == 2
    assert len(team_b_players) == 2
    assert room.teams[TeamId.A].driver_player_id is not None
    assert room.teams[TeamId.B].driver_player_id is not None

    # No late joining once room leaves LOBBY
    with pytest.raises(RoomError, match="already started"):
        mgr.join_room(room.room_code, nickname="Eve", client_token="tok-6")

    # Reshuffle keeps balanced split
    mgr.reshuffle_teams(room.room_code, p1.player_id)
    assert room.phase == RoomPhase.TEAM_ASSIGNMENT
    assert len([p for p in room.players.values() if p.team_id == TeamId.A]) == 2

    # Host can customize team names during TEAM_ASSIGNMENT; empty reverts to default; >24 rejected
    with pytest.raises(RoomError, match="Only the host"):
        mgr.rename_teams(room.room_code, p2.player_id, team_a_name="Hackers")
    with pytest.raises(RoomError, match="1 to 24"):
        mgr.rename_teams(room.room_code, p1.player_id, team_a_name="X" * 25)
    mgr.rename_teams(room.room_code, p1.player_id, team_a_name="  Blue  Comets ", team_b_name="   ")
    assert room.teams[TeamId.A].name == "Blue Comets"
    assert room.teams[TeamId.B].name == "Team B"

    # Non-host cannot confirm teams
    with pytest.raises(RoomError, match="Only the host"):
        mgr.confirm_teams(room.room_code, p2.player_id)

    mgr.confirm_teams(room.room_code, p1.player_id, team_b_name="Orange Sparks")
    assert room.teams[TeamId.A].name == "Blue Comets"
    assert room.teams[TeamId.B].name == "Orange Sparks"
    assert room.phase == RoomPhase.PAGE_PICK


@pytest.mark.asyncio
async def test_secret_pick_coin_flip_navigation_rollback_alerts_and_win_continue() -> None:
    wiki = FakeWikiClient()
    mgr = _make_manager(wiki)
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    p1 = mgr.join_room(room.room_code, nickname="Alice", client_token="tok-1")
    mgr.join_room(room.room_code, nickname="Bob", client_token="tok-2")
    mgr.assign_teams(room.room_code, p1.player_id)
    mgr.confirm_teams(room.room_code, p1.player_id)

    driver_a = room.teams[TeamId.A].driver_player_id
    driver_b = room.teams[TeamId.B].driver_player_id
    assert driver_a and driver_b

    # Both drivers lock secret picks
    await mgr.pick_page(room.room_code, driver_a, "Roger Federer")
    assert room.phase == RoomPhase.PAGE_PICK
    await mgr.pick_page(room.room_code, driver_b, "Banana")
    assert room.phase == RoomPhase.COUNTDOWN

    # Force deterministic Start=Roger Federer, Target=Banana for path testing
    room.start_title = "Roger Federer"
    room.target_title = "Banana"
    await mgr.start_race(room.room_code)
    assert room.phase == RoomPhase.RACING

    team_a = room.teams[TeamId.A]
    team_b = room.teams[TeamId.B]
    start_a = team_a.current_node_id
    start_b = team_b.current_node_id
    assert start_a and start_b

    # Server-authoritative navigation: invalid link_id rejected
    with pytest.raises(RoomError, match="Invalid link"):
        await mgr.navigate(room.room_code, driver_a, start_a, "L999")

    # Cross-team node ID rejected (Team B driver cannot navigate Team A's node)
    with pytest.raises(RoomError, match="Stale"):
        await mgr.navigate(room.room_code, driver_b, start_a, "L1")

    # Team A moves Roger Federer -> Switzerland (L1)
    # Switzerland links directly to Banana -> triggers Match Point! to Team B ONLY
    res_a1 = await mgr.navigate(room.room_code, driver_a, start_a, "L1")
    assert res_a1.article.canonical_title == "Switzerland"
    assert not hasattr(res_a1, "clicked_link_id")
    assert res_a1.node.clicked_link_id == "L1"
    assert room.events[-1].clicked_link_id == "L1"
    assert any(a.kind == "move" for a in res_a1.opponent_alerts)
    assert any(a.kind == "match_point" for a in res_a1.opponent_alerts)
    assert not any(a.kind == "match_point" for a in res_a1.own_alerts)

    # Stale node_id rejected (single-path enforcement)
    with pytest.raises(RoomError, match="Stale"):
        await mgr.navigate(room.room_code, driver_a, start_a, "L2")

    # Team B moves Roger Federer -> Tennis (L2) -> Yellow (L3), which links to Bananas (redirect!)
    res_b1 = await mgr.navigate(room.room_code, driver_b, start_b, "L2")
    assert res_b1.article.canonical_title == "Tennis"
    yellow_link = next(k for k, v in res_b1.article.link_map.items() if v == "Yellow")
    res_b2 = await mgr.navigate(room.room_code, driver_b, res_b1.node.node_id, yellow_link)
    assert res_b2.article.canonical_title == "Yellow"
    # Match Point triggered via redirect alias "Bananas" -> "Banana"
    assert any(a.kind == "match_point" for a in res_b2.opponent_alerts)

    # Team B rolls back directly from Yellow (depth 2) -> Start (depth 0)
    rb = await mgr.rollback(room.room_code, driver_b, res_b2.node.node_id, start_b)
    assert rb.steps_rolled_back == 2
    assert team_b.active_hops == 0
    assert team_b.rollback_count == 1
    assert team_b.dead_end_count == 2
    assert team_b.nodes[res_b1.node.node_id].status == NodeStatus.DEAD_END
    assert team_b.nodes[res_b2.node.node_id].status == NodeStatus.DEAD_END
    # Returning to Start must NOT trigger Paths Crossed
    assert not any(a.kind == "paths_crossed" for a in rb.both_alerts)
    assert any(a.kind == "rollback" and a.steps == 2 for a in rb.opponent_alerts)

    # Team B moves to Switzerland -> triggers Paths Crossed ONCE (both teams notified)
    res_b3 = await mgr.navigate(room.room_code, driver_b, start_b, "L1")
    assert any(a.kind == "paths_crossed" for a in res_b3.both_alerts)

    # Team B rolls back and visits Switzerland again -> Paths Crossed must NOT misfire a second time
    await mgr.rollback(room.room_code, driver_b, res_b3.node.node_id, start_b)
    res_b4 = await mgr.navigate(room.room_code, driver_b, start_b, "L1")
    assert not any(a.kind == "paths_crossed" for a in res_b4.both_alerts)

    # Upstream fetch error must NOT mutate state or increment moves
    moves_before = team_b.total_moves
    wiki.fail_on_titles.add("Europe")
    europe_link = next(k for k, v in res_b4.article.link_map.items() if v == "Europe")
    with pytest.raises(RoomError, match="Wikipedia"):
        await mgr.navigate(room.room_code, driver_b, res_b4.node.node_id, europe_link)
    assert team_b.total_moves == moves_before
    assert team_b.current_node_id == res_b4.node.node_id

    # Team A clicks Banana -> immediate Winner declared
    banana_link_a = next(k for k, v in res_a1.article.link_map.items() if v == "Banana")
    win_res = await mgr.navigate(room.room_code, driver_a, res_a1.node.node_id, banana_link_a)
    assert win_res.won is True
    assert room.phase == RoomPhase.WINNER_DECLARED
    assert room.winner_team_id == TeamId.A
    assert team_a.finished_at_ms is not None
    assert team_b.finished_at_ms is None

    # Once a team finishes, it may see the opponent's full path; the runner-up still may not
    from wiki_chase.ws_manager import project_room_state

    winner_view = project_room_state(room, room.players[driver_a], mgr)
    runner_view = project_room_state(room, room.players[driver_b], mgr)
    assert any(n["canonical_title"] == "Tennis" for n in winner_view["teams"]["B"]["nodes"])
    assert not any(
        n["canonical_title"] == "Switzerland" and n["depth"] > 0 and n["status"] != "target"
        for n in runner_view["teams"]["A"]["nodes"]
    )
    assert any(
        n["canonical_title"] == "Banana" and n["status"] == "target"
        for n in runner_view["teams"]["A"]["nodes"]
    )

    # Runner-up chooses "Keep Playing" -> FINISHED_CONTINUE
    mgr.runner_up_action(room.room_code, driver_b, "continue")
    assert room.phase == RoomPhase.FINISHED_CONTINUE

    # Team B finishes by clicking Banana -> transitions to REVEAL
    banana_link_b = next(k for k, v in res_b4.article.link_map.items() if v == "Banana")
    finish_b = await mgr.navigate(room.room_code, driver_b, res_b4.node.node_id, banana_link_b)
    assert finish_b.reached_target is True
    assert room.phase == RoomPhase.REVEAL
    assert team_b.finished_at_ms is not None


@pytest.mark.asyncio
async def test_disconnect_host_ends_game_and_non_host_driver_fails_over() -> None:
    mgr = _make_manager()
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    p1 = mgr.join_room(room.room_code, nickname="Host", client_token="t1")
    mgr.join_room(room.room_code, nickname="P2", client_token="t2")
    mgr.join_room(room.room_code, nickname="P3", client_token="t3")
    mgr.join_room(room.room_code, nickname="P4", client_token="t4")
    mgr.assign_teams(room.room_code, p1.player_id)
    mgr.confirm_teams(room.room_code, p1.player_id)

    # Find the team that does NOT contain Host
    other_team_id = TeamId.B if p1.team_id == TeamId.A else TeamId.A
    other_team = room.teams[other_team_id]
    old_driver = other_team.driver_player_id
    assert old_driver is not None
    teammate = next(
        p.player_id
        for p in room.players.values()
        if p.team_id == other_team_id and p.player_id != old_driver
    )

    # Explicit handoff from Driver works; viewer cannot steal or navigate
    with pytest.raises(RoomError, match="driver"):
        mgr.handoff_driver(room.room_code, teammate, teammate)
    with pytest.raises(RoomError, match="driver"):
        await mgr.pick_page(room.room_code, teammate, "Banana")
    mgr.handoff_driver(room.room_code, old_driver, teammate)
    assert other_team.driver_player_id == teammate

    # Disconnecting active non-Host driver automatically transfers back to connected teammate
    ended = mgr.handle_disconnect(room.room_code, teammate)
    assert ended is False
    assert other_team.driver_player_id == old_driver

    # Disconnecting Host immediately ends the game
    ended_host = mgr.handle_disconnect(room.room_code, p1.player_id)
    assert ended_host is True
    assert room.phase == RoomPhase.ENDED


@pytest.mark.asyncio
async def test_solo_mode_end_to_end() -> None:
    mgr = _make_manager()
    room = mgr.create_room(mode=GameMode.SOLO)
    p1 = mgr.join_room(room.room_code, nickname="SoloPlayer", client_token="solo-1")
    assert room.phase == RoomPhase.PAGE_PICK

    await mgr.pick_solo_pages(room.room_code, p1.player_id, "Roger Federer", "Banana")
    assert room.phase == RoomPhase.COUNTDOWN
    await mgr.start_race(room.room_code)
    assert room.phase == RoomPhase.RACING

    team_a = room.teams[TeamId.A]
    start_id = team_a.current_node_id
    assert start_id is not None

    r1 = await mgr.navigate(room.room_code, p1.player_id, start_id, "L1")
    banana_link = next(k for k, v in r1.article.link_map.items() if v == "Banana")
    r2 = await mgr.navigate(room.room_code, p1.player_id, r1.node.node_id, banana_link)
    assert r2.won is True
    assert room.phase == RoomPhase.REVEAL

    # Play Again in Solo returns to PAGE_PICK with clean state
    mgr.play_again(room.room_code, p1.player_id)
    assert room.phase == RoomPhase.PAGE_PICK
    assert room.teams[TeamId.A].nodes == {}
    assert room.teams[TeamId.A].driver_player_id == p1.player_id


@pytest.mark.asyncio
async def test_sole_driver_reconnect_restores_control_and_eviction_and_time_limit() -> None:
    mgr = _make_manager()
    room = mgr.create_room(mode=GameMode.TWO_TEAM, time_limit_seconds=60)
    p1 = mgr.join_room(room.room_code, nickname="Host", client_token="h-tok")
    p2 = mgr.join_room(room.room_code, nickname="Guest", client_token="g-tok")
    mgr.assign_teams(room.room_code, p1.player_id)
    mgr.confirm_teams(room.room_code, p1.player_id)

    guest_team = room.teams[p2.team_id]  # type: ignore[index]
    assert guest_team.driver_player_id == p2.player_id

    # Sole non-host player disconnects -> team driver becomes None
    ended = mgr.handle_disconnect(room.room_code, p2.player_id)
    assert ended is False
    assert guest_team.driver_player_id is None

    # Same player reconnects with client_token -> restored as active Driver!
    rejoined = mgr.join_room(room.room_code, nickname="Guest", client_token="g-tok")
    assert rejoined.player_id == p2.player_id
    assert rejoined.connected is True
    assert guest_team.driver_player_id == p2.player_id

    # Pick pages and start race, then simulate time limit expiry
    await mgr.pick_page(room.room_code, p1.player_id, "Roger Federer")
    await mgr.pick_page(room.room_code, p2.player_id, "Banana")
    await mgr.start_race(room.room_code)
    assert room.phase == RoomPhase.RACING
    room.race_started_monotonic = (room.race_started_monotonic or 0.0) - 65.0
    assert mgr.check_time_limit(room.room_code) is True
    assert room.phase == RoomPhase.REVEAL
    assert room.node_articles == {}

    # Play Again in 2-team resets back to LOBBY
    mgr.play_again(room.room_code, p1.player_id)
    assert room.phase == RoomPhase.LOBBY
    assert p1.team_id is None and p2.team_id is None

    # Empty abandoned rooms are evicted
    empty = mgr.create_room(mode=GameMode.TWO_TEAM)
    empty.last_activity_monotonic -= 300.0
    evicted = mgr.evict_idle_rooms()
    assert empty.room_code in evicted


@pytest.mark.asyncio
async def test_concurrent_navigate_enforces_single_path_and_odd_split() -> None:
    import asyncio

    mgr = _make_manager()
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    p1 = mgr.join_room(room.room_code, nickname="A", client_token="t1")
    mgr.join_room(room.room_code, nickname="B", client_token="t2")
    mgr.join_room(room.room_code, nickname="C", client_token="t3")
    mgr.assign_teams(room.room_code, p1.player_id)
    count_a = sum(1 for p in room.players.values() if p.team_id == TeamId.A)
    count_b = sum(1 for p in room.players.values() if p.team_id == TeamId.B)
    assert abs(count_a - count_b) == 1

    mgr.confirm_teams(room.room_code, p1.player_id)
    da = room.teams[TeamId.A].driver_player_id
    db = room.teams[TeamId.B].driver_player_id
    assert da and db
    await mgr.pick_page(room.room_code, da, "Roger Federer")
    await mgr.pick_page(room.room_code, db, "Banana")
    room.start_title = "Roger Federer"
    room.target_title = "Banana"
    await mgr.start_race(room.room_code)

    start_a = room.teams[TeamId.A].current_node_id
    assert start_a is not None
    results = await asyncio.gather(
        mgr.navigate(room.room_code, da, start_a, "L1"),
        mgr.navigate(room.room_code, da, start_a, "L2"),
        return_exceptions=True,
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, RoomError)]
    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code == "STALE_NODE"
    assert room.teams[TeamId.A].total_moves == 1
