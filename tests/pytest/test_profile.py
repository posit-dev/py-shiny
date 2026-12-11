from __future__ import annotations

import asyncio
import builtins
import json
import sys
import types
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

import shiny._profile as profile_mod
from shiny import App, Inputs, Outputs, Session, reactive, render, ui
from shiny._connection import MockConnection
from shiny._profile import (
    ProfileStore,
    finalize_profile_on_exit,
    format_bytes,
    format_duration,
    format_trigger_inputs,
    get_profiler_store,
    is_memory_profiling_enabled,
    is_profiling_enabled,
    profile_async,
    profile_sync,
    require_pyinstrument,
    reset_profiler_store,
    set_memory_profiling_enabled,
    set_profiling_enabled,
    write_profile_report,
)
from shiny._profile._store import analyze_session_frames
from shiny._profile._web import build_dashboard_html


@pytest.fixture(autouse=True)
def clean_profiler_state() -> Iterator[None]:
    reset_profiler_store()
    set_profiling_enabled(None)
    set_memory_profiling_enabled(None)
    yield
    reset_profiler_store()
    set_profiling_enabled(None)
    set_memory_profiling_enabled(None)


def _burn_cpu(iterations: int = 180_000) -> int:
    total = 0
    for i in range(iterations):
        total += i * i
    return total


def test_format_duration() -> None:
    assert format_duration(0.00025) == "250 \u00b5s"
    assert format_duration(0.0123) == "12.3 ms"
    assert format_duration(1.456) == "1.46 s"


def test_format_trigger_inputs() -> None:
    assert format_trigger_inputs({".clientdata_pixelratio": 2}) is None
    assert (
        format_trigger_inputs(
            {"n:shiny.number": 10, ".clientdata_output_p_hidden": False, "n": 10}
        )
        == "input.n"
    )
    assert (
        format_trigger_inputs({"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 6})
        == "input.a, input.b, input.c, input.d (+2 more)"
    )


def test_profile_disabled_is_noop() -> None:
    set_profiling_enabled(False)
    assert not is_profiling_enabled()

    with profile_sync("startup", "App startup"):
        _burn_cpu(10_000)

    assert get_profiler_store().events() == []


@pytest.mark.asyncio
async def test_profile_captures_sync_cpu_and_async_wait() -> None:
    set_profiling_enabled(True)

    with profile_sync("startup", "App startup"):
        _burn_cpu(250_000)

    async def slow_io() -> None:
        await asyncio.sleep(0.04)

    async with profile_async("output", "output: chart", trigger="input.bins"):
        _burn_cpu(200_000)
        await slow_io()

    store = get_profiler_store()
    events = store.events()
    assert len(events) == 2
    assert events[0].kind == "startup"
    assert events[1].kind == "output"
    assert events[1].label == "output: chart"
    assert events[1].trigger == "input.bins"

    summary = store.summarize()
    assert summary.event_count == 2
    assert summary.total_duration > 0.03
    assert summary.await_time > 0.02
    assert summary.app_time > 0.0
    assert summary.slowest_event is not None

    hotspot_names = {h.function for h in summary.hotspots}
    assert "_burn_cpu" in hotspot_names or "slow_io" in hotspot_names

    combined = store.combined_session()
    assert combined is not None
    app_t, await_t, lib_t, hotspots = analyze_session_frames(combined)
    assert app_t + await_t + lib_t > 0
    assert hotspots


@pytest.mark.asyncio
async def test_nested_and_outliving_child_task_profiling() -> None:
    set_profiling_enabled(True)
    child_done = asyncio.Event()

    async def detached_child() -> None:
        await asyncio.sleep(0.015)
        async with profile_async("extended_task", "extended_task bg"):
            _burn_cpu(120_000)
            await asyncio.sleep(0.02)
        child_done.set()

    async with profile_async("effect", "reactive.effect outer"):
        with profile_sync("rpc", "nested should skip"):
            _burn_cpu(50_000)
        child_task = asyncio.create_task(detached_child())

    await child_done.wait()
    await child_task

    labels = [ev.label for ev in get_profiler_store().events()]
    assert "reactive.effect outer" in labels
    assert "extended_task bg" in labels
    assert "nested should skip" not in labels


def test_profile_store_pause_resume_clear_and_eviction() -> None:
    from pyinstrument import Profiler

    store = ProfileStore(max_events=2)

    def make_session() -> Any:
        p = Profiler(async_mode="enabled")
        p.start()
        _burn_cpu(20_000)
        return p.stop()

    ev1 = store.record("output", "output: a", make_session())
    ev2 = store.record("output", "output: b", make_session())
    assert ev1 is not None and ev2 is not None
    assert store.get_event(ev1.id) is ev1
    assert store.get_event(ev2.id) is ev2

    store.pause()
    assert store.is_paused
    assert store.record("output", "output: ignored", make_session()) is None

    store.resume()
    ev3 = store.record("output", "output: c", make_session())
    assert ev3 is not None
    assert len(store.events()) == 2
    assert store.get_event(ev1.id) is None
    assert store.get_event(ev2.id) is ev2
    assert store.get_event(ev3.id) is ev3

    store.clear()
    assert store.events() == []
    assert store.combined_session() is None
    assert store.summarize().event_count == 0


def test_require_pyinstrument_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pyinstrument":
            raise ImportError("No module named 'pyinstrument'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "pyinstrument", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(ImportError, match=r"shiny\[profile\]"):
        require_pyinstrument()


def test_require_pyinstrument_old_version(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_mod = types.ModuleType("pyinstrument")
    fake_mod.__dict__["__version__"] = "4.7.3"
    monkeypatch.setitem(sys.modules, "pyinstrument", fake_mod)

    with pytest.raises(ImportError, match=r">=5\.0\.0"):
        require_pyinstrument()


def test_profile_routes_absent_when_disabled() -> None:
    set_profiling_enabled(False)
    app = App(ui.page_fluid("hello"), None)

    client = TestClient(app)
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "data-shiny-profiler-badge" not in root_res.text

    prof_res = client.get("/__profile")
    assert prof_res.status_code == 404


def test_live_dashboard_routes_and_badge_injection() -> None:
    set_profiling_enabled(True)

    def dynamic_ui(request: Any) -> ui.Tag:
        _burn_cpu(120_000)
        return ui.page_fluid(ui.h1("Profiled App"))

    app = App(dynamic_ui, None)
    client = TestClient(app)

    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "data-shiny-profiler-badge" in root_res.text
    assert "__profile" in root_res.text
    assert "btn-rec" in root_res.text
    assert "btn-clr" in root_res.text
    assert "__profile/api/pause" in root_res.text
    assert "__profile/api/clear" in root_res.text

    dash_res = client.get("/__profile")
    assert dash_res.status_code == 200
    assert "Shiny Profiler" in dash_res.text
    assert "How to read this profile" in dash_res.text
    assert "Flamegraph (Timeline)" in dash_res.text
    assert "Call Stack (Tree)" in dash_res.text

    summary_res = client.get("/__profile/api/summary")
    assert summary_res.status_code == 200
    payload = summary_res.json()
    assert payload["summary"]["event_count"] >= 1
    assert payload["events"][0]["kind"] == "page_load"
    assert payload["events"][0]["label"] == "GET /"

    render_tl = client.get("/__profile/render?id=combined&view=timeline")
    assert render_tl.status_code == 200
    assert "pyinstrumentHTMLRenderer" in render_tl.text
    assert "timeline" in render_tl.text

    render_cs = client.get("/__profile/render?id=combined&view=call-stack")
    assert render_cs.status_code == 200
    assert "call-stack" in render_cs.text

    dl_res = client.get("/__profile/download")
    assert dl_res.status_code == 200
    assert 'filename="shiny-profile.html"' in dl_res.headers["content-disposition"]
    assert "Standalone Report" in dl_res.text

    ss_res = client.get("/__profile/speedscope?id=combined")
    assert ss_res.status_code == 200
    ss_data = json.loads(ss_res.text)
    assert "profiles" in ss_data

    assert client.post("/__profile/api/pause").json() == {"paused": True}
    assert client.post("/__profile/api/resume").json() == {"paused": False}
    assert client.post("/__profile/api/clear").json() == {"cleared": True}
    assert client.get("/__profile/api/summary").json()["summary"]["event_count"] == 0
    assert client.get("/__profile/speedscope?id=combined").status_code == 404


def test_ensure_profiler_mounted_on_prebuilt_app() -> None:
    set_profiling_enabled(False)
    app = App(ui.page_fluid("prebuilt"), None)
    assert TestClient(app).get("/__profile").status_code == 404

    set_profiling_enabled(True)
    app._ensure_profiler_mounted()
    assert TestClient(app).get("/__profile").status_code == 200


@pytest.mark.asyncio
async def test_session_reactive_outputs_effects_and_extended_task_profiled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_profiling_enabled(True)

    task_finished = asyncio.Event()

    def server(input: Inputs, output: Outputs, session: Session) -> None:
        @reactive.calc
        def computed() -> int:
            return _burn_cpu(80_000) + int(input.n())

        @render.text
        def greeting() -> str:
            return f"val={computed()}"

        @reactive.effect
        def side_effect() -> None:
            _ = input.n()
            _burn_cpu(40_000)

        @reactive.extended_task
        async def bg_job(x: int) -> int:
            await asyncio.sleep(0.02)
            task_finished.set()
            return x * 2

        @reactive.effect
        @reactive.event(input.run_task)
        def trigger_task() -> None:
            bg_job.invoke(int(input.n()))

    app = App(ui.page_fluid(ui.output_text("greeting")), server)
    conn = MockConnection()
    session = app._create_session(conn)
    run_task = asyncio.create_task(session._run())

    conn.cause_receive(
        json.dumps(
            {
                "method": "init",
                "data": {
                    "n": 1,
                    "run_task": 0,
                    ".clientdata_output_greeting_hidden": False,
                },
            }
        )
    )
    await asyncio.sleep(0.05)
    await reactive.flush()

    conn.cause_receive(
        json.dumps(
            {
                "method": "update",
                "data": {"n:shiny.number": 5, "run_task": 1},
            }
        )
    )
    await asyncio.wait_for(task_finished.wait(), timeout=5.0)
    await reactive.flush()

    conn.cause_disconnect()
    await asyncio.wait_for(run_task, timeout=5.0)

    store = get_profiler_store()
    events = store.events()
    kinds = {ev.kind for ev in events}
    assert "session_init" in kinds
    assert "output" in kinds
    assert "effect" in kinds
    assert "extended_task" in kinds

    output_events = [ev for ev in events if ev.kind == "output"]
    assert any(ev.label == "output: greeting" for ev in output_events)
    assert any(
        ev.trigger is not None and "input.n" in ev.trigger for ev in output_events
    )

    terminal_summary = store.format_terminal_summary()
    assert "Shiny Profile Summary (pyinstrument)" in terminal_summary
    assert "output: greeting" in terminal_summary

    standalone_html = build_dashboard_html(store, standalone=True, app_name="demo.py")
    assert "Standalone Report" in standalone_html
    assert "pyi_template_before" in standalone_html
    assert "pyi_sessions" in standalone_html

    report_path = tmp_path / "nested" / "report.html"
    written = write_profile_report(report_path, app_name="demo.py")
    assert written == report_path.resolve()
    assert written.is_file()

    opened_urls: list[str] = []

    def fake_open(url: str, new: int = 0) -> bool:
        opened_urls.append(url)
        return True

    monkeypatch.setattr(profile_mod.webbrowser, "open", fake_open)
    final_path = finalize_profile_on_exit(
        output_path=tmp_path / "exit-report.html",
        open_browser=False,
        app_name="demo.py",
    )
    assert final_path is not None
    assert final_path == (tmp_path / "exit-report.html").resolve()
    assert final_path.is_file()
    assert opened_urls == []


def test_shiny_config_load_profiles_startup(tmp_path: Path) -> None:
    from shiny._uvicorn import ShinyConfig

    set_profiling_enabled(True)
    app_file = tmp_path / "sample_startup_app.py"
    app_file.write_text(
        "from shiny import App, ui\n"
        "total = sum(i * i for i in range(100_000))\n"
        "app = App(ui.page_fluid(str(total)), None)\n",
        encoding="utf-8",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        config = ShinyConfig("sample_startup_app:app", ws="none")
        config.load()
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("sample_startup_app", None)

    events = get_profiler_store().events()
    assert any(ev.kind == "startup" and ev.label == "App startup" for ev in events)


@pytest.mark.asyncio
async def test_profile_rpc_and_download_handlers(tmp_path: Path) -> None:
    set_profiling_enabled(True)

    csv_file = tmp_path / "out.csv"
    csv_file.write_text("a,b\n1,2\n", encoding="utf-8")

    def server(input: Inputs, output: Outputs, session: Session) -> None:
        async def custom_rpc(x: int) -> int:
            await asyncio.sleep(0.015)
            return x + 1

        session.set_message_handler("my_rpc", custom_rpc)

        @render.download_button(filename="stream.txt")
        async def dl_stream() -> AsyncIterator[str]:
            await asyncio.sleep(0.015)
            yield "hello"

        @render.download_button(filename="file.csv")
        def dl_file() -> str:
            _burn_cpu(40_000)
            return str(csv_file)

    app = App(ui.page_fluid("dl"), server)
    conn = MockConnection()
    session = app._create_session(conn)
    run_task = asyncio.create_task(session._run())

    conn.cause_receive(json.dumps({"method": "init", "data": {}}))
    await asyncio.sleep(0.03)
    await reactive.flush()

    conn.cause_receive(json.dumps({"method": "my_rpc", "tag": 1, "args": [41]}))
    await asyncio.sleep(0.05)

    client = TestClient(app)
    res_stream = client.get(f"/session/{session.id}/download/dl_stream")
    assert res_stream.status_code == 200
    assert res_stream.text == "hello"

    res_file = client.get(f"/session/{session.id}/download/dl_file")
    assert res_file.status_code == 200
    assert "1,2" in res_file.text

    conn.cause_disconnect()
    await asyncio.wait_for(run_task, timeout=5.0)

    labels = {(ev.kind, ev.label) for ev in get_profiler_store().events()}
    assert ("rpc", "rpc: my_rpc") in labels
    assert ("download", "download: dl_stream") in labels
    assert ("download", "download: dl_file") in labels


def test_source_profiles_track_exact_executing_lines(tmp_path: Path) -> None:
    from shiny._profile._store import extract_source_profiles

    set_profiling_enabled(True)
    helper_py = tmp_path / "line_timing_helper.py"
    helper_py.write_text(
        "def two_loops() -> int:\n"
        "    fast = sum(range(10))\n"
        "    slow_a = sum(i * i for i in range(220_000))\n"
        "    slow_b = sum(i * i for i in range(220_000))\n"
        "    return fast + slow_a + slow_b\n",
        encoding="utf-8",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        import importlib

        mod = importlib.import_module("line_timing_helper")
        with profile_sync("effect", "reactive.effect two_loops"):
            mod.two_loops()
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("line_timing_helper", None)

    store = get_profiler_store()
    combined = store.combined_session()
    profiles = extract_source_profiles(combined)
    assert len(profiles) >= 1

    target = next(
        (sf for sf in profiles if sf.file_path.endswith("line_timing_helper.py")), None
    )
    assert target is not None
    assert target.total_time > 0
    hot_lines = {ln.line_no for ln in target.lines if ln.total_time > 0}
    assert 3 in hot_lines or 4 in hot_lines
    assert all(not sf.file_path.endswith("_store.py") for sf in profiles)

    app = App(ui.page_fluid("src"), None)
    client = TestClient(app)
    api_data = client.get("/__profile/api/summary").json()
    assert "source_files" in api_data
    assert any(
        sf["file_path"].endswith("line_timing_helper.py")
        for sf in api_data["source_files"]
    )
    standalone = build_dashboard_html(store, standalone=True, app_name="src.py")
    assert "Source Code Timing" in standalone
    assert "line_timing_helper.py" in standalone


def test_gc_pauses_tracked_and_callback_cleaned_up() -> None:
    import gc

    set_profiling_enabled(True)
    callbacks_before = len(gc.callbacks)

    with profile_sync("effect", "reactive.effect gc_work"):
        junk = [[i] for i in range(5_000)]
        del junk
        gc.collect()

    assert len(gc.callbacks) == callbacks_before

    store = get_profiler_store()
    events = store.events()
    assert len(events) == 1
    assert events[0].gc_count >= 1
    assert events[0].gc_time >= 0.0

    summary = store.summarize()
    assert summary.total_gc_count >= 1
    assert "GC pauses" in store.format_terminal_summary()
    assert summary.to_dict()["total_gc_count"] >= 1


def test_format_bytes() -> None:
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048, signed=True) == "+2.0 KB"
    assert format_bytes(-2 * 1024 * 1024, signed=True) == "-2.0 MB"


def test_memory_profiling_tracks_allocations_and_cleans_up_tracemalloc() -> None:
    import tracemalloc

    set_profiling_enabled(True)
    set_memory_profiling_enabled(True)
    assert is_memory_profiling_enabled()

    was_tracing = tracemalloc.is_tracing()
    retained: list[bytes] = []

    with profile_sync("output", "output: big_table"):
        retained.append(b"x" * 250_000)

    assert tracemalloc.is_tracing() == was_tracing

    store = get_profiler_store()
    events = store.events()
    assert len(events) == 1
    ev = events[0]
    assert ev.memory_tracked is True
    assert ev.mem_delta >= 200_000
    assert ev.mem_peak >= 200_000
    assert len(ev.mem_allocations) >= 1

    summary = store.summarize()
    assert summary.memory_tracked is True
    assert summary.total_mem_delta >= 200_000
    assert summary.peak_mem_bytes >= 200_000
    assert len(summary.memory_allocations) >= 1

    terminal = store.format_terminal_summary()
    assert "Memory" in terminal
    assert "Top memory allocations" in terminal

    app = App(ui.page_fluid("mem"), None)
    api = TestClient(app).get("/__profile/api/summary").json()
    assert api["summary"]["memory_tracked"] is True
    assert len(api["summary"]["memory_allocations"]) >= 1
    standalone = build_dashboard_html(store, standalone=True, app_name="mem.py")
    assert "Top Memory Allocations" in standalone
    del retained
