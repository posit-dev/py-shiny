"""
Shiny's JSON support.

The library Shiny encodes and decodes messages with is `meteorjson`, an actively
maintained fork of `orjson`, except on Pyodide (e.g. in Shinylive), which has no
`meteorjson` build but bundles `orjson`. The two have the same API. Use the
library through this module, never directly: encode with `python_to_json()` and
decode with `json_to_python()`.

`JsonFragment`, `Jsonifiable`, and `JsonifiableDict` are defined here and
re-exported by `shiny.types`. Elsewhere in Shiny, import them from `shiny.types`.
"""

from __future__ import annotations

import datetime
import decimal
import numbers
import sys
from typing import Any, Callable, Dict, Mapping, Sequence, Union, cast

from ._docstring import add_example

# `sys.platform`, rather than `_shinyenv.is_pyodide`, matches the `platform_system`
# marker that picks the dependency in pyproject.toml, and type checkers resolve it.
if sys.platform == "emscripten":
    import orjson as json_library
else:
    import meteorjson as json_library

Fragment = json_library.Fragment
JSONDecodeError = json_library.JSONDecodeError
JSONEncodeError = json_library.JSONEncodeError
# Private: encode and decode through `python_to_json()` and `json_to_python()`
_OPT_NON_STR_KEYS = json_library.OPT_NON_STR_KEYS
_OPT_SORT_KEYS = json_library.OPT_SORT_KEYS
_dumps = json_library.dumps
_loads = json_library.loads

__all__ = (
    "Fragment",
    "JSONDecodeError",
    "JSONEncodeError",
    "Jsonifiable",
    "JsonifiableDict",
    "JsonFragment",
    "get_fragment",
    "json_to_python",
    "python_to_json",
    "to_json_default",
    "decode_fragments",
)

# https://github.com/python/cpython/blob/df1eec3dae3b1eddff819fd70f58b03b3fbd0eda/Lib/json/encoder.py#L77-L95
# +-------------------+---------------+
# | Python            | JSON          |
# +===================+===============+
# | dict              | object        |
# +-------------------+---------------+
# | list, tuple       | array         |
# +-------------------+---------------+
# | str               | string        |
# +-------------------+---------------+
# | int, float        | number        |
# +-------------------+---------------+
# | True              | true          |
# +-------------------+---------------+
# | False             | false         |
# +-------------------+---------------+
# | None              | null          |
# +-------------------+---------------+
Jsonifiable = Union[
    str,
    int,
    float,
    bool,
    None,
    # Read-only `Sequence`/`Mapping` rather than invariant `List`/`Dict`, so values
    # like `dict[str, int]` type-check. The trade-off: type checkers also accept
    # other sequences (`range`, `deque`, `bytes`, ...), but only `list` and `tuple`
    # (and their subclasses) serialize; anything else raises at send time. Any
    # mapping serializes.
    Sequence["Jsonifiable"],
    Mapping[str, "Jsonifiable"],
    # JSON that is already encoded, which is embedded as it is
    "JsonFragment",
    Fragment,
]

JsonifiableDict = Dict[str, Jsonifiable]


@add_example()
class JsonFragment:
    """
    JSON that is already encoded, to send to the browser as it is.

    Wrap JSON text you've encoded yourself, with any library (e.g. `json.dumps()` or
    pandas' `DataFrame.to_json()`), and pass it to
    :meth:`~shiny.Session.send_custom_message`,
    :meth:`~shiny.Session.send_input_message`, or return it from a
    :meth:`~shiny.Session.set_message_handler` handler, as the whole value or nested
    inside one. Shiny embeds it in the message without decoding and encoding it again,
    so the browser receives the parsed value. The text must be one complete JSON
    value (such as an object, an array, or a number), but Shiny doesn't check that
    it is valid JSON.

    To combine fragments, put them in a `dict` or `list` and pass that to Shiny, or
    encode it once with :meth:`~shiny.types.JsonFragment.from_python`. Don't build it
    with `json.dumps()`, which can't read a `JsonFragment` and raises a `TypeError`.

    Parameters
    ----------
    value
        The JSON text, as a `str` or UTF-8 `bytes`. Another `JsonFragment`, a
        `meteorjson.Fragment`, or an `orjson.Fragment` is accepted too. Any other
        type raises a `TypeError`.
    """

    __slots__ = ("_fragment",)

    _fragment: Fragment

    def __init__(self, value: str | bytes | JsonFragment | Fragment) -> None:
        if isinstance(value, (str, bytes)):
            self._fragment = Fragment(value)
            return
        fragment = get_fragment(value)
        if fragment is None:
            raise TypeError(
                "JsonFragment() takes JSON text as a `str` or `bytes`, or another "
                f"fragment, not a `{type(value).__name__}`."
            )
        self._fragment = fragment

    @classmethod
    def from_python(cls, value: object) -> JsonFragment:
        """
        Encode Python objects to JSON, the way Shiny encodes the messages it sends.
        The reverse of :meth:`~shiny.types.JsonFragment.to_python`.

        Use it to encode a value once (e.g. when the app starts) instead of each time
        it's sent. A `JsonFragment` inside `value` is embedded as it is, and values
        Shiny can send, such as numpy numbers and dates, are encoded as when sent.

        Parameters
        ----------
        value
            The Python objects to encode.

        Returns
        -------
        :
            The encoded JSON.

        Raises
        ------
        TypeError
            If `value`, or a value inside it, can't be encoded.
        """
        return cls(python_to_json(value))

    def __repr__(self) -> str:
        return f"JsonFragment({self.to_bytes()!r})"

    def to_str(self) -> str:
        """
        The JSON text, as a `str`.

        Raises
        ------
        UnicodeDecodeError
            If the fragment was made from `bytes` that aren't UTF-8.
        """
        return self.to_bytes().decode("utf-8")

    def to_bytes(self) -> bytes:
        """
        The JSON text, as UTF-8 `bytes`.
        """
        return _dumps(self._fragment)

    def to_python(self) -> Jsonifiable:
        """
        Decode the JSON text into Python objects (`dict`, `list`, `str`, `int`,
        `float`, `bool`, and `None`).

        Raises
        ------
        ValueError
            If the text isn't valid JSON.
        """
        return json_to_python(self.to_bytes())


def get_fragment(value: object) -> Fragment | None:
    """
    The `Fragment` of the JSON library in use, which that library embeds as it is,
    for JSON that is already encoded (a `JsonFragment`, a library `Fragment`, or an
    `orjson.Fragment`); `None` for any other value. Every `dumps(default=)` hook
    should try this first.
    """
    if isinstance(value, JsonFragment):
        return value._fragment
    if isinstance(value, Fragment):
        return value
    return _from_orjson_fragment(value)


# Accepting an `orjson.Fragment` keeps code written for Shiny's earlier `orjson`
# support working (e.g. an unmigrated py-shinywidgets). Remove it after 2027-07-01.
def _from_orjson_fragment(value: object) -> Fragment | None:
    # Look orjson up rather than import it: it's optional, and a value can only be an
    # `orjson.Fragment` if code that imported orjson constructed it
    orjson = sys.modules.get("orjson")
    if orjson is None or not isinstance(value, orjson.Fragment):
        return None
    # Another library's `Fragment` can't be embedded by the one in use
    return Fragment(orjson.dumps(value))


def python_to_json(
    value: object,
    *,
    default: Callable[[object], object] | None = None,
    sort_keys: bool = False,
) -> bytes:
    """
    JSON-encode a value, raising `JSONEncodeError` (a `TypeError`) if it can't be
    encoded.

    `default` handles values the JSON library rejects; it's `to_json_default()`
    unless given (a custom one should call `get_fragment()` first). `sort_keys`
    sorts dict keys by code point.

    The JSON library is several times faster than `json` and embeds a `JsonFragment`
    (JSON that is already encoded) as it is. Dict keys that are not exactly `str`
    (such as a `ResolvedId`, or the `int` keys of pandas' `value_counts().to_dict()`)
    are written as `json` writes them. The library rejects integers beyond 64 bits
    (the browser would round them anyway) and strings with lone surrogates.
    """
    option = _OPT_NON_STR_KEYS | (_OPT_SORT_KEYS if sort_keys else 0)
    return _dumps(value, default=default or to_json_default, option=option)


def json_to_python(value: bytes | bytearray | memoryview[int] | str) -> Jsonifiable:
    """
    Decode a JSON-encoded value into a Python object.

    Raises `JSONDecodeError` if the value can't be decoded.
    """
    return _loads(value)


def to_json_default(value: object) -> object:
    """
    `dumps(default=)` hook for values the JSON library rejects.

    A `shiny.types.JsonFragment` is converted to a `Fragment` of the JSON library in
    use, so it's embedded as it is. So is an `orjson.Fragment`, so code that still
    constructs one (migrating from `orjson`, or an unmigrated dependency such as
    py-shinywidgets) keeps working.

    Number types such as `numpy.int64` and `numpy.float64` become `int` and `float`,
    as in Jupyter's `json_default` (and so in shinywidgets). So does a
    `decimal.Decimal`, which database drivers return, as a `float`; a NaN becomes
    `null`. A numpy array becomes a (nested) list, as `ndarray.tolist()` gives it.
    Unlike Jupyter's, it doesn't turn other iterables into lists, which would send a
    data frame as just its column names. Named tuples become lists, as `json` sends
    them. Subclasses of `datetime`, `date`, and `time`, such as pandas' `Timestamp`,
    become ISO 8601 strings like the classes themselves, as in Jupyter; pandas' `NaT`
    and `NA` become `null`.
    Other mappings, such as a `MappingProxyType`, become `dict`s. `numpy.bool_`, which
    isn't a number type, becomes `bool`.
    """
    fragment = get_fragment(value)
    if fragment is not None:
        return fragment
    # Look numpy up rather than import it: it's optional, and a value can only be a
    # `numpy.bool_` or array if numpy is already imported
    numpy = sys.modules.get("numpy")
    if numpy is not None:
        if isinstance(value, numpy.bool_):
            return bool(value)
        if isinstance(value, numpy.ndarray):
            # Nested lists; items the JSON library rejects come back here
            return cast(Any, value).tolist()
    # Same for pandas, whose `NA` marks a missing value in nullable columns
    pandas = sys.modules.get("pandas")
    if pandas is not None and value is pandas.NA:
        return None
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        # The JSON library sends `NaN` and infinities as `null`
        return float(value)
    if isinstance(value, decimal.Decimal):
        # Not a `numbers.Real`. `float()` raises for a signaling NaN, so send every
        # NaN as `null`, as the JSON library sends a `float` NaN.
        return None if value.is_nan() else float(value)
    if isinstance(value, tuple):
        return list(cast("tuple[object, ...]", value))
    if isinstance(value, (datetime.date, datetime.time)):
        # pandas' `NaT` is the only one not equal to itself
        if value != value:
            return None
        return value.isoformat()
    if isinstance(value, Mapping):
        # e.g. a `MappingProxyType`; the JSON library only takes `dict`s
        return dict(cast("Mapping[object, object]", value))
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def decode_fragments(value: object) -> object:
    """
    Replace each `shiny.types.JsonFragment`, library `Fragment`, or
    `orjson.Fragment` in `value` (and its nested `dict`s and `list`s) with the Python
    objects it encodes, for code that needs to read them (e.g. a data frame's rows
    given to a `snapshot_preprocess()` function).
    """
    fragment = get_fragment(value)
    if fragment is not None:
        return json_to_python(_dumps(fragment))
    if isinstance(value, dict):
        items = cast("dict[object, object]", value)
        return {key: decode_fragments(v) for key, v in items.items()}
    if isinstance(value, list):
        return [decode_fragments(v) for v in cast("list[object]", value)]
    return value
