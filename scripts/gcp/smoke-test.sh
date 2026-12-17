#!/usr/bin/env bash
# End-to-end post-deployment smoke test for Wiki Chase on Cloud Run.
# When WIKI_CHASE_ACCESS_CODE is set, verifies both access-gate enforcement
# (unauthenticated blocked, host unlock via POST /access/unlock, frictionless guest
# invite via /room/<CODE>) and core gameplay HTTP + WebSocket endpoints.

set -euo pipefail

SERVICE_URL="${1:?Usage: $0 <SERVICE_URL>}"
SERVICE_URL="${SERVICE_URL%/}"

python3 - "${SERVICE_URL}" <<'PYEOF'
import base64
import hashlib
import http.cookiejar
import json
import os
import re
import socket
import ssl
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request

base_url = sys.argv[1]
access_code = os.environ.get("WIKI_CHASE_ACCESS_CODE", "").strip()
parsed = urllib.parse.urlparse(base_url)
if parsed.scheme not in ("http", "https") or not parsed.netloc:
    raise SystemExit(f"Invalid service URL: {base_url}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def make_opener() -> tuple[urllib.request.OpenerDirector, http.cookiejar.CookieJar]:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar),
        _NoRedirect(),
    )
    return opener, jar


def http_request(
    opener: urllib.request.OpenerDirector,
    path: str,
    method: str = "GET",
    body: dict | None = None,
    extra_headers: dict[str, str] | None = None,
):
    url = f"{base_url}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json, text/html"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, raw


def ws_smoke_join(room_code: str) -> dict:
    host = parsed.hostname
    assert host is not None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    raw_sock = socket.create_connection((host, port), timeout=15)
    if parsed.scheme == "https":
        ctx = ssl.create_default_context()
        sock = ctx.wrap_socket(raw_sock, server_hostname=host)
    else:
        sock = raw_sock

    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        origin = f"{parsed.scheme}://{parsed.netloc}"
        upgrade = (
            f"GET /ws/{room_code} HTTP/1.1\r\n"
            f"Host: {parsed.netloc}\r\n"
            f"Origin: {origin}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(upgrade)

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("Socket closed during WebSocket handshake")
            buf += chunk

        header_bytes, remainder = buf.split(b"\r\n\r\n", 1)
        header_text = header_bytes.decode("iso-8859-1")
        if " 101 " not in header_text.splitlines()[0]:
            raise RuntimeError(f"WebSocket handshake failed: {header_text.splitlines()[0]}")

        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if expected_accept not in header_text:
            raise RuntimeError("Invalid Sec-WebSocket-Accept header")

        payload = json.dumps(
            {
                "type": "join",
                "nickname": "SmokeBot",
                "client_token": "smoke-test-token-1234",
            }
        ).encode("utf-8")
        mask_key = os.urandom(4)
        masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        sock.sendall(bytes(header) + mask_key + masked)

        def recv_exact(n: int) -> bytes:
            nonlocal remainder
            while len(remainder) < n:
                chunk = sock.recv(4096)
                if not chunk:
                    raise RuntimeError("Socket closed waiting for WebSocket frame")
                remainder += chunk
            out, remainder = remainder[:n], remainder[n:]
            return out

        first2 = recv_exact(2)
        opcode = first2[0] & 0x0F
        frame_len = first2[1] & 0x7F
        if frame_len == 126:
            frame_len = struct.unpack("!H", recv_exact(2))[0]
        elif frame_len == 127:
            frame_len = struct.unpack("!Q", recv_exact(8))[0]
        frame_payload = recv_exact(frame_len)
        if opcode != 0x1:
            raise RuntimeError(f"Expected text WebSocket frame (opcode 1), got {opcode}")
        return json.loads(frame_payload.decode("utf-8"))
    finally:
        sock.close()


host_opener, _ = make_opener()

# 1. /health must always be unauthenticated (Cloud Run probes & uptime checks)
status, _, body = http_request(host_opener, "/health")
assert status == 200, f"/health expected 200, got {status}"
assert json.loads(body) == {"status": "ok"}, f"Unexpected /health body: {body}"
print("[PASS] GET /health -> 200 ok (unauthenticated)")

# 2. Access gate enforcement & host unlock (when WIKI_CHASE_ACCESS_CODE is set)
if access_code:
    s_home, h_home, gate_html = http_request(host_opener, "/")
    assert s_home == 401, f"Expected unauthenticated GET / -> 401, got {s_home}"
    assert h_home.get("cache-control") == "no-store", f"Expected no-store on gate, got {h_home}"

    gate_js_match = re.search(r'(/assets/[0-9a-f]+/js/access_gate\.js)', gate_html)
    assert gate_js_match, "Gate HTML missing versioned /assets/<hash>/js/access_gate.js module"
    s_gate_js, h_gate_js, _ = http_request(host_opener, gate_js_match.group(1))
    assert s_gate_js == 200, f"Expected access_gate.js -> 200, got {s_gate_js}"
    assert "immutable" in h_gate_js.get("cache-control", ""), "Expected immutable access_gate.js"

    s_room, _, _ = http_request(host_opener, "/api/rooms", method="POST", body={"mode": "solo"})
    assert s_room == 401, f"Expected unauthenticated POST /api/rooms -> 401, got {s_room}"

    s_wiki, _, _ = http_request(host_opener, "/api/wiki/search?q=Python&limit=2")
    assert s_wiki == 401, f"Expected unauthenticated GET /api/wiki/search -> 401, got {s_wiki}"

    s_bogus, _, _ = http_request(host_opener, "/room/NOPE99")
    assert s_bogus == 404, f"Expected unauthenticated GET /room/NOPE99 -> 404, got {s_bogus}"
    print("[PASS] Access gate blocks unauthenticated /, /api/rooms, /api/wiki/*, /room/NOPE99")

    s_unlock, h_unlock, unlock_body = http_request(
        host_opener,
        "/access/unlock",
        method="POST",
        body={"code": access_code},
        extra_headers={"Origin": f"{parsed.scheme}://{parsed.netloc}"},
    )
    assert s_unlock == 200, f"POST /access/unlock expected 200, got {s_unlock}: {unlock_body}"
    assert json.loads(unlock_body) == {"unlocked": True}
    assert "wiki_chase_access=" in h_unlock.get("set-cookie", "")

    # Also verify Firefox-style form POST (Sec-Fetch-Site: same-origin + Origin: null)
    ff_opener, _ = make_opener()
    ff_req = urllib.request.Request(
        f"{base_url}/access/unlock",
        data=urllib.parse.urlencode({"code": access_code}).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Sec-Fetch-Site": "same-origin",
            "Origin": "null",
        },
        method="POST",
    )
    try:
        with ff_opener.open(ff_req, timeout=20) as ff_resp:
            ff_status = ff_resp.status
    except urllib.error.HTTPError as ff_exc:
        ff_status = ff_exc.code
    assert ff_status == 303, f"Firefox-style form POST expected 303, got {ff_status}"

    # Verify log-leaking query-string ?code= unlock is disabled by default (HTTP 400 unless
    # WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK=true is explicitly set in the smoke-test environment).
    probe_opener, _ = make_opener()
    s_query_probe, _, _ = http_request(probe_opener, "/?code=query-unlock-disabled-probe")
    allow_query_opt_in = os.environ.get("WIKI_CHASE_ALLOW_QUERY_CODE_UNLOCK", "").strip().lower()
    expected_query_status = 401 if allow_query_opt_in in ("1", "true", "yes") else 400
    assert s_query_probe == expected_query_status, (
        f"Expected GET /?code=probe -> {expected_query_status}, got {s_query_probe}"
    )
    print("[PASS] POST /access/unlock (JSON & Firefox form), access_gate.js & ?code= block verified")

# 3. Unlocked landing page & strict security headers
status, headers, html = http_request(host_opener, "/")
assert status == 200, f"/ expected 200, got {status}"
assert "Wiki Chase" in html, "Landing page missing 'Wiki Chase' title"
for required_header in (
    "content-security-policy",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "permissions-policy",
):
    assert required_header in headers, f"Missing security header: {required_header}"
assert headers["x-content-type-options"] == "nosniff"
assert headers["x-frame-options"] == "DENY"
if parsed.scheme == "https":
    assert "strict-transport-security" in headers, "Missing HSTS header on HTTPS response"
print("[PASS] GET / -> 200 + strict security headers verified")

# 4. Versioned static asset immutable caching
asset_match = re.search(r'(/assets/[0-9a-f]+/[^"\']+)', html)
assert asset_match, "Could not locate versioned /assets/<hash>/... URL in landing HTML"
asset_path = asset_match.group(1)
status, asset_headers, _ = http_request(host_opener, asset_path)
assert status == 200, f"Static asset {asset_path} returned {status}"
assert "immutable" in asset_headers.get("cache-control", ""), (
    f"Expected immutable cache-control on {asset_path}, got {asset_headers.get('cache-control')}"
)
print(f"[PASS] GET {asset_path} -> 200 immutable")

# 5. Create room API
status, _, room_body = http_request(host_opener, "/api/rooms", method="POST", body={"mode": "solo"})
assert status == 201, f"POST /api/rooms expected 201, got {status}"
room_data = json.loads(room_body)
room_code = room_data["room_code"]
assert re.fullmatch(r"[A-Z0-9]{4,12}", room_code), f"Unexpected room_code: {room_code}"
print(f"[PASS] POST /api/rooms -> 201 room_code={room_code}")

# 6. Live Wikimedia search proxy
status, _, wiki_body = http_request(host_opener, "/api/wiki/search?q=Python&limit=3")
assert status == 200, f"GET /api/wiki/search expected 200, got {status}"
wiki_results = json.loads(wiki_body).get("results", [])
assert len(wiki_results) > 0, "Expected non-empty Wikimedia search results"
print(f"[PASS] GET /api/wiki/search -> 200 ({len(wiki_results)} results)")

# 7. Frictionless guest invite flow (fresh unauthenticated client)
if access_code:
    guest_opener, _ = make_opener()
    s_guest_room, h_guest_room, _ = http_request(guest_opener, f"/room/{room_code}")
    assert s_guest_room == 200, f"Guest GET /room/{room_code} expected 200, got {s_guest_room}"
    assert "wiki_chase_room_access=" in h_guest_room.get("set-cookie", "")
    s_guest_wiki, _, _ = http_request(guest_opener, "/api/wiki/search?q=Python&limit=2")
    assert s_guest_wiki == 200, f"Guest GET /api/wiki/search expected 200, got {s_guest_wiki}"
    s_guest_home, _, _ = http_request(guest_opener, "/")
    assert s_guest_home == 401, f"Guest GET / must stay 401, got {s_guest_home}"
    s_guest_create, _, _ = http_request(
        guest_opener, "/api/rooms", method="POST", body={"mode": "solo"}
    )
    assert s_guest_create == 401, f"Guest POST /api/rooms must stay 401, got {s_guest_create}"
    print(f"[PASS] Guest invite /room/{room_code} -> frictionless room + wiki access, / & create blocked")

# 8. Live WebSocket handshake & room join (Solo mode transitions directly to PAGE_PICK)
ws_msg = ws_smoke_join(room_code)
assert ws_msg.get("type") == "room_state", f"Expected room_state message, got {ws_msg}"
assert ws_msg.get("room_code") == room_code, f"Unexpected room_code in room_state: {ws_msg}"
assert ws_msg.get("phase") == "PAGE_PICK", f"Expected PAGE_PICK phase for solo room, got {ws_msg}"
assert ws_msg.get("self", {}).get("nickname") == "SmokeBot", f"Unexpected self payload: {ws_msg}"
print(f"[PASS] WSS /ws/{room_code} -> handshake & join room_state (phase=PAGE_PICK) verified")

print(f"\nAll smoke checks PASSED for {base_url}")
PYEOF
