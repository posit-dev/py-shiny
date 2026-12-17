"""Unit tests for WebSocket handshake Origin validation (CSWSH defense)."""

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import shiny._websocket_origin as ws_origin
from shiny import App, ui
from shiny._websocket_origin import (
    OriginAction,
    log_cross_origin_once,
    websocket_check_origin_mode,
    websocket_handshake_origin_action,
    websocket_origin_allowed,
)


@pytest.fixture(autouse=True)
def clear_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHINY_WEBSOCKET_CHECK_ORIGIN", raising=False)
    monkeypatch.delenv("SHINY_WEBSOCKET_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("RS_SERVER_URL", raising=False)
    # Tests may run inside Positron, which sets these
    monkeypatch.delenv("POSITRON_MODE", raising=False)
    monkeypatch.delenv("POSITRON_VERSION", raising=False)


def test_no_origin_header_allowed():
    # Non-browser clients (hosting platforms, load-testing tools) don't send Origin
    assert websocket_origin_allowed({"host": "localhost:8000"})


def test_empty_origin_header_allowed():
    # Browsers never send an empty Origin, so treating it the same as absent
    # is not a security concern; it also keeps Python consistent with the R
    # and shiny-server implementations of this same check.
    assert websocket_origin_allowed({"host": "localhost:8000", "origin": ""})


def test_same_origin_allowed():
    headers = {"host": "localhost:8000", "origin": "http://localhost:8000"}
    assert websocket_origin_allowed(headers)


def test_same_origin_https_implicit_port_allowed():
    headers = {"host": "example.com", "origin": "https://example.com"}
    assert websocket_origin_allowed(headers)


def test_cross_origin_rejected():
    headers = {"host": "localhost:8000", "origin": "http://evil.example.com"}
    assert not websocket_origin_allowed(headers)


def test_sibling_subdomain_rejected():
    headers = {"host": "app.example.com", "origin": "https://attacker.example.com"}
    assert not websocket_origin_allowed(headers)


def test_sibling_port_rejected():
    # Cookies are port-agnostic, so a same-hostname/different-port origin
    # must not match
    headers = {"host": "example.com:8000", "origin": "http://example.com:9999"}
    assert not websocket_origin_allowed(headers)


def test_hostname_case_insensitive():
    headers = {"host": "Example.COM:8000", "origin": "http://example.com:8000"}
    assert websocket_origin_allowed(headers)


def test_null_origin_rejected():
    headers = {"host": "localhost:8000", "origin": "null"}
    assert not websocket_origin_allowed(headers)


def test_garbage_origin_rejected():
    headers = {"host": "localhost:8000", "origin": "http://"}
    assert not websocket_origin_allowed(headers)


def test_x_forwarded_host_allowed():
    headers = {
        "host": "127.0.0.1:8000",
        "x-forwarded-host": "example.com",
        "origin": "https://example.com",
    }
    assert websocket_origin_allowed(headers)


def test_x_forwarded_host_chain_first_entry_only():
    # The leftmost entry is the client-facing host; later entries are
    # internal proxy hops that no legitimate origin should match.
    headers = {
        "host": "127.0.0.1:8000",
        "x-forwarded-host": "example.com, cdn-internal.example.net",
        "origin": "https://example.com",
    }
    assert websocket_origin_allowed(headers)

    headers = {
        "host": "127.0.0.1:8000",
        "x-forwarded-host": "internal.example.com, example.com",
        "origin": "https://example.com",
    }
    assert not websocket_origin_allowed(headers)


def test_allowed_origins_env_var(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(
        "SHINY_WEBSOCKET_ALLOWED_ORIGINS",
        "https://embed.example.com, other.example.org:9000",
    )
    assert websocket_origin_allowed(
        {"host": "localhost:8000", "origin": "https://embed.example.com"}
    )
    assert websocket_origin_allowed(
        {"host": "localhost:8000", "origin": "http://other.example.org:9000"}
    )
    assert not websocket_origin_allowed(
        {"host": "localhost:8000", "origin": "https://evil.example.com"}
    )


def test_rs_server_url_workbench_proxy(monkeypatch: pytest.MonkeyPatch):
    # Posit Workbench / RStudio Server rewrite Host to localhost:<port> without
    # recording the original host, and set RS_SERVER_URL in session processes
    headers = {
        "host": "localhost:8787",
        "origin": "https://workbench.example.com",
    }
    assert not websocket_origin_allowed(headers)

    monkeypatch.setenv("RS_SERVER_URL", "https://workbench.example.com/")
    assert websocket_origin_allowed(headers)

    # Server URL with a sub-path prefix (e.g. www-root-path)
    monkeypatch.setenv("RS_SERVER_URL", "https://workbench.example.com/rstudio/")
    assert websocket_origin_allowed(headers)

    # Unrelated origins are still rejected
    assert not websocket_origin_allowed(
        {"host": "localhost:8787", "origin": "http://evil.example.com"}
    )


def test_schemeful_allowlist_entry_requires_scheme_match(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("SHINY_WEBSOCKET_ALLOWED_ORIGINS", "https://embed.example.com")
    assert websocket_origin_allowed(
        {"host": "localhost:8000", "origin": "https://embed.example.com"}
    )
    # The same host over http must NOT be trusted by an https entry
    assert not websocket_origin_allowed(
        {"host": "localhost:8000", "origin": "http://embed.example.com"}
    )


def test_bare_allowlist_entry_matches_any_scheme(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHINY_WEBSOCKET_ALLOWED_ORIGINS", "embed.example.com")
    assert websocket_origin_allowed(
        {"host": "localhost:8000", "origin": "https://embed.example.com"}
    )
    assert websocket_origin_allowed(
        {"host": "localhost:8000", "origin": "http://embed.example.com"}
    )


@pytest.mark.parametrize(
    "headers",
    [
        # Explicit default port on either side matches the implicit form
        {"host": "example.com:443", "origin": "https://example.com"},
        {"host": "example.com", "origin": "https://example.com:443"},
        {"host": "example.com:80", "origin": "http://example.com"},
        {"host": "example.com", "origin": "http://example.com:80"},
    ],
)
def test_explicit_default_ports_match(headers: dict[str, str]):
    assert websocket_origin_allowed(headers)


def test_explicit_default_port_in_rs_server_url(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RS_SERVER_URL", "https://workbench.example.com:443/")
    assert websocket_origin_allowed(
        {"host": "localhost:8787", "origin": "https://workbench.example.com"}
    )


def test_non_default_ports_still_rejected():
    # Normalizing defaults must not weaken sibling-port rejection
    assert not websocket_origin_allowed(
        {"host": "example.com:8000", "origin": "http://example.com:9999"}
    )
    assert not websocket_origin_allowed(
        {"host": "example.com:8000", "origin": "http://example.com"}
    )
    assert not websocket_origin_allowed(
        {"host": "example.com:80", "origin": "https://example.com"}
    )


def test_http_origin_rejected_for_https_request():
    # Untrusted http content on the same hostname must not match an https app
    headers = {"host": "example.com", "origin": "http://example.com"}
    assert not websocket_origin_allowed(headers, request_scheme="wss")
    # ...but the https origin on the https app is fine
    assert websocket_origin_allowed(
        {"host": "example.com", "origin": "https://example.com"},
        request_scheme="wss",
    )


def test_scheme_check_uses_x_forwarded_proto():
    # TLS terminated at a proxy: scope scheme is ws, but X-Forwarded-Proto
    # tells us the effective scheme
    headers = {
        "host": "127.0.0.1:8000",
        "x-forwarded-proto": "https",
        "origin": "http://example.com",
    }
    assert not websocket_origin_allowed(headers, request_scheme="ws")
    headers["origin"] = "https://example.com"
    # Host is the rewritten backend host; add the public host via X-F-H
    headers["x-forwarded-host"] = "example.com"
    assert websocket_origin_allowed(headers, request_scheme="ws")


def test_unknown_scheme_matches_any_scheme():
    # Plain-HTTP request with no X-Forwarded-Proto: the app may be behind a
    # TLS-terminating proxy that doesn't set the header, so don't reject
    assert websocket_origin_allowed(
        {"host": "example.com", "origin": "https://example.com"},
        request_scheme="ws",
    )
    assert websocket_origin_allowed(
        {"host": "example.com", "origin": "http://example.com"},
        request_scheme="ws",
    )
    assert websocket_origin_allowed(
        {"host": "example.com", "origin": "http://example.com"},
        request_scheme=None,
    )


def test_request_scheme_check_does_not_apply_to_allowlist(
    monkeypatch: pytest.MonkeyPatch,
):
    # An http-only embedder of an https app is a legitimate allowlist case
    monkeypatch.setenv("SHINY_WEBSOCKET_ALLOWED_ORIGINS", "http://embed.example.com")
    assert websocket_origin_allowed(
        {"host": "app.example.com", "origin": "http://embed.example.com"},
        request_scheme="wss",
    )


@pytest.mark.parametrize("value", ["off", "OFF", "Off"])
def test_check_origin_mode_off(monkeypatch: pytest.MonkeyPatch, value: str):
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", value)
    assert websocket_check_origin_mode() == "off"


@pytest.mark.parametrize("value", ["enforce", "ENFORCE", "Enforce", " Enforce "])
def test_check_origin_mode_enforce(monkeypatch: pytest.MonkeyPatch, value: str):
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", value)
    assert websocket_check_origin_mode() == "enforce"


@pytest.mark.parametrize("value", ["warn", "WARN", "Warn"])
def test_check_origin_mode_warn(monkeypatch: pytest.MonkeyPatch, value: str):
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", value)
    assert websocket_check_origin_mode() == "warn"


def test_check_origin_mode_default_is_enforce(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SHINY_WEBSOCKET_CHECK_ORIGIN", raising=False)
    assert websocket_check_origin_mode() == "enforce"


@pytest.mark.parametrize("value", ["true", "false", "1", "0", "yes", "no", "bogus"])
def test_check_origin_mode_unrecognized_defaults_to_enforce(
    monkeypatch: pytest.MonkeyPatch, value: str
):
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", value)
    assert websocket_check_origin_mode() == "enforce"


@pytest.mark.parametrize("action", ["warn", "reject"])
def test_log_cross_origin_once_explains_refusal_and_fix(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    action: OriginAction,
):
    monkeypatch.setattr(ws_origin, "logged_origins", set[str]())
    headers = {"host": "localhost:8000", "origin": "http://evil.example.com"}

    log_cross_origin_once(headers, action)
    err = capsys.readouterr().err
    assert "from a page at http://evil.example.com" in err
    assert "send the original host in the X-Forwarded-Host header" in err
    assert "add http://evil.example.com to the SHINY_WEBSOCKET_ALLOWED_ORIGINS" in err
    assert ("SHINY_WEBSOCKET_CHECK_ORIGIN=warn" in err) == (action == "warn")
    # Turning the check off is documented, but not something to suggest
    assert "CHECK_ORIGIN=off" not in err

    # Second call with the same origin is silent
    log_cross_origin_once(headers, action)
    assert capsys.readouterr().err == ""

    # A different origin logs again
    log_cross_origin_once({"host": "h", "origin": "http://other.example.com"}, action)
    assert "http://other.example.com" in capsys.readouterr().err


@pytest.mark.parametrize("origin", ["null", "file://", "http://"])
def test_log_cross_origin_once_no_fix_for_origins_that_cant_be_allowed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], origin: str
):
    monkeypatch.setattr(ws_origin, "logged_origins", set[str]())
    log_cross_origin_once({"host": "localhost:8000", "origin": origin}, "reject")
    err = capsys.readouterr().err
    assert "SHINY_WEBSOCKET_ALLOWED_ORIGINS" not in err
    assert "own app" not in err
    assert "\n\n\n" not in err


@pytest.mark.parametrize("action", ["warn", "reject"])
def test_log_cross_origin_once_leads_with_updating_positron(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    action: OriginAction,
):
    # Positron's preview proxy rewrites Host and, before 2026.12.0, did not set
    # X-Forwarded-Host, so its own app previews were rejected
    monkeypatch.setattr(ws_origin, "logged_origins", set[str]())
    monkeypatch.setenv("POSITRON_MODE", "server")
    monkeypatch.setenv("POSITRON_VERSION", "2026.11.2")

    log_cross_origin_once(
        {"host": "127.0.0.1:49175", "origin": "http://127.0.0.1:8080"}, action
    )
    err = capsys.readouterr().err
    assert "Positron 2026.11.2" in err
    assert "update Positron to 2026.12.0 or later" in err
    assert "if http://127.0.0.1:8080 is your Positron address" in err
    assert err.index("update Positron") < err.index("SHINY_WEBSOCKET_ALLOWED_ORIGINS")


@pytest.mark.parametrize(
    ("mode", "version"),
    [
        ("server", "2026.12.0"),
        ("server", "2027.01.0"),
        ("desktop", "2026.11.2"),
        (None, None),
        ("server", None),
        ("server", "not-a-version"),
    ],
)
def test_log_cross_origin_once_no_positron_hint(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str | None,
    version: str | None,
):
    monkeypatch.setattr(ws_origin, "logged_origins", set[str]())
    for name, value in (("POSITRON_MODE", mode), ("POSITRON_VERSION", version)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    log_cross_origin_once(
        {"host": "127.0.0.1:49175", "origin": "http://127.0.0.1:8080"}, "reject"
    )
    assert "Positron" not in capsys.readouterr().err


def test_log_cross_origin_once_names_forwarded_host(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    # Behind a reverse proxy, Host alone can't tell an admin whether the proxy
    # forwarded the public host, which is the usual cause of false rejections
    monkeypatch.setattr(ws_origin, "logged_origins", set[str]())

    log_cross_origin_once(
        {
            "host": "localhost:8000",
            "x-forwarded-host": "app.example.com",
            "origin": "https://evil.example.com",
        },
        "reject",
    )
    assert "app.example.com" in capsys.readouterr().err

    log_cross_origin_once(
        {"host": "localhost:8000", "origin": "https://other.example.com"}, "reject"
    )
    assert "no X-Forwarded-Host" in capsys.readouterr().err


def test_cross_origin_logging_capped(monkeypatch: pytest.MonkeyPatch):
    # The client picks the Origin, so an attacker with a wildcard DNS entry
    # could otherwise make this set (and the log) grow without bound.
    monkeypatch.setattr(ws_origin, "logged_origins", set[str]())

    for i in range(ws_origin.ORIGIN_LOG_LIMIT):
        log_cross_origin_once(
            {"host": "h", "origin": f"http://evil-{i}.example.com"}, "warn"
        )

    # The next (101st) distinct origin gets the suppression message, not its
    # own cross-origin message
    log_cross_origin_once(
        {"host": "h", "origin": "http://the-limit.example.com"}, "warn"
    )
    assert len(ws_origin.logged_origins) == ws_origin.ORIGIN_LOG_LIMIT + 1


def test_cross_origin_logging_suppressed_after_limit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setattr(ws_origin, "logged_origins", set[str]())
    for i in range(ws_origin.ORIGIN_LOG_LIMIT):
        log_cross_origin_once(
            {"host": "h", "origin": f"http://evil-{i}.example.com"}, "warn"
        )
    capsys.readouterr()  # discard the first 100 messages

    log_cross_origin_once(
        {"host": "h", "origin": "http://the-limit.example.com"}, "warn"
    )
    err = capsys.readouterr().err
    assert "further messages" in err
    assert str(ws_origin.ORIGIN_LOG_LIMIT) in err

    # Further distinct origins are silent, and the set stops growing
    log_cross_origin_once(
        {"host": "h", "origin": "http://past-the-limit.example.com"}, "warn"
    )
    assert capsys.readouterr().err == ""
    assert len(ws_origin.logged_origins) == ws_origin.ORIGIN_LOG_LIMIT + 1


def test_error_in_origin_check_allows_in_warn_mode(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    def broken_checker(*args: object, **kwargs: object) -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr(ws_origin, "websocket_origin_allowed", broken_checker)
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", "warn")

    action = websocket_handshake_origin_action({"host": "h", "origin": "http://x"})
    assert action == "allow"
    assert "Error validating the WebSocket handshake Origin" in capsys.readouterr().err


def test_error_in_origin_check_rejects_in_enforce_mode(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    def broken_checker(*args: object, **kwargs: object) -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr(ws_origin, "websocket_origin_allowed", broken_checker)
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", "enforce")

    action = websocket_handshake_origin_action({"host": "h", "origin": "http://x"})
    assert action == "reject"
    assert "Error validating the WebSocket handshake Origin" in capsys.readouterr().err


def test_off_mode_skips_validation_entirely(monkeypatch: pytest.MonkeyPatch):
    # "off" must skip the checker entirely, so the escape hatch works even if
    # the checker itself errors
    def broken_checker(*args: object, **kwargs: object) -> bool:
        raise RuntimeError("checker should not run in off mode")

    monkeypatch.setattr(ws_origin, "websocket_origin_allowed", broken_checker)
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", "off")

    assert websocket_handshake_origin_action({"host": "h"}) == "allow"

    client = TestClient(App(ui.page_fluid(), None))
    with client.websocket_connect(
        "/websocket/", headers={"origin": "http://evil.example.com"}
    ):
        pass


def test_enforce_mode_rejects_before_session_created(monkeypatch: pytest.MonkeyPatch):
    # The handshake is refused before accept(), which the ASGI spec treats as
    # a valid rejection of the upgrade (uvicorn answers HTTP 403). Unlike R's
    # httpuv (as of 1.6.17), Starlette/uvicorn does not continue the upgrade
    # after a pre-accept close, so no second check is needed here.
    monkeypatch.setenv("SHINY_WEBSOCKET_CHECK_ORIGIN", "enforce")
    app = App(ui.page_fluid(), None)
    client = TestClient(app)

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/websocket/", headers={"origin": "http://evil.example.com"}
        ):
            pass

    assert app._sessions == {}


@pytest.mark.parametrize(
    "value,expected",
    [
        (
            "example.com:",
            ws_origin.Host(scheme=None, hostname="example.com", port=None),
        ),
        (
            "example.com:65535",
            ws_origin.Host(scheme=None, hostname="example.com", port=65535),
        ),
    ],
)
def test_parse_host_port_edge_cases(value: str, expected: "ws_origin.Host"):
    # An empty port means the scheme's default, per RFC 3986 / the WHATWG URL
    # spec; 65535 is the highest valid port.
    assert ws_origin.parse_host(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "example.com:65536",  # one past the highest valid port
        "example.com:+80",  # a leading sign is not a valid port
        "example.com:99999999999",  # absurdly large, must not raise uncaught
        "example.com:８０",  # non-ASCII digits ("80" fullwidth)
    ],
)
def test_parse_host_invalid_port_returns_none(value: str):
    # urlsplit().port raises ValueError for all of these; parse_host() must
    # catch it and report "unparseable" rather than let it propagate.
    assert ws_origin.parse_host(value) is None
