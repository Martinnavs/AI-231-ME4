"""Responsive light/dark HTML renderers for the LAN outbox (ticket 442)."""

from __future__ import annotations

import html
import math
from collections.abc import Sequence
from typing import Any

_BASE_CSS = r"""
:root {
  color-scheme: light dark;
  --bg: #f6f8fa;
  --surface: #ffffff;
  --surface-alt: #f0f3f6;
  --border: #d8dee4;
  --text: #1f2328;
  --muted: #59636e;
  --accent: #0969da;
  --accent-hover: #eaeef2;
  --badge-html-bg: #ddf4ff;
  --badge-html-fg: #0969da;
  --badge-md-bg: #fbefff;
  --badge-md-fg: #8250df;
  --badge-csv-bg: #dafbe1;
  --badge-csv-fg: #1a7f37;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --surface: #161b22;
    --surface-alt: #21262d;
    --border: #30363d;
    --text: #e6edf3;
    --muted: #8b949e;
    --accent: #58a6ff;
    --accent-hover: #292e36;
    --badge-html-bg: #122d4f;
    --badge-html-fg: #79c0ff;
    --badge-md-bg: #2b1d42;
    --badge-md-fg: #d2a8ff;
    --badge-csv-bg: #122f1f;
    --badge-csv-fg: #56d364;
  }
}
* { box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  line-height: 1.55;
  color: var(--text);
  background: var(--bg);
  margin: 0;
  padding: 16px;
}
main {
  max-width: 820px;
  margin: 0 auto;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 20px 22px;
}
main.wide { max-width: 1040px; }
h1 { font-size: 1.3rem; margin: 0 0 8px; line-height: 1.3; }
h2 { font-size: 1.05rem; margin: 18px 0 6px; color: var(--text); }
.page-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}
.meta { font-size: 0.85rem; color: var(--muted); margin-bottom: 14px; }
.item-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 0.84rem;
  color: var(--muted);
}
.rel-time:not(:empty)::before { content: "\00b7\00a0"; }
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin: 12px 0 10px;
}
#outbox-search {
  flex: 1 1 240px;
  min-width: 0;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-alt);
  color: var(--text);
  font-size: 0.95rem;
}
#outbox-search:focus { outline: 2px solid var(--accent); outline-offset: 1px; }
.toolbar-meta {
  display: flex;
  gap: 10px;
  align-items: center;
  font-size: 0.82rem;
  color: var(--muted);
}
.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.badge-html { background: var(--badge-html-bg); color: var(--badge-html-fg); }
.badge-md { background: var(--badge-md-bg); color: var(--badge-md-fg); }
.badge-csv { background: var(--badge-csv-bg); color: var(--badge-csv-fg); }
.badges { display: inline-flex; gap: 6px; align-items: center; margin-bottom: 10px; }
.answer {
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 14px;
  font-size: 0.95rem;
  margin-bottom: 10px;
}
ul.items { list-style: none; padding: 0; margin: 10px 0 0; }
li.item { border-top: 1px solid var(--border); padding: 14px 0; }
li.item:first-child { border-top: 0; }
li.item[hidden] { display: none; }
.q { font-weight: 600; margin: 6px 0 10px; word-break: break-word; }
.links { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
a.btn {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  color: var(--accent);
  text-decoration: none;
  font-size: 0.88rem;
  font-weight: 500;
}
a.btn:hover { background: var(--accent-hover); }
.sources { font-size: 0.9rem; color: var(--muted); word-break: break-word; }
.empty-msg { font-size: 0.9rem; color: var(--muted); padding: 12px 0; }
@media (max-width: 600px) {
  body { padding: 8px; }
  main { padding: 14px; border-radius: 8px; }
  .links a.btn { flex: 1 1 auto; text-align: center; }
}
""".strip()

_TABLE_CSS = r"""
.table-wrap {
  overflow-x: auto;
  margin-top: 12px;
  border: 1px solid var(--border);
  border-radius: 8px;
}
table { border-collapse: collapse; width: 100%; font-size: 0.9rem; }
th, td {
  border-bottom: 1px solid var(--border);
  border-right: 1px solid var(--border);
  padding: 7px 10px;
  text-align: left;
  vertical-align: top;
}
th:last-child, td:last-child { border-right: 0; }
tr:last-child td { border-bottom: 0; }
th { background: var(--surface-alt); font-weight: 600; white-space: nowrap; }
tr:nth-child(even) td { background: var(--surface-alt); }
""".strip()

_INDEX_JS = r"""
(function () {
  var searchInput = document.getElementById("outbox-search");
  var listEl = document.getElementById("outbox-list");
  var countEl = document.getElementById("outbox-count");
  var emptyEl = document.getElementById("outbox-empty");
  var refreshEl = document.getElementById("refresh-status");
  var items = listEl ? Array.prototype.slice.call(listEl.querySelectorAll("li.item")) : [];
  var REFRESH_MS = 15000;
  var refreshTimer = null;

  function formatRelTime(ms, nowMs) {
    var diffSec = Math.max(0, Math.floor((nowMs - ms) / 1000));
    if (diffSec < 45) return "just now";
    var mins = Math.floor(diffSec / 60);
    if (mins < 60) return mins + "m ago";
    var hrs = Math.floor(mins / 60);
    if (hrs < 24) return hrs + "h ago";
    var days = Math.floor(hrs / 24);
    return days + "d ago";
  }

  function parseTimeMs(el) {
    var raw = el.getAttribute("data-mtime-ms");
    if (raw) {
      var n = Number(raw);
      if (Number.isFinite(n) && n > 0) return n;
    }
    var ts = el.getAttribute("data-ts") || "";
    var iso = ts.replace(/^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2}).*$/, "$1T$2");
    var parsed = Date.parse(iso);
    return Number.isFinite(parsed) ? parsed : NaN;
  }

  function updateRelTimes() {
    var nowMs = Date.now();
    var nodes = document.querySelectorAll(".rel-time");
    for (var i = 0; i < nodes.length; i++) {
      var ms = parseTimeMs(nodes[i]);
      nodes[i].textContent = Number.isFinite(ms) ? formatRelTime(ms, nowMs) : "";
    }
  }

  function scheduleRefresh() {
    if (refreshTimer !== null) {
      clearTimeout(refreshTimer);
      refreshTimer = null;
    }
    var q = searchInput ? searchInput.value.trim() : "";
    if (q) {
      if (refreshEl) refreshEl.textContent = "Paused while filtering";
      return;
    }
    if (refreshEl) refreshEl.textContent = "Auto-refresh: 15s";
    refreshTimer = setTimeout(function () {
      if (!searchInput || !searchInput.value.trim()) {
        window.location.reload();
      }
    }, REFRESH_MS);
  }

  function applyFilter() {
    var raw = searchInput ? searchInput.value.trim().toLowerCase() : "";
    var tokens = raw ? raw.split(/\s+/) : [];
    var shown = 0;
    for (var i = 0; i < items.length; i++) {
      var item = items[i];
      var hay = (item.getAttribute("data-search") || item.textContent || "").toLowerCase();
      var ok = true;
      for (var j = 0; j < tokens.length; j++) {
        if (hay.indexOf(tokens[j]) === -1) {
          ok = false;
          break;
        }
      }
      item.hidden = !ok;
      if (ok) shown++;
    }
    if (countEl) {
      if (tokens.length > 0) {
        countEl.textContent = shown + " of " + items.length;
      } else {
        countEl.textContent = items.length + (items.length === 1 ? " item" : " items");
      }
    }
    if (emptyEl) {
      emptyEl.hidden = !(items.length > 0 && shown === 0);
    }
    scheduleRefresh();
  }

  if (searchInput) {
    searchInput.addEventListener("input", applyFilter);
  }
  updateRelTimes();
  setInterval(updateRelTimes, 15000);
  applyFilter();
})();
""".strip()


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _html_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and not math.isfinite(val):
        return ""
    return _esc(str(val))


def _entry_mtime_ms(entry: Any) -> str:
    mtime_ns = getattr(entry, "mtime_ns", None)
    if isinstance(mtime_ns, int) and not isinstance(mtime_ns, bool) and mtime_ns > 0:
        return str(mtime_ns // 1_000_000)
    return ""


def render_index_html(entries: Sequence[Any]) -> str:
    """Render the self-contained, responsive outbox index page (newest first)."""
    total = len(entries)
    count_label = f"{total} item" if total == 1 else f"{total} items"
    if entries:
        rows: list[str] = []
        for entry in entries:
            name = str(getattr(entry, "name", "") or "")
            timestamp = str(getattr(entry, "timestamp", "") or "")
            question = str(getattr(entry, "question", "") or "")
            raw_ext = str(getattr(entry, "data_ext", "md") or "md").strip().lower()
            data_ext = "csv" if raw_ext == "csv" else "md"
            data_label = "CSV" if data_ext == "csv" else "Markdown"
            data_badge = "CSV" if data_ext == "csv" else "MD"
            html_name = f"{name}.html"
            data_name = f"{name}.{data_ext}"
            mtime_ms = _entry_mtime_ms(entry)
            search_blob = f"{question} {timestamp} {name} html {data_ext}".lower()
            rows.append(
                f'<li class="item" data-search="{_esc(search_blob)}">'
                '<div class="item-meta">'
                f'<span class="ts">{_esc(timestamp)}</span>'
                f'<span class="rel-time" data-ts="{_esc(timestamp)}" '
                f'data-mtime-ms="{_esc(mtime_ms)}"></span>'
                '<span class="badge badge-html">HTML</span>'
                f'<span class="badge badge-{data_ext}">{data_badge}</span>'
                "</div>"
                f'<div class="q">{_esc(question)}</div>'
                '<div class="links">'
                f'<a class="btn" href="{_esc(html_name)}" download="{_esc(html_name)}">HTML</a>'
                f'<a class="btn" href="{_esc(data_name)}" download="{_esc(data_name)}">'
                f"{data_label}</a>"
                "</div>"
                "</li>"
            )
        list_html = (
            f'<ul id="outbox-list" class="items">{"".join(rows)}</ul>\n'
            '<p id="outbox-empty" class="empty-msg" hidden>No matching items.</p>'
        )
    else:
        list_html = '<p class="meta">No answers published yet.</p>'

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<noscript><meta http-equiv="refresh" content="15"></noscript>\n'
        "<title>Outbox Answers</title>\n"
        f"<style>{_BASE_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        '<div class="page-head">\n'
        "<h1>Outbox Answers</h1>\n"
        '<div class="toolbar-meta">'
        f'<span id="outbox-count">{count_label}</span>'
        '<span id="refresh-status" data-refresh-ms="15000">Auto-refresh: 15s</span>'
        "</div>\n"
        "</div>\n"
        '<div class="toolbar">\n'
        '<input type="search" id="outbox-search" '
        'placeholder="Search questions, dates, files, md, csv..." '
        'aria-label="Search outbox items" autocomplete="off">\n'
        "</div>\n"
        f"{list_html}\n"
        "</main>\n"
        f"<script defer>{_INDEX_JS}</script>\n"
        "</body>\n"
        "</html>\n"
    )


def render_item_html(
    question: str,
    spoken: str,
    answer: str,
    sections: Sequence[str],
    sources: Sequence[str],
    kind: str,
    timestamp: str,
    md_filename: str,
) -> str:
    """Render a self-contained HTML page for a Markdown outbox answer."""
    clean_sections = [str(s).strip() for s in sections if str(s).strip()]
    sec_html = ""
    if clean_sections:
        blocks = "".join(f'<div class="answer">{_esc(sec)}</div>' for sec in clean_sections)
        sec_html = f"<h2>Details</h2>{blocks}"
    sources_text = ", ".join(str(s) for s in sources) if sources else "none"
    title_text = question or "Answer"
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(title_text)}</title>\n"
        f"<style>{_BASE_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        '<div class="links">'
        '<a class="btn" href="index.html">Back to list</a>'
        f'<a class="btn" href="{_esc(md_filename)}" download="{_esc(md_filename)}">'
        "Download Markdown</a>"
        "</div>\n"
        '<div class="badges">'
        '<span class="badge badge-html">HTML</span>'
        '<span class="badge badge-md">MD</span>'
        "</div>\n"
        f"<h1>{_esc(title_text)}</h1>\n"
        f'<div class="meta">{_esc(timestamp)} &middot; {_esc(kind)}</div>\n'
        f"<h2>Headline</h2>\n<p>{_esc(spoken)}</p>\n"
        f'<h2>Full Answer</h2>\n<div class="answer">{_esc(answer)}</div>\n'
        f"{sec_html}\n"
        f'<h2>Sources</h2>\n<p class="sources">{_esc(sources_text)}</p>\n'
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def render_table_html(
    title: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    note: str,
    timestamp: str,
    csv_filename: str,
) -> str:
    """Render a self-contained HTML page containing the escaped table and CSV download."""
    th_html = "".join(f"<th>{_html_cell(col)}</th>" for col in columns)
    body_rows: list[str] = []
    for row in rows:
        td_html = "".join(f"<td>{_html_cell(val)}</td>" for val in row)
        body_rows.append(f"<tr>{td_html}</tr>")
    note_html = f'<p class="sources">{_esc(note)}</p>\n' if note else ""
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(title)}</title>\n"
        f"<style>{_BASE_CSS}{_TABLE_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '<main class="wide">\n'
        '<div class="links">'
        '<a class="btn" href="index.html">Back to list</a>'
        f'<a class="btn" href="{_esc(csv_filename)}" download="{_esc(csv_filename)}">'
        "Download CSV</a>"
        "</div>\n"
        '<div class="badges">'
        '<span class="badge badge-html">HTML</span>'
        '<span class="badge badge-csv">CSV</span>'
        "</div>\n"
        f"<h1>{_esc(title)}</h1>\n"
        f'<div class="meta">{_esc(timestamp)} &middot; {len(rows)} rows</div>\n'
        f"{note_html}"
        '<div class="table-wrap">\n'
        f"<table><thead><tr>{th_html}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody></table>\n"
        "</div>\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )
