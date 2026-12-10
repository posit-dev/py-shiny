from conftest import create_doc_example_core_fixture
from playwright.sync_api import Page, expect

from shiny.playwright import controller
from shiny.run import ShinyAppProc

app = create_doc_example_core_fixture("input_switch")


def test_input_switch_kitchen(page: Page, app: ShinyAppProc) -> None:
    page.goto(app.url)

    auto_capitalization = controller.InputSwitch(page, "auto_capitalization")
    auto_correction = controller.InputSwitch(page, "auto_correction")
    check_spelling = controller.InputSwitch(page, "check_spelling")
    smart_punctuation = controller.InputSwitch(page, "smart_punctuation")

    expect(auto_capitalization.loc_label).to_have_text("Auto-Capitalization")
    auto_capitalization.expect_label("Auto-Capitalization")
    auto_correction.expect_label("Auto-Correction")
    check_spelling.expect_label("Check Spelling")
    smart_punctuation.expect_label("Smart Punctuation")

    auto_capitalization.expect_checked(True)
    auto_correction.expect_checked(True)
    check_spelling.expect_checked(True)
    smart_punctuation.expect_checked(False)
    smart_punctuation.expect_width(None)

    preview = controller.OutputCode(page, "preview")
    expect(preview.loc).to_contain_text("smart_punctuation: False")

    smart_punctuation.set(True)
    smart_punctuation.expect_checked(True)
    expect(preview.loc).to_contain_text("smart_punctuation: True")

    auto_correction.set(False)
    auto_correction.expect_checked(False)
    expect(preview.loc).to_contain_text("auto_correction: False")
    expect(preview.loc).to_contain_text("auto_capitalization: True")

    smart_punctuation.set(False)
    smart_punctuation.expect_checked(False)
    expect(preview.loc).to_contain_text("smart_punctuation: False")
