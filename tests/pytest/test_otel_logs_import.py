"""
Which OpenTelemetry logs module `shiny.otel._core` imports.

opentelemetry-api 1.46.0 adds the public `opentelemetry.logs` module and warns
when the private `opentelemetry._logs` module is imported. Each test runs in a
fresh interpreter, with a stand-in `opentelemetry.logs` placed in `sys.modules`
before shiny is imported, so the tests don't depend on the installed version.
"""

import subprocess
import sys


def test_prefers_public_logs_module() -> None:
    run_python("""
import sys
import types

from opentelemetry import _logs as private

public = types.ModuleType("opentelemetry.logs")
public.LogRecord = object()
# `_core` reads severity levels at import, so copy the real members onto a
# distinct object.
public.SeverityNumber = types.SimpleNamespace(
    **{level.name: level for level in private.SeverityNumber}
)
public.get_logger_provider = object()
sys.modules["opentelemetry.logs"] = public

from shiny.otel import _core

assert _core.LogRecord is public.LogRecord
assert _core.SeverityNumber is public.SeverityNumber
assert _core.get_logger_provider is public.get_logger_provider
""")


def test_falls_back_to_private_logs_module() -> None:
    run_python("""
import sys

# A `None` entry makes `import opentelemetry.logs` raise ImportError, as it
# does on opentelemetry-api older than 1.46.0.
sys.modules["opentelemetry.logs"] = None

from opentelemetry import _logs as private

from shiny.otel import _core

assert _core.LogRecord is private.LogRecord
assert _core.SeverityNumber is private.SeverityNumber
assert _core.get_logger_provider is private.get_logger_provider
""")


def run_python(code: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
