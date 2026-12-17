"""
Validation of the ``Origin`` header on application WebSocket handshakes.

Browsers are not bound by the same-origin policy for WebSocket connections, so
any web page can connect to a Shiny app with the user's ambient authority
(cookies, local network position) — Cross-Site WebSocket Hijacking (CSWSH).
The defense implemented here is to verify that the handshake's ``Origin``
header matches the host the request was sent to.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Literal, Mapping, NamedTuple
from urllib.parse import urlsplit

__all__ = (
    "websocket_handshake_origin_action",
    "websocket_origin_allowed",
    "websocket_check_origin_mode",
    "log_cross_origin_once",
)

CheckOriginMode = Literal["enforce", "warn", "off"]

# What to do with a WebSocket handshake, given its Origin header and the
# current enforcement mode: "allow", "warn" (allow, but log), or "reject".
OriginAction = Literal["allow", "warn", "reject"]

# The client picks the Origin header, so cross-origin handshakes are logged
# once per origin per process, and only for this many distinct origins.
ORIGIN_LOG_LIMIT = 100

# Origins for which a cross-origin message has already been logged in this
# process (see log_cross_origin_once)
logged_origins: set[str] = set()


def websocket_handshake_origin_action(
    headers: Mapping[str, str], request_scheme: str | None = None
) -> OriginAction:
    """
    What to do with a WebSocket handshake request: "allow", "warn" (allow, but
    log), or "reject". See :func:`websocket_origin_allowed` for the matching
    rules and :func:`websocket_check_origin_mode` for the enforcement modes.
    """
    mode = websocket_check_origin_mode()
    if mode == "off":
        return "allow"
    try:
        allowed = websocket_origin_allowed(headers, request_scheme)
    except Exception as e:
        # Broad on purpose: a bug in the check must neither take down every
        # connection ("warn") nor let a cross-origin one through ("enforce").
        print(
            f"Error validating the WebSocket handshake Origin: {e}",
            file=sys.stderr,
        )
        allowed = mode != "enforce"
    if allowed:
        return "allow"
    return "reject" if mode == "enforce" else "warn"


def websocket_origin_allowed(
    headers: Mapping[str, str], request_scheme: str | None = None
) -> bool:
    """
    Decide whether a WebSocket handshake with the given request headers should
    be accepted.

    Handshakes with no ``Origin`` header are allowed: browsers always send
    one, so an absent header means a non-browser client (hosting platform,
    load test). An empty ``Origin`` header is treated the same as absent, for
    consistency with Shiny for R: browsers never send an empty ``Origin``, so
    neither choice is a security concern.

    Posit Connect depends on the no-``Origin`` case: a browser session
    reaches the app through Connect's SockJS proxy, which dials the app's
    WebSocket itself using only the headers of the same-origin ``__token__``
    request, so the app never sees an ``Origin`` header. (A WebSocket opened
    directly to the app's ``/websocket/`` path, bypassing the SockJS proxy,
    is not how browser sessions connect.)

    Otherwise the origin must match one of:

    * the request's ``Host`` header,
    * the first ``X-Forwarded-Host`` entry (set by reverse proxies that
      rewrite ``Host``),
    * the ``RS_SERVER_URL`` environment variable, which Posit Workbench and
      RStudio Server set in session processes because their proxy rewrites
      ``Host`` to ``localhost:<port>`` without recording the original host,
    * entries in the ``SHINY_WEBSOCKET_ALLOWED_ORIGINS`` environment variable
      (comma-separated; full origins or bare ``host[:port]``).

    Hostnames match case-insensitively; ports match after normalizing
    defaults (80 for ``http``/``ws``, 443 for ``https``/``wss``).
    ``Host``/``X-Forwarded-Host`` carry no scheme, so they take the effective
    request scheme (see :func:`_effective_request_scheme`); candidates
    written with a scheme only match origins with the same scheme.

    ``request_scheme`` is the scheme of the request as seen by the server
    (``"http"``/``"https"``/``"ws"``/``"wss"``); pass ``None`` when unknown.
    See :func:`websocket_handshake_origin_action` for how the result is used.
    """
    origin = headers.get("origin")
    if not origin:
        return True

    origin_host = parse_host(origin)
    if origin_host is None:
        # Unparseable or opaque origin (e.g. the literal "null" origin)
        return False

    effective_scheme = _effective_request_scheme(headers, request_scheme)

    # Request-host candidates carry no scheme of their own; bind them to the
    # effective request scheme when it is known.
    request_hosts: list[str] = []
    host = headers.get("host")
    if host is not None:
        request_hosts.append(host)
    forwarded_host = headers.get("x-forwarded-host")
    if forwarded_host is not None:
        # Trust only the first (client-facing) entry of the chain; later
        # entries are internal proxy hops (same convention as
        # _effective_request_scheme).
        request_hosts.append(forwarded_host.split(",")[0])

    candidates: list[Host] = []
    for value in request_hosts:
        parsed = parse_host(value)
        if parsed is None:
            continue
        if effective_scheme is not None:
            parsed = parsed._replace(scheme=effective_scheme)
        candidates.append(parsed)

    # Allowlist candidates keep whatever scheme they were written with
    # (bare host[:port] entries match any scheme).
    allowlist: list[str] = []
    rs_server_url = os.getenv("RS_SERVER_URL")
    if rs_server_url is not None:
        allowlist.append(rs_server_url)
    allowlist.extend(os.getenv("SHINY_WEBSOCKET_ALLOWED_ORIGINS", "").split(","))
    for value in allowlist:
        parsed = parse_host(value)
        if parsed is not None:
            candidates.append(parsed)

    return any(host_matches(origin_host, candidate) for candidate in candidates)


def websocket_check_origin_mode() -> CheckOriginMode:
    """
    The current enforcement mode for WebSocket origin validation, from the
    ``SHINY_WEBSOCKET_CHECK_ORIGIN`` environment variable (case-insensitive,
    surrounding whitespace ignored):
    ``"enforce"`` (the default; reject cross-origin handshakes with HTTP
    403), ``"warn"`` (allow but log a message), or ``"off"`` (allow
    silently). Unrecognized values are treated as the default (``"enforce"``).
    """
    value = os.getenv("SHINY_WEBSOCKET_CHECK_ORIGIN", "").strip().lower()
    if value in ("warn", "off"):
        return value
    return "enforce"


def log_cross_origin_once(headers: Mapping[str, str], action: OriginAction) -> None:
    """
    Log that a WebSocket handshake's Origin does not match the request host,
    once per origin per process, and for at most :data:`ORIGIN_LOG_LIMIT`
    distinct origins (the client picks the Origin, so without a limit an
    attacker with a wildcard DNS entry could grow this set forever). ``action``
    is ``"reject"`` or ``"warn"`` (see :func:`websocket_handshake_origin_action`).
    """
    origin = headers.get("origin", "")
    if origin in logged_origins or len(logged_origins) > ORIGIN_LOG_LIMIT:
        return
    was_at_limit = len(logged_origins) == ORIGIN_LOG_LIMIT
    logged_origins.add(origin)
    if was_at_limit:
        print(
            "Cross-origin WebSocket connections from more than "
            f"{ORIGIN_LOG_LIMIT} distinct origins; further messages about "
            "them are suppressed.",
            file=sys.stderr,
        )
        return
    print(cross_origin_message(headers, action), file=sys.stderr)


def cross_origin_message(headers: Mapping[str, str], action: OriginAction) -> str:
    """
    Written for whoever is looking at an app that grayed out: what happened,
    then how to fix it. The request headers go last, so an admin can tell a
    proxy that doesn't forward the public host from a real cross-origin
    request.
    """
    origin = headers.get("origin", "")
    # Only an origin the check can parse can be allowed (not e.g. "null")
    allowable = parse_host(origin) is not None
    to_allowlist = " to the SHINY_WEBSOCKET_ALLOWED_ORIGINS environment variable."
    positron_version = outdated_positron_server_version()
    refused = "Shiny refused" if action == "reject" else "Shiny would have refused"
    allowed_by_warn = (
        " It was allowed only because SHINY_WEBSOCKET_CHECK_ORIGIN=warn."
        if action == "warn"
        else ""
    )

    paragraphs: list[str] = []
    if positron_version is not None:
        paragraphs.append(
            f"{refused} this app's connection.{allowed_by_warn} Positron "
            f"{positron_version} doesn't tell apps which address you opened them "
            "at, so Shiny can't tell the app's own page from another website."
        )
        fix = "To fix this, update Positron to 2026.12.0 or later."
        if allowable:
            fix += (
                f" Until then, if {origin} is your Positron address, add it"
                f"{to_allowlist}"
            )
        paragraphs.append(fix)
    else:
        paragraphs.append(
            f"{refused} a connection to this app from a page at {origin}, "
            "because it doesn't match the app's own address. This stops other "
            f"websites from connecting to your app.{allowed_by_warn}"
        )
        if allowable:
            grays_out = " (it loads, then grays out)" if action == "reject" else ""
            paragraphs.append(
                f"If that page is your own app{grays_out}, a proxy in front of "
                "the app is probably hiding its address. To fix this, have the "
                "proxy send the original host in the X-Forwarded-Host header, "
                f"or add {origin}{to_allowlist}"
            )

    forwarded_host = headers.get("x-forwarded-host")
    forwarded = (
        f"X-Forwarded-Host {forwarded_host!r}"
        if forwarded_host is not None
        else "no X-Forwarded-Host"
    )
    paragraphs.append(
        f"(Request headers: Origin {origin!r}, Host {headers.get('host', '')!r}, "
        f"{forwarded}.)"
    )
    return "\n\n".join(paragraphs)


def outdated_positron_server_version() -> str | None:
    """
    The version of Positron running in a browser, if it's older than
    2026.12.0; otherwise ``None``. Before 2026.12.0, Positron previewed apps
    through a proxy that rewrote ``Host`` without setting
    ``X-Forwarded-Host``, so the app's own page was rejected
    (posit-dev/positron#17445). Positron sets these variables in its consoles,
    and in its terminals when shell integration is on (the default).
    """
    if os.getenv("POSITRON_MODE") != "server":
        return None
    version = os.getenv("POSITRON_VERSION", "")
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if match is None:
        return None
    if tuple(int(part) for part in match.groups()) >= (2026, 12, 0):
        return None
    return version


def _effective_request_scheme(
    headers: Mapping[str, str], request_scheme: str | None
) -> str | None:
    """
    The scheme the app is effectively served over, or ``None`` when unknown.
    ``X-Forwarded-Proto`` (set by proxies, not controllable by browser-based
    attackers) wins; a direct TLS request scheme (``"https"``/``"wss"``) is
    also authoritative. A plain-HTTP request with no ``X-Forwarded-Proto``
    tells us nothing — the app may sit behind a TLS-terminating proxy that
    doesn't set the header — so ``None`` is returned and request-host
    candidates match any scheme.
    """
    forwarded_proto = headers.get("x-forwarded-proto")
    if forwarded_proto is not None:
        proto = forwarded_proto.split(",")[0].strip().lower()
        if proto in ("http", "https"):
            return proto
    if request_scheme in ("https", "wss"):
        return "https"
    return None


class Host(NamedTuple):
    scheme: str | None  # lowercase; None when the value had no scheme
    hostname: str
    port: int | None  # None when implicit


def default_port(scheme: str | None) -> int | None:
    if scheme in ("http", "ws"):
        return 80
    if scheme in ("https", "wss"):
        return 443
    return None


def host_matches(origin: Host, candidate: Host) -> bool:
    """
    Whether an allowed ``candidate`` matches the request's ``origin``.
    Hostnames compare case-insensitively; ports compare after normalizing
    default ports; a candidate with an explicit scheme requires the origin's
    scheme to match.
    """
    if origin.hostname != candidate.hostname:
        return False
    if candidate.scheme is not None and candidate.scheme != origin.scheme:
        return False
    origin_port = origin.port
    if origin_port is None:
        origin_port = default_port(origin.scheme)
    candidate_port = candidate.port
    if candidate_port is None:
        candidate_port = default_port(candidate.scheme or origin.scheme)
    return origin_port == candidate_port


def parse_host(value: str) -> Host | None:
    """
    Parse a URL or bare ``host[:port]`` into a normalized :class:`Host`.
    Returns ``None`` when the value has no hostname (e.g. the opaque origin
    ``"null"``).
    """
    value = value.strip()
    if not value or value.lower() == "null":
        # Empty or the opaque origin "null" (e.g. sandboxed frames)
        return None
    scheme: str | None = None
    if "://" in value:
        scheme = value.split("://", 1)[0].lower()
    else:
        # Prepend "//" so urlsplit() interprets the value as a netloc
        value = "//" + value
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if hostname is None:
        return None
    return Host(scheme=scheme, hostname=hostname.lower(), port=port)
