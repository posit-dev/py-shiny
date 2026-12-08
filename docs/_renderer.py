from __future__ import annotations

import base64
import html
import inspect
import os
import re
from importlib.resources import files
from pathlib import Path
from textwrap import indent
from typing import Literal, Optional, TypedDict, Union

import quartodoc.ast as qast
from griffe import (
    Alias,
    DocstringAttribute,
    DocstringParameter,
    DocstringReturn,
    DocstringSectionReturns,
    DocstringSectionText,
    DocstringSectionYields,
    Expr,
    ExprName,
    Function,
    Object,
)
from plum import dispatch
from quartodoc import MdRenderer
from quartodoc.renderers.base import convert_rst_link_to_md, sanitize
from quartodoc.renderers.md_renderer import ParamRow

SHINY_PATH = Path(files("shiny").joinpath())

# A definition list term: its content, between explicit raw HTML `<code>` tags.
RAW_CODE_TERM = r"`<code>`{=html}\1`</code>`{=html}"


# This is the same as the FileContentJson type in TypeScript.
class FileContentJson(TypedDict):
    name: str
    content: str
    type: Literal["text", "binary"]


class Renderer(MdRenderer):
    style = "shiny"
    express_api = os.environ.get("SHINY_MODE", "core") == "express"

    @dispatch
    def render(self, el: qast.DocstringSectionSeeAlso):
        # The See Also section in the Shiny docs has bare function references, ones that
        # lack a leading :func: and backticks. This function fixes them. In the future,
        # we can fix the docstrings in Shiny, once we decide on a standard. Then we can
        # remove this function.
        return prefix_bare_functions_with_func(el.value)

    @dispatch
    def render(self, el: Union[Object, Alias]):
        # If `el` is a protocol class that only has a `__call__` method,
        # then we want to display information about the method, not the class.
        if len(el.members) == 1 and "__call__" in el.members.keys():
            return self.render(el.members["__call__"])

        repair_docstring_indent(el)

        # Not a __call__ Alias, so render as normal.
        rendered = super().render(el)

        converted = convert_rst_link_to_md(rendered)

        # If we're rendering the API reference for Express, try our best to
        # keep you in the Express site. For example, something like shiny.ui.input_text()
        # simply gets re-exported as shiny.express.ui.input_text(), but it's docstrings
        # will link to shiny.ui, not shiny.express.ui. This fixes that.
        if self.express_api:
            converted = converted.replace("shiny.ui.", "shiny.express.ui.")
            # If this el happens to point to itself, it's probably intentionally
            # pointing to Core (i.e., express context managers mention that they
            # wrap Core functions), so don't change that.
            # TODO: we want to be more aggressive about context managers always
            # pointing to the Core docs?
            if f"shiny.express.ui.{el.name}" in converted:
                print(f"Changing Express link to Core for: {el.name}")
                converted = converted.replace(
                    f"shiny.express.ui.{el.name}", f"shiny.ui.{el.name}"
                )
            converted = converted.replace("shiny.render.", "shiny.express.render.")

        check_if_missing_expected_example(el, converted)

        assert_no_sphinx_comments(el, converted)

        return escape_literal_markup(fence_indented_code_blocks(converted))

    @dispatch
    def render(self, el: DocstringSectionText):
        # functions like shiny.ui.tags.b have html in their docstrings, so
        # we escape them. Note that we are only escaping text sections, but
        # since these cover the top text of the docstring, it should solve
        # the immediate problem.
        rendered = super().render(el)
        return html_escape_except_backticks(rendered)

    @dispatch
    def render_annotation(self, el: str):
        return sanitize(el)

    # TODO-future; Can be removed once we use quartodoc 0.3.5
    # Related: https://github.com/machow/quartodoc/pull/205
    @dispatch
    def render(self, el: DocstringAttribute) -> ParamRow:
        row = ParamRow(
            el.name,
            el.description or "",
            annotation=self.render_annotation(el.annotation),
        )
        return row

    @dispatch
    def render(self, el: DocstringParameter) -> ParamRow:
        param_row = super().render(el)
        # Escape leading asterisks to prevent markdown bold/italic collision.
        # e.g. "**kwargs" -> r"\*\*kwargs", "*args" -> r"\*args"
        param_row.name = re.sub(
            r"^\*+", lambda m: "".join(r"\*" for _ in m.group()), param_row.name
        )

        return param_row

    @dispatch
    def render(self, el: DocstringSectionReturns):
        if len(el.value) == 1:
            if isinstance(el.value[0], DocstringReturn):
                if not el.value[0].name and not el.value[0].annotation:
                    # When name and annotation are both empty (common for class docstrings
                    # where griffe cannot resolve a return type), the default rendering
                    # produces an orphaned colon. Override to use an empty definition term.
                    return self.render(el.value[0].description)

        return super().render(el)

    @dispatch
    def render(self, el: DocstringSectionYields):
        # quartodoc does not render "Yields" sections. Render them like "Returns".
        rows = [
            ParamRow(
                item.name,
                item.description,
                annotation=self.render_annotation(item.annotation),
            )
            for item in el.value
        ]
        return self._render_table(
            rows, ["Name", "Type", "Description"], style="returns"
        )

    def _render_table(
        self,
        rows: list[ParamRow],
        headers: list[str],
        style: Literal["parameters", "attributes", "returns"],
    ) -> str:
        if self.table_style != "description-list":
            return super()._render_table(rows, headers, style)

        # Quarto 2 does not support Pandoc definition lists (a term followed by a
        # `:   definition` line). Write the `.definition-list` div form instead: one
        # bullet per term, with the definition as a nested bullet.
        items: list[str] = []
        for row in rows:
            if row.name is not None:
                row.name = escape_underscores(row.name)
            term, description = row.to_definition_list()
            if row.default is not None:
                # Write the default value as raw HTML. As markdown, Quarto 2 turns its
                # quotes into curly quotes and reads `{}` as an attribute block.
                default = html.escape(str(row.default)).replace("`", "&#96;")
                term = str(term).replace(
                    f"[{sanitize(str(row.default), escape_quotes=True)}]"
                    "{.parameter-default}",
                    f"[`{default}`{{=html}}]{{.parameter-default}}",
                )
            # Mark the term's HTML tags as raw HTML. Quarto 2 warns about each HTML
            # tag that is written directly in markdown.
            term = re.sub(
                r"^<code>(.*)</code>$", RAW_CODE_TERM, str(term), flags=re.DOTALL
            )
            # The nested bullet's content starts at column 4.
            definition = indent(escape_braces(str(description)), prefix="    ").strip()
            items.append(f"* {term}\n  - {definition}")
        return "::: {.definition-list}\n" + "\n\n".join(items) + "\n:::"

    @dispatch
    def render_annotation(self, el: None):
        return ""

    @dispatch
    def render_annotation(self, el: Expr):
        # an expression is essentially a list[ExprName | str]
        # e.g. Optional[TagList]
        #   -> [Name(source="Optional", ...), "[", Name(...), "]"]

        return "".join(map(self.render_annotation, el))

    @dispatch
    def render_annotation(self, el: ExprName):
        # e.g. Name(source="Optional", full="typing.Optional")
        return f"[{escape_underscores(el.name)}](`{el.canonical_path}`)"

    @dispatch
    # Overload of `quartodoc.renderers.md_renderer` to fix bug where the descriptions
    # are cut off and never display other places. Fixing by always displaying the
    # documentation.
    def summarize(self, obj: Union[Object, Alias]) -> str:
        # get high-level description
        doc = obj.docstring
        if doc is None:
            docstring_parts = []
        else:
            docstring_parts = doc.parsed

        if len(docstring_parts) and isinstance(
            docstring_parts[0], DocstringSectionText
        ):
            description = docstring_parts[0].value

            # # ## Approach: Always return the full description!
            # return description

            parts = description.split("\n")

            # # Alternative: Add ellipsis if the lines are cut off
            # # If the description is more than one line, only show the first line.
            # # Add `...` to indicate the description was truncated
            # short = parts[0]
            # if len(parts) > 1 and parts[1].strip() != "":
            #     short += "&hellip;"

            # Alternative: Add take the first paragraph as the description summary
            short_parts: list[str] = []
            # Capture the first paragraph (lines until first empty line)
            for part in parts:
                if part.strip() == "":
                    break
                short_parts.append(part)

            short = " ".join(short_parts)
            # Like the text sections, a summary can have HTML tags as text. Keep the
            # quotes, so that they stay typographic quotes.
            short = html_escape_except_backticks(short, quote=False)
            short = convert_rst_link_to_md(short)

            return escape_literal_markup(short)

        return ""

    @dispatch
    def signature(self, el: Function, source: Optional[Alias] = None):
        if el.name == "__call__":
            # Ex: experimental.ui._card.ImgContainer.__call__(self, *args: Tag) -> Tagifiable
            sig = super().signature(el, source)

            # Remove leading function name (before `__call__`) and `self` parameter
            # Ex: __call__(*args: Tag) -> Tagifiable
            sig = re.sub(r"[^`\s]*__call__\(self, ", "__call__(", sig, count=1)

            return sig

        # Not a __call__ Function, so render as normal.
        return super().signature(el, source)


def html_escape_except_backticks(s: str, quote: bool = True) -> str:
    """
    HTML-escape a string, except for content inside of backticks.

    Both single-backtick (`` `code` ``) and double-backtick (`` ``code`` ``)
    code spans are preserved verbatim, since double backticks are the standard
    RST inline-literal markup used throughout the docstrings.

    Examples
    --------
        s = "This is a <b>test</b> string with `backticks <i>unescaped</i>`."
        print(html_escape_except_backticks(s))
        #> This is a &lt;b&gt;test&lt;/b&gt; string with `backticks <i>unescaped</i>`.
    """
    # Split the string using backtick code spans as delimiters. Triple and
    # double backticks are matched first so that RST-style ``literals`` (which
    # contain single backticks as part of the delimiter) are kept intact.
    parts = re.split(r"(```.+?```|``.+?``|`[^`]*?`)", s, flags=re.DOTALL)

    # Iterate over the parts, escaping the non-backtick parts, and preserving backticks in the backtick parts
    escaped_parts = [
        html.escape(part, quote=quote) if i % 2 == 0 else part
        for i, part in enumerate(parts)
    ]

    # Join the escaped parts back together
    escaped_string = "".join(escaped_parts)
    return escaped_string


def repair_docstring_indent(el: Union[Object, Alias]) -> None:
    """
    Repair a docstring whose common indent could not be removed.

    A docstring that is not a raw string and has a `\\n` escape (e.g. in example code)
    holds a real newline, so the text after it starts in column 0. Then
    `inspect.cleandoc()` finds no common indent to remove, every other line keeps its
    indent, and the whole docstring renders as indented code blocks.

    This puts the escape back and removes the indent. It is needed for docstrings of
    other packages (e.g. htmltools, shinychat), which can't be fixed here.
    """
    doc = el.docstring
    if doc is None:
        return

    lines = doc.value.split("\n")
    rest = [line for line in lines[1:] if line.strip() != ""]
    unindented = [line for line in rest if not line.startswith(" ")]
    if (
        len(rest) == 0
        or not rest[0].startswith(" ")
        or len(unindented) == 0
        # A few stray lines in column 0, not a docstring with an indented block
        or len(unindented) * 4 > len(rest)
    ):
        return

    repaired = [lines[0]]
    for line in lines[1:]:
        if line.strip() != "" and not line.startswith(" "):
            newlines = 1
            while len(repaired) > 1 and repaired[-1].strip() == "":
                repaired.pop()
                newlines += 1
            repaired[-1] += "\\n" * newlines + line
        else:
            repaired.append(line)

    doc.value = inspect.cleandoc("\n".join(repaired))
    # `parsed` is a cached property
    doc.__dict__.pop("parsed", None)


def escape_underscores(s: str) -> str:
    """
    Escape underscores so that markdown does not read them as emphasis.

    Quarto 2 fails to parse a name that starts or ends with an underscore when the name
    is next to other markup, e.g. `**class_**` or `[Calc_](...)`.
    """
    return s.replace("_", r"\_")


def escape_braces(s: str) -> str:
    """
    Escape curly braces outside of code spans.

    quartodoc puts a parameter's description on one line. If the description has a code
    block (e.g. CSS in a reST `.. code-block::`), its braces end up in a paragraph, where
    Quarto 2 reads `{` as the start of an attribute block and fails to parse the page.
    """
    code_span = re.compile(r"((?<!`)(`+)(?!`).+?(?<!`)\2(?!`))", flags=re.DOTALL)
    parts = code_span.split(s)
    # `split()` returns [text, span, backticks, text, span, backticks, ...]
    for i in range(0, len(parts), 3):
        parts[i] = re.sub(r"(?<!\\)([{}])", r"\\\1", parts[i])
    return "".join(parts[i] for i in range(len(parts)) if i % 3 != 2)


def escape_literal_markup(s: str) -> str:
    """
    Escape characters that are text, but that Quarto 2 reads as markup.

    * Square brackets that are not a link or a span, e.g. `[Experimental]`. Quarto 2
      makes an empty span of them and drops the brackets.
    * An underscore that is not part of a word, e.g. `'_'`. Quarto 2 can fail to parse
      the page.

    Code blocks and code spans are left alone.
    """
    bracket = re.compile(r"(?<![\\!])\[((?:[^\[\]\\]|\\.)*)\](?![(\[{])")
    underscore = re.compile(r"(?<![\w\\])_(?!\w)")
    code_span = re.compile(r"((?<!`)(`+)(?!`).+?(?<!`)\2(?!`))", flags=re.DOTALL)

    def escape_text(text: str) -> str:
        parts = code_span.split(text)
        # `split()` returns [text, span, backticks, text, span, backticks, ...]
        for i in range(0, len(parts), 3):
            part = underscore.sub(r"\\_", parts[i])
            while True:
                # Innermost brackets first, then the ones around them
                part, n = bracket.subn(r"\\[\1\\]", part)
                if n == 0:
                    break
            parts[i] = part
        return "".join(parts[i] for i in range(len(parts)) if i % 3 != 2)

    out: list[str] = []
    text: list[str] = []
    fence: Optional[str] = None
    for line in s.split("\n"):
        marker = re.match(r"\s*(`{3,}|~{3,})", line)
        if fence is None and marker:
            fence = marker.group(1)
            out.append(escape_text("\n".join(text)))
            text = [line]
        elif fence is not None:
            text.append(line)
            if (
                marker
                and marker.group(1).startswith(fence)
                and line.strip() == marker.group(1)
            ):
                fence = None
                out.append("\n".join(text))
                text = []
        else:
            text.append(line)
    out.append("\n".join(text) if fence is not None else escape_text("\n".join(text)))

    return "\n".join(out)


def fence_indented_code_blocks(s: str) -> str:
    """
    Convert indented code blocks (and bare doctests) into fenced code blocks.

    Quarto 2 does not support code blocks that are marked by a 4-space indent, and it
    fails to parse a page that has one. Docstrings (in particular, ones from other
    packages) have them, e.g. a reST literal block after a `::`.

    Only top-level blocks are converted. Indented lines that continue a list item are
    left alone.
    """
    lines = s.split("\n")
    out: list[str] = []
    in_fence = False
    in_list = False
    block: list[str]
    i = 0
    while i < len(lines):
        line = lines[i]
        prev_is_blank = i == 0 or lines[i - 1].strip() == ""

        if re.match(r"\s*(```|~~~)", line):
            in_fence = not in_fence
        elif in_fence or line.strip() == "":
            pass
        elif line.startswith(">>>"):
            # A doctest that is not in a code block: Quarto reads `>>>` as block quotes.
            in_list = False
            block = []
            while i < len(lines) and lines[i].strip() != "":
                block.append(lines[i])
                i += 1
            out.extend(["```python", *block, "```"])
            continue
        elif re.match(r"([*+-]|\d+[.)])\s", line):
            in_list = True
        elif line.startswith(":::") or (prev_is_blank and not line.startswith(" ")):
            in_list = False
        elif prev_is_blank and not in_list and line.startswith("    "):
            # Collect the whole block, including blank lines between its chunks.
            block = []
            while i < len(lines) and (
                lines[i].startswith("    ") or lines[i].strip() == ""
            ):
                block.append(lines[i][4:])
                i += 1
            trailing_blank: list[str] = []
            while block[-1].strip() == "":
                trailing_blank.append(block.pop())
            backticks = re.findall(r"`+", "\n".join(block))
            fence = "`" * max([3, *(len(x) + 1 for x in backticks)])
            out.extend([fence, *block, fence, *trailing_blank])
            continue

        out.append(line)
        i += 1

    return "\n".join(out)


def prefix_bare_functions_with_func(s: str) -> str:
    """
    The See Also section in the Shiny docs has bare function references, ones that lack
    a leading :func: and backticks. This function fixes them.

    If there are bare function references, like "~shiny.ui.sidebar", this will
    prepend with :func: and wrap in backticks.

    For example, if the input is this:
        "~shiny.ui.sidebar  :func:`~shiny.ui.sidebar`"
    This function will return:
        ":func:`~shiny.ui.sidebar`  :func:`~shiny.ui.sidebar`"
    """

    def replacement(match: re.Match[str]) -> str:
        return f":func:`{match.group(0)}`"

    pattern = r"(?<!:`)~\w+(\.\w+)*"
    return re.sub(pattern, replacement, s)


def read_file(file: str | Path, root_dir: str | Path | None = None) -> FileContentJson:
    file = Path(file)
    if root_dir is None:
        root_dir = Path("/")
    root_dir = Path(root_dir)

    type: Literal["text", "binary"] = "text"

    try:
        with open(file, "r") as f:
            file_content = f.read()
            type = "text"
    except UnicodeDecodeError:
        # If text failed, try binary.
        with open(file, "rb") as f:
            file_content_bin = f.read()
            file_content = base64.b64encode(file_content_bin).decode("utf-8")
            type = "binary"

    return {
        "name": str(file.relative_to(root_dir)),
        "content": file_content,
        "type": type,
    }


def check_if_missing_expected_example(el, converted):
    if re.search(r"(^|\n)#{2,6} Examples", converted):
        # Manually added examples are fine
        return

    if not el.canonical_path.startswith("shiny"):
        # Only check Shiny objects for examples
        return

    def is_no_ex_decorator(x):
        # With griffe<0.42.0, it kept parentheses on decorators, but as of 0.42.0, it
        # removes them. At some point in the future we can just use the no-parens case.
        if x == "no_example()" or x == "no_example":
            return True

        no_ex_decorators = [
            f'no_example("{os.environ.get("SHINY_MODE", "core")}")',
            f"no_example('{os.environ.get('SHINY_MODE', 'core')}')",
        ]

        return x in no_ex_decorators

    if hasattr(el, "decorators") and any(
        [is_no_ex_decorator(d.value.canonical_name) for d in el.decorators]
    ):
        # When an example is intentionally omitted, we mark the fn with `@no_example`
        return

    if not el.is_function:
        # Don't throw for things that can't be decorated
        return

    if not el.is_exported:
        # Don't require examples on "implicitly exported" functions
        # In practice, this covers methods of exported classes (class still needs ex)
        return

    no_req_examples = ["shiny.experimental"]
    if any([el.target_path.startswith(mod) for mod in no_req_examples]):
        return

    raise RuntimeError(
        f"{el.name} needs an example, use `@add_example()` or manually add `Examples` section:\n"
        + (f"> file     : {el.filepath}\n" if hasattr(el, "filepath") else "")
        + (f"> target   : {el.target_path}\n" if hasattr(el, "target_path") else "")
        + (f"> canonical: {el.canonical_path}" if hasattr(el, "canonical_path") else "")
    )


def assert_no_sphinx_comments(el, converted: str) -> None:
    """
    Sphinx allows `..`-prefixed comments in docstrings, which are not valid markdown.
    We don't allow Sphinx comments or directives, sorry!
    """
    pattern = r"\n[.]{2} .+(\n|$)"
    if re.search(pattern, converted):
        raise RuntimeError(
            f"{el.name} includes Sphinx-styled comments or directives, please remove.\n"
            + (f"> file     : {el.filepath}\n" if hasattr(el, "filepath") else "")
            + (f"> target   : {el.target_path}\n" if hasattr(el, "target_path") else "")
            + (
                f"> canonical: {el.canonical_path}"
                if hasattr(el, "canonical_path")
                else ""
            )
        )
