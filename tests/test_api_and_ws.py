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
        if msg.get("type") == "error":
            raise AssertionError(f"Unexpected WebSocket error frame: {msg}. Collected: {collected}")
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

        gfe_health = client.get("/health")
        assert gfe_health.status_code == 200
        assert gfe_health.json() == {"status": "ok"}

        home = client.get("/")
        assert home.status_code == 200
        assert "CC BY-SA 4.0" in home.text
        assert "https://creativecommons.org/licenses/by-sa/4.0/" in home.text
        assert "one blue link at a time" not in home.text
        assert "Tactical Wikipedia Link Racing" not in home.text
        assert "Head-to-Head Wikipedia Link Racing" not in home.text
        assert "Team race" in home.text
        assert "Solo run" in home.text

        created = client.post("/api/rooms", json={"mode": "two_team"})
        assert created.status_code == 201
        data = created.json()
        assert len(data["room_code"]) == 6
        assert data["join_url"] == f"/room/{data['room_code']}"

        room_page = client.get(data["join_url"])
        assert room_page.status_code == 200
        assert "CC BY-SA 4.0" in room_page.text
        assert 'id="header-player-pill"' in room_page.text
        assert 'id="pick-driver-badge"' in room_page.text
        assert 'id="tab-matches"' in room_page.text
        assert 'id="matches-nav-body"' in room_page.text

        search = client.get("/api/wiki/search", params={"q": "ban"})
        assert search.status_code == 200
        assert any(r["title"] == "Banana" for r in search.json()["results"])

        rand = client.get("/api/wiki/random")
        assert rand.status_code == 200
        rand_json = rand.json()
        assert "title" in rand_json
        assert rand_json["preview"]["title"] == rand_json["title"]

        preview_ok = client.get("/api/wiki/preview", params={"title": "Banana"})
        assert preview_ok.status_code == 200
        assert preview_ok.json()["title"] == "Banana"
        assert preview_ok.json()["description"]

        preview_404 = client.get("/api/wiki/preview", params={"title": "DoesNotExist404"})
        assert preview_404.status_code == 404
        assert preview_404.json()["error"]["code"] == "ARTICLE_NOT_FOUND"

        preview_422 = client.get("/api/wiki/preview", params={"title": ""})
        assert preview_422.status_code == 422
        assert preview_422.json()["error"]["code"] == "VALIDATION_ERROR"

        preview_too_long = client.get("/api/wiki/preview", params={"title": "x" * 257})
        assert preview_too_long.status_code == 422
        assert preview_too_long.json()["error"]["code"] == "VALIDATION_ERROR"


def test_http_preview_502_rate_limit_ipv6_masking_and_random_fallback() -> None:
    from wiki_chase.wiki_client import WikiClientError

    fake_wiki = FakeWikiClient()
    settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
    app = create_app(settings=settings, wiki_client=fake_wiki)
    with TestClient(app) as client:
        # Upstream WikiClientError (non-404) returns 502 WIKI_UPSTREAM_ERROR
        fake_wiki.fail_on_titles.add("Banana")
        resp_502 = client.get("/api/wiki/preview", params={"title": "Banana"})
        assert resp_502.status_code == 502
        assert resp_502.json()["error"]["code"] == "WIKI_UPSTREAM_ERROR"
        fake_wiki.fail_on_titles.clear()

        # If fetch_preview fails during /api/wiki/random, fall back gracefully to title-only preview
        orig_preview = fake_wiki.fetch_preview

        async def broken_preview(_title: str) -> Any:
            raise WikiClientError("preview down")

        fake_wiki.fetch_preview = broken_preview  # type: ignore[method-assign]
        rand_fallback = client.get("/api/wiki/random")
        assert rand_fallback.status_code == 200
        assert rand_fallback.json()["preview"]["title"] == rand_fallback.json()["title"]
        assert rand_fallback.json()["preview"]["thumbnail_url"] is None
        fake_wiki.fetch_preview = orig_preview  # type: ignore[method-assign]

        # Dedicated 120/min preview limiter + IPv6 /64 normalization blocks host-bit rotation
        for i in range(120):
            ipv6_hdr = {"x-forwarded-for": f"2001:db8:abcd:1234::{i + 1:x}"}
            ok = client.get("/api/wiki/preview", params={"title": "Banana"}, headers=ipv6_hdr)
            assert ok.status_code == 200
        limited = client.get(
            "/api/wiki/preview",
            params={"title": "Banana"},
            headers={"x-forwarded-for": "2001:db8:abcd:1234::ffff"},
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMITED"
        # Search rate limiter stays independent (not starved by preview limiter)
        search_ok = client.get(
            "/api/wiki/search",
            params={"q": "ban"},
            headers={"x-forwarded-for": "2001:db8:abcd:1234::ffff"},
        )
        assert search_ok.status_code == 200


def test_html_templates_dom_contract_aria_and_js_element_id_parity() -> None:
    import re
    from pathlib import Path

    from bs4 import BeautifulSoup

    with _make_client() as client:
        landing_soup = BeautifulSoup(client.get("/").text, "lxml")
        room_soup = BeautifulSoup(client.get("/room/WIKI42").text, "lxml")
    gated_settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        access_code="dom-contract-code",
    )
    with TestClient(create_app(settings=gated_settings, wiki_client=FakeWikiClient())) as gated:
        gate_soup = BeautifulSoup(gated.get("/").text, "lxml")

    # V2 removals: no split-screen #opp-pane, no .breadcrumb-bar, no .pane-toolbar
    for soup in (landing_soup, room_soup):
        assert soup.select_one("#opp-pane") is None
        assert soup.select_one(".breadcrumb-bar") is None
        assert soup.select_one(".pane-toolbar") is None
        assert soup.select_one("main") is not None
        assert soup.select_one("a.skip-link") is not None

    # V4 declutter: no tutorial strip or 2-window tip box on Landing; no mid-race opponent SVG box
    assert landing_soup.select_one(".game-loop-strip") is None
    assert landing_soup.select_one(".tip-box") is None
    assert room_soup.select_one("#minimap-opp-box") is None
    assert room_soup.select_one("#minimap-opp") is None
    assert room_soup.select_one("#inspector-opp") is None
    assert room_soup.select_one("#link-nav-mode-note") is None

    # Left Link Navigator must intentionally omit any keyword search/filter <input>
    link_nav = room_soup.select_one("#link-nav-panel")
    assert link_nav is not None
    assert link_nav.find_all("input") == []
    # Self-contained hide/show rail & bulk collapse/expand controls; no top HUD Links button
    assert room_soup.select_one("#btn-toggle-links") is None
    assert room_soup.select_one("#btn-collapse-links") is not None
    assert room_soup.select_one("#btn-expand-links") is not None
    assert room_soup.select_one("#btn-collapse-all-links") is not None
    assert room_soup.select_one("#btn-expand-all-links") is not None
    # Back button & team stats live inside own trace box, not the top race HUD
    assert room_soup.select_one("#minimap-own-box #btn-back") is not None
    assert room_soup.select_one(".race-hud #btn-back") is None
    # One race clock + Rival Telemetry + Driver menu + Follow Driver + Route Preview + Hop progress
    assert room_soup.select_one(".race-hud #race-clock") is not None
    assert room_soup.select_one("#timer-own") is None
    assert room_soup.select_one(".race-hud #rival-telemetry") is not None
    assert room_soup.select_one("#rival-telemetry #rival-status") is not None
    assert room_soup.select_one("#rival-telemetry #rival-pace") is not None
    assert room_soup.select_one(".race-hud #btn-driver-menu") is not None
    assert room_soup.select_one(".race-hud #driver-handoff-menu") is not None
    assert room_soup.select_one(".race-hud #btn-follow-driver") is not None
    assert room_soup.select_one(".race-hud #btn-hud-start") is not None
    assert room_soup.select_one(".race-hud #btn-hud-target") is not None
    assert room_soup.select_one(".race-hud #hud-route-preview") is not None
    assert room_soup.select_one("#race-workspace progress#hop-progress") is not None
    assert room_soup.select_one("#pick-preview-card") is not None
    assert room_soup.select_one("#solo-start-preview") is not None
    assert room_soup.select_one("#solo-target-preview") is not None
    assert room_soup.select_one("#minimap-own-box #finish-own") is not None
    # Floating own-trace node inspector (hidden when idle), scroll fades & Reveal celebration
    assert room_soup.select_one("#minimap-own-box .trace-scroll-wrap #minimap-own") is not None
    inspector_own = room_soup.select_one("#minimap-own-box #inspector-own")
    assert inspector_own is not None and inspector_own.has_attr("hidden")
    assert room_soup.select_one("#team-a-details") is not None
    assert room_soup.select_one("#team-b-details") is not None
    assert room_soup.select_one("#hud-team-info") is not None
    assert room_soup.select_one("#reveal-header") is not None
    assert room_soup.select_one("#reveal-trophy") is not None
    assert room_soup.select_one("#reveal-confetti") is not None
    assert room_soup.select_one("#reveal-crossings-summary") is not None
    resizer = room_soup.select_one("#link-nav-resizer")
    assert resizer is not None and resizer.get("role") == "separator"

    # WAI-ARIA tablist / tab / tabpanel contract on sidebar views (Page Links | Matches)
    tablist = room_soup.select_one("#link-nav-panel .sidebar-tabs")
    assert tablist is not None and tablist.get("role") == "tablist"
    tab_links = room_soup.find(id="tab-page-links")
    tab_matches = room_soup.find(id="tab-matches")
    panel_links = room_soup.find(id="link-nav-body")
    panel_matches = room_soup.find(id="matches-nav-body")
    assert tab_links is not None and tab_links.get("role") == "tab"
    assert tab_links.get("aria-selected") == "true"
    assert tab_matches is not None and tab_matches.get("role") == "tab"
    assert tab_matches.get("aria-selected") == "false"
    assert panel_links is not None and panel_links.get("role") == "tabpanel"
    assert panel_links.get("aria-labelledby") == "tab-page-links"
    assert not panel_links.has_attr("hidden")
    assert panel_matches is not None and panel_matches.get("role") == "tabpanel"
    assert panel_matches.get("aria-labelledby") == "tab-matches"
    assert panel_matches.has_attr("hidden")

    # Treemap V1 DOM contract: toggle, hidden view, Display popover, zero inputs
    btn_article = room_soup.find(id="btn-view-article")
    btn_treemap = room_soup.find(id="btn-view-treemap")
    treemap_view = room_soup.find(id="own-treemap-view")
    display_btn = room_soup.find(id="btn-treemap-display")
    display_pop = room_soup.find(id="treemap-display-popover")
    assert btn_article is not None and btn_article.get("aria-pressed") == "true"
    assert btn_treemap is not None and btn_treemap.get("aria-pressed") == "false"
    assert treemap_view is not None and treemap_view.has_attr("hidden")
    assert treemap_view.find_all("input") == []
    assert display_btn is not None and display_btn.get("aria-expanded") == "false"
    assert display_btn.get("aria-controls") == "treemap-display-popover"
    assert display_pop is not None and display_pop.has_attr("hidden")
    assert room_soup.find(id="treemap-inspector") is not None
    assert room_soup.find(id="treemap-empty") is not None
    # Assets load from a content-hashed path so browsers never mix fresh HTML with stale JS
    for soup in (landing_soup, room_soup, gate_soup):
        scripts = [s.get("src", "") for s in soup.find_all("script")]
        assert scripts and all(re.match(r"^/assets/[0-9a-f]{12}/js/", s) for s in scripts)
        css = [link.get("href", "") for link in soup.find_all("link", rel="stylesheet")]
        assert css and all(re.match(r"^/assets/[0-9a-f]{12}/css/", h) for h in css)

    # WAI-ARIA 1.2 combobox + listbox contract on all 3 picker inputs
    for input_id, list_id in (
        ("pick-search-input", "pick-suggestions"),
        ("solo-start-input", "solo-start-suggestions"),
        ("solo-target-input", "solo-target-suggestions"),
    ):
        inp = room_soup.find(id=input_id)
        lst = room_soup.find(id=list_id)
        assert inp is not None and lst is not None
        assert inp.get("role") == "combobox"
        assert inp.get("aria-autocomplete") == "list"
        assert inp.get("aria-expanded") == "false"
        assert inp.get("aria-controls") == list_id
        assert lst.get("role") == "listbox"
        assert lst.has_attr("hidden")

    # Every static getElementById("...") in static/js/*.js must match a real template ID
    all_template_ids = {
        tag["id"] for soup in (landing_soup, room_soup, gate_soup) for tag in soup.find_all(id=True)
    }
    js_dir = Path(__file__).resolve().parent.parent / "src" / "wiki_chase" / "static" / "js"
    id_pattern = re.compile(r'getElementById\(\s*["\']([A-Za-z0-9_-]+)["\']\s*\)')
    referenced_ids: set[str] = set()
    for js_file in js_dir.glob("*.js"):
        referenced_ids.update(id_pattern.findall(js_file.read_text(encoding="utf-8")))
    assert len(referenced_ids) >= 35
    missing_ids = referenced_ids - all_template_ids
    assert missing_ids == set(), f"JS references missing template IDs: {sorted(missing_ids)}"

    # Regression guard: flex-column .link-nav-body must scroll and .link-section must never shrink
    css_text = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "wiki_chase"
        / "static"
        / "css"
        / "styles.css"
    ).read_text(encoding="utf-8")
    body_block = re.search(r"\.link-nav-body\s*\{([^}]*)\}", css_text)
    section_block = re.search(r"\.link-section\s*\{([^}]*)\}", css_text)
    assert body_block is not None and section_block is not None
    assert "min-height: 0" in body_block.group(1)
    assert "overflow-y: auto" in body_block.group(1)
    assert "flex: 0 0 auto" in section_block.group(1) or "flex-shrink: 0" in section_block.group(1)


def test_two_team_websocket_race_obfuscation_and_reveal() -> None:
    custom_wiki = FakeWikiClient(
        custom_html={
            "Roger Federer": (
                "<div class='mw-parser-output'>"
                "<table class='infobox'><tr><td>"
                "<a href='/wiki/Switzerland'>Swiss</a></td></tr></table>"
                "<p><b>Roger Federer</b> plays <a href='/wiki/Tennis'>Tennis</a> in "
                "<a href='/wiki/Switzerland'>Switzerland</a>.</p>"
                "<h2>Career</h2>"
                "<p>Born in <a href='/wiki/Basel'>Basel</a>, near "
                "<a href='/wiki/Banana'>Banana</a>.</p>"
                "</div>"
            ),
            "Banana": (
                "<div class='mw-parser-output'>"
                "<p><b>Banana</b> is a <a href='/wiki/Fruit'>Fruit</a> and "
                "<a href='/wiki/Fruit'>crop</a>.</p>"
                "<h2>History</h2>"
                "<p>Read about <a href='/wiki/Plant'>Plant</a> and "
                "<a href='/wiki/Roger_Federer'>Federer</a>.</p>"
                "</div>"
            ),
        }
    )
    settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
    app = create_app(settings=settings, wiki_client=custom_wiki)
    with TestClient(app) as client:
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

            # Host assigns, customizes team names, and confirms teams
            ws1.send_json({"type": "host_assign_teams"})
            _drain_until(
                ws1, lambda m: m["type"] == "room_state" and m["phase"] == "TEAM_ASSIGNMENT"
            )
            _drain_until(
                ws2, lambda m: m["type"] == "room_state" and m["phase"] == "TEAM_ASSIGNMENT"
            )

            ws1.send_json(
                {
                    "type": "host_rename_teams",
                    "team_a_name": "Blue Blazers",
                    "team_b_name": "Amber Foxes",
                }
            )
            renamed1 = _drain_until(
                ws1,
                lambda m: m["type"] == "room_state" and m["teams"]["A"]["name"] == "Blue Blazers",
            )[-1]
            renamed2 = _drain_until(
                ws2,
                lambda m: m["type"] == "room_state" and m["teams"]["B"]["name"] == "Amber Foxes",
            )[-1]
            assert renamed1["teams"]["B"]["name"] == "Amber Foxes"
            assert renamed2["teams"]["A"]["name"] == "Blue Blazers"

            ws1.send_json({"type": "host_confirm_teams"})
            state1 = _drain_until(
                ws1, lambda m: m["type"] == "room_state" and m["phase"] == "PAGE_PICK"
            )[-1]
            state2 = _drain_until(
                ws2, lambda m: m["type"] == "room_state" and m["phase"] == "PAGE_PICK"
            )[-1]
            team1_id = state1["self"]["team_id"]
            team2_id = state2["self"]["team_id"]
            assert team1_id != team2_id

            # Secret picks: neither sees the other's pick title
            ws1.send_json({"type": "pick_page", "title": "Roger Federer"})
            p2_msgs = _drain_until(
                ws2,
                lambda m: m["type"] == "room_state" and m["teams"][team1_id]["has_picked"] is True,
            )
            serialized_for_p2 = json.dumps(p2_msgs[-1])
            assert "Roger Federer" not in serialized_for_p2

            ws2.send_json({"type": "pick_page", "title": "Banana"})

            # Countdown is 0s so race starts automatically and delivers own_article only
            race_msgs_1 = _drain_until(ws1, lambda m: m["type"] == "own_article")
            race_msgs_2 = _drain_until(ws2, lambda m: m["type"] == "own_article")

            own1 = next(m for m in race_msgs_1 if m["type"] == "own_article")
            own2 = next(m for m in race_msgs_2 if m["type"] == "own_article")
            assert own1["canonical_title"] == own2["canonical_title"]
            # Multi-section article verifies outgoing_link_count (raw) > unique_link_count (deduped)
            assert isinstance(own1["link_sections"], list)
            assert len(own1["link_sections"]) >= 2
            assert own1["link_sections"][0]["section_id"] == "sec-overview"
            assert own1["outgoing_link_count"] > own1["unique_link_count"]

            start_title = own1["canonical_title"]
            target_title = "Banana" if start_title == "Roger Federer" else "Roger Federer"

            # Find a non-winning link on Start so Player 1 can hop and roll back first
            non_target_link = next(
                item["link_id"]
                for sec in own1["link_sections"]
                for item in sec["links"]
                if item["target_title"] != target_title
            )
            ws1.send_json(
                {
                    "type": "navigate",
                    "expected_node_id": own1["node_id"],
                    "link_id": non_target_link,
                }
            )
            p1_after = _drain_until(
                ws1, lambda m: m["type"] == "own_article" and m["node_id"] != own1["node_id"]
            )
            p2_after = _drain_until(
                ws2, lambda m: m["type"] == "drama_alert" and m["kind"] == "move"
            )

            new_own1 = p1_after[-1]
            moved_title = new_own1["canonical_title"]

            # Verify zero leakage of opponent's new article title AND zero opponent_* frames
            opp_wire = json.dumps(p2_after)
            assert moved_title.lower() not in opp_wire.lower()
            forbidden_types = {"opponent_article", "opponent_click_flash", "opponent_scroll"}
            for frame in [*race_msgs_1, *race_msgs_2, *p1_after, *p2_after]:
                assert frame["type"] not in forbidden_types

            # Explicit ancestor rollback by Player 1 back to Start node
            ws1.send_json(
                {
                    "type": "rollback",
                    "expected_node_id": new_own1["node_id"],
                    "target_ancestor_id": own1["node_id"],
                }
            )
            p1_rb = _drain_until(
                ws1, lambda m: m["type"] == "own_article" and m["node_id"] == own1["node_id"]
            )
            p2_rb = _drain_until(
                ws2, lambda m: m["type"] == "drama_alert" and m["kind"] == "rollback"
            )
            p2_rb_state = next(m for m in reversed(p2_rb) if m["type"] == "room_state")
            opp_nodes = p2_rb_state["teams"][team1_id]["nodes"]
            # Start article is public knowledge; intermediate titles stay hidden
            opp_start = next(n for n in opp_nodes if n["depth"] == 0)
            assert opp_start["canonical_title"] == start_title
            opp_dead_nodes = [n for n in opp_nodes if n["status"] == "dead_end"]
            assert len(opp_dead_nodes) == 1
            assert opp_dead_nodes[0]["canonical_title"] is None
            assert opp_dead_nodes[0]["display_title"] is None
            assert opp_dead_nodes[0]["source_url"] is None
            assert moved_title.lower() not in json.dumps(p2_rb).lower()

            # Player 1 hops directly to Target to win -> WINNER_DECLARED
            win_link = next(
                item["link_id"]
                for sec in p1_rb[-1]["link_sections"]
                for item in sec["links"]
                if item["target_title"] == target_title
            )
            ws1.send_json(
                {
                    "type": "navigate",
                    "expected_node_id": own1["node_id"],
                    "link_id": win_link,
                }
            )
            _drain_until(
                ws1, lambda m: m["type"] == "room_state" and m["phase"] == "WINNER_DECLARED"
            )
            p2_win_msgs = _drain_until(
                ws2, lambda m: m["type"] == "room_state" and m["phase"] == "WINNER_DECLARED"
            )
            p2_win_state = p2_win_msgs[-1]
            # Winner's dead-end detour title MUST remain hidden during WINNER_DECLARED
            assert moved_title.lower() not in json.dumps(p2_win_state).lower()
            # ...but the reached Target node is public knowledge for the runner-up
            winner_target = next(
                n for n in p2_win_state["teams"][team1_id]["nodes"] if n["status"] == "target"
            )
            assert winner_target["canonical_title"] == target_title

            # Invalid runner_up_action rejected cleanly
            ws2.send_json({"type": "runner_up_action", "action": "forfeit"})
            invalid_act = _drain_until(ws2, lambda m: m["type"] == "error")[-1]
            assert invalid_act["code"] == "INVALID_ACTION"

            # Runner-up chooses "continue" -> FINISHED_CONTINUE (winner path still hidden)
            ws2.send_json({"type": "runner_up_action", "action": "continue"})
            _drain_until(
                ws1, lambda m: m["type"] == "room_state" and m["phase"] == "FINISHED_CONTINUE"
            )
            p2_cont = _drain_until(
                ws2, lambda m: m["type"] == "room_state" and m["phase"] == "FINISHED_CONTINUE"
            )[-1]
            assert moved_title.lower() not in json.dumps(p2_cont).lower()

            # Runner-up chooses "reveal" -> REVEAL unblurs all titles & source_url for both teams
            ws2.send_json({"type": "runner_up_action", "action": "reveal"})
            rev1 = _drain_until(
                ws1, lambda m: m["type"] == "room_state" and m["phase"] == "REVEAL"
            )[-1]
            rev2 = _drain_until(
                ws2, lambda m: m["type"] == "room_state" and m["phase"] == "REVEAL"
            )[-1]
            rev_dead = [n for n in rev2["teams"][team1_id]["nodes"] if n["status"] == "dead_end"]
            assert rev_dead[0]["canonical_title"] == moved_title
            assert rev_dead[0]["source_url"].startswith("https://en.wikipedia.org/wiki/")
            assert len(rev1["awards"]) >= 1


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


def test_ws_non_host_reconnect_teammate_scroll_sync_and_malformed_json() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws3,
        ):
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "tok-a"})
            _drain_until(ws1, lambda m: m["type"] == "room_state")

            with client.websocket_connect(f"/ws/{code}") as ws2:
                ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "tok-b"})
                _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)
                _drain_until(ws2, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)

                ws3.send_json({"type": "join", "nickname": "Charlie", "client_token": "tok-c"})
                _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 3)
                _drain_until(ws2, lambda m: m["type"] == "room_state" and len(m["players"]) == 3)
                _drain_until(ws3, lambda m: m["type"] == "room_state" and len(m["players"]) == 3)

                # Malformed JSON returns structured error without dropping socket
                ws2.send_text("{not-valid-json")
                bad = _drain_until(ws2, lambda m: m["type"] == "error")[-1]
                assert bad["code"] == "INVALID_MESSAGE"

                ws1.send_json({"type": "host_assign_teams"})
                _drain_until(ws1, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
                _drain_until(ws2, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
                _drain_until(ws3, lambda m: m["phase"] == "TEAM_ASSIGNMENT")

                ws1.send_json({"type": "host_confirm_teams"})
                st1 = _drain_until(ws1, lambda m: m["phase"] == "PAGE_PICK")[-1]
                st2 = _drain_until(ws2, lambda m: m["phase"] == "PAGE_PICK")[-1]
                st3 = _drain_until(ws3, lambda m: m["phase"] == "PAGE_PICK")[-1]

                sockets_by_pid = {
                    st1["self"]["player_id"]: (ws1, st1["self"]),
                    st2["self"]["player_id"]: (ws2, st2["self"]),
                    st3["self"]["player_id"]: (ws3, st3["self"]),
                }
                # Identify the 2-person team (Driver + Viewer) and 1-person opposing team
                team_a_members = [
                    (ws, info) for ws, info in sockets_by_pid.values() if info["team_id"] == "A"
                ]
                team_b_members = [
                    (ws, info) for ws, info in sockets_by_pid.values() if info["team_id"] == "B"
                ]
                duo_team, solo_opp_team = (
                    (team_a_members, team_b_members)
                    if len(team_a_members) == 2
                    else (team_b_members, team_a_members)
                )
                duo_driver_ws = next(ws for ws, info in duo_team if info["is_driver"])
                duo_viewer_ws = next(ws for ws, info in duo_team if not info["is_driver"])
                opp_driver_ws = solo_opp_team[0][0]

                duo_driver_ws.send_json({"type": "pick_page", "title": "Roger Federer"})
                _drain_until(ws1, lambda m: m["type"] == "room_state")
                _drain_until(ws2, lambda m: m["type"] == "room_state")
                _drain_until(ws3, lambda m: m["type"] == "room_state")

                opp_driver_ws.send_json({"type": "pick_page", "title": "Banana"})
                duo_own = _drain_until(duo_driver_ws, lambda m: m["type"] == "own_article")[-1]
                _drain_until(duo_viewer_ws, lambda m: m["type"] == "own_article")
                _drain_until(opp_driver_ws, lambda m: m["type"] == "own_article")

                # Viewer scroll_sync is ignored; Driver scroll_sync clamps & reaches Viewer ONLY
                duo_viewer_ws.send_json({"type": "scroll_sync", "scroll_ratio": 0.42})
                duo_driver_ws.send_json({"type": "scroll_sync", "scroll_ratio": 2.5})
                viewer_scroll = _drain_until(
                    duo_viewer_ws, lambda m: m["type"] == "teammate_scroll"
                )[-1]
                assert viewer_scroll["scroll_ratio"] == 1.0

                # Sentinel move confirms neither Driver nor Opponent queued scroll frames
                duo_driver_ws.send_json(
                    {
                        "type": "navigate",
                        "expected_node_id": duo_own["node_id"],
                        "link_id": "L1",
                    }
                )
                driver_batch = _drain_until(
                    duo_driver_ws,
                    lambda m: m["type"] == "own_article" and m["node_id"] != duo_own["node_id"],
                )
                viewer_batch = _drain_until(
                    duo_viewer_ws,
                    lambda m: m["type"] == "own_article" and m["node_id"] != duo_own["node_id"],
                )
                opp_batch = _drain_until(
                    opp_driver_ws, lambda m: m["type"] == "drama_alert" and m["kind"] == "move"
                )
                assert not any(m["type"] == "teammate_scroll" for m in driver_batch)
                assert not any(
                    m["type"]
                    in {
                        "opponent_scroll",
                        "teammate_scroll",
                        "opponent_article",
                        "opponent_click_flash",
                    }
                    for m in opp_batch
                )

                # Explicit team_handoff_driver over WebSocket promotes Viewer to Driver
                duo_viewer_info = next(info for _ws, info in duo_team if not info["is_driver"])
                duo_driver_ws.send_json(
                    {
                        "type": "team_handoff_driver",
                        "target_player_id": duo_viewer_info["player_id"],
                    }
                )
                _drain_until(
                    duo_viewer_ws,
                    lambda m: m["type"] == "room_state" and m["self"]["is_driver"] is True,
                )
                _drain_until(
                    duo_driver_ws,
                    lambda m: m["type"] == "room_state" and m["self"]["is_driver"] is False,
                )
                _drain_until(opp_driver_ws, lambda m: m["type"] == "room_state")

                # New Driver (former Viewer) can now roll back to Start and hop again to depth 1
                depth1_own = viewer_batch[-1]
                duo_viewer_ws.send_json(
                    {
                        "type": "rollback",
                        "expected_node_id": depth1_own["node_id"],
                        "target_ancestor_id": None,
                    }
                )
                rb_own = _drain_until(
                    duo_viewer_ws,
                    lambda m: m["type"] == "own_article" and m["node_id"] == duo_own["node_id"],
                )[-1]
                _drain_until(
                    duo_driver_ws,
                    lambda m: m["type"] == "own_article" and m["node_id"] == duo_own["node_id"],
                )
                _drain_until(
                    opp_driver_ws, lambda m: m["type"] == "drama_alert" and m["kind"] == "rollback"
                )
                duo_viewer_ws.send_json(
                    {
                        "type": "navigate",
                        "expected_node_id": rb_own["node_id"],
                        "link_id": "L1",
                    }
                )
                hopped_again = _drain_until(
                    duo_viewer_ws,
                    lambda m: m["type"] == "own_article" and m["node_id"] != rb_own["node_id"],
                )[-1]
                _drain_until(
                    duo_driver_ws,
                    lambda m: (
                        m["type"] == "own_article" and m["node_id"] == hopped_again["node_id"]
                    ),
                )
                _drain_until(
                    opp_driver_ws, lambda m: m["type"] == "drama_alert" and m["kind"] == "move"
                )
                bob_on_duo = any(info["nickname"] == "Bob" for _ws, info in duo_team)

            # Bob disconnected; reconnects mid-race and gets resynced room_state + own_article only
            with client.websocket_connect(f"/ws/{code}") as ws2_rejoin:
                ws2_rejoin.send_json({"type": "join", "nickname": "Bob", "client_token": "tok-b"})
                msgs = _drain_until(ws2_rejoin, lambda m: m["type"] == "own_article")
                assert any(m["type"] == "room_state" for m in msgs)
                assert not any(m["type"] == "opponent_article" for m in msgs)
                rejoined_own = msgs[-1]
                if bob_on_duo:
                    assert len(rejoined_own["active_path"]) == 2
                    assert rejoined_own["node_id"] == hopped_again["node_id"]
                _drain_until(
                    ws1,
                    lambda m: (
                        m["type"] == "room_state" and all(p["connected"] for p in m["players"])
                    ),
                )
                _drain_until(
                    ws3,
                    lambda m: (
                        m["type"] == "room_state" and all(p["connected"] for p in m["players"])
                    ),
                )


def test_late_join_mid_race_websocket_sync_and_notification() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws2,
        ):
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "lj-1"})
            _drain_until(ws1, lambda m: m["type"] == "room_state")
            ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "lj-2"})
            _drain_until(ws2, lambda m: m["type"] == "room_state")
            _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)

            ws1.send_json({"type": "host_assign_teams"})
            _drain_until(ws1, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
            _drain_until(ws2, lambda m: m["phase"] == "TEAM_ASSIGNMENT")

            ws1.send_json({"type": "host_confirm_teams"})
            st1 = _drain_until(ws1, lambda m: m["phase"] == "PAGE_PICK")[-1]
            _drain_until(ws2, lambda m: m["phase"] == "PAGE_PICK")

            ws1.send_json({"type": "pick_page", "title": "Roger Federer"})
            ws2.send_json({"type": "pick_page", "title": "Banana"})
            _drain_until(ws1, lambda m: m["type"] == "own_article")
            _drain_until(ws2, lambda m: m["type"] == "own_article")

            # Advance Team A by 1 hop so the opponent has a hidden intermediate node
            driver_ws = ws1 if st1["self"]["team_id"] == "A" else ws2
            other_ws = ws2 if driver_ws is ws1 else ws1
            driver_ws.send_json({"type": "navigate", "expected_node_id": "A_n0", "link_id": "L1"})
            _drain_until(
                driver_ws,
                lambda m: m["type"] == "own_article" and m["node_id"] == "A_n1",
            )
            _drain_until(other_ws, lambda m: m["type"] == "drama_alert" and m["kind"] == "move")

            # 3rd player late-joins during RACING
            with client.websocket_connect(f"/ws/{code}") as ws3:
                ws3.send_json({"type": "join", "nickname": "Cara", "client_token": "lj-3"})
                late_msgs = _drain_until(ws3, lambda m: m["type"] == "own_article")
                late_state = next(m for m in late_msgs if m["type"] == "room_state")
                late_own_art = late_msgs[-1]
                late_tid = late_state["self"]["team_id"]
                assert late_tid in {"A", "B"}
                assert late_state["self"]["is_driver"] is False
                assert late_own_art["node_id"] == late_state["teams"][late_tid]["current_node_id"]
                assert not any(m["type"] == "player_joined" for m in late_msgs)

                # Opponent intermediate node title stays redacted for late joiner
                opp_tid = "B" if late_tid == "A" else "A"
                for node in late_state["teams"][opp_tid]["nodes"]:
                    if node["depth"] > 0 and node["status"] != "target":
                        assert node["display_title"] is None

                # Existing players receive player_joined notification with team info
                joined_note = _drain_until(ws1, lambda m: m["type"] == "player_joined")[-1]
                assert joined_note["nickname"] == "Cara"
                assert joined_note["team_id"] == late_tid
                assert joined_note["team_name"] == late_state["teams"][late_tid]["name"]


def test_team_meeting_link_and_notes_recipient_privacy_over_websocket() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as ws_host,
            client.websocket_connect(f"/ws/{code}") as ws_guest,
        ):
            ws_host.send_json({"type": "join", "nickname": "Alice", "client_token": "tl-1"})
            _drain_until(ws_host, lambda m: m["type"] == "room_state")
            ws_guest.send_json({"type": "join", "nickname": "Bob", "client_token": "tl-2"})
            _drain_until(ws_guest, lambda m: m["type"] == "room_state")
            _drain_until(ws_host, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)

            ws_host.send_json({"type": "host_assign_teams"})
            st_host_assign = _drain_until(ws_host, lambda m: m["phase"] == "TEAM_ASSIGNMENT")[-1]
            st_guest_assign = _drain_until(ws_guest, lambda m: m["phase"] == "TEAM_ASSIGNMENT")[-1]

            # Host sets private links & notes for both teams during TEAM_ASSIGNMENT
            ws_host.send_json(
                {
                    "type": "host_rename_teams",
                    "team_a_name": "Alpha",
                    "team_b_name": "Beta",
                    "team_a_meeting_url": "https://meet.google.com/alpha-secret",
                    "team_a_notes": "Alpha private note",
                    "team_b_meeting_url": "https://meet.google.com/beta-secret",
                    "team_b_notes": "Beta private note",
                }
            )
            st_host_updated = _drain_until(
                ws_host,
                lambda m: m["type"] == "room_state" and m["teams"]["A"]["name"] == "Alpha",
            )[-1]
            st_guest_updated = _drain_until(
                ws_guest,
                lambda m: m["type"] == "room_state" and m["teams"]["A"]["name"] == "Alpha",
            )[-1]

            # Host can see both during TEAM_ASSIGNMENT to edit them
            assert (
                st_host_updated["teams"]["A"]["meeting_url"]
                == "https://meet.google.com/alpha-secret"
            )
            assert (
                st_host_updated["teams"]["B"]["meeting_url"]
                == "https://meet.google.com/beta-secret"
            )

            # Non-host guest sees ONLY their own team's link/notes
            guest_tid = st_guest_assign["self"]["team_id"]
            guest_opp_tid = "B" if guest_tid == "A" else "A"
            assert st_guest_updated["teams"][guest_tid]["meeting_url"] is not None
            assert st_guest_updated["teams"][guest_tid]["notes"] is not None
            assert st_guest_updated["teams"][guest_opp_tid]["meeting_url"] is None
            assert st_guest_updated["teams"][guest_opp_tid]["notes"] is None

            # Once confirmed into PAGE_PICK, EVEN THE HOST only sees their own team's link/notes
            ws_host.send_json({"type": "host_confirm_teams"})
            st_host_pick = _drain_until(ws_host, lambda m: m["phase"] == "PAGE_PICK")[-1]
            st_guest_pick = _drain_until(ws_guest, lambda m: m["phase"] == "PAGE_PICK")[-1]
            host_tid = st_host_assign["self"]["team_id"]
            host_opp_tid = "B" if host_tid == "A" else "A"
            assert st_host_pick["teams"][host_tid]["meeting_url"] is not None
            assert st_host_pick["teams"][host_opp_tid]["meeting_url"] is None
            assert st_host_pick["teams"][host_opp_tid]["notes"] is None
            assert st_guest_pick["teams"][guest_tid]["meeting_url"] is not None
            assert st_guest_pick["teams"][guest_opp_tid]["meeting_url"] is None
            assert st_guest_pick["teams"][guest_opp_tid]["notes"] is None


def test_opponent_trace_reveal_timing_and_node_dwell_timestamps() -> None:
    """Opponent trace titles stay hidden during play, reveal on finish, and to all on REVEAL."""
    symmetric_wiki = FakeWikiClient(
        pages={
            "Alpha": ["Bridge", "Detour"],
            "Beta": ["Bridge", "Detour"],
            "Bridge": ["Alpha", "Beta"],
            "Detour": ["Alpha", "Beta"],
        }
    )
    settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
    with TestClient(create_app(settings=settings, wiki_client=symmetric_wiki)) as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws2,
        ):
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "rv-1"})
            _drain_until(ws1, lambda m: m["type"] == "room_state")
            ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "rv-2"})
            _drain_until(ws2, lambda m: m["type"] == "room_state")
            _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 2)

            ws1.send_json({"type": "host_assign_teams"})
            _drain_until(ws1, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
            _drain_until(ws2, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
            ws1.send_json({"type": "host_confirm_teams"})
            st1 = _drain_until(ws1, lambda m: m["phase"] == "PAGE_PICK")[-1]
            _drain_until(ws2, lambda m: m["phase"] == "PAGE_PICK")

            ws1.send_json({"type": "pick_page", "title": "Alpha"})
            ws2.send_json({"type": "pick_page", "title": "Beta"})
            st_race_1 = _drain_until(ws1, lambda m: m.get("phase") == "RACING")[-1]
            _drain_until(ws1, lambda m: m["type"] == "own_article")
            _drain_until(ws2, lambda m: m["type"] == "own_article")

            target_title = st_race_1["target_title"]

            ws_a = ws1 if st1["self"]["team_id"] == "A" else ws2
            ws_b = ws2 if ws_a is ws1 else ws1

            # Team A moves Start -> Bridge (L1); Team B moves Start -> Detour (L2)
            ws_a.send_json({"type": "navigate", "expected_node_id": "A_n0", "link_id": "L1"})
            art_a1 = _drain_until(
                ws_a, lambda m: m["type"] == "own_article" and m["node_id"] == "A_n1"
            )[-1]
            st_b_mid = _drain_until(
                ws_b,
                lambda m: m["type"] == "room_state" and len(m["teams"]["A"]["nodes"]) == 2,
            )[-1]
            # While racing, Team B must NOT see Team A's intermediate node title
            a_mid = next(n for n in st_b_mid["teams"]["A"]["nodes"] if n["depth"] == 1)
            assert a_mid["display_title"] is None

            ws_b.send_json({"type": "navigate", "expected_node_id": "B_n0", "link_id": "L2"})
            _drain_until(ws_b, lambda m: m["type"] == "own_article" and m["node_id"] == "B_n1")
            _drain_until(
                ws_a,
                lambda m: m["type"] == "room_state" and len(m["teams"]["B"]["nodes"]) == 2,
            )

            # Team A reaches Target from Bridge -> WINNER_DECLARED
            win_link = next(
                item["link_id"]
                for sec in art_a1["link_sections"]
                for item in sec["links"]
                if item["target_title"] == target_title
            )
            ws_a.send_json({"type": "navigate", "expected_node_id": "A_n1", "link_id": win_link})
            st_a_win = _drain_until(ws_a, lambda m: m.get("phase") == "WINNER_DECLARED")[-1]
            st_b_win = _drain_until(ws_b, lambda m: m.get("phase") == "WINNER_DECLARED")[-1]

            # Winner (Team A) immediately sees Team B's intermediate node title
            b_mid_for_a = next(n for n in st_a_win["teams"]["B"]["nodes"] if n["depth"] == 1)
            assert b_mid_for_a["display_title"] == "Detour"
            # Runner-up (Team B) still sees None for Team A's intermediate node until REVEAL
            a_mid_for_b = next(n for n in st_b_win["teams"]["A"]["nodes"] if n["depth"] == 1)
            assert a_mid_for_b["display_title"] is None

            # Runner-up chooses Reveal -> BOTH teams see all titles & dwell timestamps
            ws_b.send_json({"type": "runner_up_action", "action": "reveal"})
            st_b_rev = _drain_until(ws_b, lambda m: m.get("phase") == "REVEAL")[-1]
            a_mid_rev = next(n for n in st_b_rev["teams"]["A"]["nodes"] if n["depth"] == 1)
            assert a_mid_rev["display_title"] == "Bridge"
            assert a_mid_rev["left_at_ms"] is not None
            assert a_mid_rev["source_url"].startswith("https://en.wikipedia.org/wiki/")


def test_ws_viewer_suggest_link_team_privacy_and_stale_noop() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws2,
            client.websocket_connect(f"/ws/{code}") as ws3,
        ):
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "sg-1"})
            _drain_until(ws1, lambda m: m["type"] == "room_state")
            ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "sg-2"})
            _drain_until(ws2, lambda m: m["type"] == "room_state")
            ws3.send_json({"type": "join", "nickname": "Cara", "client_token": "sg-3"})
            _drain_until(ws1, lambda m: m["type"] == "room_state" and len(m["players"]) == 3)
            _drain_until(ws2, lambda m: m["type"] == "room_state" and len(m["players"]) == 3)
            _drain_until(ws3, lambda m: m["type"] == "room_state" and len(m["players"]) == 3)

            ws1.send_json({"type": "host_assign_teams"})
            _drain_until(ws1, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
            _drain_until(ws2, lambda m: m["phase"] == "TEAM_ASSIGNMENT")
            _drain_until(ws3, lambda m: m["phase"] == "TEAM_ASSIGNMENT")

            ws1.send_json({"type": "host_confirm_teams"})
            st1 = _drain_until(ws1, lambda m: m["phase"] == "PAGE_PICK")[-1]
            st2 = _drain_until(ws2, lambda m: m["phase"] == "PAGE_PICK")[-1]
            st3 = _drain_until(ws3, lambda m: m["phase"] == "PAGE_PICK")[-1]

            sockets = [(ws1, st1["self"]), (ws2, st2["self"]), (ws3, st3["self"])]
            team_a = [(w, s) for w, s in sockets if s["team_id"] == "A"]
            team_b = [(w, s) for w, s in sockets if s["team_id"] == "B"]
            duo, opp = (team_a, team_b) if len(team_a) == 2 else (team_b, team_a)
            duo_drv_ws, _ = next((w, s) for w, s in duo if s["is_driver"])
            duo_view_ws, duo_view_self = next((w, s) for w, s in duo if not s["is_driver"])
            opp_drv_ws, _ = opp[0]

            duo_drv_ws.send_json({"type": "pick_page", "title": "Roger Federer"})
            opp_drv_ws.send_json({"type": "pick_page", "title": "Banana"})
            duo_art = _drain_until(duo_drv_ws, lambda m: m["type"] == "own_article")[-1]
            _drain_until(duo_view_ws, lambda m: m["type"] == "own_article")
            opp_art = _drain_until(opp_drv_ws, lambda m: m["type"] == "own_article")[-1]

            # Stale expected_node_id (distinct link_id L2) is a silent no-op (zero frames emitted)
            duo_view_ws.send_json(
                {"type": "suggest_link", "expected_node_id": "STALE_NODE", "link_id": "L2"}
            )
            # Active node suggestion (L1) reaches duo Viewer & Driver ONLY (drain sender first)
            duo_view_ws.send_json(
                {"type": "suggest_link", "expected_node_id": duo_art["node_id"], "link_id": "L1"}
            )
            view_frames = _drain_until(duo_view_ws, lambda m: m["type"] == "teammate_link_ping")
            drv_frames = _drain_until(duo_drv_ws, lambda m: m["type"] == "teammate_link_ping")
            assert len(view_frames) == 1
            assert len(drv_frames) == 1
            view_ping = view_frames[0]
            drv_ping = drv_frames[0]
            assert drv_ping["ping"]["suggested_by"] == duo_view_self["nickname"]
            assert drv_ping["ping"]["nav_link_id"] == "L1"
            assert view_ping["ping"]["nav_link_id"] == "L1"
            assert [s["nav_link_id"] for s in drv_ping["suggestions"]] == ["L1"]

            # Sentinel opponent move proves ZERO teammate_link_ping leaked to opponent
            opp_drv_ws.send_json(
                {"type": "navigate", "expected_node_id": opp_art["node_id"], "link_id": "L1"}
            )
            opp_msgs = _drain_until(
                opp_drv_ws,
                lambda m: m["type"] == "own_article" and m["node_id"] != opp_art["node_id"],
            )
            assert not any(m["type"] == "teammate_link_ping" for m in opp_msgs)


def test_driver_draft_pick_is_team_private_and_clears_on_lock() -> None:
    """Driver draft picks broadcast to teammates only, reject viewers, and clear on lock."""
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws2,
            client.websocket_connect(f"/ws/{code}") as ws3,
            client.websocket_connect(f"/ws/{code}") as ws4,
        ):
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "dp-1"})
            _drain_until(ws1, lambda m: m["type"] == "room_state")
            ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "dp-2"})
            _drain_until(ws2, lambda m: m["type"] == "room_state")
            ws3.send_json({"type": "join", "nickname": "Cara", "client_token": "dp-3"})
            _drain_until(ws3, lambda m: m["type"] == "room_state")
            ws4.send_json({"type": "join", "nickname": "Dan", "client_token": "dp-4"})
            for sock in (ws1, ws2, ws3, ws4):
                _drain_until(sock, lambda m: m["type"] == "room_state" and len(m["players"]) == 4)

            ws1.send_json({"type": "host_assign_teams"})
            for sock in (ws1, ws2, ws3, ws4):
                _drain_until(sock, lambda m: m["phase"] == "TEAM_ASSIGNMENT")

            ws1.send_json({"type": "host_confirm_teams"})
            st1 = _drain_until(ws1, lambda m: m["phase"] == "PAGE_PICK")[-1]
            st2 = _drain_until(ws2, lambda m: m["phase"] == "PAGE_PICK")[-1]
            st3 = _drain_until(ws3, lambda m: m["phase"] == "PAGE_PICK")[-1]
            st4 = _drain_until(ws4, lambda m: m["phase"] == "PAGE_PICK")[-1]

            sockets = [
                (ws1, st1["self"], "dp-1"),
                (ws2, st2["self"], "dp-2"),
                (ws3, st3["self"], "dp-3"),
                (ws4, st4["self"], "dp-4"),
            ]
            team_a = [(w, s, t) for w, s, t in sockets if s["team_id"] == "A"]
            team_b = [(w, s, t) for w, s, t in sockets if s["team_id"] == "B"]
            # Pick the 2-player team without the Host so reconnecting its Viewer never ends the room
            duo, opp = (
                (team_a, team_b)
                if all(not s["is_host"] for _, s, _ in team_a)
                else (team_b, team_a)
            )
            duo_drv_ws, duo_drv_self, _ = next((w, s, t) for w, s, t in duo if s["is_driver"])
            duo_view_ws, duo_view_self, duo_view_tok = next(
                (w, s, t) for w, s, t in duo if not s["is_driver"]
            )
            assert duo_view_self["is_host"] is False
            opp_drv_ws, opp_drv_self, _ = next((w, s, t) for w, s, t in opp if s["is_driver"])
            duo_tid = duo_drv_self["team_id"]
            opp_tid = opp_drv_self["team_id"]

            # Viewer cannot send pick_draft
            duo_view_ws.send_json({"type": "pick_draft", "title": "Banana"})
            err = duo_view_ws.receive_json()
            assert err["type"] == "error"
            assert err["code"] == "NOT_DRIVER"

            # Driver broadcasts draft pick -> teammate Viewer receives it in room_state
            duo_drv_ws.send_json({"type": "pick_draft", "title": "  Closed-loop   controller  "})
            view_state = _drain_until(
                duo_view_ws,
                lambda m: (
                    m["type"] == "room_state"
                    and m["teams"][duo_tid]["draft_pick_title"] == "Closed-loop controller"
                ),
            )[-1]
            assert view_state["teams"][opp_tid]["draft_pick_title"] is None

            # Reconnecting non-host teammate immediately sees current draft_pick_title
            with client.websocket_connect(f"/ws/{code}") as reconnect_ws:
                reconnect_ws.send_json(
                    {
                        "type": "join",
                        "nickname": "ReconnectIgnored",
                        "client_token": duo_view_tok,
                    }
                )
                resynced = _drain_until(reconnect_ws, lambda m: m["type"] == "room_state")[-1]
                assert resynced["teams"][duo_tid]["draft_pick_title"] == "Closed-loop controller"
                opp_during_draft = _drain_until(opp_drv_ws, lambda m: m["type"] == "room_state")[-1]
                assert opp_during_draft["teams"][duo_tid]["draft_pick_title"] is None

            # Reconnect back on duo_view_ws2 for subsequent checks
            with client.websocket_connect(f"/ws/{code}") as duo_view_ws2:
                duo_view_ws2.send_json(
                    {"type": "join", "nickname": "Rejoin", "client_token": duo_view_tok}
                )
                _drain_until(duo_view_ws2, lambda m: m["type"] == "room_state")

                # Whitespace-only draft clears draft_pick_title to None
                duo_drv_ws.send_json({"type": "pick_draft", "title": "   "})
                cleared = _drain_until(
                    duo_view_ws2,
                    lambda m: (
                        m["type"] == "room_state"
                        and m["teams"][duo_tid]["draft_pick_title"] is None
                    ),
                )[-1]
                assert cleared["teams"][duo_tid]["draft_pick_title"] is None

                # Set another draft, then lock in duo BEFORE rival locks in
                duo_drv_ws.send_json({"type": "pick_draft", "title": "Newton's laws"})
                _drain_until(
                    duo_view_ws2,
                    lambda m: (
                        m["type"] == "room_state"
                        and m["teams"][duo_tid]["draft_pick_title"] == "Newton's laws"
                    ),
                )

                duo_drv_ws.send_json({"type": "pick_page", "title": "Roger Federer"})
                locked_view = _drain_until(
                    duo_view_ws2,
                    lambda m: m["type"] == "room_state" and m["teams"][duo_tid]["has_picked"],
                )[-1]
                assert locked_view["phase"] == "PAGE_PICK"
                assert locked_view["teams"][duo_tid]["draft_pick_title"] is None

                # Post-lock pick_draft must be ignored (cannot resurrect draft_pick_title)
                duo_drv_ws.send_json({"type": "pick_draft", "title": "Stale After Lock"})
                with client.websocket_connect(f"/ws/{code}") as probe_ws:
                    probe_ws.send_json(
                        {"type": "join", "nickname": "Probe", "client_token": duo_view_tok}
                    )
                    probed = _drain_until(probe_ws, lambda m: m["type"] == "room_state")[-1]
                    assert probed["teams"][duo_tid]["has_picked"] is True
                    assert probed["teams"][duo_tid]["draft_pick_title"] is None

                # Rival team locks in -> race starts with zero draft leak
                opp_drv_ws.send_json({"type": "pick_page", "title": "Banana"})
                opp_state = _drain_until(
                    opp_drv_ws,
                    lambda m: m["type"] == "room_state" and m["phase"] == "RACING",
                )[-1]
                assert opp_state["teams"][duo_tid]["draft_pick_title"] is None


def test_ws_own_article_includes_term_count_on_all_section_links() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "solo"}).json()["room_code"]
        with client.websocket_connect(f"/ws/{code}") as ws:
            ws.send_json({"type": "join", "nickname": "SoloRacer", "client_token": "tok-solo-tm"})
            _drain_until(ws, lambda m: m["type"] == "room_state")
            ws.send_json(
                {
                    "type": "pick_page",
                    "start_title": "Roger Federer",
                    "target_title": "Banana",
                }
            )
            article_msg = _drain_until(ws, lambda m: m["type"] == "own_article")[-1]
            sections = article_msg["link_sections"]
            assert len(sections) >= 1
            for section in sections:
                for item in section["links"]:
                    assert "term_count" in item
                    assert isinstance(item["term_count"], int)
                    assert item["term_count"] >= 1
