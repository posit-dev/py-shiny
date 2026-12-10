Shiny for Python API docs
=========================

This directory contains files to generate Shiny for Python API documentation, using [Quartodoc](https://machow.github.io/quartodoc/get-started/overview.html) and [Quarto](https://quarto.org/).

## Building the docs

To build the docs, first [download and install Quarto](https://quarto.org/docs/get-started/), and then install the Python dependencies and Quarto extensions:

```bash
# Install build dependencies
make deps
```

After those dependencies are installed, build the .qmd files for Shiny, using quartodoc. This will go in the `api/` directory:

```bash
make quartodoc
```

Then you can build the docs, and serve them locally, and watch for changes to the .qmd files:

```bash
make serve
```

Alternatively, build the site just once:

```bash
make site
```

## Building on macOS

The macOS disk treats upper and lower case as the same letter. `make quartodoc` writes both `api/core/reactive.Calc.qmd` and `api/core/reactive.calc.qmd`, so on macOS the second file overwrites the first. The same happens for `Effect`/`effect` and `Value`/`value`. As a result, the local site is missing three pages, the `reactive.calc` page shows the docs for `reactive.Calc`, and links to the missing pages are broken. Linux, the CI build, and the published site are not affected.
