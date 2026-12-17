# Needed for NotRequired with Python 3.7 - 3.9
# See https://www.python.org/dev/peps/pep-0655/#usage-in-python-3-11
from __future__ import annotations

__all__ = (
    "MISSING",
    "MISSING_TYPE",
    "Jsonifiable",
    "MappingOrFragment",
    "FileInfo",
    "ImgData",
    "SafeException",
    "SilentException",
    "SilentCancelOutputException",
)

import datetime
import uuid
from typing import (
    TYPE_CHECKING,
    Any,
    BinaryIO,
    Dict,
    List,
    Literal,
    Mapping,
    NamedTuple,
    Optional,
    Protocol,
    Sequence,
    Tuple,
    TypeVar,
    Union,
)

import orjson
from htmltools import TagChild

from ._docstring import add_example
from ._typing_extensions import NotRequired, TypedDict

if TYPE_CHECKING:
    from matplotlib.figure import Figure

T = TypeVar("T")


# Sentinel value - indicates a missing value in a function call.
class MISSING_TYPE:
    def __repr__(self) -> str:
        return "DEPRECATED" if self is DEPRECATED else "MISSING"

    # A sentinel is identified by identity, so copying must not mint a second
    # one. `copy.deepcopy` (used by `dataclasses.asdict`/`astuple`) would
    # otherwise produce a copy that stops comparing equal to `MISSING`.
    def __copy__(self) -> MISSING_TYPE:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> MISSING_TYPE:
        return self


MISSING: MISSING_TYPE = MISSING_TYPE()
DEPRECATED: MISSING_TYPE = MISSING_TYPE()  # A MISSING that communicates deprecation

ListOrTuple = Union[List[T], Tuple[T, ...]]


# Information about a single file, with a structure like:
#   {'name': 'mtcars.csv', 'size': 1303, 'type': 'text/csv', 'datapath: '/...../mtcars.csv'}
# The incoming data doesn't include 'datapath'; that field is added by the
# FileUploadOperation class.
@add_example(example_name="input_file")
class FileInfo(TypedDict):
    """
    Class for information about a file upload.

    See Also
    --------
    * :func:`~shiny.ui.input_file`
    """

    name: str
    """The name of the file being uploaded."""
    size: int
    """The size of the file in bytes."""
    type: str
    """The MIME type of the file."""
    datapath: str
    """The path to the file on the server."""


@add_example(example_name="output_image")
class ImgData(TypedDict):
    """
    Return type for :class:`~shiny.render.image`.

    See Also
    --------
    * :class:`~shiny.render.image`
    """

    src: str
    """The ``src`` attribute of the ``<img>`` tag."""
    width: NotRequired[str | float]
    """The ``width`` attribute of the ``<img>`` tag."""
    height: NotRequired[str | float]
    """The ``height`` attribute of the ``<img>`` tag."""
    alt: NotRequired[str]
    """The ``alt`` attribute of the ``<img>`` tag."""
    style: NotRequired[str]
    """The ``style`` attribute of the ``<img>`` tag."""
    coordmap: NotRequired[Any]
    """TODO """


@add_example()
class SafeException(Exception):
    """
    Throw a safe exception.

    When ``shiny.App.SANITIZE_ERRORS`` is ``True`` (which is the case
    in some production environments like Posit Connect), exceptions are sanitized
    to prevent leaking of sensitive information. This class provides a way to
    generate an error that is OK to be displayed to the user.
    """

    pass


@add_example()
class SilentException(Exception):
    """
    Throw a silent exception.

    Normally, when an exception occurs inside a reactive context, it's either:

    - Displayed to the user (as a big red error message)
        - This happens when the exception is raised from an output context (e.g., :class:`shiny.render.ui`)
    - Crashes the application
        - This happens when the exception is raised from an :func:`shiny.reactive.effect`

    This exception is used to silently throw inside a reactive context, meaning that
    execution is paused, and no output is shown to users (or the python console).

    See Also
    --------
    * :class:`~shiny.types.SilentCancelOutputException`
    """

    pass


@add_example()
class SilentCancelOutputException(SilentException):
    """
    Throw a silent exception and don't clear output

    Similar to :class:`~shiny.types.SilentException`, but if thrown in an output context,
    existing output isn't cleared.

    See Also
    --------
    * :class:`~shiny.types.SilentException`
    """

    pass


class SilentOperationInProgressException(SilentException):
    # Throw a silent exception to indicate that an operation is in progress

    # Similar to :class:`~SilentException`, but if thrown in an output context, existing
    # output isn't cleared and stays in recalculating mode until the next time it is
    # invalidated.

    pass


class NotifyException(Exception):
    """
    This exception can be raised in a (non-output) reactive effect
    to display a message to the user.

    Parameters
    ----------
    message
        The message to display to the user.
    sanitize
        If ``True``, the message is sanitized to prevent leaking sensitive information.
    close
        If ``True``, the session is closed after the message is displayed.
    """

    sanitize: bool
    close: bool

    def __init__(self, message: str, sanitize: bool = True, close: bool = False):
        super().__init__(message, sanitize, close)
        self.sanitize = sanitize
        self.close = close


class ActionButtonValue(int):
    pass


class NavSetArg(Protocol):
    """
    A value suitable for passing to a navigation container (e.g.,
    :func:`~shiny.ui.navset_tab`).
    """

    def resolve(
        self, selected: Optional[str], context: dict[str, Any]
    ) -> tuple[TagChild, TagChild]:
        """
        Resolve information provided by the navigation container.

        Parameters
        ----------
        selected
            The value of the navigation item to be shown on page load.
        context
            Additional context supplied by the navigation container.
        """
        ...

    def get_value(self) -> str | None:
        """
        Get the value of this navigation item (if any).

        This value is only used to determine what navigation item should be shown
        by default when none is specified (i.e., the first navigation item that
        returns a value is used to determine the container's ``selected`` value).
        """
        ...


# =============================================================================
# Types for plots and images
# =============================================================================


# Use this protocol to avoid needing to maintain working stubs for plotnint. If
# good stubs ever become available for plotnine, use those instead.
class PlotnineFigure(Protocol):
    scales: list[Any]
    coordinates: Any
    facet: Any
    layout: Any
    mapping: dict[str, str]
    theme: PlotnineTheme

    def save(
        self,
        filename: BinaryIO,
        format: str,
        units: str,
        dpi: float,
        width: float,
        height: float,
        verbose: bool,
        bbox_inches: object = None,
    ): ...

    def draw(self, show: bool) -> Figure: ...


class PlotnineTheme(NamedTuple):
    themeables: PlotnineThemeables


class PlotnineThemeables(TypedDict):
    figure_size: PlotnineThemeable | None
    dpi: PlotnineThemeable | None


class PlotnineThemeable(NamedTuple):
    properties: dict[str, Any]


class CoordmapDims(TypedDict):
    width: float
    height: float


class CoordmapPanelLog(TypedDict):
    x: float | None
    y: float | None


class CoordmapPanelDomain(TypedDict):
    left: float
    right: float
    bottom: float
    top: float


class CoordmapPanelRange(TypedDict):
    left: float
    right: float
    bottom: float
    top: float


class CoordmapPanelMapping(TypedDict):
    x: str | None
    y: str | None
    panelvar1: NotRequired[str]
    panelvar2: NotRequired[str]


class CoordmapPanelvarValues(TypedDict):
    panelvar1: NotRequired[float]
    panelvar2: NotRequired[float]


class CoordmapPanel(TypedDict):
    panel: int
    row: NotRequired[int]
    col: NotRequired[int]
    panel_vars: NotRequired[CoordmapPanelvarValues]
    log: CoordmapPanelLog
    domain: CoordmapPanelDomain
    mapping: CoordmapPanelMapping
    range: CoordmapPanelRange


class Coordmap(TypedDict):
    panels: list[CoordmapPanel]
    dims: CoordmapDims


class CoordXY(TypedDict):
    x: float
    y: float


# Data structure sent from client to server when a plot is clicked, double-clicked, or
# hovered.
class CoordInfo(TypedDict):
    x: float
    y: float
    coords_css: CoordXY
    coords_img: CoordXY
    img_css_ratio: CoordXY
    panelvar1: NotRequired[str]
    panelvar2: NotRequired[str]
    mapping: CoordmapPanelMapping
    domain: CoordmapPanelDomain
    range: CoordmapPanelRange
    log: CoordmapPanelLog
    # .nonce: float


class BrushInfo(TypedDict):
    xmin: float
    xmax: float
    ymin: float
    ymax: float
    coords_css: CoordXY
    coords_img: CoordXY
    img_css_ratio: CoordXY
    panelvar1: NotRequired[str]
    panelvar2: NotRequired[str]
    mapping: CoordmapPanelMapping
    domain: CoordmapPanelDomain
    range: CoordmapPanelRange
    log: CoordmapPanelLog
    direction: Literal["x", "y", "xy"]
    # .nonce: float


# Types that `shiny.session._session.encode_value()` (backed by `orjson`) encodes to
# JSON. `datetime.datetime` is a subclass of `datetime.date`, so `datetime.date` covers
# both.
#
# +-------------------------+---------------+
# | Python                  | JSON          |
# +=========================+===============+
# | Mapping                 | object        |
# +-------------------------+---------------+
# | list, tuple             | array         |
# +-------------------------+---------------+
# | str                     | string        |
# +-------------------------+---------------+
# | int, float              | number        |
# +-------------------------+---------------+
# | True                    | true          |
# +-------------------------+---------------+
# | False                   | false         |
# +-------------------------+---------------+
# | None                    | null          |
# +-------------------------+---------------+
# | orjson.Fragment         | raw JSON      |
# +-------------------------+---------------+
# | date, datetime, time    | ISO 8601 str  |
# +-------------------------+---------------+
# | uuid.UUID               | string        |
# +-------------------------+---------------+
Jsonifiable = Union[
    str,
    int,
    float,
    bool,
    None,
    orjson.Fragment,
    datetime.date,
    datetime.time,
    uuid.UUID,
    # Read-only `Sequence`/`Mapping` rather than invariant `List`/`Dict`, so values
    # like `dict[str, int]` type-check. The trade-off: type checkers also accept
    # other sequences (`range`, `deque`, `bytes`, ...), but only `list` and `tuple`
    # (and their subclasses) serialize; anything else raises at send time. Any
    # mapping serializes.
    Sequence["Jsonifiable"],
    Mapping[str, "Jsonifiable"],
]

JsonifiableDict = Dict[str, Jsonifiable]

MappingOrFragment = Union[Mapping[str, object], orjson.Fragment]
"""
A message to send to the browser: a mapping with `str` keys, or JSON that is already
encoded, wrapped in an `orjson.Fragment`. A `Fragment` is embedded in the message as-is,
so it isn't encoded again, and the browser receives the parsed value.
"""
