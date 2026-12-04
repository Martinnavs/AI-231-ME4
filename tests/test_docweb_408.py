"""Ticket 407b: offline unit tests for ``DOC_DOCWEB`` (local + web provenance)."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

_SPEC = importlib.util.spec_from_file_location("ci_gate_408", REPO / "scripts" / "ci_gate.py")
assert _SPEC and _SPEC.loader
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_408"] = cg
_SPEC.loader.exec_module(cg)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE_A = "buoy_report.txt"
FILE_B = "sensor_notes.txt"
TEXT_A = "Buoy report. Kestrel Marine built the harbor buoy in 2024."
TEXT_B = "Sensor notes. The alpha sensor read 12.5 degrees on 2 May 2025."
Q_DOC_WEB = "Who built the buoy, and what company makes the sensor in that report?"
Q_TWO_FILE = (
    "What was the buoy builder in 2024 and the alpha sensor reading on 2 May 2025?"
)
Q_SINGLE = "Who built the harbor buoy in 2024?"


def _vp_or_skip() -> None:
    """Real ``voice_pipeline`` modules import only in the pipeline venv (ticket 379)."""
    pytest.importorskip(
        "voice_pipeline.doc_reader",
        exc_type=ImportError,
        reason="real voice_pipeline only imports in the pipeline venv (ticket 379)",
    )


def _ctx(passages: Sequence[Mapping[str, Any]] | None = None) -> Any:
    items = (
        [dict(p) for p in passages]
        if passages is not None
        else [
            {
                "source": FILE_A,
                "id": f"{FILE_A}#whole",
                "section": "",
                "page": None,
                "file_date": "2025-10-01",
                "text": TEXT_A,
                "score": 0.0,
                "coverage": 0.0,
                "part": "whole",
            }
        ]
    )

    async def context(_q: str) -> list[dict[str, Any]]:
        return [dict(p) for p in items]

    return context


def _scripted_request(replies: Sequence[str]) -> Any:
    idx = {"n": 0}
    calls: list[dict[str, Any]] = []

    async def request(system: str, content: str, schema: Any = None, **kwargs: Any) -> str:
        calls.append({"system": system, "content": content, "schema": schema, **kwargs})
        r = replies[min(idx["n"], len(replies) - 1)]
        idx["n"] += 1
        return r

    request.calls = calls  # type: ignore[attr-defined]
    return request


def _fake_web(result: str | Exception | None) -> Any:
    calls: list[str] = []

    async def web(q: str) -> str | None:
        calls.append(q)
        if isinstance(result, Exception):
            raise result
        return result

    web.calls = calls  # type: ignore[attr-defined]
    return web


def test_docweb_flag_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import doc_docweb_enabled

    monkeypatch.delenv("DOC_DOCWEB", raising=False)
    assert doc_docweb_enabled() is False
    for val in ("0", "off", "false", "", "2"):
        monkeypatch.setenv("DOC_DOCWEB", val)
        assert doc_docweb_enabled() is False, val
    for val in ("1", "true", "TRUE", "on", "yes"):
        monkeypatch.setenv("DOC_DOCWEB", val)
        assert doc_docweb_enabled() is True, val


def test_docweb_on_combines_local_and_web_provenance(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import read_documents
    from voice_pipeline.intent_parser import parse_intent

    assert parse_intent(Q_DOC_WEB, [FILE_A])["needs_web"] is True
    monkeypatch.setenv("DOC_DOCWEB", "1")
    reply = json.dumps(
        {
            "status": "answer",
            "answer": "Kestrel Marine built the harbor buoy in 2024.",
            "quote": "Kestrel Marine built the harbor buoy in 2024.",
            "file": FILE_A,
        }
    )
    web = _fake_web("Acme Marine manufactures the sensor.")
    res = asyncio.run(
        read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=_scripted_request([reply]),
            web=web,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert res.status == "accepted"
    assert res.web_text == "Acme Marine manufactures the sensor."
    assert len(web.calls) == 1
    assert res.spoken is not None
    assert "From your files" in res.spoken
    assert "On the web" in res.spoken
    assert res.spoken.index("From your files") < res.spoken.index("On the web")


def test_docweb_on_multifile_web_reply_keeps_local_with_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import read_documents

    monkeypatch.setenv("DOC_DOCWEB", "1")
    reply = json.dumps(
        {
            "status": "web",
            "answer": "Kestrel Marine built the harbor buoy.",
            "quotes": [
                {
                    "file": FILE_A,
                    "quote": "Kestrel Marine built the harbor buoy in 2024.",
                }
            ],
            "web_question": "What company makes the harbor buoy sensor?",
        }
    )
    web = _fake_web("Acme Sensors makes it.")
    res = asyncio.run(
        read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=_scripted_request([reply]),
            web=web,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
            multifile=True,
        )
    )
    assert res.status == "accepted"
    assert web.calls == ["What company makes the harbor buoy sensor?"]
    assert res.spoken is not None
    assert "From your files" in res.spoken
    assert "On the web" in res.spoken

    # Non-verbatim quote is still vetoed by multifile_guard and never calls web.
    bad_reply = json.dumps(
        {
            "status": "web",
            "answer": "Kestrel Marine built the harbor buoy.",
            "quotes": [{"file": FILE_A, "quote": "invented non verbatim phrase"}],
            "web_question": "What company makes the harbor buoy sensor?",
        }
    )
    web_bad = _fake_web("Should not run")
    res_bad = asyncio.run(
        read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=_scripted_request([bad_reply]),
            web=web_bad,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
            multifile=True,
        )
    )
    assert res_bad.status == "none"
    assert res_bad.rejected == {"check": "quote_not_verbatim"}
    assert web_bad.calls == []


@pytest.mark.parametrize(
    "web_outcome",
    [
        None,
        "",
        RuntimeError("network down"),
        "I couldn't confirm that with a search, so I won't guess.",
    ],
)
def test_docweb_on_web_none_raises_or_hedged_keeps_local_with_hedge(
    monkeypatch: pytest.MonkeyPatch,
    web_outcome: str | Exception | None,
) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import read_documents

    monkeypatch.setenv("DOC_DOCWEB", "1")
    reply = json.dumps(
        {
            "status": "answer",
            "answer": "Kestrel Marine built the harbor buoy in 2024.",
            "quote": "Kestrel Marine built the harbor buoy in 2024.",
            "file": FILE_A,
        }
    )
    web = _fake_web(web_outcome)
    res = asyncio.run(
        read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=_scripted_request([reply]),
            web=web,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert res.status == "accepted"
    assert res.answer == "Kestrel Marine built the harbor buoy in 2024."
    assert res.web_text is None
    assert len(web.calls) == 1
    assert res.spoken is not None
    assert "From your files" in res.spoken
    assert "Kestrel Marine built the harbor buoy in 2024." in res.spoken
    assert "couldn't confirm" in res.spoken.lower()
    assert "On the web" not in res.spoken


def test_docweb_on_skips_web_when_remaining_below_budget_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _vp_or_skip()
    import voice_pipeline.doc_reader as doc_reader_mod

    monkeypatch.setenv("DOC_DOCWEB", "1")
    clock = {"now": 100.0}
    monkeypatch.setattr(doc_reader_mod.time, "monotonic", lambda: clock["now"])
    reply = json.dumps(
        {
            "status": "answer",
            "answer": "Kestrel Marine built the harbor buoy in 2024.",
            "quote": "Kestrel Marine built the harbor buoy in 2024.",
            "file": FILE_A,
        }
    )

    async def slow_request(*_a: Any, **_k: Any) -> str:
        clock["now"] = 109.0
        return reply

    web = _fake_web("Acme Marine makes the sensor.")
    res = asyncio.run(
        doc_reader_mod.read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=slow_request,
            web=web,
            file_names=[FILE_A],
            now=NOW,
            budget_s=10.0,
        )
    )
    assert web.calls == []
    assert res.status == "accepted"
    assert res.web_text is None
    assert res.spoken is not None
    assert "From your files" in res.spoken
    assert "couldn't confirm" in res.spoken.lower()


def test_docweb_on_pure_local_never_calls_web(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import read_documents
    from voice_pipeline.intent_parser import parse_intent

    monkeypatch.setenv("DOC_DOCWEB", "1")
    assert parse_intent(Q_TWO_FILE, [FILE_A, FILE_B])["needs_web"] is False
    assert parse_intent(Q_SINGLE, [FILE_A])["needs_web"] is False

    passages = [
        {
            "source": FILE_A,
            "id": f"{FILE_A}#whole",
            "section": "",
            "page": None,
            "file_date": "2025-10-01",
            "text": TEXT_A,
            "score": 0.0,
            "coverage": 0.0,
            "part": "whole",
        },
        {
            "source": FILE_B,
            "id": f"{FILE_B}#whole",
            "section": "",
            "page": None,
            "file_date": "2025-10-01",
            "text": TEXT_B,
            "score": 0.0,
            "coverage": 0.0,
            "part": "whole",
        },
    ]
    mf_reply = json.dumps(
        {
            "status": "answer",
            "answer": "Kestrel Marine built it; the alpha sensor read 12.5 degrees.",
            "quotes": [
                {"file": FILE_A, "quote": "Kestrel Marine built the harbor buoy in 2024."},
                {"file": FILE_B, "quote": "The alpha sensor read 12.5 degrees on 2 May 2025."},
            ],
            "calc": None,
        }
    )
    web_mf = _fake_web("Should never be called")
    res_mf = asyncio.run(
        read_documents(
            Q_TWO_FILE,
            context=_ctx(passages),
            request=_scripted_request([mf_reply]),
            web=web_mf,
            file_names=[FILE_A, FILE_B],
            now=NOW,
            budget_s=15.0,
            multifile=True,
        )
    )
    assert res_mf.status == "accepted"
    assert web_mf.calls == []

    single_reply = json.dumps(
        {
            "status": "answer",
            "answer": "Kestrel Marine",
            "quote": "Kestrel Marine built the harbor buoy in 2024.",
            "file": FILE_A,
        }
    )
    web_single = _fake_web("Should never be called")
    res_single = asyncio.run(
        read_documents(
            Q_SINGLE,
            context=_ctx(),
            request=_scripted_request([single_reply]),
            web=web_single,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert res_single.status == "accepted"
    assert web_single.calls == []


def test_docweb_flag_off_is_identical_and_skips_web(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import read_documents

    reply = json.dumps(
        {
            "status": "answer",
            "answer": "Kestrel Marine built the harbor buoy in 2024.",
            "quote": "Kestrel Marine built the harbor buoy in 2024.",
            "file": FILE_A,
        }
    )
    monkeypatch.delenv("DOC_DOCWEB", raising=False)
    web_off = _fake_web("Acme Marine makes the sensor.")
    res_off = asyncio.run(
        read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=_scripted_request([reply]),
            web=web_off,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert web_off.calls == []
    assert res_off.status == "accepted"
    assert res_off.web_text is None
    assert res_off.spoken is not None
    assert "On the web" not in res_off.spoken

    monkeypatch.setenv("DOC_DOCWEB", "1")
    web_on = _fake_web("Acme Marine makes the sensor.")
    res_on = asyncio.run(
        read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=_scripted_request([reply]),
            web=web_on,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert len(web_on.calls) == 1
    assert res_on.answer == res_off.answer
    assert res_on.file == res_off.file
    assert res_on.quotes == res_off.quotes

    # Flag off with multifile=True and status=="web" stays a miss without calling web.
    monkeypatch.delenv("DOC_DOCWEB", raising=False)
    mf_web_reply = json.dumps(
        {
            "status": "web",
            "answer": "Kestrel Marine built the harbor buoy.",
            "quotes": [
                {"file": FILE_A, "quote": "Kestrel Marine built the harbor buoy in 2024."}
            ],
            "web_question": "Who makes the sensor?",
        }
    )
    web_mf_off = _fake_web("Acme Marine")
    res_mf_off = asyncio.run(
        read_documents(
            Q_DOC_WEB,
            context=_ctx(),
            request=_scripted_request([mf_web_reply]),
            web=web_mf_off,
            file_names=[FILE_A],
            now=NOW,
            budget_s=15.0,
            multifile=True,
        )
    )
    assert res_mf_off.status == "none"
    assert web_mf_off.calls == []


def test_doc_loop_doc_plus_web_eligibility_and_cascade(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_loop as dl
    from voice_pipeline.ask_documents import DocResult

    assert "doc_plus_web" not in dl.LOOP_ELIGIBLE_KINDS

    async def _search(_q: str) -> list[str]:
        return [FILE_A]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    req_calls: list[int] = []

    async def _req(*_a: Any, **_k: Any) -> str:
        req_calls.append(1)
        return json.dumps(
            {
                "status": "answer",
                "answer": "Kestrel Marine built the harbor buoy in 2024.",
                "quotes": [
                    {
                        "file": FILE_A,
                        "quote": "Kestrel Marine built the harbor buoy in 2024.",
                    }
                ],
                "calc": None,
            }
        )

    # Flag OFF: doc_plus_web stays excluded even when local half is present.
    monkeypatch.delenv("DOC_DOCWEB", raising=False)
    assert dl.loop_eligible(Q_DOC_WEB, [FILE_A, FILE_B], has_local_half=True) is False
    step0_local = DocResult("none", sources=[FILE_A], calls=1)
    _, trace_off = asyncio.run(
        dl.cascade(
            Q_DOC_WEB,
            step0_local,
            context=_ctx(),
            request=_req,
            search_files=_search,
            read_segments=_read,
            file_names=[FILE_A, FILE_B],
            now=NOW,
            budget_s=15.0,
            elapsed_s=0.1,
        )
    )
    assert trace_off["stop_reason"] == "not_eligible"
    assert req_calls == []

    # Flag ON without local half: still excluded.
    monkeypatch.setenv("DOC_DOCWEB", "1")
    assert dl.loop_eligible(Q_DOC_WEB, [FILE_A, FILE_B], has_local_half=False) is False
    assert dl.loop_eligible(Q_SINGLE, [FILE_A, FILE_B], has_local_half=True) is False
    assert dl.loop_eligible(Q_TWO_FILE, [FILE_A, FILE_B], has_local_half=False) is True
    step0_empty = DocResult("none", sources=[], calls=0)
    _, trace_no_local = asyncio.run(
        dl.cascade(
            Q_DOC_WEB,
            step0_empty,
            context=_ctx(),
            request=_req,
            search_files=_search,
            read_segments=_read,
            file_names=[FILE_A, FILE_B],
            now=NOW,
            budget_s=15.0,
            elapsed_s=0.1,
        )
    )
    assert trace_no_local["stop_reason"] == "not_eligible"
    assert req_calls == []

    # Flag ON with local half: doc_plus_web enters the loop.
    assert dl.loop_eligible(Q_DOC_WEB, [FILE_A, FILE_B], has_local_half=True) is True
    res_in, trace_in = asyncio.run(
        dl.cascade(
            Q_DOC_WEB,
            step0_local,
            context=_ctx(),
            request=_req,
            search_files=_search,
            read_segments=_read,
            file_names=[FILE_A, FILE_B],
            now=NOW,
            budget_s=15.0,
            elapsed_s=0.1,
        )
    )
    assert trace_in["loop_entered"] is True
    assert trace_in["stop_reason"] == "verified"
    assert res_in.status == "accepted"
    assert len(req_calls) == 1


def test_ci_gate_threads_web_callable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sig_ask = inspect.signature(cg._make_default_ask_fn)
    sig_stage = inspect.signature(cg.run_questions_stage)
    assert sig_ask.parameters["web"].default is None
    assert sig_stage.parameters["web"].default is None

    _vp_or_skip()
    from voice_agent.rag.ingest import ingest

    corpus_dir = tmp_path / "corpus"
    db_path = tmp_path / "corpus.db"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    (corpus_dir / FILE_A).write_text(TEXT_A, encoding="utf-8")
    ingest(corpus_dir, db_path, workers=0, ocr_run=False)

    class _FakeRelay:
        def post(self, _payload: dict[str, Any]) -> dict[str, Any]:
            reply = {
                "status": "answer",
                "answer": "Kestrel Marine built the harbor buoy in 2024.",
                "file": FILE_A,
                "pages": [1],
                "quote": "Kestrel Marine built the harbor buoy in 2024.",
                "calc": None,
                "web_question": None,
            }
            return {
                "choices": [{"message": {"content": json.dumps(reply)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            }

    monkeypatch.setenv("DOC_DOCWEB", "1")
    web = _fake_web("Acme Sensors makes the sensor.")
    ask_fn, _guard = cg._make_default_ask_fn(
        db_path=db_path,
        corpus_dir=corpus_dir,
        lane="wholedoc",
        answerer="qwen",
        max_usd=None,
        ledger=None,
        model="fake-model",
        base_url="http://127.0.0.1:1/v1",
        today="2026-11-28",
        budget_s=15.0,
        transport=_FakeRelay(),
        web=web,
    )
    row = {"id": "dw-1", "question": Q_DOC_WEB, "gold_answer": "", "unanswerable": False}
    out = asyncio.run(ask_fn(row))
    assert out["status"] == "accepted"
    assert len(web.calls) == 1
    assert "From your files" in out["spoken"]
    assert "On the web" in out["spoken"]
