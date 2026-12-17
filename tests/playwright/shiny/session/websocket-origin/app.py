from shiny import App, Inputs, Outputs, Session, render, ui

app_ui = ui.page_fluid(ui.output_text("secret"))


def server(input: Inputs, output: Outputs, session: Session):
    @render.text
    def secret():
        return "TOP-SECRET"


app = App(app_ui, server)
