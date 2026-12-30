"""
Which OpenTelemetry logs module `shiny.otel._core` imports.

opentelemetry-api 1.46.0 adds the public `opentelemetry.logs` module and warns
when the private `opentelemetry._logs` module is imported. Each test runs in a
fresh interpreter, with stand-in logs modules placed in `sys.modules`
before shiny is imported, so the tests don't depend on the installed version.
"""

import subprocess
import sys


def test_prefers_public_logs_module() -> None:
    run_python("""
public = logs_module()
sys.modules["opentelemetry.logs"] = public

from shiny.otel import _core

assert _core.LogRecord is public.LogRecord
assert _core.SeverityNumber is public.SeverityNumber
assert _core.get_logger_provider is public.get_logger_provider
""")


def test_falls_back_to_private_logs_module() -> None:
    run_python("""
# A `None` entry makes `import opentelemetry.logs` raise ImportError, as it
# does on opentelemetry-api older than 1.46.0.
sys.modules["opentelemetry.logs"] = None

from shiny.otel import _core

assert _core.LogRecord is private.LogRecord
assert _core.SeverityNumber is private.SeverityNumber
assert _core.get_logger_provider is private.get_logger_provider
""")


def run_python(code: str) -> None:
    # The private module in 1.46+ imports the public one, so it cannot stand
    # in for the old API when the test makes the public module unavailable.
    setup = """
import sys
import types

def logs_module():
    levels = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL")
    return types.SimpleNamespace(
        LogRecord=object(),
        SeverityNumber=types.SimpleNamespace(**{name: object() for name in levels}),
        get_logger_provider=object(),
    )

private = logs_module()
sys.modules["opentelemetry._logs"] = private
"""
    result = subprocess.run(
        [sys.executable, "-c", setup + code], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
