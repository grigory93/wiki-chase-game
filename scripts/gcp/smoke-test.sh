#!/usr/bin/env bash
# End-to-end post-deployment smoke test for Wiki Chase on Cloud Run.
# Verifies:
#   1. GET /health returns 200 {"status":"ok"} (Cloud Run GFE reserves /healthz externally)
#   2. GET / returns 200 HTML with required security headers (CSP, HSTS, X-Frame-Options, nosniff)
#   3. Versioned static asset returns 200 with immutable Cache-Control
#   4. POST /api/rooms creates a Solo room (HTTP 201)
#   5. GET /api/wiki/search?q=Python&limit=3 confirms live Wikimedia API connectivity
#   6. WebSocket /ws/<ROOM_CODE> handshake + join returns authoritative room_state (LOBBY)

set -euo pipefail

SERVICE_URL="${1:?Usage: $0 <SERVICE_URL>}"
SERVICE_URL="${SERVICE_URL%/}"

python3 - "${SERVICE_URL}" <<'PYEOF'
import base64
import hashlib
import json
import os
import re
import socket
import ssl
import struct
import sys
import urllib.parse
import urllib.request

base_url = sys.argv[1]
parsed = urllib.parse.urlparse(base_url)
if parsed.scheme not in ("http", "https") or not parsed.netloc:
    raise SystemExit(f"Invalid service URL: {base_url}")


def http_request(path: str, method: str = "GET", body: dict | None = None):
    url = f"{base_url}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json, text/html"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, {k.lower(): v for k, v in resp.headers.items()}, raw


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

        # Send masked client text frame (RFC 6455)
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

        # Read server text frame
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


# 1. /health (Cloud Run GFE reserves /healthz on external requests)
status, _, body = http_request("/health")
assert status == 200, f"/health expected 200, got {status}"
assert json.loads(body) == {"status": "ok"}, f"Unexpected /health body: {body}"
print("[PASS] GET /health -> 200 ok")

# 2. Landing page & security headers
status, headers, html = http_request("/")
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

# 3. Versioned static asset immutable caching
asset_match = re.search(r'(/assets/[0-9a-f]+/[^"\']+)', html)
assert asset_match, "Could not locate versioned /assets/<hash>/... URL in landing HTML"
asset_path = asset_match.group(1)
status, asset_headers, _ = http_request(asset_path)
assert status == 200, f"Static asset {asset_path} returned {status}"
assert "immutable" in asset_headers.get("cache-control", ""), (
    f"Expected immutable cache-control on {asset_path}, got {asset_headers.get('cache-control')}"
)
print(f"[PASS] GET {asset_path} -> 200 immutable")

# 4. Create room API
status, _, room_body = http_request("/api/rooms", method="POST", body={"mode": "solo"})
assert status == 201, f"POST /api/rooms expected 201, got {status}"
room_data = json.loads(room_body)
room_code = room_data["room_code"]
assert re.fullmatch(r"[A-Z0-9]{4,12}", room_code), f"Unexpected room_code: {room_code}"
print(f"[PASS] POST /api/rooms -> 201 room_code={room_code}")

# 5. Live Wikimedia search proxy
status, _, wiki_body = http_request("/api/wiki/search?q=Python&limit=3")
assert status == 200, f"GET /api/wiki/search expected 200, got {status}"
wiki_results = json.loads(wiki_body).get("results", [])
assert len(wiki_results) > 0, "Expected non-empty Wikimedia search results"
print(f"[PASS] GET /api/wiki/search -> 200 ({len(wiki_results)} results)")

# 6. Live WebSocket handshake & room join (Solo mode transitions directly to PAGE_PICK)
ws_msg = ws_smoke_join(room_code)
assert ws_msg.get("type") == "room_state", f"Expected room_state message, got {ws_msg}"
assert ws_msg.get("room_code") == room_code, f"Unexpected room_code in room_state: {ws_msg}"
assert ws_msg.get("phase") == "PAGE_PICK", f"Expected PAGE_PICK phase for solo room, got {ws_msg}"
assert ws_msg.get("self", {}).get("nickname") == "SmokeBot", f"Unexpected self payload: {ws_msg}"
print(f"[PASS] WSS /ws/{room_code} -> handshake & join room_state (phase=PAGE_PICK) verified")

print(f"\nAll smoke checks PASSED for {base_url}")
PYEOF
