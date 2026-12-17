from __future__ import annotations

__all__ = ("output_data_frame",)

from htmltools import Tag, TagAttrValue

from ..._docstring import add_example
from ...module import resolve_id
from .._html_deps_py_shiny import data_frame_deps
from ..fill import as_fill_item, as_fillable_container


@add_example(example_name="data_frame")
def output_data_frame(id: str, **kwargs: TagAttrValue) -> Tag:
    """
    Create an output container for an interactive table or grid. Features fast
    virtualized scrolling, sorting, filtering, and row selection (single or multiple).

    Parameters
    ----------
    id
        An output id.
    **kwargs
        Attributes to be applied to the output container.

    Returns
    -------
    :
        A UI element.

    See Also
    --------
    * :class:`shiny.render.data_frame`
    """
    return as_fillable_container(
        as_fill_item(
            Tag(
                "shiny-data-frame",
                data_frame_deps(),
                id=resolve_id(id),
                **kwargs,
            ),
        )
    )
