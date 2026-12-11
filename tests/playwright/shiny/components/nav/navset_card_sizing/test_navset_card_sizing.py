from playwright.sync_api import Page

from shiny.playwright import controller
from shiny.run import ShinyAppProc


def test_navset_card_sizing(page: Page, local_app: ShinyAppProc) -> None:
    page.goto(local_app.url)

    tab = controller.NavsetCardTab(page, "tab_sized")
    tab.expect_height("300px")
    tab.expect_min_height("200px")
    tab.expect_max_height("400px")
    tab.expect_fill(True)

    pill = controller.NavsetCardPill(page, "pill_sized")
    pill.expect_height("320px")
    pill.expect_min_height("210px")
    pill.expect_max_height("420px")
    pill.expect_fill(False)

    underline = controller.NavsetCardUnderline(page, "underline_sized")
    underline.expect_height("340px")
    underline.expect_min_height("220px")
    underline.expect_max_height("440px")
    underline.expect_fill(True)

    tab_default = controller.NavsetCardTab(page, "tab_default")
    tab_default.expect_height(None)
    tab_default.expect_min_height(None)
    tab_default.expect_max_height(None)
    tab_default.expect_fill(True)
