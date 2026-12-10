from __future__ import annotations

import warnings
from pathlib import Path
from shutil import copyfile
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from typing_extensions import TypeIs

if TYPE_CHECKING:
    from ..session import Session


class Unserializable: ...


T = TypeVar("T")


def is_unserializable(x: Any) -> TypeIs[Unserializable]:
    return isinstance(x, Unserializable)


async def serializer_unserializable(
    value: Any = None,
    state_dir: Path | None = None,
) -> Unserializable:
    return Unserializable()


async def serializer_default(value: T, state_dir: Path | None) -> T:
    return value


def serializer_file_input(
    value: list[dict[str, str | int]] | None,
    state_dir: Path | None,
    *,
    owns: Callable[[object], bool],
) -> Any | Unserializable:
    """
    Copy a file input's files into the bookmark `state_dir`.

    `owns` is the session's `FileUploadManager.owns`; only files the session wrote
    are copied, so a value that points elsewhere can't copy other server files.
    """
    if value is None:
        return None
    if state_dir is None:
        warnings.warn(
            "`shiny.ui.input_file()` is attempting to save bookmark state. "
            'However the App\'s `bookmark_store=` is not set to `"server"`. '
            "Either exclude the input value (`session.bookmark.exclude.append(NAME)`) "
            'or set `bookmark_store="server"`.',
            UserWarning,
            stacklevel=1,
        )
        return Unserializable()

    # `value` is a "data frame" (list of arrays). When persisting files, we need to copy the file to
    # the persistent dir and then strip the original path before saving.

    if not isinstance(value, list):
        raise ValueError(
            f"Invalid value type for file input. Expected list, received: {type(value)}"
        )

    ret_file_infos = value.copy()

    for i, file_info in enumerate(ret_file_infos):
        if not isinstance(file_info, dict):
            raise ValueError(
                f"Invalid file info type for file input ({i}). "
                f"Expected dict, received: {type(file_info)}"
            )
        if "datapath" not in file_info:
            raise ValueError(f"Missing 'datapath' key in file info ({i}).")
        if not isinstance(file_info["datapath"], str):
            raise TypeError(
                f"Invalid type for 'datapath' in file info ({i}). "
                f"Expected str, received: {type(file_info['datapath'])}"
            )

        if not owns(file_info["datapath"]):
            raise ValueError(
                f"File info ({i}) has a 'datapath' this session didn't write."
            )

        datapath = Path(file_info["datapath"])
        # Upload jobs name their files by position (`0.csv`, `1.csv`, ...), so
        # another input saved in this bookmark may already use the name.
        new_path = state_dir / datapath.name
        n = 1
        while new_path.exists():
            new_path = state_dir / f"{datapath.stem}_{n}{datapath.suffix}"
            n += 1
        copyfile(datapath, new_path)

        # Copy the dict so the live input value keeps its full path.
        ret_file_infos[i] = {**file_info, "datapath": new_path.name}

    return ret_file_infos


def can_serialize_input_file(session: Session) -> bool:
    """
    Check if the session can serialize file input.

    Args:
        session (Session): The current session.

    Returns:
        bool: True if the session can serialize file input, False otherwise.
    """
    return session.bookmark.store == "server"
