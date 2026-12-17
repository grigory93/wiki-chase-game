"""Security and hardening tests: headers, forged navigation rejection, and zero-leak checks."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from tests.fakes import FakeWikiClient
from wiki_chase.config import Settings
from wiki_chase.main import create_app


def _make_client() -> TestClient:
    settings = Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1)
    app = create_app(settings=settings, wiki_client=FakeWikiClient())
    return TestClient(app)


def test_security_headers_present_on_http_responses() -> None:
    with _make_client() as client:
        resp = client.get("/")
        assert resp.status_code == 200
        csp = resp.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "style-src 'self'" in csp
        assert "img-src 'self' https://upload.wikimedia.org" in csp
        assert "connect-src 'self'" in csp
        assert "object-src 'none'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "unsafe-inline" not in csp
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "no-referrer"

        fav = client.get("/favicon.ico")
        assert fav.status_code == 200
        assert fav.headers.get("content-type", "").startswith("image/svg+xml")
        assert "<svg" in fav.text
        assert "default-src 'self'" in fav.headers.get("content-security-policy", "")


def test_versioned_assets_are_immutable_and_pages_revalidate() -> None:
    import re

    with _make_client() as client:
        page = client.get("/room/ABC123")
        assert page.headers.get("cache-control") == "no-cache"
        match = re.search(r'src="(/assets/[0-9a-f]{12}/js/app\.js)"', page.text)
        assert match is not None
        app_js = client.get(match.group(1))
        assert app_js.status_code == 200
        assert "immutable" in app_js.headers.get("cache-control", "")
        # Relative ES module imports resolve inside the same versioned path
        base = match.group(1).rsplit("/", 1)[0]
        for module in (
            "race.js",
            "trace.js",
            "link_nav.js",
            "target_matches.js",
            "previews.js",
            "session.js",
            "celebration.js",
            "access_gate.js",
        ):
            assert client.get(f"{base}/{module}").status_code == 200
        legacy = client.get("/static/js/app.js")
        assert legacy.status_code == 200
        assert legacy.headers.get("cache-control") == "no-cache"


def test_non_ascii_client_token_rejected_without_locking_out_room() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as bad_ws,
            client.websocket_connect(f"/ws/{code}") as good_ws,
        ):
            bad_ws.send_json({"type": "join", "nickname": "BadTok", "client_token": "tok-π-🚀"})
            err = bad_ws.receive_json()
            assert err["type"] == "error"
            assert err["code"] == "INVALID_TOKEN"

            # Subsequent ASCII token player can still join cleanly without TypeError lockout
            good_ws.send_json({"type": "join", "nickname": "Alice", "client_token": "ascii-tok-1"})
            joined = good_ws.receive_json()
            assert joined["type"] == "room_state"
            assert joined["self"]["nickname"] == "Alice"


def test_no_spectator_role_and_forged_target_is_ignored() -> None:
    with _make_client() as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]

        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws2,
        ):
            # Even if a client sends extra role="spectator", it is treated as a normal player
            ws1.send_json(
                {
                    "type": "join",
                    "nickname": "Alice",
                    "client_token": "t-1",
                    "role": "spectator",
                }
            )
            state1 = ws1.receive_json()
            assert state1["type"] == "room_state"
            # Client tokens must never be exposed in room_state
            assert "t-1" not in json.dumps(state1)

            ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "t-2"})
            ws1.receive_json()
            ws2.receive_json()

            ws1.send_json({"type": "host_assign_teams"})
            ws1.receive_json()
            ws2.receive_json()

            ws1.send_json({"type": "host_confirm_teams"})
            ws1.receive_json()
            ws2.receive_json()

            ws1.send_json({"type": "pick_page", "title": "Roger Federer"})
            ws1.receive_json()
            ws2.receive_json()

            ws2.send_json({"type": "pick_page", "title": "Banana"})
            # Wait for own_article on ws1
            own1 = None
            for _ in range(20):
                msg = ws1.receive_json()
                if msg["type"] == "own_article":
                    own1 = msg
                    break
            assert own1 is not None

            # Tampered client tries to teleport directly to "Banana" with invalid link_id
            ws1.send_json(
                {
                    "type": "navigate",
                    "expected_node_id": own1["node_id"],
                    "link_id": "FORGED_LINK",
                    "target_title": "Banana",
                }
            )
            err = None
            for _ in range(10):
                msg = ws1.receive_json()
                if msg["type"] == "error":
                    err = msg
                    break
            assert err is not None
            assert err["code"] == "INVALID_LINK"


def test_structured_error_responses_do_not_leak_internals() -> None:
    with _make_client() as client:
        bad = client.post("/api/rooms", json={"mode": "invalid_mode"})
        assert bad.status_code == 422
        body = bad.json()
        assert "error" in body
        assert body["error"]["code"] == "VALIDATION_ERROR"
        assert "Traceback" not in json.dumps(body)


def test_duplicate_join_rejected_and_non_host_play_again_does_not_cancel_countdown() -> None:
    settings = Settings(countdown_seconds=1, min_outgoing_links=1, min_incoming_links=1)
    app = create_app(settings=settings, wiki_client=FakeWikiClient())
    with TestClient(app) as client:
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{code}") as ws1,
            client.websocket_connect(f"/ws/{code}") as ws2,
        ):
            ws1.send_json({"type": "join", "nickname": "Alice", "client_token": "t-1"})
            ws1.receive_json()

            # Duplicate join on same WS must be rejected
            ws1.send_json({"type": "join", "nickname": "Impostor", "client_token": "t-99"})
            dup_err = ws1.receive_json()
            assert dup_err["type"] == "error"
            assert dup_err["code"] == "ALREADY_JOINED"

            ws2.send_json({"type": "join", "nickname": "Bob", "client_token": "t-2"})
            ws1.receive_json()
            ws2.receive_json()

            ws1.send_json({"type": "host_assign_teams"})
            ws1.receive_json()
            ws2.receive_json()
            ws1.send_json({"type": "host_confirm_teams"})
            ws1.receive_json()
            ws2.receive_json()

            ws1.send_json({"type": "pick_page", "title": "Roger Federer"})
            ws1.receive_json()
            ws2.receive_json()
            ws2.send_json({"type": "pick_page", "title": "Banana"})
            ws1.receive_json()
            ws2.receive_json()

            # Non-host sends host_play_again during COUNTDOWN -> rejected, countdown still completes
            ws2.send_json({"type": "host_play_again"})
            err = ws2.receive_json()
            assert err["type"] == "error"
            assert err["code"] == "NOT_HOST"

            # Race still transitions cleanly to RACING after 1s countdown
            got_racing = False
            for _ in range(10):
                msg = ws1.receive_json()
                if msg.get("type") == "room_state" and msg.get("phase") == "RACING":
                    got_racing = True
                    break
            assert got_racing is True


def test_ws_origin_check_rate_limiting_room_xss_and_session_storage_only() -> None:
    from pathlib import Path

    with _make_client() as client:
        # Room code XSS sanitization
        xss_page = client.get("/room/%3Cimg%20onerror=alert(1)%3E")
        assert xss_page.status_code == 200
        assert "<img" not in xss_page.text
        assert "onerror=" not in xss_page.text

        # WebSocket Origin mismatch rejected with 1008
        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        import pytest
        from starlette.websockets import WebSocketDisconnect

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(
                f"/ws/{code}",
                headers={"origin": "https://evil.example"},
            ) as bad_ws:
                bad_ws.receive_json()
        assert exc_info.value.code == 1008

        # Rate limit on POST /api/rooms (30/min -> 31st returns 429)
        for _ in range(29):
            assert client.post("/api/rooms", json={"mode": "two_team"}).status_code == 201
        limited = client.post("/api/rooms", json={"mode": "two_team"})
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMITED"

    # Frontend uses sessionStorage only and obeys strict CSP (no inline style or data: URI)
    import re

    base_dir = Path(__file__).resolve().parent.parent / "src" / "wiki_chase"
    js_files = sorted((base_dir / "static" / "js").glob("*.js"))
    css_files = sorted((base_dir / "static" / "css").glob("*.css"))
    svg_files = sorted((base_dir / "static").glob("*.svg"))
    tpl_files = sorted((base_dir / "templates").glob("*.html"))
    assert len(js_files) >= 5
    assert len(css_files) >= 1
    assert len(svg_files) >= 1
    assert len(tpl_files) >= 2

    for js_file in js_files:
        content = js_file.read_text(encoding="utf-8")
        assert "localStorage" not in content, f"Forbidden localStorage in {js_file.name}"
        assert not re.search(r"\.style\b", content), f"Forbidden .style mutation in {js_file.name}"
        assert not re.search(r'setAttribute\(\s*["\']style["\']', content, flags=re.IGNORECASE), (
            f"Forbidden setAttribute(style) in {js_file.name}"
        )

    for css_file in css_files:
        css_text = css_file.read_text(encoding="utf-8").lower()
        assert "data:" not in css_text, f"CSP-incompatible data: URI in {css_file.name}"

    for svg_file in svg_files:
        svg_text = svg_file.read_text(encoding="utf-8").lower()
        assert "<script" not in svg_text, f"Forbidden script in {svg_file.name}"
        assert not re.search(r"\bstyle\s*=", svg_text), f"Inline style in {svg_file.name}"

    for tpl_file in tpl_files:
        tpl_text = tpl_file.read_text(encoding="utf-8").lower()
        assert not re.search(r"\bstyle\s*=", tpl_text), (
            f"CSP-incompatible inline style in {tpl_file.name}"
        )


def test_frontend_js_modules_have_valid_es_syntax() -> None:
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node binary not available in PATH")

    js_dir = Path(__file__).resolve().parent.parent / "src" / "wiki_chase" / "static" / "js"
    js_files = sorted(js_dir.glob("*.js"))
    assert len(js_files) >= 5
    for js_file in js_files:
        proc = subprocess.run(  # noqa: S603
            [node_bin, "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Syntax error in {js_file.name}: {proc.stderr}"

    # Unit-check safeWikimediaThumbUrl & safeWikiUrl URL guards directly in Node
    previews_url = (js_dir / "previews.js").as_uri()
    script = (
        f"import {{ safeWikimediaThumbUrl }} from {json.dumps(previews_url)};"
        "const ok = safeWikimediaThumbUrl('https://upload.wikimedia.org/wikipedia/a.jpg');"
        "if (!ok) process.exit(1);"
        "for (const bad of ["
        "'https://user:pass@upload.wikimedia.org/a.jpg',"
        "'https://upload.wikimedia.org/',"
        "'https://upload.wikimedia.org/a/../b.jpg',"
        "'https://upload.wikimedia.org:444/a.jpg',"
        "'http://upload.wikimedia.org/a.jpg',"
        "'https://evil.example/a.jpg'"
        "]) { if (safeWikimediaThumbUrl(bad) !== null) process.exit(2); }"
    )
    unit_proc = subprocess.run(  # noqa: S603
        [node_bin, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert unit_proc.returncode == 0, f"safeWikimediaThumbUrl check failed: {unit_proc.stderr}"

    # Unit-check parseTargetWords (stop words, clitics, combining marks, fallback, dedup) in Node
    matches_url = (js_dir / "target_matches.js").as_uri()
    matches_script = (
        'import assert from "node:assert/strict";'
        f"import {{ parseTargetWords }} from {json.dumps(matches_url)};"
        'assert.deepEqual(parseTargetWords("Closed-loop controller"), '
        '["closed", "loop", "controller"]);'
        'assert.deepEqual(parseTargetWords("Battle of the Bulge (1944)"), '
        '["battle", "bulge", "1944"]);'
        'assert.deepEqual(parseTargetWords("Newton\'s laws of motion"), '
        '["newton", "laws", "motion"]);'
        'assert.deepEqual(parseTargetWords("Rubik\u2019s Cube"), ["rubik", "cube"]);'
        'assert.deepEqual(parseTargetWords("Vitamin C"), ["vitamin", "c"]);'
        'assert.deepEqual(parseTargetWords("Cafe\u0301 society"), ["cafe\u0301", "society"]);'
        'assert.deepEqual(parseTargetWords("It"), ["it"]);'
        'assert.deepEqual(parseTargetWords("Loop-de-loop"), ["loop", "de"]);'
        'assert.deepEqual(parseTargetWords("   "), []);'
    )
    matches_proc = subprocess.run(  # noqa: S603
        [node_bin, "--input-type=module", "-e", matches_script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert matches_proc.returncode == 0, f"parseTargetWords check failed: {matches_proc.stderr}"

    # Unit-check extractFragmentAccessCode & hasCodeFragment in Node (including malformed %ZZ)
    gate_js_url = (js_dir / "access_gate.js").as_uri()
    gate_script = (
        'import assert from "node:assert/strict";'
        f"import {{ extractFragmentAccessCode, hasCodeFragment }} from {json.dumps(gate_js_url)};"
        'assert.equal(hasCodeFragment("#gate-main"), false);'
        'assert.equal(extractFragmentAccessCode("#gate-main"), null);'
        'assert.equal(hasCodeFragment(""), false);'
        'assert.equal(extractFragmentAccessCode("#code=my%2Bsecret-123"), "my+secret-123");'
        'assert.equal(extractFragmentAccessCode("#foo=1&code=pass%20phrase"), "pass phrase");'
        'assert.equal(hasCodeFragment("#code="), true);'
        'assert.equal(extractFragmentAccessCode("#code="), null);'
        'assert.equal(hasCodeFragment("#code=%E0%A4%A"), true);'
        'assert.equal(typeof extractFragmentAccessCode("#code=%E0%A4%A"), "string");'
    )
    gate_proc = subprocess.run(  # noqa: S603
        [node_bin, "--input-type=module", "-e", gate_script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert gate_proc.returncode == 0, f"access_gate.js check failed: {gate_proc.stderr}"


def test_ignore_files_and_secret_scanner_block_terraform_state_and_tokens(
    tmp_path: object,
) -> None:
    import shutil
    import subprocess
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    repo_root = Path(__file__).resolve().parent.parent
    bash_bin = shutil.which("bash")
    assert bash_bin is not None

    required_ignore_patterns = (
        ".terraform/",
        "*.tfstate",
        "*.tfstate.*",
        "tfplan",
        "tfdestroy",
        "*.tfvars",
        "*.tfvars.json",
        "*.pem",
        "*.key",
        "*credentials*.json",
        "*service-account*.json",
    )
    for ignore_name in (".gitignore", ".dockerignore", ".gcloudignore"):
        lines = {
            line.strip()
            for line in (repo_root / ignore_name).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for pattern in required_ignore_patterns:
            assert pattern in lines, f"{ignore_name} is missing required pattern {pattern!r}"

    common_sh = repo_root / "scripts" / "gcp" / "common.sh"

    def run_scan(target_dir: Path) -> subprocess.CompletedProcess[str]:
        cmd = (
            f"source {json.dumps(str(common_sh))} "
            f"&& REPO_ROOT={json.dumps(str(target_dir))} "
            "&& scan_for_secrets"
        )
        return subprocess.run(  # noqa: S603
            [bash_bin, "-c", cmd],
            capture_output=True,
            text=True,
            check=False,
        )

    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    (clean_dir / ".env.example").write_text("FOO=bar\n", encoding="utf-8")
    (clean_dir / "app.py").write_text("print('ok')\n", encoding="utf-8")
    assert run_scan(clean_dir).returncode == 0

    # Depth 5 nested Terraform state file (must not be missed by -maxdepth truncation)
    tfstate_dir = tmp_path / "tfstate_case"
    nested_tf = tfstate_dir / "infra" / "terraform" / "terraform.tfstate.d" / "prod"
    nested_tf.mkdir(parents=True)
    (nested_tf / "terraform.tfstate").write_text('{"version": 4}\n', encoding="utf-8")
    assert run_scan(tfstate_dir).returncode != 0

    # Depth 5 nested .pem private key file
    pem_dir = tmp_path / "pem_case"
    nested_pem = pem_dir / "src" / "a" / "b" / "c"
    nested_pem.mkdir(parents=True)
    (nested_pem / "tls.pem").write_text("placeholder\n", encoding="utf-8")
    assert run_scan(pem_dir).returncode != 0

    # Google OAuth access token (joined dynamically so AST constant folding never embeds a literal)
    oauth_dir = tmp_path / "oauth_case"
    oauth_dir.mkdir()
    fake_oauth = "".join(["ya", "29.", "a0AfH6SM", "x" * 28])
    (oauth_dir / "leak.txt").write_text(f"TOKEN={fake_oauth}\n", encoding="utf-8")
    assert run_scan(oauth_dir).returncode != 0

    # Fine-grained GitHub PAT with underscore separator
    pat_dir = tmp_path / "pat_case"
    pat_dir.mkdir()
    fake_pat = "".join(["github", "_pat_", "A" * 22, "_", "b" * 59])
    (pat_dir / "leak.txt").write_text(f"GH={fake_pat}\n", encoding="utf-8")
    assert run_scan(pat_dir).returncode != 0
