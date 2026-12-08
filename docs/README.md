Shiny for Python API docs
=========================

This directory contains files to generate Shiny for Python API documentation, using [Quartodoc](https://machow.github.io/quartodoc/get-started/overview.html) and [Quarto 2](https://github.com/quarto-dev/q2).

## Building the docs

To build the docs, install the Python dependencies. They include Quarto 2 (the `q2` command), from the [`quarto2`](https://pypi.org/project/quarto2/) package:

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
