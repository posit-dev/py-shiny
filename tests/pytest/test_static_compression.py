"""Static files (HTML dependencies and static assets) are served compressed."""

from __future__ import annotations

import asyncio
import gzip
import re
from pathlib import Path
from typing import cast

import brotli  # pyright: ignore[reportMissingTypeStubs]
import pytest
from htmltools import TagList
from starlette.types import Message, Scope

from shiny import App
from shiny._static_compression import _choose_encoding

Reply = tuple[int, dict[str, str], bytes]


def brotli_decompress(data: bytes) -> bytes:
    decompressed = brotli.decompress(data)  # pyright: ignore
    return cast(bytes, decompressed)


def asgi_get(app: App, path: str, headers: dict[str, str] | None = None) -> Reply:
    """
    GET `path` from `app` over raw ASGI. Test clients decode compressed bodies (and
    which encodings they ask for depends on what is installed), so talk ASGI
    directly to see the bytes and headers as sent.
    """
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(k.encode(), v.encode()) for k, v in (headers or {}).items()],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    }
    messages: list[Message] = []
    requested = False

    async def receive() -> Message:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        # Starlette keeps listening for a disconnect while it responds; the client
        # never leaves, so wait until the response is done and this is cancelled
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def send(message: Message) -> None:
        messages.append(message)

    asyncio.run(app(scope, receive, send))

    start = messages[0]
    response_headers = {k.decode(): v.decode() for k, v in start["headers"]}
    body = b"".join(m.get("body", b"") for m in messages[1:])
    return start["status"], response_headers, body


@pytest.fixture
def app() -> App:
    return App(TagList("hello"), None)


def shiny_script_path(app: App) -> str:
    _, _, page = asgi_get(app, "/")
    match = re.search(r'<script src="([^"]+/shiny\.min\.js)"', page.decode())
    assert match is not None
    return "/" + match.group(1).lstrip("/")


def test_brotli_when_accepted(app: App):
    path = shiny_script_path(app)
    _, plain_headers, plain = asgi_get(app, path)

    status, headers, body = asgi_get(
        app, path, {"accept-encoding": "gzip, deflate, br"}
    )

    assert status == 200
    assert headers["content-encoding"] == "br"
    assert headers["vary"] == "Accept-Encoding"
    # Windows may map `.js` to `application/javascript` through the registry
    assert headers["content-type"].startswith(
        ("text/javascript", "application/javascript")
    )
    assert headers["etag"] == f"W/{plain_headers['etag']}"
    assert int(headers["content-length"]) == len(body)
    assert brotli_decompress(body) == plain
    assert len(body) < len(plain) / 2


def test_gzip_when_brotli_not_accepted(app: App):
    path = shiny_script_path(app)
    _, _, plain = asgi_get(app, path)

    _, headers, body = asgi_get(app, path, {"accept-encoding": "gzip"})

    assert headers["content-encoding"] == "gzip"
    assert gzip.decompress(body) == plain


def test_uncompressed_when_nothing_accepted(app: App):
    path = shiny_script_path(app)

    _, headers, _ = asgi_get(app, path, {"accept-encoding": "identity"})

    assert "content-encoding" not in headers
    assert headers["vary"] == "Accept-Encoding"


def test_range_requests_are_not_compressed(app: App):
    path = shiny_script_path(app)

    # Starlette serves the byte range (or, in old versions, the whole file);
    # either way the bytes must be the file's own
    _, headers, _ = asgi_get(app, path, {"accept-encoding": "br", "range": "bytes=0-9"})

    assert "content-encoding" not in headers


def test_compressed_response_revalidates_with_weak_etag(app: App):
    path = shiny_script_path(app)
    _, first_headers, _ = asgi_get(app, path, {"accept-encoding": "br"})

    status, _, body = asgi_get(
        app,
        path,
        {"accept-encoding": "br", "if-none-match": first_headers["etag"]},
    )

    assert status == 304
    assert body == b""


def test_binary_and_small_files_are_not_compressed(tmp_path: Path):
    (tmp_path / "image.png").write_bytes(b"\x89PNG" + b"\0" * 4096)
    (tmp_path / "small.css").write_text("body { color: red; }")
    app = App(TagList("hello"), None, static_assets=tmp_path)

    _, png_headers, _ = asgi_get(app, "/image.png", {"accept-encoding": "br"})
    _, css_headers, _ = asgi_get(app, "/small.css", {"accept-encoding": "br"})

    assert "content-encoding" not in png_headers
    assert "vary" not in png_headers
    assert "content-encoding" not in css_headers
    assert css_headers["vary"] == "Accept-Encoding"


def test_static_assets_are_compressed(tmp_path: Path):
    (tmp_path / "app.css").write_text("body { color: red; }\n" * 200)
    app = App(TagList("hello"), None, static_assets=tmp_path)

    _, headers, body = asgi_get(app, "/app.css", {"accept-encoding": "br"})

    assert headers["content-encoding"] == "br"
    assert brotli_decompress(body) == (tmp_path / "app.css").read_bytes()


@pytest.mark.parametrize(
    ("accept_encoding", "expected"),
    [
        ("", None),
        ("identity", None),
        ("gzip, deflate, br, zstd", "br"),
        ("gzip", "gzip"),
        ("BR", "br"),
        ("br;q=0, gzip", "gzip"),
        ("br;q=0.5, gzip;q=0.9", "gzip"),
        ("br;q=0.9, gzip;q=0.9", "br"),
        ("*", "br"),
        ("*;q=0", None),
        ("gzip;q=0, *", "br"),
        ("br;q=oops, gzip", "gzip"),
    ],
)
def test_choose_encoding(accept_encoding: str, expected: str | None):
    assert _choose_encoding(accept_encoding) == expected
