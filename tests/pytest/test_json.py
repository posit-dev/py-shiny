import importlib
import sys

import meteorjson
import orjson
import pytest

from shiny import _json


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
