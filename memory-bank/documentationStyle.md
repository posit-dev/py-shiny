---
title: "Documentation Style Guide"
description: "Docstring conventions, the Quarto 2 markdown rules that docstrings must follow, the @add_example() workflow, quartodoc registration, and docs build commands. Read before writing or editing public API docstrings or examples, or touching docs/_renderer.py or docs/_extensions/."
---

# Documentation Style Guide

Conventions for writing docstrings and API examples in py-shiny. API docs are
rendered by [quartodoc](https://machow.github.io/quartodoc/) (configured in
`docs/_quartodoc-*.yml`), so docstrings must follow the conventions below to
render correctly.

## Docstring format

Use **NumPy-style (numpydoc) docstrings** with dash-underlined section headers.
(Not Google-style, and not free-form reST — though Sphinx *roles* are used for
cross-references, see below.)

- Brief one-line description first, then optional longer paragraphs.
- Section order: `Parameters`, `Returns`, `Yields`, `Raises`, `Notes`,
  `Examples`, `See Also`.
- Parameter entries are the bare name (no type — types come from annotations)
  followed by an indented description:

  ```
  Parameters
  ----------
  id
      An input id.
  label
      An input label.
  ```

- `Returns` uses a bare `:` placeholder instead of repeating the type:

  ```
  Returns
  -------
  :
      A UI element.
  ```

- `Raises` names the exception class and describes when it is raised.

## Inline markup and cross-references

- Inline code: use double backticks (reST style), e.g. ``` ``True`` ``` ,
  ``` ``None`` ``` , ``` ``"400px"`` ``` . Markdown single backticks also
  render, but match the double-backtick style of surrounding code.
- Cross-reference other API objects with Sphinx roles, using `~` to display
  only the final name segment:
  - Functions: `` :func:`~shiny.ui.update_slider` ``
  - Classes: `` :class:`~shiny.ui.AnimationOptions` ``, `` :class:`~datetime.datetime` ``
  - Also available: `` :meth:` ` ``, `` :attr:` ` ``
- `See Also` is a markdown bullet list of cross-reference roles:

  ```
  See Also
  --------
  * :func:`~shiny.ui.update_slider`
  * :class:`~shiny.ui.AnimationOptions`
  ```

- Quarto markdown (callouts, divs) is allowed in docstrings since docs are
  rendered with Quarto:

  ```
  ::: {.callout-note title="Server value"}
  A number, date, or date-time (depending on the class of value).
  :::
  ```

## Quarto 2 markdown rules

The `docs/` site renders with Quarto 2 (`q2`, from the `quarto2` package in the
`doc` extra). Its markdown parser is stricter than Pandoc: text that Quarto 1
showed as written can make a page fail to parse, and `q2 render` then skips the
page. Write docstrings so that they do not depend on the repairs in
`docs/_renderer.py`:

- Write links as markdown, `[text](url)`. A reST link (`` `text <url>`_ ``)
  fails to parse.
- Use fenced code blocks. A 4-space indented code block (including a reST
  `::` literal block) is not supported.
- Put literal HTML tags and literal brackets in backticks: `` `<button>` ``,
  `` `[Experimental]` ``. Bare tags pass through as raw HTML, and bare
  `[text]` loses its brackets.
- Close every backtick, quote, `*` and `_`. An unclosed one is a parse error,
  not literal text.
- Use a raw docstring (`r"""`) when example code has a `\n` escape. Otherwise
  the real newline breaks the docstring's indent.

What `docs/_renderer.py` does for Quarto 2 (mostly for docstrings of other
packages, e.g. htmltools and shinychat, which can't be edited here):

- Parameter tables are written as `::: {.definition-list}` divs, because
  Quarto 2 does not support Pandoc definition lists (`term` / `:   definition`).
  **Quarto 1 does not turn this div into a `<dl>`.** The public site
  (py-shiny-site) builds its API pages from the same `make quartodoc` output,
  so its Quarto version must match this.
- `escape_underscores()` for names such as `class_` and `Calc_`,
  `escape_literal_markup()` for bare brackets and lone underscores,
  `fence_indented_code_blocks()`, and `repair_docstring_indent()`.

The two vendored Lua filters in `docs/_extensions/` are patched for Quarto 2
(each change is behind a version or feature check, so Quarto 1 still works):

- `interlinks.lua`: finds the inventories from `quarto.project.directory`
  (Quarto 2 does not run filters from the page's folder) and accepts link
  targets whose backticks are not percent-encoded.
- `shinylive.lua`: Quarto 2 ignores the `serviceworkers` field of
  `add_html_dependency()` (quarto-dev/q2#1505) and has no `quarto run`
  (quarto-dev/q2#1508). On Quarto 2 the filter copies `shinylive-sw.js` to the
  site root itself, and reads the files of each app block with a Lua parser
  instead of shinylive's `codeblock-to-json.js`. When you update either
  extension from upstream, keep these patches. When those two issues are
  closed, replace the extension with the upstream copy.

The filters need q2 2.0.51 or later (`quarto.doc.attach_to_dependency()`,
`quarto.utils.dump()`, and `meta` and script attributes in
`add_html_dependency()` arrived in that version).

`docs/_quarto.yml` limits the Jupyter engine to `{python}` cells
(`engines: - jupyter: claims: [python]`). Without it, Jupyter takes the
`{shinylive-python}` blocks and every page with an app goes through a kernel.

## Input component conventions

Every `input_*()` function documents its server-side value in a
`Notes` section using the "Server value" callout shown above. This is the
canonical place to describe what `input.<id>()` returns on the server.

## Examples via `@add_example()`

Do **not** write inline `Examples` sections for public API functions. Instead,
attach runnable example apps with the `@add_example()` decorator
(`shiny/_docstring.py`):

- Examples live in `shiny/api-examples/<function_name>/` (or
  `shiny/experimental/api-examples/` for `shiny.experimental`).
- Each example directory contains `app-core.py` (Core syntax) and
  `app-express.py` (Express syntax). A single `app.py` is treated as the Core
  variant. Provide both variants whenever the function exists in both APIs.
- Support files (data, modules, `icons.py`, etc.) may sit alongside the app
  files, but must not be named `app.py` or start with `app-` — those names are
  reserved for example variants.
- `@add_example()` looks up the directory matching the function's `__name__`.
  When the example directory has a different name (e.g. several functions
  share one example), pass `example_name="other_dir"`. Prefer `example_name=`
  over the legacy `ex_dir=` relative-path parameter.
- Use `@no_example()` (optionally `@no_example("express")` /
  `@no_example("core")`) to intentionally skip an example for a function or
  for one mode.
- Examples are only injected when `SHINY_ADD_EXAMPLES=true` (set by
  `make quartodoc`), so missing examples surface as **docs build failures**,
  not import errors. The docs build fails on missing API examples — every new
  public function needs an example directory or an explicit `@no_example()`.

## Registering new API in the docs site

Adding a docstring is not enough to publish it. New public functions/classes
must be listed in the quartodoc config:

- `docs/_quartodoc-core.yml` — Core API reference
- `docs/_quartodoc-express.yml` — Express API reference
- `docs/_quartodoc-testing.yml` — Testing/controller API reference

Add entries in **alphabetical order within their section**. Express variants of
UI functions generally need entries in both the core and express files.

## Verifying docs changes

```bash
make docs           # Build with quartodoc (slow — run at the end; sets SHINY_ADD_EXAMPLES=true)
make docs-preview   # Build and serve locally
cd docs && make site  # Render the site with Quarto 2 (`q2 render`), into docs/_site
```

A successful `make docs` run is the check that examples resolve, cross-reference
roles are valid, and quartodoc YAML entries are correct. It does not check the
markdown: only `make site` finds a page that Quarto 2 can't parse. Its last
line must say that all files rendered, with no `profile-pass skipped` lines
above it. CI renders the site only on `main` and `docs-**` branches, so push to
a `docs-**` branch (or run `make site`) to check a docstring change.

## Full template

````python
from .._docstring import add_example

@add_example()
def input_foo(id: str, label: TagChild, *, width: Optional[str] = None) -> Tag:
    """
    Create a foo input control.

    Longer description if needed. Use ``double backticks`` for inline code and
    :func:`~shiny.ui.update_foo` style roles for cross-references.

    Parameters
    ----------
    id
        An input id.
    label
        An input label.
    width
        The CSS width, e.g. ``"400px"`` or ``"100%"``.

    Returns
    -------
    :
        A UI element.

    Notes
    ------
    ::: {.callout-note title="Server value"}
    A string with the current value of the foo input.
    :::

    See Also
    --------
    * :func:`~shiny.ui.update_foo`
    """
````
