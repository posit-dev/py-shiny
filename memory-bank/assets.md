---
title: "Asset Management"
description: "Vendored bslib/shiny/sass/htmltools assets and the py-shiny JS bundle: key files, make targets, and pitfalls. Read before running make upgrade-html-deps or touching js/ or shiny/www/."
---

# Asset Management

py-shiny ships two kinds of client-side assets:

1. **Vendored assets** from upstream packages (bslib, shiny, sass, htmltools),
   pulled in by an R script.
2. **py-shiny's own TypeScript bundle**, built from `js/` with esbuild.

## Vendored upstream assets

```bash
make upgrade-html-deps   # Requires R installed
```

This runs `scripts/htmlDependencies.R`, which vendors compiled assets from the
upstream R packages into the repo:

- SCSS source files from bslib: `shiny/www/shared/sass/bslib/components/scss/`
- Compiled CSS for all theme presets: `shiny/www/shared/sass/preset/` (27 files)
- bslib JavaScript bundle: `shiny/www/shared/bslib/components/components.min.js`
- Upstream package versions are recorded in `shiny/_versions.py`

At the end it runs `scripts/check_html_deps.py`, which fails the import if any
`HTMLDependency` points to a script or stylesheet that no longer exists (for
example, a file upstream renamed or one the import script deletes). Run it by
hand with `uv run python scripts/check_html_deps.py`. When adding a module
with new `HTMLDependency` functions, add it to `DEP_MODULES` in that script.

Related files:

- `shiny/ui/_html_deps_*.py` — `HTMLDependency` definitions that attach these
  assets to UI components
- `components_dependencies()` — returns the bslib component dependencies; a
  component whose styles don't load is usually missing this

**Pitfall**: after running `make upgrade-html-deps`, verify the theme preset
files under `shiny/www/shared/sass/preset/` were actually updated — a partial
run can leave presets stale.

**Pitfall**: vendoring copies only the compiled JS/CSS. An upstream PR that
also changes R-generated markup (e.g. bslib's `R/sidebar.R` or `R/page.R`)
needs a matching Python port, or the new CSS/JS may target markup py-shiny
doesn't emit. To find the upstream commits a sync brings in, compare the old
and new SHAs in `shiny/www/shared/{,bslib/}_version.json`
(`gh api repos/rstudio/<repo>/compare/<old>...<new>`), then check each PR's
non-asset files.

## py-shiny TypeScript bundle

Client-side code is in `js/`:

- Sources: one directory per component under `js/` (`data-frame/`,
  `page-output/`, `spin/`, plus shared `utils/`)
- Build tool: esbuild via `js/build.ts` (entry points listed in its `opts`)
- Output: `shiny/www/py-shiny/<component>/` (minified, with source maps)
- `shiny/www/py-shiny/` is build output only: every build empties it first, so
  files from a removed entry point disappear (and the "Verify built assets" CI
  job flags them if they're still committed). Don't put hand-written files there.
  Files Python reads at runtime, like `js/brand/_brand-yml.scss`, live under `js/`
  and are listed in `copiedFiles` in `js/build.ts`, which copies them over with a
  "do not edit" header.
- Chat and Markdown streaming assets ship in the `shinychat` package, not here

```bash
make js-build        # One-time build (npm install runs automatically)
make js-watch        # Continuous rebuild on change
make js-watch-fast   # Continuous rebuild, skipping lint and minification
```

Changes under `js/` are invisible to Python apps until rebuilt — the apps load
the committed bundle from `shiny/www/py-shiny/`.

## When assets come from bslib

New Bootstrap components are developed in the R bslib package first and ported
here; the port vendors bslib's compiled JS/CSS rather than reimplementing it.
See `.agents/skills/port-from-bslib/SKILL.md` for that full workflow.
