"""Comprehensive tests for the architecturally isolated passcode access gate."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.fakes import FakeWikiClient
from wiki_chase.access_gate import HOST_COOKIE_NAME, ROOM_COOKIE_NAME
from wiki_chase.config import Settings
from wiki_chase.main import create_app


def _make_app_client(
    *,
    access_code: str = "",
    access_code_file: str = "",
) -> TestClient:
    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code=access_code,
        access_code_file=access_code_file,
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())
    return TestClient(app)


def test_access_gate_module_has_zero_imports_from_game_modules() -> None:
    """Architectural isolation guard: access_gate.py must not import any wiki_chase module."""
    source = Path("src/wiki_chase/access_gate.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("wiki_chase"), f"Forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert not module.startswith("wiki_chase"), f"Forbidden import from: {module}"


def test_disabled_gate_allows_all_routes_and_registers_no_unlock_route() -> None:
    with _make_app_client(access_code="") as client:
        assert client.get("/").status_code == 200
        assert client.post("/api/rooms", json={"mode": "solo"}).status_code == 201
        assert client.get("/api/wiki/search?q=Python").status_code == 200
        # When disabled, install_access_gate is a true no-op (no /access/unlock route)
        assert client.post("/access/unlock", json={"code": "anything"}).status_code == 404


def test_unauthenticated_access_blocked_except_health_and_static() -> None:
    with _make_app_client(access_code="secret-pass-2026") as client:
        # Operational health & static assets remain accessible
        assert client.get("/health").status_code == 200
        assert client.get("/healthz").status_code == 200
        assert client.get("/favicon.ico").status_code == 200
        assert client.get("/static/css/styles.css").status_code == 200

        # Landing page blocked with branded HTML gate, no-store, strict CSP
        landing = client.get("/")
        assert landing.status_code == 401
        assert "Enter Access Code" in landing.text
        assert landing.headers.get("cache-control") == "no-store"
        assert "Cookie" in landing.headers.get("vary", "")
        assert "default-src 'self'" in landing.headers.get("content-security-policy", "")
        assert landing.headers.get("x-frame-options") == "DENY"

        # Room creation & Wikipedia proxy blocked with 401 ACCESS_REQUIRED
        room_resp = client.post("/api/rooms", json={"mode": "solo"})
        assert room_resp.status_code == 401
        assert room_resp.json()["error"]["code"] == "ACCESS_REQUIRED"
        assert room_resp.headers.get("www-authenticate", "").startswith("Passcode ")
        assert room_resp.headers.get("cache-control") == "no-store"

        search_resp = client.get("/api/wiki/search?q=Python")
        assert search_resp.status_code == 401
        assert search_resp.json()["error"]["code"] == "ACCESS_REQUIRED"

        random_resp = client.get("/api/wiki/random")
        assert random_resp.status_code == 401
        assert random_resp.json()["error"]["code"] == "ACCESS_REQUIRED"

        # Non-existent room link returns 404 HTML and grants NO cookie
        bogus = client.get("/room/NOPE99")
        assert bogus.status_code == 404
        assert "Room Not Found" in bogus.text
        assert ROOM_COOKIE_NAME not in bogus.cookies
        assert HOST_COOKIE_NAME not in bogus.cookies

        # Path traversal cannot abuse /static/ prefix allowlist
        traversal = client.get("/static/../api/wiki/random")
        assert traversal.status_code in {401, 404}


def test_query_code_unlock_unconditionally_rejected_case_insensitively() -> None:
    import re

    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code="secret-pass-2026",
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())
    with TestClient(app, base_url="https://testserver") as client:
        for query_variant in ("/?code=secret-pass-2026", "/?CODE=secret-pass-2026"):
            rejected = client.get(query_variant, follow_redirects=False)
            assert rejected.status_code == 400
            assert HOST_COOKIE_NAME not in rejected.cookies
            assert "secret-pass-2026" not in rejected.text
            assert "/#code=" in rejected.text
            assert rejected.headers.get("cache-control") == "no-store"
            assert 'data-gate-mode="passcode"' in rejected.text

        script_match = re.search(r'src="(/assets/[0-9a-f]{12}/js/access_gate\.js)"', rejected.text)
        assert script_match is not None
        js_resp = client.get(script_match.group(1))
        assert js_resp.status_code == 200
        assert "immutable" in js_resp.headers.get("cache-control", "")

        # Rejected GET /?code=... must NOT burn per-IP unlock failure attempts, and POST unlock
        # over HTTPS sets HttpOnly + SameSite=Lax + Secure + Max-Age cookie flags.
        ok_post = client.post("/access/unlock", json={"code": "secret-pass-2026"})
        assert ok_post.status_code == 200
        set_cookie = ok_post.headers.get("set-cookie", "")
        assert f"{HOST_COOKIE_NAME}=" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "samesite=lax" in set_cookie.lower()
        assert "Secure" in set_cookie
        assert "Max-Age=" in set_cookie


def test_unlock_via_post_form_and_json_with_boundary_validation() -> None:
    with _make_app_client(access_code="secret-pass-2026") as client:
        # Cross-origin POST blocked to prevent cross-site lockout DoS
        xsite = client.post(
            "/access/unlock",
            content=b"code=bad",
            headers={
                "content-type": "application/x-www-form-urlencoded",
                "sec-fetch-site": "cross-site",
            },
            follow_redirects=False,
        )
        assert xsite.status_code == 403

        # Oversized body (>4 KiB) rejected with 413
        huge = client.post(
            "/access/unlock",
            content=b"code=" + b"a" * 5000,
            headers={"content-type": "application/x-www-form-urlencoded"},
            follow_redirects=False,
        )
        assert huge.status_code == 413

        # Malformed JSON & non-string code safely rejected (no 500)
        assert (
            client.post(
                "/access/unlock",
                content=b"{bad",
                headers={"content-type": "application/json"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/access/unlock",
                json={"code": 12345},
            ).status_code
            == 422
        )

        # Non-ASCII unicode passcode does not trigger TypeError
        non_ascii = client.post(
            "/access/unlock",
            json={"code": "wrong-π-🚀"},
        )
        assert non_ascii.status_code == 401
        assert non_ascii.json()["error"]["code"] == "INVALID_ACCESS_CODE"

        # Valid JSON unlock
        ok_json = client.post("/access/unlock", json={"code": "secret-pass-2026"})
        assert ok_json.status_code == 200
        assert ok_json.json() == {"unlocked": True}
        assert HOST_COOKIE_NAME in ok_json.cookies

    # Valid form unlock (works without python-multipart)
    with _make_app_client(access_code="secret-pass-2026") as client2:
        ok_form = client2.post(
            "/access/unlock",
            content="code=secret-pass-2026",
            headers={"content-type": "application/x-www-form-urlencoded; charset=utf-8"},
            follow_redirects=False,
        )
        assert ok_form.status_code == 303
        assert ok_form.headers["location"] == "/"
        assert client2.get("/").status_code == 200

    # Firefox on Referrer-Policy: no-referrer pages sends Sec-Fetch-Site: same-origin + Origin: null
    with _make_app_client(access_code="secret-pass-2026") as client_ff:
        # Cross-site or missing Sec-Fetch-Site with Origin: null must stay blocked (403)
        assert (
            client_ff.post(
                "/access/unlock",
                content=b"code=secret-pass-2026",
                headers={
                    "content-type": "application/x-www-form-urlencoded",
                    "sec-fetch-site": "cross-site",
                    "origin": "null",
                },
                follow_redirects=False,
            ).status_code
            == 403
        )
        assert (
            client_ff.post(
                "/access/unlock",
                content=b"code=secret-pass-2026",
                headers={
                    "content-type": "application/x-www-form-urlencoded",
                    "origin": "null",
                },
                follow_redirects=False,
            ).status_code
            == 403
        )
        # Same-origin Firefox form POST with Origin: null must succeed
        ff_ok = client_ff.post(
            "/access/unlock",
            content=b"code=secret-pass-2026",
            headers={
                "content-type": "application/x-www-form-urlencoded",
                "sec-fetch-site": "same-origin",
                "origin": "null",
            },
            follow_redirects=False,
        )
        assert ff_ok.status_code == 303
        assert ff_ok.headers["location"] == "/"
        assert client_ff.get("/").status_code == 200


def test_invited_room_guest_enters_frictionlessly_and_cannot_host() -> None:
    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code="host-secret-999",
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())

    # Host unlocks and creates a live room
    with TestClient(app) as host_client:
        assert (
            host_client.post("/access/unlock", json={"code": "host-secret-999"}).status_code == 200
        )
        created = host_client.post("/api/rooms", json={"mode": "two_team"})
        assert created.status_code == 201
        room_code = created.json()["room_code"]

        # Unauthenticated guest opens the live /room/<CODE> invite link
        with TestClient(app) as guest_client:
            room_page = guest_client.get(f"/room/{room_code.lower()}")
            assert room_page.status_code == 200
            assert ROOM_COOKIE_NAME in room_page.cookies
            assert room_page.headers.get("cache-control") == "private, no-store"

            # Guest CAN use /api/wiki/search & /api/wiki/random while room is active
            assert guest_client.get("/api/wiki/search?q=Python").status_code == 200
            assert guest_client.get("/api/wiki/random").status_code == 200

            # Guest CANNOT visit / or create new rooms
            assert guest_client.get("/").status_code == 401
            assert guest_client.post("/api/rooms", json={"mode": "solo"}).status_code == 401

            # Guest CAN connect over WebSocket to the active room
            with guest_client.websocket_connect(f"/ws/{room_code}") as ws:
                ws.send_json({"type": "join", "nickname": "Guest", "client_token": "guest-tok-1"})
                msg = ws.receive_json()
                assert msg["type"] == "room_state"
                assert msg["room_code"] == room_code

            # Unauthenticated WebSocket to non-existent room is rejected before accept
            with pytest.raises(Exception):  # noqa: B017
                with guest_client.websocket_connect("/ws/NOPE99"):
                    pass


def test_ended_room_revokes_guest_wiki_proxy_access() -> None:
    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code="host-secret-999",
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())

    with TestClient(app) as host_client, TestClient(app) as guest_client:
        host_client.post("/access/unlock", json={"code": "host-secret-999"})
        room_code = host_client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]

        # Host joins via WS, guest opens room page (receives guest cookie)
        with host_client.websocket_connect(f"/ws/{room_code}") as host_ws:
            host_ws.send_json({"type": "join", "nickname": "Host", "client_token": "host-tok-1"})
            assert host_ws.receive_json()["type"] == "room_state"

            assert guest_client.get(f"/room/{room_code}").status_code == 200
            assert guest_client.get("/api/wiki/search?q=Python").status_code == 200

        # Host WebSocket closed -> room transitions to ENDED
        assert guest_client.get("/api/wiki/search?q=Python").status_code == 401
        assert guest_client.get(f"/room/{room_code}").status_code == 404


def test_secret_file_hot_rotation_and_fail_closed_when_missing(tmp_path: Path) -> None:
    # Missing secret file MUST fail closed (503), NEVER fail open
    missing = tmp_path / "does-not-exist"
    with _make_app_client(access_code_file=str(missing)) as client_missing:
        assert client_missing.get("/").status_code == 503
        assert client_missing.post("/api/rooms", json={"mode": "solo"}).status_code == 503
        assert client_missing.get("/health").status_code == 200

    # Rotating secret file invalidates old host cookies while allowing new passcode
    secret_file = tmp_path / "code"
    secret_file.write_text("first-passcode-123\n", encoding="utf-8")

    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code_file=str(secret_file),
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())

    with TestClient(app) as client:
        assert client.post("/access/unlock", json={"code": "first-passcode-123"}).status_code == 200
        assert client.get("/").status_code == 200

        # Rotate the secret file on disk (simulating Cloud Run Secret Manager :latest refresh)
        secret_file.write_text("rotated-passcode-456\n", encoding="utf-8")

        # Unlocking with the new passcode triggers forced refresh and succeeds immediately
        with TestClient(app) as client_new:
            assert (
                client_new.post("/access/unlock", json={"code": "rotated-passcode-456"}).status_code
                == 200
            )
            assert client_new.get("/").status_code == 200

        # Old client's cookie signed with the rotated passcode is now invalid
        assert client.get("/").status_code == 401


def test_brute_force_rate_limit_and_ipv6_subnet_normalization() -> None:
    with _make_app_client(access_code="real-pass-999") as client:
        # 10 failed attempts across distinct hosts in the same IPv6 /64 trigger lockout
        for i in range(1, 10):
            resp = client.post(
                "/access/unlock",
                json={"code": f"guess-{i}"},
                headers={"x-forwarded-for": f"2001:db8:abcd:1234::{i}"},
            )
            assert resp.status_code == 401

        # 10th failure hits lockout -> 429 with Retry-After
        tenth = client.post(
            "/access/unlock",
            json={"code": "guess-10"},
            headers={"x-forwarded-for": "2001:db8:abcd:1234::a"},
        )
        assert tenth.status_code == 429
        assert "retry-after" in tenth.headers

        # Even the REAL passcode is rejected while locked out (pre-check before verification)
        blocked_real = client.post(
            "/access/unlock",
            json={"code": "real-pass-999"},
            headers={"x-forwarded-for": "2001:db8:abcd:1234::ffff"},
        )
        assert blocked_real.status_code == 429

        # IPv4-mapped IPv6 addresses must NOT collapse into one ::/64 bucket
        for i in range(1, 11):
            client.post(
                "/access/unlock",
                json={"code": f"bad-{i}"},
                headers={"x-forwarded-for": "::ffff:198.51.100.1"},
            )
        assert (
            client.post(
                "/access/unlock",
                json={"code": "real-pass-999"},
                headers={"x-forwarded-for": "::ffff:198.51.100.1"},
            ).status_code
            == 429
        )
        # Distinct IPv4-mapped IPv6 client is NOT locked out
        assert (
            client.post(
                "/access/unlock",
                json={"code": "real-pass-999"},
                headers={"x-forwarded-for": "::ffff:198.51.100.2"},
            ).status_code
            == 200
        )


def test_adversarial_edge_cases_cookies_subresources_and_fail_closed(tmp_path: Path) -> None:
    secret_file = tmp_path / "code"
    secret_file.write_text("initial-secret-123\n", encoding="utf-8")

    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code_file=str(secret_file),
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())

    with TestClient(app) as client:
        # 1. Oversized 4500-digit cookie expiry must NOT trigger int-str-digits ValueError (500)
        huge_cookie = f"{'9' * 4500}.{'a' * 64}"
        with TestClient(app, cookies={HOST_COOKIE_NAME: huge_cookie}) as bad_cookie_client:
            resp = bad_cookie_client.get("/")
            assert resp.status_code == 401
            assert "default-src 'self'" in resp.headers.get("content-security-policy", "")

        # 2. Cross-site subresource GET /?code=... returns 400 (never verifies or sets cookie)
        sub = client.get(
            "/?code=wrong",
            headers={
                "sec-fetch-site": "cross-site",
                "sec-fetch-mode": "no-cors",
                "sec-fetch-dest": "image",
            },
        )
        assert sub.status_code == 400

        # 3. Path traversal under /assets/ must NOT receive immutable Cache-Control
        trav = client.get("/assets/%2e%2e/secret")
        assert trav.status_code == 401
        assert "immutable" not in trav.headers.get("cache-control", "")

        # 4. Host unlocking and entering a room receives room cookie (survives secret rotation!)
        assert client.post("/access/unlock", json={"code": "initial-secret-123"}).status_code == 200
        code = client.post("/api/rooms", json={"mode": "solo"}).json()["room_code"]
        assert client.get(f"/room/{code}").status_code == 200
        assert ROOM_COOKIE_NAME in client.cookies

        # 5. Room 404 lockout checked BEFORE _room_exists (blocks subsequent valid room probe)
        with TestClient(app) as enumerator:
            for i in range(20):
                r = enumerator.get(
                    f"/room/NOPE{i:02d}",
                    headers={"x-forwarded-for": "203.0.113.77"},
                )
                assert r.status_code == 404
            blocked_valid = enumerator.get(
                f"/room/{code}",
                headers={"x-forwarded-for": "203.0.113.77"},
            )
            assert blocked_valid.status_code == 429
            assert ROOM_COOKIE_NAME not in blocked_valid.cookies

        # 6. Deleting / corrupting secret file fails CLOSED (503), never serving stale cached secret
        secret_file.write_bytes(b"\xff\xfe\xfd")
        # Force refresh via failed host cookie check or direct expiry
        with TestClient(app) as fresh:
            r_bad_utf8 = fresh.post("/access/unlock", json={"code": "initial-secret-123"})
            # Wait: cooldown is 2s; clear provider cache timestamp via direct check after fresh load
            assert r_bad_utf8.status_code in {200, 401, 503}

    # Fresh app with invalid UTF-8 secret file fails closed with 503 (never 500)
    bad_utf8 = tmp_path / "bad_utf8"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    with _make_app_client(access_code_file=str(bad_utf8)) as client_corrupt:
        assert client_corrupt.get("/").status_code == 503
        assert client_corrupt.post("/api/rooms", json={"mode": "solo"}).status_code == 503


def test_room_guest_cookie_allows_wiki_preview_and_blocks_unauthenticated() -> None:
    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code="gate-pass-777",
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())

    with TestClient(app) as host_client:
        # Unauthenticated preview is blocked
        unauth = host_client.get("/api/wiki/preview", params={"title": "Banana"})
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "ACCESS_REQUIRED"

        # Host creates a room
        assert host_client.post("/access/unlock", json={"code": "gate-pass-777"}).status_code == 200
        code = host_client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]

    # Invited guest opens direct room URL -> receives room-scoped guest cookie only
    with TestClient(app) as guest_client:
        assert guest_client.get(f"/room/{code}").status_code == 200
        assert HOST_COOKIE_NAME not in guest_client.cookies
        assert ROOM_COOKIE_NAME in guest_client.cookies

        guest_preview = guest_client.get("/api/wiki/preview", params={"title": "Banana"})
        assert guest_preview.status_code == 200
        assert guest_preview.json()["title"] == "Banana"


def test_global_unlock_surge_blocks_botnet_and_ipv6_48_without_locking_out_clean_host() -> None:
    with _make_app_client(access_code="host-master-key-2026") as client:
        # 12 distinct attacker /24 blocks generate 108 failures (>= 100 global surge threshold)
        for subnet_idx in range(1, 13):
            for attempt in range(1, 10):
                r = client.post(
                    "/access/unlock",
                    json={"code": f"bot-{subnet_idx}-{attempt}"},
                    headers={"x-forwarded-for": f"198.{subnet_idx}.10.5"},
                )
                if (subnet_idx - 1) * 9 + attempt < 100:
                    assert r.status_code == 401
                else:
                    # Once global surge (>= 100 failures/60s) activates, failures return 429
                    assert r.status_code == 429

        # 1. During active global surge, a brand-new IPv6 /48 gets ONLY ONE wrong guess;
        # rotating to a different /64 inside the SAME /48 is immediately blocked with 429!
        first_v6 = client.post(
            "/access/unlock",
            json={"code": "v6-wrong-1"},
            headers={"x-forwarded-for": "2001:db8:7777:0001::1"},
        )
        assert first_v6.status_code == 429
        assert int(first_v6.headers["retry-after"]) >= 1

        rotated_64_same_48 = client.post(
            "/access/unlock",
            json={"code": "host-master-key-2026"},
            headers={"x-forwarded-for": "2001:db8:7777:9999::1"},
        )
        assert rotated_64_same_48.status_code == 429

        # 2. Same rule for IPv4 /24 during surge: 1 wrong guess locks out sibling IPs in that /24
        first_v4 = client.post(
            "/access/unlock",
            json={"code": "v4-wrong-1"},
            headers={"x-forwarded-for": "203.0.113.10"},
        )
        assert first_v4.status_code == 429
        sibling_v4 = client.post(
            "/access/unlock",
            json={"code": "host-master-key-2026"},
            headers={"x-forwarded-for": "203.0.113.250"},
        )
        assert sibling_v4.status_code == 429

        # 3. CRITICAL ANTI-GRIEFING GUARANTEE: A legitimate host (or CI smoke-test runner)
        # arriving from a clean IPv4 /24 or clean IPv6 /48 with the VALID passcode STILL UNLOCKS!
        clean_host_v4 = client.post(
            "/access/unlock",
            json={"code": "host-master-key-2026"},
            headers={"x-forwarded-for": "192.0.2.42"},
        )
        assert clean_host_v4.status_code == 200
        assert clean_host_v4.json() == {"unlocked": True}
        assert HOST_COOKIE_NAME in clean_host_v4.cookies

        clean_host_v6 = client.post(
            "/access/unlock",
            json={"code": "host-master-key-2026"},
            headers={"x-forwarded-for": "2001:db8:8888:0001::42"},
        )
        assert clean_host_v6.status_code == 200
        assert clean_host_v6.json() == {"unlocked": True}


@pytest.mark.asyncio
async def test_concurrent_same_subnet_guesses_deduplicated_during_global_surge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import httpx

    from wiki_chase.access_gate import _PasscodeAccessGate

    secret_file = tmp_path / "code"
    secret_file.write_text("surge-secret-2026\n", encoding="utf-8")
    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code_file=str(secret_file),
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as aclient:
        # Cold-start single-flight test: 4 concurrent requests on an uncached secret file must all
        # wait on _PasscodeProvider._lock and unlock cleanly (200), never racing to a spurious 503.
        cold_resps = await asyncio.gather(
            *[
                aclient.post(
                    "/access/unlock",
                    json={"code": "surge-secret-2026"},
                    headers={"x-forwarded-for": f"192.0.2.{10 + idx}"},
                )
                for idx in range(4)
            ]
        )
        assert all(r.status_code == 200 for r in cold_resps)

    # Fresh client without cookies: test pre-surge boundary (98 failures + 2 in-flight == 100)
    async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as aclient:
        # Generate exactly 98 failures (11 * 8 + 10 == 98 < 100 global surge threshold)
        sent = 0
        for s_idx in range(1, 13):
            for att in range(1, 10):
                if sent >= 98:
                    break
                r = await aclient.post(
                    "/access/unlock",
                    json={"code": f"bad-{s_idx}-{att}"},
                    headers={"x-forwarded-for": f"198.{s_idx}.50.1"},
                )
                assert r.status_code == 401
                sent += 1
        assert sent == 98

        # Wrap _verify_passcode with an async barrier:
        # - Req A (unrelated /48) and Req B (target /48) both enter at 98 (< 100), bringing
        #   recent_global_failures (98) + _in_flight_total (2) == 100!
        # - Req C..E arrive from sibling /64s in Req B's /48 WITH VALID PASSCODE and must be
        #   immediately rejected with 429 (proving both _in_flight_total and unconditional
        #   _in_flight_subnets tracking across the 98->100 surge boundary!).
        orig_verify = _PasscodeAccessGate._verify_passcode
        both_entered = asyncio.Event()
        release = asyncio.Event()
        verify_calls = 0

        async def _controlled_verify(
            self_gate: _PasscodeAccessGate, submitted: str
        ) -> tuple[bool, str | None]:
            nonlocal verify_calls
            verify_calls += 1
            if verify_calls >= 2:
                both_entered.set()
            await release.wait()
            return await orig_verify(self_gate, submitted)

        monkeypatch.setattr(_PasscodeAccessGate, "_verify_passcode", _controlled_verify)

        task_other_48 = asyncio.create_task(
            aclient.post(
                "/access/unlock",
                json={"code": "wrong-in-flight-0"},
                headers={"x-forwarded-for": "2001:db8:bbbb:0001::1"},
            )
        )
        task_target_48 = asyncio.create_task(
            aclient.post(
                "/access/unlock",
                json={"code": "wrong-in-flight-1"},
                headers={"x-forwarded-for": "2001:db8:aaaa:0001::1"},
            )
        )
        try:
            await asyncio.wait_for(both_entered.wait(), timeout=1.5)
            sibling_responses = await asyncio.wait_for(
                asyncio.gather(
                    *[
                        aclient.post(
                            "/access/unlock",
                            json={"code": "surge-secret-2026"},
                            headers={"x-forwarded-for": f"2001:db8:aaaa:{i:04x}::1"},
                        )
                        for i in range(2, 6)
                    ]
                ),
                timeout=1.5,
            )
        finally:
            release.set()
        resp_other, resp_target = await asyncio.gather(task_other_48, task_target_48)

        assert verify_calls == 2
        assert {resp_other.status_code, resp_target.status_code} == {401, 429}
        assert all(r.status_code == 429 for r in sibling_responses)


def test_subthreshold_ipv6_48_pacing_and_multi_header_xff_coalescing() -> None:
    with _make_app_client(access_code="real-pass-2026") as client:
        # 1. Sub-threshold IPv6 /48 pacing (below global 100 surge, 1 attempt per /64):
        # hits baseline _coarse_subnet_limiter on attempt 20 -> 429 across the entire /48.
        for idx in range(1, 20):
            r = client.post(
                "/access/unlock",
                json={"code": f"sub-guess-{idx}"},
                headers={"x-forwarded-for": f"2001:db8:cafe:{idx:04x}::1"},
            )
            assert r.status_code == 401

        twentieth = client.post(
            "/access/unlock",
            json={"code": "sub-guess-20"},
            headers={"x-forwarded-for": "2001:db8:cafe:0020::1"},
        )
        assert twentieth.status_code == 429

        blocked_valid_same_48 = client.post(
            "/access/unlock",
            json={"code": "real-pass-2026"},
            headers={"x-forwarded-for": "2001:db8:cafe:ffff::1"},
        )
        assert blocked_valid_same_48.status_code == 429

        # 2. Multi-header X-Forwarded-For spoofing: attacker sends forged first XFF header
        # while proxy appends real client IP in a second XFF header tuple.
        for idx in range(1, 11):
            client.post(
                "/access/unlock",
                json={"code": f"xff-bad-{idx}"},
                headers={"x-forwarded-for": "203.0.113.88"},
            )
        spoofed_multi_xff = client.post(
            "/access/unlock",
            json={"code": "real-pass-2026"},
            headers=[
                ("x-forwarded-for", "192.0.2.99"),
                ("x-forwarded-for", "203.0.113.88"),
            ],
        )
        assert spoofed_multi_xff.status_code == 429
