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
            "chess_clock.js",
            "chess_hud.js",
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
    session_js_url = (js_dir / "session.js").as_uri()
    gate_script = (
        'import assert from "node:assert/strict";'
        f"import {{ extractFragmentAccessCode, hasCodeFragment, runBrowserFragmentUnlock }} "
        f"from {json.dumps(gate_js_url)};"
        f"import {{ scrubCodeFromLocation }} from {json.dumps(session_js_url)};"
        'assert.equal(hasCodeFragment("#gate-main"), false);'
        'assert.equal(extractFragmentAccessCode("#gate-main"), null);'
        'assert.equal(hasCodeFragment(""), false);'
        'assert.equal(extractFragmentAccessCode("#code=my%2Bsecret-123"), "my+secret-123");'
        'assert.equal(extractFragmentAccessCode("#code=alpha+beta"), "alpha+beta");'
        'assert.equal(extractFragmentAccessCode("#%63ode=pct-key-1"), "pct-key-1");'
        'assert.equal(extractFragmentAccessCode("#CODE=UpperCase-1"), "UpperCase-1");'
        'assert.equal(extractFragmentAccessCode("#foo=1&code=pass%20phrase"), "pass phrase");'
        'assert.equal(hasCodeFragment("#code="), true);'
        'assert.equal(extractFragmentAccessCode("#code="), null);'
        'assert.equal(hasCodeFragment("#code=%E0%A4%A"), true);'
        'assert.equal(typeof extractFragmentAccessCode("#code=%E0%A4%A"), "string");'
        # Shared scrubCodeFromLocation preserves %20 and valueless flags verbatim
        "let scrubbed = null;"
        "scrubCodeFromLocation({"
        '  location: { pathname: "/", search: "?keep=a%20b&%63ode=sec&flag", hash: "#CODE=x&s=1" },'
        "  history: { replaceState: (_s, _t, u) => { scrubbed = u; } },"
        "});"
        'assert.equal(scrubbed, "/?keep=a%20b&flag#s=1");'
        # Mock DOM test for runBrowserFragmentUnlock() on both / and /access/unlock
        "let replacedUrl = null; let redirectedTo = null; let fetchCalls = 0;"
        'const btn = { disabled: false, textContent: "Continue" };'
        'const err = { hidden: true, textContent: "" };'
        "globalThis.window = {"
        '  location: { pathname: "/access/unlock", search: "?code=legacy&keep=1",'
        '    hash: "#CODE=valid+pass", replace: (u) => { redirectedTo = u; } },'
        "  history: { replaceState: (_s, _t, u) => { replacedUrl = u; } },"
        "};"
        "globalThis.document = {"
        '  body: { dataset: { gateMode: "passcode" } },'
        '  getElementById: (id) => (id === "access-unlock-btn" ? btn '
        ': id === "access-gate-error" ? err : null),'
        "};"
        "globalThis.fetch = async (_u, opts) => {"
        "  fetchCalls += 1;"
        '  assert.equal(JSON.parse(opts.body).code, "valid+pass");'
        "  return { ok: true, json: async () => ({ unlocked: true }) };"
        "};"
        "await runBrowserFragmentUnlock();"
        'assert.equal(replacedUrl, "/access/unlock?keep=1");'
        "assert.equal(fetchCalls, 1);"
        'assert.equal(redirectedTo, "/");'
        "assert.equal(btn.disabled, true);"
        # Non-passcode 404 gate scrubs URL without calling fetch
        "fetchCalls = 0; replacedUrl = null;"
        'globalThis.window.location = { pathname: "/room/DEAD99", search: "", '
        'hash: "#code=secret", replace: () => {} };'
        'globalThis.document.body.dataset.gateMode = "room_not_found";'
        "await runBrowserFragmentUnlock();"
        'assert.equal(replacedUrl, "/room/DEAD99");'
        "assert.equal(fetchCalls, 0);"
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

    import pytest
    import yaml

    assert isinstance(tmp_path, Path)
    repo_root = Path(__file__).resolve().parent.parent
    if not (repo_root / ".github").is_dir():
        pytest.skip("Repo-root CI/IaC files are excluded in .gcloudignore Cloud Build context")
    bash_bin = shutil.which("bash")
    assert bash_bin is not None

    required_ignore_patterns = (
        ".terraform/",
        "*.tfstate",
        "*.tfstate.*",
        "tfplan",
        "*.tfplan",
        "tfdestroy",
        "*.tfvars",
        "*.tfvars.json",
        "crash.log",
        "crash.*.log",
        ".envrc",
        "*.env",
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
    oauth_res = run_scan(oauth_dir)
    assert oauth_res.returncode != 0
    assert fake_oauth not in oauth_res.stderr, "Secret scanner must redact matched token values"

    # Fine-grained GitHub PAT with underscore separator + OAuth gho_ + ADC authorized_user JSON
    pat_dir = tmp_path / "pat_case"
    pat_dir.mkdir()
    fake_pat = "".join(["github", "_pat_", "A" * 22, "_", "b" * 59])
    (pat_dir / "leak.txt").write_text(f"GH={fake_pat}\n", encoding="utf-8")
    pat_res = run_scan(pat_dir)
    assert pat_res.returncode != 0
    assert fake_pat not in pat_res.stderr

    adc_dir = tmp_path / "adc_case"
    adc_dir.mkdir()
    adc_json = "".join(['{"type": "', "authorized", "_user", '"}'])
    (adc_dir / "adc.txt").write_text(adc_json + "\n", encoding="utf-8")
    assert run_scan(adc_dir).returncode != 0

    tfvars_dir = tmp_path / "tfvars_case"
    tfvars_dir.mkdir()
    (tfvars_dir / "prod.tfvars").write_text('billing_account_id = "123"\n', encoding="utf-8")
    assert run_scan(tfvars_dir).returncode != 0

    # Binary / non-UTF-8 file containing a real token must fail closed on both macOS and Linux
    bin_dir = tmp_path / "binary_case"
    bin_dir.mkdir()
    (bin_dir / "dump.bin").write_bytes(b"\xff\x00TOKEN=" + fake_oauth.encode("ascii") + b"\n")
    bin_res = run_scan(bin_dir)
    assert bin_res.returncode != 0
    assert fake_oauth not in bin_res.stderr

    # Verify cloudbuild.yaml Step 0 secret-scan script also fails closed & redacts on binary files
    cb_script = yaml.safe_load((repo_root / "cloudbuild.yaml").read_text(encoding="utf-8"))[
        "steps"
    ][0]["args"][3]
    cb_bin_res = subprocess.run(  # noqa: S603
        [bash_bin, "-euo", "pipefail", "-c", cb_script],
        cwd=bin_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cb_bin_res.returncode != 0
    assert fake_oauth not in cb_bin_res.stderr


def test_pytest_passes_inside_gcloudignore_filtered_workspace(tmp_path: object) -> None:
    """Cloud Build uploads a .gcloudignore-filtered tree; pytest must pass without CI/IaC."""
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    import pytest

    assert isinstance(tmp_path, Path)
    repo_root = Path(__file__).resolve().parent.parent
    if not (repo_root / ".gcloudignore").is_file():
        pytest.skip("Already running inside .gcloudignore-filtered workspace")

    cb_workspace = tmp_path / "cb_workspace"
    cb_workspace.mkdir()
    shutil.copy2(repo_root / "pyproject.toml", cb_workspace / "pyproject.toml")
    shutil.copytree(
        repo_root / "src",
        cb_workspace / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(
        repo_root / "tests",
        cb_workspace / "tests",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )

    res = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_security.py",
            "-k",
            "ignore_files or cicd_workflows or monitoring_alerts",
            "-q",
        ],
        cwd=cb_workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Cloud Build filtered pytest failed:\n{res.stdout}\n{res.stderr}"
    assert "3 skipped" in res.stdout


async def test_ws_register_concurrent_same_token_leaves_zero_orphan_sockets() -> None:
    import asyncio
    from typing import Any

    from wiki_chase.room_manager import RoomManager
    from wiki_chase.ws_manager import SUPERSEDED_CLOSE_CODE, RoomConnectionManager

    rm = RoomManager(
        settings=Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1),
        wiki_client=FakeWikiClient(),
    )
    wsm = RoomConnectionManager(room_manager=rm)

    class _DummyWS:
        def __init__(self) -> None:
            self.closed_codes: list[int] = []

        async def close(self, code: int = 1000) -> None:
            await asyncio.sleep(0.01)
            self.closed_codes.append(code)

    sockets: list[Any] = [_DummyWS() for _ in range(5)]
    await wsm.register("ROOM1", "p1", sockets[0])
    await asyncio.gather(*(wsm.register("ROOM1", "p1", s) for s in sockets[1:]))

    assert len(wsm._connections["ROOM1"]) == 1
    active_ws = wsm._connections["ROOM1"]["p1"]
    superseded = [s for s in sockets if s is not active_ws]
    assert len(superseded) == 4
    assert all(s.closed_codes == [SUPERSEDED_CLOSE_CODE] for s in superseded)


def test_ws_active_room_precheck_join_timeout_and_unjoined_eviction(
    monkeypatch: object,
) -> None:
    import time

    import pytest
    from starlette.websockets import WebSocketDisconnect

    import wiki_chase.ws_manager as ws_mod

    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    monkeypatch.setattr(ws_mod, "MAX_WS_UNJOINED_PER_ROOM", 2)
    monkeypatch.setattr(ws_mod, "MAX_WS_UNJOINED_GLOBAL", 4)

    settings = Settings(
        countdown_seconds=0,
        min_outgoing_links=1,
        min_incoming_links=1,
        ws_join_timeout_seconds=0.25,
        max_ws_connections_per_room=3,
    )
    app = create_app(settings=settings, wiki_client=FakeWikiClient())

    with TestClient(app) as client:
        # 1. Non-existent room rejected before accept() even when access gate is disabled
        with pytest.raises(WebSocketDisconnect) as bogus_exc:
            with client.websocket_connect("/ws/FAKE99"):
                pass
        assert bogus_exc.value.code == 1008

        code = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        code2 = client.post("/api/rooms", json={"mode": "solo"}).json()["room_code"]

        # 2. Idle unjoined socket times out after ws_join_timeout_seconds -> JOIN_TIMEOUT + 1008
        t0 = time.monotonic()
        with client.websocket_connect(f"/ws/{code}") as idle_ws:
            timeout_msg = idle_ws.receive_json()
            assert timeout_msg["type"] == "error"
            assert timeout_msg["code"] == "JOIN_TIMEOUT"
            with pytest.raises(WebSocketDisconnect) as timeout_close:
                idle_ws.receive_json()
            assert timeout_close.value.code == 1008
        assert (time.monotonic() - t0) < 1.5

        # 3. Any invalid or non-join first frame closes immediately with structured error + 1008
        for send_fn, expected_code in (
            (lambda ws: ws.send_bytes(b"\x00\x01"), "INVALID_MESSAGE"),
            (lambda ws: ws.send_json({"type": "navigate"}), "NOT_JOINED"),
            (lambda ws: ws.send_text("{bad-json"), "INVALID_MESSAGE"),
        ):
            with client.websocket_connect(f"/ws/{code}") as bad_ws:
                send_fn(bad_ws)
                err = bad_ws.receive_json()
                assert err["code"] == expected_code
                with pytest.raises(WebSocketDisconnect) as close_exc:
                    bad_ws.receive_json()
                assert close_exc.value.code == 1008

        # 4. Unjoined flood cannot block real players or 4001 duplicate-tab takeover:
        # oldest unjoined socket is evicted when MAX_WS_UNJOINED_PER_ROOM (2) is exceeded.
        with (
            client.websocket_connect(f"/ws/{code}") as unjoined_1,
            client.websocket_connect(f"/ws/{code}") as unjoined_2,
        ):
            with client.websocket_connect(f"/ws/{code}") as real_p1:
                with pytest.raises(WebSocketDisconnect) as evict_exc:
                    unjoined_1.receive_json()
                assert evict_exc.value.code == 1008

                real_p1.send_json({"type": "join", "nickname": "Alice", "client_token": "tok-1"})
                assert real_p1.receive_json()["type"] == "room_state"

                # Duplicated tab for Alice still supersedes cleanly with 4001
                with client.websocket_connect(f"/ws/{code}") as dup_p1:
                    dup_p1.send_json({"type": "join", "nickname": "Alice", "client_token": "tok-1"})
                    assert dup_p1.receive_json()["type"] == "room_state"
                    with pytest.raises(WebSocketDisconnect) as sup_exc:
                        real_p1.receive_json()
                    assert sup_exc.value.code == 4001

                    # Fill remaining joined slots up to max_ws_connections_per_room (3)
                    with (
                        client.websocket_connect(f"/ws/{code}") as p2,
                        client.websocket_connect(f"/ws/{code}") as p3,
                    ):
                        p2.send_json({"type": "join", "nickname": "Bob", "client_token": "tok-2"})
                        assert p2.receive_json()["type"] == "room_state"
                        p3.send_json({"type": "join", "nickname": "Cara", "client_token": "tok-3"})
                        assert p3.receive_json()["type"] == "room_state"

                        # unjoined_2 was evicted to keep joined + unjoined <= 3; now 3 joined = cap
                        with pytest.raises(WebSocketDisconnect):
                            unjoined_2.receive_json()

                        with pytest.raises(WebSocketDisconnect) as cap_exc:
                            with client.websocket_connect(f"/ws/{code}"):
                                pass
                        assert cap_exc.value.code == 1008

                        # Separate room code2 on the same instance remains completely unaffected!
                        with client.websocket_connect(f"/ws/{code2}") as other_ws:
                            other_ws.send_json(
                                {"type": "join", "nickname": "Solo", "client_token": "tok-solo"}
                            )
                            assert other_ws.receive_json()["type"] == "room_state"

        # 5. Global unjoined cap (4 across rooms) evicts oldest unjoined socket across rooms
        r_a = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        r_b = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        r_c = client.post("/api/rooms", json={"mode": "two_team"}).json()["room_code"]
        with (
            client.websocket_connect(f"/ws/{r_a}") as g1,
            client.websocket_connect(f"/ws/{r_a}") as _g2,
            client.websocket_connect(f"/ws/{r_b}") as _g3,
            client.websocket_connect(f"/ws/{r_b}") as _g4,
            client.websocket_connect(f"/ws/{r_c}") as g5,
        ):
            with pytest.raises(WebSocketDisconnect) as global_evict:
                g1.receive_json()
            assert global_evict.value.code == 1008
            g5.send_json({"type": "join", "nickname": "HostC", "client_token": "tok-c"})
            assert g5.receive_json()["type"] == "room_state"

        # 6. Per-IP WebSocket handshake rate limit (60/min) blocks rapid connection floods
        r_rl = client.post("/api/rooms", json={"mode": "solo"}).json()["room_code"]
        for _ in range(60):
            with client.websocket_connect(
                f"/ws/{r_rl}", headers={"x-forwarded-for": "198.51.100.77"}
            ):
                pass
        with pytest.raises(WebSocketDisconnect) as rl_exc:
            with client.websocket_connect(
                f"/ws/{r_rl}", headers={"x-forwarded-for": "198.51.100.77"}
            ):
                pass
        assert rl_exc.value.code == 1008


def test_cicd_workflows_sha_pinned_and_terraform_wif_iam_hardened() -> None:
    """Public-repo CI/CD actions must be SHA-pinned and WIF/Cloud Run IAM tightly scoped."""
    import re
    from pathlib import Path

    import pytest
    import yaml

    repo_root = Path(__file__).resolve().parents[1]
    if not (repo_root / ".github").is_dir():
        pytest.skip("Repo-root CI/IaC files are excluded in .gcloudignore Cloud Build context")
    workflows_dir = repo_root / ".github" / "workflows"
    workflow_files = sorted([*workflows_dir.glob("*.yml"), *workflows_dir.glob("*.yaml")])
    assert len(workflow_files) >= 2

    sha_pin_re = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")

    for wf_path in workflow_files:
        raw_text = wf_path.read_text(encoding="utf-8")
        assert "pull_request_target" not in raw_text, f"Forbidden trigger in {wf_path.name}"
        wf = yaml.safe_load(raw_text)
        assert isinstance(wf, dict)
        triggers = wf.get("on") or wf.get(True) or {}
        assert "pull_request_target" not in triggers

        top_perms = wf.get("permissions")
        assert top_perms != "write-all"
        assert top_perms is None or isinstance(top_perms, dict)
        for job in (wf.get("jobs") or {}).values():
            job_perms = job.get("permissions")
            assert job_perms != "write-all"
            assert job_perms is None or isinstance(job_perms, dict)

        if wf_path.name != "cd.yml":
            assert (top_perms or {}).get("id-token") is None
            for job in (wf.get("jobs") or {}).values():
                assert (job.get("permissions") or {}).get("id-token") is None

        if wf_path.name == "cd.yml":
            assert (wf.get("concurrency") or {}).get("group") == "gcp-cd-deploy"
            deploy_prod = (wf.get("jobs") or {}).get("deploy-prod") or {}
            env_cfg = deploy_prod.get("environment")
            env_name = env_cfg.get("name") if isinstance(env_cfg, dict) else env_cfg
            assert env_name == "production", "cd.yml deploy-prod must gate on production env"

        for job_name, job in (wf.get("jobs") or {}).items():
            job_uses = job.get("uses")
            if job_uses is not None and not str(job_uses).startswith("./"):
                assert sha_pin_re.match(str(job_uses)), (
                    f"Unpinned reusable workflow in {wf_path.name} ({job_name}): {job_uses}"
                )
            for step in job.get("steps") or []:
                uses = step.get("uses")
                if uses is not None:
                    assert sha_pin_re.match(uses), (
                        f"Unpinned GitHub Action in {wf_path.name} ({job_name}): {uses}"
                    )
                    if str(uses).startswith("actions/checkout@"):
                        assert (step.get("with") or {}).get("persist-credentials") is False

    dependabot_path = repo_root / ".github" / "dependabot.yml"
    assert dependabot_path.is_file(), "Missing .github/dependabot.yml for SHA-pinned action updates"
    dependabot = yaml.safe_load(dependabot_path.read_text(encoding="utf-8"))
    assert dependabot.get("version") == 2
    ecosystems = {entry.get("package-ecosystem") for entry in (dependabot.get("updates") or [])}
    assert {"github-actions", "uv", "docker"} <= ecosystems

    main_tf = (repo_root / "infra" / "terraform" / "main.tf").read_text(encoding="utf-8")
    assert '"attribute.workflow_ref"' in main_tf
    assert "assertion.ref == 'refs/heads/main'" in main_tf
    assert "assertion.ref.startsWith('refs/tags/v')" in main_tf
    assert "/.github/workflows/cd.yml@')" in main_tf

    deployer_block_match = re.search(
        r"deployer_roles\s*=\s*toset\(\[(.*?)\]\)", main_tf, flags=re.DOTALL
    )
    assert deployer_block_match is not None
    deployer_roles_block = deployer_block_match.group(1)
    assert '"roles/run.viewer"' in deployer_roles_block
    assert '"roles/run.admin"' not in deployer_roles_block
    assert 'resource "google_cloud_run_v2_service_iam_member" "deployer_staging_admin"' in main_tf
    assert 'resource "google_cloud_run_v2_service_iam_member" "deployer_prod_admin"' in main_tf

    bootstrap_sh = (repo_root / "scripts" / "gcp" / "bootstrap.sh").read_text(encoding="utf-8")
    assert "attribute.workflow_ref=assertion.workflow_ref" in bootstrap_sh
    assert "assertion.ref == 'refs/heads/main'" in bootstrap_sh
    assert "assertion.ref.startsWith('refs/tags/v')" in bootstrap_sh
    assert "/.github/workflows/cd.yml@')" in bootstrap_sh
    assert "providers update-oidc" in bootstrap_sh
    assert "gcloud run services add-iam-policy-binding" in bootstrap_sh
    assert "--quiet 2>/dev/null || true" not in bootstrap_sh


def test_monitoring_alerts_dual_env_finops_and_logging_runbook_guardrails() -> None:
    """Both prod and staging must have SRE + FinOps pinning alerts, budget IaC, and ADR 002."""
    import re
    from pathlib import Path

    import pytest

    repo_root = Path(__file__).resolve().parents[1]
    if not (repo_root / ".github").is_dir():
        pytest.skip("Repo-root CI/IaC files are excluded in .gcloudignore Cloud Build context")

    raw_spec = json.loads(
        (repo_root / "infra" / "gcp" / "monitoring" / "alert-policies.json").read_text(
            encoding="utf-8"
        )
    )
    assert isinstance(raw_spec, dict)
    services = [s["name"] for s in raw_spec["services"]]
    assert services == ["wiki-chase-game", "wiki-chase-game-staging"]
    templates = raw_spec["policyTemplates"]
    assert len(templates) == 7

    expanded = [
        json.loads(
            json.dumps(tpl)
            .replace("__SERVICE_NAME__", svc["name"])
            .replace("__ROLLBACK_ENV__", svc["env"])
        )
        for svc in raw_spec["services"]
        for tpl in templates
    ]
    assert len(expanded) == 14
    for policy in expanded:
        labels = policy.get("userLabels") or {}
        assert labels.get("created-with-google-skill") == "cloud-run-alert-configuration"
        assert "__SERVICE_NAME__" not in json.dumps(policy)
        assert "__ROLLBACK_ENV__" not in json.dumps(policy)

    names = {p["displayName"] for p in expanded}
    for svc in services:
        assert f"[Cloud Run] Traffic Surge Anomaly (>3x Baseline) - {svc}" in names
        assert (
            f"[Cloud Run] FinOps Sustained Billable Instance Pinning (>80% over 6h) - {svc}"
            in names
        )

    bootstrap_sh = (repo_root / "scripts" / "gcp" / "bootstrap.sh").read_text(encoding="utf-8")
    assert '--filter="NOT bindings.condition:*"' in bootstrap_sh
    assert "bindings.condition=None" not in bootstrap_sh
    assert 'method="PATCH"' in bootstrap_sh
    assert "updateMask=" in bootstrap_sh

    versions_tf = (repo_root / "infra" / "terraform" / "versions.tf").read_text(encoding="utf-8")
    assert re.search(r'alias\s*=\s*"billing"', versions_tf)
    assert re.search(r"user_project_override\s*=\s*true", versions_tf)

    variables_tf = (repo_root / "infra" / "terraform" / "variables.tf").read_text(encoding="utf-8")
    assert '"wiki-chase-game-staging"' in variables_tf
    assert 'variable "alert_notification_email"' in variables_tf
    assert 'variable "billing_account_id"' in variables_tf
    assert 'variable "monthly_budget_usd"' in variables_tf

    monitoring_tf = (repo_root / "infra" / "terraform" / "monitoring.tf").read_text(
        encoding="utf-8"
    )
    assert 'resource "google_monitoring_notification_channel" "email"' in monitoring_tf
    assert 'resource "google_billing_budget" "project_finops"' in monitoring_tf
    assert re.search(r"provider\s*=\s*google\.billing", monitoring_tf)
    assert "if cfg.max_instances > 1" in monitoring_tf
    assert "notification_channels = var.notification_channels" not in monitoring_tf

    assert (repo_root / "docs" / "adr" / "002-public-repo-gcp-hardening.md").is_file()


def test_chess_fog_vs_open_privacy_invariants() -> None:
    """Fog chess hides all rival titles/drafts/notes/links; Open still hides drafts/notes/links."""
    from wiki_chase.models import ChessTimeControl, ChessVisibility, GameMode, TeamId
    from wiki_chase.room_manager import RoomManager
    from wiki_chase.ws_manager import project_room_state

    pages = {
        "Start": ["SecretBridge", "OtherBridge"],
        "SecretBridge": ["Target"],
        "OtherBridge": ["Target"],
        "Target": ["Start"],
    }
    for vis in (ChessVisibility.FOG, ChessVisibility.OPEN):
        mgr = RoomManager(
            Settings(countdown_seconds=0, min_outgoing_links=1, min_incoming_links=1),
            FakeWikiClient(pages=pages),
        )
        room = mgr.create_room(
            mode=GameMode.TWO_TEAM_CHESS,
            chess_time_control=ChessTimeControl.RAPID_5_5,
            chess_visibility=vis,
        )
        p1 = mgr.join_room(room.room_code, "Alice", "tok-sec-1")
        p2 = mgr.join_room(room.room_code, "Bob", "tok-sec-2")
        mgr.assign_teams(room.room_code, p1.player_id)
        mgr.confirm_teams(
            room.room_code,
            p1.player_id,
            team_a_meeting_url="https://meet.example.com/private-a",
            team_b_meeting_url="https://meet.example.com/private-b",
            team_a_notes="TopSecretNoteA",
            team_b_notes="TopSecretNoteB",
        )
        player_by_team = {
            p1.team_id: p1,
            p2.team_id: p2,
        }
        pa = player_by_team[TeamId.A]
        pb = player_by_team[TeamId.B]
        assert pa is not None and pb is not None

        # PAGE_PICK: draft picks, meeting URLs, and notes must NEVER leak in either Fog or Open
        mgr.set_draft_pick(room.room_code, pa.player_id, "ConfidentialDraftA")
        pb_pick_proj = json.dumps(project_room_state(room, pb, mgr))
        assert "ConfidentialDraftA" not in pb_pick_proj
        assert "private-a" not in pb_pick_proj
        assert "TopSecretNoteA" not in pb_pick_proj

        # RACING: first mover steps onto SecretBridge
        import asyncio

        asyncio.run(mgr._prepare_countdown(room, "Start", "Target"))
        asyncio.run(mgr.start_race(room.room_code))
        first = room.chess_first_mover
        assert first is not None
        second = first.other
        first_player = player_by_team[first]
        second_player = player_by_team[second]
        assert first_player is not None and second_player is not None

        node_id = room.teams[first].current_node_id or ""
        start_art = room.node_articles[node_id]
        lid = next(k for k, v in start_art.link_map.items() if v == "SecretBridge")
        asyncio.run(mgr.navigate(room.room_code, first_player.player_id, node_id, lid))

        sec_proj_dict = project_room_state(room, second_player, mgr)
        sec_proj_str = json.dumps(sec_proj_dict)
        # Private team links/notes NEVER leak in either visibility
        first_note = "TopSecretNoteA" if first == TeamId.A else "TopSecretNoteB"
        first_url = "private-a" if first == TeamId.A else "private-b"
        assert first_note not in sec_proj_str
        assert first_url not in sec_proj_str

        if vis == ChessVisibility.FOG:
            assert "SecretBridge" not in sec_proj_str
            assert sec_proj_dict["chess"]["last_move"]["display_title"] is None
        else:
            assert "SecretBridge" in sec_proj_str
            assert sec_proj_dict["chess"]["last_move"]["display_title"] == "SecretBridge"
