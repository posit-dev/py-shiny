import re

import pytest
from playwright.sync_api import Page

from shiny.playwright import controller
from shiny.run import ShinyAppProc


def test_checkbox_group_kitchen(page: Page, local_app: ShinyAppProc) -> None:
    page.goto(local_app.url)

    default = controller.InputCheckboxGroup(page, "default")
    default.expect_label("Basic Checkbox Group")
    default.expect_selected([])
    controller.OutputCode(page, "default_txt").expect_value("()")

    selected = controller.InputCheckboxGroup(page, "selected")
    selected.expect_selected(["Option B", "Option C"])
    controller.OutputCode(page, "selected_txt").expect_value("('Option B', 'Option C')")

    width = controller.InputCheckboxGroup(page, "width")
    width.expect_width("30px")

    inline = controller.InputCheckboxGroup(page, "inline")
    inline.expect_inline(True)
    inline_txt = controller.OutputCode(page, "inline_txt")
    inline_txt.expect_value("()")
    # Set in wrong order
    inline.set(["Option D", "Option A"])
    inline.expect_selected(["Option A", "Option D"])
    inline_txt.expect_value("('Option A', 'Option D')")
    # Values must be listed in choices order; the error says so
    with pytest.raises(AssertionError, match="in a different order"):
        inline.expect_selected(["Option D", "Option A"], timeout=500)
    # Patterns are not checked for order; the usual error is raised
    with pytest.raises(AssertionError) as exc_info:
        inline.expect_selected([re.compile("D$"), "Option A"], timeout=500)
    assert "in a different order" not in str(exc_info.value)

    dict_values = controller.InputCheckboxGroup(page, "dict_values")
    dict_values.expect_selected([])
    dict_values.set(["value1", "value4"])
    dict_values.expect_selected(["value1", "value4"])
    dict_values_txt = controller.OutputCode(page, "dict_values_txt")
    dict_values_txt.expect_value("('value1', 'value4')")
