"""Ticket 334: fake-client tests for the spend-capped Gemini backend.

Everything here runs OFFLINE with FAKE clients - no Gemini call, no key, no
spend:

- the production request builder (``ask_documents.gemini_json_request``) is a
  fake that records the factory and per-call arguments;
- the wholedoc reader (``doc_reader.read_documents``) is a fake that mirrors
  the REAL reader's call contract (the thinking selection, the
  ``max_output_tokens`` pass-through, the wall-clock wait, and the exception
  swallow into a status-'error' result) - a dedicated test pins the mirror to
  the real ``doc_reader.py`` source so it cannot drift;
- the corpus index is a fake ``DbIndex``.

Covered (per the ticket): the est_usd arithmetic at the UNVERIFIED prices, the
append-only ledger (earlier lines never rewritten; the total carries over
between invocations; a torn final line is skipped, any other malformed line
refuses), the pre-call cap REFUSAL (the first call that would exceed the cap
never reaches the model; the ledger carry-over refuses the very first call of
a second invocation), the clean stop ('stopped at cap', partial results
written, resumable: done ids are skipped), the thinking LOW vs MEDIUM
selection (MEDIUM on a calc cue, the reader's per-call values) and
max_output_tokens=1500 passed to the production request, per-row token
attribution, the wholedoc-only / --max-usd-required CLI validation, and that
nothing is read from environment keys by the gemini path (no keyring import,
no env key in any artifact).
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import importlib.util
import json
import re
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
READER_SRC = REPO / "pipeline" / "src" / "voice_pipeline" / "doc_reader.py"

_SPEC = importlib.util.spec_from_file_location(
    "bench_baselines_334_test", REPO / "scripts" / "bench_baselines.py"
)
assert _SPEC and _SPEC.loader
bb = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_baselines_334_test"] = bb
_SPEC.loader.exec_module(bb)

# the SAME ledger module instance the wiring uses (bb.load_spend_ledger)
sl = bb.load_spend_ledger()

# --- the fake client / lane fakes ---------------------------------------------------
FAKE_READER_SYSTEM = "FAKE-READER-SYSTEM"
FAKE_READER_SCHEMA = {"type": "object"}
#: the real reader's calc-cue list (the ticket 280 closed list); the mirror
#: test below pins this to the real _CALC_CUE_RE in doc_reader.py
_CALC_CUE_PAT = r"\b(?:ratio|percent|change|difference|average|total|per|margin|turnover|growth)\b"
#: the question the integration run answers (NO calc cue: the plain-LOW path)
RUN_QUESTION = "what is the reported figure for 2025"
#: the fake client's reply: 6000 chars = 1500 tokens at chars/4 - exactly
#: READER_MAX_OUTPUT_TOKENS (the production builder bounds the output there)
FAKE_REPLY = "z" * 6000


def _reader_consts() -> dict[str, Any]:
    """The real reader's constants, read off doc_reader.py via ast (no import:
    the main venv cannot import it - the pipecat/mcp version clash)."""
    tree = ast.parse(READER_SRC.read_text(encoding="utf-8"))
    out: dict[str, Any] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id
            in ("READER_THINKING", "READER_THINKING_CALC", "READER_MAX_OUTPUT_TOKENS")
        ):
            out[node.targets[0].id] = ast.literal_eval(node.value)
    return out


def _reader_calc_pattern() -> str:
    tree = ast.parse(READER_SRC.read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "_CALC_CUE_RE"
        ):
            return node.value.args[0].value  # type: ignore[attr-defined]
    raise RuntimeError("_CALC_CUE_RE not found in doc_reader.py")


def test_fake_reader_mirrors_the_real_reader_contract() -> None:
    """The fake read_documents below mirrors the REAL reader's call contract;
    this pins the mirror to doc_reader.py so it cannot drift (the real module
    is not importable in this venv, so the contract is checked from source)."""
    consts = _reader_consts()
    assert consts == {
        "READER_THINKING": "LOW",
        "READER_THINKING_CALC": "MEDIUM",
        "READER_MAX_OUTPUT_TOKENS": 1500,
    }
    assert _reader_calc_pattern() == _CALC_CUE_PAT
    src = READER_SRC.read_text(encoding="utf-8")
    # the thinking selection (LOW by default, MEDIUM on a calc cue)
    assert re.search(
        r"thinking\s*=\s*READER_THINKING_CALC\s+if\s+calc_cue\(question\)\s+else\s+READER_THINKING",
        src,
    )
    # the per-call max_output_tokens and the exception swallow around the call
    assert "max_output_tokens=READER_MAX_OUTPUT_TOKENS" in src
    assert "except TimeoutError" in src and "except Exception" in src


def _stub_module(name: str, **attrs: Any) -> types.ModuleType:
    """A sys.modules stub (setattr: pyright-safe for arbitrary attributes)."""
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


def _make_fake_ask_documents(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The fake production request builder (the ticket 320 stub pattern):
    records the factory args and every per-call; returns FAKE_REPLY."""
    state: dict[str, Any] = {"factory": None, "calls": []}

    async def fake_inner(
        system: str,
        content: str,
        schema: Any = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        assert "api_key" not in (thinking, max_output_tokens)  # the key never travels here
        state["calls"].append(
            {
                "system": system,
                "content": content,
                "schema": schema,
                "thinking": thinking,
                "max_output_tokens": max_output_tokens,
            }
        )
        return FAKE_REPLY

    async def fake_gemini_json_request(*args: Any, **kwargs: Any) -> Any:
        state["factory"] = {"args": args, "kwargs": kwargs}
        return fake_inner

    stub = _stub_module(
        "voice_pipeline.ask_documents",
        MODEL="gemini-fake-model",
        gemini_json_request=fake_gemini_json_request,
        ask_documents=SimpleNamespace(name="fake-ask_documents"),
    )
    monkeypatch.setitem(sys.modules, "voice_pipeline.ask_documents", stub)
    return state


def _make_fake_doc_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[types.ModuleType, dict[str, Any]]:
    """The fake wholedoc reader: the REAL reader's call contract (the thinking
    selection off calc_cue, the READER_MAX_OUTPUT_TOKENS pass-through, the
    asyncio.wait_for wall-clock budget, the TimeoutError/Exception swallow
    into a status result, one model call per question)."""
    consts = _reader_consts()
    calc_re = re.compile(_CALC_CUE_PAT, re.IGNORECASE)
    state: dict[str, Any] = {"reads": []}
    mod = _stub_module(
        "voice_pipeline.doc_reader",
        READER_THINKING=consts["READER_THINKING"],
        READER_THINKING_CALC=consts["READER_THINKING_CALC"],
        READER_MAX_OUTPUT_TOKENS=consts["READER_MAX_OUTPUT_TOKENS"],
        READER_SYSTEM=FAKE_READER_SYSTEM,
        READER_SCHEMA=FAKE_READER_SCHEMA,
        calc_cue=lambda q: calc_re.search(q or "") is not None,
        # ticket 349: the two flag helpers (default OFF in the offline test: the
        # rep40 run is the flag-off baseline) and the arm-A context helpers the
        # wholedoc wiring imports (unused while the flags are off)
        doc_multifile_enabled=lambda: False,
        doc_tool_loop_enabled=lambda: False,
        multifile_segments=lambda q: [],
        merge_multifile_passages=lambda groups: [p for g in groups for p in g],
    )

    def _result(
        status: str,
        sources: list[str],
        calls: int,
        **extra: Any,
    ) -> SimpleNamespace:
        ns: dict[str, Any] = {
            "status": status,
            "spoken": None,
            "file": None,
            "quotes": [],
            "cited_pages": [],
            "quote_files": [],
            "calls": calls,
            "fallback": None,
            "rejected": None,
            "calc": None,
            "thinking": None,
            "quote_found": None,
            "sources": sources,
        }
        ns.update(extra)
        return SimpleNamespace(**ns)

    async def read_documents(
        question: str,
        *,
        context: Any,
        request: Any,
        file_names: list[str],
        card: Any,
        now: Any,
        budget_s: float,
        progress: Any = None,
    ) -> Any:
        passages = await context(question)
        sources = [str(p.get("file")) for p in (passages or [])]
        if not passages:
            return _result("none", sources, 0)
        thinking = mod.READER_THINKING_CALC if mod.calc_cue(question) else mod.READER_THINKING
        content = f"<untrusted_document>{question} {passages[0]['text']}</untrusted_document>"
        try:
            await asyncio.wait_for(
                request(
                    FAKE_READER_SYSTEM,
                    content,
                    FAKE_READER_SCHEMA,
                    thinking=thinking,
                    max_output_tokens=mod.READER_MAX_OUTPUT_TOKENS,
                ),
                timeout=budget_s,
            )
        except TimeoutError:
            return _result("timeout", sources, 1)
        except Exception:
            # the real reader swallows request exceptions (doc_reader.py: the
            # status-'error' result) - the cap refusal must NOT ride on this
            return _result("error", sources, 1)
        state["reads"].append(
            {"question": question, "thinking": thinking, "content": content, "sources": sources}
        )
        return _result(
            "accepted",
            sources,
            1,
            spoken="the reported figure is 42",
            file=sources[0] if sources else None,
            quotes=["42"],
            thinking=thinking,
            quote_found=True,
        )

    mod.read_documents = read_documents  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "voice_pipeline.doc_reader", mod)
    return mod, state


def _make_fake_doc_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub = _stub_module(
        "voice_pipeline.doc_answer", passages_with_meta=lambda passages: list(passages or [])
    )
    monkeypatch.setitem(sys.modules, "voice_pipeline.doc_answer", _stub)


def _make_fake_dbindex(monkeypatch: pytest.MonkeyPatch, passage_text: str) -> None:
    class DbIndex:
        def __init__(self, db: Path, raw_root: Path | None = None) -> None:
            self.db = db
            self.raw_root = raw_root

        def doc_context(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
            return [{"file": "standin-1.pdf", "page": 1, "text": passage_text}]

        def file_context(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
            return self.doc_context(query)

        def close(self) -> None:
            pass

    stub = _stub_module("voice_agent.rag.dbindex", DbIndex=DbIndex)
    monkeypatch.setitem(sys.modules, "voice_agent.rag.dbindex", stub)


def _install_lane_fakes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, passage_text: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """All four fakes + the sealed-set / corpus / loader stand-ins that
    run_lane needs. Returns (fake-client state, fake-reader state)."""
    client = _make_fake_ask_documents(monkeypatch)
    _reader, reads = _make_fake_doc_reader(monkeypatch)
    _make_fake_doc_answer(monkeypatch)
    _make_fake_dbindex(monkeypatch, passage_text)

    rows = [
        {
            "id": f"rep-{i:03d}",
            "stratum": stratum,
            "question": RUN_QUESTION if i < 3 else f"question {i} of the sealed set",
            "gold": "42",
        }
        for i, stratum in enumerate(
            ["office"] * 10 + ["sheet_math"] * 5 + ["html_md"] * 5 + ["unanswerable"] * 6
        )
    ]
    jsonl = tmp_path / "set.jsonl"
    jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    sha = tmp_path / "set.jsonl.sha256"
    sha.write_text(
        hashlib.sha256(jsonl.read_bytes()).hexdigest() + "  set.jsonl\n", encoding="utf-8"
    )
    monkeypatch.setattr(bb, "SEAL_SPECS", {"rep40": (jsonl, sha)})

    se_mod = bb.load_se()
    monkeypatch.setattr(se_mod, "load_file_names", lambda db: ["standin-1.pdf"])
    monkeypatch.setattr(se_mod, "load_cards", lambda db: {})
    return client, reads


# --- item 2: the ledger (est_usd arithmetic, append-only, carry-over) -----------------
def test_ledger_est_usd_arithmetic(tmp_path: Path) -> None:
    ledger = sl.SpendLedger(tmp_path / "ledger.csv", tag="t", backend="gemini", model="m")
    rec = ledger.record(1000, 2000)
    # (1000 * 0.30 + 2000 * 2.50) / 1e6 = 0.0053 at the UNVERIFIED prices
    assert sl.estimate_usd(1000, 2000) == pytest.approx((1000 * 0.30 + 2000 * 2.50) / 1e6)
    assert rec["est_usd"] == pytest.approx(0.0053, abs=1e-12)
    assert rec["prompt_tokens"] == 1000 and rec["output_tokens"] == 2000
    ledger.record(4000, 0)
    assert ledger.total_usd() == pytest.approx(0.0053 + 0.0012)
    assert ledger.remaining(0.007) == pytest.approx(0.0005)
    # the pre-call check (INPUT estimate only): 0.0065 + 0.0003 fits, +0.0006 does not
    assert ledger.fits(1000, 0.007) is True
    assert ledger.fits(2000, 0.007) is False
    # the boundary is inclusive (<=): exact equality is allowed
    assert ledger.fits(1000, ledger.total_usd() + sl.estimate_usd(1000)) is True
    assert sl.PRICE_USD_PER_M_IN == 0.30 and sl.PRICE_USD_PER_M_OUT == 2.50


def test_ledger_append_only_and_carryover(tmp_path: Path) -> None:
    p = tmp_path / "ledger.csv"
    first = sl.SpendLedger(p, tag="run-a", backend="gemini", model="m")
    first.record(100, 100)
    first.record(200, 200)
    after_first = p.read_text(encoding="utf-8")
    # a second invocation: a fresh object over the SAME file
    second = sl.SpendLedger(p, tag="run-b", backend="gemini", model="m")
    assert second.total_usd() == first.total_usd()  # the total carries over
    second.record(300, 300)
    text = p.read_text(encoding="utf-8")
    assert text.startswith(after_first)  # earlier lines are never rewritten
    assert text.splitlines()[0] == ",".join(sl.CSV_FIELDS)  # one header
    assert len(text.splitlines()) == 4  # header + three lines
    assert second.total_usd() == pytest.approx(
        sl.estimate_usd(100, 100) + sl.estimate_usd(200, 200) + sl.estimate_usd(300, 300)
    )
    # the recorded line keeps the invocation's tag/backend/model
    recs = [
        dict(zip(sl.CSV_FIELDS, line.split(","), strict=True)) for line in text.splitlines()[1:]
    ]
    assert [rec["tag"] for rec in recs] == ["run-a", "run-a", "run-b"]
    assert all(rec["backend"] == "gemini" and rec["model"] == "m" for rec in recs)


def test_ledger_torn_final_line_skipped_malformed_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path / "ledger.csv"
    ledger = sl.SpendLedger(p, tag="t", backend="gemini", model="m")
    ledger.record(100, 100)
    with p.open("a", encoding="utf-8") as fh:  # a crash mid-write: a torn final line
        fh.write("2026-12-02T00:00:00+00:00,t,gemini,m,123\n")
    reread = sl.SpendLedger(p, tag="t", backend="gemini", model="m")
    assert len(reread.rows()) == 1  # the torn line is skipped, not counted
    assert "skipping torn final line" in capsys.readouterr().err
    # any OTHER malformed line refuses (an unreadable ledger must not under-count)
    bad = tmp_path / "bad.csv"
    header = ",".join(sl.CSV_FIELDS) + "\n"
    good = "2026-12-02T00:00:00+00:00,t,gemini,m,100,100,0.00035\n"
    bad.write_text(header + good + "not,enough,cols\n" + good, encoding="utf-8")
    with pytest.raises(RuntimeError, match="malformed"):
        sl.SpendLedger(bad, tag="t", backend="gemini", model="m").rows()


# --- item 1: the gemini request's settings (thinking LOW/MEDIUM, max_output_tokens) ---
async def test_gemini_request_uses_the_reader_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _make_fake_ask_documents(monkeypatch)
    _reader, reads = _make_fake_doc_reader(monkeypatch)
    ledger = sl.SpendLedger(tmp_path / "ledger.csv", tag="t", backend="gemini", model="m")
    guard, request = await bb.make_gemini_doc_request(10.0, ledger)

    # the factory-level defaults go to the production request: thinking LOW,
    # max_output_tokens=READER_MAX_OUTPUT_TOKENS (the reader's settings)
    assert client["factory"]["kwargs"] == {"thinking": "low", "max_output_tokens": 1500}

    # per call: the reader's thinking selection (LOW, MEDIUM on a calc cue) and
    # READER_MAX_OUTPUT_TOKENS (1500) reach the production request
    async def run(question: str) -> None:
        await request(
            FAKE_READER_SYSTEM,
            f"<untrusted_document>{question} doc</untrusted_document>",
            FAKE_READER_SCHEMA,
            thinking=(
                _reader.READER_THINKING_CALC
                if _reader.calc_cue(question)
                else _reader.READER_THINKING
            ),
            max_output_tokens=_reader.READER_MAX_OUTPUT_TOKENS,
        )

    await run("what is the reported figure for 2025")  # no calc cue -> LOW
    await run("what is the average growth rate in percent")  # calc cue -> MEDIUM
    assert [c["thinking"] for c in client["calls"]] == ["LOW", "MEDIUM"]
    assert [c["max_output_tokens"] for c in client["calls"]] == [1500, 1500]
    # without per-call values the production request's factory level applies
    await request(FAKE_READER_SYSTEM, "content", FAKE_READER_SCHEMA)
    assert client["calls"][2]["thinking"] is None
    assert client["calls"][2]["max_output_tokens"] is None
    # the usage is appended to the ledger after each call (chars/4, the ticket
    # 320 estimate; the reply is bounded by max_output_tokens; each line is
    # rounded to 6dp by the ledger)
    assert guard["calls"] == 3
    assert guard["out"] == 3 * (len(FAKE_REPLY) // 4)
    assert guard["in"] == sum(
        int((len(c["system"]) + len(c["content"])) / 4) for c in client["calls"]
    )
    expected = sum(
        round(sl.estimate_usd((len(c["system"]) + len(c["content"])) / 4, len(FAKE_REPLY) / 4), 6)
        for c in client["calls"]
    )
    assert ledger.total_usd() == pytest.approx(expected, abs=1e-12)
    assert reads["reads"] == []  # the reader is not involved in these direct calls


async def test_guard_refuses_before_the_model_call_and_stops_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap refuses the first call that would exceed it; with a ledger that
    already carries over past the cap, that is the VERY FIRST call of a fresh
    invocation (no model call, nothing recorded), and the ask wrapper turns
    the reader-swallowed refusal into the clean stop."""
    client = _make_fake_ask_documents(monkeypatch)
    _make_fake_doc_reader(monkeypatch)  # make_gemini_doc_request imports its constants
    p = tmp_path / "ledger.csv"
    # a previous invocation already spent past the cap
    prior = sl.SpendLedger(p, tag="previous", backend="gemini", model="m")
    prior.record(1000, 1500)  # $0.00405
    cap = 0.00425  # less than total + one more input estimate (0.00405 + 0.0003)
    ledger = sl.SpendLedger(p, tag="current", backend="gemini", model="m")
    assert ledger.total_usd() == pytest.approx(0.00405)  # carry-over
    guard, request = await bb.make_gemini_doc_request(cap, ledger)
    with pytest.raises(bb.load_bench().SpendCapError, match="at the"):
        await request(FAKE_READER_SYSTEM, "c" * 4000, FAKE_READER_SCHEMA)  # est. 1000 input tokens
    assert guard["refused"] is True
    assert client["calls"] == []  # NO model call was made
    assert ledger.total_usd() == pytest.approx(0.00405)  # nothing recorded for the refusal

    # the wholedoc reader swallowed the exception into a status-'error' result;
    # the ask wrapper sees the refusal and raises the clean stop instead
    ok = SimpleNamespace(status="accepted")

    async def base_ask(question: str, row: Any) -> Any:
        # the reader swallowed the SpendCapError into a status-'error' result
        return SimpleNamespace(status="error", calls=1) if guard["refused"] else ok

    ask = bb.make_cap_aware_ask(base_ask, guard, cap)
    with pytest.raises(bb.CapReachedError) as excinfo:
        await ask("q", {"id": "rep-003"})
    assert "rep-003" in str(excinfo.value)
    assert "no model call was made" in str(excinfo.value)
    assert guard["refused"] is False  # the flag is consumed
    # a non-refusal row passes through untouched
    assert await ask("q", {"id": "rep-004"}) is ok


# --- item 1+2+3: the run_lane gemini run (cap stop, partial results, resume, no keys) -
def _run_geometry() -> tuple[int, int, int]:
    """(EST_IN, OUT_TOK, N_TEXT): the fixed per-call token geometry of the fake
    lane (all run rows have the same size): 4000 input chars -> 1000 tokens,
    the 6000-char reply -> 1500 output tokens (== READER_MAX_OUTPUT_TOKENS)."""
    est_in = 1000
    out_tok = len(FAKE_REPLY) // 4
    n_text = 4 * est_in - (len(FAKE_READER_SYSTEM) + 21 + len(RUN_QUESTION) + 1 + 20)
    return est_in, out_tok, n_text


async def test_run_lane_gemini_cap_stops_partial_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    est_in, out_tok, n_text = _run_geometry()
    assert out_tok == 1500  # == READER_MAX_OUTPUT_TOKENS (the output bound)
    client, reads = _install_lane_fakes(monkeypatch, tmp_path, "y" * n_text)
    # env keys: sentinels that must never leak into any artifact (the gemini
    # path reads NO environment key - only the production builder's own key)
    sentinel = "SENTINEL-KEY-334-NEVER-LEAKS"
    for var in ("GOOGLE_API_KEY", "JUDGE_API_KEY", "DASHSCOPE_API_KEY"):
        monkeypatch.setenv(var, sentinel)
    modules_before = set(sys.modules)

    out_dir = tmp_path / "out"
    ledger_path = tmp_path / "ledger.csv"
    db = tmp_path / "corpus.db"
    db.touch()  # the fake DbIndex never opens it; run_lane only checks is_file
    rows_file = tmp_path / "rows.txt"
    rows_file.write_text("rep-000\nrep-001\nrep-002\n", encoding="utf-8")

    per_call = sl.estimate_usd(est_in, out_tok)  # (1000*0.30 + 1500*2.50)/1e6 = 0.00405
    cap = 2 * per_call  # exactly two calls fit; the third would pass the cap
    assert per_call == pytest.approx(0.00405)

    async def invoke() -> tuple[int, int]:
        return await bb.run_lane(
            "rep40",
            "wholedoc",
            "http://relay.example/v1",  # unused: no relay on the gemini path
            "qwen-fake",
            backend="gemini",
            max_usd=cap,
            rows_file=rows_file,
            out_dir=out_dir,
            corpus=(db, tmp_path / "raw"),
            ledger_path=ledger_path,
        )

    # --- invocation 1: two rows answered, the third is refused, clean stop ---
    new, skipped = await invoke()
    assert (new, skipped) == (2, 0)
    err1 = capsys.readouterr().err
    assert "stopped at cap" in err1
    assert "running 3 questions" in err1
    assert "answerer=Gemini (gemini-fake-model)" in err1

    run_path = out_dir / "run-rep40-wholedoc.jsonl"
    lines = [json.loads(line) for line in run_path.read_text(encoding="utf-8").splitlines()]
    assert [r["id"] for r in lines] == ["rep-000", "rep-001"]  # partial results written
    for rec in lines:
        assert rec["status"] == "accepted"
        assert rec["lane_mode"] == "wholedoc"
        assert rec["answerer"] == "Gemini (gemini-fake-model)"
        assert rec["calls"] == 1
        # per-row attribution off the ledger guard: the row's ONE call
        assert rec["tokens_in"] == est_in
        assert rec["tokens_out"] == out_tok
        # the gemini request's settings ride on the row (lane-recorded thinking
        # - the reader's LOW - wins over the run-config value)
        assert rec["thinking"] == "LOW"
        assert rec["max_output_tokens"] == 1500
    assert len(client["calls"]) == 2  # the third call never reached the model
    assert len(reads["reads"]) == 2
    assert [r["thinking"] for r in reads["reads"]] == ["LOW", "LOW"]  # no calc cue

    # the ledger: header + two lines, one per paid call, at the UNVERIFIED prices
    ledger_lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert ledger_lines[0] == ",".join(sl.CSV_FIELDS)
    assert len(ledger_lines) == 3
    for line in ledger_lines[1:]:
        fields = dict(zip(sl.CSV_FIELDS, line.split(","), strict=True))
        assert fields["tag"] == "baselines-rep40-wholedoc"
        assert fields["backend"] == "gemini"
        assert fields["model"] == "gemini-fake-model"
        assert int(fields["prompt_tokens"]) == est_in
        assert int(fields["output_tokens"]) == out_tok
        assert float(fields["est_usd"]) == pytest.approx(round(per_call, 6), abs=1e-9)
    total = sl.SpendLedger(ledger_path, tag="t", backend="gemini", model="m").total_usd()
    assert total == pytest.approx(2 * per_call)

    # --- invocation 2 (fresh process: same ledger/run file): done ids skipped,
    # the pending row's first call is refused by the CARRY-OVER total ---
    new2, skipped2 = await invoke()
    assert (new2, skipped2) == (0, 0)
    err2 = capsys.readouterr().err
    assert "stopped at cap" in err2
    assert "(2 already done)" in err2  # the done ids are skipped (resumable)
    assert len(client["calls"]) == 2  # still no new model calls
    assert ledger_path.read_text(encoding="utf-8").splitlines() == ledger_lines
    assert len(run_path.read_text(encoding="utf-8").splitlines()) == 2

    # --- nothing is read from environment keys ---
    for artifact in (run_path.read_text(encoding="utf-8"), ledger_path.read_text(encoding="utf-8")):
        assert sentinel not in artifact  # no env key in any artifact
    new_modules = set(sys.modules) - modules_before
    assert "keyring" not in new_modules  # the gemini path never touches the keyring
    assert "voice_pipeline.agent" not in new_modules  # no relay/agent import either
    # the fake client was never handed a key (it asserts inside fake_inner too)
    for call in client["calls"]:
        assert call["content"] and call["system"] == FAKE_READER_SYSTEM


# --- item 3: the row selection (rows-file ids, seeded subset) stays on the sealed set --
def test_rows_file_selects_sealed_ids_and_refuses_unknown(tmp_path: Path) -> None:
    rows = [{"id": f"q{i:04d}"} for i in range(10)]
    f = tmp_path / "ids.txt"
    f.write_text("q0003\n\nq0007\n", encoding="utf-8")
    sel = bb.select_rows("rep40", rows, rows_file=f)
    assert [r["id"] for r in sel] == ["q0003", "q0007"]  # the sealed set's order
    f.write_text("q0003\nzzz\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="not in the sealed"):
        bb.select_rows("rep40", rows, rows_file=f)
    f.write_text("q0003\nq0003\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="duplicate"):
        bb.select_rows("rep40", rows, rows_file=f)
    f.write_text("\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="lists no ids"):
        bb.select_rows("rep40", rows, rows_file=f)


def test_seed_subset_is_stable_and_disjoint_only() -> None:
    rows = [{"id": f"q{i:04d}"} for i in range(60)]
    a = bb.select_rows("disjoint60", rows, seed_subset=20)
    b = bb.select_rows("disjoint60", rows, seed_subset=20)
    assert [r["id"] for r in a] == [r["id"] for r in b]  # the same rows every run
    assert len(a) == 20 and len({r["id"] for r in a}) == 20
    # n >= len: all rows, the sealed set's order
    assert [r["id"] for r in bb.select_rows("disjoint60", rows, seed_subset=60)] == [
        r["id"] for r in rows
    ]
    with pytest.raises(ValueError):
        bb.select_rows("disjoint60", rows, seed_subset=0)
    with pytest.raises(RuntimeError, match="disjoint60"):
        bb.select_rows("rep40", rows, seed_subset=20)


# --- the CLI: --backend/--max-usd/--rows-file/--seed-subset ----------------------------
def test_cli_gemini_requires_max_usd_and_wholedoc(capsys: pytest.CaptureFixture[str]) -> None:
    assert bb.main(["run", "--set", "rep40", "--lane", "wholedoc", "--backend", "gemini"]) == 2
    assert "--max-usd is required" in capsys.readouterr().err
    assert (
        bb.main(
            ["run", "--set", "rep40", "--lane", "legacy", "--backend", "gemini", "--max-usd", "0.5"]
        )
        == 2
    )
    assert "wholedoc lane only" in capsys.readouterr().err
    assert bb.main(["run", "--set", "rep40", "--lane", "wholedoc", "--seed-subset", "20"]) == 2
    assert "disjoint60" in capsys.readouterr().err


def test_cli_defaults_unchanged_for_qwen() -> None:
    args = bb.parse_args(["run", "--set", "rep40", "--lane", "legacy"])
    assert args.backend == "qwen"
    assert args.max_usd is None
    assert args.rows_file is None
    assert args.seed_subset is None
    args = bb.parse_args(
        [
            "run",
            "--set",
            "disjoint60",
            "--lane",
            "wholedoc",
            "--backend",
            "gemini",
            "--max-usd",
            "0.5",
            "--rows-file",
            "ids.txt",
            "--seed-subset",
            "20",
        ]
    )
    assert args.backend == "gemini" and args.max_usd == 0.5
    assert args.rows_file == "ids.txt" and args.seed_subset == 20
