"""Session-scoped HTTP routes (downloads, uploads, dynamic routes) are only served
to the proxy-identified user who owns the session."""

from __future__ import annotations

import json

import pytest
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from shiny import App, ui
from shiny._connection import MockConnection
from shiny.session._session import AppSession, DownloadInfo

ROUTES = [("download", "dl"), ("dynamic_route", "tbl")]


def creds_header(user: str) -> str:
    return json.dumps({"user": user, "groups": []})


def session_with_routes(
    proxy_user: str | None = None,
    header_name: str = "shiny-server-credentials",
) -> tuple[App, AppSession]:
    app = App(ui.TagList(), None)
    conn = MockConnection()
    if proxy_user is not None:
        conn._http_conn.scope["headers"] = [
            (header_name.encode(), creds_header(proxy_user).encode())
        ]
    session = app._create_session(conn)
    session._downloads["dl"] = DownloadInfo(
        filename="data.txt",
        content_type="text/plain",
        handler=lambda: iter(["secret"]),
        encoding="utf-8",
    )
    session.dynamic_route("tbl", lambda request: PlainTextResponse("secret"))
    return app, session


async def session_request(
    app: App,
    session: AppSession,
    action: str,
    subpath: str,
    credentials: str | None = None,
    header_name: str = "shiny-server-credentials",
) -> Response:
    headers: list[tuple[bytes, bytes]] = []
    if credentials is not None:
        headers.append((header_name.encode(), credentials.encode()))
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": f"/session/{session.id}/{action}/{subpath}",
            "headers": headers,
            "query_string": b"",
            "path_params": {
                "session_id": session.id,
                "action": action,
                "subpath": subpath,
            },
        }
    )
    response = await app._on_session_request_cb(request)
    assert isinstance(response, Response)
    return response


async def expect_statuses(
    app: App,
    session: AppSession,
    status: int,
    credentials: str | None = None,
    header_name: str = "shiny-server-credentials",
) -> None:
    for action, subpath in ROUTES:
        response = await session_request(
            app,
            session,
            action,
            subpath,
            credentials=credentials,
            header_name=header_name,
        )
        assert response.status_code == status, action


@pytest.mark.asyncio
async def test_routes_served_to_session_owner():
    app, session = session_with_routes("alice")
    assert session.user == "alice"
    await expect_statuses(app, session, 200, credentials=creds_header("alice"))


@pytest.mark.asyncio
async def test_routes_refuse_different_user():
    app, session = session_with_routes("alice")
    await expect_statuses(app, session, 404, credentials=creds_header("bob"))


@pytest.mark.asyncio
async def test_refusal_looks_like_unknown_session():
    app, session = session_with_routes("alice")
    refused = await session_request(
        app, session, "download", "dl", credentials=creds_header("bob")
    )
    app._remove_session(session)
    unknown = await session_request(
        app, session, "download", "dl", credentials=creds_header("alice")
    )
    assert refused.status_code == unknown.status_code == 404
    assert refused.body == unknown.body


@pytest.mark.asyncio
@pytest.mark.parametrize("credentials", ["not json", "[1,2,3]", '{"groups":["g"]}'])
async def test_routes_refuse_malformed_or_userless_credentials(credentials: str):
    app, session = session_with_routes("alice")
    await expect_statuses(app, session, 404, credentials=credentials)


@pytest.mark.asyncio
async def test_routes_served_when_request_has_no_credentials():
    # Shiny Server Pro only sends the credentials header with the websocket.
    app, session = session_with_routes("alice")
    await expect_statuses(app, session, 200)


@pytest.mark.asyncio
async def test_sessions_without_proxy_user_serve_every_request():
    app, session = session_with_routes()
    await expect_statuses(app, session, 200)
    await expect_statuses(app, session, 200, credentials=creds_header("bob"))


@pytest.mark.asyncio
async def test_connect_credentials_header_is_checked():
    header_name = "rstudio-connect-credentials"
    app, session = session_with_routes("alice", header_name=header_name)
    assert session.user == "alice"
    await expect_statuses(
        app, session, 200, credentials=creds_header("alice"), header_name=header_name
    )
    await expect_statuses(
        app, session, 404, credentials=creds_header("bob"), header_name=header_name
    )
