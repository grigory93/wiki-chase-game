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
async def test_lobby_team_split_late_join_and_reshuffle() -> None:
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

    # Late join during TEAM_ASSIGNMENT assigns newcomer to a team (random on 2v2 tie)
    eve = mgr.join_room(room.room_code, nickname="Eve", client_token="tok-6")
    assert eve.team_id in {TeamId.A, TeamId.B}
    # A 6th player joins the smaller team (2 vs 3 -> balances back to 3 vs 3)
    frank = mgr.join_room(room.room_code, nickname="Frank", client_token="tok-7")
    assert frank.team_id is not None
    assert frank.team_id != eve.team_id

    # Reshuffle includes late joiners and keeps balanced 3v3 split
    mgr.reshuffle_teams(room.room_code, p1.player_id)
    assert room.phase == RoomPhase.TEAM_ASSIGNMENT
    assert len([p for p in room.players.values() if p.team_id == TeamId.A]) == 3
    assert len([p for p in room.players.values() if p.team_id == TeamId.B]) == 3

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


@pytest.mark.asyncio
async def test_late_join_balancing_driver_promotion_and_all_active_phases() -> None:
    mgr = _make_manager()
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    p1 = mgr.join_room(room.room_code, nickname="Alice", client_token="t1")
    mgr.join_room(room.room_code, nickname="Bob", client_token="t2")
    mgr.join_room(room.room_code, nickname="Cara", client_token="t3")
    mgr.assign_teams(room.room_code, p1.player_id)
    mgr.confirm_teams(room.room_code, p1.player_id)

    # Identify which team currently has 2 vs 1 connected players
    count_a = sum(1 for p in room.players.values() if p.team_id == TeamId.A and p.connected)
    count_b = sum(1 for p in room.players.values() if p.team_id == TeamId.B and p.connected)
    smaller = TeamId.A if count_a < count_b else TeamId.B

    # PAGE_PICK late joiner must land on smaller team as Viewer (not stealing Driver)
    orig_driver = room.teams[smaller].driver_player_id
    p4, is_late_4 = mgr.join_room_with_meta(room.room_code, nickname="Dan", client_token="t4")
    assert is_late_4 is True
    assert p4.team_id == smaller
    assert room.teams[smaller].driver_player_id == orig_driver

    # If a team loses all connected members, late joiner fills it AND becomes Driver
    other_team = TeamId.B if p1.team_id == TeamId.A else TeamId.A
    for member in list(room.players.values()):
        if member.team_id == other_team:
            mgr.handle_disconnect(room.room_code, member.player_id)
    assert room.teams[other_team].driver_player_id is None

    p5, is_late_5 = mgr.join_room_with_meta(room.room_code, nickname="Eve", client_token="t5")
    assert is_late_5 is True
    assert p5.team_id == other_team
    assert room.teams[other_team].driver_player_id == p5.player_id

    # Reconnect Bob/Cara, then verify late joins across all remaining active phases
    mgr.join_room(room.room_code, nickname="Bob", client_token="t2")
    mgr.join_room(room.room_code, nickname="Cara", client_token="t3")

    da = room.teams[TeamId.A].driver_player_id
    db = room.teams[TeamId.B].driver_player_id
    assert da and db
    await mgr.pick_page(room.room_code, da, "Roger Federer")
    await mgr.pick_page(room.room_code, db, "Banana")
    assert room.phase == RoomPhase.COUNTDOWN

    p6 = mgr.join_room(room.room_code, nickname="Fay", client_token="t6")
    assert p6.team_id in {TeamId.A, TeamId.B}

    room.start_title = "Roger Federer"
    room.target_title = "Banana"
    await mgr.start_race(room.room_code)
    assert room.phase == RoomPhase.RACING

    p7 = mgr.join_room(room.room_code, nickname="Gus", client_token="t7")
    assert p7.team_id in {TeamId.A, TeamId.B}

    # Team A wins -> WINNER_DECLARED
    start_a = room.teams[TeamId.A].current_node_id
    assert start_a
    res1 = await mgr.navigate(room.room_code, da, start_a, "L1")
    banana_link = next(k for k, v in res1.article.link_map.items() if v == "Banana")
    await mgr.navigate(room.room_code, da, res1.node.node_id, banana_link)
    assert room.phase == RoomPhase.WINNER_DECLARED

    p8 = mgr.join_room(room.room_code, nickname="Hana", client_token="t8")
    assert p8.team_id in {TeamId.A, TeamId.B}

    # Runner-up continues -> FINISHED_CONTINUE
    mgr.runner_up_action(room.room_code, db, "continue")
    assert room.phase == RoomPhase.FINISHED_CONTINUE
    p9 = mgr.join_room(room.room_code, nickname="Ian", client_token="t9")
    assert p9.team_id in {TeamId.A, TeamId.B}

    # Reveal phase still allows late joins so newcomer can watch results & join Play Again
    mgr.runner_up_action(room.room_code, db, "reveal")
    assert room.phase == RoomPhase.REVEAL
    p10 = mgr.join_room(room.room_code, nickname="Jules", client_token="t10")
    assert p10.team_id in {TeamId.A, TeamId.B}

    # Play Again keeps late joiners and returns cleanly to LOBBY
    mgr.play_again(room.room_code, p1.player_id)
    assert room.phase == RoomPhase.LOBBY
    assert p10.player_id in room.players
    assert p10.team_id is None

    # ENDED room still rejects newcomers
    mgr.handle_disconnect(room.room_code, p1.player_id)
    assert room.phase == RoomPhase.ENDED
    with pytest.raises(RoomError) as exc_info:
        mgr.join_room(room.room_code, nickname="LateEnded", client_token="t-end")
    assert exc_info.value.code == "ROOM_ENDED"


def test_late_join_equal_teams_breaks_tie_randomly_and_solo_remains_blocked() -> None:
    mgr = _make_manager()

    # Solo room remains strictly 1 player
    solo = mgr.create_room(mode=GameMode.SOLO)
    mgr.join_room(solo.room_code, nickname="SoloOne", client_token="solo-1")
    assert solo.phase == RoomPhase.PAGE_PICK
    with pytest.raises(RoomError) as exc_info:
        mgr.join_room(solo.room_code, nickname="SoloTwo", client_token="solo-2")
    assert exc_info.value.code == "ROOM_FULL"

    # Across 40 equal-size (1v1) trials, CSPRNG tie-break selects both Team A and Team B
    assigned: set[TeamId] = set()
    for i in range(40):
        room = mgr.create_room(mode=GameMode.TWO_TEAM)
        host = mgr.join_room(room.room_code, nickname="H", client_token=f"h-{i}")
        mgr.join_room(room.room_code, nickname="G", client_token=f"g-{i}")
        mgr.assign_teams(room.room_code, host.player_id)
        mgr.confirm_teams(room.room_code, host.player_id)
        late = mgr.join_room(room.room_code, nickname="Late", client_token=f"l-{i}")
        assert late.team_id is not None
        assigned.add(late.team_id)
        if len(assigned) == 2:
            break
    assert assigned == {TeamId.A, TeamId.B}


def test_team_meeting_url_and_notes_validation_permissions_and_persistence() -> None:
    mgr = _make_manager()
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    host = mgr.join_room(room.room_code, nickname="Host", client_token="h-1")
    guest = mgr.join_room(room.room_code, nickname="Guest", client_token="g-1")
    mgr.assign_teams(room.room_code, host.player_id)

    # Non-host rejected
    with pytest.raises(RoomError) as exc:
        mgr.rename_teams(
            room.room_code,
            guest.player_id,
            team_a_meeting_url="https://meet.google.com/abc-defg-hij",
        )
    assert exc.value.code == "NOT_HOST"

    # Dangerous / malformed URLs rejected
    for bad_url in (
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://example.com/room",
        "meet.google.com/no-scheme",
        "https://meet.google.com/has space",
        "https://user@",
        "https://:8080",
        "https://example.com:notaport",
        "https://meet.google.com\\evil",
        "https://meet.google.com/bad\x7fchar",
        "https://example.com/" + ("a" * 500),
    ):
        with pytest.raises(RoomError) as url_exc:
            mgr.rename_teams(room.room_code, host.player_id, team_a_meeting_url=bad_url)
        assert url_exc.value.code == "INVALID_TEAM_LINK"

    # Atomic validation: invalid Team B link must NOT partially apply Team A edits
    with pytest.raises(RoomError) as atomic_exc:
        mgr.rename_teams(
            room.room_code,
            host.player_id,
            team_a_name="Should Not Stick",
            team_a_meeting_url="https://meet.google.com/valid-a",
            team_b_meeting_url="https://example.com:badport",
        )
    assert atomic_exc.value.code == "INVALID_TEAM_LINK"
    assert room.teams[TeamId.A].name == "Team A"
    assert room.teams[TeamId.A].meeting_url is None

    # Oversized notes rejected
    with pytest.raises(RoomError) as note_exc:
        mgr.rename_teams(room.room_code, host.player_id, team_a_notes="N" * 201)
    assert note_exc.value.code == "INVALID_TEAM_NOTES"

    # Valid https/http links & notes saved; blank clears back to None
    mgr.rename_teams(
        room.room_code,
        host.player_id,
        team_a_name="Blue Hawks",
        team_a_meeting_url="  https://meet.google.com/aaa-bbbb-ccc  ",
        team_a_notes="  Breakout room 1\r\nStay on geography links!  ",
        team_b_meeting_url="http://localhost:9000/call",
        team_b_notes="   ",
    )
    assert room.teams[TeamId.A].meeting_url == "https://meet.google.com/aaa-bbbb-ccc"
    assert room.teams[TeamId.A].notes == "Breakout room 1\nStay on geography links!"
    assert room.teams[TeamId.B].meeting_url == "http://localhost:9000/call"
    assert room.teams[TeamId.B].notes is None

    # Confirm teams can update and clear values too
    mgr.confirm_teams(
        room.room_code,
        host.player_id,
        team_b_meeting_url="",
        team_b_notes="Team B huddle on Slack",
    )
    assert room.phase == RoomPhase.PAGE_PICK
    assert room.teams[TeamId.B].meeting_url is None
    assert room.teams[TeamId.B].notes == "Team B huddle on Slack"

    # Cannot edit once past TEAM_ASSIGNMENT
    with pytest.raises(RoomError) as phase_exc:
        mgr.rename_teams(room.room_code, host.player_id, team_a_notes="Late edit")
    assert phase_exc.value.code == "INVALID_PHASE"

    # Persists across play_again (editable on next TEAM_ASSIGNMENT)
    room.phase = RoomPhase.REVEAL
    mgr.play_again(room.room_code, host.player_id)
    assert room.teams[TeamId.A].meeting_url == "https://meet.google.com/aaa-bbbb-ccc"
    assert room.teams[TeamId.B].notes == "Team B huddle on Slack"


@pytest.mark.asyncio
async def test_team_pace_telemetry_and_per_team_redirect_link_states() -> None:
    from wiki_chase.ws_manager import _own_article_payload, project_room_state

    wiki = FakeWikiClient(
        pages={
            "Banana": ["Switzerland", "Fruit", "Tropical"],
            "Switzerland": ["Helvetia", "Alps", "Bananas", "Europe"],
            "Alps": ["Helvetia", "DeadBranch"],
            "DeadBranch": ["Alps"],
            "Fruit": ["Banana"],
            "Tropical": ["Banana"],
            "Europe": ["TargetGoal"],
            "TargetGoal": ["Europe"],
        },
        redirects={"Bananas": "Banana", "Helvetia": "Switzerland"},
    )
    mgr = RoomManager(
        Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1),
        wiki,
    )
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    p1 = mgr.join_room(room.room_code, "Alice", "tok-p1")
    mgr.join_room(room.room_code, "Bob", "tok-p2")
    mgr.assign_teams(room.room_code, p1.player_id)
    mgr.confirm_teams(room.room_code, p1.player_id)

    # Pick Start via a pasted Wikipedia redirect URL ("Bananas" -> "Banana") in Solo first
    solo = mgr.create_room(mode=GameMode.SOLO)
    sp = mgr.join_room(solo.room_code, "Soloist", "tok-solo")
    await mgr.pick_solo_pages(
        solo.room_code,
        sp.player_id,
        "https://en.wikipedia.org/wiki/Bananas",
        "TargetGoal",
    )
    await mgr.start_race(solo.room_code)
    solo_team = solo.teams[TeamId.A]
    assert solo_team.last_move_at_ms is None
    assert solo_team.avg_move_ms is None

    # Move Banana -> Switzerland (L1)
    assert solo.race_started_monotonic is not None
    solo.race_started_monotonic -= 4.0
    nav1 = await mgr.navigate(solo.room_code, sp.player_id, "A_n0", "L1")
    assert solo_team.total_moves == 1
    assert solo_team.last_move_at_ms is not None and solo_team.last_move_at_ms >= 3900
    assert solo_team.avg_move_ms == solo_team.last_move_at_ms

    # On Switzerland, L3 points to "Bananas" (redirect alias of Start "Banana") -> visited!
    switz_payload = _own_article_payload(solo, TeamId.A, nav1.article)
    assert switz_payload["link_states"].get("L3") == "visited"

    # Move Switzerland -> Alps (L2), then Alps -> Helvetia (L1 -> Switzerland, creating A_n3),
    # then roll back 1 step to Alps: A_n3 is DEAD_END direct child with clicked_link_id="L1",
    # BUT Switzerland (A_n1) is still an active ANCESTOR -> L1 MUST stay "visited", not "dead_end"!
    solo.race_started_monotonic -= 5.0
    nav2 = await mgr.navigate(solo.room_code, sp.player_id, nav1.node.node_id, "L2")
    solo.race_started_monotonic -= 3.0
    nav3 = await mgr.navigate(solo.room_code, sp.player_id, nav2.node.node_id, "L1")
    assert solo_team.total_moves == 3
    assert solo_team.last_move_at_ms is not None
    assert solo_team.avg_move_ms == round(solo_team.last_move_at_ms / 3)

    # Rollback increments total_moves & updates last_move_at_ms / avg_move_ms
    prev_move_ms = solo_team.last_move_at_ms
    solo.race_started_monotonic -= 3.0
    rb1 = await mgr.rollback(solo.room_code, sp.player_id, nav3.node.node_id, None)
    assert solo_team.total_moves == 4
    assert solo_team.last_move_at_ms is not None and solo_team.last_move_at_ms > prev_move_ms
    assert solo_team.avg_move_ms == round(solo_team.last_move_at_ms / 4)

    # Also try DeadBranch (L2 on Alps) and roll back so L2 becomes "dead_end"
    nav4 = await mgr.navigate(solo.room_code, sp.player_id, rb1.node.node_id, "L2")
    rb2 = await mgr.rollback(solo.room_code, sp.player_id, nav4.node.node_id, None)
    alps_payload = _own_article_payload(solo, TeamId.A, rb2.article)
    assert alps_payload["link_states"]["L1"] == "visited"
    assert alps_payload["link_states"]["L2"] == "dead_end"

    # Finish solo match (Switzerland -> Europe L4 -> TargetGoal L1) and verify play_again resets
    rb_to_switz = await mgr.rollback(
        solo.room_code, sp.player_id, rb2.node.node_id, nav1.node.node_id
    )
    nav_eur = await mgr.navigate(solo.room_code, sp.player_id, rb_to_switz.node.node_id, "L4")
    await mgr.navigate(solo.room_code, sp.player_id, nav_eur.node.node_id, "L1")
    assert solo.phase == RoomPhase.REVEAL
    mgr.play_again(solo.room_code, sp.player_id)
    assert solo_team.last_move_at_ms is None
    assert solo_team.avg_move_ms is None
    assert solo_team.resolved_redirects == {}
    assert solo_team.suggestions == []

    # Verify per-team isolation in 2-Team mode: Team B traversing Helvetia -> Switzerland
    # must NOT reveal Helvetia as visited to Team A (even if Team A visited Switzerland)
    drv_a = next(p for p in room.players.values() if p.team_id == TeamId.A)
    drv_b = next(p for p in room.players.values() if p.team_id == TeamId.B)
    # Force deterministic route Start=Banana, Target=TargetGoal
    await mgr._prepare_countdown(room, "Banana", "TargetGoal")
    await mgr.start_race(room.room_code)
    # Both teams hop Banana -> Switzerland (L1)
    a_switz = await mgr.navigate(room.room_code, drv_a.player_id, "A_n0", "L1")
    b_switz = await mgr.navigate(room.room_code, drv_b.player_id, "B_n0", "L1")
    # Both teams hop Switzerland -> Alps (L2)
    a_alps = await mgr.navigate(room.room_code, drv_a.player_id, a_switz.node.node_id, "L2")
    b_alps = await mgr.navigate(room.room_code, drv_b.player_id, b_switz.node.node_id, "L2")
    # ONLY Team B clicks L1 ("Helvetia" -> "Switzerland")
    await mgr.navigate(room.room_code, drv_b.player_id, b_alps.node.node_id, "L1")

    a_alps_payload = _own_article_payload(room, TeamId.A, a_alps.article)
    assert "L1" not in a_alps_payload["link_states"]

    projected = project_room_state(room, p1, mgr)
    assert projected["teams"]["A"]["last_move_at_ms"] is not None
    assert projected["teams"]["A"]["avg_move_ms"] is not None


@pytest.mark.asyncio
async def test_suggest_link_duplicate_anchors_fifo_cap_and_benign_races() -> None:
    extra_links = " ".join(f"<a href='/wiki/Dest_{i}'>Dest {i}</a>" for i in range(1, 10))
    custom_html = {
        "Hub": (
            "<div class='mw-parser-output'>"
            "<table class='infobox'><tr><td>"
            "<a href='/wiki/Switzerland'>Swiss Box</a></td></tr></table>"
            "<p><a href='/wiki/Switzerland'>Swiss 1</a> and "
            "<a href='/wiki/Switzerland'>Swiss 2</a>. "
            f"{extra_links}</p>"
            "</div>"
        ),
        "Switzerland": "<div class='mw-parser-output'><p><a href='/wiki/Goal'>Goal</a></p></div>",
        "Goal": "<div class='mw-parser-output'><p><a href='/wiki/Hub'>Hub</a></p></div>",
    }
    for i in range(1, 10):
        custom_html[f"Dest {i}"] = (
            "<div class='mw-parser-output'><p><a href='/wiki/Hub'>Hub</a></p></div>"
        )

    wiki = FakeWikiClient(pages={}, custom_html=custom_html)
    mgr = RoomManager(
        Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1),
        wiki,
    )
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    p1 = mgr.join_room(room.room_code, "Alice", "t1")
    mgr.join_room(room.room_code, "Bob", "t2")
    mgr.join_room(room.room_code, "Cara", "t3")
    mgr.assign_teams(room.room_code, p1.player_id)
    mgr.confirm_teams(room.room_code, p1.player_id)
    await mgr._prepare_countdown(room, "Hub", "Goal")
    await mgr.start_race(room.room_code)

    duo_tid = (
        TeamId.A
        if sum(1 for p in room.players.values() if p.team_id == TeamId.A) == 2
        else TeamId.B
    )
    duo_team = room.teams[duo_tid]
    duo_driver = next(p for p in room.players.values() if p.player_id == duo_team.driver_player_id)
    duo_viewer = next(
        p
        for p in room.players.values()
        if p.team_id == duo_tid and p.player_id != duo_driver.player_id
    )
    node0 = f"{duo_tid.value}_n0"

    # Add 2nd Viewer on duo_team to test re-suggestion deduplication, suggested_by, & FIFO refresh
    p4 = mgr.join_room(room.room_code, "Dana", "t4")
    p4.team_id = duo_tid

    # Driver suggest_link is a benign None no-op (Viewer-only invariant)
    assert mgr.suggest_link(room.room_code, duo_driver.player_id, node0, "L2") is None

    # L1 is Quick Facts "Swiss Box", L2 is Overview "Swiss 1", L3 is 2nd duplicate "Swiss 2"
    sug = mgr.suggest_link(room.room_code, duo_viewer.player_id, node0, "L3")
    assert sug is not None
    assert sug.section_id == "sec-overview"
    assert sug.nav_link_id == "L2"
    assert sug.clicked_link_id == "L3"
    assert sug.label == "Swiss 2"
    assert sug.prose_link_ids == ["L2", "L3"]
    assert sug.suggested_by == duo_viewer.nickname

    # Cross-section same-destination suggestion (L1 in sec-infobox) coexists without clobbering L2
    sug_box = mgr.suggest_link(room.room_code, duo_viewer.player_id, node0, "L1")
    assert sug_box is not None and sug_box.nav_link_id == "L1"
    assert [s.nav_link_id for s in duo_team.suggestions] == ["L2", "L1"]

    # Re-suggesting L2 from 2nd Viewer deduplicates, updates suggested_by, and refreshes FIFO tail
    resug = mgr.suggest_link(room.room_code, p4.player_id, node0, "L2")
    assert resug is not None
    assert resug.suggested_by == "Dana"
    assert resug.label == "Swiss 1"
    assert [s.nav_link_id for s in duo_team.suggestions] == ["L1", "L2"]

    # Forged link_id on active node raises INVALID_LINK
    with pytest.raises(RoomError) as forged_exc:
        mgr.suggest_link(room.room_code, duo_viewer.player_id, node0, "FORGED_99")
    assert forged_exc.value.code == "INVALID_LINK"

    # Stale expected_node_id is a benign None no-op (zero error)
    assert mgr.suggest_link(room.room_code, duo_viewer.player_id, "STALE_NODE", "L2") is None

    # Adding 7 more distinct suggestions evicts oldest L1 while refreshed L2 survives at index 0!
    for lid in ("L4", "L5", "L6", "L7", "L8", "L9", "L10"):
        assert mgr.suggest_link(room.room_code, duo_viewer.player_id, node0, lid) is not None
    assert len(duo_team.suggestions) == 8
    assert [s.nav_link_id for s in duo_team.suggestions] == [
        "L2",
        "L4",
        "L5",
        "L6",
        "L7",
        "L8",
        "L9",
        "L10",
    ]

    # Navigating clears active node suggestions; rolling back also clears suggestions on hop-1 node
    nav = await mgr.navigate(room.room_code, duo_driver.player_id, node0, "L2")
    assert duo_team.suggestions == []
    assert (
        mgr.suggest_link(room.room_code, duo_viewer.player_id, nav.node.node_id, "L1") is not None
    )
    assert len(duo_team.suggestions) == 1
    rb = await mgr.rollback(room.room_code, duo_driver.player_id, nav.node.node_id, None)
    assert duo_team.suggestions == []

    nav_again = await mgr.navigate(room.room_code, duo_driver.player_id, rb.node.node_id, "L2")
    await mgr.navigate(room.room_code, duo_driver.player_id, nav_again.node.node_id, "L1")
    assert room.phase == RoomPhase.WINNER_DECLARED
    assert (
        mgr.suggest_link(room.room_code, duo_viewer.player_id, duo_team.current_node_id or "", "L1")
        is None
    )
