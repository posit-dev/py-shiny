from __future__ import annotations

import html
import json
import time
from typing import TYPE_CHECKING, Any, Literal, cast

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import BaseRoute, Route

from .._autoreload import ResponseMangler
from ._store import KIND_LABELS, ProfileEvent, ProfileStore, format_duration

if TYPE_CHECKING:
    import starlette.types
    from asgiref.typing import (
        ASGI3Application,
        ASGIReceiveCallable,
        ASGISendCallable,
        Scope,
    )
    from pyinstrument.session import Session

PROFILE_ROUTE_PREFIX = "/__profile"

ProfileViewMode = Literal["timeline", "call-stack"]


def _safe_json_for_script_tag(data: Any) -> str:
    return (
        json.dumps(data, separators=(",", ":"))
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _pyinstrument_head_shim(default_view: ProfileViewMode) -> str:
    view_json = json.dumps({"viewMode": default_view})
    return (
        "<script>"
        "(function(){"
        "function makeMemStorage(){"
        "var m=Object.create(null);"
        "return{"
        "getItem:function(k){return Object.prototype.hasOwnProperty.call(m,k)?m[k]:null;},"
        "setItem:function(k,v){m[k]=String(v);},"
        "removeItem:function(k){delete m[k];},"
        "clear:function(){m=Object.create(null);},"
        "key:function(i){return Object.keys(m)[i]||null;},"
        "get length(){return Object.keys(m).length;}"
        "};"
        "}"
        "['localStorage','sessionStorage'].forEach(function(name){"
        "try{var s=window[name];s.setItem('__p','1');s.removeItem('__p');}"
        "catch(_e){"
        "try{Object.defineProperty(window,name,{value:makeMemStorage(),configurable:true});}catch(_e2){}"
        "}"
        "});"
        f"try{{window.localStorage.setItem('pyinstrument:viewOptions',{json.dumps(view_json)});}}catch(_e3){{}}"
        "})();"
        "</script>"
    )


def render_pyinstrument_html(
    session: Session,
    *,
    default_view: ProfileViewMode = "timeline",
) -> str:
    from pyinstrument.renderers import HTMLRenderer

    raw = HTMLRenderer().render(session)
    shim = _pyinstrument_head_shim(default_view)
    marker = "<head>"
    if marker in raw:
        return raw.replace(marker, marker + shim, 1)
    return shim + raw


def render_empty_frame_html(message: str) -> str:
    escaped = html.escape(message)
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='color-scheme' content='light dark'>"
        "<style>"
        ":root{color-scheme:light dark;}"
        "body{margin:0;min-block-size:100vh;display:grid;place-items:center;"
        "font-family:system-ui,-apple-system,sans-serif;"
        "background:#303538;color:#d6dce0;padding:24px;text-align:center;}"
        "p{max-inline-size:48ch;line-height:1.5;margin:0;font-size:14px;}"
        "</style></head><body><p>"
        f"{escaped}"
        "</p></body></html>"
    )


def render_speedscope_json(session: Session) -> str:
    from pyinstrument.renderers import SpeedscopeRenderer

    return SpeedscopeRenderer().render(session)


def _extract_pyinstrument_template(
    store: ProfileStore,
) -> tuple[str, str, dict[str, Any]] | None:
    combined = store.combined_session()
    if combined is None:
        return None

    from pyinstrument.renderers import HTMLRenderer
    from pyinstrument.renderers.html import JSONForHTMLRenderer

    json_renderer = JSONForHTMLRenderer()
    combined_json_str = json_renderer.render(combined)
    base_html = HTMLRenderer().render(combined)

    idx = base_html.find(combined_json_str)
    if idx == -1:
        return None

    before = base_html[:idx]
    after = base_html[idx + len(combined_json_str) :]

    sessions_json: dict[str, Any] = {"combined": json.loads(combined_json_str)}
    for ev in store.events():
        if ev.sample_count > 0:
            sessions_json[str(ev.id)] = json.loads(json_renderer.render(ev.session))
        else:
            sessions_json[str(ev.id)] = None

    return (before, after, sessions_json)


def _build_api_payload(
    store: ProfileStore,
    *,
    event_id: int | None = None,
) -> dict[str, Any]:
    summary = store.summarize(event_id=event_id)
    events = [ev.to_dict() for ev in store.events()]
    combined_duration = sum(ev["duration"] for ev in events)
    sources = [sf.to_dict() for sf in store.source_profiles(event_id=event_id)]
    return {
        "app_name": store.app_name or "Shiny App",
        "paused": store.is_paused,
        "selected": "combined" if event_id is None else str(event_id),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "combined_duration_fmt": format_duration(combined_duration),
        "summary": summary.to_dict(),
        "source_files": sources,
        "events": events,
    }


def build_dashboard_html(
    store: ProfileStore,
    *,
    standalone: bool,
    app_name: str = "",
) -> str:
    display_name = app_name or store.app_name or "Shiny App"
    payload = _build_api_payload(store)
    payload["app_name"] = display_name
    payload["standalone"] = standalone

    embedded_data: dict[str, Any] = {"payload": payload}
    if standalone:
        per_event_summaries: dict[str, Any] = {"combined": payload["summary"]}
        per_event_sources: dict[str, Any] = {"combined": payload["source_files"]}
        for ev in store.events():
            per_event_summaries[str(ev.id)] = store.summarize(event_id=ev.id).to_dict()
            per_event_sources[str(ev.id)] = [
                sf.to_dict() for sf in store.source_profiles(event_id=ev.id)
            ]
        embedded_data["summaries"] = per_event_summaries
        embedded_data["sources"] = per_event_sources

        extracted = _extract_pyinstrument_template(store)
        if extracted is not None:
            before, after, sessions_json = extracted
            embedded_data["pyi_template_before"] = before
            embedded_data["pyi_template_after"] = after
            embedded_data["pyi_sessions"] = sessions_json
        else:
            combined = store.combined_session()
            embedded_data["pyi_fallback_html"] = (
                render_pyinstrument_html(combined, default_view="timeline")
                if combined is not None
                else render_empty_frame_html(
                    "No profile samples were captured during this run."
                )
            )

    data_script = _safe_json_for_script_tag(embedded_data)
    escaped_title = html.escape(f"Shiny Profiler — {display_name}")
    escaped_name = html.escape(display_name)
    kind_labels_json = _safe_json_for_script_tag(KIND_LABELS)

    live_controls = (
        ""
        if standalone
        else (
            '<button type="button" class="btn" id="btn-pause" aria-pressed="false">'
            "Pause</button>"
            '<button type="button" class="btn" id="btn-clear">Clear</button>'
            '<button type="button" class="btn" id="btn-refresh">Refresh</button>'
            '<label class="toggle-inline">'
            '<input type="checkbox" id="chk-auto" checked> Auto-refresh</label>'
            '<a class="btn btn-primary" id="btn-download" href="/__profile/download" download="shiny-profile.html">'
            "Download HTML</a>"
            '<a class="btn" id="btn-speedscope" href="/__profile/speedscope?id=combined" '
            'download="shiny-profile.speedscope.json">Speedscope JSON</a>'
        )
    )

    status_label = "Standalone Report" if standalone else "Recording"
    status_class = "pill pill-static" if standalone else "pill pill-live"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{escaped_title}</title>
<style>
:root {{
  color-scheme: light dark;
  --bg-light: #f6f8fa;
  --bg-dark: #11161c;
  --surface-light: #ffffff;
  --surface-dark: #19212a;
  --surface-alt-light: #eef2f6;
  --surface-alt-dark: #222c38;
  --border-light: #d5dde5;
  --border-dark: #2f3b49;
  --text-light: #17212b;
  --text-dark: #e6edf3;
  --muted-light: #526171;
  --muted-dark: #93a4b7;
  --accent-light: #0068c9;
  --accent-dark: #58a6ff;
  --accent-text-light: #ffffff;
  --accent-text-dark: #08131f;
  --good-light: #117a47;
  --good-dark: #3fb950;
  --warn-light: #9a5b00;
  --warn-dark: #d29922;
  --hot-light: #c9372c;
  --hot-dark: #f85149;

  --bg: var(--bg-light);
  --surface: var(--surface-light);
  --surface-alt: var(--surface-alt-light);
  --border: var(--border-light);
  --text: var(--text-light);
  --muted: var(--muted-light);
  --accent: var(--accent-light);
  --accent-text: var(--accent-text-light);
  --good: var(--good-light);
  --warn: var(--warn-light);
  --hot: var(--hot-light);

  --seg-app: #2563eb;
  --seg-lib: #7c3aed;
  --seg-await: #d97706;

  --k-startup: #6366f1;
  --k-page_load: #0284c7;
  --k-session_init: #0d9488;
  --k-output: #2563eb;
  --k-effect: #7c3aed;
  --k-download: #db2777;
  --k-rpc: #ea580c;
  --k-extended_task: #ca8a04;
}}

@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: var(--bg-dark);
    --surface: var(--surface-dark);
    --surface-alt: var(--surface-alt-dark);
    --border: var(--border-dark);
    --text: var(--text-dark);
    --muted: var(--muted-dark);
    --accent: var(--accent-dark);
    --accent-text: var(--accent-text-dark);
    --good: var(--good-dark);
    --warn: var(--warn-dark);
    --hot: var(--hot-dark);
  }}
}}

@supports (color: light-dark(white, black)) {{
  :root {{
    --bg: light-dark(var(--bg-light), var(--bg-dark));
    --surface: light-dark(var(--surface-light), var(--surface-dark));
    --surface-alt: light-dark(var(--surface-alt-light), var(--surface-alt-dark));
    --border: light-dark(var(--border-light), var(--border-dark));
    --text: light-dark(var(--text-light), var(--text-dark));
    --muted: light-dark(var(--muted-light), var(--muted-dark));
    --accent: light-dark(var(--accent-light), var(--accent-dark));
    --accent-text: light-dark(var(--accent-text-light), var(--accent-text-dark));
    --good: light-dark(var(--good-light), var(--good-dark));
    --warn: light-dark(var(--warn-light), var(--warn-dark));
    --hot: light-dark(var(--hot-light), var(--hot-dark));
  }}
}}

*, *::before, *::after {{ box-sizing: border-box; }}

body {{
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  font-size: 14px;
  line-height: 1.5;
}}

.page {{
  max-inline-size: 1480px;
  margin-inline: auto;
  padding: 20px 24px 40px;
  display: grid;
  gap: 18px;
}}

.header {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 18px;
}}

.brand {{
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}}

.brand h1 {{
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.01em;
}}

.app-tag {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--surface-alt);
  color: var(--muted);
}}

.pill {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid var(--border);
}}

.pill-live {{ color: var(--good); }}
.pill-live::before {{
  content: "";
  inline-size: 8px;
  block-size: 8px;
  border-radius: 50%;
  background: currentColor;
}}
.pill-paused {{ color: var(--warn); }}
.pill-static {{ color: var(--muted); }}

.controls {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}}

.btn {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  text-decoration: none;
}}

.btn:hover {{ background: var(--surface-alt); }}
.btn:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 2px; }}

.btn-primary {{
  background: var(--accent);
  color: var(--accent-text);
  border-color: var(--accent);
}}
.btn-primary:hover {{ opacity: 0.92; background: var(--accent); }}

.toggle-inline {{
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
  color: var(--muted);
  padding: 0 4px;
  user-select: none;
}}

.cards {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 12px;
}}

.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
}}

.card-label {{
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  margin-block-end: 4px;
}}

.card-value {{
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.02em;
}}

.card-sub {{
  margin-block-start: 4px;
  font-size: 12px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}

.panel {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
}}

.panel-head {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-block-end: 12px;
}}

.panel h2 {{
  margin: 0;
  font-size: 15px;
  font-weight: 700;
}}

.takeaway {{
  margin: 0 0 12px;
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--surface-alt);
  border-inline-start: 3px solid var(--accent);
  font-size: 13.5px;
}}

.stacked-bar {{
  display: flex;
  block-size: 14px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--surface-alt);
  margin-block-end: 10px;
}}

.stacked-bar > span {{
  block-size: 100%;
  min-inline-size: 0;
}}

.seg-app {{ background: var(--seg-app); }}
.seg-lib {{ background: var(--seg-lib); }}
.seg-await {{ background: var(--seg-await); }}

.legend {{
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 13px;
}}

.legend-item {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
}}

.swatch {{
  inline-size: 10px;
  block-size: 10px;
  border-radius: 3px;
  flex-shrink: 0;
}}

details.guide {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
}}

details.guide > summary {{
  list-style: none;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  font-weight: 600;
  cursor: pointer;
  user-select: none;
}}

details.guide > summary::-webkit-details-marker {{ display: none; }}

details.guide > summary::before {{
  content: "\\25B8";
  display: inline-block;
  font-size: 13px;
  color: var(--muted);
}}

details.guide[open] > summary::before {{
  transform: rotate(90deg);
}}

@media (prefers-reduced-motion: no-preference) {{
  details.guide > summary::before {{
    transition: transform 0.18s ease;
  }}
}}

.guide-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  gap: 12px;
  padding: 0 16px 16px;
}}

.guide-item {{
  padding: 12px;
  border-radius: 8px;
  background: var(--surface-alt);
}}

.guide-item strong {{
  display: block;
  margin-block-end: 4px;
  font-size: 13.5px;
}}

.guide-item p {{
  margin: 0;
  font-size: 12.5px;
  color: var(--muted);
}}

.guide-item code {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--surface);
  color: var(--text);
}}

.table-wrapper {{
  overflow: auto;
  max-inline-size: 100%;
  max-block-size: 360px;
  container-type: inline-size;
  border: 1px solid var(--border);
  border-radius: 8px;
}}

.table-wrapper:focus-visible {{
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}}

table {{
  inline-size: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 13px;
}}

thead {{
  position: sticky;
  inset-block-start: 0;
  z-index: 1;
  background: var(--surface-alt);
}}

th, td {{
  text-align: start;
  padding: 8px 10px;
  border-block-end: 1px solid var(--border);
  vertical-align: top;
}}

th {{
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  white-space: nowrap;
}}

tbody tr:last-child td, tbody tr:last-child th {{ border-block-end: 0; }}

.mono {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
}}

.num {{
  text-align: end;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}

.badge {{
  display: inline-block;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 999px;
  white-space: nowrap;
}}

.badge-cpu {{ background: color-mix(in srgb, var(--seg-app) 16%, transparent); color: var(--seg-app); }}
.badge-await {{ background: color-mix(in srgb, var(--seg-await) 18%, transparent); color: var(--seg-await); }}
.badge-mixed {{ background: color-mix(in srgb, var(--seg-lib) 18%, transparent); color: var(--seg-lib); }}
.badge-app {{ background: color-mix(in srgb, var(--good) 16%, transparent); color: var(--good); }}
.badge-lib {{ background: var(--surface-alt); color: var(--muted); }}

.hint-cell {{
  color: var(--muted);
  font-size: 12.5px;
  min-inline-size: 220px;
}}

.share-bar {{
  inline-size: 72px;
  block-size: 6px;
  background: var(--surface-alt);
  border-radius: 999px;
  overflow: hidden;
  margin-block-start: 4px;
}}
.share-bar > span {{
  display: block;
  block-size: 100%;
  background: var(--accent);
}}

.timeline-strip {{
  display: flex;
  gap: 2px;
  block-size: 26px;
  padding: 3px;
  border-radius: 8px;
  background: var(--surface-alt);
  margin-block-end: 14px;
  overflow: hidden;
}}

.timeline-seg {{
  border: 0;
  padding: 0;
  border-radius: 4px;
  cursor: pointer;
  min-inline-size: 4px;
  opacity: 0.85;
}}
.timeline-seg:hover {{ opacity: 1; }}
.timeline-seg[aria-pressed="true"] {{
  opacity: 1;
  outline: 2px solid var(--text);
  outline-offset: -2px;
}}

.workspace {{
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}}

@media (max-width: 960px) {{
  .workspace {{
    grid-template-columns: minmax(0, 1fr);
  }}
}}

.sidebar {{
  display: grid;
  gap: 10px;
}}

.filters {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}}

.chip {{
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--muted);
  border-radius: 999px;
  padding: 3px 9px;
  font-size: 12px;
  cursor: pointer;
}}
.chip[aria-pressed="true"] {{
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-text);
  font-weight: 600;
}}

.event-list {{
  display: grid;
  gap: 6px;
  max-block-size: 660px;
  overflow: auto;
  padding-inline-end: 2px;
}}

.event-btn {{
  display: grid;
  gap: 4px;
  text-align: start;
  padding: 9px 11px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  cursor: pointer;
  inline-size: 100%;
}}
.event-btn:hover {{ background: var(--surface-alt); }}
.event-btn[aria-current="true"] {{
  border-color: var(--accent);
  background: color-mix(in srgb, var(--accent) 10%, var(--surface));
}}

.event-top {{
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}}

.event-title {{
  font-weight: 600;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}

.event-dur {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
}}

.event-meta {{
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 11.5px;
  color: var(--muted);
}}

.kind-dot {{
  inline-size: 8px;
  block-size: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  margin-block-start: 4px;
}}

.dur-track {{
  block-size: 4px;
  border-radius: 999px;
  background: var(--surface-alt);
  overflow: hidden;
}}
.dur-track > span {{
  display: block;
  block-size: 100%;
  border-radius: 999px;
}}

.viewer-card {{
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: hidden;
  background: var(--surface);
}}

.viewer-toolbar {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-block-end: 1px solid var(--border);
}}

.tablist {{
  display: inline-flex;
  gap: 4px;
}}

.tablist [role="tab"] {{
  position: relative;
  border: 0;
  background: transparent;
  color: var(--muted);
  padding: 7px 12px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  border-radius: 6px;
}}

.tablist [role="tab"]:hover {{ color: var(--text); }}

.tablist [role="tab"][aria-selected="true"] {{
  color: var(--accent);
}}

.tablist [role="tab"][aria-selected="true"]::after {{
  content: "";
  position: absolute;
  inset: auto 6px 0;
  border-block-end: 3px solid var(--accent);
}}

.viewer-note {{
  font-size: 12px;
  color: var(--muted);
}}

.flame-frame {{
  display: block;
  inline-size: 100%;
  block-size: 680px;
  border: 0;
  background: #303538;
}}

.empty-note {{
  padding: 16px;
  color: var(--muted);
  font-size: 13px;
  text-align: center;
}}

.hotspot-jump {{
  border: 0;
  background: transparent;
  color: var(--accent);
  font: inherit;
  padding: 0;
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
  text-align: start;
}}
.hotspot-jump:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 2px; }}

.source-toolbar {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-block-end: 10px;
}}

.source-table {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
}}

.source-table td, .source-table th {{
  padding: 3px 10px;
  border-block-end: 0;
  line-height: 1.55;
}}

.src-ln {{
  inline-size: 46px;
  text-align: end;
  color: var(--muted);
  user-select: none;
  border-inline-end: 1px solid var(--border);
}}

.src-time {{
  inline-size: 150px;
  white-space: nowrap;
  border-inline-end: 1px solid var(--border);
}}

.src-bar-wrap {{
  display: flex;
  align-items: center;
  gap: 8px;
  justify-content: flex-end;
}}

.src-bar {{
  inline-size: 56px;
  block-size: 6px;
  border-radius: 999px;
  background: var(--surface-alt);
  overflow: hidden;
  flex-shrink: 0;
}}

.src-bar > span {{
  display: block;
  block-size: 100%;
  background: var(--hot);
}}

.src-code {{
  white-space: pre;
  tab-size: 4;
}}

.src-gap td {{
  color: var(--muted);
  background: var(--surface-alt);
  text-align: center;
  font-size: 11.5px;
  padding: 4px 10px;
}}

.src-row-flash {{
  outline: 2px solid var(--accent);
  outline-offset: -2px;
}}

.sr-only {{
  position: absolute;
  inline-size: 1px;
  block-size: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}}
</style>
</head>
<body>
<div class="page">
  <header class="header">
    <div class="brand">
      <h1>Shiny Profiler</h1>
      <span class="app-tag" id="app-name">{escaped_name}</span>
      <span class="{status_class}" id="status-pill">{status_label}</span>
    </div>
    <div class="controls">{live_controls}</div>
  </header>

  <section class="cards" aria-label="Key profiling metrics">
    <div class="card">
      <div class="card-label">Active App Time</div>
      <div class="card-value" id="m-total">0 ms</div>
      <div class="card-sub" id="m-cpu">CPU: 0 ms · Excludes idle wait</div>
    </div>
    <div class="card">
      <div class="card-label">Slowest Event</div>
      <div class="card-value" id="m-slowest">—</div>
      <div class="card-sub" id="m-slowest-sub">No events recorded yet</div>
    </div>
    <div class="card">
      <div class="card-label">Events Captured</div>
      <div class="card-value" id="m-count">0</div>
      <div class="card-sub" id="m-avg">Avg: 0 ms / event</div>
    </div>
    <div class="card">
      <div class="card-label">Samples Collected</div>
      <div class="card-value" id="m-samples">0</div>
      <div class="card-sub">Powered by pyinstrument</div>
    </div>
    <div class="card" id="card-memory" hidden>
      <div class="card-label">Memory Delta</div>
      <div class="card-value" id="m-mem">0 B</div>
      <div class="card-sub" id="m-mem-sub">Peak traced: 0 B</div>
    </div>
  </section>

  <section class="panel" aria-labelledby="where-heading">
    <div class="panel-head">
      <h2 id="where-heading">Where Active Time Went</h2>
      <span class="viewer-note" id="scope-label">Scope: All Active Work</span>
    </div>
    <p class="takeaway" id="takeaway"></p>
    <div class="stacked-bar" role="img" id="breakdown-bar" aria-label="Time breakdown">
      <span class="seg-app" id="bar-app" style="width:0%"></span>
      <span class="seg-lib" id="bar-lib" style="width:0%"></span>
      <span class="seg-await" id="bar-await" style="width:0%"></span>
    </div>
    <div class="legend" id="breakdown-legend"></div>
  </section>

  <details class="guide">
    <summary>How to read this profile and speed up your Shiny app</summary>
    <div class="guide-grid">
      <div class="guide-item">
        <strong>Flamegraph (Timeline) vs Call Stack</strong>
        <p>Use <strong>Flamegraph (Timeline)</strong> to see execution left-to-right and click any bar to zoom in. Switch to <strong>Call Stack</strong> to merge repeated calls and see cumulative totals.</p>
      </div>
      <div class="guide-item">
        <strong>Total Time vs Self Time</strong>
        <p><strong>Total</strong> includes every helper called inside a function. <strong>Self</strong> is work done directly inside that function. Wide flat bars (high Self time) are your main CPU bottlenecks.</p>
      </div>
      <div class="guide-item">
        <strong>Your Code vs Libraries</strong>
        <p>Shiny and library internals are collapsed by default so your app functions stand out. Click hidden frame counts inside the graph to inspect library details.</p>
      </div>
      <div class="guide-item">
        <strong>CPU Work vs Async Wait ([await])</strong>
        <p>High CPU? Cache shared computations with <code>@reactive.calc</code> or move heavy tasks to <code>@reactive.extended_task</code>. High <code>[await]</code>? Cache API/DB calls or run them concurrently with <code>asyncio.gather()</code>.</p>
      </div>
      <div class="guide-item">
        <strong>Garbage Collection (GC) Pauses</strong>
        <p>Events with an amber <code>GC</code> pill spent time freeing unused objects. Frequent GC pauses point to large temporary DataFrame copies or objects recreated on every update.</p>
      </div>
      <div class="guide-item">
        <strong>Memory Allocations (--profile-memory)</strong>
        <p>Positive deltas mean an event kept new Python objects in memory. Negative deltas mean objects were freed. Watch for growing DataFrames, unclosed plots, or large values stored in <code>reactive.value</code>.</p>
      </div>
    </div>
  </details>

  <section class="panel" aria-labelledby="hotspots-heading">
    <div class="panel-head">
      <h2 id="hotspots-heading">Top Hotspots</h2>
      <span class="viewer-note">Ranked by total time inside the selected scope</span>
    </div>
    <div tabindex="0" role="region" aria-labelledby="hotspots-heading" class="table-wrapper">
      <table>
        <thead>
          <tr>
            <th scope="col">Function</th>
            <th scope="col">Location</th>
            <th scope="col" class="num">Total</th>
            <th scope="col" class="num">Self</th>
            <th scope="col" class="num">Wait</th>
            <th scope="col">Share</th>
            <th scope="col">Type</th>
            <th scope="col">What it means</th>
          </tr>
        </thead>
        <tbody id="hotspots-body"></tbody>
      </table>
    </div>
  </section>

  <section class="panel" aria-labelledby="memory-heading" id="memory-section" hidden>
    <div class="panel-head">
      <h2 id="memory-heading">Top Memory Allocations</h2>
      <span class="viewer-note">Python allocations tracked via tracemalloc (positive = kept, negative = freed)</span>
    </div>
    <div tabindex="0" role="region" aria-labelledby="memory-heading" class="table-wrapper">
      <table>
        <thead>
          <tr>
            <th scope="col">Location</th>
            <th scope="col" class="num">Change</th>
            <th scope="col" class="num">Objects</th>
            <th scope="col">Scope</th>
            <th scope="col">Code</th>
          </tr>
        </thead>
        <tbody id="memory-body"></tbody>
      </table>
    </div>
  </section>

  <section class="panel" aria-labelledby="source-heading" id="source-section">
    <div class="panel-head">
      <h2 id="source-heading">Source Code Timing</h2>
      <span class="viewer-note">Per-line time from your app files (click any hotspot location above to jump here)</span>
    </div>
    <div class="source-toolbar">
      <div class="filters" id="source-file-tabs"></div>
      <button type="button" class="btn" id="btn-source-mode" aria-pressed="false">Show full file</button>
    </div>
    <div tabindex="0" role="region" aria-labelledby="source-heading" class="table-wrapper" id="source-wrapper">
      <table class="source-table">
        <thead>
          <tr>
            <th scope="col" class="num">Line</th>
            <th scope="col" class="num">Time</th>
            <th scope="col">Code</th>
          </tr>
        </thead>
        <tbody id="source-body"></tbody>
      </table>
    </div>
  </section>

  <section class="panel" aria-labelledby="explorer-heading">
    <div class="panel-head">
      <h2 id="explorer-heading">Activity Timeline &amp; Interactive Flamegraph</h2>
      <span class="viewer-note">Click any bar or event to inspect its call stack and flamegraph</span>
    </div>
    <div class="timeline-strip" id="timeline-strip" aria-label="Recorded events timeline"></div>
    <div class="workspace">
      <aside class="sidebar" aria-label="Recorded events">
        <div class="filters" id="kind-filters"></div>
        <div class="event-list" id="event-list"></div>
      </aside>
      <div class="viewer-card">
        <div class="viewer-toolbar">
          <div class="tablist" role="tablist" aria-label="Profile graph view">
            <button type="button" role="tab" id="tab-timeline" aria-selected="true" data-view="timeline">Flamegraph (Timeline)</button>
            <button type="button" role="tab" id="tab-call-stack" aria-selected="false" data-view="call-stack">Call Stack (Tree)</button>
          </div>
          <span class="viewer-note" id="viewer-hint">Scroll or click bars inside the flamegraph to zoom in</span>
        </div>
        <div role="tabpanel" aria-labelledby="tab-timeline" id="viewer-panel">
          <iframe class="flame-frame" id="pyi-frame" title="Pyinstrument interactive profile"></iframe>
        </div>
      </div>
    </div>
  </section>
</div>

<script id="shiny-profile-data" type="application/json">{data_script}</script>
<script>
(function() {{
  const KIND_LABELS = {kind_labels_json};
  const KIND_COLORS = {{
    startup: 'var(--k-startup)',
    page_load: 'var(--k-page_load)',
    session_init: 'var(--k-session_init)',
    output: 'var(--k-output)',
    effect: 'var(--k-effect)',
    download: 'var(--k-download)',
    rpc: 'var(--k-rpc)',
    extended_task: 'var(--k-extended_task)'
  }};

  const boot = JSON.parse(document.getElementById('shiny-profile-data').textContent);
  const BASE = boot.payload.standalone
    ? ''
    : window.location.pathname.replace(/[/]+$/, '');
  const dlBtn = document.getElementById('btn-download');
  if (dlBtn && BASE) {{
    dlBtn.href = BASE + '/download';
  }}
  let state = {{
    payload: boot.payload,
    selected: 'combined',
    viewMode: 'timeline',
    kindFilter: 'all',
    selectedSourceFile: null,
    showFullSource: false,
    lastEventCount: boot.payload.events.length,
    blobUrl: null
  }};

  const $ = (id) => document.getElementById(id);

  function esc(str) {{
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }}

  function currentSummary() {{
    if (boot.payload.standalone && boot.summaries && boot.summaries[state.selected]) {{
      return boot.summaries[state.selected];
    }}
    return state.payload.summary;
  }}

  function currentSourceFiles() {{
    if (boot.payload.standalone && boot.sources && boot.sources[state.selected]) {{
      return boot.sources[state.selected];
    }}
    return state.payload.source_files || [];
  }}

  function renderMetrics() {{
    const s = currentSummary();
    $('m-total').textContent = s.total_duration_fmt;
    const gcInfo = s.total_gc_count > 0
      ? ' · GC: ' + s.total_gc_time_fmt + ' (' + s.total_gc_count + ')'
      : '';
    $('m-cpu').textContent = 'CPU: ' + s.total_cpu_time_fmt + gcInfo + ' · Excludes idle wait';
    $('m-count').textContent = String(s.event_count);
    $('m-avg').textContent = 'Avg: ' + s.avg_duration_fmt + ' / event';
    $('m-samples').textContent = String(s.total_samples);

    const memCard = $('card-memory');
    if (memCard) {{
      memCard.hidden = !s.memory_tracked;
      if (s.memory_tracked) {{
        $('m-mem').textContent = s.total_mem_delta_fmt;
        const rssPart = s.peak_rss_bytes > 0 ? ' · Peak RSS: ' + s.peak_rss_bytes_fmt : '';
        $('m-mem-sub').textContent = 'Peak traced: ' + s.peak_mem_bytes_fmt + rssPart;
      }}
    }}

    if (s.slowest_event) {{
      $('m-slowest').textContent = s.slowest_event.duration_fmt;
      const trig = s.slowest_event.trigger ? ' (' + s.slowest_event.trigger + ')' : '';
      $('m-slowest-sub').textContent = s.slowest_event.label + trig;
      $('m-slowest-sub').title = s.slowest_event.label + trig;
    }} else {{
      $('m-slowest').textContent = '—';
      $('m-slowest-sub').textContent = 'No events recorded yet';
    }}

    const selectedEv = state.selected === 'combined'
      ? null
      : state.payload.events.find((e) => String(e.id) === state.selected);
    $('scope-label').textContent = selectedEv
      ? 'Scope: ' + selectedEv.label + (selectedEv.trigger ? ' (' + selectedEv.trigger + ')' : '')
      : 'Scope: All Active Work';

    $('takeaway').textContent = s.takeaway;

    $('bar-app').style.width = s.app_pct + '%';
    $('bar-lib').style.width = s.library_pct + '%';
    $('bar-await').style.width = s.await_pct + '%';
    $('breakdown-bar').setAttribute(
      'aria-label',
      'Your Python code ' + s.app_pct + '%, Libraries and Shiny ' + s.library_pct + '%, Async wait ' + s.await_pct + '%'
    );

    $('breakdown-legend').innerHTML =
      '<span class="legend-item"><span class="swatch seg-app"></span><strong>Your Python code:</strong> ' +
        esc(s.app_time_fmt) + ' (' + s.app_pct + '%)</span>' +
      '<span class="legend-item"><span class="swatch seg-lib"></span><strong>Libraries &amp; Shiny:</strong> ' +
        esc(s.library_time_fmt) + ' (' + s.library_pct + '%)</span>' +
      '<span class="legend-item"><span class="swatch seg-await"></span><strong>Async wait / I/O:</strong> ' +
        esc(s.await_time_fmt) + ' (' + s.await_pct + '%)</span>';

    const pill = $('status-pill');
    if (!boot.payload.standalone) {{
      pill.textContent = state.payload.paused ? 'Paused' : 'Recording';
      pill.className = state.payload.paused ? 'pill pill-paused' : 'pill pill-live';
      const pauseBtn = $('btn-pause');
      if (pauseBtn) {{
        pauseBtn.textContent = state.payload.paused ? 'Resume' : 'Pause';
        pauseBtn.setAttribute('aria-pressed', String(state.payload.paused));
      }}
    }}
  }}

  function renderHotspots() {{
    const s = currentSummary();
    const tbody = $('hotspots-body');
    if (!s.hotspots || s.hotspots.length === 0) {{
      tbody.innerHTML = '<tr><td colspan="8" class="empty-note">No sampled hotspots yet. Interact with the app to collect samples.</td></tr>';
      return;
    }}
    const sourcePaths = new Set(currentSourceFiles().map((sf) => sf.file_path));
    tbody.innerHTML = s.hotspots.map((h) => {{
      const loc = h.line_no ? h.file_path_short + ':' + h.line_no : h.file_path_short;
      const catLabel = h.category === 'await' ? 'Async wait' : (h.category === 'mixed' ? 'Mixed' : 'CPU');
      const scopeBadge = h.is_app_code
        ? '<span class="badge badge-app">App</span>'
        : '<span class="badge badge-lib">Lib</span>';
      const locCell = (h.line_no && sourcePaths.has(h.file_path))
        ? '<button type="button" class="hotspot-jump" data-jump-file="' + esc(h.file_path) +
          '" data-jump-line="' + h.line_no + '" title="Jump to source line">' + esc(loc) + '</button>'
        : esc(loc);
      return '<tr>' +
        '<th scope="row" class="mono">' + esc(h.function) + ' ' + scopeBadge + '</th>' +
        '<td class="mono" title="' + esc(h.file_path) + '">' + locCell + '</td>' +
        '<td class="num mono">' + esc(h.total_time_fmt) + '</td>' +
        '<td class="num mono">' + esc(h.self_time_fmt) + '</td>' +
        '<td class="num mono">' + esc(h.await_time_fmt) + '</td>' +
        '<td class="num">' + h.percent + '%<div class="share-bar"><span style="width:' + Math.min(100, h.percent) + '%"></span></div></td>' +
        '<td><span class="badge badge-' + esc(h.category) + '">' + catLabel + '</span></td>' +
        '<td class="hint-cell">' + esc(h.hint) + '</td>' +
      '</tr>';
    }}).join('');
  }}

  function renderEvents() {{
    const events = state.payload.events || [];
    const strip = $('timeline-strip');
    const totalDur = events.reduce((acc, e) => acc + Math.max(e.duration, 0.0001), 0);

    if (events.length === 0) {{
      strip.innerHTML = '<span class="viewer-note" style="margin:auto">Waiting for app activity…</span>';
    }} else {{
      strip.innerHTML = events.map((ev) => {{
        const flex = Math.max(ev.duration, 0.0001) / totalDur;
        const color = KIND_COLORS[ev.kind] || 'var(--accent)';
        const title = ev.label + ' — ' + ev.duration_fmt + (ev.trigger ? ' (' + ev.trigger + ')' : '');
        const pressed = String(ev.id) === state.selected;
        return '<button type="button" class="timeline-seg" data-select="' + ev.id + '"' +
          ' aria-pressed="' + pressed + '" title="' + esc(title) + '"' +
          ' style="flex:' + flex + ' 1 4px;background:' + color + '"></button>';
      }}).join('');
    }}

    const kindCounts = Object.create(null);
    for (const ev of events) {{
      kindCounts[ev.kind] = (kindCounts[ev.kind] || 0) + 1;
    }}
    const filters = $('kind-filters');
    let filterHtml = '<button type="button" class="chip" data-kind="all" aria-pressed="' +
      (state.kindFilter === 'all') + '">All (' + events.length + ')</button>';
    for (const k of Object.keys(KIND_LABELS)) {{
      const cnt = kindCounts[k] || 0;
      if (!cnt) continue;
      filterHtml += '<button type="button" class="chip" data-kind="' + k + '" aria-pressed="' +
        (state.kindFilter === k) + '">' + esc(KIND_LABELS[k]) + ' (' + cnt + ')</button>';
    }}
    filters.innerHTML = filterHtml;

    const filtered = [];
    for (const ev of events) {{
      if (state.kindFilter === 'all' || ev.kind === state.kindFilter) {{
        filtered.push(ev);
      }}
    }}
    const maxDur = filtered.reduce((m, e) => Math.max(m, e.duration), 0.0001);

    const listHtml = [
      '<button type="button" class="event-btn" data-select="combined" aria-current="' +
        (state.selected === 'combined') + '">' +
        '<div class="event-top">' +
          '<span class="event-title">All Active Work (Combined)</span>' +
          '<span class="event-dur">' + esc(state.payload.combined_duration_fmt || state.payload.summary.total_duration_fmt) + '</span>' +
        '</div>' +
        '<div class="event-meta">' + events.length + ' event(s) · Aggregated view</div>' +
      '</button>'
    ];

    const ordered = filtered.slice().reverse();
    for (const ev of ordered) {{
      const pct = Math.max(4, Math.round((ev.duration / maxDur) * 100));
      const color = KIND_COLORS[ev.kind] || 'var(--accent)';
      const trig = ev.trigger ? ' · ' + esc(ev.trigger) : '';
      const gcBadge = ev.gc_count > 0
        ? ' <span class="badge badge-await">GC ' + esc(ev.gc_time_fmt) + '</span>'
        : '';
      const memBadge = ev.memory_tracked && ev.mem_delta !== 0
        ? ' <span class="badge badge-mixed">' + esc(ev.mem_delta_fmt) + '</span>'
        : '';
      listHtml.push(
        '<button type="button" class="event-btn" data-select="' + ev.id + '" aria-current="' +
          (String(ev.id) === state.selected) + '">' +
          '<div class="event-top">' +
            '<span class="event-title" title="' + esc(ev.label) + '">' + esc(ev.label) + '</span>' +
            '<span class="event-dur">' + esc(ev.duration_fmt) + '</span>' +
          '</div>' +
          '<div class="event-meta">' +
            '<span class="kind-dot" style="background:' + color + '"></span>' +
            '<span>' + esc(ev.kind_label) + trig + gcBadge + memBadge + '</span>' +
          '</div>' +
          '<div class="dur-track"><span style="width:' + pct + '%;background:' + color + '"></span></div>' +
        '</button>'
      );
    }}
    $('event-list').innerHTML = listHtml.join('');

    const speedBtn = $('btn-speedscope');
    if (speedBtn) {{
      speedBtn.href = BASE + '/speedscope?id=' + encodeURIComponent(state.selected);
    }}
  }}

  function buildStandaloneIframeDoc(sessionObj) {{
    if (!sessionObj) {{
      return '<!DOCTYPE html><html><body style="margin:0;background:#303538;color:#d6dce0;font-family:system-ui;display:grid;place-items:center;height:100vh;"><p>This event completed faster than one sampling tick (0 samples captured).</p></body></html>';
    }}
    const viewJson = JSON.stringify({{ viewMode: state.viewMode }});
    const shim = '<script>(function(){{' +
      'function mk(){{var m=Object.create(null);return{{getItem:function(k){{return Object.prototype.hasOwnProperty.call(m,k)?m[k]:null;}},setItem:function(k,v){{m[k]=String(v);}},removeItem:function(k){{delete m[k];}},clear:function(){{m=Object.create(null);}},key:function(i){{return Object.keys(m)[i]||null;}},get length(){{return Object.keys(m).length;}}}};}}' +
      '["localStorage","sessionStorage"].forEach(function(n){{try{{var s=window[n];s.setItem("__p","1");s.removeItem("__p");}}catch(_e){{try{{Object.defineProperty(window,n,{{value:mk(),configurable:true}});}}catch(_e2){{}}}}}});' +
      'try{{window.localStorage.setItem("pyinstrument:viewOptions",' + JSON.stringify(viewJson) + ');}}catch(_e3){{}}' +
      '}})();<\\/script>';
    let doc = boot.pyi_template_before + JSON.stringify(sessionObj) + boot.pyi_template_after;
    if (doc.includes('<head>')) {{
      doc = doc.replace('<head>', '<head>' + shim);
    }} else {{
      doc = shim + doc;
    }}
    return doc;
  }}

  function renderFrame() {{
    const iframe = $('pyi-frame');
    if (!boot.payload.standalone) {{
      const url = BASE + '/render?id=' + encodeURIComponent(state.selected) +
        '&view=' + encodeURIComponent(state.viewMode) +
        '&n=' + state.lastEventCount;
      iframe.src = url;
      return;
    }}

    if (state.blobUrl) {{
      URL.revokeObjectURL(state.blobUrl);
      state.blobUrl = null;
    }}

    let htmlDoc = null;
    if (boot.pyi_template_before && boot.pyi_sessions) {{
      htmlDoc = buildStandaloneIframeDoc(boot.pyi_sessions[state.selected]);
    }} else if (boot.pyi_fallback_html) {{
      htmlDoc = boot.pyi_fallback_html;
    }}

    if (htmlDoc !== null) {{
      try {{
        const blob = new Blob([htmlDoc], {{ type: 'text/html;charset=utf-8' }});
        state.blobUrl = URL.createObjectURL(blob);
        iframe.src = state.blobUrl;
      }} catch (_e) {{
        iframe.srcdoc = htmlDoc;
      }}
    }}
  }}

  function renderMemory() {{
    const s = currentSummary();
    const section = $('memory-section');
    const tbody = $('memory-body');
    if (!section || !tbody) return;
    section.hidden = !s.memory_tracked;
    if (!s.memory_tracked) return;

    const allocs = s.memory_allocations || [];
    if (!allocs.length) {{
      tbody.innerHTML = '<tr><td colspan="5" class="empty-note">No net Python memory changes recorded in this scope.</td></tr>';
      return;
    }}
    const sourcePaths = new Set(currentSourceFiles().map((sf) => sf.file_path));
    tbody.innerHTML = allocs.map((a) => {{
      const loc = a.line_no ? a.file_path_short + ':' + a.line_no : a.file_path_short;
      const locCell = (a.line_no && sourcePaths.has(a.file_path))
        ? '<button type="button" class="hotspot-jump" data-jump-file="' + esc(a.file_path) +
          '" data-jump-line="' + a.line_no + '" title="Jump to source line">' + esc(loc) + '</button>'
        : esc(loc);
      const scopeBadge = a.is_app_code
        ? '<span class="badge badge-app">App</span>'
        : '<span class="badge badge-lib">Lib</span>';
      const deltaClass = a.size_diff > 0 ? 'badge badge-await' : 'badge badge-app';
      const cntSign = a.count_diff > 0 ? '+' : '';
      return '<tr>' +
        '<th scope="row" class="mono" title="' + esc(a.file_path) + '">' + locCell + '</th>' +
        '<td class="num mono"><span class="' + deltaClass + '">' + esc(a.size_diff_fmt) + '</span></td>' +
        '<td class="num mono">' + cntSign + a.count_diff + '</td>' +
        '<td>' + scopeBadge + '</td>' +
        '<td class="mono">' + esc(a.code) + '</td>' +
      '</tr>';
    }}).join('');
  }}

  function renderSourceCode() {{
    const files = currentSourceFiles();
    const tabsEl = $('source-file-tabs');
    const tbody = $('source-body');
    const modeBtn = $('btn-source-mode');

    if (!files.length) {{
      tabsEl.innerHTML = '';
      tbody.innerHTML = '<tr><td colspan="3" class="empty-note">No local app source files sampled in this scope.</td></tr>';
      if (modeBtn) modeBtn.hidden = true;
      return;
    }}

    if (modeBtn) {{
      modeBtn.hidden = false;
      modeBtn.textContent = state.showFullSource ? 'Focus hot lines' : 'Show full file';
      modeBtn.setAttribute('aria-pressed', String(state.showFullSource));
    }}

    let active = files.find((f) => f.file_path === state.selectedSourceFile);
    if (!active) {{
      active = files[0];
      state.selectedSourceFile = active.file_path;
    }}

    tabsEl.innerHTML = files.map((f) => {{
      const pressed = f.file_path === active.file_path;
      return '<button type="button" class="chip" data-source-file="' + esc(f.file_path) + '"' +
        ' aria-pressed="' + pressed + '" title="' + esc(f.file_path) + '">' +
        esc(f.file_path_short) + ' (' + esc(f.total_time_fmt) + ')</button>';
    }}).join('');

    const lines = active.lines || [];
    const maxLineTime = active.max_line_time || 0;
    const useContext = !state.showFullSource && lines.length > 50;
    let visibleIdx = null;
    if (useContext) {{
      visibleIdx = new Set();
      for (let i = 0; i < lines.length; i++) {{
        if (lines[i].total_time > 0) {{
          const lo = Math.max(0, i - 3);
          const hi = Math.min(lines.length - 1, i + 3);
          for (let j = lo; j <= hi; j++) visibleIdx.add(j);
        }}
      }}
      if (visibleIdx.size === 0) visibleIdx = null;
    }}

    const rows = [];
    let prevShown = -1;
    for (let i = 0; i < lines.length; i++) {{
      if (visibleIdx && !visibleIdx.has(i)) continue;
      if (prevShown !== -1 && i > prevShown + 1) {{
        const skipped = i - prevShown - 1;
        rows.push('<tr class="src-gap"><td colspan="3">··· ' + skipped + ' unchanged line(s) ···</td></tr>');
      }}
      prevShown = i;
      const ln = lines[i];
      const ratio = maxLineTime > 0 ? Math.min(1, ln.total_time / maxLineTime) : 0;
      const heatAlpha = ratio > 0 ? (0.07 + ratio * 0.22).toFixed(2) : '0';
      const bgStyle = ratio > 0
        ? ' style="background:color-mix(in srgb, var(--hot) ' + Math.round(Number(heatAlpha) * 100) + '%, transparent)"'
        : '';
      const barPct = Math.round(ratio * 100);
      const awaitNote = ln.await_time > 0 && ln.await_time >= ln.total_time * 0.5
        ? ' <span class="badge badge-await">await</span>'
        : '';
      const timeCell = ln.total_time > 0
        ? '<div class="src-bar-wrap"><span>' + esc(ln.total_time_fmt) + '</span>' +
          '<span class="src-bar"><span style="width:' + barPct + '%"></span></span>' + awaitNote + '</div>'
        : '';
      rows.push(
        '<tr data-src-line="' + ln.line_no + '"' + bgStyle + '>' +
          '<th scope="row" class="src-ln">' + ln.line_no + '</th>' +
          '<td class="src-time">' + timeCell + '</td>' +
          '<td class="src-code">' + esc(ln.code) + '</td>' +
        '</tr>'
      );
    }}
    if (active.truncated) {{
      rows.push('<tr class="src-gap"><td colspan="3">File truncated at ' + lines.length + ' lines</td></tr>');
    }}
    tbody.innerHTML = rows.join('');
  }}

  function jumpToSourceLine(filePath, lineNo) {{
    state.selectedSourceFile = filePath;
    renderSourceCode();
    let row = $('source-body').querySelector('tr[data-src-line="' + lineNo + '"]');
    if (!row && !state.showFullSource) {{
      state.showFullSource = true;
      renderSourceCode();
      row = $('source-body').querySelector('tr[data-src-line="' + lineNo + '"]');
    }}
    if (row) {{
      row.scrollIntoView({{ block: 'center', behavior: 'smooth' }});
      row.classList.add('src-row-flash');
      setTimeout(() => row.classList.remove('src-row-flash'), 1600);
    }}
  }}

  function renderAll(reloadFrame) {{
    renderMetrics();
    renderHotspots();
    renderMemory();
    renderSourceCode();
    renderEvents();
    if (reloadFrame) {{
      renderFrame();
    }}
  }}

  async function fetchSummary(reloadFrame) {{
    if (boot.payload.standalone) return;
    try {{
      const res = await fetch(BASE + '/api/summary?id=' + encodeURIComponent(state.selected), {{ cache: 'no-store' }});
      if (!res.ok) return;
      const data = await res.json();
      const changed = data.events.length !== state.lastEventCount;
      state.payload = data;
      state.lastEventCount = data.events.length;
      if (state.selected !== 'combined' && !data.events.some((e) => String(e.id) === state.selected)) {{
        state.selected = 'combined';
      }}
      renderAll(reloadFrame || changed);
    }} catch (_e) {{}}
  }}

  function selectTarget(id) {{
    state.selected = String(id);
    if (boot.payload.standalone) {{
      renderAll(true);
    }} else {{
      fetchSummary(true);
    }}
  }}

  function setViewMode(mode) {{
    state.viewMode = mode;
    const tabs = document.querySelectorAll('.tablist [role="tab"]');
    tabs.forEach((tab) => {{
      const active = tab.dataset.view === mode;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
    }});
    $('viewer-panel').setAttribute('aria-labelledby', mode === 'timeline' ? 'tab-timeline' : 'tab-call-stack');
    $('viewer-hint').textContent = mode === 'timeline'
      ? 'Scroll or click bars inside the flamegraph to zoom in'
      : 'Click rows to expand or collapse call stacks; library frames are folded by default';
    renderFrame();
  }}

  document.addEventListener('click', (ev) => {{
    const selBtn = ev.target.closest('[data-select]');
    if (selBtn) {{
      selectTarget(selBtn.dataset.select);
      return;
    }}
    const chip = ev.target.closest('[data-kind]');
    if (chip) {{
      state.kindFilter = chip.dataset.kind;
      renderEvents();
      return;
    }}
    const tab = ev.target.closest('.tablist [role="tab"]');
    if (tab) {{
      setViewMode(tab.dataset.view);
      return;
    }}
    const srcTab = ev.target.closest('[data-source-file]');
    if (srcTab) {{
      state.selectedSourceFile = srcTab.dataset.sourceFile;
      renderSourceCode();
      return;
    }}
    const jumpBtn = ev.target.closest('[data-jump-file]');
    if (jumpBtn) {{
      jumpToSourceLine(jumpBtn.dataset.jumpFile, jumpBtn.dataset.jumpLine);
    }}
  }});

  const sourceModeBtn = $('btn-source-mode');
  if (sourceModeBtn) {{
    sourceModeBtn.addEventListener('click', () => {{
      state.showFullSource = !state.showFullSource;
      renderSourceCode();
    }});
  }}

  const tablist = document.querySelector('.tablist');
  if (tablist) {{
    tablist.addEventListener('keydown', (ev) => {{
      const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
      const idx = tabs.indexOf(document.activeElement);
      if (idx === -1) return;
      let next = idx;
      if (ev.key === 'ArrowRight') next = (idx + 1) % tabs.length;
      else if (ev.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
      else if (ev.key === 'Home') next = 0;
      else if (ev.key === 'End') next = tabs.length - 1;
      else return;
      ev.preventDefault();
      tabs[next].focus();
      setViewMode(tabs[next].dataset.view);
    }});
  }}

  const pauseBtn = $('btn-pause');
  if (pauseBtn) {{
    pauseBtn.addEventListener('click', async () => {{
      const endpoint = state.payload.paused ? BASE + '/api/resume' : BASE + '/api/pause';
      await fetch(endpoint, {{ method: 'POST' }});
      await fetchSummary(false);
    }});
  }}

  const clearBtn = $('btn-clear');
  if (clearBtn) {{
    clearBtn.addEventListener('click', async () => {{
      await fetch(BASE + '/api/clear', {{ method: 'POST' }});
      state.selected = 'combined';
      state.lastEventCount = -1;
      await fetchSummary(true);
    }});
  }}

  const refreshBtn = $('btn-refresh');
  if (refreshBtn) {{
    refreshBtn.addEventListener('click', () => fetchSummary(true));
  }}

  if (!boot.payload.standalone) {{
    setInterval(() => {{
      const auto = $('chk-auto');
      if (auto && auto.checked && document.visibilityState === 'visible') {{
        fetchSummary(false);
      }}
    }}, 2500);
  }}

  renderAll(true);
}})();
</script>
</body>
</html>
"""


def _parse_event_id(raw: str | None) -> int | None:
    if raw is None or raw == "" or raw == "combined":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _resolve_session(
    store: ProfileStore, raw_id: str | None
) -> tuple[Session | None, str]:
    event_id = _parse_event_id(raw_id)
    if event_id is None:
        return (store.combined_session(), "combined")
    event: ProfileEvent | None = store.get_event(event_id)
    if event is None:
        return (None, str(event_id))
    return (event.session, event.label)


def create_profile_routes(store: ProfileStore) -> list[BaseRoute]:
    async def dashboard_handler(request: Request) -> Response:
        return HTMLResponse(build_dashboard_html(store, standalone=False))

    async def summary_handler(request: Request) -> Response:
        event_id = _parse_event_id(request.query_params.get("id"))
        return JSONResponse(_build_api_payload(store, event_id=event_id))

    async def render_handler(request: Request) -> Response:
        raw_id = request.query_params.get("id")
        raw_view = request.query_params.get("view", "timeline")
        view_mode: ProfileViewMode = (
            "call-stack" if raw_view == "call-stack" else "timeline"
        )
        session, label = _resolve_session(store, raw_id)
        if session is None:
            return HTMLResponse(
                render_empty_frame_html(
                    "No profile data recorded yet. Interact with your Shiny app "
                    "(load the page, move a slider, click a button) to capture samples."
                )
            )
        if session.sample_count == 0:
            return HTMLResponse(
                render_empty_frame_html(
                    f"'{label}' completed in {format_duration(session.duration)} "
                    "(faster than one sampling tick, so 0 stack samples were captured)."
                )
            )
        return HTMLResponse(render_pyinstrument_html(session, default_view=view_mode))

    async def pause_handler(request: Request) -> Response:
        store.pause()
        return JSONResponse({"paused": True})

    async def resume_handler(request: Request) -> Response:
        store.resume()
        return JSONResponse({"paused": False})

    async def clear_handler(request: Request) -> Response:
        store.clear()
        return JSONResponse({"cleared": True})

    async def download_handler(request: Request) -> Response:
        content = build_dashboard_html(store, standalone=True)
        return HTMLResponse(
            content=content,
            headers={
                "Content-Disposition": 'attachment; filename="shiny-profile.html"'
            },
        )

    async def speedscope_handler(request: Request) -> Response:
        session, _ = _resolve_session(store, request.query_params.get("id"))
        if session is None:
            return JSONResponse(
                {"error": "No profile data captured yet."}, status_code=404
            )
        return Response(
            content=render_speedscope_json(session),
            media_type="application/json",
            headers={
                "Content-Disposition": (
                    'attachment; filename="shiny-profile.speedscope.json"'
                )
            },
        )

    return [
        Route(PROFILE_ROUTE_PREFIX, dashboard_handler, methods=["GET"]),
        Route(f"{PROFILE_ROUTE_PREFIX}/", dashboard_handler, methods=["GET"]),
        Route(f"{PROFILE_ROUTE_PREFIX}/api/summary", summary_handler, methods=["GET"]),
        Route(f"{PROFILE_ROUTE_PREFIX}/render", render_handler, methods=["GET"]),
        Route(f"{PROFILE_ROUTE_PREFIX}/api/pause", pause_handler, methods=["POST"]),
        Route(f"{PROFILE_ROUTE_PREFIX}/api/resume", resume_handler, methods=["POST"]),
        Route(f"{PROFILE_ROUTE_PREFIX}/api/clear", clear_handler, methods=["POST"]),
        Route(f"{PROFILE_ROUTE_PREFIX}/download", download_handler, methods=["GET"]),
        Route(
            f"{PROFILE_ROUTE_PREFIX}/speedscope", speedscope_handler, methods=["GET"]
        ),
    ]


_PROFILER_BADGE_SNIPPET = (
    "<script data-shiny-profiler-badge>"
    "(function(){"
    "if(sessionStorage.getItem('shiny-profile-badge-hidden')==='1')return;"
    "var host=document.createElement('div');"
    "host.id='shiny-profiler-badge-host';"
    "host.style.cssText='position:fixed;inset-block-end:12px;inset-inline-end:12px;z-index:99999;';"
    "var root=host.attachShadow?host.attachShadow({mode:'open'}):host;"
    "root.innerHTML="
    "'<style>"
    ":host{color-scheme:light dark;font-family:system-ui,-apple-system,sans-serif;}"
    ".wrap{display:inline-flex;align-items:center;gap:6px;padding:5px 9px;"
    "border-radius:999px;background:#17212b;color:#f6f8fa;font-size:12px;font-weight:600;"
    "box-shadow:0 4px 14px rgba(0,0,0,0.28);border:1px solid rgba(255,255,255,0.16);}"
    "a{color:inherit;text-decoration:none;display:inline-flex;align-items:center;gap:6px;}"
    "a:hover{text-decoration:underline;}"
    ".dot{inline-size:7px;block-size:7px;border-radius:50%;background:#3fb950;flex-shrink:0;}"
    ".dot.paused{background:#d29922;}"
    ".sep{inline-size:1px;block-size:14px;background:rgba(255,255,255,0.18);}"
    ".act{border:1px solid rgba(255,255,255,0.18);background:rgba(255,255,255,0.06);"
    "color:#e6edf3;cursor:pointer;font-size:11px;font-weight:600;line-height:1.2;"
    "padding:2px 7px;border-radius:999px;}"
    ".act:hover{background:rgba(255,255,255,0.15);}"
    ".act:focus-visible,a:focus-visible,.x:focus-visible{outline:2px solid #58a6ff;outline-offset:2px;}"
    ".x{border:0;background:transparent;color:#93a4b7;cursor:pointer;font-size:14px;"
    "line-height:1;padding:0 2px;}"
    ".x:hover{color:#fff;}"
    "</style>"
    '<div class="wrap">'
    '<a href="__profile" target="_blank" rel="noopener" title="Open live Shiny Profiler flamegraph">'
    '<span class="dot" id="dot"></span><span id="lbl">Profile</span></a>'
    '<span class="sep" aria-hidden="true"></span>'
    '<button type="button" class="act" id="btn-rec" aria-pressed="false" title="Pause or resume profiling">Pause</button>'
    '<button type="button" class="act" id="btn-clr" title="Clear recorded profile events">Clear</button>'
    '<button type="button" class="x" aria-label="Hide profiler badge" title="Hide badge">&times;</button>'
    "</div>';"
    "document.body.appendChild(host);"
    "var q=function(id){return root.getElementById?root.getElementById(id):host.querySelector('#'+id);};"
    "var lbl=q('lbl');var dot=q('dot');var recBtn=q('btn-rec');var clrBtn=q('btn-clr');"
    "var closeBtn=root.querySelector('.x');"
    "var isPaused=false;"
    "function applyState(d){"
    "if(!d||!d.summary)return;"
    "isPaused=Boolean(d.paused);"
    "if(dot){dot.className=isPaused?'dot paused':'dot';}"
    "if(recBtn){recBtn.textContent=isPaused?'Record':'Pause';recBtn.setAttribute('aria-pressed',String(isPaused));}"
    "if(lbl){lbl.textContent=(isPaused?'Paused':'Profile')+' ('+d.summary.event_count+' · '+d.summary.total_duration_fmt+')';}"
    "}"
    "function update(){"
    "if(document.visibilityState!=='visible')return;"
    "fetch('__profile/api/summary',{cache:'no-store'}).then(function(r){return r.ok?r.json():null;})"
    ".then(applyState).catch(function(){});}"
    "if(recBtn){recBtn.addEventListener('click',function(){"
    "var ep=isPaused?'__profile/api/resume':'__profile/api/pause';"
    "fetch(ep,{method:'POST'}).then(update).catch(function(){});});}"
    "if(clrBtn){clrBtn.addEventListener('click',function(){"
    "fetch('__profile/api/clear',{method:'POST'}).then(update).catch(function(){});});}"
    "if(closeBtn){closeBtn.addEventListener('click',function(){"
    "sessionStorage.setItem('shiny-profile-badge-hidden','1');host.remove();});}"
    "setTimeout(update,800);"
    "setInterval(update,4000);"
    "})();"
    "</script></body>"
).encode("utf-8")


class InjectProfilerBadgeMiddleware:
    def __init__(
        self,
        app: starlette.types.ASGIApp | ASGI3Application,
        *args: object,
        **kwargs: object,
    ) -> None:
        if len(args) > 0 or len(kwargs) > 0:
            raise TypeError(
                "InjectProfilerBadgeMiddleware does not support positional or keyword "
                f"arguments, received {args}, {kwargs}"
            )
        if TYPE_CHECKING:
            app = cast(ASGI3Application, app)
        self.app = app

    async def __call__(
        self,
        scope: starlette.types.Scope | Scope,
        receive: starlette.types.Receive | ASGIReceiveCallable,
        send: starlette.types.Send | ASGISendCallable,
    ) -> None:
        if TYPE_CHECKING:
            scope = cast(Scope, scope)
            receive = cast(ASGIReceiveCallable, receive)
            send = cast(ASGISendCallable, send)

        if scope["type"] != "http" or scope["path"] != "/":
            return await self.app(scope, receive, send)

        def mangle_callback(body: bytes) -> tuple[bytes, bool]:
            if b"</body>" in body:
                return (body.replace(b"</body>", _PROFILER_BADGE_SNIPPET, 1), True)
            return (body, False)

        mangler = ResponseMangler(send, mangle_callback)
        await self.app(scope, receive, mangler.send)
