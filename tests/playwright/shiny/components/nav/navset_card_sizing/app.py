from shiny import App, ui

app_ui = ui.page_fluid(
    ui.navset_card_tab(
        ui.nav_panel("A", "Tab panel A"),
        ui.nav_panel("B", "Tab panel B"),
        id="tab_sized",
        height="300px",
        min_height="200px",
        max_height="400px",
        fill=True,
    ),
    ui.navset_card_pill(
        ui.nav_panel("A", "Pill panel A"),
        ui.nav_panel("B", "Pill panel B"),
        id="pill_sized",
        height="320px",
        min_height="210px",
        max_height="420px",
        fill=False,
    ),
    ui.navset_card_underline(
        ui.nav_panel("A", "Underline panel A"),
        ui.nav_panel("B", "Underline panel B"),
        id="underline_sized",
        height="340px",
        min_height="220px",
        max_height="440px",
        fill=True,
    ),
    ui.navset_card_tab(
        ui.nav_panel("A", "Default tab panel A"),
        ui.nav_panel("B", "Default tab panel B"),
        id="tab_default",
    ),
)

app = App(app_ui, server=None)
