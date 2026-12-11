from __future__ import annotations

import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from pyinstrument.frame import Frame
    from pyinstrument.session import Session

ProfileEventKind = Literal[
    "startup",
    "page_load",
    "session_init",
    "output",
    "effect",
    "download",
    "rpc",
    "extended_task",
]

KIND_LABELS: dict[ProfileEventKind, str] = {
    "startup": "App startup",
    "page_load": "Page load",
    "session_init": "Session init",
    "output": "Output render",
    "effect": "Reactive effect",
    "download": "Download",
    "rpc": "RPC handler",
    "extended_task": "Extended task",
}

DEFAULT_MAX_EVENTS = 500
DEFAULT_MAX_SOURCE_FILES = 8
DEFAULT_MAX_SOURCE_LINES = 2000

_shiny_pkg_prefix: str | None = None


def shiny_package_prefix() -> str:
    global _shiny_pkg_prefix
    if _shiny_pkg_prefix is None:
        _shiny_pkg_prefix = str(Path(__file__).resolve().parent.parent)
    return _shiny_pkg_prefix


def _path_under_prefix(file_path: str, prefix: str) -> bool:
    if not file_path or not prefix:
        return False
    norm_path = os.path.normcase(os.path.abspath(file_path))
    norm_prefix = os.path.normcase(os.path.abspath(prefix))
    if norm_path == norm_prefix:
        return True
    sep = os.sep
    if not norm_prefix.endswith(sep):
        norm_prefix += sep
    return norm_path.startswith(norm_prefix)


def _is_app_frame(frame: Frame, shiny_prefix: str) -> bool:
    if frame.is_synthetic:
        return False
    file_path = frame.file_path
    if not file_path:
        return False
    if not frame.is_application_code:
        return False
    if not file_path.startswith("<") and _path_under_prefix(file_path, shiny_prefix):
        return False
    return True


def format_duration(seconds: float) -> str:
    if seconds < 0.001:
        return f"{seconds * 1_000_000:.0f} \u00b5s"
    if seconds < 1.0:
        return f"{seconds * 1_000:.1f} ms"
    return f"{seconds:.2f} s"


def format_bytes(num_bytes: int, *, signed: bool = False) -> str:
    sign = ""
    if signed:
        if num_bytes > 0:
            sign = "+"
        elif num_bytes < 0:
            sign = "-"
    elif num_bytes < 0:
        sign = "-"
    val = float(abs(num_bytes))
    if val < 1024:
        return f"{sign}{int(val)} B"
    if val < 1024 * 1024:
        return f"{sign}{val / 1024:.1f} KB"
    if val < 1024 * 1024 * 1024:
        return f"{sign}{val / (1024 * 1024):.1f} MB"
    return f"{sign}{val / (1024 * 1024 * 1024):.2f} GB"


@dataclass(frozen=True)
class MemoryAllocation:
    file_path: str
    file_path_short: str
    line_no: int
    size_diff: int
    count_diff: int
    is_app_code: bool
    code: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "file_path_short": self.file_path_short,
            "line_no": self.line_no,
            "size_diff": self.size_diff,
            "size_diff_fmt": format_bytes(self.size_diff, signed=True),
            "count_diff": self.count_diff,
            "is_app_code": self.is_app_code,
            "code": self.code,
        }


@dataclass(frozen=True)
class ProfileEvent:
    id: int
    kind: ProfileEventKind
    label: str
    started_at: float
    duration: float
    cpu_time: float
    sample_count: int
    session: Session
    trigger: str | None = None
    gc_time: float = 0.0
    gc_count: int = 0
    memory_tracked: bool = False
    mem_delta: int = 0
    mem_peak: int = 0
    rss_bytes: int = 0
    mem_allocations: tuple[MemoryAllocation, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "kind_label": KIND_LABELS[self.kind],
            "label": self.label,
            "trigger": self.trigger,
            "started_at": self.started_at,
            "duration": self.duration,
            "duration_fmt": format_duration(self.duration),
            "cpu_time": self.cpu_time,
            "cpu_time_fmt": format_duration(self.cpu_time),
            "sample_count": self.sample_count,
            "gc_time": self.gc_time,
            "gc_time_fmt": (
                format_duration(self.gc_time) if self.gc_time > 0 else "0 ms"
            ),
            "gc_count": self.gc_count,
            "memory_tracked": self.memory_tracked,
            "mem_delta": self.mem_delta,
            "mem_delta_fmt": format_bytes(self.mem_delta, signed=True),
            "mem_peak": self.mem_peak,
            "mem_peak_fmt": format_bytes(self.mem_peak),
            "rss_bytes": self.rss_bytes,
            "rss_bytes_fmt": format_bytes(self.rss_bytes),
        }


@dataclass(frozen=True)
class SourceLineTiming:
    line_no: int
    code: str
    total_time: float
    self_time: float
    await_time: float
    percent: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_no": self.line_no,
            "code": self.code,
            "total_time": self.total_time,
            "total_time_fmt": (
                format_duration(self.total_time) if self.total_time > 0 else ""
            ),
            "self_time": self.self_time,
            "self_time_fmt": (
                format_duration(self.self_time) if self.self_time > 0 else ""
            ),
            "await_time": self.await_time,
            "await_time_fmt": (
                format_duration(self.await_time) if self.await_time > 0 else ""
            ),
            "percent": round(self.percent, 1),
        }


@dataclass(frozen=True)
class SourceFileProfile:
    file_path: str
    file_path_short: str
    total_time: float
    max_line_time: float
    truncated: bool
    lines: list[SourceLineTiming]

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "file_path_short": self.file_path_short,
            "total_time": self.total_time,
            "total_time_fmt": format_duration(self.total_time),
            "max_line_time": self.max_line_time,
            "truncated": self.truncated,
            "lines": [line.to_dict() for line in self.lines],
        }


@dataclass(frozen=True)
class HotspotEntry:
    function: str
    file_path: str
    file_path_short: str
    line_no: int
    total_time: float
    self_time: float
    await_time: float
    percent: float
    is_app_code: bool
    category: Literal["cpu", "await", "mixed"]
    hint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "function": self.function,
            "file_path": self.file_path,
            "file_path_short": self.file_path_short,
            "line_no": self.line_no,
            "total_time": self.total_time,
            "total_time_fmt": format_duration(self.total_time),
            "self_time": self.self_time,
            "self_time_fmt": format_duration(self.self_time),
            "await_time": self.await_time,
            "await_time_fmt": format_duration(self.await_time),
            "percent": round(self.percent, 1),
            "is_app_code": self.is_app_code,
            "category": self.category,
            "hint": self.hint,
        }


@dataclass(frozen=True)
class KindBreakdown:
    kind: ProfileEventKind
    label: str
    count: int
    total_duration: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": self.label,
            "count": self.count,
            "total_duration": self.total_duration,
            "total_duration_fmt": format_duration(self.total_duration),
        }


@dataclass(frozen=True)
class ProfileSummary:
    event_count: int
    total_duration: float
    total_cpu_time: float
    total_samples: int
    app_time: float
    await_time: float
    library_time: float
    slowest_event: ProfileEvent | None
    by_kind: list[KindBreakdown]
    hotspots: list[HotspotEntry]
    takeaway: str
    total_gc_time: float = 0.0
    total_gc_count: int = 0
    memory_tracked: bool = False
    total_mem_delta: int = 0
    peak_mem_bytes: int = 0
    peak_rss_bytes: int = 0
    memory_allocations: tuple[MemoryAllocation, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        tracked = self.app_time + self.await_time + self.library_time
        if tracked > 0:
            app_pct = round((self.app_time / tracked) * 100.0, 1)
            await_pct = round((self.await_time / tracked) * 100.0, 1)
            lib_pct = round(max(0.0, 100.0 - app_pct - await_pct), 1)
        else:
            app_pct = 0.0
            await_pct = 0.0
            lib_pct = 0.0

        return {
            "event_count": self.event_count,
            "total_duration": self.total_duration,
            "total_duration_fmt": format_duration(self.total_duration),
            "avg_duration_fmt": (
                format_duration(self.total_duration / self.event_count)
                if self.event_count > 0
                else "0 ms"
            ),
            "total_cpu_time": self.total_cpu_time,
            "total_cpu_time_fmt": format_duration(self.total_cpu_time),
            "total_samples": self.total_samples,
            "total_gc_time": self.total_gc_time,
            "total_gc_time_fmt": (
                format_duration(self.total_gc_time)
                if self.total_gc_time > 0
                else "0 ms"
            ),
            "total_gc_count": self.total_gc_count,
            "memory_tracked": self.memory_tracked,
            "total_mem_delta": self.total_mem_delta,
            "total_mem_delta_fmt": format_bytes(self.total_mem_delta, signed=True),
            "peak_mem_bytes": self.peak_mem_bytes,
            "peak_mem_bytes_fmt": format_bytes(self.peak_mem_bytes),
            "peak_rss_bytes": self.peak_rss_bytes,
            "peak_rss_bytes_fmt": format_bytes(self.peak_rss_bytes),
            "memory_allocations": [a.to_dict() for a in self.memory_allocations],
            "app_time": self.app_time,
            "app_time_fmt": format_duration(self.app_time),
            "app_pct": app_pct,
            "await_time": self.await_time,
            "await_time_fmt": format_duration(self.await_time),
            "await_pct": await_pct,
            "library_time": self.library_time,
            "library_time_fmt": format_duration(self.library_time),
            "library_pct": lib_pct,
            "slowest_event": (
                self.slowest_event.to_dict() if self.slowest_event is not None else None
            ),
            "by_kind": [item.to_dict() for item in self.by_kind],
            "hotspots": [h.to_dict() for h in self.hotspots],
            "takeaway": self.takeaway,
        }


def _classify_hotspot(
    total_time: float, self_time: float, await_time: float, is_app: bool
) -> tuple[Literal["cpu", "await", "mixed"], str]:
    if total_time <= 0:
        return ("cpu", "Negligible time recorded.")
    await_ratio = await_time / total_time
    self_ratio = self_time / total_time
    if await_ratio >= 0.5:
        return (
            "await",
            "Mostly waiting on async I/O (network, DB, or sleep). "
            "Cache repeated fetches or run independent awaits with asyncio.gather().",
        )
    if self_ratio >= 0.5:
        if is_app:
            return (
                "cpu",
                "Heavy Python work inside this function. Vectorize loops, cache with "
                "@reactive.calc, or offload long work with @reactive.extended_task.",
            )
        return (
            "cpu",
            "Heavy computation in a library call. Check the caller in the flamegraph "
            "to see if inputs can be smaller or cached with @reactive.calc.",
        )
    if await_ratio >= 0.2:
        return (
            "mixed",
            "Mix of computation and async wait. Expand this frame in the flamegraph "
            "below to see which inner call dominates.",
        )
    return (
        "cpu",
        "Time is spent inside functions or libraries it calls. Expand this frame "
        "in the flamegraph below to pinpoint the slowest child call.",
    )


def _build_takeaway(
    *,
    event_count: int,
    total_duration: float,
    app_time: float,
    await_time: float,
    library_time: float,
    slowest_event: ProfileEvent | None,
    hotspots: list[HotspotEntry],
    total_gc_time: float = 0.0,
    total_gc_count: int = 0,
) -> str:
    if event_count == 0:
        return (
            "No app activity captured yet. Open your app, change inputs or trigger "
            "outputs, then click Refresh to inspect where time is spent."
        )

    tracked = app_time + await_time + library_time
    if tracked <= 0:
        return (
            f"Recorded {event_count} fast event(s) totaling "
            f"{format_duration(total_duration)} (each finished faster than one "
            "sampling tick, so your app is already very responsive)."
        )

    top_part = ""
    if hotspots:
        top = hotspots[0]
        top_part = (
            f" Top hotspot: {top.function} ({top.file_path_short}:{top.line_no}) "
            f"at {format_duration(top.total_time)} ({top.percent:.0f}%)."
        )

    slowest_part = ""
    if slowest_event is not None:
        slowest_part = (
            f" Slowest event: {slowest_event.label} "
            f"({format_duration(slowest_event.duration)})."
        )

    await_share = await_time / tracked
    app_share = app_time / tracked
    if await_share >= 0.5:
        lead = (
            f"Most active time ({await_share * 100:.0f}%) is spent waiting on async "
            "I/O or sleeps rather than CPU."
        )
    elif app_share >= 0.4:
        lead = (
            f"A large share ({app_share * 100:.0f}%) of active time is executing your "
            "Python code directly."
        )
    else:
        lead = (
            f"Most active time ({(library_time / tracked) * 100:.0f}%) runs inside "
            "called libraries (e.g., data processing, plotting, or rendering)."
        )

    gc_part = ""
    if (
        total_gc_count > 0
        and total_duration > 0
        and (total_gc_time / total_duration) >= 0.1
    ):
        gc_part = (
            f" Garbage collection took {format_duration(total_gc_time)} "
            f"({(total_gc_time / total_duration) * 100:.0f}% across {total_gc_count} run(s))."
        )

    return f"{lead}{slowest_part}{top_part}{gc_part}"


@dataclass
class _HotspotAccumulator:
    function: str
    file_path: str
    file_path_short: str
    line_no: int
    is_app_code: bool
    total_time: float = 0.0
    self_time: float = 0.0
    await_time: float = 0.0


def _hotspot_sort_key(item: _HotspotAccumulator) -> tuple[float, float]:
    return (item.total_time, item.self_time)


def _event_duration_key(event: ProfileEvent) -> float:
    return event.duration


def _mem_alloc_sort_key(item: MemoryAllocation) -> int:
    return abs(item.size_diff)


def _merge_memory_allocations(
    events: list[ProfileEvent], *, max_items: int = 12
) -> tuple[MemoryAllocation, ...]:
    merged_size: dict[tuple[str, int], int] = {}
    merged_count: dict[tuple[str, int], int] = {}
    meta: dict[tuple[str, int], MemoryAllocation] = {}

    for ev in events:
        for alloc in ev.mem_allocations:
            key = (alloc.file_path, alloc.line_no)
            merged_size[key] = merged_size.get(key, 0) + alloc.size_diff
            merged_count[key] = merged_count.get(key, 0) + alloc.count_diff
            if key not in meta:
                meta[key] = alloc

    combined: list[MemoryAllocation] = []
    for key, base in meta.items():
        size_diff = merged_size[key]
        if size_diff == 0:
            continue
        combined.append(
            MemoryAllocation(
                file_path=base.file_path,
                file_path_short=base.file_path_short,
                line_no=base.line_no,
                size_diff=size_diff,
                count_diff=merged_count[key],
                is_app_code=base.is_app_code,
                code=base.code,
            )
        )

    app_only = [a for a in combined if a.is_app_code]
    pool = app_only if app_only else combined
    pool.sort(key=_mem_alloc_sort_key, reverse=True)
    return tuple(pool[:max_items])


def _source_file_sort_key(item: tuple[str, float]) -> float:
    return item[1]


def _is_user_source_path(
    file_path: str,
    sys_prefixes: list[str],
    shiny_prefix: str,
    cache: dict[str, bool],
) -> bool:
    cached = cache.get(file_path)
    if cached is not None:
        return cached
    if not file_path or file_path.startswith("<"):
        cache[file_path] = False
        return False
    if _path_under_prefix(file_path, shiny_prefix):
        cache[file_path] = False
        return False
    for prefix in sys_prefixes:
        if _path_under_prefix(file_path, prefix):
            cache[file_path] = False
            return False
    ok = os.path.isfile(file_path)
    cache[file_path] = ok
    return ok


def extract_source_profiles(
    session: Session | None,
    *,
    max_files: int = DEFAULT_MAX_SOURCE_FILES,
    max_lines: int = DEFAULT_MAX_SOURCE_LINES,
) -> list[SourceFileProfile]:
    if session is None or not session.frame_records:
        return []

    from pyinstrument.frame import (
        AWAIT_FRAME_IDENTIFIER,
        OUT_OF_CONTEXT_FRAME_IDENTIFIER,
        SELF_TIME_FRAME_IDENTIFIER,
    )
    from pyinstrument.frame_info import (
        ATTRIBUTE_MARKER_LINE_NUMBER,
        IDENTIFIER_SEP,
        parse_frame_info,
    )

    synthetic_ids = frozenset(
        {
            AWAIT_FRAME_IDENTIFIER,
            SELF_TIME_FRAME_IDENTIFIER,
            OUT_OF_CONTEXT_FRAME_IDENTIFIER,
        }
    )

    shiny_prefix = shiny_package_prefix()
    sys_prefixes = list(session.sys_prefixes)
    path_ok_cache: dict[str, bool] = {}

    file_totals: dict[str, float] = {}
    line_totals: dict[str, dict[int, float]] = {}
    line_self: dict[str, dict[int, float]] = {}
    line_await: dict[str, dict[int, float]] = {}
    total_session_time = 0.0

    for call_stack, sample_time in session.frame_records:
        if sample_time <= 0 or not call_stack:
            continue
        total_session_time += sample_time

        seen_files: set[str] = set()
        seen_lines: set[tuple[str, int]] = set()
        leaf_is_await = False
        deepest_app_line: tuple[str, int] | None = None
        last_real_is_app = False

        for frame_str in call_stack:
            identifier, attrs = parse_frame_info(frame_str)
            if identifier in synthetic_ids:
                if identifier == AWAIT_FRAME_IDENTIFIER:
                    leaf_is_await = True
                continue

            parts = identifier.split(IDENTIFIER_SEP, 2)
            if len(parts) != 3:
                last_real_is_app = False
                continue

            _, file_path, def_line_str = parts
            if not _is_user_source_path(
                file_path, sys_prefixes, shiny_prefix, path_ok_cache
            ):
                last_real_is_app = False
                continue

            exec_line = 0
            for attr in attrs:
                if attr.startswith(ATTRIBUTE_MARKER_LINE_NUMBER):
                    try:
                        exec_line = int(attr[1:])
                    except ValueError:
                        exec_line = 0
                    break
            if exec_line <= 0:
                try:
                    exec_line = int(def_line_str)
                except ValueError:
                    exec_line = 0

            if exec_line <= 0:
                last_real_is_app = False
                continue

            last_real_is_app = True
            deepest_app_line = (file_path, exec_line)

            if file_path not in seen_files:
                seen_files.add(file_path)
                file_totals[file_path] = file_totals.get(file_path, 0.0) + sample_time

            key = (file_path, exec_line)
            if key not in seen_lines:
                seen_lines.add(key)
                per_file = line_totals.get(file_path)
                if per_file is None:
                    per_file = {exec_line: sample_time}
                    line_totals[file_path] = per_file
                else:
                    per_file[exec_line] = per_file.get(exec_line, 0.0) + sample_time

        if deepest_app_line is not None:
            fp, ln = deepest_app_line
            if leaf_is_await:
                await_map = line_await.get(fp)
                if await_map is None:
                    await_map = {ln: sample_time}
                    line_await[fp] = await_map
                else:
                    await_map[ln] = await_map.get(ln, 0.0) + sample_time
            elif last_real_is_app:
                self_map = line_self.get(fp)
                if self_map is None:
                    self_map = {ln: sample_time}
                    line_self[fp] = self_map
                else:
                    self_map[ln] = self_map.get(ln, 0.0) + sample_time

    if not file_totals or total_session_time <= 0:
        return []

    ranked_files = sorted(file_totals.items(), key=_source_file_sort_key, reverse=True)[
        :max_files
    ]

    profiles: list[SourceFileProfile] = []
    for file_path, file_total in ranked_files:
        try:
            raw_lines = (
                Path(file_path)
                .read_text(encoding="utf-8", errors="replace")
                .splitlines()
            )
        except OSError:
            continue

        truncated = len(raw_lines) > max_lines
        visible_lines = raw_lines[:max_lines]
        totals_map = line_totals.get(file_path, {})
        self_map = line_self.get(file_path, {})
        await_map = line_await.get(file_path, {})

        max_line_time = max(totals_map.values(), default=0.0)
        line_entries: list[SourceLineTiming] = []
        for idx, code in enumerate(visible_lines, start=1):
            t_total = totals_map.get(idx, 0.0)
            t_self = self_map.get(idx, 0.0)
            t_await = await_map.get(idx, 0.0)
            pct = (
                min(100.0, (t_total / total_session_time) * 100.0)
                if t_total > 0
                else 0.0
            )
            line_entries.append(
                SourceLineTiming(
                    line_no=idx,
                    code=code,
                    total_time=t_total,
                    self_time=t_self,
                    await_time=t_await,
                    percent=pct,
                )
            )

        short_path = session.shorten_path(file_path)
        profiles.append(
            SourceFileProfile(
                file_path=file_path,
                file_path_short=short_path,
                total_time=file_total,
                max_line_time=max_line_time,
                truncated=truncated,
                lines=line_entries,
            )
        )

    return profiles


def analyze_session_frames(
    session: Session | None,
    *,
    max_hotspots: int = 12,
) -> tuple[float, float, float, list[HotspotEntry]]:
    if session is None:
        return (0.0, 0.0, 0.0, [])

    root = session.root_frame()
    if root is None or root.time <= 0:
        return (0.0, 0.0, 0.0, [])

    shiny_prefix = shiny_package_prefix()
    app_time = 0.0
    await_time = 0.0
    library_time = 0.0

    accumulators: dict[tuple[str, str, int], _HotspotAccumulator] = {}
    active_ancestors: dict[tuple[str, str, int], int] = {}

    stack: list[tuple[Frame, bool]] = [(root, False)]
    while stack:
        frame, exiting = stack.pop()
        if frame.is_synthetic:
            continue

        key = (frame.function, frame.file_path or "", frame.line_no or 0)
        if exiting:
            count = active_ancestors.get(key, 0)
            if count <= 1:
                active_ancestors.pop(key, None)
            else:
                active_ancestors[key] = count - 1
            continue

        stack.append((frame, True))
        is_app = _is_app_frame(frame, shiny_prefix)

        direct_self = 0.0
        direct_await = 0.0
        children_total = 0.0
        real_children: list[Frame] = []

        for child in frame.children:
            children_total += child.time
            if child.is_synthetic:
                if child.function == "[self]":
                    direct_self += child.time
                else:
                    direct_await += child.time
            else:
                real_children.append(child)

        unaccounted = max(0.0, frame.time - children_total)
        direct_self += unaccounted

        await_time += direct_await
        if is_app:
            app_time += direct_self
        else:
            library_time += direct_self

        acc = accumulators.get(key)
        if acc is None:
            acc = _HotspotAccumulator(
                function=frame.function,
                file_path=frame.file_path or "",
                file_path_short=frame.file_path_short or frame.file_path or "<unknown>",
                line_no=frame.line_no or 0,
                is_app_code=is_app,
            )
            accumulators[key] = acc

        prev_depth = active_ancestors.get(key, 0)
        if prev_depth == 0:
            acc.total_time += frame.time
            acc.await_time += frame.await_time()
        acc.self_time += direct_self
        active_ancestors[key] = prev_depth + 1

        for child in reversed(real_children):
            stack.append((child, False))

    total_root_time = root.time
    app_candidates = [a for a in accumulators.values() if a.is_app_code]
    pool = app_candidates if app_candidates else list(accumulators.values())
    pool.sort(key=_hotspot_sort_key, reverse=True)

    hotspots: list[HotspotEntry] = []
    for item in pool[:max_hotspots]:
        if item.total_time <= 0:
            continue
        pct = min(100.0, (item.total_time / total_root_time) * 100.0)
        category, hint = _classify_hotspot(
            item.total_time, item.self_time, item.await_time, item.is_app_code
        )
        hotspots.append(
            HotspotEntry(
                function=item.function,
                file_path=item.file_path,
                file_path_short=item.file_path_short,
                line_no=item.line_no,
                total_time=item.total_time,
                self_time=item.self_time,
                await_time=item.await_time,
                percent=pct,
                is_app_code=item.is_app_code,
                category=category,
                hint=hint,
            )
        )

    return (app_time, await_time, library_time, hotspots)


class ProfileStore:
    def __init__(self, *, max_events: int = DEFAULT_MAX_EVENTS) -> None:
        self._max_events = max_events
        self._lock = threading.Lock()
        self._events: deque[ProfileEvent] = deque()
        self._events_by_id: dict[int, ProfileEvent] = {}
        self._next_id = 1
        self._paused = False
        self._combined_cache: Session | None = None
        self._combined_dirty = True
        self._summary_cache: ProfileSummary | None = None
        self._summary_dirty = True
        self._sources_cache: list[SourceFileProfile] | None = None
        self._sources_dirty = True
        self.app_name: str = ""

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def pause(self) -> None:
        with self._lock:
            self._paused = True

    def resume(self) -> None:
        with self._lock:
            self._paused = False

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._events_by_id.clear()
            self._combined_cache = None
            self._combined_dirty = True
            self._summary_cache = None
            self._summary_dirty = True
            self._sources_cache = None
            self._sources_dirty = True

    def record(
        self,
        kind: ProfileEventKind,
        label: str,
        session: Session,
        *,
        trigger: str | None = None,
        gc_time: float = 0.0,
        gc_count: int = 0,
        memory_tracked: bool = False,
        mem_delta: int = 0,
        mem_peak: int = 0,
        rss_bytes: int = 0,
        mem_allocations: tuple[MemoryAllocation, ...] = (),
    ) -> ProfileEvent | None:
        prefix = shiny_package_prefix()
        if prefix not in session.sys_prefixes:
            session.sys_prefixes.append(prefix)

        with self._lock:
            if self._paused:
                return None

            event = ProfileEvent(
                id=self._next_id,
                kind=kind,
                label=label,
                started_at=session.start_time or time.time(),
                duration=session.duration,
                cpu_time=session.cpu_time,
                sample_count=session.sample_count,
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
            self._next_id += 1
            self._events.append(event)
            self._events_by_id[event.id] = event

            while len(self._events) > self._max_events:
                evicted = self._events.popleft()
                self._events_by_id.pop(evicted.id, None)

            self._combined_dirty = True
            self._summary_dirty = True
            self._sources_dirty = True
            return event

    def events(self) -> list[ProfileEvent]:
        with self._lock:
            return list(self._events)

    def get_event(self, event_id: int) -> ProfileEvent | None:
        with self._lock:
            return self._events_by_id.get(event_id)

    def combined_session(self) -> Session | None:
        with self._lock:
            if not self._combined_dirty:
                return self._combined_cache
            sessions = [ev.session for ev in self._events if ev.sample_count > 0]
            if not sessions and self._events:
                sessions = [self._events[-1].session]

        if not sessions:
            combined: Session | None = None
        elif len(sessions) == 1:
            combined = sessions[0]
        else:
            from pyinstrument.session import Session as PyiSession

            combined = sessions[0]
            for s in sessions[1:]:
                combined = PyiSession.combine(combined, s)

        with self._lock:
            self._combined_cache = combined
            self._combined_dirty = False
            return combined

    def source_profiles(
        self, *, event_id: int | None = None
    ) -> list[SourceFileProfile]:
        if event_id is not None:
            event = self.get_event(event_id)
            if event is None:
                return []
            return extract_source_profiles(event.session)

        with self._lock:
            if not self._sources_dirty and self._sources_cache is not None:
                return self._sources_cache

        combined = self.combined_session()
        profiles = extract_source_profiles(combined)
        with self._lock:
            self._sources_cache = profiles
            self._sources_dirty = False
            return profiles

    def summarize(self, *, event_id: int | None = None) -> ProfileSummary:
        if event_id is not None:
            event = self.get_event(event_id)
            if event is None:
                return ProfileSummary(
                    event_count=0,
                    total_duration=0.0,
                    total_cpu_time=0.0,
                    total_samples=0,
                    app_time=0.0,
                    await_time=0.0,
                    library_time=0.0,
                    slowest_event=None,
                    by_kind=[],
                    hotspots=[],
                    takeaway="Selected event not found.",
                )
            app_time, await_time, library_time, hotspots = analyze_session_frames(
                event.session
            )
            by_kind = [
                KindBreakdown(
                    kind=event.kind,
                    label=KIND_LABELS[event.kind],
                    count=1,
                    total_duration=event.duration,
                )
            ]
            takeaway = _build_takeaway(
                event_count=1,
                total_duration=event.duration,
                app_time=app_time,
                await_time=await_time,
                library_time=library_time,
                slowest_event=event,
                hotspots=hotspots,
                total_gc_time=event.gc_time,
                total_gc_count=event.gc_count,
            )
            return ProfileSummary(
                event_count=1,
                total_duration=event.duration,
                total_cpu_time=event.cpu_time,
                total_samples=event.sample_count,
                app_time=app_time,
                await_time=await_time,
                library_time=library_time,
                slowest_event=event,
                by_kind=by_kind,
                hotspots=hotspots,
                takeaway=takeaway,
                total_gc_time=event.gc_time,
                total_gc_count=event.gc_count,
                memory_tracked=event.memory_tracked,
                total_mem_delta=event.mem_delta,
                peak_mem_bytes=event.mem_peak,
                peak_rss_bytes=event.rss_bytes,
                memory_allocations=event.mem_allocations,
            )

        with self._lock:
            if not self._summary_dirty and self._summary_cache is not None:
                return self._summary_cache
            events = list(self._events)

        combined = self.combined_session()
        app_time, await_time, library_time, hotspots = analyze_session_frames(combined)

        total_duration = 0.0
        total_cpu_time = 0.0
        total_samples = 0
        total_gc_time = 0.0
        total_gc_count = 0
        memory_tracked = False
        total_mem_delta = 0
        peak_mem_bytes = 0
        peak_rss_bytes = 0
        slowest_event: ProfileEvent | None = None
        kind_counts: dict[ProfileEventKind, int] = {}
        kind_durations: dict[ProfileEventKind, float] = {}

        for ev in events:
            total_duration += ev.duration
            total_cpu_time += ev.cpu_time
            total_samples += ev.sample_count
            total_gc_time += ev.gc_time
            total_gc_count += ev.gc_count
            if ev.memory_tracked:
                memory_tracked = True
                total_mem_delta += ev.mem_delta
                if ev.mem_peak > peak_mem_bytes:
                    peak_mem_bytes = ev.mem_peak
                if ev.rss_bytes > peak_rss_bytes:
                    peak_rss_bytes = ev.rss_bytes
            if slowest_event is None or ev.duration > slowest_event.duration:
                slowest_event = ev
            kind_counts[ev.kind] = kind_counts.get(ev.kind, 0) + 1
            kind_durations[ev.kind] = kind_durations.get(ev.kind, 0.0) + ev.duration

        by_kind = [
            KindBreakdown(
                kind=kind,
                label=KIND_LABELS[kind],
                count=kind_counts[kind],
                total_duration=kind_durations[kind],
            )
            for kind in sorted(
                kind_counts.keys(), key=kind_durations.__getitem__, reverse=True
            )
        ]

        memory_allocations: tuple[MemoryAllocation, ...] = (
            _merge_memory_allocations(events) if memory_tracked else ()
        )

        takeaway = _build_takeaway(
            event_count=len(events),
            total_duration=total_duration,
            app_time=app_time,
            await_time=await_time,
            library_time=library_time,
            slowest_event=slowest_event,
            hotspots=hotspots,
            total_gc_time=total_gc_time,
            total_gc_count=total_gc_count,
        )

        summary = ProfileSummary(
            event_count=len(events),
            total_duration=total_duration,
            total_cpu_time=total_cpu_time,
            total_samples=total_samples,
            app_time=app_time,
            await_time=await_time,
            library_time=library_time,
            slowest_event=slowest_event,
            by_kind=by_kind,
            hotspots=hotspots,
            takeaway=takeaway,
            total_gc_time=total_gc_time,
            total_gc_count=total_gc_count,
            memory_tracked=memory_tracked,
            total_mem_delta=total_mem_delta,
            peak_mem_bytes=peak_mem_bytes,
            peak_rss_bytes=peak_rss_bytes,
            memory_allocations=memory_allocations,
        )

        with self._lock:
            self._summary_cache = summary
            self._summary_dirty = False
            return summary

    def format_terminal_summary(self, *, report_path: Path | None = None) -> str:
        summary = self.summarize()
        events = self.events()
        lines: list[str] = [
            "",
            "Shiny Profile Summary (pyinstrument)",
            "-" * 52,
            f"  Events recorded : {summary.event_count}",
            f"  Active time     : {format_duration(summary.total_duration)} "
            f"(CPU: {format_duration(summary.total_cpu_time)})",
        ]

        if summary.total_gc_count > 0:
            lines.append(
                f"  GC pauses       : {format_duration(summary.total_gc_time)} "
                f"({summary.total_gc_count} collection(s))"
            )

        if summary.memory_tracked:
            rss_part = (
                f" · Peak RSS: {format_bytes(summary.peak_rss_bytes)}"
                if summary.peak_rss_bytes > 0
                else ""
            )
            lines.append(
                f"  Memory          : "
                f"Delta {format_bytes(summary.total_mem_delta, signed=True)} · "
                f"Peak traced {format_bytes(summary.peak_mem_bytes)}{rss_part}"
            )

        tracked = summary.app_time + summary.await_time + summary.library_time
        if tracked > 0:
            lines.append(
                f"  Breakdown       : "
                f"App {(summary.app_time / tracked) * 100:.0f}% · "
                f"Libraries {(summary.library_time / tracked) * 100:.0f}% · "
                f"Async wait {(summary.await_time / tracked) * 100:.0f}%"
            )

        if events:
            top_events = sorted(events, key=_event_duration_key, reverse=True)[:5]
            lines.append("")
            lines.append("  Slowest events:")
            for ev in top_events:
                trig = f" ({ev.trigger})" if ev.trigger else ""
                lines.append(f"    {format_duration(ev.duration):>9}  {ev.label}{trig}")

        if summary.hotspots:
            lines.append("")
            lines.append("  Top hotspots:")
            for h in summary.hotspots[:5]:
                loc = (
                    f"{h.file_path_short}:{h.line_no}"
                    if h.line_no
                    else h.file_path_short
                )
                lines.append(
                    f"    {format_duration(h.total_time):>9} ({h.percent:4.1f}%)  "
                    f"{h.function}  [{loc}]"
                )

        if summary.memory_tracked and summary.memory_allocations:
            lines.append("")
            lines.append("  Top memory allocations:")
            for alloc in summary.memory_allocations[:5]:
                loc = (
                    f"{alloc.file_path_short}:{alloc.line_no}"
                    if alloc.line_no
                    else alloc.file_path_short
                )
                lines.append(
                    f"    {format_bytes(alloc.size_diff, signed=True):>10}  [{loc}]"
                )

        lines.append("")
        lines.append(f"  {summary.takeaway}")

        if report_path is not None:
            lines.append("")
            lines.append(f"  Interactive flamegraph saved to: {report_path}")

        lines.append("")
        return "\n".join(lines)
