"""
gzip compression for static files (HTML dependencies and static assets).

Only files on disk are compressed. They hold no secrets or user input, so the size of
the compressed body tells an attacker nothing (unlike pages or session messages, which
could leak data through compression; see BREACH). Each file is compressed while it
streams from disk, a chunk at a time, so memory use stays small no matter how large
the file is, and nothing is cached between requests.
"""

from __future__ import annotations

import mimetypes
import os
import zlib
from typing import AsyncIterator

import anyio
import anyio.to_thread
from starlette.datastructures import Headers
from starlette.responses import Response, StreamingResponse
from starlette.staticfiles import NotModifiedResponse
from starlette.types import Scope

from ._utils import guess_mime_type

__all__ = ("maybe_compress_file_response",)

MIN_COMPRESS_SIZE = 1024
"""Files smaller than this many bytes are sent as-is; compressing them saves little."""

GZIP_LEVEL = 6
"""
gzip level (1-9). 6 is zlib's default. A basic page's 13 dependency files (1,023 KB)
compress to 237 KB in about 17ms. Sending the 786 KB saved takes about 60ms at
100 Mbps, so compressing pays off on any network slower than a few hundred Mbps.
Level 1 is three times faster but 51 KB larger; level 9 is 1 KB smaller but almost
twice as slow.
"""

CHUNK_SIZE = 64 * 1024
"""Bytes read from disk and compressed at a time."""

COMPRESSIBLE_TYPES = {
    "application/javascript",
    "application/json",
    "application/manifest+json",
    "application/wasm",
    "application/xml",
    "text/javascript",
    # Images are only compressed in formats that aren't compressed already. PNG,
    # JPEG, GIF, WebP, and AVIF shrink by a few percent at most, so they're skipped.
    "image/bmp",
    "image/svg+xml",
    "image/vnd.microsoft.icon",
    "image/x-icon",
}


def maybe_compress_file_response(
    response: Response,
    *,
    full_path: str | os.PathLike[str],
    stat_result: os.stat_result,
    scope: Scope,
) -> Response:
    """
    Return a gzip-compressed, streamed copy of a static file response, when the
    client accepts gzip and the file is worth compressing. Otherwise return `response`
    (with `Vary: Accept-Encoding` added for compressible files, so shared caches keep
    compressed and uncompressed copies apart). `304` and `HEAD` replies get the same
    headers the compressed `200` would have, with no body.
    """
    method = scope.get("method")
    if method not in ("GET", "HEAD") or response.status_code not in (200, 304):
        return response

    # A 304 has no `Content-Type` header, so work the type out from the path
    content_type = response.headers.get("content-type") or guess_mime_type(full_path)
    media_type = content_type.split(";")[0].strip()
    if not _is_compressible(media_type) or _is_already_encoded(full_path):
        return response

    # From here on, the headers are changed the same way for a 200, a 304, and a
    # `HEAD` reply, so a cache sees one consistent set for each file
    headers = response.headers
    headers["vary"] = "Accept-Encoding"

    request_headers = Headers(scope=scope)
    # Byte ranges refer to the uncompressed file; let starlette serve those
    if "range" in request_headers or stat_result.st_size < MIN_COMPRESS_SIZE:
        return response

    if not _accepts_gzip(request_headers.get("accept-encoding", "")):
        return response

    # The compressed bytes differ from the file, so the validator must be weak
    etag = headers.get("etag")
    if etag is not None and not etag.startswith("W/"):
        headers["etag"] = f"W/{etag}"

    if response.status_code == 304:
        return response

    # Older starlette versions compare `If-None-Match` without dropping the `W/`
    # prefix, so they never match the weak ETag above; check it here instead
    if etag is not None and _etag_matches(
        request_headers.get("if-none-match", ""), etag
    ):
        return NotModifiedResponse(headers)

    for name in ("content-length", "accept-ranges"):
        if name in headers:
            del headers[name]
    headers["content-encoding"] = "gzip"

    if method == "HEAD":
        # Starlette sends only the headers for `HEAD`, so there is nothing to compress
        return response

    return StreamingResponse(
        _gzip_file_chunks(os.fspath(full_path)),
        status_code=200,
        headers=dict(headers),
    )


async def _gzip_file_chunks(path: str) -> AsyncIterator[bytes]:
    # `wbits=31` writes the gzip header and trailer around the deflate data
    compressor = zlib.compressobj(GZIP_LEVEL, zlib.DEFLATED, 31)
    async with await anyio.open_file(path, "rb") as f:
        while chunk := await f.read(CHUNK_SIZE):
            # zlib releases the GIL, so a worker thread keeps the event loop free for
            # other sessions while a large file is compressed
            compressed = await anyio.to_thread.run_sync(compressor.compress, chunk)
            if compressed:
                yield compressed
    yield compressor.flush()


def _etag_matches(if_none_match: str, etag: str) -> bool:
    etag = etag.removeprefix("W/")
    return any(
        tag.strip().removeprefix("W/") == etag for tag in if_none_match.split(",")
    )


def _is_already_encoded(path: str | os.PathLike[str]) -> bool:
    """
    Whether the file is stored compressed (e.g. `data.csv.gz`, `icon.svgz`). These
    keep the media type of their contents, but compressing them again saves nothing.
    """
    return mimetypes.guess_type(os.fspath(path))[1] is not None


def _is_compressible(media_type: str) -> bool:
    return (
        media_type.startswith("text/")
        or media_type in COMPRESSIBLE_TYPES
        or media_type.endswith(("+json", "+xml"))
    )


def _accepts_gzip(accept_encoding: str) -> bool:
    """
    Whether the client accepts gzip: listed (or matched by `*`) with a `q` value
    above 0.
    """
    weights: dict[str, float] = {}
    for part in accept_encoding.split(","):
        name, _, params = part.partition(";")
        name = name.strip().lower()
        if not name:
            continue
        weight = 1.0
        for param in params.split(";"):
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    weight = float(value)
                except ValueError:
                    weight = 0.0
        weights[name] = weight

    return weights.get("gzip", weights.get("*", 0.0)) > 0
