Shiny for Python API docs
=========================

This directory builds the API reference for Shiny for Python. The build has two steps:

1. [quartodoc](https://machow.github.io/quartodoc/get-started/overview.html) reads the docstrings of the `shiny` package and writes one `.qmd` file for each page into `api/`.
2. [Quarto 2](https://github.com/quarto-dev/q2) renders those files into a website in `_site/`. The command for Quarto 2 is `q2`.

## What you need

- Git, to get the repository.
- Python 3.11 or later.
- `make`. macOS and Linux include it. On Windows, use WSL or Git Bash.
- An internet connection for the first build. quartodoc downloads the link inventories of other packages, and Shinylive downloads the files for the example apps.

You do not install Quarto 2 separately. It is in the [`quarto2`](https://pypi.org/project/quarto2/) package on PyPI, and the `doc` dependencies of this repository include that package. The install step below puts the `q2` command into your virtual environment.

Quarto 1 is not necessary. If Quarto 1 is on your computer, it stays there. Its command is `quarto`, so the two versions do not conflict.

## Set up

Run these commands from the root of the repository.

1. Create a virtual environment and activate it.

    ```bash
    python3 -m venv .venv
    source .venv/bin/activate
    ```

2. Install the package and the dependencies for the docs. This command also installs the newest Shinylive from GitHub.

    ```bash
    make -C docs deps
    ```

3. Make sure that `q2` is version 2.0.50 or later.

    ```bash
    q2 --version
    ```

Keep the virtual environment active for all the commands below. If you open a new terminal, activate it again. Some pages run Python code when they render, and that code needs the `shiny` package from this environment.

## Build the site

Run these commands from the `docs/` directory.

1. Generate the `.qmd` files. Run this step again each time you change a docstring, `_renderer.py`, or a `_quartodoc-*.yml` file.

    ```bash
    make quartodoc
    ```

2. Render the site into `_site/`.

    ```bash
    make site
    ```

    The last line of the output gives the number of pages, for example `Rendered 440 of 440 files`. If a page does not render, the output names the file and the line.

3. To look at the site, start a local server and open <http://localhost:8080> in a browser. This command renders the site first, so you can skip step 2. It renders again when you change a `.qmd` file.

    ```bash
    make serve
    ```

    The example apps on each page use Shinylive, which needs a service worker. A service worker is a script that the browser runs in the background for one site. Open the site through the local server, not as files from the disk, or the apps do not start.

To delete the generated files and start again, run `make clean`.

## If a page does not render

Quarto 2 has a stricter markdown parser than Quarto 1. A docstring that Quarto 1 accepted can stop a page in Quarto 2. `memory-bank/documentationStyle.md` lists the rules for docstrings, and it describes what `_renderer.py` and the two Lua filters in `_extensions/` do for Quarto 2.

To read the built-in Quarto 2 documentation for an error code, run `q2 docs llms`. For example:

```bash
q2 docs llms errors/markdown/Q-2-59.md
```

On macOS, the render gives three `Q-13-4` warnings for `reactive.Calc`, `reactive.Effect`, and `reactive.Value`. The disk on macOS does not see a difference between `reactive.Calc.qmd` and `reactive.calc.qmd`, so one file of each pair is lost. Ignore these warnings on macOS.
