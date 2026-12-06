"""Tests for"""

import contextlib
import random
import re
import textwrap
from types import ModuleType
from typing import Generator

import pytest
from htmltools import TagChild, TagList

from shiny import ui
from shiny._deprecated import ShinyDeprecationWarning
from shiny._namespaces import namespace_context
from shiny._utils import private_seed
from shiny.express import ui as express_ui
from shiny.ui._navs import (
    NavbarOptions,
    nav_random_int,
    navbar_options,
    navbar_options_resolve_deprecated,
)


# Fix the randomness of these functions to make the tests deterministic
@contextlib.contextmanager
def private_seed_n(n: int = 0) -> Generator[None, None, None]:
    with private_seed():
        random.seed(n)
        yield


a = ui.nav_panel("a", "a")
b = ui.nav_panel("b", "b")
c = ui.nav_panel("c", "c")
menu = ui.nav_menu(
    "Menu",
    c,
    "----",
    "Plain text",
    "----",
    ui.nav_control("Other item"),
)


def test_navset_tab_markup():
    with private_seed_n():
        x = ui.navset_tab(a, b, ui.nav_control("Some item"), menu)

    assert TagList(x).render()["html"] == textwrap.dedent("""\
        <ul class="nav nav-tabs" data-tabsetid="7776790190029">
          <li class="nav-item">
            <a data-bs-toggle="tab" data-toggle="tab" data-value="a" role="tab" class="nav-link active" href="#tab-7776790190029-0" aria-controls="tab-7776790190029-0">a</a>
          </li>
          <li class="nav-item">
            <a data-bs-toggle="tab" data-toggle="tab" data-value="b" role="tab" class="nav-link" href="#tab-7776790190029-1" aria-controls="tab-7776790190029-1">b</a>
          </li>
          <li>Some item</li>
          <li class="nav-item dropdown">
            <a class="nav-link dropdown-toggle " data-bs-toggle="dropdown" data-value="Menu" href="#" role="button">Menu</a>
            <ul class="dropdown-menu" data-tabsetid="1710475945045">
              <li>
                <a data-bs-toggle="tab" data-toggle="tab" data-value="c" role="tab" class="dropdown-item" href="#tab-1710475945045-0" aria-controls="tab-1710475945045-0">c</a>
              </li>
              <li class="dropdown-divider"></li>
              <li class="dropdown-header">Plain text</li>
              <li class="dropdown-divider"></li>
              <li>Other item</li>
            </ul>
          </li>
        </ul>
        <div class="tab-content" data-tabsetid="7776790190029">
          <div class="tab-pane active" role="tabpanel" data-value="a" id="tab-7776790190029-0">a</div>
          <div class="tab-pane" role="tabpanel" data-value="b" id="tab-7776790190029-1">b</div>
          <div class="tab-pane" role="tabpanel" data-value="c" id="tab-1710475945045-0">c</div>
        </div>""")


def test_navset_pill_markup():
    with private_seed_n():
        x = ui.navset_pill(menu, a, id="navset_pill_id")

    assert TagList(x).render()["html"] == textwrap.dedent("""\
        <ul class="nav nav-pills shiny-tab-input" id="navset_pill_id" data-tabsetid="navset_pill_id">
          <li class="nav-item dropdown">
            <a class="nav-link dropdown-toggle active" data-bs-toggle="dropdown" data-value="Menu" href="#" role="button">Menu</a>
            <ul class="dropdown-menu" data-tabsetid="7776790190029">
              <li>
                <a data-bs-toggle="tab" data-toggle="tab" data-value="c" role="tab" class="dropdown-item active" href="#tab-7776790190029-0" aria-controls="tab-7776790190029-0">c</a>
              </li>
              <li class="dropdown-divider"></li>
              <li class="dropdown-header">Plain text</li>
              <li class="dropdown-divider"></li>
              <li>Other item</li>
            </ul>
          </li>
          <li class="nav-item">
            <a data-bs-toggle="tab" data-toggle="tab" data-value="a" role="tab" class="nav-link" href="#tab-navset_pill_id-1" aria-controls="tab-navset_pill_id-1">a</a>
          </li>
        </ul>
        <div class="tab-content" data-tabsetid="navset_pill_id">
          <div class="tab-pane active" role="tabpanel" data-value="c" id="tab-7776790190029-0">c</div>
          <div class="tab-pane" role="tabpanel" data-value="a" id="tab-navset_pill_id-1">a</div>
        </div>""")


def test_navset_card_pill_markup():
    with private_seed_n():
        x = ui.navset_card_pill(
            a,
            ui.nav_menu("Menu", c),
            b,
            selected="c",
        )

    assert TagList(x).render()["html"] == textwrap.dedent("""\
        <div class="card bslib-card bslib-mb-spacing html-fill-item html-fill-container" data-bslib-card-init="">
          <div class="card-header">
            <ul class="nav nav-pills card-header-pills" data-tabsetid="7776790190029">
              <li class="nav-item">
                <a data-bs-toggle="tab" data-toggle="tab" data-value="a" role="tab" class="nav-link" href="#tab-7776790190029-0" aria-controls="tab-7776790190029-0">a</a>
              </li>
              <li class="nav-item dropdown">
                <a class="nav-link dropdown-toggle active" data-bs-toggle="dropdown" data-value="Menu" href="#" role="button">Menu</a>
                <ul class="dropdown-menu" data-tabsetid="1710475945045">
                  <li>
                    <a data-bs-toggle="tab" data-toggle="tab" data-value="c" role="tab" class="dropdown-item active" href="#tab-1710475945045-0" aria-controls="tab-1710475945045-0">c</a>
                  </li>
                </ul>
              </li>
              <li class="nav-item">
                <a data-bs-toggle="tab" data-toggle="tab" data-value="b" role="tab" class="nav-link" href="#tab-7776790190029-2" aria-controls="tab-7776790190029-2">b</a>
              </li>
            </ul>
          </div>
          <div class="card-body bslib-gap-spacing html-fill-item html-fill-container" style="margin-top:auto;margin-bottom:auto;flex:1 1 auto;">
            <div class="tab-content html-fill-item html-fill-container" data-tabsetid="7776790190029">
              <div class="tab-pane html-fill-item html-fill-container bslib-gap-spacing" role="tabpanel" data-value="a" id="tab-7776790190029-0" style="gap:0;padding:0;">a</div>
              <div class="tab-pane active html-fill-item html-fill-container bslib-gap-spacing" role="tabpanel" data-value="c" id="tab-1710475945045-0" style="gap:0;padding:0;">c</div>
              <div class="tab-pane html-fill-item html-fill-container bslib-gap-spacing" role="tabpanel" data-value="b" id="tab-7776790190029-2" style="gap:0;padding:0;">b</div>
            </div>
          </div>
          <script data-bslib-card-init="">window.bslib.Card.initializeAllCards();</script>
        </div>""")


def test_navset_bar_markup():
    with private_seed_n():
        x = ui.navset_bar(
            ui.nav_menu("Menu", "Plain text", c),
            title="Page title",
            footer="Page footer",
            header="Page header",
        )

    assert TagList(x).render()["html"] == textwrap.dedent("""\
        <nav class="navbar navbar-expand-md navbar-default" data-bs-theme="auto">
          <div class="container-fluid">
            <span class="navbar-brand">Page title</span><button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#navbar-collapse-9549180827234" aria-controls="navbar-collapse-9549180827234" aria-expanded="false" aria-label="Toggle navigation"><span class="navbar-toggler-icon"></span></button>
            <div id="navbar-collapse-9549180827234" class="collapse navbar-collapse">
              <ul class="nav navbar-nav nav-underline" data-tabsetid="7776790190029">
                <li class="nav-item dropdown">
                  <a class="nav-link dropdown-toggle active" data-bs-toggle="dropdown" data-value="Menu" href="#" role="button">Menu</a>
                  <ul class="dropdown-menu" data-tabsetid="1710475945045">
                    <li class="dropdown-header">Plain text</li>
                    <li>
                      <a data-bs-toggle="tab" data-toggle="tab" data-value="c" role="tab" class="dropdown-item active" href="#tab-1710475945045-1" aria-controls="tab-1710475945045-1">c</a>
                    </li>
                  </ul>
                </li>
              </ul>
            </div>
          </div>
        </nav>
        <div class="container-fluid html-fill-item html-fill-container">
          Page header
          <div class="tab-content html-fill-item html-fill-container" data-tabsetid="7776790190029">
            <div class="tab-pane active html-fill-item html-fill-container bslib-gap-spacing" role="tabpanel" data-value="c" id="tab-1710475945045-1" style="--bslib-navbar-margin:0;;">c</div>
          </div>
          Page footer
        </div>""")


# tabset IDs ---------------------------------------------------------------------------


def tabset_ids(x: TagChild) -> list[str]:
    """All `data-tabsetid` values in `x`, in document order."""
    return re.findall(r'data-tabsetid="([^"]*)"', TagList(x).render()["html"])


def test_navset_tabsetid_uses_the_input_id():
    x = ui.navset_tab(a, b, id="my_tabs")
    html = TagList(x).render()["html"]

    assert tabset_ids(x) == ["my_tabs", "my_tabs"]
    assert 'id="tab-my_tabs-0"' in html
    assert 'href="#tab-my_tabs-0"' in html


def test_navset_tab_links_have_aria_controls():
    html = TagList(ui.navset_tab(a, b, id="my_tabs")).render()["html"]

    assert 'href="#tab-my_tabs-0" aria-controls="tab-my_tabs-0"' in html
    assert 'href="#tab-my_tabs-1" aria-controls="tab-my_tabs-1"' in html


def test_navset_tabsetid_is_stable_across_renders():
    # The point of deriving the tabset ID from the input id: two independent
    # renders of the same navset produce byte-identical markup.
    first = TagList(ui.navset_tab(a, b, id="my_tabs")).render()["html"]
    second = TagList(ui.navset_tab(a, b, id="my_tabs")).render()["html"]

    assert first == second


def test_navset_tabsetid_is_module_namespaced():
    with namespace_context("mod"):
        x = ui.navset_tab(a, b, id="my_tabs")

    assert tabset_ids(x) == ["mod-my_tabs", "mod-my_tabs"]
    assert 'id="tab-mod-my_tabs-0"' in TagList(x).render()["html"]


def test_navset_tabsetid_is_random_when_anonymous():
    first = tabset_ids(ui.navset_tab(a, b))
    second = tabset_ids(ui.navset_tab(a, b))

    # Both the <ul> and the <div class="tab-content"> share one ID...
    assert len(first) == 2 and first[0] == first[1]
    assert re.fullmatch(r"\d{13}", first[0])
    # ...but separate renders do not, since there is no id to key off.
    assert first[0] != second[0]


def test_nav_menu_tabsetid_stays_random_inside_an_identified_navset():
    # `nav_menu()` dropdowns are nested tabsets with no id of their own, so they
    # must keep the random fallback rather than inherit the parent's ID.
    outer, dropdown, _content = tabset_ids(ui.navset_tab(a, menu, id="my_tabs"))

    assert outer == "my_tabs"
    assert re.fullmatch(r"\d{13}", dropdown)


# navbar_options() -------------------------------------------------------------------


def test_navbar_options_no_deprecated_arguments():
    options_user = navbar_options()
    result = navbar_options_resolve_deprecated(options_user)
    assert isinstance(result, NavbarOptions)
    assert result == navbar_options()


def test_navbar_options_deprecated_arguments():
    options_user = navbar_options()
    assert options_user._is_default.get("position", False)
    assert options_user._is_default.get("underline", False)

    with pytest.warns(ShinyDeprecationWarning, match="`position`, `underline`"):
        result = navbar_options_resolve_deprecated(
            options_user,
            position="static-top",
            underline=True,
        )

    assert isinstance(result, NavbarOptions)
    assert result == navbar_options()


def test_navbar_options_inverse_true():
    options_user = navbar_options()
    with pytest.warns(ShinyDeprecationWarning, match="`inverse`"):
        result = navbar_options_resolve_deprecated(options_user, inverse=True)
    assert isinstance(result, NavbarOptions)
    assert result.theme == "dark"


def test_navbar_options_inverse_false():
    options_user = navbar_options()
    with pytest.warns(ShinyDeprecationWarning, match="`inverse`"):
        result = navbar_options_resolve_deprecated(options_user, inverse=False)
    assert isinstance(result, NavbarOptions)
    assert result.theme == "light"


def test_navbar_options_inverse_invalid():
    options_user = navbar_options()
    with pytest.warns(ShinyDeprecationWarning, match="`inverse`"):
        with pytest.raises(ValueError, match="Invalid `inverse` value: 42"):
            navbar_options_resolve_deprecated(options_user, inverse=42)  # type: ignore


def test_navbar_options_conflicting_options():
    options_user = navbar_options(position="fixed-top")
    with pytest.warns(ShinyDeprecationWarning, match="`position`"):
        with pytest.warns(
            ShinyDeprecationWarning, match="`position` was provided twice"
        ):
            result = navbar_options_resolve_deprecated(
                options_user, position="fixed-bottom"
            )
    assert isinstance(result, NavbarOptions)
    assert result.position == "fixed-top"


def test_navbar_options_attribs_in_options_user():
    options_user = navbar_options(class_="my-navbar")
    result = navbar_options_resolve_deprecated(options_user)
    assert isinstance(result, NavbarOptions)
    assert result.attrs == {"class_": "my-navbar"}


def test_nav_random_int_no_collisions():
    # Tabset IDs must not collide within a page: a duplicate `data-tabsetid`
    # produces duplicate DOM ids (`tab-<tabsetid>-<index>`), which breaks
    # Bootstrap tab targeting and Playwright locators (see #2296). The ID pool
    # must be large enough that drawing many IDs never repeats in practice.
    with private_seed_n():
        ids = [nav_random_int() for _ in range(10_000)]
    assert len(set(ids)) == len(ids)


def test_navbar_options_mixed_options():
    options_user = navbar_options(position="fixed-bottom", bg="light")
    assert not options_user._is_default.get("position", False)
    assert not options_user._is_default.get("bg", False)

    with pytest.warns(ShinyDeprecationWarning, match="`bg`"):
        with pytest.warns(ShinyDeprecationWarning, match="`bg` was provided twice"):
            result = navbar_options_resolve_deprecated(options_user, bg="dark")

    assert isinstance(result, NavbarOptions)
    assert result.position == "fixed-bottom"
    assert result.bg == "light"


def test_navbar_options_all_deprecated_arguments():
    options_user = navbar_options()
    with pytest.warns(
        ShinyDeprecationWarning,
        match="arguments of `navset_bar\\(\\)` for navbar options",
    ):
        result = navbar_options_resolve_deprecated(
            options_user,
            position="static-top",
            bg="dark",
            inverse=True,
            collapsible=True,
            underline=True,
        )
    assert isinstance(result, NavbarOptions)
    assert result.theme == "dark"


def test_navbar_options_fn_caller_custom():
    options_user = navbar_options()
    with pytest.warns(
        ShinyDeprecationWarning,
        match="arguments of `custom_caller\\(\\)` for navbar options",
    ):
        result = navbar_options_resolve_deprecated(
            options_user,
            position="static-top",
            fn_caller="custom_caller",
        )
    assert isinstance(result, NavbarOptions)
    assert result == navbar_options()


@pytest.mark.parametrize("kind", ["tab", "pill", "underline"])
@pytest.mark.parametrize("api", [ui, express_ui])
def test_navset_card_attributes(
    kind: str, api: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    constructor = getattr(api, f"navset_card_{kind}")
    options = dict(
        id="my_tabs",
        full_screen=True,
        height="300px",
        min_height="100px",
        max_height="500px",
        fill=False,
        class_="my-card",
        style="border: 1px solid red;",
        data_test="ok",
    )
    if api is express_ui:
        cards: list[TagChild] = []
        monkeypatch.setattr("sys.displayhook", cards.append)
        with constructor(**options):
            pass
        card = cards[0]
    else:
        card = constructor(**options)

    html = TagList(card).render()["html"]
    outer = html.split(">", 1)[0]
    for attr in (
        "html-fill-container",
        "my-card",
        "height:300px",
        "min-height:100px",
        "max-height:500px",
        "border:1px solid red;",
        'data-test="ok"',
        'data-full-screen="false"',
    ):
        assert attr in outer.replace(": ", ":")
    assert "html-fill-item" not in outer
    assert "bslib-full-screen-enter" in html
    assert html.count(' id="my_tabs"') == 1
    assert re.search(r'<ul [^>]*id="my_tabs"', html)


@pytest.mark.parametrize("kind", ["tab", "pill", "underline"])
def test_navset_card_none_sizes(kind: str) -> None:
    constructor = getattr(ui, f"navset_card_{kind}")
    card = constructor(height=None, min_height=None, max_height=None)
    outer = TagList(card).render()["html"].split(">", 1)[0]
    assert "height:" not in outer


@pytest.mark.parametrize("kind", ["tab", "pill", "underline"])
def test_navset_card_attrs_do_not_collide_with_internal_args(kind: str) -> None:
    constructor = getattr(ui, f"navset_card_{kind}")
    card = constructor(ul_class="custom-ul")
    outer = TagList(card).render()["html"].split(">", 1)[0]
    assert 'ul-class="custom-ul"' in outer
