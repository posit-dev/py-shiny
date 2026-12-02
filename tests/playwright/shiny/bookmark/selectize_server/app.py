import json

from starlette.requests import Request

from shiny import App, Inputs, Outputs, Session, module, reactive, render, ui
from shiny.module import ResolvedId

CHOICES = ["Day", "Week", "Month"]


@module.ui
def mod_ui():
    return ui.input_selectize("x", "Module X", choices=[])


@module.server
def mod_server(input: Inputs, output: Outputs, session: Session):
    ui.update_selectize("x", choices=CHOICES, server=True)


def app_ui(request: Request):
    return ui.page_fluid(
        ui.input_selectize("single", "Single", choices=[]),
        ui.input_selectize("multi", "Multiple", choices=[], multiple=True),
        mod_ui("m"),
        ui.input_action_button("reset", "Reset choices"),
        ui.input_selectize("late", "Late", choices=[]),
        ui.input_action_button("load", "Load late choices"),
        ui.output_code("late_value"),
        ui.input_bookmark_button(),
        ui.output_code("values"),
    )


def server(input: Inputs, output: Outputs, session: Session):
    session.bookmark.exclude.extend(["reset", "load"])

    ui.update_selectize("single", choices=CHOICES, server=True)
    ui.update_selectize("multi", choices=CHOICES, server=True)
    mod_server("m")

    # After the first cycle, the restored value is used up, so a later update
    # without `selected=` selects the first choice again.
    @reactive.effect
    @reactive.event(input.reset, ignore_init=True)
    def _():
        ui.update_selectize("single", choices=CHOICES, server=True)

    # A first update that runs after the first cycle doesn't use the restored value.
    @reactive.effect
    @reactive.event(input.load, ignore_init=True)
    def _():
        ui.update_selectize("late", choices=CHOICES, server=True)

    @render.code
    def late_value():
        return str(input.late())

    @render.code
    def values():
        return json.dumps(
            dict(
                single=input.single(),
                multi=list(input.multi()),
                module=input[ResolvedId("m-x")](),
            )
        )


app = App(app_ui, server, bookmark_store="url")
