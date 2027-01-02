"""Tests for date parsing/serialization of years below 1000 (issue #484)."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest

from shiny import ui
from shiny.input_handler import input_handlers
from shiny.module import ResolvedId
from shiny.ui._input_date import _as_date_attr

if TYPE_CHECKING:
    from shiny.session import Session

date_handler = input_handlers["shiny.date"]


def _handle_date(value: Any) -> Any:
    return date_handler(value, ResolvedId("d"), cast("Session", None))


class TestDateInputHandler:
    def test_unpadded_year_below_1000(self) -> None:
        # The client emits the year unpadded (JavaScript `getUTCFullYear()`),
        # e.g. "900-02-09" for Feb 9, 900.
        assert _handle_date("900-02-09") == date(900, 2, 9)

    def test_padded_year_below_1000(self) -> None:
        assert _handle_date("0066-02-03") == date(66, 2, 3)

    def test_two_digit_year_is_literal(self) -> None:
        # A year written as "66" means year 66, not 1966.
        assert _handle_date("66-02-03") == date(66, 2, 3)

    def test_regular_date_unchanged(self) -> None:
        assert _handle_date("2024-02-29") == date(2024, 2, 29)
        # `strptime` previously tolerated unpadded month/day; keep doing so.
        assert _handle_date("2024-2-9") == date(2024, 2, 9)

    def test_invalid_dates_return_none(self) -> None:
        assert _handle_date("2023-02-29") is None
        assert _handle_date("2024-13-01") is None
        assert _handle_date("not-a-date") is None
        # Non-ASCII digits should not be treated as ISO dates.
        assert _handle_date("٢٠٢٤-٠٢-٠٩") is None
        # Year 0 does not exist in the proleptic Gregorian calendar.
        assert _handle_date("0000-01-01") is None
        # Years above 9999 are not representable in `datetime.date`.
        assert _handle_date("10000-01-01") is None

    def test_none_returns_none(self) -> None:
        assert _handle_date(None) is None

    def test_date_range(self) -> None:
        assert _handle_date(["900-02-09", "2024-02-09"]) == (
            date(900, 2, 9),
            date(2024, 2, 9),
        )
        assert _handle_date(["bad", "bad"]) == (None, None)


class TestAsDateAttr:
    def test_date_object_year_below_1000_is_zero_padded(self) -> None:
        # `strftime("%Y")` emits years below 1000 unpadded on some platforms;
        # the client expects a zero-padded 4-digit year.
        assert _as_date_attr(date(900, 2, 9)) == "0900-02-09"
        assert _as_date_attr(date(66, 2, 3)) == "0066-02-03"
        assert _as_date_attr(date(1, 1, 1)) == "0001-01-01"

    def test_date_object_regular_year_unchanged(self) -> None:
        assert _as_date_attr(date(2024, 2, 9)) == "2024-02-09"

    def test_datetime_object_returns_date_only_string(self) -> None:
        assert _as_date_attr(datetime(2024, 2, 9, 12, 30)) == "2024-02-09"
        assert _as_date_attr(datetime(900, 2, 9, 12, 30)) == "0900-02-09"

    def test_string_unpadded_year_is_normalized(self) -> None:
        assert _as_date_attr("900-02-09") == "0900-02-09"

    def test_string_padded_year_unchanged(self) -> None:
        assert _as_date_attr("0900-02-09") == "0900-02-09"
        assert _as_date_attr("2024-02-09") == "2024-02-09"

    def test_empty_string_passthrough(self) -> None:
        assert _as_date_attr("") == ""

    def test_none_returns_none(self) -> None:
        assert _as_date_attr(None) is None

    def test_invalid_string_raises(self) -> None:
        with pytest.raises(ValueError):
            _as_date_attr("not-a-date")


def test_input_date_value_year_below_1000_zero_padded() -> None:
    html = str(ui.input_date("d", "Date", value=date(900, 2, 9)))
    assert 'data-initial-date="0900-02-09"' in html


def test_input_date_min_max_year_below_1000_zero_padded() -> None:
    html = str(ui.input_date("d", "Date", min=date(66, 2, 3), max=date(999, 12, 31)))
    assert 'data-min-date="0066-02-03"' in html
    assert 'data-max-date="0999-12-31"' in html
