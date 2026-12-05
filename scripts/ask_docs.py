"""Ask one question against an ingested ME4 corpus via `scripts/ci_gate.py`."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import sys
from collections.abc import Iterator, Mapping
from datetime import date
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent

for _p in (REPO_ROOT / "src", REPO_ROOT / "pipeline" / "src", SCRIPTS_DIR):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

import ci_gate  # noqa: E402

DEFAULT_FLAGS = (
    "DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,"
    "DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_LOOP_SQL_DEDUP=1,"
    "DOC_READER_RETRY=1,DOC_QUOTE_NORM=1,DOC_INTENT_COMPARE=1,DOC_CONFLICT=1"
)
ANSWERERS = ("qwen", "gemini", "openrouter", "fake")
LANES = ("wholedoc", "legacy")

_DOC_BLOCK_RE = re.compile(
    r"<(?:untrusted_document|context)([^>]*)>(.*?)</(?:untrusted_document|context)>",
    re.DOTALL,
)
_ATTR_FILE_RE = re.compile(r'file="([^"]+)"')
_FILE_HEADER_RE = re.compile(r"^### FILE:\s*(.+?)\s*$", re.MULTILINE)
_QUESTION_LINE_RE = re.compile(r"^Question:\s*(.+)$", re.MULTILINE)
_PAGE_MARKER_RE = re.compile(r"^===\s*page\s+\d+\s*===$", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "per",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whose",
        "why",
        "with",
    }
)


def resolve_out(out_arg: str | Path) -> tuple[Path, Path]:
    """Resolve `--out` (directory or direct `.db` path) into `(db_path, corpus_dir)`."""
    raw = Path(out_arg).expanduser()
    if raw.is_dir() or (raw.suffix != ".db" and not raw.is_file()):
        db_path = raw / "corpus.db"
        base_dir = raw
    else:
        db_path = raw
        base_dir = raw.parent
    corpus_sub = base_dir / "corpus"
    corpus_dir = corpus_sub if corpus_sub.is_dir() else base_dir
    return db_path, corpus_dir


def resolve_flags(flags_arg: str | None) -> dict[str, str]:
    """Build the flag map from `DEFAULT_FLAGS` overlaid with `--flags`."""
    merged = ci_gate.parse_flags(DEFAULT_FLAGS)
    if flags_arg is not None and flags_arg.strip():
        merged.update(ci_gate.parse_flags(flags_arg))
    return merged


@contextlib.contextmanager
def _scoped_env(updates: Mapping[str, str]) -> Iterator[None]:
    """Temporarily apply `updates` to `os.environ`, restoring prior state on exit."""
    prior: dict[str, str | None] = {k: os.environ.get(k) for k in updates}
    try:
        for key, value in updates.items():
            os.environ[key] = value
        yield
    finally:
        for key, old in prior.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def _content_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in _TOKEN_RE.findall(text.lower())
        if (len(tok) >= 2 or tok.isdigit()) and tok not in _STOPWORDS
    }


def _extract_file_sections(user_content: str) -> list[tuple[str, str]]:
    """Extract `(file_name, text)` sections from `<untrusted_document>` or `<context>` blocks."""
    sections: list[tuple[str, str]] = []
    for attrs, raw_body in _DOC_BLOCK_RE.findall(user_content):
        body = raw_body.replace("&lt;", "<").replace("&gt;", ">")
        attr_match = _ATTR_FILE_RE.search(attrs)
        fallback_file = attr_match.group(1) if attr_match else "document"
        matches = list(_FILE_HEADER_RE.finditer(body))
        if not matches:
            sections.append((fallback_file, body))
            continue
        for idx, match in enumerate(matches):
            name = match.group(1).strip() or fallback_file
            start = match.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
            sections.append((name, body[start:end]))
    return sections


def _trim_quote_words(line: str, q_tokens: set[str], max_words: int = 24) -> str:
    """Return `line` or a <=24-word verbatim window around the first matched token."""
    words = line.split()
    if len(words) <= max_words:
        return line
    hit_idx = 0
    for idx, word in enumerate(words):
        if _content_tokens(word) & q_tokens:
            hit_idx = idx
            break
    start = max(0, min(hit_idx - max_words // 3, len(words) - max_words))
    return " ".join(words[start : start + max_words])


class FakeAskTransport:
    """Offline fake transport matching question tokens against `<untrusted_document>` lines."""

    def post(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        messages = payload.get("messages") or []
        system = ""
        user = ""
        for msg in messages:
            if not isinstance(msg, Mapping):
                continue
            role = str(msg.get("role") or "")
            if role == "system":
                system = str(msg.get("content") or "")
            elif role == "user":
                user = str(msg.get("content") or "")

        q_match = _QUESTION_LINE_RE.search(user)
        question = q_match.group(1).strip() if q_match else user.strip()
        q_tokens = _content_tokens(question)
        sections = _extract_file_sections(user)

        best_score: tuple[int, int, int, float] | None = None
        best_file = ""
        best_line = ""
        for file_name, text in sections:
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line or _PAGE_MARKER_RE.match(line):
                    continue
                if len(line.split()) < 2:
                    continue
                line_tokens = _content_tokens(line)
                hits = len(q_tokens & line_tokens)
                if hits <= 0:
                    continue
                score = (
                    hits,
                    0 if line.startswith("#") else 1,
                    1 if re.search(r"\d", line) else 0,
                    hits / max(len(line_tokens), 1),
                )
                if best_score is None or score > best_score:
                    best_score = score
                    best_file = file_name
                    best_line = line

        if best_score is None:
            reply: dict[str, Any] = {"status": "none", "answer": None}
        else:
            quote = _trim_quote_words(best_line, q_tokens)
            if "quotes: an array" in system or '"quotes"' in system:
                reply = {
                    "status": "answer",
                    "answer": best_line,
                    "quotes": [{"file": best_file, "quote": quote}],
                    "calc": None,
                }
            elif "quotes:" in system:
                reply = {
                    "status": "answer",
                    "answer": best_line,
                    "file": best_file,
                    "quotes": [quote],
                    "calc": None,
                }
            else:
                reply = {
                    "status": "answer",
                    "answer": best_line,
                    "file": best_file,
                    "pages": [],
                    "quote": quote,
                    "calc": None,
                    "web_question": None,
                }
        return {
            "choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0},
        }


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for `ask_docs.py`."""
    parser = argparse.ArgumentParser(
        prog="ask_docs.py",
        description="Ask a single question through the real ME4 document lane.",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Corpus directory (containing corpus.db) or direct path to a .db file",
    )
    parser.add_argument("--question", required=True, help="Question to ask")
    parser.add_argument(
        "--answerer",
        choices=ANSWERERS,
        default="qwen",
        help="Answerer backend (default: qwen)",
    )
    parser.add_argument(
        "--flags",
        default=None,
        help="Comma-separated KEY=VAL flags overriding the freeze defaults",
    )
    parser.add_argument(
        "--lane",
        choices=LANES,
        default=None,
        help="Document lane (default: from DOC_LANE flag, or wholedoc)",
    )
    parser.add_argument(
        "--budget-s",
        type=float,
        default=15.0,
        help="Per-question budget in seconds (default: 15.0)",
    )
    parser.add_argument(
        "--max-usd",
        type=float,
        default=None,
        help="Spend cap in USD (required for paid answerers: gemini, openrouter)",
    )
    parser.add_argument(
        "--today",
        default=date.today().isoformat(),
        help="Reference date YYYY-MM-DD (default: today)",
    )
    parser.add_argument(
        "--model",
        default=ci_gate.DEFAULT_MODEL,
        help=f"Relay model name (default: {ci_gate.DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--base-url",
        default=ci_gate.DEFAULT_BASE_URL,
        help=f"OpenAI-compatible relay base URL (default: {ci_gate.DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--ledger",
        default=str(ci_gate.DEFAULT_LEDGER),
        help=f"Spend ledger CSV path for paid answerers (default: {ci_gate.DEFAULT_LEDGER})",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    return parser


def _format_text_output(result: Mapping[str, Any]) -> str:
    spoken = str(result.get("spoken") or "").strip() or "(none)"
    status = str(result.get("status") or "error")
    files_list = [str(f) for f in (result.get("files") or []) if f]
    if not files_list and result.get("file"):
        files_list = [str(result["file"])]
    files_str = ", ".join(files_list) if files_list else "(none)"
    return "\n".join(
        [
            f"Answer: {spoken}",
            f"Status: {status}",
            f"Files: {files_str}",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `scripts/ask_docs.py`."""
    args = build_parser().parse_args(argv)

    if args.answerer in ci_gate.PAID_ANSWERERS and (args.max_usd is None or args.max_usd <= 0):
        print(
            f"error: --max-usd (> 0) is required when --answerer {args.answerer}",
            file=sys.stderr,
        )
        return 2

    try:
        flags_map = resolve_flags(args.flags)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    lane = args.lane or flags_map.get("DOC_LANE") or "wholedoc"
    if lane not in LANES:
        print(f"error: unsupported lane {lane!r} (expected one of {LANES})", file=sys.stderr)
        return 2

    db_path, corpus_dir = resolve_out(args.out)
    if not db_path.is_file():
        print(f"error: corpus DB not found: {db_path}", file=sys.stderr)
        return 2

    ledger: Any = None
    if args.answerer in ci_gate.PAID_ANSWERERS:
        sl_mod = ci_gate.load_spend_ledger_mod()
        ledger_model = (
            os.environ.get("CI_GATE_OR_MODEL") or ci_gate.DEFAULT_OR_MODEL
            if args.answerer == "openrouter"
            else "gemini"
        )
        ledger = sl_mod.SpendLedger(
            Path(args.ledger),
            tag=f"ask-docs-{lane}",
            backend=args.answerer,
            model=ledger_model,
        )

    multifile = ci_gate._flag_on(flags_map, "DOC_MULTIFILE")
    doc_loop = ci_gate._flag_on(flags_map, "DOC_LOOP")
    doc_bridge = ci_gate._flag_on(flags_map, "DOC_BRIDGE_HOP") and doc_loop
    doc_analyze_v2 = ci_gate._flag_on(flags_map, "DOC_ANALYZE_V2")
    doc_conflict = ci_gate._flag_on(flags_map, "DOC_CONFLICT")
    doc_sql_dedup = ci_gate._flag_on(flags_map, "DOC_LOOP_SQL_DEDUP")
    doc_export = ci_gate._flag_on(flags_map, "DOC_EXPORT")

    transport = FakeAskTransport() if args.answerer == "fake" else None
    gate_answerer = "qwen" if args.answerer == "fake" else args.answerer

    with _scoped_env(flags_map):
        ask_fn, guard = ci_gate._make_default_ask_fn(
            db_path=db_path,
            corpus_dir=corpus_dir,
            lane=lane,
            answerer=gate_answerer,
            max_usd=args.max_usd,
            ledger=ledger,
            model=args.model,
            base_url=args.base_url,
            today=args.today,
            budget_s=args.budget_s,
            transport=transport,
            multifile=multifile,
            doc_loop=doc_loop,
            doc_bridge=doc_bridge,
            doc_analyze_v2=doc_analyze_v2,
            doc_conflict=doc_conflict,
            doc_sql_dedup=doc_sql_dedup,
            doc_export=doc_export,
            outbox_dir=(db_path.parent / "outbox") if doc_export else None,
        )
        index_to_close = guard.pop("_index", None)
        try:
            row = {"id": "ask-1", "question": args.question}
            result = asyncio.run(ask_fn(row))
        finally:
            if index_to_close is not None and hasattr(index_to_close, "close"):
                index_to_close.close()

    if not result.get("files") and result.get("file"):
        result["files"] = [str(result["file"])]

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_text_output(result))

    return 1 if result.get("status") in ("error", "timeout") else 0


if __name__ == "__main__":
    raise SystemExit(main())
