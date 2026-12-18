"""Tests for `shiny.Session`."""

import asyncio
import contextlib
import dataclasses
import datetime
import decimal
import enum
import io
import json
import uuid
from types import MappingProxyType
from typing import Any, AsyncGenerator, Callable, Mapping, NamedTuple, TypedDict, cast

import meteorjson
import numpy as np
import orjson
import pandas as pd
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from shiny import App, Inputs, Outputs, Session, module, render, ui
from shiny._connection import MockConnection
from shiny._namespaces import ResolvedId
from shiny.express._stub_session import ExpressStubSession
from shiny.reactive import effect, flush, isolate
from shiny.render.renderer import Jsonifiable, Renderer
from shiny.session import session_context
from shiny.session._session import OutputErrorMessage, SessionWarning
from shiny.types import JsonFragment, SilentException

from .otel_helpers import get_exported_spans, patch_otel_tracing_state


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
        {"values": {"df": {"data": meteorjson.Fragment(b'[[1,"a"],[2,"b"]]')}}}
    )

    assert strict_json_loads(text) == {"values": {"df": {"data": [[1, "a"], [2, "b"]]}}}


@pytest.mark.asyncio
async def test_send_message_embeds_pre_encoded_json_from_orjson_too():
    # Compat: code that still constructs an `orjson.Fragment` (migrating from
    # `orjson`, or an unmigrated dependency such as py-shinywidgets) keeps working.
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
async def test_send_message_numpy_bools_are_plain_bools():
    # e.g. `ui.update_checkbox(value=df["x"].any())`
    text = await sent_text({"custom": {"x": [np.bool_(True), np.bool_(False)]}})

    assert strict_json_loads(text) == {"custom": {"x": [True, False]}}


@pytest.mark.asyncio
async def test_send_message_int_beyond_64_bits_raises():
    with pytest.raises(TypeError, match="64-bit"):
        await sent_text({"values": {"n": np.int64(2)}, "custom": {"x": 2**70}})


@pytest.mark.parametrize(
    ("value", "want"),
    [
        (pd.Timestamp("2024-01-02 03:04:05"), "2024-01-02T03:04:05"),
        (pd.Timestamp("2024-01-02", tz="UTC"), "2024-01-02T00:00:00+00:00"),
        (
            pd.Timestamp("2024-01-02 03:04:05.123456789"),
            "2024-01-02T03:04:05.123456789",
        ),
        (pd.NaT, None),
    ],
    ids=["naive", "utc", "nanoseconds", "NaT"],
)
@pytest.mark.asyncio
async def test_send_message_pandas_timestamp(value: object, want: object):
    # e.g. `ui.update_text(value=df["date"].max())`; a `datetime` subclass `meteorjson`
    # rejects
    text = await sent_text({"custom": {"x": value}})

    assert strict_json_loads(text) == {"custom": {"x": want}}


@pytest.mark.asyncio
async def test_send_message_pandas_na_is_null():
    # e.g. `ui.update_numeric(value=df["x"].max())` on an empty nullable column
    text = await sent_text({"custom": {"x": pd.NA}})

    assert strict_json_loads(text) == {"custom": {"x": None}}


@pytest.mark.asyncio
async def test_send_message_iterable_is_not_listified():
    # Listifying iterables, as Jupyter's encoder does, would send a data frame as just
    # its column names
    with pytest.raises(TypeError, match="DataFrame"):
        await sent_text({"custom": {"x": pd.DataFrame({"a": [1], "b": [2]})}})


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
async def test_send_message_values_meteorjson_needs_help_with(
    value: object, want: object
):
    text = await sent_text({"custom": {"x": value}})

    assert strict_json_loads(text) == {"custom": {"x": want}}


@pytest.mark.asyncio
async def test_send_message_that_cant_be_encoded_raises_and_sends_nothing():
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    with pytest.raises(TypeError, match="set"):
        await sess._send_message({"inputMessages": [{"id": "s", "message": {1}}]})

    assert conn.sent == []


class passthrough(Renderer[object]):
    """Sends the function's value as-is, as a custom renderer might."""

    async def transform(self, value: object) -> Jsonifiable:
        return cast(Jsonifiable, value)


def good_and_bad_outputs(input: Inputs, output: Outputs, session: Session) -> None:
    @render.text
    def good() -> str:
        return "hi"

    @passthrough
    def bad() -> object:
        return {"ids": {1, 2}}


BAD_OUTPUT_ERROR = (
    "Can't send the value of output 'bad' to the browser: "
    "Object of type set is not JSON serializable"
)


@contextlib.asynccontextmanager
async def running_session(
    server: Callable[[Inputs, Outputs, Session], None], *, visible: list[str]
) -> AsyncGenerator[tuple["RecordingConnection", Session], None]:
    """Run a session of `server`, with the `visible` outputs shown."""
    conn = RecordingConnection()
    sess = App(ui.TagList(), server)._create_session(conn)
    task = asyncio.create_task(sess._run())
    data = {f".clientdata_output_{id}_hidden": False for id in visible}
    conn.cause_receive(json.dumps({"method": "init", "data": data}))
    try:
        yield conn, sess
    finally:
        conn.cause_disconnect()
        await asyncio.wait_for(task, timeout=5)


@pytest.mark.asyncio
async def test_output_value_that_cant_be_encoded_is_an_output_error():
    async with running_session(good_and_bad_outputs, visible=["good", "bad"]) as (
        conn,
        sess,
    ):
        sent = await wait_for_sent(conn, lambda m: "bad" in m.get("errors", {}))
        (output_message,) = [m for m in sent if "bad" in m.get("errors", {})]

        assert output_message["values"] == {"good": "hi"}
        assert output_message["errors"]["bad"]["message"] == BAD_OUTPUT_ERROR
        assert not sess._is_closed()


@pytest.mark.asyncio
async def test_output_value_that_cant_be_encoded_is_recorded_on_its_span(
    monkeypatch: pytest.MonkeyPatch,
    otel_tracer_provider: tuple[TracerProvider, InMemorySpanExporter],
):
    monkeypatch.setenv("SHINY_OTEL_COLLECT", "all")
    with patch_otel_tracing_state(tracing_enabled=True):
        async with running_session(good_and_bad_outputs, visible=["good", "bad"]) as (
            conn,
            _,
        ):
            await wait_for_sent(conn, lambda m: "bad" in m.get("errors", {}))

    (span,) = [
        s for s in get_exported_spans(*otel_tracer_provider) if s.name == "output bad"
    ]
    assert span.status.status_code is StatusCode.ERROR
    assert [event.name for event in span.events] == ["exception"]


@pytest.mark.asyncio
async def test_send_custom_message_that_cant_be_encoded_raises_naming_its_type():
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    with pytest.raises(TypeError) as excinfo:
        await sess.send_custom_message("my-type", {"x": np.array([1, 2])})

    assert str(excinfo.value) == (
        "Can't send custom message 'my-type' to the browser: "
        "Object of type ndarray is not JSON serializable"
    )
    # meteorjson's error stays in the traceback
    assert isinstance(excinfo.value.__cause__, meteorjson.JSONEncodeError)
    assert conn.sent == []


@pytest.mark.asyncio
async def test_sync_message_that_cant_be_encoded_raises_at_the_caller():
    # `ui.Progress` sends with `_send_message_sync()`; a `Decimal` value stays a
    # `Decimal`, which can't be sent
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    with session_context(sess):
        progress = ui.Progress()
        with pytest.raises(TypeError) as excinfo:
            progress.set(message="Loading", value=decimal.Decimal("0.5"))  # type: ignore[arg-type]
    await asyncio.sleep(0)

    assert str(excinfo.value) == (
        "Can't send the 'progress' message to the browser: "
        "Object of type Decimal is not JSON serializable"
    )
    assert [json.loads(text)["progress"]["type"] for text in conn.sent] == ["open"]

    with session_context(sess), pytest.raises(TypeError, match="'notification'"):
        ui.notification_show("Saved", duration=decimal.Decimal("5"))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("key", "want_key"),
    [(ResolvedId("df"), "df"), (0, "0"), (1.5, "1.5"), (True, "true"), (None, "null")],
    ids=["str subclass", "int", "float", "bool", "None"],
)
@pytest.mark.asyncio
async def test_send_message_keys_meteorjson_rejects_beside_pre_encoded_json(
    key: object, want_key: str, monkeypatch: pytest.MonkeyPatch
):
    # Output ids are `ResolvedId`, a `str` subclass that plain `meteorjson` rejects as
    # a key. The rows must never be decoded.
    loads = meteorjson.loads
    decoded: list[object] = []

    def recording_loads(data: bytes | str) -> object:
        decoded.append(data)
        return loads(data)

    monkeypatch.setattr(meteorjson, "loads", recording_loads)
    text = await sent_text(
        {
            "values": {
                key: "a",
                "rows": meteorjson.Fragment(b"[[1]]"),
                "nan": float("nan"),
            }
        }
    )
    monkeypatch.undo()

    assert decoded == []
    assert strict_json_loads(text) == {
        "values": {want_key: "a", "rows": [[1]], "nan": None}
    }


@pytest.mark.asyncio
async def test_send_message_numpy_floats_and_named_tuples():
    text = await sent_text(
        {"custom": {"x": [np.float64(1.5), np.float64("nan"), Point(1, 2)] * 100}}
    )

    assert strict_json_loads(text) == {"custom": {"x": [1.5, None, [1, 2]] * 100}}


BOOM: OutputErrorMessage = {"message": "boom", "call": None, "type": None}


@pytest.mark.asyncio
async def test_queued_outputs_with_resolved_id_keys():
    # Output ids are `ResolvedId`, a `str` subclass that plain `meteorjson` rejects as
    # a key, which would leave out every output
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    omq = sess._outbound_message_queues
    omq.set_value(ResolvedId("out"), 1)
    omq.set_error(ResolvedId("bad"), BOOM)

    await sess._send_queued_outputs()

    (text,) = conn.sent
    assert strict_json_loads(text) == {
        "values": {"out": 1},
        "inputMessages": [],
        "errors": {"bad": BOOM},
    }


@pytest.mark.asyncio
async def test_send_message_non_str_keys():
    # e.g. pandas' `value_counts().to_dict()`
    counts = {i: i for i in range(100)}
    keys = {0: "a", None: "b", True: "c", 1.5: "d", StrColor.RED: "e"}

    text = await sent_text({"custom": {"counts": counts, "keys": keys}})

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
async def test_send_custom_message_fragment_must_be_utf8():
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    with pytest.raises(UnicodeDecodeError):
        await sess.send_custom_message("x", JsonFragment(b'"caf\xe9"'))

    assert conn.sent == []


@pytest.mark.asyncio
async def test_send_custom_message_embeds_fragment_as_object():
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    # A library `Fragment` is left out of the type but still works
    native = meteorjson.Fragment(b'{"a":[1,2]}')
    # pyrefly: ignore[bad-argument-type]
    await sess.send_custom_message("x", native)  # pyright: ignore[reportArgumentType]

    (text,) = conn.sent
    assert strict_json_loads(text) == {"custom": {"x": {"a": [1, 2]}}}


@pytest.mark.asyncio
async def test_send_custom_message_embeds_json_as_is():
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    await sess.send_custom_message("whole", JsonFragment('{"a":[1,2]}'))
    await sess.send_custom_message(
        "nested", {"rows": JsonFragment(b"[[1],[2]]"), "items": [JsonFragment("3"), 4]}
    )

    assert [strict_json_loads(text) for text in conn.sent] == [
        {"custom": {"whole": {"a": [1, 2]}}},
        {"custom": {"nested": {"rows": [[1], [2]], "items": [3, 4]}}},
    ]


@pytest.mark.asyncio
async def test_send_custom_message_accepts_orjson_fragment_top_level():
    # Compat: an `orjson.Fragment` passed as the whole message is accepted too, even
    # though `MappingOrFragment` only names `meteorjson.Fragment` in its type.
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    await sess.send_custom_message("x", orjson.Fragment(b'{"a":[1,2]}'))  # type: ignore

    (text,) = conn.sent
    assert strict_json_loads(text) == {"custom": {"x": {"a": [1, 2]}}}


@pytest.mark.asyncio
async def test_send_custom_message_accepts_orjson_fragment_nested():
    # Compat: an `orjson.Fragment` nested inside a dict and a list is accepted too.
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    await sess.send_custom_message(
        "x",
        {
            "rows": orjson.Fragment(b"[[1],[2]]"),
            "items": [orjson.Fragment(b'{"n":1}'), 2],
        },
    )

    (text,) = conn.sent
    assert strict_json_loads(text) == {
        "custom": {
            "x": {"rows": [[1], [2]], "items": [{"n": 1}, 2]},
        }
    }


@pytest.mark.asyncio
async def test_input_update_that_cant_be_encoded_raises_naming_the_input():
    sess = App(ui.TagList(), None)._create_session(MockConnection())

    with session_context(sess), pytest.raises(TypeError) as excinfo:
        ui.update_numeric("n", value=2**70)

    assert str(excinfo.value) == (
        "Can't send the update to input 'n' to the browser: "
        "Integer exceeds 64-bit range"
    )
    assert sess._outbound_message_queues.input_messages == []


class CountMessage(TypedDict):
    id: str
    n: int


@pytest.mark.asyncio
async def test_send_custom_message_accepts_any_mapping():
    # Pyright checks that a `TypedDict` and a read-only `Mapping` are accepted
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    typed: CountMessage = {"id": "a", "n": 1}
    read_only: Mapping[str, int] = MappingProxyType({"n": 2})

    await sess.send_custom_message("typed", typed)
    await sess.send_custom_message("read_only", read_only)
    await sess.send_custom_message("nested", {"inner": read_only})

    assert [strict_json_loads(text) for text in conn.sent] == [
        {"custom": {"typed": {"id": "a", "n": 1}}},
        {"custom": {"read_only": {"n": 2}}},
        {"custom": {"nested": {"inner": {"n": 2}}}},
    ]


@pytest.mark.asyncio
async def test_send_message_read_only_mapping_in_an_input_update():
    text = await sent_text(
        {"inputMessages": [{"id": "s", "message": MappingProxyType({"value": 1})}]}
    )
    assert strict_json_loads(text) == {
        "inputMessages": [{"id": "s", "message": {"value": 1}}]
    }


@pytest.mark.asyncio
async def test_send_input_message_accepts_any_mapping_or_fragment():
    # Type checkers accept a `TypedDict` and a `JsonFragment`. A library `Fragment` is
    # left out of the type, so it stays out of the public API, but still works
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    typed: CountMessage = {"id": "a", "n": 1}

    sess.send_input_message("a", typed)
    native = meteorjson.Fragment(b'{"value":2}')
    # pyrefly: ignore[bad-argument-type]
    sess.send_input_message("b", native)  # pyright: ignore[reportArgumentType]
    sess.send_input_message("c", JsonFragment('{"value":3}'))
    await sess._send_queued_outputs()

    (text,) = conn.sent
    assert strict_json_loads(text) == {
        "values": {},
        "errors": {},
        "inputMessages": [
            {"id": "a", "message": {"id": "a", "n": 1}},
            {"id": "b", "message": {"value": 2}},
            {"id": "c", "message": {"value": 3}},
        ],
    }


@pytest.mark.asyncio
async def test_send_input_message_accepts_orjson_fragment_too():
    # Compat: an `orjson.Fragment` is accepted too, even though `MappingOrFragment`
    # only names `meteorjson.Fragment` in its type.
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    sess.send_input_message("b", orjson.Fragment(b'{"value":2}'))  # type: ignore
    await sess._send_queued_outputs()

    (text,) = conn.sent
    assert strict_json_loads(text) == {
        "values": {},
        "errors": {},
        "inputMessages": [{"id": "b", "message": {"value": 2}}],
    }


@pytest.mark.asyncio
async def test_set_message_handler_accepts_any_return_type():
    # Pyright checks that these handlers are accepted; the browser gets their values
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    def numpy_number() -> np.int64:
        return np.int64(1)

    async def fragment() -> meteorjson.Fragment:
        return meteorjson.Fragment(b"[2]")

    def encoded() -> JsonFragment:
        return JsonFragment("[3]")

    def nothing() -> None:
        return None

    sess.set_message_handler("numpy_number", numpy_number)
    sess.set_message_handler("fragment", fragment)
    sess.set_message_handler("encoded", encoded)
    sess.set_message_handler("nothing", nothing)
    for tag, method in enumerate(["numpy_number", "fragment", "encoded", "nothing"]):
        await sess._dispatch({"method": method, "args": [], "tag": tag})

    assert [strict_json_loads(text) for text in conn.sent] == [
        {"response": {"tag": 0, "value": 1}},
        {"response": {"tag": 1, "value": [2]}},
        {"response": {"tag": 2, "value": [3]}},
        {"response": {"tag": 3, "value": None}},
    ]


@pytest.mark.asyncio
async def test_set_message_handler_return_value_accepts_orjson_fragment_too():
    # Compat: a handler may still return an `orjson.Fragment`, top-level or nested
    # in a dict/list, e.g. an unmigrated dependency such as py-shinywidgets.
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    def top_level() -> object:
        return orjson.Fragment(b"[2]")

    def nested() -> object:
        return {"rows": orjson.Fragment(b"[[1],[2]]"), "items": [orjson.Fragment(b"3")]}

    sess.set_message_handler("top_level", top_level)
    sess.set_message_handler("nested", nested)
    for tag, method in enumerate(["top_level", "nested"]):
        await sess._dispatch({"method": method, "args": [], "tag": tag})

    assert [strict_json_loads(text) for text in conn.sent] == [
        {"response": {"tag": 0, "value": [2]}},
        {
            "response": {
                "tag": 1,
                "value": {"rows": [[1], [2]], "items": [3]},
            }
        },
    ]


@pytest.mark.asyncio
async def test_send_custom_message_passes_str_through():
    # shinywidgets encodes its own JSON and sends the `str`; its JavaScript handler
    # calls `JSON.parse()` on it
    conn = RecordingConnection()
    sess = App(ui.TagList(), None)._create_session(conn)

    shinywidgets_message: object = '{"a":1}'
    await sess.send_custom_message("x", shinywidgets_message)  # type: ignore

    (text,) = conn.sent
    assert strict_json_loads(text) == {"custom": {"x": '{"a":1}'}}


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


async def wait_for_sent(
    conn: "RecordingConnection", cond: Callable[[dict[str, Any]], bool]
) -> list[dict[str, Any]]:
    """Wait until `conn` has sent a message meeting `cond`; return all sent so far."""

    async def poll() -> list[dict[str, Any]]:
        while True:
            sent = [json.loads(text) for text in conn.sent]
            if any(cond(m) for m in sent):
                return sent
            await asyncio.sleep(0.01)

    return await asyncio.wait_for(poll(), timeout=5)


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


@pytest.mark.asyncio
async def test_debug_log_escapes_what_the_console_cant_show(
    monkeypatch: pytest.MonkeyPatch,
):
    # Windows sends output to a file as cp1252, which has no emoji
    stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr("sys.stdout", stdout)
    conn = RecordingConnection()
    sess = App(ui.TagList(), None, debug=True)._create_session(conn)

    await sess._send_message({"custom": {"x": "caf\u00e9 \U0001f600"}})

    (text,) = conn.sent
    assert json.loads(text) == {"custom": {"x": "caf\u00e9 \U0001f600"}}
    stdout.seek(0)
    assert stdout.read() == 'SEND: {"custom":{"x":"caf\u00e9 \\U0001f600"}}\n'


@pytest.mark.asyncio
async def test_incoming_message_is_decoded_by_the_json_library(
    monkeypatch: pytest.MonkeyPatch,
):
    from shiny.session import _session

    decoded: list[str] = []

    def spy_json_to_python(text: str) -> object:
        decoded.append(text)
        return meteorjson.loads(text)

    monkeypatch.setattr(_session, "json_to_python", spy_json_to_python)
    conn = MockConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    message = json.dumps(
        {"method": "init", "data": {"x": [1, [2, 3]], "y": {"z": [4]}}}
    )
    conn.cause_receive(message)
    conn.cause_disconnect()
    await asyncio.wait_for(sess._run(), timeout=5)

    assert decoded == [message]
    # Lists anywhere in the message become tuples, so input values are read-only
    with isolate():
        assert sess.input["x"]() == (1, (2, 3))
        assert sess.input["y"]() == {"z": (4,)}


@pytest.mark.asyncio
async def test_incoming_message_with_a_lone_surrogate_closes_session():
    # A browser sends a string holding half an emoji as `"\ud83d"`, which the JSON
    # library rejects
    conn = MockConnection()
    sess = App(ui.TagList(), None)._create_session(conn)
    conn.cause_receive('{"method":"init","data":{"x":"\\ud83d"}}')

    with pytest.warns(SessionWarning, match="Invalid JSON message"):
        await asyncio.wait_for(sess._run(), timeout=5)
