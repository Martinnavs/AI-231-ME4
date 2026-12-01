"""Ticket 331: a document-plus-web combination question is answered without naming
the documents.

The 247 split gate paid for the split only when the question named the user's
documents (doc_route.names_documents). An implicit combination - "How much older
is the Wade house in Morgantown than the Eiffel Tower?" - never does, so its
document half was lost (the frozen release's limit 1: 0/4 stand-in combos).

Now a docs-miss turn pays for the split when the question carries a cheap,
deterministic compound cue (compound.COMPOUND_CUES / compound.compound_cue:
comparison, enumeration, two question clauses, a freshness word next to a
document-looking noun) OR names the documents explicitly (document word,
explicit document phrase, a catalog file named, loose file-stem reference).
The bare corpus-stem match is deliberately out of the gate: it keyed on words
the corpus happens to file, and a pure single-lane question that mentions such
an entity must not pay for a split. Fail-open everywhere: the split runs at
most once per turn, a None result (single verdict, error, timeout, unusable
half) leaves the existing miss answer byte-for-byte, and the wholedoc lane's
status "web" partial-answer fall-through is a compound miss too.

The tests are offline: fake split/doc/web callables, synthetic file names (the
behaviour is proven on an unseen corpus). The 8 combo questions and the 6 web
and 10 office questions come from eval/me4_rep40.jsonl (read only: question
text and gold facts); the 4 stand-in combos come from .scratch/pi-check/
run35.json (dw-* ids, question text only).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from voice_pipeline import compound, doc_route
from voice_pipeline.agent_server import AgentServer
from voice_pipeline.ask_documents import DocResult


def _enforce_schema(reply: str, schema: dict[str, Any] | None) -> str:
    """Like the production transport's structured output: a reply that carries a key the
    schema it was given lacks cannot happen, so the scripted reply is checked the same way
    (ticket 258, R1-1)."""
    if schema is None:
        return reply
    try:
        data = json.loads(reply)
    except ValueError:
        return reply  # unparsable: not a schema violation; the caller's fail-open case
    if isinstance(data, dict) and set(data) - set(schema["properties"]):
        raise AssertionError("the scripted reply carries keys outside the schema it was given")
    return reply


# --- the synthetic corpus: two files with invented names ---
FILE_A = "fact_sheet_2031.csv"
FILE_B = "briefing_notes_2031.md"
PASSAGE_A = "Zorblat index: 12.5\nSmallest: Norbria, 12,000 people"
PASSAGE_B = "Bureau chief: Keira Moss\nPrepared for the quarterly review"
CATALOG = [
    {"folder": "a", "rel_key": "a/" + FILE_A, "line": f"a/{FILE_A} | Fact sheet | csv"},
    {"folder": "b", "rel_key": "b/" + FILE_B, "line": f"b/{FILE_B} | Briefing notes | markdown"},
]
DOC_NONE = json.dumps({"status": "none"})

# --- the scripted splits ---
SPLIT_SINGLE = json.dumps({"kind": "single", "doc_question": None, "web_question": None})
SPLIT_NO_KIND = json.dumps({"status": "none"})  # a reply without a kind: unparsable for us
SPLIT_ZORBLAT_AND_WEB = json.dumps(
    {
        "kind": "doc_and_web",
        "doc_question": "What is the Zorblat index in my table?",
        "web_question": "What is the krona rate right now?",
    }
)
SPLIT_VS_WEB = json.dumps(
    {
        "kind": "doc_vs_web",
        "doc_question": "Who does my briefing notes name as the bureau chief?",
        "web_question": "Who is the current chief of the Zorblat bureau?",
    }
)

# --- the scripted document-lane replies (a quote in the passage passes the checks) ---
DOC_INDEX = json.dumps(
    {"status": "answer", "answer": "12.5", "file": FILE_A, "quotes": ["Zorblat index: 12.5"]}
)
DOC_B = json.dumps(
    {
        "status": "answer",
        "answer": "Keira Moss",
        "file": FILE_B,
        "quotes": ["Bureau chief: Keira Moss"],
    }
)

# a cued question with no document reference at all (the new trigger): the cue is what
# pays for the split, not a file name
Q_CUED_NO_DOC_REF = "How much older is the old town hall than the clock tower?"
# the 247 named-document questions: an explicit reference, no compound cue
Q_NAMED_TABLE = "What is the Zorblat index in my table?"
Q_NAMED_LOOSE = "The bureau chief in my briefing notes, is that still right?"


class _Rec:
    def __init__(self) -> None:
        self.split_calls: list[str] = []
        self.doc_lane_calls: list[str] = []
        self.web_calls: list[str] = []


class _MissAgent:
    def __init__(self, text: str) -> None:
        self.text = text
        self.reached = False
        self.tap = SimpleNamespace(usage={"requests": 0, "prompt": 0, "completion": 0, "cached": 0})

    async def ask(
        self, messages: Any, *, reset: bool, on_text: Any = None, **_: Any
    ) -> dict[str, Any]:
        self.reached = True
        if on_text:
            await on_text(self.text)
        return {"status": "ok", "text": self.text, "cancelled": False}

    def hide(self, names: frozenset[str]) -> None:
        pass


def make_server(
    tmp_path: Path,
    *,
    split_reply: str,
    doc_replies: dict[str, str],
    web_reply: str,
    agent_text: str = "The agent answers.",
    split_sleep_s: float = 0.0,
    split_error: bool = False,
) -> tuple[AgentServer, _Rec]:
    """An AgentServer with scripted document and web tools. The same fake
    ``doc_json_request`` serves the split call and the document lane, told apart by the
    system prompt (the split gets ``compound.SYSTEM``); the lane reply is looked up by the
    split's doc_question (the question rides in the lane's user content)."""
    rec = _Rec()

    async def fc(params: Any) -> None:
        await params.result_callback(
            [
                {"source": "a/" + FILE_A, "text": PASSAGE_A, "part": "whole"},
                {"source": "b/" + FILE_B, "text": PASSAGE_B, "part": "whole"},
            ]
        )

    async def ds(params: Any) -> None:
        await params.result_callback(
            {
                "files": [
                    {"name": "a/" + FILE_A, "status": "ok"},
                    {"name": "b/" + FILE_B, "status": "ok"},
                ],
                "failures": [],
            }
        )

    async def dc(params: Any) -> None:
        await params.result_callback(list(CATALOG))

    async def de(params: Any) -> None:
        await params.result_callback([{"rel_key": "a/" + FILE_A}, {"rel_key": "b/" + FILE_B}])

    async def wa(params: Any) -> None:
        rec.web_calls.append(params.arguments.get("query", ""))
        await params.result_callback(web_reply)

    async def fake_json(system: str, content: str, schema: dict[str, Any] | None = None) -> str:
        if system == compound.SYSTEM:
            assert schema is compound.SPLIT_SCHEMA  # R1-1: the split passes its own schema
            rec.split_calls.append(content)
            if split_error:
                raise RuntimeError("the split model is down")
            if split_sleep_s:
                await asyncio.sleep(split_sleep_s)
            return _enforce_schema(split_reply, schema)
        rec.doc_lane_calls.append(content)
        for dq, reply in doc_replies.items():
            if dq in content:
                return reply
        return DOC_NONE

    tools = SimpleNamespace(
        standard_tools=[
            SimpleNamespace(name=n, handler=h)
            for n, h in (
                ("file_context", fc),
                ("docs_status", ds),
                ("docs_catalog", dc),
                ("docs_enumerate", de),
                ("web_answer", wa),
            )
        ]
    )
    server = AgentServer(
        _MissAgent(agent_text),
        [],
        tmp_path / "331.jsonl",
        tools=tools,
        doc_json_request=fake_json,
        docs_first=True,
    )
    doc_route.set_cached_files(server, [c["rel_key"] for c in CATALOG])
    return server, rec


async def miss_turn(
    server: AgentServer,
    said: str,
    status: str,
    web_fallback: Any = None,
) -> dict[str, Any]:
    """One docs-miss turn through the real `_docs_miss_turn`, with a scripted verdict."""

    async def on_text(text: str) -> None:
        pass

    return await server._docs_miss_turn(
        DocResult(status),
        0.1,
        said,
        [{"role": "user", "content": said}],
        on_text,
        None,
        None,
        web_fallback=web_fallback,
    )


# --- item 2: a failing split on a cued question leaves the existing miss answer
# byte-for-byte (the control is the same turn with the compound code switched off) ---


@pytest.mark.parametrize(
    ("split_reply", "split_sleep_s", "split_error"),
    [
        pytest.param(SPLIT_NO_KIND, 0.0, False, id="no-kind"),
        pytest.param(SPLIT_SINGLE, 0.0, False, id="single"),
        pytest.param(SPLIT_SINGLE, 2.5, False, id="timeout"),
        pytest.param(SPLIT_SINGLE, 0.0, True, id="error"),
    ],
)
async def test_a_failing_split_on_a_cued_question_keeps_the_existing_miss_answer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    split_reply: str,
    split_sleep_s: float,
    split_error: bool,
) -> None:
    server, rec = make_server(
        tmp_path,
        split_reply=split_reply,
        doc_replies={},
        web_reply="X",
        split_sleep_s=split_sleep_s,
        split_error=split_error,
    )
    res = await miss_turn(server, Q_CUED_NO_DOC_REF, "none")
    assert len(rec.split_calls) == 1  # the cue paid for one split, then it failed
    assert res["text"] == "The agent answers."
    assert res["docs"] == "none"

    monkeypatch.setattr(compound, "COMPOUND", False)  # the control: no compound code at all
    server2, rec2 = make_server(tmp_path, split_reply=split_reply, doc_replies={}, web_reply="X")
    ctrl = await miss_turn(server2, Q_CUED_NO_DOC_REF, "none")
    assert rec2.split_calls == []
    # everything the old path logs is the same (doc_s is measured, so it is out of scope)
    assert {k: v for k, v in res.items() if k != "doc_s"} == {
        k: v for k, v in ctrl.items() if k != "doc_s"
    }


# --- item 2: a 'single' verdict on a cued question falls through unchanged: the plain
# non-document miss, no web call, no compound fields ---


async def test_a_single_verdict_on_a_cued_question_falls_through(tmp_path: Path) -> None:
    server, rec = make_server(
        tmp_path,
        split_reply=SPLIT_SINGLE,
        doc_replies={},
        web_reply="The krona trades at 0.11 dollars.",
    )
    res = await miss_turn(server, Q_CUED_NO_DOC_REF, "none")
    assert len(rec.split_calls) == 1
    assert rec.web_calls == []
    assert "compound" not in res
    assert res["text"] == "The agent answers."
    assert res["docs"] == "none"


# --- item 2: the 247 named-document behaviour stands - an explicit document reference,
# no compound cue, still fires the split and speaks both halves byte-for-byte ---


async def test_a_named_document_word_still_fires_the_split(tmp_path: Path) -> None:
    server, rec = make_server(
        tmp_path,
        split_reply=SPLIT_ZORBLAT_AND_WEB,
        doc_replies={"What is the Zorblat index in my table?": DOC_INDEX},
        web_reply="The krona trades at 0.11 dollars.",
    )
    res = await miss_turn(server, Q_NAMED_TABLE, "none")
    assert len(rec.split_calls) == 1  # the explicit reference paid for the split
    assert res["compound"] is True
    assert res["compound_kind"] == "doc_and_web"
    assert res["docs"] == "accepted"
    assert res["text"] == "As per fact_sheet_2031.csv: 12.5. The krona trades at 0.11 dollars."
    assert rec.web_calls == ["What is the krona rate right now?"]


async def test_a_named_file_stem_still_fires_the_split(tmp_path: Path) -> None:
    server, rec = make_server(
        tmp_path,
        split_reply=SPLIT_VS_WEB,
        doc_replies={"Who does my briefing notes name as the bureau chief?": DOC_B},
        web_reply="The current chief of the Zorblat bureau is Keira Moss.",
    )
    res = await miss_turn(server, Q_NAMED_LOOSE, "check_failed")
    assert len(rec.split_calls) == 1  # "my briefing notes" names the catalog file loosely
    assert res["compound"] is True
    assert res["compound_kind"] == "doc_vs_web"
    assert res["docs"] == "accepted"
    assert res["text"] == (
        "As per briefing_notes_2031.md: Keira Moss. "
        "The current chief of the Zorblat bureau is Keira Moss."
    )
    assert rec.web_calls == ["Who is the current chief of the Zorblat bureau?"]
