from starlette.requests import Request

from shiny import App, Inputs, Outputs, Session, module, render, ui

CHOICES = ["Day", "Week", "Month"]


@module.ui
def mod_ui():
    return ui.input_selectize("res", "Module", choices=CHOICES, multiple=True)


def app_ui(request: Request):
    return ui.page_fluid(
        ui.input_selectize("single", "Single", choices=CHOICES, selected="Month"),
        ui.input_selectize("multiple", "Multiple", choices=CHOICES, multiple=True),
        ui.input_selectize(
            "grouped",
            "Grouped",
            choices={
                "Short": {"Day": "Daily", "Week": "Weekly"},
                "Long": {"Month": "Monthly"},
            },
            selected="Month",
        ),
        mod_ui("mod"),
        ui.output_code("single_value"),
        ui.output_code("multiple_value"),
    )


def server(input: Inputs, output: Outputs, session: Session):
    @render.code
    def single_value():
        return str(input.single())

    @render.code
    def multiple_value():
        return str(input.multiple())


app = App(app_ui, server, bookmark_store="url")
