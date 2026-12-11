from __future__ import annotations

import contextlib
import contextvars
import gc
import linecache
import os
import sys
import tempfile
import threading
import time
import tracemalloc
import webbrowser
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .._hostenv import is_codespaces, is_workbench
from ._store import (
    MemoryAllocation,
    ProfileEvent,
    ProfileEventKind,
    ProfileStore,
    _path_under_prefix,
    format_bytes,
    format_duration,
    shiny_package_prefix,
)
from ._web import (
    PROFILE_ROUTE_PREFIX,
    InjectProfilerBadgeMiddleware,
    build_dashboard_html,
    create_profile_routes,
)

if TYPE_CHECKING:
    from pyinstrument import Profiler
    from pyinstrument.session import Session

PROFILE_ENV_VAR = "SHINY_PROFILE"
PROFILE_OUTPUT_ENV_VAR = "SHINY_PROFILE_OUTPUT"
PROFILE_OPEN_ENV_VAR = "SHINY_PROFILE_OPEN"
PROFILE_INTERVAL_ENV_VAR = "SHINY_PROFILE_INTERVAL"
PROFILE_APP_NAME_ENV_VAR = "SHINY_PROFILE_APP_NAME"
PROFILE_MEMORY_ENV_VAR = "SHINY_PROFILE_MEMORY"

DEFAULT_PROFILE_INTERVAL = 0.001
MIN_PYINSTRUMENT_VERSION = "5.0.0"

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSY_VALUES = frozenset({"0", "false", "no", "off"})

_profile_store = ProfileStore()
_enabled_override: bool | None = None
_memory_enabled_override: bool | None = None
_finalized: bool = False
_active_shiny_profiler: contextvars.ContextVar[Profiler | None] = (
    contextvars.ContextVar("shiny_active_profiler", default=None)
)

_gc_lock = threading.Lock()
_gc_active_count = 0
_gc_start_stack: list[float] = []
_gc_total_time = 0.0
_gc_total_collections = 0

_mem_lock = threading.Lock()
_mem_active_count = 0
_mem_started_by_shiny = False


def _current_rss_bytes() -> int:
    try:
        import resource
    except ImportError:
        return 0
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return int(rss)
    return int(rss) * 1024


def _acquire_memory_tracker() -> tuple[int, tracemalloc.Snapshot] | None:
    global _mem_active_count, _mem_started_by_shiny
    if not is_memory_profiling_enabled():
        return None
    with _mem_lock:
        if _mem_active_count == 0:
            if not tracemalloc.is_tracing():
                tracemalloc.start(1)
                _mem_started_by_shiny = True
            else:
                _mem_started_by_shiny = False
            tracemalloc.reset_peak()
        _mem_active_count += 1
        current, _ = tracemalloc.get_traced_memory()
        snapshot = tracemalloc.take_snapshot()
        return (current, snapshot)


def _extract_memory_allocations(
    start_snap: tracemalloc.Snapshot,
    end_snap: tracemalloc.Snapshot,
    session: Session,
    *,
    max_items: int = 10,
) -> tuple[MemoryAllocation, ...]:
    shiny_prefix = shiny_package_prefix()
    sys_prefixes = list(session.sys_prefixes)
    diffs = end_snap.compare_to(start_snap, "lineno")
    entries: list[MemoryAllocation] = []

    for stat in diffs:
        if stat.size_diff == 0 or not stat.traceback:
            continue
        frame = stat.traceback[0]
        file_path = frame.filename
        if not file_path:
            continue
        is_app = (
            not file_path.startswith("<")
            and not _path_under_prefix(file_path, shiny_prefix)
            and not any(_path_under_prefix(file_path, p) for p in sys_prefixes)
        )
        code = linecache.getline(file_path, frame.lineno).strip()
        entries.append(
            MemoryAllocation(
                file_path=file_path,
                file_path_short=session.shorten_path(file_path),
                line_no=frame.lineno,
                size_diff=stat.size_diff,
                count_diff=stat.count_diff,
                is_app_code=is_app,
                code=code,
            )
        )
        if len(entries) >= 80:
            break

    app_entries = [e for e in entries if e.is_app_code]
    pool = app_entries if app_entries else entries
    return tuple(pool[:max_items])


def _release_memory_tracker(
    mem_start: tuple[int, tracemalloc.Snapshot] | None,
    session: Session | None,
) -> tuple[bool, int, int, int, tuple[MemoryAllocation, ...]]:
    global _mem_active_count, _mem_started_by_shiny
    if mem_start is None:
        return (False, 0, 0, 0, ())

    start_current, start_snap = mem_start
    delta = 0
    peak = 0
    rss = _current_rss_bytes()
    allocations: tuple[MemoryAllocation, ...] = ()

    with _mem_lock:
        if tracemalloc.is_tracing():
            end_current, peak = tracemalloc.get_traced_memory()
            delta = end_current - start_current
            if session is not None:
                end_snap = tracemalloc.take_snapshot()
                allocations = _extract_memory_allocations(start_snap, end_snap, session)
        _mem_active_count = max(0, _mem_active_count - 1)
        if _mem_active_count == 0 and _mem_started_by_shiny:
            tracemalloc.stop()
            _mem_started_by_shiny = False

    return (True, delta, peak, rss, allocations)


def _gc_callback(phase: str, _info: dict[str, int]) -> None:
    global _gc_total_time, _gc_total_collections
    now = time.perf_counter()
    if phase == "start":
        _gc_start_stack.append(now)
    elif phase == "stop" and _gc_start_stack:
        started = _gc_start_stack.pop()
        _gc_total_time += max(0.0, now - started)
        _gc_total_collections += 1


def _acquire_gc_tracker() -> tuple[float, int]:
    global _gc_active_count
    with _gc_lock:
        if _gc_active_count == 0 and _gc_callback not in gc.callbacks:
            gc.callbacks.append(_gc_callback)
        _gc_active_count += 1
        return (_gc_total_time, _gc_total_collections)


def _release_gc_tracker(start_time: float, start_count: int) -> tuple[float, int]:
    global _gc_active_count
    with _gc_lock:
        elapsed = max(0.0, _gc_total_time - start_time)
        count = max(0, _gc_total_collections - start_count)
        _gc_active_count = max(0, _gc_active_count - 1)
        if _gc_active_count == 0:
            _gc_start_stack.clear()
            if _gc_callback in gc.callbacks:
                gc.callbacks.remove(_gc_callback)
        return (elapsed, count)


def is_profiling_enabled() -> bool:
    if _enabled_override is not None:
        return _enabled_override
    return os.environ.get(PROFILE_ENV_VAR, "").strip().lower() in _TRUTHY_VALUES


def set_profiling_enabled(enabled: bool | None) -> None:
    global _enabled_override
    _enabled_override = enabled


def is_memory_profiling_enabled() -> bool:
    if _memory_enabled_override is not None:
        return _memory_enabled_override
    return os.environ.get(PROFILE_MEMORY_ENV_VAR, "").strip().lower() in _TRUTHY_VALUES


def set_memory_profiling_enabled(enabled: bool | None) -> None:
    global _memory_enabled_override
    _memory_enabled_override = enabled


def get_profile_interval() -> float:
    raw = os.environ.get(PROFILE_INTERVAL_ENV_VAR)
    if not raw:
        return DEFAULT_PROFILE_INTERVAL
    try:
        val = float(raw)
        return val if val > 0 else DEFAULT_PROFILE_INTERVAL
    except ValueError:
        return DEFAULT_PROFILE_INTERVAL


def get_profile_output_path() -> str | None:
    val = os.environ.get(PROFILE_OUTPUT_ENV_VAR, "").strip()
    return val or None


def should_open_profile_on_exit() -> bool:
    raw = os.environ.get(PROFILE_OPEN_ENV_VAR, "").strip().lower()
    if raw in _FALSY_VALUES:
        return False
    if raw in _TRUTHY_VALUES:
        return True
    return True


def require_pyinstrument() -> None:
    try:
        import pyinstrument
    except ImportError as exc:
        raise ImportError(
            "Profiling requires the `pyinstrument` package (>= 5.0.0). "
            'Install it with `pip install "shiny[profile]"` or '
            "`pip install pyinstrument`."
        ) from exc

    from packaging.version import parse

    installed = getattr(pyinstrument, "__version__", "0.0.0")
    if parse(installed) < parse(MIN_PYINSTRUMENT_VERSION):
        raise ImportError(
            f"Profiling requires `pyinstrument>={MIN_PYINSTRUMENT_VERSION}`, "
            f"but version {installed} is installed. "
            'Upgrade with `pip install --upgrade "shiny[profile]"`.'
        )


def get_profiler_store() -> ProfileStore:
    app_name = os.environ.get(PROFILE_APP_NAME_ENV_VAR, "").strip()
    if app_name and not _profile_store.app_name:
        _profile_store.app_name = app_name
    return _profile_store


def reset_profiler_store() -> None:
    global _finalized
    _profile_store.clear()
    _profile_store.resume()
    _profile_store.app_name = ""
    _finalized = False


class _ProfilerHandle:
    __slots__ = (
        "profiler",
        "shiny_token",
        "stale_token",
        "gc_start_time",
        "gc_start_count",
        "mem_start",
    )

    def __init__(
        self,
        profiler: Profiler,
        shiny_token: contextvars.Token[Profiler | None],
        stale_token: contextvars.Token[Any] | None,
        gc_start_time: float,
        gc_start_count: int,
        mem_start: tuple[int, tracemalloc.Snapshot] | None,
    ) -> None:
        self.profiler = profiler
        self.shiny_token = shiny_token
        self.stale_token = stale_token
        self.gc_start_time = gc_start_time
        self.gc_start_count = gc_start_count
        self.mem_start = mem_start


def _try_start_profiler(target_description: str) -> _ProfilerHandle | None:
    if not is_profiling_enabled() or _profile_store.is_paused:
        return None
    active_parent = _active_shiny_profiler.get()
    if active_parent is not None and active_parent.is_running:
        return None

    try:
        from pyinstrument import Profiler
        from pyinstrument.stack_sampler import (
            active_profiler_context_var,
            get_stack_sampler,
        )
    except ImportError:
        return None

    stale_token: contextvars.Token[Any] | None = None
    existing_target = active_profiler_context_var.get()
    if existing_target is not None:
        sampler = get_stack_sampler()
        is_live = any(sub.target == existing_target for sub in sampler.subscribers)
        if is_live:
            return None
        stale_token = active_profiler_context_var.set(None)

    profiler = Profiler(interval=get_profile_interval(), async_mode="enabled")
    try:
        profiler.start(target_description=target_description)
    except RuntimeError:
        if stale_token is not None:
            active_profiler_context_var.reset(stale_token)
        return None

    gc_start_time, gc_start_count = _acquire_gc_tracker()
    mem_start = _acquire_memory_tracker()
    shiny_token = _active_shiny_profiler.set(profiler)
    return _ProfilerHandle(
        profiler=profiler,
        shiny_token=shiny_token,
        stale_token=stale_token,
        gc_start_time=gc_start_time,
        gc_start_count=gc_start_count,
        mem_start=mem_start,
    )


def _finish_profiler(
    handle: _ProfilerHandle,
    *,
    kind: ProfileEventKind,
    label: str,
    trigger: str | None = None,
) -> ProfileEvent | None:
    session: Session | None = None
    gc_time = 0.0
    gc_count = 0
    memory_tracked = False
    mem_delta = 0
    mem_peak = 0
    rss_bytes = 0
    mem_allocations: tuple[MemoryAllocation, ...] = ()
    try:
        session = handle.profiler.stop()
    except RuntimeError:
        return None
    finally:
        gc_time, gc_count = _release_gc_tracker(
            handle.gc_start_time, handle.gc_start_count
        )
        memory_tracked, mem_delta, mem_peak, rss_bytes, mem_allocations = (
            _release_memory_tracker(handle.mem_start, session)
        )
        _active_shiny_profiler.reset(handle.shiny_token)
        if handle.stale_token is not None:
            from pyinstrument.stack_sampler import active_profiler_context_var

            active_profiler_context_var.reset(handle.stale_token)

    if session is None:
        return None

    return get_profiler_store().record(
        kind=kind,
        label=label,
        session=session,
        trigger=trigger,
        gc_time=gc_time,
        gc_count=gc_count,
        memory_tracked=memory_tracked,
        mem_delta=mem_delta,
        mem_peak=mem_peak,
        rss_bytes=rss_bytes,
        mem_allocations=mem_allocations,
    )


@contextlib.contextmanager
def profile_sync(
    kind: ProfileEventKind,
    label: str,
    *,
    trigger: str | None = None,
) -> Generator[None, None, None]:
    if not is_profiling_enabled():
        yield
        return

    handle = _try_start_profiler(label)
    if handle is None:
        yield
        return

    try:
        yield
    finally:
        _finish_profiler(handle, kind=kind, label=label, trigger=trigger)


@contextlib.asynccontextmanager
async def profile_async(
    kind: ProfileEventKind,
    label: str,
    *,
    trigger: str | None = None,
) -> AsyncGenerator[None, None]:
    if not is_profiling_enabled():
        yield
        return

    handle = _try_start_profiler(label)
    if handle is None:
        yield
        return

    try:
        yield
    finally:
        _finish_profiler(handle, kind=kind, label=label, trigger=trigger)


def write_profile_report(
    output_path: str | Path | None = None,
    *,
    app_name: str = "",
) -> Path:
    store = get_profiler_store()
    html_content = build_dashboard_html(
        store,
        standalone=True,
        app_name=app_name or store.app_name,
    )

    if output_path is not None:
        path = Path(output_path).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html_content, encoding="utf-8")
        return path

    report_dir = Path(tempfile.mkdtemp(prefix="shiny-profile-"))
    report_path = report_dir / "shiny-profile.html"
    report_path.write_text(html_content, encoding="utf-8")
    return report_path


def finalize_profile_on_exit(
    *,
    output_path: str | Path | None = None,
    open_browser: bool | None = None,
    app_name: str = "",
) -> Path | None:
    global _finalized
    if _finalized or not is_profiling_enabled():
        return None
    _finalized = True

    store = get_profiler_store()
    resolved_output = (
        output_path if output_path is not None else get_profile_output_path()
    )

    if not store.events() and resolved_output is None:
        print(
            "\nShiny Profiler: no app activity was recorded during this run.",
            file=sys.stderr,
        )
        return None

    report_path = write_profile_report(
        resolved_output,
        app_name=app_name or store.app_name,
    )
    print(
        store.format_terminal_summary(report_path=report_path),
        file=sys.stderr,
    )

    should_open = (
        should_open_profile_on_exit() if open_browser is None else open_browser
    )
    if should_open and not is_workbench() and not is_codespaces():
        webbrowser.open(report_path.as_uri(), new=2)

    return report_path


def format_trigger_inputs(data: dict[str, object]) -> str | None:
    seen: dict[str, None] = {}
    for raw_key in data.keys():
        name = raw_key.split(":", 1)[0]
        if not name.startswith(".clientdata_"):
            seen[name] = None
    if not seen:
        return None
    keys = list(seen.keys())
    shown = [f"input.{k}" for k in keys[:4]]
    suffix = f" (+{len(keys) - 4} more)" if len(keys) > 4 else ""
    return ", ".join(shown) + suffix


__all__ = (
    "PROFILE_APP_NAME_ENV_VAR",
    "PROFILE_ENV_VAR",
    "PROFILE_INTERVAL_ENV_VAR",
    "PROFILE_MEMORY_ENV_VAR",
    "PROFILE_OPEN_ENV_VAR",
    "PROFILE_OUTPUT_ENV_VAR",
    "PROFILE_ROUTE_PREFIX",
    "InjectProfilerBadgeMiddleware",
    "MemoryAllocation",
    "ProfileEvent",
    "ProfileEventKind",
    "ProfileStore",
    "build_dashboard_html",
    "create_profile_routes",
    "finalize_profile_on_exit",
    "format_bytes",
    "format_duration",
    "format_trigger_inputs",
    "get_profile_interval",
    "get_profile_output_path",
    "get_profiler_store",
    "is_memory_profiling_enabled",
    "is_profiling_enabled",
    "profile_async",
    "profile_sync",
    "require_pyinstrument",
    "reset_profiler_store",
    "set_memory_profiling_enabled",
    "set_profiling_enabled",
    "should_open_profile_on_exit",
    "write_profile_report",
)
