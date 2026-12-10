"""Tests for `shiny.Session`."""

import asyncio
import json

import pytest

from shiny import App, Inputs, Outputs, Session, module, ui
from shiny._connection import MockConnection
from shiny.express._stub_session import ExpressStubSession
from shiny.reactive import effect, flush, isolate
from shiny.types import SilentException


def test_stub_session_user_groups():
    from shiny.express._stub_session import ExpressStubSession

    stub = ExpressStubSession()
    assert stub.user is None
    assert stub.groups is None


def test_stub_session_user_data():
    stub = ExpressStubSession()
    assert stub.user_data == {}
    stub.user_data["token"] = "abc"
    assert stub.user_data["token"] == "abc"


@pytest.mark.asyncio
async def test_session_user_data():
    """`session.user_data` is a plain per-session dict, shared with module sessions."""
    captured: dict[str, object] = {}

    @module.server
    def mod(input: Inputs, output: Outputs, session: Session):
        # The module session shares the root session's dict (not a copy).
        session.user_data["from_module"] = 1
        captured["mod_user_data"] = session.user_data

    def server(input: Inputs, output: Outputs, session: Session):
        session.user_data["from_root"] = 2
        mod("m")
        captured["root_user_data"] = session.user_data

    conn = MockConnection()
    sess = App(ui.TagList(), server)._create_session(conn)

    async def mock_client():
        conn.cause_receive('{"method":"init","data":{}}')
        conn.cause_disconnect()

    await asyncio.gather(mock_client(), sess._run())

    assert captured["root_user_data"] == {"from_root": 2, "from_module": 1}
    # Same object, so writes via one session are visible via the other.
    assert captured["mod_user_data"] is captured["root_user_data"]


@pytest.mark.asyncio
async def test_module_session_user_data_is_not_reassignable():
    """Reassigning `user_data` from a module would silently detach it from the root."""
    captured: dict[str, Session] = {}

    @module.server
    def mod(input: Inputs, output: Outputs, session: Session):
        captured["mod"] = session

    def server(input: Inputs, output: Outputs, session: Session):
        captured["root"] = session
        mod("m")

    conn = MockConnection()
    sess = App(ui.TagList(), server)._create_session(conn)

    async def mock_client():
        conn.cause_receive('{"method":"init","data":{}}')
        conn.cause_disconnect()

    await asyncio.gather(mock_client(), sess._run())

    with pytest.raises(AttributeError):
        # Deliberately assigning to a read-only property to check the runtime error.
        captured["mod"].user_data = {}  # pyright: ignore[reportAttributeAccessIssue]

    captured["root"].user_data["k"] = 1
    assert captured["mod"].user_data == {"k": 1}


@pytest.mark.asyncio
async def test_session_user_data_available_in_on_ended():
    """Resources stashed in `user_data` can be cleaned up from `on_ended`."""
    ended_with: list[object] = []

    def server(input: Inputs, output: Outputs, session: Session):
        session.user_data["conn"] = "open"

        @session.on_ended
        def _():
            ended_with.append(session.user_data.get("conn"))

    conn = MockConnection()
    sess = App(ui.TagList(), server)._create_session(conn)

    async def mock_client():
        conn.cause_receive('{"method":"init","data":{}}')
        conn.cause_disconnect()

    await asyncio.gather(mock_client(), sess._run())

    assert ended_with == ["open"]


@pytest.mark.asyncio
async def test_module_session_user_groups():
    """SessionProxy (module session) should delegate user/groups to the root session."""
    captured: dict[str, object] = {}

    @module.server
    def mod(input: Inputs, output: Outputs, session: Session):
        captured["mod_user"] = session.user
        captured["mod_groups"] = session.groups

    def server(input: Inputs, output: Outputs, session: Session):
        mod("m")
        captured["root_user"] = session.user
        captured["root_groups"] = session.groups

    creds = json.dumps({"user": "alice", "groups": ["admin", "dev"]}).encode()
    headers = [(b"shiny-server-credentials", creds)]
    conn = MockConnection()
    conn._http_conn.scope["headers"] = headers
    sess = App(ui.TagList(), server)._create_session(conn)

    async def mock_client():
        conn.cause_receive('{"method":"init","data":{}}')
        conn.cause_disconnect()

    await asyncio.gather(mock_client(), sess._run())

    assert captured["root_user"] == "alice"
    assert captured["root_groups"] == ["admin", "dev"]
    assert captured["mod_user"] == "alice"
    assert captured["mod_groups"] == ["admin", "dev"]


@pytest.mark.parametrize("method", [1, ["a"], None])
@pytest.mark.asyncio
async def test_non_string_method_closes_session(
    method: object, capsys: pytest.CaptureFixture[str]
):
    conn = MockConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    conn.cause_receive(json.dumps({"method": method, "tag": 1, "args": []}))

    # `_run()` returning means the session ended.
    await asyncio.wait_for(sess._run(), timeout=5)

    err = capsys.readouterr().err
    assert "Message 'method' must be a string." in err
    assert "Traceback" not in err


@pytest.mark.parametrize("message", ["1", "null", '"method"', "[]"])
@pytest.mark.asyncio
async def test_non_object_message_closes_session(
    message: str, capsys: pytest.CaptureFixture[str]
):
    conn = MockConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    conn.cause_receive(message)

    # `_run()` returning means the session ended.
    await asyncio.wait_for(sess._run(), timeout=5)

    err = capsys.readouterr().err
    assert "Message does not contain 'method'." in err
    assert "Traceback" not in err


def test_require_active_session_error_messages():
    # require_active_session() should report the caller's name when an error occurs.
    with pytest.raises(RuntimeError, match=r"Progress\(\) must be called"):
        ui.Progress()

    with pytest.raises(RuntimeError, match=r"notification.remove\(\) must be called.*"):
        ui.notification_remove("abc")


def test_allow_reconnect():
    sent: list[dict[str, object]] = []

    def record(message: dict[str, object]) -> None:
        sent.append(message)

    session = ExpressStubSession()
    session._send_message_sync = record

    session.allow_reconnect(True)
    session.allow_reconnect(False)
    session.allow_reconnect("force")
    assert sent == [
        {"allowReconnect": True},
        {"allowReconnect": False},
        {"allowReconnect": "force"},
    ]

    for value in ("TRUE", 1, None):
        with pytest.raises(ValueError, match="must be"):
            session.allow_reconnect(value)  # pyright: ignore[reportArgumentType]

    # Invalid values shouldn't have sent anything more.
    assert len(sent) == 3


def test_input_readonly():
    input = Inputs({})

    with isolate():
        with pytest.raises(RuntimeError):
            input.x.set(1)


def test_input_nonexistent():
    # Make sure that if you try to access an input that doesn't exist, it:
    # - Raises a SilentException
    # - Appears _not_ to add the item to the Inputs object (even though under the hood,
    #   it does actually add it)
    input = Inputs({})

    with isolate():
        assert "x" not in input
        with pytest.raises(SilentException):
            input.x()
        assert "x" not in input
        with pytest.raises(SilentException):
            input.x()

    with isolate():
        with pytest.raises(SilentException):
            input.y()
        assert "y" not in input
        with pytest.raises(SilentException):
            input.y()
        assert "y" not in input


@pytest.mark.asyncio
async def test_input_nonexistent_deps():
    # Make sure that `"x" in input` causes a reactive dependency to be created.
    input = Inputs({})
    result = None

    @effect()
    def o1():
        nonlocal result
        result = "x" in input

    await flush()
    assert result is False
    assert o1._exec_count == 1

    # This should invalidate o1 and cause it to re-execute on the next flush().
    input.x._set(1)
    await flush()
    assert result is True
    assert o1._exec_count == 2

    # This shouldn't invalidate o1, because it doesn't change the status of x's
    # existence. (x already exists; this just changes its value.)
    input.x._set(2)
    await flush()
    assert result is True
    assert o1._exec_count == 2
