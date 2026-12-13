"""Regression tests for the final pre-merge review findings (feat/core-game-v1)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.fakes import FakeWikiClient
from wiki_chase.config import Settings
from wiki_chase.main import create_app
from wiki_chase.models import GameMode, RoomPhase
from wiki_chase.room_manager import RoomError, RoomManager
from wiki_chase.ws_manager import RoomConnectionManager


def _settings() -> Settings:
    return Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)


class _YieldingSocket:
    """Fake WebSocket whose send yields to the loop, like a real socket under backpressure."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        await asyncio.sleep(0)
        self.sent.append(payload)


@pytest.mark.asyncio
async def test_reveal_broadcast_from_room_task_does_not_cancel_itself() -> None:
    mgr = RoomManager(settings=_settings(), wiki_client=FakeWikiClient())
    ws_mgr = RoomConnectionManager(room_manager=mgr)
    room = mgr.create_room(mode=GameMode.SOLO)
    player = mgr.join_room(room.room_code, nickname="Solo", client_token="tok")
    sock = _YieldingSocket()
    await ws_mgr.register(room.room_code, player.player_id, sock)  # type: ignore[arg-type]
    room.phase = RoomPhase.REVEAL

    # Same shape as the time-limit watcher: a room task broadcasting the REVEAL state.
    task = asyncio.create_task(ws_mgr.broadcast_room_state(room))
    ws_mgr._tasks.setdefault(room.room_code, []).append(task)
    await asyncio.wait_for(task, timeout=2)

    assert not task.cancelled()
    assert [m["phase"] for m in sock.sent] == ["REVEAL"]


def test_unexpected_handler_error_keeps_socket_and_room_alive() -> None:
    app = create_app(settings=_settings(), wiki_client=FakeWikiClient())
    with TestClient(app) as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with client.websocket_connect(f"/ws/{code}") as ws:
            ws.send_json({"type": "join", "nickname": "Host", "client_token": "host-tok"})
            assert ws.receive_json()["type"] == "room_state"

            # A 400-digit integer passes isinstance(int) but float() raises OverflowError.
            ws.send_text('{"type": "scroll_sync", "scroll_ratio": ' + "9" * 400 + "}")

            # Socket and room must still be alive: host action yields a normal domain error.
            ws.send_json({"type": "host_assign_teams"})
            reply = ws.receive_json()
            assert reply["type"] == "error"
            assert reply["code"] == "NOT_ENOUGH_PLAYERS"


def test_superseded_duplicate_tab_socket_is_closed_with_no_reconnect_code() -> None:
    app = create_app(settings=_settings(), wiki_client=FakeWikiClient())
    with TestClient(app) as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with client.websocket_connect(f"/ws/{code}") as ws1:
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "dup-tok"})
            ws1.receive_json()
            with client.websocket_connect(f"/ws/{code}") as ws2:
                # Duplicated browser tab: same sessionStorage token.
                ws2.send_json({"type": "join", "nickname": "Alice", "client_token": "dup-tok"})
                assert ws2.receive_json()["type"] == "room_state"
                with pytest.raises(WebSocketDisconnect) as closed:
                    ws1.receive_json()
                assert closed.value.code == 4001


@pytest.mark.asyncio
async def test_upstream_outage_is_retryable_not_ineligible() -> None:
    wiki = FakeWikiClient(disambiguations={"Apple"})
    mgr = RoomManager(settings=_settings(), wiki_client=wiki)
    room = mgr.create_room(mode=GameMode.TWO_TEAM)
    host = mgr.join_room(room.room_code, nickname="A", client_token="t1")
    mgr.join_room(room.room_code, nickname="B", client_token="t2")
    mgr.assign_teams(room.room_code, host.player_id)
    mgr.confirm_teams(room.room_code, host.player_id)
    driver = room.teams[host.team_id].driver_player_id  # type: ignore[index]
    assert driver is not None

    wiki.fail_on_titles.add("Banana")
    with pytest.raises(RoomError) as outage:
        await mgr.pick_page(room.room_code, driver, "Banana")
    assert outage.value.code == "WIKI_FETCH_FAILED"

    with pytest.raises(RoomError) as ineligible:
        await mgr.pick_page(room.room_code, driver, "Apple")
    assert ineligible.value.code == "INELIGIBLE_ARTICLE"


def test_solo_pick_with_single_title_gets_clear_error() -> None:
    app = create_app(settings=_settings(), wiki_client=FakeWikiClient())
    with TestClient(app) as client:
        code = client.post("/api/rooms", json={"mode": "solo"}).json()["room_code"]
        with client.websocket_connect(f"/ws/{code}") as ws:
            ws.send_json({"type": "join", "nickname": "Solo", "client_token": "s-tok"})
            ws.receive_json()
            ws.send_json({"type": "pick_page", "title": "Banana"})
            reply = ws.receive_json()
            assert reply["type"] == "error"
            assert reply["code"] == "INVALID_PICK"


def test_room_page_strips_non_ascii_room_code_characters() -> None:
    app = create_app(settings=_settings(), wiki_client=FakeWikiClient())
    with TestClient(app) as client:
        page = client.get("/room/AB%D9%A3CD")  # Arabic-Indic digit three is isalnum()
        assert page.status_code == 200
        assert 'data-room-code="ABCD"' in page.text
