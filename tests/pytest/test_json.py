import importlib
import sys

import meteorjson
import orjson
import pytest

from shiny import _json
from shiny.session._session import encode_value
from shiny.types import JSON


def test_uses_meteorjson():
    assert _json.Fragment is meteorjson.Fragment
    assert _json.dumps is meteorjson.dumps


def test_uses_pyodides_bundled_orjson_on_emscripten(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "emscripten")
    try:
        reloaded = importlib.reload(_json)
        assert reloaded.Fragment is orjson.Fragment
        assert reloaded.dumps is orjson.dumps
    finally:
        monkeypatch.undo()
        importlib.reload(_json)


def test_json_is_embedded_on_emscripten_too(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "platform", "emscripten")
    try:
        importlib.reload(_json)
        assert (
            encode_value({"a": JSON("[1]"), "b": [JSON(b"2")]}) == b'{"a":[1],"b":[2]}'
        )
    finally:
        monkeypatch.undo()
        importlib.reload(_json)
