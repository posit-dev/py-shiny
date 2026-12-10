from urllib.parse import urlencode

import pytest
from playwright.sync_api import Page

from shiny.playwright.controller import InputSelectize, OutputCode
from shiny.run import ShinyAppProc

CHOICES = ["Day", "Week", "Month"]


def unselected(selected: list[str]) -> list[str]:
    # A multiple selectize hides chosen items from its dropdown
    return [choice for choice in CHOICES if choice not in selected]


@pytest.mark.parametrize(
    "saved_single,saved_multiple,single,multiple",
    [
        pytest.param(
            '"Week"', '["Week","Day"]', "Week", ["Day", "Week"], id="selected"
        ),
        # A saved `null` falls back to the first choice for single selects
        pytest.param("null", "null", "Day", [], id="null"),
        pytest.param('"Week"', "[]", "Week", [], id="empty"),
        # Values that are no longer choices must not break the page
        pytest.param('"Quarter"', '["Quarter"]', "Day", [], id="stale"),
    ],
)
def test_bookmark_selectize_preserves_available_choices(
    page: Page,
    local_app: ShinyAppProc,
    saved_single: str,
    saved_multiple: str,
    single: str,
    multiple: list[str],
) -> None:
    query = urlencode(
        {
            "single": saved_single,
            "multiple": saved_multiple,
            "grouped": saved_single,
            "mod-res": saved_multiple,
        }
    )
    page.goto(local_app.url + "?_inputs_&" + query)

    single_input = InputSelectize(page, "single")
    multiple_input = InputSelectize(page, "multiple")
    grouped_input = InputSelectize(page, "grouped")
    mod_input = InputSelectize(page, "mod-res")

    single_input.expect_selected([single])
    single_input.expect_choices(CHOICES)
    grouped_input.expect_selected([single])
    grouped_input.expect_choices(CHOICES)
    grouped_input.expect_choice_groups(["Short", "Long"])
    grouped_input.expect_choice_labels(["Daily", "Weekly", "Monthly"])
    for input_ in [multiple_input, mod_input]:
        input_.expect_selected(multiple)
        input_.expect_choices(unselected(multiple))

    OutputCode(page, "single_value").expect_value(single)
    OutputCode(page, "multiple_value").expect_value(
        str(tuple(multiple)) if multiple else "()"
    )

    # Choices left out of the bookmark must still be selectable
    single_input.set("Month")
    multiple_input.set(["Month"])
    single_input.expect_selected(["Month"])
    multiple_input.expect_selected(["Month"])
    OutputCode(page, "single_value").expect_value("Month")
    OutputCode(page, "multiple_value").expect_value("('Month',)")
