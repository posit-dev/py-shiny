# Release Phases - Detailed Steps

## Phase 1: Prerequisites

- [ ] Check if any Shiny HTML Dependencies were updated or added. A quick signal is
      `git diff v<PREV>..origin/main -- shiny/_versions.py shiny/www/` — a bumped
      `shiny_html_deps` plus changes under `shiny/www/shared/sass/` means the theme
      presets moved.
- [ ] If yes, show the user which files changed (e.g., `git diff main -- shiny/www/shared/`) and ask if py-shinyswatch and/or py-shinywidgets need to be updated before proceeding

**py-shinyswatch is almost always affected, and the answer is Phase 4, not Phase 1.**
shinyswatch *commits* pre-built CSS — `shinyswatch/bsw5/<theme>/bootswatch.min.css`, 26
files — compiled from shiny's own theme presets by `scripts/update_themes.py`. Those files
go stale whenever shiny's preset SCSS changes, and the staleness is invisible: apps render,
just without the new component's styles.

Because the script compiles against the *installed* shiny, it can only run once the new
py-shiny is on PyPI. So nothing blocks Phase 3 — but plan on a shinyswatch release in
Phase 4 whenever the presets moved.

To confirm whether a regeneration is actually needed, grep the committed CSS for a selector
that the new shiny release added, e.g.:

```bash
# 0 matches in shinyswatch => stale
gh api repos/posit-dev/py-shinyswatch/contents/shinyswatch/bsw5/darkly/bootswatch.min.css \
  --jq '.content' | base64 -d | grep -c "offcanvas-footer"
```

py-shinywidgets does **not** vendor shiny SCSS, so it is usually unaffected.
- [ ] **Python version check**: Look up the current [Python release schedule](https://devguide.python.org/versions/) and check if any Python versions have reached end-of-life since the last release. If so, ask the user whether to drop them from the following packages during this release cycle:
  - py-shiny (`pyproject.toml`, CI workflow)
  - py-htmltools (`pyproject.toml`, CI workflow)
  - py-shinyswatch (`setup.cfg` or `pyproject.toml`, CI workflow)
  - py-shinywidgets (`setup.cfg` or `pyproject.toml`, CI workflow)
  - py-shinylive (`setup.cfg`, CI workflow)

  Also check if a new Python version should be added to test matrices (e.g., 3.13, 3.14).

Ask the user: "Were any Shiny HTML Dependencies updated or added in this release cycle? Here are the changed files: [show diff]. Does py-shinyswatch or py-shinywidgets need updating?"

---

## Phase 2: Release py-htmltools

Repo: `posit-dev/py-htmltools`

- [ ] **Confirm version**: Look up the current version (`gh api repos/posit-dev/py-htmltools/releases/latest --jq .tag_name`), suggest the next minor bump, and ask the user to confirm the release version

Follow the general package release pattern:

- [ ] Checkout branch `rc-vX.Y.Z`
- [ ] Verify `pyproject.toml` has no git-based dependencies
- [ ] Bump `__version__` in `htmltools/__init__.py` to the release version (e.g., `0.7.1`). `pyproject.toml` resolves the version from this attribute at build time (via `[tool.setuptools.dynamic]`) — it is **not** derived from the git tag, so this manual bump is required.
- [ ] Update `CHANGELOG.md`: rename `[UNRELEASED]` to `[X.Y.Z] - YYYY-MM-DD`
- [ ] Commit, push, open PR
- [ ] Wait for CI to pass
- [ ] Verify no additional commits were added beyond release prep
- [ ] **PRE-RELEASE GATE**: Present release summary (package, version, CI status, changelog, dep check) and get explicit user confirmation before proceeding
- [ ] Squash merge the RC PR into main via GitHub (this is the release commit)
- [ ] Tag the squash commit on main: `git checkout main && git pull && git tag vX.Y.Z`
- [ ] Push the tag first (before pushing main): `git push origin vX.Y.Z`
- [ ] Create GH Release. **Important**: The release title must start with `htmltools` (e.g., `htmltools 0.6.1`) — the PyPI publish workflow depends on this naming convention.
- [ ] Wait for PyPI publish to succeed
- [ ] Only after PyPI succeeds: push main to origin (`git push origin main`)

If CI fails, fix issues before continuing. If PyPI fails, delete tag and release, fix, redo.

Ask user: "Is py-htmltools being released this cycle?"

---

## Phase 3: Release py-shiny

Repo: `posit-dev/py-shiny`

- [ ] **Confirm version**: Look up the current version (`gh api repos/posit-dev/py-shiny/releases/latest --jq .tag_name`), suggest the next minor bump, and ask the user to confirm the release version
- [ ] Automatically test all shinylive examples for errors (see procedure below)
- [ ] Checkout branch `rc-vX.Y.Z`
- [ ] Verify `pyproject.toml` has no git-based dependencies (e.g., no `htmltools @ git+https://...`)
- [ ] Note: for py-shiny, tagging the commit triggers the version bump automatically (no manual `__init__.py` edit needed)
- [ ] Bump version in CHANGELOG.md
- [ ] Read every `[Unreleased]` entry against AGENTS.md's "Public-facing text" rules. Entries
      written with a fix can still compare to Shiny for R; trim them to the user-facing change.
- [ ] Update `CITATION.cff`: set `version:` to `X.Y.Z` and `date-released:` to today's date (`YYYY-MM-DD`, the intended release date).
- [ ] Commit, push, open PR
- [ ] Wait for CI to pass
- [ ] Verify no additional commits were added beyond release prep
- [ ] **PRE-RELEASE GATE**: Present release summary (package, version, CI status, changelog, dep check, shinylive test results) and get explicit user confirmation before proceeding
- [ ] Squash merge the RC PR into main via GitHub (this is the release commit)
- [ ] Tag the squash commit on main: `git checkout main && git pull && git tag vX.Y.Z && git push origin vX.Y.Z`
- [ ] Create GH Release (title: `shiny X.Y.Z`, copy changelog content, mark as Latest). **Important**: The release title must be `shiny X.Y.Z` (not `vX.Y.Z`) — the PyPI publish workflow depends on this naming convention.
- [ ] Wait for PyPI publish to succeed

### Shinylive example testing procedure

A reusable Playwright test script is available at [`references/test_shinylive_site.py`](references/test_shinylive_site.py). It:
- Takes a base URL as argument (works for local, github.io, or shinylive.io)
- First checks that the site runs the latest shinylive release: the `// Shinylive X.Y.Z`
  banner at the top of the site's `shinylive.js` must match the newest `posit-dev/shinylive`
  GitHub release. On a mismatch it exits before testing any example. Pass
  `--expect-version X.Y.Z` when a different version is intended, such as a Phase 6 local
  build of a release that isn't tagged yet
- Uses fresh browser contexts per example (no cached state)
- Appends a cache-busting `?v={timestamp}` query param
- Tests all Python examples in parallel batches of 5
- Reports pass/fail with console errors

**Usage:**
```bash
# Local (during Phase 6 build, before the release is tagged)
python references/test_shinylive_site.py "http://localhost:3000/examples/" --expect-version X.Y.Z

# github.io (after main branch deploy)
python references/test_shinylive_site.py "https://posit-dev.github.io/shinylive/py/examples/"

# shinylive.io (after deploy branch push)
python references/test_shinylive_site.py "https://shinylive.io/py/examples/"

# Phase 3: py-shiny docs site shinylive
python references/test_shinylive_site.py "https://posit-dev.github.io/py-shiny/shinylive/py/examples/"
```

**Requires:** `pip install playwright && playwright install chromium`

A full run of the 30 examples takes about 2 minutes.

After running, present results to the user:

Ask user: "I've tested all N shinylive examples. X passed, Y had errors. Here are the broken apps for you to verify: [links]. Should we proceed or investigate the errors?"

---

## Phase 4: Release py-shinyswatch

Repo: `posit-dev/py-shinyswatch`

- [ ] **Confirm version**: Look up the current version (`gh api repos/posit-dev/py-shinyswatch/releases/latest --jq .tag_name`), suggest the next minor bump, and ask the user to confirm the release version

Follow the general package release pattern (same as Phase 2), plus the theme regeneration
below when Phase 1 found that shiny's presets moved.

### Regenerating the pre-built themes

Must happen **after** the new py-shiny is on PyPI — the script compiles against the
installed shiny.

- [ ] Install the *released* shiny plus shinyswatch's dev extras into a venv. The extras
      matter: `scripts/update_themes.py` imports `black` and `sass`, and
      `scripts/get_theme_values.py` imports `tinycss2`. All are declared under
      `[options.extras_require] dev` in `setup.cfg`, so `pip install -e ".[dev]"` is the
      right move — a hand-rolled minimal venv will fail **partway through**, after all 26
      CSS files are already written but before `_bsw5.py`/`theme.py` are regenerated, which
      looks deceptively like a successful run.
- [ ] Run `make update-bootswatch` (= `python3 scripts/update_themes.py`)
- [ ] **Verify the regeneration actually took**, by grepping the regenerated CSS for a
      selector the new shiny release added — do not assume the script worked:

      ```bash
      # expect this to go from 0 -> 1, in every theme
      for f in shinyswatch/bsw5/*/bootswatch.min.css; do
        grep -c "offcanvas-footer" "$f" | grep -q '^0$' && echo "MISSING: $f"
      done
      ```

      `git status` should show ~26 modified `bootswatch.min.css` files. `_bsw5.py` and
      `theme.py` change only when the theme list or Bootstrap version changed.
- [ ] Bump `__version__` in `shinyswatch/__init__.py` (`setup.cfg` resolves the version
      from this attribute via `version = attr:`, so this is the real bump)
- [ ] Raise the shiny floor in `setup.cfg` (`install_requires`) to the new release
- [ ] `CHANGELOG.md`: follow the established wording — "Update pre-built shinyswatch themes
      for use with Shiny vX.Y.Z." — plus a line noting the new shiny floor

Ask user: "Is py-shinyswatch being released? What version? Do we need to update docs after shinylive updates?"

---

## Phase 5: Release py-shinywidgets

Repo: `posit-dev/py-shinywidgets`

- [ ] **Confirm version**: Look up the current version (`gh api repos/posit-dev/py-shinywidgets/releases/latest --jq .tag_name`), suggest the next minor bump, and ask the user to confirm the release version

Follow the general package release pattern (same as Phase 2).

Ask user: "Is py-shinywidgets being released this cycle? What version?"

---

## Phase 6: Update Shinylive (JS) repo

Repo: `posit-dev/shinylive`

### Submodule updates

- [ ] **Confirm version**: Look up the current version (`gh api repos/posit-dev/shinylive/releases/latest --jq .tag_name`), suggest the next minor bump, and ask the user to confirm the release version
- [ ] Checkout branch `rc-vX.Y.Z`
- [ ] Bump version in `package.json`
- [ ] Run `make submodules` to init all submodules
- [ ] Update **all** Python package submodules to their latest released versions — not just py-shiny:
  - `packages/py-shiny` → latest py-shiny tag
  - `packages/py-htmltools` → latest py-htmltools tag (if released this cycle)
  - `packages/py-shinywidgets` → latest py-shinywidgets tag
  - `packages/py-faicons` → check if update needed

  py-shiny and py-shinywidgets take their version from git tags. `make submodules` fetches
  both repos' tags (shinylive#253 added py-shinywidgets); if you move a submodule by hand,
  run `git fetch --tags` inside it. Without tags the wheel builds as `0.0.0.post1.dev…`, and
  every shinywidgets example 404s on its assets — in CI and in the deploy, even when the
  local build looks fine.
- [ ] **Update the PyPI-sourced pins by hand** — see "The `latest` trap" below. At minimum
      check `shinyswatch`, which tracks a py-shiny release of its own.
- [ ] **Compare every shiny-family package with PyPI**: shiny, htmltools, shinyswatch,
      shinywidgets, faicons, and shinychat. Bump each one that is behind, or tell the user why
      it can't move. shinychat is pulled in only as a shiny dependency, so its pin never moves
      on its own (it sat at 0.2.8 while 0.7.2 was out). Some can't move until Pyodide does:
      shinychat 0.7+ needs `pydantic>=2.11`, and Pyodide 0.27.7 ships 2.10.5
      (shinylive#254).
- [ ] Run `make all`. Add `make clean` first only when the Pyodide version changed: it
      throws away the ~370 MB Pyodide download, which `make all` then fetches again.
- [ ] **Check dependencies in both directions, before the first smoke run** — see
      "Bundled versions must satisfy each other" below.
- [ ] **Verify `shinylive_lock.json`** — check that ALL package versions match their latest releases. The lockfile reflects what's actually bundled. Don't trust that updating one submodule will cascade to others.
- [ ] Cross-check the built wheels: `ls build/shinylive/pyodide/*.whl` should show the
      expected versions of shiny, shinyswatch, htmltools, shinywidgets and faicons.
- [ ] Run `npm install --package-lock-only` to sync `package-lock.json` version with `package.json`
- [ ] **Grep the bundled examples for anything the new py-shiny deprecated** — see
      "Deprecations break the bundled examples" below.
- [ ] **Remove test shims the new py-shiny makes obsolete** — see "Controller shims" below.

### Controller shims

`tests/controller_shims.py` wraps a few `shiny.playwright.controller` classes for markup the
installed py-shiny controllers don't handle yet. The intent tests install py-shiny from the
`packages/py-shiny` submodule, so a shim can only go once that submodule includes the fix.
Each shim's docstring names the py-shiny PR that replaces it. For each one, check
whether the new py-shiny tag contains that PR:

```bash
git -C packages/py-shiny log --oneline --grep "#2598" --grep "#2599"
```

Delete the shim (or the part its docstring names), switch its callers in
`tests/test_examples_intent_*.py` to the plain `controller.*` class, and run
`make test-examples`. The shims for id-less components (`NavPanel.__init__`, `sidebar()`)
stay until the examples or the controllers change.

### Deprecations break the bundled examples

A py-shiny release that deprecates a renderer or UI function will make any shinylive example
still using it print a `ShinyDeprecationWarning` on load, and `make test-examples` fails on
that: `_SUSPECT_PATTERNS` in `tests/shinylive_app.py` matches `Warning\b` and `Deprecat`
(case-insensitive) in the shinylive terminal.

So for every entry in the new release's **Deprecations** changelog section:

```bash
grep -rn "render\.download\|<other deprecated API>" examples/ export_template/ site_template/
```

Migrate what turns up, in the release PR. (In v1.7.0, `examples/python/file_download_core`
used `@render.download` three times and had to move to `@render.download_button`.)
`export_template/` and `site_template/` matter too — they ship to users. Ignore hits under
`_shinylive/py`, `_shinylive/r`, `venv/`, `build/` and `packages/`: those are build output or
submodules.

### The `latest` trap: PyPI pins do not update themselves

`shinylive_requirements.json` marks some packages `{"source": "pypi", "version": "latest"}`.
**`make all` will not move them.** It runs `update_packages_lock_local`, which filters the
requirements down to `source: "local"` and then merges into the existing lockfile — PyPI
entries are carried over verbatim and never re-resolved. `"latest"` means "latest as of the
last full regen". This is how `shinyswatch` sat at 0.8.0 (April 2023) until shinylive#235
noticed, two and a half years later.

The obvious fix is unavailable: a full `make update_packages_lock` is **broken** — see
[shinylive#233](https://github.com/posit-dev/shinylive/issues/233). It moves ~28 packages
and yields a lockfile that fails at runtime with
`No known package with name 'jupyterlab_widgets'`, breaking every shinywidgets app. **Do not
run it** as part of a release.

Instead, edit the single entry, generating it with the repo's own helper so field order and
formatting match the file (this also pulls the package's real dependency specs from PyPI, so
e.g. a raised `shiny>=` floor comes along automatically):

```bash
python -c "
import sys, json; sys.path.insert(0, 'scripts')
import pyodide_packages as pp
print(json.dumps(pp._get_pypi_package_info('shinyswatch', 'latest'), indent=2))
"
```

Splice `version`, `filename`, `sha256`, `url` and `depends` into the existing block, keeping
the file's compact one-line-per-dependency style. Expect a ~5-line diff. Re-verify after
`make all` that the edit survived (it should — the local pass does not disturb it).

Harmless finding, so don't chase it: `build/shinylive/pyodide` will contain a couple of
wheels not referenced by `pyodide-lock.json` (e.g. `anyio`, `narwhals`). Those are pyodide's
own upstream versions, which shinylive's pins override in the merged lock. Both files
land on disk; only the pinned ones load. Missing `*-tests.tar` entries are likewise expected.

### Bundled versions must satisfy each other

A pin can be stale without anything in `shinylive_requirements.json` mentioning it: packages
pulled in only as dependencies (narwhals, shinychat) keep whatever version the last full
regen chose. In v1.9.0, shinylive bundled narwhals 1.12.1 while shiny required
`narwhals>=2.26.0`; shiny 1.9.0 started calling `DataFrame.iter_columns()`, and every data
frame example crashed. Bumping narwhals then broke the altair example, because Pyodide's
altair 5.4.1 warns under narwhals 2 (fixed by pinning altair 5.5.0). Both were found only
after long smoke runs. Check both directions right after `make all`:

```bash
uv run --no-project --with packaging python - <<'EOF'
import json
from packaging.version import Version
from packaging.specifiers import SpecifierSet
lock = json.load(open("shinylive_lock.json"))
pyo = {k.lower(): v for k, v in
       json.load(open("build/shinylive/pyodide/pyodide-lock.json"))["packages"].items()}
version = lambda n: lock.get(n, {}).get("version") or pyo.get(n, {}).get("version")
# 1. Does every bundled version meet what the shiny family asks for?
for top in ["shiny", "htmltools", "shinyswatch", "shinywidgets", "faicons", "shinychat"]:
    for d in lock[top].get("depends", []):
        spec = SpecifierSet(",".join(op + v for op, v in d.get("specs", [])))
        have = version(d["name"].lower())
        if have is None or (spec and Version(have) not in spec):
            print(f"{top} needs {d['name']}{spec}, bundled {have}")
# 2. Which bundled packages depend on a pin you moved? Re-test their examples.
for moved in ["narwhals"]:  # list every pin you changed
    print(moved, "is used by", [k for k, v in pyo.items()
                                if moved in [x.lower() for x in v.get("depends", [])]])
EOF
```

For each gap in (1), bump the pin with the helper above, or tell the user why it can't move.
Compiled packages (orjson, pydantic) come from Pyodide and only move with a Pyodide upgrade.
For (2), make sure each listed package still works with the new version; a newer pure-Python
release of the dependent can be pinned the same way.

### The version picker: five Python shiny minors

The site's picker offers the bundled shiny plus the earlier minors listed in
`python_releases` in `shiny_versions.json` (hand-edited; see shinylive's
`memory-bank/pythonPackageVersions.md`, "Adding a release"). Keep five minors in all: when
the bundle moves to a new minor, add the shinylive release that bundled the previous minor
(its tag, exact shiny, and the Pyodide and Python versions from its lock) and drop the oldest
entry. `make all` then copies that release's Pyodide in; check the picker on `make serve`.

### R shiny: a new webR image from r-wasm/shiny

R apps run the shiny in a webR library image from an
[r-wasm/shiny](https://github.com/r-wasm/shiny) release, chosen by `R_SHINY_VERSION` in
shinylive's `Makefile`. To move to a new R shiny, do this **before** the shinylive release
PR, once rstudio/shiny has tagged the release:

- [ ] In r-wasm/shiny (needs write access there), merge the new rstudio/shiny tag into the
      `webr-safari` branch through a PR. Keep the `Config/Needs/wasm` list in `DESCRIPTION`,
      and set `Version` to `X.Y.Z.8000`.
- [ ] Move any new hard dependency that has no webR build to `Suggests` in the fork, if shiny
      only uses it in code that can't run in webR (shiny 1.16 did this with `watcher`, used
      only by autoreload). Check the webR repo:
      `curl -s https://repo.r-wasm.org/bin/emscripten/contrib/4.6/PACKAGES`.
- [ ] Publish a release `vX.Y.Z.8000` titled `Shiny X.Y.Z.8000` from `webr-safari`. Its
      `release-file-system-image.yml` workflow builds the image and attaches
      `library.data.gz` and `library.js.metadata`.
- [ ] Check the image really has the new shiny: the build log should say
      `this is package 'shiny' version 'X.Y.Z.8000'`.
- [ ] Open a shinylive PR that sets `R_SHINY_VERSION = X.Y.Z.8000`, and rebase the release
      branch on it once merged. In the same PR, make the newest `r` entry in
      `shiny_versions.json` that shiny (`X.Y.Z`): run `make update_shiny_versions`, which
      reads CRAN, and check its R list ends at `X.Y.Z`. Nothing else catches a stale R list
      in a default build ([posit-dev/shinylive#324](https://github.com/posit-dev/shinylive/issues/324)).

rwasm, which builds the image, always takes shiny from `r-wasm/shiny@webr-safari` (its
`inst/webr-remotes` list), whatever branch or fork the release comes from. So a test release
from a fork still builds the old shiny; the image can only be tested after the PR merges.
The public webR repo (repo.r-wasm.org) also builds shiny from `webr-safari`, so the merge
reaches `webr::install("shiny")` users at its next rebuild.

### Local testing and PR

- [ ] Add and/or edit examples to use new features or API
- [ ] Run `make serve` and automatically test all local shinylive examples for errors (see procedure below)
- [ ] Commit and push RC branch
- [ ] Open a PR from `rc-vX.Y.Z` → `main` for visibility and CI
- [ ] Wait for CI to pass (if any)
- [ ] **PRE-RELEASE GATE**: Present release summary (package, version, submodule versions, build output, local test results) and get explicit user confirmation before proceeding
- [ ] Update the PR description to reflect the final set of changes (package versions, Makefile changes, etc.)
- [ ] Check PR reviews/feedback (e.g., Copilot) and address before merging

### Release and deploy

- [ ] Squash merge the RC PR into `main` via GitHub
- [ ] Tag the squash commit on main: `git checkout main && git pull && git tag vX.Y.Z && git push origin vX.Y.Z`
- [ ] **DEPLOY GATE 1 (github.io)**: Wait for the `main` branch deploy to github.io to finish. Then bust all browser caches and verify apps work on github.io using the Playwright-based example testing procedure. **Important**: When testing, always append a cache-busting query parameter (e.g., `?v={timestamp}`) to URLs or use a fresh incognito/private browser context to ensure you're testing the newly deployed version, not a cached old version. **Do NOT push to `deploy` until github.io is verified.**
- [ ] **Confirm the deployed bundle is actually the new one** before reading the sweep results.
      A stale CDN response passes the sweep while proving nothing, so check the served
      bundle rather than assuming. Note `shinylive_lock.json` is a build input at the repo
      root and is **never published** — the deploy uploads `_shinylive/`, so the served
      artifact to check is `pyodide-lock.json`:

      ```bash
      curl -s "https://posit-dev.github.io/shinylive/py/shinylive/pyodide/pyodide-lock.json?v=$(date +%s)" \
        | python -c "import json,sys; d=json.load(sys.stdin)['packages']; m={k.lower():v for k,v in d.items()}; print(m['shiny']['version'], m['shinyswatch']['version'])"
      ```

      Same path on `https://shinylive.io/...` for deploy gate 2.

      Tell the user which surface is live and which is not at this point — github.io is
      staging; shinylive.io is untouched and still serving the previous release.
- [ ] Ask user: "github.io apps have been tested — X passed, Y failed. Ready to push to `deploy` (shinylive.io)?" Get explicit confirmation.
- [ ] Only after github.io verification passes and user confirms: push to `deploy` branch (for shinylive.io) using `git push origin main:deploy`
- [ ] **DEPLOY GATE 2 (shinylive.io)**: Wait for the `deploy` branch deploy to shinylive.io to finish. Then bust all browser caches and verify apps work on shinylive.io using the same testing procedure with cache-busting (fresh incognito context or `?v={timestamp}` query params).
- [ ] Create GH Release. Check existing release note conventions (`gh api repos/posit-dev/shinylive/releases --jq '.[:3] | .[] | .body'`) and match the format used by recent releases.
      Publishing the release is what builds `shinylive-X.Y.Z.tar.gz` (`build.yml` runs on
      `release: published`); the tag alone does not. Any Phase 7 or 8 PR that tests against
      this version fails CI until that file exists, so rerun its CI only after the upload.
- [ ] Wait for release to succeed and build artifact to appear in GH Release page
- [ ] Confirm the artifact really uploaded — `gh release view vX.Y.Z --repo posit-dev/shinylive
      --json assets` should show `shinylive-X.Y.Z.tar.gz` with `state=uploaded` (it is ~435 MB,
      so it appears a while after the release object does). py-shinylive and r-shinylive users
      download this file once their daily check finds the new release, so a missing artifact
      breaks them.
- [ ] **Clean up**: kill the `make serve` dev server this phase started (port 3000) and confirm
      the port closed. See "Clean up background processes at the end of each phase" in
      `SKILL.md`.

### Local shinylive example testing procedure

**Run the repo's own smoke suite — `test_shinylive_site.py` is not a substitute for it.**

This suite moved from Playwright/TS to pytest. The old
`make examples-smoke-test` / `playwright-examples.config.ts` / `--project=py` invocations no
longer exist — they fail with `playwright-examples.config.ts does not exist`.

```bash
make test-examples                             # smoke + intent, both engines
make test-examples EXAMPLES_ENGINE=py          # one engine
make test-examples-intent EXAMPLES_ENGINE=py   # intent tests only
```

shinylive#256 renamed `make test-examples-smoke` to `make test-examples`; use the old name
on a shinylive checkout from before it.

**Keep the local loop short.** Every test boots its example in a fresh page, so the run time
is mostly the number of tests. shinylive#256 stopped booting each example twice (smoke and
intent) and replaced the fixed 2.5 s wait with a wait for Shiny to go idle; a full local run
of both engines dropped from about 13 minutes to about 5. In the v1.9.0 train the shinylive phase took about two hours,
mostly from finding problems one long run at a time. In order:

1. Run the dependency check above (seconds) and a fresh-checkout `make submodules` in a
   clean clone (about a minute). Together they catch what a test run would only find late.
2. Run the examples that use what changed first, e.g.
   `venv/bin/pytest tests -m "examples and py" -k "altair or plotly or ipyleaflet or csv"` (names of the examples whose packages moved).
3. Then the Python intent tests: `make test-examples-intent EXAMPLES_ENGINE=py`. A py-shiny
   release does not change the R side, and CI still runs both engines.
4. Push the fixes together. Every push restarts CI on the PR and cancels the run in progress.

Do not run the examples in parallel locally (`-n 6`): each worker boots its own Pyodide, and
on a 12-core laptop the Python examples took longer than a serial run and 33 of 54 tests
failed from the contention. CI's sharding is the parallelism.

Since shinylive#255, `pytest.ini` passes `-v`, so each test prints its name and result as it
finishes; when the user asks how far along a run is, report which tests have passed and
failed so far.

`EXAMPLES_SHARD` (as in `1/3`) splits the suite the way CI does. `test-deps` installs
`requirements-test.txt` plus the local `packages/py-shiny` submodule, so the suite runs
against the shiny being released.

`tests/test_examples_smoke.py` asserts three things per example: no suspect lines in the
shinylive **terminal**, no `.shiny-output-error` in the app frame, and no browser console
errors. The release skill's `test_shinylive_site.py` only covers console errors plus
tracebacks in the app iframe — it has no notion of the terminal pane, so it will happily pass
a bundle whose examples emit deprecation warnings on load. That exact gap let a broken bundle
look clean during the v1.7.0 train; only the repo's own suite caught it.

Expect one fewer test than there are examples: the `Non-Apps` category holds entries that load
a plain script into the editor and never start an app, and `exampleAppTitles()` filters them
out (`NON_APP_CATEGORIES` in `tests/shinylive_app.py`). In v1.8.0 that was 27 smoke tests
for 28 examples (54 total, counting the intent tests).

**The smoke test reads `_shinylive/`, not `build/`.** `tests/shinylive_app.py` loads
`_shinylive/<engine>/shinylive/examples.json` and the fixtures serve that directory on port
8100. So after editing an example, `make all` is not enough — run `make _shinylive`
(`rm -rf _shinylive/py _shinylive/r` first for a clean rebuild) or the suite will keep testing
the old copy and appear not to have fixed anything.

`test_shinylive_site.py` is still useful as a quick check against a running dev server. Note
the local URL layout differs from the deployed one: `make serve` binds **port 3000** and serves
examples at **`/examples/`** — `/py/examples/` exists only on the deployed site and 404s
locally. Root serves `/app/`, `/editor/`, `/examples/` and `/shinylive/`.

```bash
python references/test_shinylive_site.py "http://localhost:3000/examples/" --expect-version X.Y.Z
```

Sanity check the example counts against `examples/index.json`:

```bash
python -c "
import json; d = json.load(open('build/shinylive/examples.json'))
[print(e['engine'], sum(len(c['apps']) for c in e['examples'])) for e in d]
"
```

If release fails, delete tag and GH Release, fix, redo.

Ask user: "Which package submodules need updating?"

---

## Phase 7: Update py-shinylive

Repo: `posit-dev/py-shinylive`

py-shinylive no longer pins one assets version. `SHINYLIVE_ASSETS_VERSION_DEFAULT` in
`shinylive/_version/__init__.py` is a series (e.g. `"0.11.*"`), and users pick up the newest
patch in that series within a day. **A new shinylive patch release (Phase 6) does not need a
py-shinylive release or any constant change.**

A py-shinylive release is needed only when:

- Phase 6 started a new minor series (e.g. `0.12.0`), so `SHINYLIVE_ASSETS_VERSION_DEFAULT`
  must move; or
- py-shinylive itself has unreleased changes the user wants to ship.

- [ ] Ask user: "Is py-shinylive being released this cycle?" Check
      `## [UNRELEASED]` in its `CHANGELOG.md` and whether Phase 6 started a new minor series
      to help them decide. If no, skip this phase.
- [ ] If yes, follow py-shinylive's own release skill,
      [`.agents/skills/release-py-shinylive/SKILL.md`](https://github.com/posit-dev/py-shinylive/blob/main/.agents/skills/release-py-shinylive/SKILL.md),
      in a clone of that repo. It covers the version bump, the assets series and fallback,
      the release-only asset tests, the pre-release gate, the GH Release title
      (`shinylive X.Y.Z`, which gates the PyPI publish), conda-forge, and r-shinylive
      follow-ups. Come back here when it is done.

---

## Phase 8: Update r-shinylive

Repo: `posit-dev/r-shinylive`

Like py-shinylive, r-shinylive uses an assets series (`SHINYLIVE_ASSETS_VERSION_DEFAULT` in
`R/version.R`) and picks up new patch releases on its own. **A new shinylive patch release
needs no r-shinylive change.**

- [ ] If Phase 6 was a patch release in the current series, skip this phase.
- [ ] If Phase 6 started a new minor series, or r-shinylive needs a newer fallback patch,
      follow r-shinylive's own skill,
      [`.agents/skills/update-assets-version/SKILL.md`](https://github.com/posit-dev/r-shinylive/blob/main/.agents/skills/update-assets-version/SKILL.md),
      in a clone of that repo.
- [ ] Ask user to confirm before merging the PR, then squash merge.

**This does not ship to users.** r-shinylive releases through CRAN, so a change here reaches
R users only at its next CRAN release. Say so when reporting the phase complete.

### A formatter bot may push to your PR branch

`r-shinylive` runs an `air format` workflow that commits fixes directly to PR branches. Two
consequences:

1. Your PR can pick up an **unrelated** formatting change (a pre-existing violation elsewhere
   in the package). Harmless, but mention it in the squash-merge body so it does not look like
   part of the release change.
2. Because the push is from a bot, GitHub gates the resulting workflow run as
   `action_required` with **zero jobs**. This makes `gh pr checks` report
   *"no checks reported on the branch"* and the PR show `mergeStateStatus: BLOCKED`, which
   looks exactly like CI never ran — when in fact it passed on your commit.

Diagnose by listing runs with their SHAs rather than trusting the PR-level view:

```bash
gh run list --repo posit-dev/r-shinylive --limit 5 \
  --json databaseId,status,conclusion,headSha,event
gh pr view <N> --repo posit-dev/r-shinylive --json headRefOid   # compare
```

Then approve the gated run so checks report against the new head:

```bash
gh api -X POST repos/posit-dev/r-shinylive/actions/runs/<RUN_ID>/approve
```

---

## Phase 9: Update py-shiny (post-release)

Repo: `posit-dev/py-shiny`

- [ ] Skip this phase if py-shinylive was not released in Phase 7.
- [ ] Create a branch to bump shinylive version in the `[doc]` extras of `pyproject.toml` (e.g., `"shinylive>=0.8.8"`)
- [ ] Commit, push, open PR
- [ ] Wait for CI to pass
- [ ] Ask user to confirm before merging the PR
- [ ] Merge PR

---

## Phase 10: Update py-shiny-site

Repo: `posit-dev/py-shiny-site`

- [ ] Update the py-shiny submodule to point to the release tag. **Check how far behind it
      was** — if it lagged by more than one release, the PR also lands the intermediate ones,
      which is worth saying in the PR body (a skipped security patch especially).
- [ ] If py-shinylive was released in Phase 7, update its version in `requirements.txt`.
      Note this is an **exact** pin (`shinylive==0.8.11`), not a floor.
- [ ] Set `shinylive-assets-version` to the Phase 6 shinylive assets version (e.g. `0.11.1`),
      every release, even when py-shinylive was not released. The Makefile exports it as
      `SHINYLIVE_ASSETS_VERSION`, so the embedded examples run the shiny these docs describe;
      without it, py-shinylive picks the newest release in its series, checked at most daily,
      and a CI cache keyed on an unchanged `requirements.txt` kept the old assets. The CI
      caches are keyed on this file. The Phase 6 release must have its asset uploaded first,
      or the download fails.
- [ ] Create a PR
- [ ] Use deployment preview to verify:
  - [ ] API docs are correct — especially pages for APIs the release added
  - [ ] Deprecations render as deprecated
  - [ ] Examples run properly. Embedded editors now execute the new shiny, so an example using
        a newly deprecated API will print a deprecation warning in the browser console.
- [ ] Ask user to confirm before merging the PR
- [ ] Merge PR

### Expect the doc-coverage test to fail when the release adds UI components

`components/test_ui_api_has_page.py::test_every_ui_export_has_a_page` asserts that every
`shiny.ui` / `shiny.express.ui` export is either documented or explicitly opted out. It
computes `API - DOCUMENTED - KNOWN_MISSING_COMPONENTS`, so **any new UI export fails the
`apps` job until a page exists**:

```
AssertionError: These shiny.ui / shiny.express.ui exports have no doc page:
  ['Offcanvas', 'hide_offcanvas', 'offcanvas', 'show_offcanvas', 'toggle_offcanvas'].
```

This is predictable rather than surprising: scan the release's **New features** changelog
section for new UI exports before opening the PR. Options are to write the `components/` page
and list the exports in its `relevant-functions` front-matter, or add them to
`KNOWN_MISSING_COMPONENTS` (`_TODO_NEEDS_COMPONENT_PAGE` is the bucket for "real component,
page not written yet"). Writing docs mid-release-train is usually out of scope, so the normal
outcome is to file an issue, get the user's sign-off, and merge with the failure — but surface
it rather than letting it look like an unexplained red check.

### The deploy preview URL is not posted as a comment

Nothing comments the Netlify URL on the PR. It follows the pattern
`https://pr-<N>--pyshiny.netlify.app`, and can be confirmed from the `deploy` job log:

```bash
gh api repos/posit-dev/py-shiny-site/actions/jobs/<JOB_ID>/logs | grep -a environment_url
```

### `main` requires an approving review

`required_approving_review_count: 1`, so `mergeStateStatus: BLOCKED` here usually means
"needs review", not "CI failed" — check which before reporting. Merging therefore needs either
a reviewer or, with the user's explicit approval, `gh pr merge --squash --admin`. If merging
with a known failure, record the failure and its tracking issue in the squash-merge body so
the history explains itself.

Ask user: "Ready to update the docs site? I'll help create the PR."

---

## Phase 11: Conda-forge

- [ ] Check each feedstock in the inventory below for an auto-created bot PR, for every
      package that was actually released in this train
- [ ] **Read the existing PRs' comments before investigating anything.** Prior cycles'
      analysis usually lives there, and re-deriving it wastes a lot of time.
- [ ] **Sync `recipe/meta.yaml`'s `run:` section by hand** — see below. The bot does not do
      this, and it is the usual reason a bump fails.
- [ ] **Do the editing in a fork** (`schloerke/py-shiny-feedstock`), never on a branch pushed
      to `conda-forge/*-feedstock` — being a maintainer means the wrong thing also works
- [ ] Verify `about/license_file` against the new sdist, in both directions (below)
- [ ] If tests pass, `[bot-automerge]` lands it without help
- [ ] While in a feedstock, **confirm bot automerge is on and that the team has maintainer
      coverage** (below) — both are cheap to check and both silently cost a whole cycle

### Feedstock inventory (verified 2026-09-06)

Feedstock names are all under the `conda-forge/` org. Note the conda package name is not
always the PyPI/feedstock name — `shinylive` is packaged as `py-shinylive`.

| conda package | Feedstock | Phase | Automerge | `recipe-maintainers` |
|---|---|---|---|---|
| `htmltools` | `py-htmltools-feedstock` | 2 | yes | schloerke, wch, sugatoray |
| `shiny` | `py-shiny-feedstock` | 3 | yes | cpsievert, schloerke, wch, sugatoray |
| `shinyswatch` | `shinyswatch-feedstock` | 4 | yes | schloerke |
| `shinywidgets` | `shinywidgets-feedstock` | 5 | yes | cpsievert, schloerke, daylinmorgan |
| `py-shinylive` | `py-shinylive-feedstock` | 7 | yes | schloerke |
| `shinychat` | `shinychat-feedstock` | — (own cadence) | yes | schloerke |
| `faicons` | `faicons-feedstock` | — (own cadence) | yes | schloerke, daylinmorgan |
| `shiny-validate` | `shiny-validate-feedstock` | — (own cadence) | yes | schloerke, julibeg |
| `chatlas` | `chatlas-feedstock` | — (own cadence) | yes | schloerke |
| `brand-yml` | `brand-yml-feedstock` | — (own cadence) | yes | schloerke |
| `querychat` | `querychat-feedstock` | — (own cadence) | yes | schloerke |

Re-derive those `Automerge` and `recipe-maintainer` columns each cycle (below) rather than trusting the
table; a newly created feedstock starts with automerge off.

`querychat-feedstock` was created 2026-09-04 and has no package on anaconda.org yet — its
first build is still landing. Re-check before assuming something is broken.

`r-shinylive` has no conda-forge feedstock at all; it is R-side only and out of scope here.

Only the packages with a Phase number are part of the release train. The others have their own
cadence, but if one was released alongside py-shiny or its feedstock has drifted behind PyPI,
check its bot PR too.

Bump the feedstocks in dependency order — `htmltools` → `shiny` → (`shinyswatch`,
`shinywidgets`, `shinychat`) — because the downstream recipes' test phase imports `shiny`. A
downstream bump opened before `shiny` has landed will fail to solve; that is expected, so
leave it parked rather than trying to fix the recipe.

### Confirm automerge and maintainer coverage

Two settings turn a feedstock into a release bottleneck, and neither announces itself:

- **Automerge off.** Every bump then waits on a human to notice and merge it, which is how a
  feedstock quietly drifts versions behind.
- **No overlap with the Shiny team.** Only `recipe-maintainers` can push to a bot PR's branch
  or merge it. A feedstock maintained solely by an outside contributor cannot be unblocked
  from inside the team, however urgent the release.

Re-derive the last two columns of the inventory rather than trusting them — recipes come in
both v0 (`recipe/meta.yaml`) and v1 (`recipe/recipe.yaml`) layouts, so check both paths:

```bash
for f in py-htmltools py-shiny shinyswatch shinywidgets py-shinylive shinychat faicons \
         shiny-validate chatlas brand-yml querychat; do
  base="https://raw.githubusercontent.com/conda-forge/$f-feedstock/main"
  # match the value, not just the key — `automerge: false` also contains "automerge"
  am=$(curl -s "$base/conda-forge.yml" | grep -A1 '^bot:' | grep -c 'automerge: true')
  m=""
  for rf in recipe/recipe.yaml recipe/meta.yaml; do
    m=$(curl -sf "$base/$rf" | grep -A8 recipe-maintainers | grep -E '^ +- ' | tr -d ' -' | paste -sd, -)
    [ -n "$m" ] && break
  done
  printf "%-16s automerge=%s maintainers=%s\n" "$f" "$am" "$m"
done
```

Fix either gap by opening an **issue on the feedstock** with the title set exactly to one of
these — `conda-forge-webservices` reads the title and opens the PR itself:

| Gap | Issue title |
|-----|-------------|
| Automerge not enabled | `@conda-forge-admin, please add bot automerge` |
| Maintainer missing | `@conda-forge-admin, please add user @username` |

The title must match exactly; the body is ignored and can be empty:

```bash
gh issue create --repo conda-forge/<name>-feedstock \
  --title "@conda-forge-admin, please add bot automerge" --body ""
```

The bot opens its PR within a minute or two — sequentially, so with several issues filed at
once the last one can lag the first by a couple of minutes. Those PRs are titled
`[ci skip] [cf admin skip] ***NO_CI*** adding bot automerge`, carry **no checks**, and the bot
does **not** merge them: a maintainer has to. Filing without merging accomplishes nothing.

Adding a maintainer only opens a PR against `recipe-maintainers`; the person still has to
accept the conda-forge GitHub invitation before they can actually push. So do this ahead of a
release, not in the middle of one.

Automerge also only fires when CI is green *and* the PR carries the bot's `[bot-automerge]`
marker, so a bump that needs a hand-added dependency still stalls — that is the `run:`-sync
trap below, not an automerge problem.

### Feedstocks pending creation (staged-recipes)

Nothing is currently pending. 

If a new package joins the train, confirm whether it is on conda-forge before assuming a bot
PR exists; a missing package means a `staged-recipes` PR, not a bump:

```bash
# 200 = on conda-forge, 404 = no package (needs staged-recipes, or first build not yet landed)
for p in htmltools shiny shinyswatch shinywidgets py-shinylive shinychat faicons \
         shiny-validate chatlas brand-yml querychat; do
  printf "%-16s %s\n" "$p" \
    "$(curl -s -o /dev/null -w '%{http_code}' https://api.anaconda.org/package/conda-forge/$p)"
done
```

### The bot bumps the version; it does not add dependencies

This is the single biggest trap in this phase. A bot PR only changes `version`, `sha256` and
`build/number`, then re-renders. **Whenever py-shiny gains a runtime dependency, the recipe
must be updated by hand or the build fails in the test phase**, typically with a
`ModuleNotFoundError` for the new dep during `import shiny`.

This failure mode is silent across releases: the bot keeps opening PRs, each fails the same
way, and they get closed. In July 2026 the feedstock was found stuck on **1.4.0 since April
2025** — every bump from 1.5.0 onward had failed because `shinychat` (new in 1.5.0) and
`opentelemetry-api` (new in 1.6.0) were never added.

Compute the gap from PyPI metadata rather than reading `pyproject.toml` by eye:

```bash
curl -s https://pypi.org/pypi/shiny/<VERSION>/json -o /tmp/shiny.json
python - <<'EOF'
import json, re
d = json.load(open("/tmp/shiny.json"))
for r in (d["info"]["requires_dist"] or []):
    if "extra ==" not in r:
        print(" ", r)
EOF
```

Diff that against the recipe's `run:` list. Check for three things: **missing** deps, deps
that were **replaced** upstream (`appdirs` → `platformdirs`), and **floors that drifted**
behind `pyproject.toml`. py-shiny raises floors fairly often — its lowest-direct-resolution
CI job exists precisely to catch stale minimums, so its bounds move more than most packages'.

Also apply the linter's `noarch: python` hint if it appears: `run:` should use
`python >={{ python_min }}`, not `python {{ python_min }}`.

### Triggering a bot PR

If no bot PR exists (or you want one for a newer version), open an **issue** on the feedstock
titled exactly:

```
@conda-forge-admin, please update version
```

`conda-forge-webservices` replies with a link to the PR it opened. Note it works in two
stages — first a `dummy commit for rerendering`, then the real
`ENH: updated version to X.Y.Z & Re-rendered ...`. Between those, the PR looks like it only
touched `README.md`; wait for the second commit before concluding anything.

The bot stops issuing PRs when more than 3 of its version-bump PRs are open, so close
superseded ones.

### Work in a fork, never on the feedstock itself

`recipe-maintainers` have push access to `conda-forge/*-feedstock`, so pushing a branch
straight there appears to work — that is the trap. Feedstock changes go through a **personal
fork** (`schloerke/py-shiny-feedstock`), exactly like an outside contribution would. A branch
on the upstream feedstock burns the feedstock's CI, shows up for every other maintainer, and
has to be deleted by hand afterwards.

```bash
gh repo fork conda-forge/py-shiny-feedstock --clone --remote
# origin -> schloerke/py-shiny-feedstock, upstream -> conda-forge/py-shiny-feedstock
git checkout -b bump-1.7.0
# ... edit recipe/meta.yaml ...
git push origin bump-1.7.0
gh pr create --repo conda-forge/py-shiny-feedstock --base main
```

If the fork already exists from a previous cycle, sync it first (`gh repo sync
schloerke/py-shiny-feedstock`) — a stale fork is the usual source of a confusing diff.

The one exception is amending an **existing bot PR**, below: that branch already lives on the
bot's fork, so it is pushed there rather than to yours. Either way, never to
`conda-forge/...`.

### Pushing to a bot PR's branch

Bot branches live on the **bot's fork**, not the feedstock. Check `maintainerCanModify` (it is
normally `true`), then push to that remote explicitly:

```bash
gh pr view <N> --repo conda-forge/py-shiny-feedstock \
  --json maintainerCanModify,headRepositoryOwner,headRefName
git remote add bot https://github.com/conda-forge-admin/py-shiny-feedstock.git
git fetch bot <branch> && git checkout -B <branch> bot/<branch>
# ... edit recipe/meta.yaml ...
git push bot HEAD:<branch>
```

The owner is `conda-forge-admin` for webservice PRs and `regro-cf-autotick-bot` for autotick
PRs. `git fetch origin <branch>` fails with `couldn't find remote ref` — that is the giveaway
that you are looking at the wrong repo.

Who can do this is per-feedstock — see the `recipe-maintainers` column of the inventory above,
and verify against the recipe rather than trusting either list.

### Known issue: license_file references

`about/license_file` lists bundled license files from py-shiny. Check it **both ways** against
the new sdist:

```bash
curl -sL "https://pypi.org/packages/source/s/shiny/shiny-<VERSION>.tar.gz" -o /tmp/s.tar.gz
# 1. every listed path must still exist -- a stale one fails the build with
#    `ValueError: License file ... does not exist`
tar tzf /tmp/s.tar.gz | grep -iE "LICENSE|COPYING" | sed 's|^shiny-<VERSION>/||'
```

- **Stale paths** (listed but gone, because a vendored dependency was removed or renamed)
  break the build.
- **Missing paths** (bundled in the sdist but not listed) do not break the build but are a
  licensing-compliance gap. In July 2026 `shiny/www/shared/busy-indicators/spinners/LICENSE`
  was bundled and unlisted.

### Bot PR timing

The conda-forge bot (`regro-cf-autotick-bot`) typically creates PRs within a few hours of a
PyPI release, but it can sometimes take up to a day. If no PR appears after 24 hours, check
the bot's [status page](https://github.com/regro/cf-scripts) for outages, or trigger one with
the issue command above.

### When a dependency is not on conda-forge at all

A new py-shiny dependency may have no conda-forge package. Then the feedstock cannot build
until someone submits it to
[`conda-forge/staged-recipes`](https://github.com/conda-forge/staged-recipes), which is a
separate review queue with its own latency. Check with:

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://api.anaconda.org/package/conda-forge/<name>
```

A build in a personal anaconda.org channel does not count — conda-forge recipes may only
depend on conda-forge packages. When this happens, still push the corrected recipe (it will
fail to solve, which is expected and explainable) so that the only remaining action once the
dependency lands is a CI rerun.

Ask user: "Have the conda-forge bot PRs appeared? Any issues with auto-merge?"

---

## Phase 12: Huggingface

Repo: https://huggingface.co/spaces/posit/shiny-for-python-template

This is a Hugging Face Space (not a GitHub repo), so `gh` CLI cannot be used. The Space runs a Shiny Express app (`app.py`) with a `Dockerfile` that installs from `requirements.txt`.

- [ ] Check the Space's current `requirements.txt` via the HF web UI or `WebFetch` on `https://huggingface.co/spaces/posit/shiny-for-python-template/raw/main/requirements.txt`
- [ ] The `requirements.txt` currently does **not** pin versions — `shiny`, `shinywidgets`, etc. are listed without version specifiers. This means a container restart will pull the latest versions from PyPI automatically.
- [ ] If the Space shows a "Runtime error", try **restarting the Space** from the HF Settings page first — this often resolves stale container issues after upstream packages are updated.
- [ ] If the restart doesn't fix it, investigate the container logs for dependency conflicts or app errors.
- [ ] Verify the Space loads and the dashboard works after the restart.

---

## Phase 13: Publish blog post

Repo: shiny-dev-center

- [ ] Write or finalize the release blog post
- [ ] Open PR for review
- [ ] Merge and publish

Ask user: "The blog post should be written in a fresh Claude session to avoid context bloat from this release skill. Please start a new session and use `/release-post` to draft the blog post. Let me know when it's done so we can mark this phase complete."

---

## Post-release: Cross-reference PRs

After all phases are complete, go back and comment on every PR created during this release train linking it to the original py-shiny release PR for traceability. Use:

```bash
gh pr comment <PR_NUMBER> --repo <REPO> --body "This PR is part of the py-shiny v<VERSION> release train. See posit-dev/py-shiny#<RELEASE_PR_NUMBER> for the originating release."
```

Do this for all PRs created across repos (py-shinyswatch, shinylive, py-shinylive, r-shinylive, py-shiny docs bump, py-shiny-site, etc.).
