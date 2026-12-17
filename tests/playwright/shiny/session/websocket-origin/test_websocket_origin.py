"""End-to-end tests for WebSocket handshake Origin validation (CSWSH defense).

By default (SHINY_WEBSOCKET_CHECK_ORIGIN unset, or "enforce"), a cross-origin
handshake is rejected with HTTP 403. With it set to "warn", the handshake is
allowed instead (and a message is logged server-side); "off" allows it
silently.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import Page

from shiny.playwright import controller
from shiny.pytest import create_app_fixture
from shiny.run import ShinyAppProc

warn_app = create_app_fixture(
    "app.py",
    env={"SHINY_TESTMODE": "1", "SHINY_WEBSOCKET_CHECK_ORIGIN": "warn"},
)

enforce_app = create_app_fixture(
    "app.py",
    env={"SHINY_TESTMODE": "1", "SHINY_WEBSOCKET_CHECK_ORIGIN": "enforce"},
)

ATTACK_HTML = """<!doctype html>
<meta charset="utf-8">
<title>CSWSH attack page</title>
<pre id="output">starting</pre>
<script>
const output = document.querySelector("#output");
const socket = new WebSocket("%(ws_url)s");
let opened = false;

socket.onopen = () => {
  opened = true;
  socket.send(JSON.stringify({
    method: "init",
    data: {".clientdata_output_secret_hidden": false}
  }));
};

socket.onmessage = (event) => {
  output.textContent += `\\nRECV ${event.data}`;
  if (event.data.includes("TOP-SECRET")) {
    document.body.dataset.result = "leaked";
  }
};

socket.onclose = () => {
  if (!document.body.dataset.result) {
    document.body.dataset.result = opened ? "accepted" : "rejected";
  }
};

socket.onerror = () => {};
</script>
"""


def _start_attack_server(ws_url: str) -> tuple[ThreadingHTTPServer, int]:
    html = (ATTACK_HTML % {"ws_url": ws_url}).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, format: str, *args: object) -> None:
            pass

    # ThreadingHTTPServer: an idle browser connection must not block
    # shutdown() at test cleanup
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def test_same_origin_websocket_accepted(page: Page, local_app: ShinyAppProc) -> None:
    page.goto(local_app.url)
    controller.OutputText(page, "secret").expect_value("TOP-SECRET")


def test_same_origin_websocket_accepted_when_enforcing(
    page: Page, enforce_app: ShinyAppProc
) -> None:
    # Enforce mode must not break legitimate same-origin traffic
    page.goto(enforce_app.url)
    controller.OutputText(page, "secret").expect_value("TOP-SECRET")


def test_cross_origin_websocket_rejected_by_default(
    page: Page, local_app: ShinyAppProc
) -> None:
    # Apps are protected without configuration: a cross-origin handshake is
    # rejected (HTTP 403) even with SHINY_WEBSOCKET_CHECK_ORIGIN unset.
    ws_url = local_app.url.replace("http://", "ws://") + "websocket/"
    server, port = _start_attack_server(ws_url)
    try:
        page.goto(f"http://127.0.0.1:{port}/attack.html")
        page.wait_for_function(
            "document.body.dataset.result === 'rejected'", timeout=10_000
        )
    finally:
        server.shutdown()


def test_cross_origin_allowed_in_warn_mode(page: Page, warn_app: ShinyAppProc) -> None:
    # The opt-out: cross-origin connections are allowed but logged
    ws_url = warn_app.url.replace("http://", "ws://") + "websocket/"
    server, port = _start_attack_server(ws_url)
    try:
        page.goto(f"http://127.0.0.1:{port}/attack.html")
        page.wait_for_function(
            "document.body.dataset.result === 'leaked'", timeout=10_000
        )
    finally:
        server.shutdown()


def test_cross_origin_websocket_rejected_when_enforcing(
    page: Page, enforce_app: ShinyAppProc
) -> None:
    ws_url = enforce_app.url.replace("http://", "ws://") + "websocket/"
    server, port = _start_attack_server(ws_url)
    try:
        page.goto(f"http://127.0.0.1:{port}/attack.html")
        # The handshake must be rejected (HTTP 403), so the socket closes
        # without ever opening and the app never leaks its output values.
        page.wait_for_function(
            "document.body.dataset.result === 'rejected'", timeout=10_000
        )
    finally:
        server.shutdown()
