import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import meteorjson
import orjson
import pytest

from shiny import _json, types
from shiny._json import decode_fragments, encode_value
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
    assert _json.dumps is meteorjson.dumps
    assert _json.loads is meteorjson.loads


def test_uses_pyodides_bundled_orjson_on_emscripten(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "emscripten")

    on_emscripten = load_json_module_copy("_json_on_emscripten")

    assert on_emscripten.Fragment is orjson.Fragment
    assert on_emscripten.dumps is orjson.dumps
    assert on_emscripten.loads is orjson.loads


def test_json_fragment_is_embedded_when_the_library_is_orjson(
    monkeypatch: pytest.MonkeyPatch,
):
    # As on Pyodide (e.g. Shinylive)
    for name in ("Fragment", "JSONEncodeError", "dumps", "loads"):
        monkeypatch.setattr(_json, name, getattr(orjson, name))
    for name in ("OPT_NON_STR_KEYS", "OPT_SORT_KEYS"):
        monkeypatch.setattr(_json, name, getattr(orjson, name))

    value = {"a": JsonFragment("[1]"), "b": [JsonFragment(b"2")]}

    assert encode_value(value) == b'{"a":[1],"b":[2]}'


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
def test_json_fragment_to_fragment_is_embedded_by_the_json_library(
    value: "str | bytes",
):
    native = JsonFragment(value).to_fragment()

    assert type(native) is meteorjson.Fragment
    assert meteorjson.dumps({"rows": native}) == b'{"rows":[[1],[2]]}'


def test_json_fragment_to_python_decodes_nested_values():
    assert JsonFragment('{"a":[1,{"b":null}]}').to_python() == {"a": [1, {"b": None}]}


def test_json_fragment_to_python_raises_for_invalid_json():
    with pytest.raises(ValueError):
        JsonFragment("{not json").to_python()


def test_json_fragment_has_no_dumps():
    assert not hasattr(JsonFragment, "dumps")


@pytest.mark.parametrize("value", ALREADY_ENCODED[2:], ids=ALREADY_ENCODED_IDS[2:])
def test_is_fragment(value: object):
    assert _json.is_fragment(value)


@pytest.mark.parametrize("value", ["[1]", b"[1]", [1], {"a": 1}, None, 1])
def test_is_fragment_is_false_for_other_values(value: object):
    assert not _json.is_fragment(value)


def test_is_fragment_does_not_import_orjson(monkeypatch: pytest.MonkeyPatch):
    # Shiny doesn't install `orjson`; a value can only be an `orjson.Fragment` if
    # the app imported `orjson` itself
    monkeypatch.delitem(sys.modules, "orjson")

    assert not _json.is_fragment("[1]")
    assert "orjson" not in sys.modules


def test_fragment_text_helper_is_gone():
    assert not hasattr(_json, "fragment_text")


def test_json_fragment_keeps_a_library_fragment_without_copying_it():
    native = meteorjson.Fragment(b"[[1],[2]]")

    fragment = JsonFragment(native)

    assert fragment.to_fragment() is native
    assert JsonFragment(fragment).to_fragment() is native
    assert repr(fragment) == "JsonFragment(b'[[1],[2]]')"


@pytest.mark.parametrize("text", ["[1]", b"[1]"])
def test_json_fragment_keeps_text_without_copying_it(text: "str | bytes"):
    fragment = JsonFragment(text)

    kept = fragment.to_str() if isinstance(text, str) else fragment.to_bytes()
    assert kept is text
    assert JsonFragment(fragment).to_fragment() is not None


def test_json_fragment_has_no_loads():
    assert not hasattr(JsonFragment, "loads")


@pytest.mark.parametrize("value", ALREADY_ENCODED[2:], ids=ALREADY_ENCODED_IDS[2:])
def test_as_fragment_gives_the_json_librarys_fragment(value: object):
    native = _json.as_fragment(value)

    assert type(native) is meteorjson.Fragment
    assert meteorjson.dumps(native) == b"[1]"


@pytest.mark.parametrize("value", ["[1]", b"[1]", [1], {"a": 1}, None, 1])
def test_as_fragment_is_none_for_other_values(value: object):
    assert _json.as_fragment(value) is None


def test_as_fragment_returns_a_library_fragment_itself():
    native = meteorjson.Fragment(b"[1]")

    assert _json.as_fragment(native) is native


@pytest.mark.parametrize("value", ALREADY_ENCODED[2:], ids=ALREADY_ENCODED_IDS[2:])
def test_decode_fragments_decodes_nested_fragments(value: object):
    assert decode_fragments({"a": [value, 2], "b": "x"}) == {"a": [[1], 2], "b": "x"}


def test_the_session_module_no_longer_defines_the_json_encoder():
    from shiny.session import _session

    for name in ("encode_value", "meteorjson_default", "decode_fragments"):
        assert not hasattr(_session, name)


def test_as_fragment_return_type_is_narrowed_by_its_argument():
    # Pyright and pyrefly check these return types: without the overloads, each
    # `return` would be an error, as the result could be `None`
    def of_json_fragment() -> "orjson.Fragment | meteorjson.Fragment":
        return _json.as_fragment(JsonFragment("[1]"))

    def of_library_fragment() -> "orjson.Fragment | meteorjson.Fragment":
        return _json.as_fragment(meteorjson.Fragment(b"[1]"))

    assert meteorjson.dumps(of_json_fragment()) == b"[1]"
    assert meteorjson.dumps(of_library_fragment()) == b"[1]"
