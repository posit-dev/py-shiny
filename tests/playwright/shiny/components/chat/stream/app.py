from shiny import reactive
from shiny.express import render, ui

ui.page_opts(title="Hello Chat")

# Create and display the chat
chat = ui.Chat(id="chat")
chat.ui()


@reactive.effect
async def _():
    # Finish each stream before appending the next message.
    async with chat.message_stream_context() as stream:
        for chunk in ("FIRST ", "FIRST ", "FIRST"):
            await stream.append(chunk)
    await chat.append_message("SECOND SECOND SECOND")
    async with chat.message_stream_context() as stream:
        for chunk in ("THIRD ", "THIRD ", "THIRD"):
            await stream.append(chunk)
    await chat.append_message("FOURTH FOURTH FOURTH")
    await chat.append_message_stream(("FIFTH ", "FIFTH ", "FIFTH"))


"Message state:"


@render.code
def message_state():
    return str(chat.messages())  # type: ignore[reportUnknownMemberType]
