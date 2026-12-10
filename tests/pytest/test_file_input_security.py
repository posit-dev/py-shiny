"""A file input's `datapath` must be a file the session wrote.

The session records every file it writes (uploads, and files restored from a
bookmark). A client input value may only name those files, and the bookmark
serializer only copies those files, so a client can't point app code or a
bookmark save at any other file on the server.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import cast

import pytest

from shiny import App, ui
from shiny._connection import MockConnection
from shiny._fileupload import FileUploadManager
from shiny.bookmark._serializers import serializer_file_input
from shiny.input_handler import input_handlers
from shiny.session._session import AppSession
from shiny.types import FileInfo


def _make_session() -> AppSession:
    return App(ui.TagList(), None)._create_session(MockConnection())


def _upload(session: AppSession, content: bytes = b"safe") -> str:
    """Upload one file through the real upload manager; return its `datapath`."""
    manager = session._file_upload_manager
    job_id = manager.create_upload_operation(
        cast(
            "list[FileInfo]",
            [{"name": "a.txt", "size": len(content), "type": "text/plain"}],
        )
    )
    op = manager.get_upload_operation(job_id)
    assert op is not None
    with op:
        op.write_chunk(content)
    return op.finish()[0]["datapath"]


@pytest.mark.parametrize(
    "value",
    [
        [{"name": "a.txt", "size": 1, "type": "text/plain", "datapath": "/etc/hosts"}],
        ({"name": "a.txt", "datapath": "/etc/hosts"},),
        # Extra or missing keys don't matter; app code only reads `datapath`
        [{"name": "a.txt", "size": 1, "type": "x", "datapath": "/etc/hosts", "x": 1}],
        [{"datapath": "/etc/hosts"}],
        # One forged item rejects the whole value
        [{"name": "a.txt"}, {"datapath": "/etc/hosts"}],
        # Non-string paths still name something; `open(3)` opens a descriptor
        [{"datapath": 3}],
    ],
)
def test_unowned_datapath_is_rejected(value: object) -> None:
    session = _make_session()
    with pytest.raises(ValueError, match="datapath"):
        session._manage_inputs({"doc": value})
    assert "doc" not in session.input._map


def test_unowned_datapath_is_rejected_after_upload() -> None:
    session = _make_session()
    owned = _upload(session)
    value = ({"datapath": owned}, {"datapath": "/etc/hosts"})
    with pytest.raises(ValueError, match="datapath"):
        session._manage_inputs({"doc": value})


def test_owned_datapath_is_accepted() -> None:
    session = _make_session()
    owned = _upload(session)
    session._manage_inputs({"doc": ({"name": "a.txt", "datapath": owned},)})
    assert "doc" in session.input._map


@pytest.mark.parametrize(
    "value",
    [
        ["a", "b"],
        [{"name": "a.txt"}],
        {"path": "/etc/hosts"},
        "/etc/hosts",
        None,
        # Only a list of dicts (the upload shape) is inspected
        {"name": "a.txt", "datapath": "/etc/hosts"},
        {"name": ("a.txt",), "datapath": ("/etc/hosts",)},
        [[{"datapath": "/etc/hosts"}]],
        {"files": [{"datapath": "/etc/hosts"}]},
        # A null `datapath` names no file (e.g. a custom input before upload)
        [{"name": "a.txt", "datapath": None}],
    ],
)
def test_other_values_are_accepted(value: object) -> None:
    session = _make_session()
    session._manage_inputs({"doc": value})
    assert "doc" in session.input._map


def test_owns_is_exact_match(tmp_path: Path) -> None:
    # Client paths are never resolved on disk; only the exact string counts
    manager = FileUploadManager()
    try:
        owned = str(tmp_path / "a.txt")
        manager.add_owned_path(owned)
        assert manager.owns(owned)
        assert not manager.owns(str(tmp_path / "x" / ".." / "a.txt"))
        assert not manager.owns(str(tmp_path / "other.txt"))
        assert not manager.owns(None)
        assert not manager.owns({"datapath": owned})
    finally:
        manager.rm_upload_dir()


def test_serializer_copies_owned_file_without_changing_value(tmp_path: Path) -> None:
    session = _make_session()
    owned = _upload(session)
    value = [{"name": "a.txt", "size": 4, "type": "text/plain", "datapath": owned}]

    saved = serializer_file_input(
        value, tmp_path, owns=session._file_upload_manager.owns
    )

    name = os.path.basename(owned)
    assert saved == [{**value[0], "datapath": name}]
    assert (tmp_path / name).read_bytes() == b"safe"
    # The live input value keeps its full path.
    assert value[0]["datapath"] == owned


def test_serializer_refuses_unowned_file(tmp_path: Path) -> None:
    session = _make_session()
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    value: list[dict[str, str | int]] = [{"name": "a.txt", "datapath": str(secret)}]

    with pytest.raises(ValueError, match="datapath"):
        serializer_file_input(value, state_dir, owns=session._file_upload_manager.owns)
    assert list(state_dir.iterdir()) == []


def test_serializer_allows_reset_file_input(tmp_path: Path) -> None:
    session = _make_session()
    owns = session._file_upload_manager.owns
    assert serializer_file_input(None, tmp_path, owns=owns) is None


@pytest.mark.parametrize(
    "input_type", ["shiny.number", "shiny.password", "test.passthrough"]
)
def test_typed_passthrough_is_rejected(input_type: str) -> None:
    # A handler that returns its value unchanged must not skip the check
    input_handlers.add("test.passthrough", force=True)(
        lambda value, name, session: value
    )
    try:
        session = _make_session()
        with pytest.raises(ValueError, match="datapath"):
            session._manage_inputs({f"doc:{input_type}": ({"datapath": "/etc/hosts"},)})
        assert "doc" not in session.input._map
    finally:
        input_handlers.remove("test.passthrough")
