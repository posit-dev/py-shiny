import datetime
import decimal
import importlib.util
import inspect
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Callable, Mapping, get_args

import meteorjson
import orjson
import pytest

from shiny import _json, types
from shiny._json import decode_fragments, json_to_python, python_to_json
from shiny.bookmark._utils import from_json_str, to_json_str
from shiny.express._stub_session import ExpressStubSession
from shiny.session._session import AppSession, Session, SessionProxy
from shiny.types import JsonFragment


def load_json_module_copy(name: str) -> ModuleType:
    """
    Run `shiny/_json.py` again as a separate module, leaving `shiny._json` (and so
    the identity of its `JsonFragment` class) alone.
    """
    spec = importlib.util.spec_from_file_location(f"shiny.{name}", Path(_json.__file__))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_uses_meteorjson():
    assert _json.Fragment is meteorjson.Fragment
    assert _json.json_library is meteorjson


def test_uses_pyodides_bundled_orjson_on_emscripten(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "emscripten")

    on_emscripten = load_json_module_copy("_json_on_emscripten")

    assert on_emscripten.Fragment is orjson.Fragment
    assert on_emscripten.json_library is orjson


def test_json_fragment_is_embedded_when_the_library_is_orjson(
    monkeypatch: pytest.MonkeyPatch,
):
    # As on Pyodide (e.g. Shinylive)
    for name in ("Fragment", "JSONDecodeError", "JSONEncodeError"):
        monkeypatch.setattr(_json, name, getattr(orjson, name))
    for name in ("dumps", "loads", "OPT_NON_STR_KEYS", "OPT_SORT_KEYS"):
        monkeypatch.setattr(_json, f"_{name}", getattr(orjson, name))

    value = {"a": JsonFragment("[1]"), "b": [JsonFragment(b"2")]}

    assert python_to_json(value) == b'{"a":[1],"b":[2]}'


def test_types_re_exports_the_json_names():
    assert types.JsonFragment is _json.JsonFragment
    assert types.Jsonifiable is _json.Jsonifiable
    assert types.JsonifiableDict is _json.JsonifiableDict


@pytest.mark.parametrize(
    "value", [None, 123, ["[1]"], {"a": 1}, bytearray(b"[1]"), memoryview(b"[1]")]
)
def test_json_fragment_rejects_values_that_are_not_json_text(value: object):
    with pytest.raises(
        TypeError, match=r"^JsonFragment\(\) takes JSON text as a `str`"
    ):
        JsonFragment(value)  # pyright: ignore[reportArgumentType]


ALREADY_ENCODED = [
    "[1]",
    b"[1]",
    JsonFragment("[1]"),
    JsonFragment(b"[1]"),
    meteorjson.Fragment("[1]"),
    meteorjson.Fragment(b"[1]"),
    orjson.Fragment(b"[1]"),
]
ALREADY_ENCODED_IDS = [
    "str",
    "bytes",
    "JsonFragment str",
    "JsonFragment bytes",
    "meteorjson str",
    "meteorjson bytes",
    "orjson",
]


@pytest.mark.parametrize("value", ALREADY_ENCODED, ids=ALREADY_ENCODED_IDS)
def test_json_fragment_accepts_text_and_other_fragments(value: object):
    fragment = JsonFragment(value)  # pyright: ignore[reportArgumentType]

    text = fragment.to_str()
    assert type(text) is str and text == "[1]"
    encoded = fragment.to_bytes()
    assert type(encoded) is bytes and encoded == b"[1]"
    assert fragment.to_python() == [1]
    assert repr(fragment) in ("JsonFragment('[1]')", "JsonFragment(b'[1]')")


def test_json_fragment_text_is_utf8():
    assert JsonFragment('"caf\u00e9"'.encode()).to_str() == '"caf\u00e9"'
    assert JsonFragment('"café"').to_bytes() == '"café"'.encode("utf-8")
    assert JsonFragment('"café"'.encode("utf-8")).to_str() == '"café"'
    with pytest.raises(UnicodeDecodeError):
        JsonFragment(b'"caf\xe9"').to_str()


def test_json_fragment_has_no_value_attribute():
    # Its text is a `str` or `bytes` depending on how it was made; `to_str()` and
    # `to_bytes()` say which one you get
    assert not hasattr(JsonFragment("[1]"), "value")


@pytest.mark.parametrize("value", ["[[1],[2]]", b"[[1],[2]]"])
def test_json_fragment_library_fragment_is_embedded_by_the_json_library(
    value: "str | bytes",
):
    native = _json.get_fragment(JsonFragment(value))

    assert type(native) is meteorjson.Fragment
    assert meteorjson.dumps({"rows": native}) == b'{"rows":[[1],[2]]}'


def test_json_fragment_to_python_decodes_nested_values():
    assert JsonFragment('{"a":[1,{"b":null}]}').to_python() == {"a": [1, {"b": None}]}


def test_json_fragment_to_python_raises_for_invalid_json():
    with pytest.raises(ValueError):
        JsonFragment("{not json").to_python()


def test_json_fragment_has_no_dumps():
    assert not hasattr(JsonFragment, "dumps")


def test_get_fragment_does_not_import_orjson(monkeypatch: pytest.MonkeyPatch):
    # Shiny doesn't install `orjson`; a value can only be an `orjson.Fragment` if
    # the app imported `orjson` itself
    monkeypatch.delitem(sys.modules, "orjson")

    assert _json.get_fragment("[1]") is None
    assert "orjson" not in sys.modules


def test_get_fragment_is_the_only_fragment_helper():
    assert not hasattr(_json, "is_fragment")
    assert not hasattr(JsonFragment, "_to_fragment")


def test_fragment_text_helper_is_gone():
    assert not hasattr(_json, "fragment_text")


def test_json_fragment_keeps_a_library_fragment_without_copying_it():
    native = meteorjson.Fragment(b"[[1],[2]]")

    fragment = JsonFragment(native)

    assert _json.get_fragment(fragment) is native
    assert _json.get_fragment(JsonFragment(fragment)) is native
    assert repr(fragment) == "JsonFragment(b'[[1],[2]]')"


@pytest.mark.parametrize("text", ["[1]", b"[1]"])
def test_json_fragment_makes_its_library_fragment_once(text: "str | bytes"):
    fragment = JsonFragment(text)

    native = _json.get_fragment(fragment)
    assert type(native) is meteorjson.Fragment
    assert _json.get_fragment(fragment) is native
    assert _json.get_fragment(JsonFragment(fragment)) is native


def test_json_fragment_keeps_only_the_library_fragment():
    assert JsonFragment.__slots__ == ("_fragment",)
    assert not hasattr(JsonFragment("[1]"), "_kind")
    assert not hasattr(JsonFragment("[1]"), "_value")


def test_json_fragment_has_no_loads():
    assert not hasattr(JsonFragment, "loads")


@pytest.mark.parametrize("value", ALREADY_ENCODED[2:], ids=ALREADY_ENCODED_IDS[2:])
def test_get_fragment_gives_the_json_librarys_fragment(value: object):
    native = _json.get_fragment(value)

    assert type(native) is meteorjson.Fragment
    assert meteorjson.dumps(native) == b"[1]"


@pytest.mark.parametrize("value", ["[1]", b"[1]", [1], {"a": 1}, None, 1])
def test_get_fragment_is_none_for_other_values(value: object):
    assert _json.get_fragment(value) is None


def test_get_fragment_returns_a_library_fragment_itself():
    native = meteorjson.Fragment(b"[1]")

    assert _json.get_fragment(native) is native


@pytest.mark.parametrize("value", ALREADY_ENCODED[2:], ids=ALREADY_ENCODED_IDS[2:])
def test_decode_fragments_decodes_nested_fragments(value: object):
    assert decode_fragments({"a": [value, 2], "b": "x"}) == {"a": [[1], 2], "b": "x"}


def test_the_session_module_no_longer_defines_the_json_encoder():
    from shiny.session import _session

    for name in (
        "python_to_json",
        "json_to_python",
        "to_json_default",
        "decode_fragments",
    ):
        assert getattr(_session, name, None) in (None, getattr(_json, name))


def test_json_fragment_has_no_public_to_fragment():
    # It would put the JSON library's own `Fragment` type in the public API
    assert not hasattr(JsonFragment, "to_fragment")


def test_default_hook_is_named_for_any_json_library():
    assert hasattr(_json, "to_json_default")
    assert not hasattr(_json, "meteorjson_default")


def test_mapping_or_fragment_leaves_out_the_library_fragment():
    assert get_args(types.MappingOrFragment) == (Mapping[str, object], JsonFragment)


@pytest.mark.parametrize(
    "method",
    [
        Session.set_message_handler,
        AppSession.set_message_handler,
        SessionProxy.set_message_handler,
        ExpressStubSession.set_message_handler,
    ],
)
def test_message_handler_type_names_json_fragment(method: Callable[..., object]):
    handler = str(inspect.get_annotations(method)["handler"])
    assert "JsonFragment" in handler
    assert "_json.Fragment" not in handler


@pytest.mark.parametrize("inner", ["[1,2]", b"[1,2]"])
def test_json_fragment_of_encoded_value_with_a_nested_fragment(inner: "str | bytes"):
    # Shiny's queues wrap encoded messages that contain fragments; reading the outer
    # one gives the full text, with the inner one embedded as it is
    outer = JsonFragment(python_to_json({"rows": JsonFragment(inner), "n": 3}))

    assert outer.to_str() == '{"rows":[1,2],"n":3}'
    assert outer.to_bytes() == b'{"rows":[1,2],"n":3}'
    assert outer.to_python() == {"rows": [1, 2], "n": 3}


def test_json_fragment_wrapped_twice_reads_like_the_inner_one():
    inner = JsonFragment('{"a":[1,2]}')
    outer = JsonFragment(JsonFragment(inner))

    assert outer.to_str() == inner.to_str() == '{"a":[1,2]}'
    assert outer.to_bytes() == inner.to_bytes()
    assert outer.to_python() == inner.to_python() == {"a": [1, 2]}
    assert python_to_json({"x": outer}) == b'{"x":{"a":[1,2]}}'


def test_json_fragment_from_python_embeds_nested_fragments():
    rows = JsonFragment(b"[[1],[2]]")

    payload = JsonFragment.from_python({"rows": rows, "n": 3})

    assert type(payload) is JsonFragment
    assert payload.to_str() == '{"rows":[[1],[2]],"n":3}'


def test_json_fragment_from_python_uses_shinys_encoder():
    np = pytest.importorskip("numpy")

    payload = JsonFragment.from_python(
        {"n": np.int64(3), "when": datetime.date(2026, 1, 2)}
    )

    assert payload.to_python() == {"n": 3, "when": "2026-01-02"}


def test_json_fragment_from_python_raises_type_error():
    with pytest.raises(TypeError):
        JsonFragment.from_python({"bad": {1, 2}})


def test_json_dumps_cannot_read_a_json_fragment():
    # Why the docs point at `JsonFragment.from_python()` instead
    with pytest.raises(TypeError, match="JsonFragment is not JSON serializable"):
        json.dumps({"rows": JsonFragment("[1]")})


def test_dumps_and_loads_are_private():
    # Encode and decode through `python_to_json()` and `json_to_python()`
    for name in ("dumps", "loads", "OPT_NON_STR_KEYS", "OPT_SORT_KEYS"):
        assert not hasattr(_json, name)


def test_python_to_json_sort_keys():
    assert _json.python_to_json({"b": 1, "a": 2}) == b'{"b":1,"a":2}'
    assert _json.python_to_json({"b": 1, "a": 2}, sort_keys=True) == b'{"a":2,"b":1}'


def test_python_to_json_custom_default():
    assert (
        _json.python_to_json({"s": {1}}, default=lambda v: "custom")
        == b'{"s":"custom"}'
    )
    with pytest.raises(TypeError):
        _json.python_to_json({"s": {1}})


def test_bookmark_json_uses_shinys_encoder():
    np = pytest.importorskip("numpy")

    text = to_json_str({"n": np.int64(3), "rows": JsonFragment("[1]")})

    assert text == '{"n":3,"rows":[1]}'
    assert from_json_str(text) == {"n": 3, "rows": [1]}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (decimal.Decimal("1.5"), b"1.5"),
        (decimal.Decimal("-2"), b"-2.0"),
        (decimal.Decimal("NaN"), b"null"),
        (decimal.Decimal("sNaN"), b"null"),
        (decimal.Decimal("Infinity"), b"null"),
    ],
    ids=["fraction", "whole", "nan", "signaling-nan", "infinity"],
)
def test_python_to_json_sends_a_decimal_as_a_number(value: object, expected: bytes):
    # Database drivers return decimals, which aren't a `numbers.Real`
    assert python_to_json(value) == expected


def test_python_to_json_sends_a_numpy_array_as_a_list():
    np = pytest.importorskip("numpy")

    value = {
        "ints": np.array([1, 2]),
        "floats": np.array([[1.5, np.nan], [3.0, 4.0]]),
        "bools": np.array([True, False]),
        "objects": np.array([decimal.Decimal("1.5"), np.int64(2), "a"], dtype=object),
        "empty": np.array([]),
    }

    assert json_to_python(python_to_json(value)) == {
        "ints": [1, 2],
        "floats": [[1.5, None], [3.0, 4.0]],
        "bools": [True, False],
        "objects": [1.5, 2, "a"],
        "empty": [],
    }


def test_python_to_json_still_rejects_other_iterables():
    # Not every iterable has a clear JSON form (a data frame would become its
    # column names), so only lists, tuples, and numpy arrays become arrays
    for value in ({1, 2}, frozenset([1]), (i for i in range(2)), b"ab", range(2)):
        with pytest.raises(TypeError, match="is not JSON serializable"):
            python_to_json(value)
