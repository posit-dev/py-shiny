"""
Check that every file shiny's HTML dependencies point to exists on disk.

`scripts/htmlDependencies.R` runs this after it vendors new assets, so a file
that was renamed or deleted upstream (or removed by the import script) while a
dependency still points to it fails the import instead of a user's page.
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from htmltools import HTMLDependency, TagList

import shiny.html_dependencies
import shiny.ui._html_deps_external
import shiny.ui._html_deps_py_shiny
import shiny.ui._html_deps_shinyverse
import shiny.ui._input_code_editor
from shiny.ui import Theme
from shiny.ui._theme_presets import shiny_theme_presets_bundled

DEP_MODULES: list[ModuleType] = [
    shiny.html_dependencies,
    shiny.ui._html_deps_external,
    shiny.ui._html_deps_py_shiny,
    shiny.ui._html_deps_shinyverse,
    shiny.ui._input_code_editor,
]


def flatten_deps(value: Any) -> list[HTMLDependency]:
    if isinstance(value, HTMLDependency):
        return [value]
    if isinstance(value, TagList):
        return value.get_dependencies()
    if isinstance(value, (list, tuple)):
        items: list[Any] = list(value)  # pyright: ignore[reportUnknownArgumentType]
        return [dep for item in items for dep in flatten_deps(item)]
    return []


def is_dep_function(name: str, obj: Any) -> bool:
    if not inspect.isfunction(obj) or "dep" not in name:
        return False
    params = inspect.signature(obj).parameters.values()
    return all(param.default is not inspect.Parameter.empty for param in params)


def collect_deps() -> list[HTMLDependency]:
    deps: list[HTMLDependency] = []
    for module in DEP_MODULES:
        for name, obj in vars(module).items():
            if getattr(obj, "__module__", None) == module.__name__ and is_dep_function(
                name, obj
            ):
                deps.extend(flatten_deps(obj()))

    deps.extend(flatten_deps(shiny.ui._html_deps_external.shiny_page_theme_deps(None)))
    for preset in shiny_theme_presets_bundled:
        deps.extend(flatten_deps(Theme(preset)._html_dependencies()))
    return deps


def missing_files(dep: HTMLDependency) -> list[Path]:
    source_dir = Path(dep.source_path_map()["source"])
    paths = [item["src"] for item in dep.script] + [
        item["href"] for item in dep.stylesheet
    ]
    return [source_dir / path for path in paths if not (source_dir / path).is_file()]


def main() -> int:
    deps = collect_deps()
    missing = sorted({path for dep in deps for path in missing_files(dep)})
    if missing:
        print("HTML dependencies point to files that do not exist:")
        for path in missing:
            print(f"  {path}")
        return 1

    print(f"All files for {len(deps)} HTML dependencies exist.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
