import json
import re
from urllib.parse import urlencode

from playwright.sync_api import Page, expect

from shiny.playwright.controller import (
    InputActionButton,
    InputBookmarkButton,
    InputSelectize,
    OutputCode,
)
from shiny.run import ShinyAppProc


def test_selectize_server_bookmark(page: Page, local_app: ShinyAppProc) -> None:
    page.goto(local_app.url)
    values = OutputCode(page, "values")
    values.expect_value(json.dumps(dict(single="Day", multi=[], module="Day")))

    InputSelectize(page, "single").set("Week")
    InputSelectize(page, "multi").set(["Week", "Month"])
    InputSelectize(page, "m-x").set("Month")
    saved = json.dumps(dict(single="Week", multi=["Week", "Month"], module="Month"))
    # Wait for all client updates to reach the server before saving.
    values.expect_value(saved)

    InputBookmarkButton(page).click()
    link = page.locator("div.modal-body > textarea")
    expect(link).to_have_value(re.compile("_inputs_"))
    bookmark_url = link.input_value()

    # A fresh navigation avoids Firefox's form restoration on reload.
    page.goto(bookmark_url)
    values.expect_value(saved)
    InputSelectize(page, "single").expect_selected(["Week"])
    InputSelectize(page, "multi").expect_selected(["Week", "Month"])
    InputSelectize(page, "m-x").expect_selected(["Month"])

    # Later updates don't reuse the restored value.
    InputActionButton(page, "reset").click()
    values.expect_value(
        json.dumps(dict(single="Day", multi=["Week", "Month"], module="Month"))
    )


def test_selectize_server_bookmark_bad_value(
    page: Page, local_app: ShinyAppProc
) -> None:
    # A hand-edited bookmark URL can hold values that aren't strings, or aren't
    # choices. The session must keep working, and those values are dropped.
    query = urlencode(
        {
            "single": json.dumps("Year"),
            "multi": json.dumps(["Week", 1]),
            "m-x": json.dumps(["Year", "Week"]),
        }
    )
    page.goto(f"{local_app.url}?_inputs_&{query}")
    OutputCode(page, "values").expect_value(
        json.dumps(dict(single="Day", multi=[], module="Week"))
    )


def test_selectize_server_bookmark_late_update(
    page: Page, local_app: ShinyAppProc
) -> None:
    # The restored value is only used during the first reactive flush, even if it
    # was never read.
    page.goto(f"{local_app.url}?_inputs_&late={json.dumps('Week')}")
    OutputCode(page, "values").expect_value(
        json.dumps(dict(single="Day", multi=[], module="Day"))
    )
    InputActionButton(page, "load").click()
    OutputCode(page, "late_value").expect_value("Day")
