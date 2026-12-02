"""Ticket 334: the append-only spend ledger for the paid Gemini baseline runs.

The runner (``scripts/bench_baselines.py --backend gemini``) appends ONE CSV
line per paid call to ``out/spend_ledger.csv``:

    timestamp, tag, backend, model, prompt_tokens, output_tokens, est_usd

``output_tokens`` includes the thinking tokens whenever the usage metadata
carries them (they bill as output); the wholedoc reader makes ONE call per
question and the reply is bounded by ``max_output_tokens``, so a looping
response cannot push a line's est_usd past the bound. ``est_usd`` prices the
call at the UNVERIFIED prices below - an estimate for the spend cap, not a
billing report.

The ledger is APPEND-ONLY: it never rewrites or truncates the file, and its
total carries over between invocations - the runner's pre-call check
(``remaining(cap)`` / ``fits``) therefore bounds the benchmark's TOTAL spend,
not just one process's. A torn final line (a crash mid-write) is skipped on
read with a note; any other malformed line refuses the run (an unreadable
ledger must never silently under-count spend).
"""

from __future__ import annotations

import csv
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

#: UNVERIFIED prices, set conservatively (Flash-Lite-class list prices): the
#: est_usd in this ledger is an estimate for the spend cap, not a billing
#: report. The ticket 320 bench's Gemini cap used the same values.
PRICE_USD_PER_M_IN = 0.30  # UNVERIFIED
PRICE_USD_PER_M_OUT = 2.50  # UNVERIFIED

CSV_FIELDS = (
    "timestamp",
    "tag",
    "backend",
    "model",
    "prompt_tokens",
    "output_tokens",
    "est_usd",
)


def estimate_usd(prompt_tokens: float | int, output_tokens: float | int = 0) -> float:
    """est_usd for a call's (prompt_tokens, output_tokens) at the UNVERIFIED
    prices (per million tokens)."""
    return (prompt_tokens * PRICE_USD_PER_M_IN + output_tokens * PRICE_USD_PER_M_OUT) / 1e6


class SpendLedger:
    """One shared ledger file (``out/spend_ledger.csv`` by default). Every paid
    call appends one line (``record``); ``total_usd``/``remaining``/``fits``
    read the whole file, so state carries over between invocations."""

    def __init__(self, path: Path, tag: str, backend: str, model: str) -> None:
        self.path = Path(path)
        self.tag = tag
        self.backend = backend
        self.model = model
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists() or self.path.stat().st_size == 0:
            with self.path.open("a", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(CSV_FIELDS)

    def rows(self) -> list[dict[str, str]]:
        """The ledger's lines (header skipped). A torn FINAL line is skipped
        with a note (a crash mid-write); any other malformed line raises."""
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8", newline="") as fh:
            lines = list(csv.reader(fh))
        start = 1 if lines and lines[0] and lines[0][0] == CSV_FIELDS[0] else 0
        body = lines[start:]
        out: list[dict[str, str]] = []
        for idx, line in enumerate(body):
            if not line or not any(str(f).strip() for f in line):
                continue
            if len(line) != len(CSV_FIELDS):
                if idx == len(body) - 1:
                    print(
                        f"spend ledger {self.path}: skipping torn final line {line!r}",
                        file=sys.stderr,
                    )
                    continue
                raise RuntimeError(
                    f"spend ledger {self.path}: malformed line {line!r} "
                    f"(expected {len(CSV_FIELDS)} columns)"
                )
            rec: dict[str, str] = dict(zip(CSV_FIELDS, (str(f) for f in line), strict=True))
            try:
                int(rec["prompt_tokens"])
                int(rec["output_tokens"])
                float(rec["est_usd"])
            except ValueError as exc:
                raise RuntimeError(f"spend ledger {self.path}: malformed line {line!r}") from exc
            out.append(rec)
        return out

    def total_usd(self) -> float:
        """The ledger's est_usd total (the spend already committed)."""
        return sum(float(r["est_usd"]) for r in self.rows())

    def remaining(self, cap_usd: float) -> float:
        """``cap_usd`` minus the ledger total (negative when the cap is passed)."""
        return cap_usd - self.total_usd()

    def fits(self, est_input_tokens: float | int, cap_usd: float) -> bool:
        """The pre-call check: would a call whose INPUT costs est_input_tokens
        at the input price keep the ledger total within cap_usd?"""
        return self.total_usd() + estimate_usd(est_input_tokens) <= cap_usd

    def record(self, prompt_tokens: int, output_tokens: int) -> dict[str, Any]:
        """Append ONE call (append-only: never rewrites earlier lines).
        ``output_tokens`` includes the thinking tokens when the usage metadata
        carried them. Returns the recorded row."""
        row: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "tag": self.tag,
            "backend": self.backend,
            "model": self.model,
            "prompt_tokens": int(prompt_tokens),
            "output_tokens": int(output_tokens),
            "est_usd": round(estimate_usd(prompt_tokens, output_tokens), 6),
        }
        with self.path.open("a", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerow([row[f] for f in CSV_FIELDS])
        return row
