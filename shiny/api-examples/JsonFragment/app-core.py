import json

from shiny import App, Inputs, Outputs, Session, reactive, ui
from shiny.types import JsonFragment

# Encode once, when the app starts, instead of each time it's sent
cities = JsonFragment(
    json.dumps([{"city": "Paris", "pop": 2.1}, {"city": "Tokyo", "pop": 14}])
)

app_ui = ui.page_fluid(
    ui.input_action_button("send", "Send the cities"),
    ui.tags.ul(id="cities"),
    ui.tags.script("""
        Shiny.addCustomMessageHandler("show_cities", function(cities) {
            $("#cities").empty();
            for (const c of cities) {
                $("<li>").text(c.city + ": " + c.pop + " million").appendTo("#cities");
            }
        });
        """),
)


def server(input: Inputs, output: Outputs, session: Session):
    @reactive.effect
    @reactive.event(input.send)
    async def _():
        await session.send_custom_message("show_cities", cities)


app = App(app_ui, server)
