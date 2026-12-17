from __future__ import annotations

import copy
import datetime
import json
import uuid
from unittest.mock import MagicMock

import orjson

from shiny import ui
from shiny.session import Session
from shiny.types import DEPRECATED, MISSING, Jsonifiable
from shiny.ui._utils import JSEval


def test_missing_sentinels_survive_copying():
    # A sentinel is identified by identity, so a copy must be the same object --
    # `dataclasses.asdict`/`astuple` deep-copy their fields, and a copied
    # sentinel would stop comparing equal to `MISSING`.
    for sentinel in (MISSING, DEPRECATED):
        assert copy.copy(sentinel) is sentinel
        assert copy.deepcopy(sentinel) is sentinel
        assert copy.deepcopy({"a": [sentinel]})["a"][0] is sentinel


def test_missing_sentinels_repr_by_name():
    assert repr(MISSING) == "MISSING"
    assert repr(DEPRECATED) == "DEPRECATED"


def test_jsonifiable_accepts_concrete_containers():
    # Regression for #2497: `Jsonifiable` used invariant `List`/`Dict`, so a
    # `dict[str, int]` returned from a function was a pyright error. Pyright
    # checks the assignments below; the runtime assert just keeps them in use.
    def counts() -> dict[str, int]:
        return {"a": 1}

    def names() -> list[str]:
        return ["a"]

    def nested() -> dict[str, list[int]]:
        return {"a": [1]}

    values: list[Jsonifiable] = [counts(), names(), nested(), ("a", 1)]
    assert len(values) == 4


def test_jsonifiable_accepts_orjson_encoded_types():
    values: list[Jsonifiable] = [
        orjson.Fragment(b"1"),
        datetime.date(2026, 1, 2),
        datetime.datetime(2026, 1, 2, 3, 4, 5),
        datetime.time(3, 4, 5),
        uuid.UUID("12345678-1234-5678-1234-567812345678"),
    ]
    assert len(values) == 5


def test_input_selectize_encodes_orjson_types_without_mutating_options():
    caller_plugins = ["drag_drop"]
    uid = uuid.UUID("12345678-1234-5678-1234-567812345678")
    caller_options: dict[str, Jsonifiable | JSEval] = {
        "plugins": caller_plugins,
        "frag": orjson.Fragment(b'{"raw":true}'),
        "date": datetime.date(2026, 1, 2),
        "time": datetime.time(9, 30),
        "id": uid,
        "render": JSEval("{ item: function(item, escape) { return item.label; } }"),
    }

    tag = ui.input_selectize(
        "sel",
        "Select",
        ["a", "b"],
        multiple=True,
        options=caller_options,
    )

    # Caller's dict and plugins list must not be mutated.
    assert caller_plugins == ["drag_drop"]
    assert caller_options["plugins"] is caller_plugins

    html = tag.get_html_string()
    start = html.index('type="application/json"')
    body_start = html.index(">", start) + 1
    body_end = html.index("</script>", body_start)
    parsed = json.loads(html[body_start:body_end])

    assert parsed["plugins"] == ["drag_drop", "remove_button"]
    assert parsed["frag"] == {"raw": True}
    assert parsed["date"] == "2026-01-02"
    assert parsed["time"] == "09:30:00"
    assert parsed["id"] == str(uid)
    assert "function(item, escape)" in parsed["render"]
    assert 'data-eval="[&quot;render&quot;]"' in html


def test_update_selectize_encodes_orjson_types():
    uid = uuid.UUID("12345678-1234-5678-1234-567812345678")
    options: dict[str, Jsonifiable | JSEval] = {
        "frag": orjson.Fragment(b'{"raw":true}'),
        "date": datetime.date(2026, 1, 2),
        "time": datetime.time(9, 30),
        "id": uid,
        "render": JSEval("{ item: function(item, escape) { return item.label; } }"),
    }

    sent: list[tuple[str, dict[str, object]]] = []

    def _record(id: str, msg: dict[str, object]) -> None:
        sent.append((id, msg))

    mock_session = MagicMock(spec=Session)
    mock_session.send_input_message.side_effect = _record

    ui.update_selectize("sel", options=options, session=mock_session)

    config_msgs = [msg for id_, msg in sent if id_ == "sel" and "config" in msg]
    assert len(config_msgs) == 1
    html = str(config_msgs[0]["config"])
    start = html.index('type="application/json"')
    body_start = html.index(">", start) + 1
    body_end = html.index("</script>", body_start)
    parsed = json.loads(html[body_start:body_end])

    assert parsed["frag"] == {"raw": True}
    assert parsed["date"] == "2026-01-02"
    assert parsed["time"] == "09:30:00"
    assert parsed["id"] == str(uid)
    assert "function(item, escape)" in parsed["render"]
    assert 'data-eval="[&quot;render&quot;]"' in html
