"""
The JSON library Shiny encodes and decodes messages with: `meteorjson`, an actively
maintained fork of `orjson`, except on Pyodide (e.g. in Shinylive), which has no
`meteorjson` build but bundles `orjson`. The two have the same API. Import JSON
functionality from here, never from either library directly.
"""

import sys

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
)
