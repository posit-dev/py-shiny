# ------------------------------------------------------------------------------------
# A Shiny Chat example showing how to use different language models via chatlas.
# To run it with all the different providers/models, you'll need API keys for each.
# Namely, OPENAI_API_KEY, ANTHROPIC_API_KEY, and GOOGLE_API_KEY.
# To see how to get these keys, see chatlas' reference:
# https://posit-dev.github.io/chatlas/reference/
# ------------------------------------------------------------------------------------

import chatlas as ctl
from app_utils import load_dotenv

from shiny import reactive
from shiny.express import input, ui

load_dotenv()

models = {
    "claude": [
        "claude-sonnet-5-5",
        "claude-opus-5-5",
        "claude-haiku-5-5",
    ],
    "openai": ["gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"],
    "google": ["gemini-3.8-flash"],
}

model_choices: dict[str, dict[str, str]] = {}
for key, value in models.items():
    model_choices[key] = dict(zip(value, value))

ui.page_opts(
    title="Shiny Chat Playground",
    fillable=True,
    fillable_mobile=True,
)

# Sidebar with input controls
with ui.sidebar(position="right"):
    ui.input_select("model", "Model", choices=model_choices)
    ui.input_select(
        "system_actor",
        "Response style",
        choices=["Chuck Norris", "Darth Vader", "Yoda", "Gandalf", "Sherlock Holmes"],
    )
    ui.input_switch("stream", "Stream", value=True)
    ui.input_slider("max_tokens", "Max Tokens", min=1, max=4096, step=1, value=100)
    ui.input_action_button("clear", "Clear chat")

# The chat component
chat = ui.Chat(id="chat")
chat.ui(width="100%")


@reactive.calc
def get_model():
    model_params = {
        "system_prompt": (
            "You are a helpful AI assistant. "
            f" Provide answers in the style of {input.system_actor()}."
        ),
        "model": input.model(),
    }

    if input.model() in models["openai"]:
        chat_client = ctl.ChatOpenAI(**model_params)
    elif input.model() in models["claude"]:
        chat_client = ctl.ChatAnthropic(**model_params)
    elif input.model() in models["google"]:
        chat_client = ctl.ChatGoogle(**model_params)
    else:
        raise ValueError(f"Invalid model: {input.model()}")

    # set_model_params() maps max_tokens to each provider's own request field.
    # There is no temperature control: current Claude and OpenAI reasoning
    # models reject non-default sampling parameters.
    chat_client.set_model_params(max_tokens=input.max_tokens())

    return chat_client


@chat.on_user_submit
async def handle_user_input(user_input: str):
    if input.stream():
        response = get_model().stream(user_input)
        await chat.append_message_stream(response)
    else:
        response = get_model().chat(user_input, echo="none")
        await chat.append_message(response)


@reactive.effect
@reactive.event(input.clear)
def _():
    chat.clear_messages()
