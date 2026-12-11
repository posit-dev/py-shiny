"""
Convert values to and from JSON the way Shiny does for its messages to and from the
browser.
"""

from __future__ import annotations

import datetime
import numbers
import sys
from collections.abc import Mapping
from typing import Any, Callable, cast

import orjson

__all__ = (
    "to_json",
    "from_json",
)


def to_json(
    value: object,
    *,
    default: Callable[[object], object] | None = None,
) -> str:
    """
    Encode a value as JSON, the same way Shiny encodes the messages it sends to the
    browser.

    Use it when you need the same JSON as Shiny: for example, to encode a payload once
    and send it with `session.send_custom_message()` as an `orjson.Fragment`.

    Parameters
    ----------
    value
        The value to encode. Besides `str`, `int`, `float`, `bool`, `None`, `list`,
        `tuple`, and `dict`, it can hold:

        * `orjson.Fragment` values (JSON that is already encoded), embedded as they are.
        * `datetime`, `date`, and `time` values, including pandas' `Timestamp`, as
          ISO 8601 strings (pandas' `NaT` becomes `null`).
        * `UUID` values, `Enum` members, and dataclass instances.
        * Other number types, such as `numpy.int64`, as plain numbers, and NumPy
          booleans as `true`/`false`.
        * Any mapping, such as a `MappingProxyType`, as an object.

        Dict keys that are not strings (such as `int` keys) become strings, as with
        `json.dumps()`. `NaN` and infinite numbers become `null`, since bare `NaN` and
        `Infinity` are not valid JSON.
    default
        A function called for each value that can't be encoded otherwise (e.g.
        `bytes` or a `set`). It should return a value that can be encoded, or raise
        `TypeError`.

    Returns
    -------
    :
        The JSON text.

    Raises
    ------
    TypeError
        If `value` holds something that can't be encoded, including an integer beyond
        64 bits (which the browser would round) or a string with a lone surrogate.
    UnicodeDecodeError
        If an `orjson.Fragment` in `value` isn't UTF-8.

    Examples
    --------
    ```python
    import base64

    import numpy as np
    import orjson
    from shiny.json import to_json

    to_json({"n": np.int64(2), "x": float("nan")})
    #> '{"n":2,"x":null}'


    def b64(value: object) -> object:
        if isinstance(value, bytes):
            return base64.b64encode(value).decode("ascii")
        raise TypeError


    # Encode once, then send without encoding again
    payload = to_json({"buf": b"hi"}, default=b64)
    await session.send_custom_message("my-handler", orjson.Fragment(payload))
    ```
    """
    try:
        return _to_json_bytes(value, default=default).decode()
    except orjson.JSONEncodeError as e:
        # The hook rejected a value: raise its own, clearer error (e.g. "Object of
        # type set is not JSON serializable")
        if isinstance(e.__cause__, TypeError):
            raise e.__cause__ from None
        raise


def from_json(text: str | bytes) -> Any:
    """
    Decode JSON text into Python values.

    The inverse of :func:`~shiny.json.to_json`: JSON objects become `dict`s and arrays
    become `list`s.

    Parameters
    ----------
    text
        The JSON text.

    Returns
    -------
    :
        The decoded value.

    Raises
    ------
    ValueError
        If `text` is not valid JSON.

    Examples
    --------
    ```python
    from shiny.json import from_json, to_json

    from_json(to_json({"a": (1, 2)}))
    #> {'a': [1, 2]}
    ```
    """
    return orjson.loads(text)


def _to_json_bytes(
    value: object,
    *,
    default: Callable[[object], object] | None = None,
) -> bytes:
    """
    `to_json()` as `bytes`, raising `orjson.JSONEncodeError` (a `TypeError`) as is.
    """
    return orjson.dumps(
        value,
        default=_with_default(default),
        option=orjson.OPT_NON_STR_KEYS,
    )


def _with_default(
    default: Callable[[object], object] | None,
) -> Callable[[object], object]:
    if default is None:
        return _shiny_default

    def hook(value: object) -> object:
        try:
            return _shiny_default(value)
        except TypeError:
            return default(value)

    return hook


def _shiny_default(value: object) -> object:
    """
    `orjson.dumps(default=)` hook for values `orjson` rejects.

    Number types such as `numpy.int64` and `numpy.float64` become `int` and `float`,
    as in Jupyter's `json_default` (and so in shinywidgets). Unlike Jupyter's, it
    doesn't turn iterables into lists, which would send a data frame as just its
    column names. Named tuples become lists, as `json` sends them. Subclasses of
    `datetime`, `date`, and `time`, such as pandas' `Timestamp`, become ISO 8601
    strings like the classes themselves, as in Jupyter; pandas' `NaT` becomes `null`.
    Other mappings, such as a `MappingProxyType`, become `dict`s. `numpy.bool_`, which
    isn't a number type, becomes `bool`.
    """
    # Look numpy up rather than import it: it's optional, and a value can only be a
    # `numpy.bool_` if numpy is already imported
    numpy = sys.modules.get("numpy")
    if numpy is not None and isinstance(value, numpy.bool_):
        return bool(value)
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        # `orjson` sends `NaN` and infinities as `null`
        return float(value)
    if isinstance(value, tuple):
        return list(cast("tuple[object, ...]", value))
    if isinstance(value, (datetime.date, datetime.time)):
        # pandas' `NaT` is the only one not equal to itself
        if value != value:
            return None
        return value.isoformat()
    if isinstance(value, Mapping):
        # e.g. a `MappingProxyType`; `orjson` only takes `dict`s
        return dict(cast("Mapping[object, object]", value))
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
