from __future__ import annotations

from typing import Any, cast

import pytest

from shiny import ui
from shiny.express._stub_session import ExpressStubSession


def test_progress_set_normalizes_zero():
    sent: list[dict[str, Any]] = []
    session = ExpressStubSession()
    session._send_progress = lambda type, message: sent.append(
        cast("dict[str, Any]", message)
    )

    progress = ui.Progress(min=-10, max=10, session=session)
    values: list[float] = []
    for value in (-5, 0, 5):
        progress.set(value)
        values.append(sent[-1]["value"])

    assert values == [0.25, 0.5, 0.75]


@pytest.mark.parametrize("method", ["set", "close"])
def test_progress_closed_warning_points_at_caller(method: str):
    session = ExpressStubSession()
    session._send_progress = lambda type, message: None

    progress = ui.Progress(session=session)
    progress.close()

    with pytest.warns(UserWarning, match="already closed") as record:
        getattr(progress, method)()

    assert record[0].filename == __file__
