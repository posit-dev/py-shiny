import re

from playwright.sync_api import Page, expect

from shiny.playwright.controller import Chat
from shiny.run import ShinyAppProc


def test_bookmark_chatlas(page: Page, local_app: ShinyAppProc):

    page.goto(local_app.url)

    assert "?" not in page.url

    chat_controller = Chat(page, "chat")

    # Add timeout to potentially avoid WebKit flakiness in CI
    chat_controller.expect_greeting("Welcome!", timeout=30 * 1000)  # 30 seconds

    chat_controller.set_user_input("Testing")
    expect(chat_controller.loc_input_button).to_be_enabled()
    chat_controller.send_user_input()

    chat_controller.expect_greeting("Welcome!")
    chat_controller.expect_messages("Testing\nYou said to OpenAI: Testing")

    page.wait_for_url(re.compile(r".*\?.*"), timeout=30 * 1000)

    page.reload()

    chat_controller.expect_greeting("Welcome!")
    chat_controller.expect_messages("Testing\nYou said to OpenAI: Testing")
