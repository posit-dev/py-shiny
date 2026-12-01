"""
Brotli and gzip compression for static files (HTML dependencies and static assets).

Only files on disk are compressed. They hold no secrets or user input, so the size of
the compressed body tells an attacker nothing (unlike pages or session messages, which
could leak data through compression; see BREACH). Compressed bodies are cached in
memory by path, modification time, size, and encoding, so each file is compressed
once per process.
"""

from __future__ import annotations

import gzip
import os
from functools import lru_cache
from typing import Literal, cast

import brotli  # pyright: ignore[reportMissingTypeStubs]
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.staticfiles import NotModifiedResponse
from starlette.types import Scope

__all__ = ("maybe_compress_file_response",)

Encoding = Literal["br", "gzip"]

MIN_COMPRESS_SIZE = 1024
"""Files smaller than this many bytes are sent as-is; compressing them saves little."""

BROTLI_QUALITY = 9
"""
Brotli quality (0-11). 9 compresses `shiny.min.js.map` (~700 KB) in about 25ms and
beats gzip; 11 is ~10% smaller but takes close to a second for the same file.
"""

COMPRESSIBLE_TYPES = {
    "application/javascript",
    "application/json",
    "application/manifest+json",
    "application/wasm",
    "application/xml",
    "image/svg+xml",
    "text/javascript",
}


def maybe_compress_file_response(
    response: Response,
    *,
    full_path: str | os.PathLike[str],
    stat_result: os.stat_result,
    scope: Scope,
) -> Response:
    """
    Return a Brotli- or gzip-compressed copy of a static file response, when the
    client accepts it and the file is worth compressing. Otherwise return `response`
    unchanged (with `Vary: Accept-Encoding` added for compressible files, so shared
    caches keep compressed and uncompressed copies apart).
    """
    if response.status_code != 200 or scope.get("method") != "GET":
        return response

    media_type = response.headers.get("content-type", "").split(";")[0].strip()
    if not _is_compressible(media_type):
        return response

    response.headers["vary"] = "Accept-Encoding"

    request_headers = Headers(scope=scope)
    # Byte ranges refer to the uncompressed file; let starlette serve those
    if "range" in request_headers or stat_result.st_size < MIN_COMPRESS_SIZE:
        return response

    encoding = _choose_encoding(request_headers.get("accept-encoding", ""))
    if encoding is None:
        return response

    headers = MutableHeaders(raw=list(response.raw_headers))
    for name in ("content-length", "accept-ranges"):
        if name in headers:
            del headers[name]
    headers["content-encoding"] = encoding
    # The compressed bytes differ from the file, so the validator must be weak
    etag = headers.get("etag")
    if etag is not None and not etag.startswith("W/"):
        headers["etag"] = f"W/{etag}"

    # Older starlette versions compare `If-None-Match` without dropping the `W/`
    # prefix, so they never match the weak ETag above; check it here instead
    if etag is not None and _etag_matches(
        request_headers.get("if-none-match", ""), etag
    ):
        return NotModifiedResponse(headers)

    body = _compressed_file(
        os.fspath(full_path),
        mtime_ns=stat_result.st_mtime_ns,
        size=stat_result.st_size,
        encoding=encoding,
    )
    return Response(content=body, status_code=200, headers=dict(headers))


def _etag_matches(if_none_match: str, etag: str) -> bool:
    etag = etag.removeprefix("W/")
    return any(
        tag.strip().removeprefix("W/") == etag for tag in if_none_match.split(",")
    )


def _is_compressible(media_type: str) -> bool:
    return (
        media_type.startswith("text/")
        or media_type in COMPRESSIBLE_TYPES
        or media_type.endswith(("+json", "+xml"))
    )


def _choose_encoding(accept_encoding: str) -> Encoding | None:
    """
    Pick the encoding the client prefers (by `q` value) among Brotli and gzip, or
    `None` if it accepts neither. Ties go to Brotli, which compresses better.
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

    wildcard = weights.get("*", 0.0)
    best: Encoding | None = None
    best_weight = 0.0
    for encoding in ("br", "gzip"):
        weight = weights.get(encoding, wildcard)
        if weight > best_weight:
            best, best_weight = encoding, weight
    return best


@lru_cache(maxsize=256)
def _compressed_file(
    path: str, *, mtime_ns: int, size: int, encoding: Encoding
) -> bytes:
    # `mtime_ns` and `size` are only part of the cache key, so an edited file is
    # compressed again instead of served stale
    with open(path, "rb") as f:
        data = f.read()
    if encoding == "br":
        return cast(
            bytes,
            brotli.compress(  # pyright: ignore[reportUnknownMemberType]
                data, quality=BROTLI_QUALITY
            ),
        )
    return gzip.compress(data, compresslevel=6, mtime=0)
