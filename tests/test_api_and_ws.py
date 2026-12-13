"""Integration tests for FastAPI HTTP endpoints and 2-team / Solo WebSocket flows."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from tests.fakes import FakeWikiClient
from wiki_chase.config import Settings
from wiki_chase.main import create_app


def _drain_until(ws: Any, predicate: Any, max_messages: int = 30) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for _ in range(max_messages):
        msg = ws.receive_json()
        collected.append(msg)
        if predicate(msg):
            return collected
    raise AssertionError(f"Expected WebSocket message not received. Got: {collected}")


def _make_client() -> TestClient:
    settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
    app = create_app(settings=settings, wiki_client=FakeWikiClient())
    return TestClient(app)


def test_http_health_create_room_search_and_random() -> None:
    with _make_client() as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        home = client.get("/")
        assert home.status_code == 200
        assert "CC BY-SA 4.0" in home.text
        assert "https://creativecommons.org/licenses/by-sa/4.0/" in home.text

        created = client.post("/api/rooms", json={"mode": "two_team"})
        assert created.status_code == 201
        data = created.json()
        assert len(data["room_code"]) == 6
        assert data["join_url"] == f"/room/{data['room_code']}"

        room_page = client.get(data["join_url"])
        assert room_page.status_code == 200
        assert "CC BY-SA 4.0" in room_page.text

        search = client.get("/api/wiki/search", params={"q": "ban"})
        assert search.status_code == 200
        assert any(r["title"] == "Banana" for r in search.json()["results"])

        rand = client.get("/api/wiki/random")
        assert rand.status_code == 200
        assert "title" in rand.json()


def test_two_team_websocket_race_obfuscation_and_reveal() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]

        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws2,
        ):
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "tab-1"})
            _drain_until(ws1, lambda m: m["type"] == "room_state")

            ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "tab-2"})
            s1 = _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)
            _drain_until(ws2, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)
            assert len(s1[-1]["players"]) == 2

            # Host assigns & confirms teams
            ws1.send_json({"type": "host_assign_teams"})
            _drain_until(
                ws1, lambda m: m["type"] == "room_state" and m["phase"] == "TEAM_ASSIGNMENT"
            )
            _drain_until(
                ws2, lambda m: m["type"] == "room_state" and m["phase"] == "TEAM_ASSIGNMENT"
            )

            ws1.send_json({"type": "host_confirm_teams"})
            state1 = _drain_until(
                ws1, lambda m: m["type"] == "room_state" and m["phase"] == "PAGE_PICK"
            )[-1]
            state2 = _drain_until(
                ws2, lambda m: m["type"] == "room_state" and m["phase"] == "PAGE_PICK"
            )[-1]
            assert state1["self"]["team_id"] != state2["self"]["team_id"]

            # Secret picks: neither sees the other's pick title
            ws1.send_json({"type": "pick_page", "title": "Roger Federer"})
            p2_msgs = _drain_until(
                ws2,
                lambda m: (
                    m["type"] == "room_state"
                    and m["teams"][state1["self"]["team_id"]]["has_picked"] is True
                ),
            )
            serialized_for_p2 = json.dumps(p2_msgs[-1])
            assert "Roger Federer" not in serialized_for_p2

            ws2.send_json({"type": "pick_page", "title": "Banana"})

            # Countdown is 0s so race starts automatically and delivers own + opponent articles
            race_msgs_1 = _drain_until(ws1, lambda m: m["type"] == "opponent_article")
            race_msgs_2 = _drain_until(ws2, lambda m: m["type"] == "opponent_article")

            own1 = next(m for m in race_msgs_1 if m["type"] == "own_article")
            own2 = next(m for m in race_msgs_2 if m["type"] == "own_article")
            assert own1["canonical_title"] == own2["canonical_title"]

            # Player 1 navigates via first link (L1) on their current article
            ws1.send_json(
                {
                    "type": "navigate",
                    "expected_node_id": own1["node_id"],
                    "link_id": "L1",
                }
            )
            p1_after = _drain_until(ws1, lambda m: m["type"] == "own_article")
            p2_after = _drain_until(
                ws2, lambda m: m["type"] == "drama_alert" and m["kind"] == "move"
            )

            new_own1 = p1_after[-1]
            moved_title = new_own1["canonical_title"]

            # Verify zero leakage of opponent's new article title over the wire to Player 2
            opp_wire = json.dumps(p2_after)
            assert moved_title.lower() not in opp_wire.lower()
            assert any(m["type"] == "opponent_article" for m in p2_after)
            assert any(
                m["type"] == "opponent_click_flash" and m["link_id"] == "L1" for m in p2_after
            )
            assert any(m["type"] == "drama_alert" and m["kind"] == "move" for m in p2_after)


def test_host_disconnect_ends_room_for_remaining_players() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]

        with client.websocket_connect(f"/ws/{code}") as ws2:
            with client.websocket_connect(f"/ws/{code}") as ws1:
                ws1.send_json({"type": "join", "nickname": "Host", "client_token": "host-tok"})
                _drain_until(ws1, lambda m: m["type"] == "room_state")

                ws2.send_json({"type": "join", "nickname": "Guest", "client_token": "guest-tok"})
                _drain_until(ws2, lambda m: m["type"] == "room_state")
                _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)
            # ws1 (Host) closed -> ws2 must receive room_ended
            ended_msgs = _drain_until(ws2, lambda m: m["type"] == "room_ended")
            assert "Host disconnected" in ended_msgs[-1]["reason"]


def test_ws_solo_rollback_reveal_play_again_and_reconnect() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "solo"}).json()["room_code"]
        with client.websocket_connect(f"/ws/{code}") as ws:
            ws.send_json({"type": "join", "nickname": "Solo", "client_token": "solo-tok"})
            s0 = _drain_until(ws, lambda m: m["type"] == "room_state")[-1]
            assert s0["phase"] == "PAGE_PICK"

            # Same article rejected
            ws.send_json({"type": "pick_page", "start_title": "Banana", "target_title": "Banana"})
            err = _drain_until(ws, lambda m: m["type"] == "error")[-1]
            assert err["code"] == "SAME_ARTICLE"

            ws.send_json(
                {
                    "type": "pick_page",
                    "start_title": "Roger Federer",
                    "target_title": "Banana",
                }
            )
            own0 = _drain_until(ws, lambda m: m["type"] == "own_article")[-1]
            assert own0["source_url"] == "https://en.wikipedia.org/wiki/Roger_Federer"

            # Move to Switzerland then roll back to Start, then win via Switzerland -> Banana
            ws.send_json({"type": "navigate", "expected_node_id": own0["node_id"], "link_id": "L1"})
            own1 = _drain_until(ws, lambda m: m["type"] == "own_article")[-1]
            ws.send_json(
                {
                    "type": "rollback",
                    "expected_node_id": own1["node_id"],
                    "target_ancestor_id": None,
                }
            )
            own_back = _drain_until(ws, lambda m: m["type"] == "own_article")[-1]
            assert own_back["canonical_title"] == "Roger Federer"

            ws.send_json(
                {"type": "navigate", "expected_node_id": own_back["node_id"], "link_id": "L1"}
            )
            own_switz = _drain_until(ws, lambda m: m["type"] == "own_article")[-1]
            # Switzerland links: Europe (L1), Alps (L2), Banana (L3)
            ws.send_json(
                {"type": "navigate", "expected_node_id": own_switz["node_id"], "link_id": "L3"}
            )
            reveal = _drain_until(
                ws, lambda m: m["type"] == "room_state" and m["phase"] == "REVEAL"
            )[-1]
            assert reveal["winner_team_id"] == "A"
            assert any(a["key"] == "winner" for a in reveal["awards"])
            assert any(a["key"] == "most_detours" for a in reveal["awards"])
            assert all(n["source_url"] for n in reveal["teams"]["A"]["nodes"])

            ws.send_json({"type": "host_play_again"})
            reset = _drain_until(
                ws, lambda m: m["type"] == "room_state" and m["phase"] == "PAGE_PICK"
            )[-1]
            assert reset["teams"]["A"]["nodes"] == []


def test_ws_non_host_reconnect_scroll_sync_and_malformed_json() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with client.websocket_connect(f"/ws/{code}") as ws1:
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "tok-a"})
            _drain_until(ws1, lambda m: m["type"] == "room_state")

            with client.websocket_connect(f"/ws/{code}") as ws2:
                ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "tok-b"})
                _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)
                _drain_until(ws2, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)

                # Malformed JSON returns structured error without dropping socket
                ws2.send_text("{not-valid-json")
                bad = _drain_until(ws2, lambda m: m["type"] == "error")[-1]
                assert bad["code"] == "INVALID_MESSAGE"

                ws1.send_json({"type": "host_assign_teams"})
                _drain_until(ws1, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
                _drain_until(ws2, lambda m: m["phase"] == "TEAM_ASSIGNMENT")

                ws1.send_json({"type": "host_confirm_teams"})
                _drain_until(ws1, lambda m: m["phase"] == "PAGE_PICK")
                _drain_until(ws2, lambda m: m["phase"] == "PAGE_PICK")

                ws1.send_json({"type": "pick_page", "title": "Roger Federer"})
                _drain_until(ws1, lambda m: m["type"] == "room_state")
                _drain_until(ws2, lambda m: m["type"] == "room_state")
                ws2.send_json({"type": "pick_page", "title": "Banana"})
                _drain_until(ws1, lambda m: m["type"] == "opponent_article")
                _drain_until(ws2, lambda m: m["type"] == "opponent_article")

                # Scroll sync clamps out-of-range values
                ws1.send_json({"type": "scroll_sync", "scroll_ratio": 2.5})
                scroll = _drain_until(ws2, lambda m: m["type"] == "opponent_scroll")[-1]
                assert scroll["scroll_ratio"] == 1.0

            # Bob disconnected; reconnects mid-race and gets restored as Driver + resynced articles
            _drain_until(ws1, lambda m: m["type"] == "room_state")
            with client.websocket_connect(f"/ws/{code}") as ws2_rejoin:
                ws2_rejoin.send_json({"type": "join", "nickname": "Bob", "client_token": "tok-b"})
                msgs = _drain_until(ws2_rejoin, lambda m: m["type"] == "opponent_article")
                rejoined_state = next(m for m in msgs if m["type"] == "room_state")
                assert rejoined_state["self"]["is_driver"] is True
                assert any(m["type"] == "own_article" for m in msgs)
