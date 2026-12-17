"""
Shiny's JSON support.

The library Shiny encodes and decodes messages with is `meteorjson`, an actively
maintained fork of `orjson`, except on Pyodide (e.g. in Shinylive), which has no
`meteorjson` build but bundles `orjson`. The two have the same API. Use the
library through this module (`dumps()`, `loads()`, `Fragment`, ...), never directly.

`JsonFragment`, `Jsonifiable`, and `JsonifiableDict` are defined here and
re-exported by `shiny.types`. Elsewhere in Shiny, import them from `shiny.types`.
"""

from __future__ import annotations

import datetime
import numbers
import sys
from typing import Dict, Literal, Mapping, Sequence, TypeGuard, Union, cast, overload

from ._docstring import add_example

# `sys.platform`, rather than `_shinyenv.is_pyodide`, matches the `platform_system`
# marker that picks the dependency in pyproject.toml, and type checkers resolve it.
if sys.platform == "emscripten":
    from orjson import (
        OPT_NON_STR_KEYS,
        OPT_SORT_KEYS,
        Fragment,
        JSONEncodeError,
        dumps,
        loads,
    )
else:
    from meteorjson import (
        OPT_NON_STR_KEYS,
        OPT_SORT_KEYS,
        Fragment,
        JSONEncodeError,
        dumps,
        loads,
    )

__all__ = (
    "OPT_NON_STR_KEYS",
    "OPT_SORT_KEYS",
    "Fragment",
    "JSONEncodeError",
    "dumps",
    "loads",
    "Jsonifiable",
    "JsonifiableDict",
    "JsonFragment",
    "is_fragment",
    "as_fragment",
    "encode_value",
    "meteorjson_default",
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

    Parameters
    ----------
    value
        The JSON text, as a `str` or UTF-8 `bytes`. Another `JsonFragment`, a
        `meteorjson.Fragment`, or an `orjson.Fragment` is accepted too. Any other
        type raises a `TypeError`.
    """

    # Minor speed enhancements by defining __slots__ to avoid per-instance dicts and reduce memory usage
    __slots__ = ("_value", "_kind")

    _value: str | bytes | Fragment
    """The provided value"""

    _kind: Literal["str", "bytes", "fragment"]
    """The type of the stored _value"""

    def __init__(self, value: str | bytes | JsonFragment | Fragment) -> None:
        if isinstance(value, bytes):
            self._value, self._kind = value, "bytes"
        elif isinstance(value, str):
            self._value, self._kind = value, "str"
        elif isinstance(value, JsonFragment):
            self._value, self._kind = value._value, value._kind
        elif isinstance(value, Fragment):
            self._value, self._kind = value, "fragment"
        elif _is_orjson_fragment(value):
            # Another library's `Fragment` can't be embedded by the one in use
            self._value, self._kind = sys.modules["orjson"].dumps(value), "bytes"
        else:
            raise TypeError(
                "JsonFragment() takes JSON text as a `str` or `bytes`, or another "
                f"fragment, not a `{type(value).__name__}`."
            )

    def __repr__(self) -> str:
        """Return a full string representation of the JsonFragment."""
        if self._kind == "fragment":
            text = self.to_bytes()
        else:
            text = self._value

        return f"JsonFragment({text!r})"

    def to_str(self) -> str:
        """
        The JSON text, as a `str`.

        Raises
        ------
        UnicodeDecodeError
            If the fragment was made from `bytes` that aren't UTF-8.
        """
        if self._kind == "str":
            return cast(str, self._value)
        return self.to_bytes().decode("utf-8")

    def to_bytes(self) -> bytes:
        """
        The JSON text, as UTF-8 `bytes`.
        """
        if self._kind == "bytes":
            return cast(bytes, self._value)
        if self._kind == "str":
            return cast(str, self._value).encode("utf-8")

        # meteorjson / orjson return bytes
        return dumps(self._value)

    def to_fragment(self) -> Fragment:
        """
        The `Fragment` of the JSON library Shiny uses (`meteorjson`, or `orjson` on
        Pyodide), which that library embeds as it is. Shiny's own encoder uses this;
        app code rarely needs it.
        """
        if self._kind == "fragment":
            return cast(Fragment, self._value)
        return Fragment(self._value)

    def to_python(self) -> object:
        """
        Decode the JSON text into Python objects (`dict`, `list`, `str`, `int`,
        `float`, `bool`, and `None`).

        Raises
        ------
        ValueError
            If the text isn't valid JSON.
        """
        if self._kind == "fragment":
            return loads(dumps(self._value))
        return loads(cast("str | bytes", self._value))


def _is_orjson_fragment(value: object) -> bool:
    # Look orjson up rather than import it: it's optional, and a value can only be an
    # `orjson.Fragment` if code that imported orjson constructed it
    orjson = sys.modules.get("orjson")
    return orjson is not None and isinstance(value, orjson.Fragment)


def is_fragment(value: object) -> TypeGuard[JsonFragment | Fragment]:
    """
    Whether `value` is JSON that is already encoded: a `JsonFragment`, a `Fragment` of
    the JSON library in use, or an `orjson.Fragment` (from code that still constructs
    one, e.g. an unmigrated dependency). `JsonFragment(value)` converts any of them.
    """
    # The narrowed type leaves out `orjson.Fragment`, which type checkers can't see
    # (Shiny doesn't install `orjson`); `JsonFragment()` accepts it all the same.
    return isinstance(value, (JsonFragment, Fragment)) or _is_orjson_fragment(value)


@overload
def as_fragment(value: JsonFragment | Fragment) -> Fragment: ...
@overload
def as_fragment(value: object) -> Fragment | None: ...
def as_fragment(value: object) -> Fragment | None:
    """
    The `Fragment` of the JSON library in use for a `value` that `is_fragment()`,
    which that library embeds as it is; `None` for any other value. Every
    `dumps(default=)` hook should try this first.
    """
    if type(value) is JsonFragment:
        return value.to_fragment()
    if is_fragment(value):
        return JsonFragment(value).to_fragment()
    return None


def encode_value(value: object) -> bytes:
    """
    JSON-encode a value with `meteorjson`, raising `meteorjson.JSONEncodeError` (a
    `TypeError`) if it can't be encoded.

    `meteorjson` is several times faster than `json` and embeds `meteorjson.Fragment` values
    (JSON that is already encoded) as they are. Dict keys that are not exactly `str`
    (such as a `ResolvedId`, or the `int` keys of pandas' `value_counts().to_dict()`)
    are written as `json` writes them. `meteorjson` rejects integers beyond 64 bits (the
    browser would round them anyway) and strings with lone surrogates.
    """
    return dumps(
        value,
        default=meteorjson_default,
        option=OPT_NON_STR_KEYS,
    )


def meteorjson_default(value: object) -> object:
    """
    `meteorjson.dumps(default=)` hook for values `meteorjson` rejects.

    A `shiny.types.JsonFragment` is converted to a `Fragment` of the JSON library in
    use, so it's embedded as it is. So is an `orjson.Fragment`, so code that still
    constructs one (migrating from `orjson`, or an unmigrated dependency such as
    py-shinywidgets) keeps working.

    Number types such as `numpy.int64` and `numpy.float64` become `int` and `float`,
    as in Jupyter's `json_default` (and so in shinywidgets). Unlike Jupyter's, it
    doesn't turn iterables into lists, which would send a data frame as just its
    column names. Named tuples become lists, as `json` sends them. Subclasses of
    `datetime`, `date`, and `time`, such as pandas' `Timestamp`, become ISO 8601
    strings like the classes themselves, as in Jupyter; pandas' `NaT` becomes `null`.
    Other mappings, such as a `MappingProxyType`, become `dict`s. `numpy.bool_`, which
    isn't a number type, becomes `bool`.
    """
    # The common case first, without the call to `as_fragment()`: this hook runs
    # once for every value the JSON library can't encode itself
    if type(value) is JsonFragment:
        return value.to_fragment()
    fragment = as_fragment(value)
    if fragment is not None:
        return fragment
    # Look numpy up rather than import it: it's optional, and a value can only be a
    # `numpy.bool_` if numpy is already imported
    numpy = sys.modules.get("numpy")
    if numpy is not None and isinstance(value, numpy.bool_):
        return bool(value)
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        # `meteorjson` sends `NaN` and infinities as `null`
        return float(value)
    if isinstance(value, tuple):
        return list(cast("tuple[object, ...]", value))
    if isinstance(value, (datetime.date, datetime.time)):
        # pandas' `NaT` is the only one not equal to itself
        if value != value:
            return None
        return value.isoformat()
    if isinstance(value, Mapping):
        # e.g. a `MappingProxyType`; `meteorjson` only takes `dict`s
        return dict(cast("Mapping[object, object]", value))
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def decode_fragments(value: object) -> object:
    """
    Replace each `shiny.types.JsonFragment`, `meteorjson.Fragment`, or
    `orjson.Fragment` in `value` (and its nested `dict`s and `list`s) with the Python
    objects it encodes, for code that needs to read them (e.g. a data frame's rows
    given to a `snapshot_preprocess()` function).
    """
    if is_fragment(value):
        return JsonFragment(value).to_python()
    if isinstance(value, dict):
        items = cast("dict[object, object]", value)
        return {key: decode_fragments(v) for key, v in items.items()}
    if isinstance(value, list):
        return [decode_fragments(v) for v in cast("list[object]", value)]
    return value
