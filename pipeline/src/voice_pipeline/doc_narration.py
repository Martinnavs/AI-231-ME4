"""Honest step narration for the wholedoc document lane (ticket 290).

A wholedoc turn takes 1.5 s (one read) to 5 s or more (a verify or second-file
step); the dead air in that window is the problem. This module speaks short,
TRUE lines about the step that is actually running, only while the work is
still running, and drops them the moment the answer arrives first:

- line 1 (kind ``"check"``) at ``FIRST_LINE_S``: "Checking <title>.", where
  ``<title>`` is the cleaned file title from the file card (``FileCard.title``;
  fall back to the file stem, and to "your documents" when the title is empty
  or hash-like). No model call.
- line 2 only when a real step event arrives after line 1 and the work is
  still running: a fixed table keyed by event kind (``second_file`` /
  ``verify`` / ``compute``), 3 phrasings per kind, rotated by a per-session
  counter (deterministic given the counter) so the same line does not repeat
  every turn.

Usage (documented choice: ``run`` wraps the turn's awaitable; there is no
context manager)::

    result = await Narrator(card=server.file_card).run(
        read_documents(...),          # the lane's awaitable (the work)
        on_say,                       # the turn's flushed say callback
        events,                       # asyncio.Queue of (t_s, kind[, detail])
    )

One ``Narrator`` per session (one per ``AgentServer``): the phrasing counter
persists across turns. ``run`` returns the work's result and propagates its
exceptions. A line is never spoken if the answer is ready (the work
finished), never states a fact about the content, and never overlaps:
``on_say`` calls are serialised on an ``asyncio.Lock`` (the server's
``on_say`` has no shared queue discipline), and a line is dropped when the
answer arrives before it starts. When the work finishes, the pending
narration tasks are cancelled and awaited; exceptions in ``on_say`` are
swallowed and logged - narration must never break the answer.

The pure function :func:`schedule` replays the same rule against a measured
duration and the measured events - the bench (``scripts/bench_mmlongdoc.py``)
uses it to simulate the narration of a turn that was already answered.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, TypeVar

T = TypeVar("T")

_logger = logging.getLogger(__name__)

#: At most this many lines per turn (line 1 + one step line).
MAX_LINES = 2
#: Line 1 is spoken at this many seconds after the work started, if it is
#: still running.
FIRST_LINE_S = 1.2
#: The fallback display title when no card title or file stem is usable.
FALLBACK_TITLE = "your documents"
#: The kind recorded for line 1 (the turn trace's ``narration_lines``).
KIND_FIRST = "check"
#: The (unspeakable) step event the reader fires when the retrieval has
#: resolved which file the lane reads (detail carries the file's rel_key).
KIND_FILE = "file"

#: A step event queued by the lane's progress callback: ``(t_s, kind)`` or
#: ``(t_s, kind, detail)`` with ``t_s`` from the turn's start.
Event = tuple[float, str] | tuple[float, str, Mapping[str, Any]]

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_HEX_CHARS = frozenset("0123456789abcdef")
_DOC_SUFFIXES = frozenset(
    {
        ".pdf",
        ".txt",
        ".text",
        ".csv",
        ".tsv",
        ".xlsx",
        ".xls",
        ".docx",
        ".doc",
        ".pptx",
        ".ppt",
        ".html",
        ".htm",
        ".md",
        ".epub",
        ".odt",
        ".json",
    }
)


def _bare(name: str | None) -> str:
    """The name stripped of a document suffix (``report.pdf`` -> ``report``)."""
    s = (name or "").strip()
    lower = s.lower()
    for suf in _DOC_SUFFIXES:
        if lower.endswith(suf):
            return s[: -len(suf)]
    return s


def hash_like(name: str | None) -> bool:
    """True for hash-like names (no human-readable title): a UUID, or 12+ chars
    of pure hex (a sha/md5 fragment). An empty name is hash-like too."""
    s = _bare(name).lower()
    if not s:
        return True
    if _UUID_RE.match(s):
        return True
    return len(s) >= 12 and all(c in _HEX_CHARS for c in s)


def clean_title(card_title: str | None = None, file_name: str | None = None) -> str:
    """The display title for a narration line: the file card's title when it is
    non-empty and not hash-like; else the file stem (document suffix stripped)
    when it is non-empty and not hash-like; else ``FALLBACK_TITLE``."""
    for candidate in (card_title, file_name):
        s = _bare(candidate)
        if s and not hash_like(s):
            return s
    return FALLBACK_TITLE


#: The fixed step-line table (line 2): the step-event kind of a step that
#: actually runs maps to 3 phrasings, rotated by the per-session counter
#: (see :func:`step_line_text`). No line states a fact about the content, and
#: none contains a digit (the inserted title is the file's own name, never
#: document content).
STEP_LINES: dict[str, tuple[str, str, str]] = {
    "second_file": (
        "That wasn't in the first one, trying {title}.",
        "Not in the first file; checking {title}.",
        "The first one doesn't have it; trying {title}.",
    ),
    "verify": (
        "Let me check that number against the page.",
        "Checking that number against the page.",
        "Let me verify that against the page.",
    ),
    "compute": (
        "Working that out.",
        "Let me work that out.",
        "Doing the math on that.",
    ),
}


def step_line_text(kind: str, counter: int, title: str) -> str | None:
    """Line 2's text for an event ``kind`` and the session ``counter``: the
    fixed table's phrasing ``counter % 3`` (deterministic given the counter);
    ``None`` for a kind with no line (e.g. the "file" event)."""
    phrasings = STEP_LINES.get(kind)
    if phrasings is None:
        return None
    return phrasings[counter % len(phrasings)].format(title=clean_title(title))


def schedule(duration_s: float, events: Sequence[tuple[float, str]]) -> list[tuple[float, str]]:
    """The narration lines that would be spoken for a turn that ran
    ``duration_s`` seconds with step events ``events = [(t_s, kind), ...]``
    measured from the same start as ``duration_s``:

    - the first line (kind ``KIND_FIRST``) at ``FIRST_LINE_S``, only if the
      work was still running then (``duration_s > FIRST_LINE_S``);
    - one step line: the first known-kind event that arrived after line 1
      (``t > FIRST_LINE_S``) and before the work finished
      (``t < duration_s``);
    - at most ``MAX_LINES`` lines in total.

    Pure (no clock, no I/O): the bench replays the measured events against
    the measured duration, and the live :class:`Narrator` is the same rule on
    the real clock. Kinds not in ``STEP_LINES`` (the "file" event) are
    recorded but never spoken.
    """
    out: list[tuple[float, str]] = []
    if duration_s > FIRST_LINE_S:
        out.append((FIRST_LINE_S, KIND_FIRST))
    for t, kind in sorted(events, key=lambda e: float(e[0])):
        if len(out) >= MAX_LINES:
            break
        if kind not in STEP_LINES or t <= FIRST_LINE_S or t >= duration_s:
            continue
        out.append((t, kind))
        break
    return out


class Narrator:
    """Honest step narration for one session's wholedoc turns.

    ``title``: a static display title (it passes through :func:`clean_title`),
    or ``None`` to resolve it from the ``"file"`` progress event (the file the
    retrieval picked) via ``card`` - a ``rel_key -> file card mapping`` lookup
    such as ``AgentServer.file_card``. Hash-like titles and stems fall back to
    ``FALLBACK_TITLE`` either way.

    ``say_lock``: the lock serialising the ``on_say`` calls (the server has no
    shared say queue; a private one is created when ``None``). The phrasing
    counter is per-session: keep ONE Narrator per server so line 2's phrasing
    rotates from turn to turn.
    """

    def __init__(
        self,
        title: str | None = None,
        card: Callable[[str], Mapping[str, Any] | None] | None = None,
        say_lock: asyncio.Lock | None = None,
    ) -> None:
        self._static_title: str | None = clean_title(title) if title is not None else None
        self._card = card
        self._say_lock = say_lock if say_lock is not None else asyncio.Lock()
        self._file_title: str | None = None  # set by the "file" progress event
        self._counter = 0  # per-session phrasing counter (persists across runs)
        # this run's state (reset by each run()):
        self.lines: list[tuple[float, str]] = []  # spoken lines: (t_s from start, kind)
        self.t_answer_s: float | None = None  # the work's duration, s from run() start

    @property
    def title(self) -> str:
        """The display title now: the retrieval's file title once the "file"
        event has arrived, else the static title, else the fallback."""
        if self._file_title is not None:
            return self._file_title
        if self._static_title is not None:
            return self._static_title
        return FALLBACK_TITLE

    @property
    def t_first_audio_s(self) -> float | None:
        """First narration time or the answer time, whichever is first (``None``
        before the run finishes; the answer time when no line was spoken)."""
        if self.t_answer_s is None:
            return None
        first = self.lines[0][0] if self.lines else self.t_answer_s
        return round(min(first, self.t_answer_s), 3)

    async def run(
        self,
        work: Awaitable[T],
        on_say: Callable[[str], Awaitable[None]],
        events: asyncio.Queue[Event] | None = None,
    ) -> T:
        """Start ``work`` and narrate it: line 1 at ``FIRST_LINE_S`` if the work
        is still running, plus at most one step line from ``events`` (the
        ``(t_s, kind[, detail])`` queue, times from the turn's start). Returns
        the work's result (propagating its exceptions). Pending narration tasks
        are cancelled and awaited when the work finishes; exceptions in
        ``on_say`` are swallowed and logged."""
        t0 = time.perf_counter()
        self.lines = []
        self.t_answer_s = None
        work_task = asyncio.ensure_future(work)
        line_tasks = [asyncio.create_task(self._first_line(work_task, on_say, t0))]
        if events is not None:
            line_tasks.append(asyncio.create_task(self._step_lines(work_task, on_say, events, t0)))
        try:
            result = await work_task
        except BaseException:
            # the turn is over (the work raised, or this run was cancelled): if
            # we were cancelled, take the work with us, and drop the lines
            work_task.cancel()
            with contextlib.suppress(BaseException):
                await work_task
            raise
        else:
            self.t_answer_s = round(time.perf_counter() - t0, 3)
        finally:
            for task in line_tasks:
                task.cancel()
            for task in line_tasks:
                with contextlib.suppress(BaseException):
                    await task
        return result

    def _title_from_detail(self, detail: Mapping[str, Any] | None) -> str | None:
        """The display title carried by an event's detail (a "title" or a
        "file" rel_key resolved through the card); ``None`` when it carries
        none."""
        if not detail:
            return None
        title = detail.get("title")
        if isinstance(title, str) and title.strip():
            return clean_title(title)
        file_ = detail.get("file")
        if isinstance(file_, str) and file_.strip():
            card_title: str | None = None
            if self._card is not None:
                try:
                    card = self._card(file_)
                except Exception:
                    _logger.exception("narration card lookup failed (file=%s)", file_)
                    card = None
                if isinstance(card, Mapping):
                    ct = card.get("title")
                    if isinstance(ct, str):
                        card_title = ct
            return clean_title(card_title, file_)
        return None

    async def _speak(
        self,
        kind: str,
        text: str,
        on_say: Callable[[str], Awaitable[None]],
        work_task: asyncio.Task[object],
        t0: float,
    ) -> None:
        """Speak one line under the say lock: dropped when the answer is ready
        before it starts; counted (and the counter advanced) when it starts."""
        try:
            async with self._say_lock:
                if work_task.done():
                    return  # the answer arrived before this line started
                self._counter += 1
                self.lines.append((round(time.perf_counter() - t0, 3), kind))
                await on_say(text)
        except asyncio.CancelledError:
            raise
        except Exception:
            _logger.exception("narration line failed (kind=%s); the answer is untouched", kind)

    async def _first_line(
        self, work_task: asyncio.Task[object], on_say: Callable[[str], Awaitable[None]], t0: float
    ) -> None:
        try:
            await asyncio.sleep(FIRST_LINE_S)
        except asyncio.CancelledError:
            return
        if work_task.done():
            return  # the answer is ready: nothing is said
        await self._speak(KIND_FIRST, f"Checking {self.title}.", on_say, work_task, t0)

    async def _step_lines(
        self,
        work_task: asyncio.Task[object],
        on_say: Callable[[str], Awaitable[None]],
        events: asyncio.Queue[Event],
        t0: float,
    ) -> None:
        """Line 2: one step line from the queue. The "file" event (which file
        the retrieval picked) only updates the title; a step-kind event is
        spoken only when it arrived after line 1's slot and the work is still
        running, and only while fewer than MAX_LINES lines were spoken."""
        try:
            while True:
                if work_task.done() or len(self.lines) >= MAX_LINES:
                    return
                try:
                    item = await asyncio.wait_for(events.get(), timeout=0.1)
                except TimeoutError:
                    continue
                t = float(item[0])
                kind = str(item[1])
                detail = item[2] if len(item) > 2 else {}
                if kind == KIND_FILE:
                    title = self._title_from_detail(detail)
                    if title is not None:
                        self._file_title = title
                    continue
                if t <= FIRST_LINE_S:
                    continue  # arrived before line 1: line 1 is the honest line
                text = step_line_text(kind, self._counter, self._step_title(detail))
                if text is None:
                    continue
                await self._speak(kind, text, on_say, work_task, t0)
        except asyncio.CancelledError:
            return

    def _step_title(self, detail: Mapping[str, Any] | None) -> str:
        """The title a step line names (the second_file event's own file when it
        carries one), else the turn's display title."""
        title = self._title_from_detail(detail)
        return title if title is not None else self.title
