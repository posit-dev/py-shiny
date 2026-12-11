"""A package for building reactive web applications."""

# On Python 3.15+, these imports are deferred until first use (PEP 810); on
# older versions the declaration is ignored. Deferring `shiny._main` keeps the
# CLI/server stack (uvicorn, click, questionary, prompt_toolkit, watchfiles)
# out of `import shiny` for library, notebook, and test usage.
__lazy_modules__ = {"shiny._main"}

from ._version import __version__

from ._shinyenv import is_pyodide as _is_pyodide

# User-facing subpackages that should be available on `from shiny import *`
from . import quarto
from . import reactive
from . import render
from .session import (
    Session,
    Inputs,
    Outputs,
)
from . import session
from . import ui

# Private submodules that have some user-facing functionality
from ._app import App
from ._validation import req
from ._deprecated import *

from . import module

# OpenTelemetry support
from . import otel

# Static validation
from . import validate

if _is_pyodide:
    # In pyodide, avoid importing _main because it imports packages that aren't
    # available.
    run_app = None
else:
    from ._main import run_app


# N.B.: we intentionally don't import 'developer-facing' submodules (e.g.,
# html_dependencies) so that they aren't super visible when you `import shiny`, but
# developers who know what they're doing can import them directly.


__all__ = (
    "__version__",
    # public sub-packages
    "quarto",
    "reactive",
    "render",
    "session",
    "ui",
    "otel",
    "validate",
    # _app.py
    "App",
    # _main.py
    "run_app",
    # _modules.py
    "module",
    # _session.py
    "Session",
    "Inputs",
    "Outputs",
    # _validation.py
    "req",
    # _deprecated.py
    "render_text",
    "render_plot",
    "render_image",
    "render_ui",
    "event",
)
