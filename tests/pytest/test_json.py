from __future__ import annotations

import base64
import datetime
from types import MappingProxyType

import numpy as np
import orjson
import pandas as pd
import pytest

from shiny.json import from_json, to_json


def test_to_json_encodes_like_shiny_messages():
    text = to_json(
        {
            "n": np.int64(2),
            "nan": float("nan"),
            "when": datetime.date(2024, 1, 2),
            "rows": orjson.Fragment(b"[[1]]"),
            "keys": {1: "a"},
        }
    )

    assert text == (
        '{"n":2,"nan":null,"when":"2024-01-02","rows":[[1]],"keys":{"1":"a"}}'
    )


def test_to_json_encodes_numpy_bools_and_read_only_mappings():
    text = to_json({"any": np.bool_(True), "opts": MappingProxyType({"a": 1})})

    assert text == '{"any":true,"opts":{"a":1}}'


def test_to_json_calls_default_for_values_it_cannot_encode():
    def b64(value: object) -> object:
        if isinstance(value, bytes):
            return base64.b64encode(value).decode("ascii")
        raise TypeError

    assert to_json({"buf": b"hi", "n": np.int64(1)}, default=b64) == (
        '{"buf":"aGk=","n":1}'
    )


@pytest.mark.parametrize(
    "value",
    [2**70, "\ud800"],
    ids=["int beyond 64 bits", "lone surrogate"],
)
def test_to_json_raises_for_values_orjson_rejects(value: object):
    with pytest.raises(TypeError):
        to_json({"x": value})


def test_to_json_raises_when_nothing_can_encode_a_value():
    with pytest.raises(TypeError, match="^Object of type set is not JSON serializable"):
        to_json({"s": {1}})

    def never(value: object) -> object:
        raise TypeError(f"no {type(value).__name__}")

    with pytest.raises(TypeError, match="no set"):
        to_json({"s": {1}}, default=never)


def test_from_json_reverses_to_json():
    value = {"a": [1, 2.5, None, True], "b": {"c": "é"}}

    assert from_json(to_json(value)) == value
    assert from_json(to_json(value).encode()) == value


def test_from_json_rejects_invalid_json():
    with pytest.raises(ValueError):
        from_json("{oops")


def test_to_json_fragment_must_be_utf8():
    with pytest.raises(UnicodeDecodeError):
        to_json({"x": orjson.Fragment(b'"caf\xe9"')})


def test_to_json_pandas_timestamp():
    assert to_json([pd.Timestamp("2024-01-02 03:04:05"), pd.NaT]) == (
        '["2024-01-02T03:04:05",null]'
    )
