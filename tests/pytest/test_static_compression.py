"""Static files (HTML dependencies and static assets) are served compressed."""

from __future__ import annotations

import asyncio
import gzip
import re
from pathlib import Path

import pytest
from htmltools import TagList
from starlette.types import Message, Scope

from shiny import App
from shiny._static_compression import CHUNK_SIZE, _accepts_gzip, _is_compressible

Reply = tuple[int, dict[str, str], bytes]


def asgi_get(
    app: App,
    path: str,
    headers: dict[str, str] | None = None,
    *,
    method: str = "GET",
) -> Reply:
    status, response_headers, bodies = asgi_get_chunks(
        app, path, headers, method=method
    )
    return status, response_headers, b"".join(bodies)


def asgi_get_chunks(
    app: App,
    path: str,
    headers: dict[str, str] | None = None,
    *,
    method: str = "GET",
) -> tuple[int, dict[str, str], list[bytes]]:
    """
    Request `path` from `app` over raw ASGI. Test clients decode compressed bodies (and
    which encodings they ask for depends on what is installed), so talk ASGI
    directly to see the bytes and headers as sent.
    """
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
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
    bodies = [m.get("body", b"") for m in messages[1:]]
    return start["status"], response_headers, bodies


@pytest.fixture
def app() -> App:
    return App(TagList("hello"), None)


def shiny_script_path(app: App) -> str:
    _, _, page = asgi_get(app, "/")
    match = re.search(r'<script src="([^"]+/shiny\.min\.js)"', page.decode())
    assert match is not None
    return "/" + match.group(1).lstrip("/")


def test_gzip_when_accepted(app: App):
    path = shiny_script_path(app)
    _, plain_headers, plain = asgi_get(app, path)

    status, headers, body = asgi_get(
        app, path, {"accept-encoding": "gzip, deflate, br"}
    )

    assert status == 200
    assert headers["content-encoding"] == "gzip"
    assert headers["vary"] == "Accept-Encoding"
    # Windows may map `.js` to `application/javascript` through the registry
    assert headers["content-type"].startswith(
        ("text/javascript", "application/javascript")
    )
    assert headers["etag"] == f"W/{plain_headers['etag']}"
    # Streamed, so the length isn't known up front
    assert "content-length" not in headers
    assert gzip.decompress(body) == plain
    assert len(body) < len(plain) / 2


def test_large_files_stream_in_chunks(tmp_path: Path):
    # Random-looking text, so the compressed output is too big for a single chunk
    data = "".join(f"{i:x} {i * 7919 % 104729:x}\n" for i in range(200_000)).encode()
    assert len(data) > 4 * CHUNK_SIZE
    (tmp_path / "big.txt").write_bytes(data)
    app = App(TagList("hello"), None, static_assets=tmp_path)

    _, headers, bodies = asgi_get_chunks(app, "/big.txt", {"accept-encoding": "gzip"})

    assert headers["content-encoding"] == "gzip"
    assert len([b for b in bodies if b]) > 1
    assert gzip.decompress(b"".join(bodies)) == data


def test_uncompressed_when_nothing_accepted(app: App):
    path = shiny_script_path(app)

    _, headers, _ = asgi_get(app, path, {"accept-encoding": "identity"})

    assert "content-encoding" not in headers
    assert headers["vary"] == "Accept-Encoding"


def test_range_requests_are_not_compressed(app: App):
    path = shiny_script_path(app)

    # Starlette serves the byte range (or, in old versions, the whole file);
    # either way the bytes must be the file's own
    _, headers, _ = asgi_get(
        app, path, {"accept-encoding": "gzip", "range": "bytes=0-9"}
    )

    assert "content-encoding" not in headers


def test_compressed_response_revalidates_with_weak_etag(app: App):
    path = shiny_script_path(app)
    _, first_headers, _ = asgi_get(app, path, {"accept-encoding": "gzip"})

    status, _, body = asgi_get(
        app,
        path,
        {"accept-encoding": "gzip", "if-none-match": first_headers["etag"]},
    )

    assert status == 304
    assert body == b""


def test_not_modified_response_keeps_the_compressed_response_headers(app: App):
    # A 304 must carry the same `Vary` and `ETag` as the 200 it stands in for, or a
    # shared cache can mix up the compressed and uncompressed copies
    path = shiny_script_path(app)
    _, first_headers, _ = asgi_get(app, path, {"accept-encoding": "gzip"})

    status, headers, _ = asgi_get(
        app,
        path,
        {"accept-encoding": "gzip", "if-none-match": first_headers["etag"]},
    )

    assert status == 304
    assert headers["vary"] == "Accept-Encoding"
    assert headers["etag"] == first_headers["etag"]


def test_not_modified_response_without_gzip_keeps_the_plain_etag(app: App):
    path = shiny_script_path(app)
    _, first_headers, _ = asgi_get(app, path)

    status, headers, _ = asgi_get(app, path, {"if-none-match": first_headers["etag"]})

    assert status == 304
    assert headers["vary"] == "Accept-Encoding"
    assert headers["etag"] == first_headers["etag"]
    assert not headers["etag"].startswith("W/")


def test_head_matches_the_compressed_get_headers(app: App):
    path = shiny_script_path(app)
    _, get_headers, _ = asgi_get(app, path, {"accept-encoding": "gzip"})

    status, headers, body = asgi_get(
        app, path, {"accept-encoding": "gzip"}, method="HEAD"
    )

    assert status == 200
    assert body == b""
    assert headers["content-encoding"] == "gzip"
    assert headers["vary"] == "Accept-Encoding"
    assert headers["etag"] == get_headers["etag"]
    assert "content-length" not in headers


def test_files_that_are_already_compressed_are_sent_as_is(tmp_path: Path):
    # `mimetypes` reports these as text types with a gzip encoding
    csv = gzip.compress(
        "".join(f"{i},{i * 7919 % 104729}\n" for i in range(5000)).encode()
    )
    svg = gzip.compress(b"<svg>" + b"<g></g>" * 5000 + b"</svg>", compresslevel=0)
    assert len(csv) > 1024 and len(svg) > 1024
    (tmp_path / "data.csv.gz").write_bytes(csv)
    (tmp_path / "icon.svgz").write_bytes(svg)
    app = App(TagList("hello"), None, static_assets=tmp_path)

    for name, data in (("data.csv.gz", csv), ("icon.svgz", svg)):
        _, headers, body = asgi_get(app, f"/{name}", {"accept-encoding": "gzip"})

        assert "content-encoding" not in headers
        assert "vary" not in headers
        assert body == data


def test_binary_and_small_files_are_not_compressed(tmp_path: Path):
    (tmp_path / "image.png").write_bytes(b"\x89PNG" + b"\0" * 4096)
    (tmp_path / "small.css").write_text("body { color: red; }")
    app = App(TagList("hello"), None, static_assets=tmp_path)

    _, png_headers, _ = asgi_get(app, "/image.png", {"accept-encoding": "gzip"})
    _, css_headers, _ = asgi_get(app, "/small.css", {"accept-encoding": "gzip"})

    assert "content-encoding" not in png_headers
    assert "vary" not in png_headers
    assert "content-encoding" not in css_headers
    assert css_headers["vary"] == "Accept-Encoding"


def test_static_assets_are_compressed(tmp_path: Path):
    (tmp_path / "app.css").write_text("body { color: red; }\n" * 200)
    app = App(TagList("hello"), None, static_assets=tmp_path)

    _, headers, body = asgi_get(app, "/app.css", {"accept-encoding": "gzip"})

    assert headers["content-encoding"] == "gzip"
    assert gzip.decompress(body) == (tmp_path / "app.css").read_bytes()


@pytest.mark.parametrize(
    ("accept_encoding", "expected"),
    [
        ("", False),
        ("identity", False),
        ("br", False),
        ("gzip, deflate, br, zstd", True),
        ("GZIP", True),
        ("gzip;q=0", False),
        ("gzip;q=0.5", True),
        ("*", True),
        ("*;q=0", False),
        ("gzip;q=0, *", False),
        ("br, *;q=0.1", True),
        ("gzip;q=oops", False),
    ],
)
def test_accepts_gzip(accept_encoding: str, expected: bool):
    assert _accepts_gzip(accept_encoding) == expected


@pytest.mark.parametrize(
    ("media_type", "expected"),
    [
        ("text/css", True),
        ("text/javascript", True),
        ("application/javascript", True),
        ("application/ld+json", True),
        ("image/svg+xml", True),
        ("image/bmp", True),
        ("image/x-icon", True),
        ("image/vnd.microsoft.icon", True),
        ("image/png", False),
        ("image/jpeg", False),
        ("image/webp", False),
        ("font/woff2", False),
        ("application/octet-stream", False),
    ],
)
def test_is_compressible(media_type: str, expected: bool):
    assert _is_compressible(media_type) == expected
