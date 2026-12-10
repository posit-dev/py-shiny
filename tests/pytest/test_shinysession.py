"""Tests for `shiny.Session`."""

import asyncio
import dataclasses
import datetime
import enum
import json
import uuid
from typing import NamedTuple

import numpy as np
import orjson
import pandas as pd
import pytest

from shiny import App, Inputs, Outputs, Session, module, ui
from shiny._connection import MockConnection
from shiny._namespaces import ResolvedId
from shiny.express._stub_session import ExpressStubSession
from shiny.reactive import effect, flush, isolate
from shiny.session import _session as session_module
from shiny.session._session import SessionWarning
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


@pytest.mark.asyncio
async def test_send_message_non_finite_floats_are_null():
    # A bare `NaN`/`Infinity` token is not JSON: the browser's `JSON.parse()` throws
    text = await sent_text({"custom": {"x": {"a": float("nan"), "b": float("inf")}}})

    assert strict_json_loads(text) == {"custom": {"x": {"a": None, "b": None}}}


@pytest.mark.asyncio
async def test_send_message_embeds_pre_encoded_json():
    text = await sent_text(
        {"values": {"df": {"data": orjson.Fragment(b'[[1,"a"],[2,"b"]]')}}}
    )

    assert strict_json_loads(text) == {"values": {"df": {"data": [[1, "a"], [2, "b"]]}}}


@pytest.mark.asyncio
async def test_send_message_numpy_scalars_are_plain_numbers():
    # e.g. `ui.update_numeric(value=df["x"].sum())`
    text = await sent_text(
        {"custom": {"x": [np.int64(2), np.float64(1.5), np.float64("nan")]}}
    )

    assert strict_json_loads(text) == {"custom": {"x": [2, 1.5, None]}}


@pytest.mark.asyncio
async def test_send_message_numpy_scalar_beside_left_out_value():
    with pytest.warns(SessionWarning, match=r"`custom\.x\[1\]`.*64-bit"):
        text = await sent_text({"custom": {"x": [np.int64(2), 2**70]}})

    assert strict_json_loads(text) == {"custom": {"x": [2]}}


@pytest.mark.asyncio
async def test_send_message_iterable_is_not_listified():
    # Listifying iterables, as Jupyter's encoder does, would send a data frame as just
    # its column names
    with pytest.warns(SessionWarning, match="`custom.x`.*DataFrame"):
        text = await sent_text({"custom": {"x": pd.DataFrame({"a": [1], "b": [2]})}})

    assert strict_json_loads(text) == {"custom": {}}


class Point(NamedTuple):
    x: int
    y: int


class StrColor(str, enum.Enum):
    RED = "red"


@pytest.mark.parametrize(
    ("value", "want"),
    [
        ({1: "a"}, {"1": "a"}),
        ({StrColor.RED: 1}, {"red": 1}),
        (np.float64(1.5), 1.5),
        (np.float64("nan"), None),
        (np.float64("-inf"), None),
        (Point(1, 2), [1, 2]),
    ],
    ids=[
        "non-str key",
        "str enum key",
        "float subclass",
        "float subclass nan",
        "float subclass infinity",
        "namedtuple",
    ],
)
@pytest.mark.asyncio
async def test_send_message_values_orjson_needs_help_with(value: object, want: object):
    text = await sent_text({"custom": {"x": value}})

    assert strict_json_loads(text) == {"custom": {"x": want}}


@pytest.mark.asyncio
async def test_send_message_leaves_out_only_the_bad_parts():
    # One bad value must not stop the rest of a batched message (other outputs, a
    # data frame's rows, other input updates) from being sent
    with pytest.warns(SessionWarning) as record:
        text = await sent_text(
            {
                "values": {
                    "df": {"data": orjson.Fragment(b"[[1]]")},
                    "nan": float("nan"),
                    "big": 2**70,
                    "set": {1},
                },
                "inputMessages": [
                    {"id": "s", "message": {"value": "\ud800"}},
                    {"id": "t", "message": {"value": np.int64(1)}},
                ],
                "custom": {"x": {2**70: 1, "ok": 2}},
            }
        )

    assert [str(w.message) for w in record] == [
        "Left `values.big` out of the message to the browser: "
        "Integer exceeds 64-bit range",
        "Left `values.set` out of the message to the browser: "
        "Object of type set is not JSON serializable",
        "Left `inputMessages[0].message.value` out of the message to the browser: "
        "str is not valid UTF-8: surrogates not allowed",
        "Left `custom.x.1180591620717411303424` out of the message to the browser: "
        "Dict integer key must be within 64-bit range",
    ]
    assert strict_json_loads(text) == {
        "values": {"df": {"data": [[1]]}, "nan": None},
        "inputMessages": [
            {"id": "s", "message": {}},
            {"id": "t", "message": {"value": 1}},
        ],
        "custom": {"x": {"ok": 2}},
    }


@pytest.mark.parametrize(
    ("key", "want_key"),
    [(ResolvedId("df"), "df"), (0, "0"), (1.5, "1.5"), (True, "true"), (None, "null")],
    ids=["str subclass", "int", "float", "bool", "None"],
)
@pytest.mark.asyncio
async def test_send_message_keys_orjson_rejects_beside_pre_encoded_json(
    key: object, want_key: str, monkeypatch: pytest.MonkeyPatch
):
    # Output ids are `ResolvedId`, a `str` subclass that plain `orjson` rejects as a
    # key. The rows must never be decoded.
    loads = orjson.loads
    decoded: list[object] = []

    def recording_loads(data: bytes | str) -> object:
        decoded.append(data)
        return loads(data)

    monkeypatch.setattr(orjson, "loads", recording_loads)
    text = await sent_text(
        {"values": {key: "a", "rows": orjson.Fragment(b"[[1]]"), "nan": float("nan")}}
    )
    monkeypatch.undo()

    assert decoded == []
    assert strict_json_loads(text) == {
        "values": {want_key: "a", "rows": [[1]], "nan": None}
    }


@pytest.fixture
def encode_value_calls(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """The values `encode_value()` is called with; more than one means a retry."""
    calls: list[object] = []
    encode_value = session_module.encode_value

    def recording_encode_value(value: object) -> bytes:
        calls.append(value)
        return encode_value(value)

    monkeypatch.setattr(session_module, "encode_value", recording_encode_value)
    return calls


@pytest.mark.asyncio
async def test_send_message_numpy_floats_and_named_tuples_in_one_pass(
    encode_value_calls: list[object],
):
    text = await sent_text(
        {"custom": {"x": [np.float64(1.5), np.float64("nan"), Point(1, 2)] * 100}}
    )

    assert len(encode_value_calls) == 1
    assert strict_json_loads(text) == {"custom": {"x": [1.5, None, [1, 2]] * 100}}


@pytest.mark.asyncio
async def test_queued_outputs_are_encoded_in_one_pass(
    encode_value_calls: list[object],
):
    # Output ids are `ResolvedId`, a `str` subclass that plain `orjson` rejects as a
    # key, which would make the message be encoded again part by part
    calls = encode_value_calls
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    omq = sess._outbound_message_queues
    omq.set_value(ResolvedId("out"), 1)
    omq.set_error(ResolvedId("bad"), {"message": "boom"})

    await sess._send_queued_outputs()

    assert len(calls) == 1
    (text,) = conn.sent
    assert strict_json_loads(text) == {
        "values": {"out": 1},
        "inputMessages": [],
        "errors": {"bad": {"message": "boom"}},
    }


@pytest.mark.asyncio
async def test_send_message_non_str_keys_in_one_pass(
    encode_value_calls: list[object],
):
    # e.g. pandas' `value_counts().to_dict()`
    counts = {i: i for i in range(100)}
    keys = {0: "a", None: "b", True: "c", 1.5: "d", StrColor.RED: "e"}

    text = await sent_text({"custom": {"counts": counts, "keys": keys}})

    assert len(encode_value_calls) == 1
    assert strict_json_loads(text) == {
        "custom": {
            "counts": {str(i): i for i in range(100)},
            "keys": {"0": "a", "null": "b", "true": "c", "1.5": "d", "red": "e"},
        }
    }


@pytest.mark.asyncio
async def test_send_message_non_str_keys_beside_nan():
    text = await sent_text({"custom": {"x": {1: float("nan")}}})

    assert strict_json_loads(text) == {"custom": {"x": {"1": None}}}


class Color(enum.Enum):
    RED = "red"


@dataclasses.dataclass
class Size:
    w: int


@pytest.mark.parametrize(
    ("value", "want"),
    [
        (datetime.datetime(2026, 1, 2, 3, 4, 5), "2026-01-02T03:04:05"),
        (datetime.date(2026, 1, 2), "2026-01-02"),
        (datetime.time(3, 4, 5), "03:04:05"),
        (
            uuid.UUID("12345678-1234-5678-1234-567812345678"),
            "12345678-1234-5678-1234-567812345678",
        ),
        (Color.RED, "red"),
        (Size(3), {"w": 3}),
    ],
    ids=["datetime", "date", "time", "uuid", "enum", "dataclass"],
)
@pytest.mark.asyncio
async def test_send_message_encodes_values_the_stdlib_encoder_rejects(
    value: object, want: object
):
    # The stdlib encoder raised `TypeError` for these
    text = await sent_text({"custom": {"x": value}})

    assert strict_json_loads(text) == {"custom": {"x": want}}


@pytest.mark.asyncio
async def test_send_custom_message_embeds_fragment_as_object():
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    await sess.send_custom_message("x", orjson.Fragment(b'{"a":[1,2]}'))

    (text,) = conn.sent
    assert strict_json_loads(text) == {"custom": {"x": {"a": [1, 2]}}}


class RecordingConnection(MockConnection):
    def __init__(self):
        super().__init__()
        self.sent: list[str] = []

    async def send(self, message: str) -> None:
        self.sent.append(message)


async def sent_text(message: dict[str, object]) -> str:
    """The text `AppSession._send_message()` puts on the wire for `message`."""
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    await sess._send_message(message)
    (text,) = conn.sent
    return text


def strict_json_loads(text: str) -> object:
    """`json.loads()`, but rejecting the non-JSON tokens `NaN` and `Infinity`."""

    def reject(token: str) -> object:
        raise ValueError(f"{token} is not valid JSON")

    return json.loads(text, parse_constant=reject)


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
