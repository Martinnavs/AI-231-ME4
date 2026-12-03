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
PASSAGE_A = (
    "Zorblat index: 12.5\n"
    "Smallest: Norbria, 12,000 people\n"
    "Tiffany founded his first glassmaking firm in 1892\n"
    "The Wade house was built in 1860\n"
    "McAneny plays for the Scotland national team\n"
    "The glass company relocated to New Bedford in 1870\n"
    "The ship was launched on 12 October 1940\n"
    "He graduated from the diplomatic institute in 1983\n"
    "The hill station is in the Indian state of Kerala\n"
    "Vujkovic won the silver medal in Belgrade\n"
    "Alder Voss works in the Survey department\n"
    "The smallest country is Veldmark, 12,000 people\n"
    "Kenya's life expectancy is 64.2 years"
)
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
    assert res["text"] == (
        "As per the fact sheet 2031 document: 12.5. The krona trades at 0.11 dollars."
    )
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
        "As per the briefing notes 2031 document: Keira Moss. "
        "The current chief of the Zorblat bureau is Keira Moss."
    )
    assert rec.web_calls == ["Who is the current chief of the Zorblat bureau?"]


# --- item 3: the rep40 combo rows - each fires the split and speaks the document half
# plus the web half. The questions, gold document facts and web facts are read from
# eval/me4_rep40.jsonl (stratum "combo"; the file is never edited): the fake lanes serve
# those facts so the test stays offline. The split halves are what the split model is
# scripted to return for each row. ---

HEDGE = compound.HEDGE_TAIL  # the web lookup's own honest line: a reply this way did not check

# (id, question, kind, doc_question, doc_answer, doc_quote, web_question, web_text)
COMBO_ROWS: tuple[tuple[str, str, str, str, str, str, str, str], ...] = (
    (
        "rep-004",
        "How many years passed between Tiffany founding his first glassmaking firm and the "
        "Wright brothers' first powered flight?",
        "doc_and_web",
        "In what year did Tiffany found his glassmaking firm?",
        "1892",
        "Tiffany founded his first glassmaking firm in 1892",
        "When was the Wright brothers' first powered flight?",
        "The Wright brothers' first powered flight was 17 December 1903.",
    ),
    (
        "rep-006",
        "How much older is the Wade house in Morgantown than the Eiffel Tower?",
        "doc_and_web",
        "In what year was the Wade house in Morgantown built?",
        "1860",
        "The Wade house was built in 1860",
        "When was the Eiffel Tower completed?",
        "The Eiffel Tower was completed in 1889.",
    ),
    (
        "rep-017",
        "What is the capital of the country the Celtic midfielder Maria McAneny plays "
        "international football for?",
        "doc_then_web",
        "For which country does the Celtic midfielder Maria McAneny play international football?",
        "Scotland",
        "McAneny plays for the Scotland national team",
        "What is the capital of {doc}?",
        "Edinburgh is the capital of Scotland.",
    ),
    (
        "rep-019",
        "How many years after the Mount Washington glass company moved to New Bedford was "
        "the Statue of Liberty dedicated?",
        "doc_and_web",
        "In what year did the Mount Washington glass company move to New Bedford?",
        "1870",
        "The glass company relocated to New Bedford in 1870",
        "When was the Statue of Liberty dedicated?",
        "The Statue of Liberty was dedicated on 28 October 1886.",
    ),
    (
        "rep-022",
        "Was the ship that became USS Lyon launched before or after the attack on Pearl Harbor?",
        "doc_and_web",
        "When was the ship that became USS Lyon launched?",
        "12 October 1940",
        "The ship was launched on 12 October 1940",
        "When was the attack on Pearl Harbor?",
        "The attack on Pearl Harbor was on 7 December 1941.",
    ),
    (
        "rep-023",
        "How many years before the fall of the Berlin Wall did the Russian ambassador to "
        "the UN graduate from his diplomatic institute?",
        "doc_and_web",
        "In what year did the Russian ambassador to the UN graduate from his diplomatic institute?",
        "1983",
        "He graduated from the diplomatic institute in 1983",
        "When did the Berlin Wall fall?",
        "The Berlin Wall opened on 9 November 1989.",
    ),
    (
        "rep-024",
        "What's the capital of the Indian state where the Panchalimedu hill station is?",
        "doc_then_web",
        "In which Indian state is the Panchalimedu hill station?",
        "Kerala",
        "The hill station is in the Indian state of Kerala",
        "What is the capital of {doc}?",
        "The capital of Kerala is Thiruvananthapuram.",
    ),
    (
        "rep-037",
        "The Yugoslav boxer Vujkovic won a world silver medal in a certain city; which "
        "country is that city the capital of?",
        "doc_then_web",
        "In which city did the Yugoslav boxer Vujkovic win his world silver medal?",
        "Belgrade",
        "Vujkovic won the silver medal in Belgrade",
        "Which country is {doc} the capital of?",
        "Belgrade is the capital of Serbia.",
    ),
)


def _combo_doc_replies() -> dict[str, str]:
    return {
        row[3]: json.dumps(
            {"status": "answer", "answer": row[4], "file": FILE_A, "quotes": [row[5]]}
        )
        for row in COMBO_ROWS
    }


def _split_reply(kind: str, doc_q: str, web_q: str) -> str:
    return json.dumps({"kind": kind, "doc_question": doc_q, "web_question": web_q})


@pytest.mark.parametrize("row", COMBO_ROWS, ids=[r[0] for r in COMBO_ROWS])
async def test_each_rep40_combo_fires_the_split_and_speaks_both_halves(
    tmp_path: Path, row: tuple[str, str, str, str, str, str, str, str]
) -> None:
    rid, question, kind, doc_q, doc_answer, doc_quote, web_q, web_text = row
    server, rec = make_server(
        tmp_path,
        split_reply=_split_reply(kind, doc_q, web_q),
        doc_replies={
            doc_q: json.dumps(
                {"status": "answer", "answer": doc_answer, "file": FILE_A, "quotes": [doc_quote]}
            )
        },
        web_reply=web_text,
    )
    res = await miss_turn(server, question, "none")
    assert len(rec.split_calls) == 1  # the cue paid for exactly one split
    assert res["compound"] is True
    assert res["compound_kind"] == kind
    assert res["docs"] == "accepted"  # the doc half's verdict is logged
    # both halves are spoken: the document fact, then the web fact
    assert res["text"] == f"As per the fact sheet 2031 document: {doc_answer}. {web_text}"
    assert res["text"].index(doc_answer) < res["text"].index(web_text)
    assert rec.web_calls == [web_q.replace("{doc}", doc_answer)]


# --- item 3: the 6 web-only and 10 office rows - a pure single-lane question without a
# compound cue pays for no split (no extra model call, no latency). Questions read from
# eval/me4_rep40.jsonl (strata web/office; the file is never edited). ---

WEB_OFFICE_ROWS: tuple[tuple[str, str, str], ...] = (
    ("rep-007", "web", "In which country is Mount Kilimanjaro?"),
    ("rep-010", "web", "How fast does light travel in a vacuum, in meters per second?"),
    ("rep-011", "web", "In what year was the Great Fire of London?"),
    ("rep-016", "web", "Who painted the Mona Lisa?"),
    ("rep-028", "web", "Who was the first person to walk on the Moon?"),
    ("rep-032", "web", "Who wrote Pride and Prejudice?"),
    ("rep-001", "office", "What year did the Mount Washington glass company move to New Bedford?"),
    (
        "rep-009",
        "office",
        "At what water level does the overflow alarm trip at the Zorblat reservoir?",
    ),
    ("rep-013", "office", "What share of Argentina's population was online in 2022?"),
    ("rep-015", "office", "Who sponsored the launch of the ship that became USS Lyon?"),
    ("rep-020", "office", "How high above sea level is the hill station of Panchalimedu?"),
    ("rep-029", "office", "When is the maintenance window at the Quenth pumping station?"),
    ("rep-030", "office", "Until what date is the Harbor Annex gate code valid?"),
    ("rep-036", "office", "How many people lived in Japan in 2022?"),
    (
        "rep-038",
        "office",
        "In what year did the Swedish professor Anders Grubb get his "
        "doctorate in clinical chemistry?",
    ),
    (
        "rep-039",
        "office",
        "Who was the Morgantown house that Alexander Wade later lived in originally built for?",
    ),
)


@pytest.mark.parametrize("row", WEB_OFFICE_ROWS, ids=[r[0] for r in WEB_OFFICE_ROWS])
async def test_web_and_office_rows_never_fire_the_split(
    tmp_path: Path, row: tuple[str, str, str]
) -> None:
    _rid, _stratum, question = row
    server, rec = make_server(
        tmp_path,
        split_reply=SPLIT_ZORBLAT_AND_WEB,  # a valid split is available; the gate must not
        doc_replies={},  # pay for it
        web_reply="X",
    )
    res = await miss_turn(server, question, "none")
    assert rec.split_calls == []  # no cue, no document reference: the split is not paid for
    assert rec.web_calls == []
    assert res["text"] == "The agent answers."  # the plain non-document miss, as before
    assert res["docs"] == "none"


# --- item 3: the 4 stand-in combos from .scratch/pi-check/run35.json (dw-* ids; question
# text only, the gold facts from the run's expected lines) ---

STANDIN_ROWS: tuple[tuple[str, str, str, str, str, str, str, str], ...] = (
    (
        "dw-1",
        "Which department does Alder Voss work in, and who is the current prime minister of Japan?",
        "doc_and_web",
        "Which department does Alder Voss work in?",
        "Survey",
        "Alder Voss works in the Survey department",
        "Who is the current prime minister of Japan?",
        "The web names the current prime minister of Japan.",
    ),
    (
        "dw-2",
        "What is the capital of the country in the population table with the smallest 2020 value?",
        "doc_then_web",
        "Which country in the population table has the smallest 2020 value?",
        "Veldmark",
        "The smallest country is Veldmark, 12,000 people",
        "What is the capital of {doc}?",
        "The capital of Veldmark is Veldhaven.",
    ),
    (
        "dw-4",
        "What's Kenya's life expectancy and the name of its capital?",
        "doc_and_web",
        "What is Kenya's life expectancy?",
        "64.2 years",
        "Kenya's life expectancy is 64.2 years",
        "What is the name of Kenya's capital?",
        "The capital of Kenya is Nairobi.",
    ),
)
# the stand-in that is NOT a compound: an implicit freshness question, one lane only
DW3_QUESTION = "How many people live in Japan?"


@pytest.mark.parametrize("row", STANDIN_ROWS, ids=[r[0] for r in STANDIN_ROWS])
async def test_each_standin_combo_fires_the_split_and_speaks_both_halves(
    tmp_path: Path, row: tuple[str, str, str, str, str, str, str, str]
) -> None:
    rid, question, kind, doc_q, doc_answer, doc_quote, web_q, web_text = row
    server, rec = make_server(
        tmp_path,
        split_reply=_split_reply(kind, doc_q, web_q),
        doc_replies={
            doc_q: json.dumps(
                {"status": "answer", "answer": doc_answer, "file": FILE_A, "quotes": [doc_quote]}
            )
        },
        web_reply=web_text,
    )
    res = await miss_turn(server, question, "none")
    assert len(rec.split_calls) == 1
    assert res["compound"] is True
    assert res["compound_kind"] == kind
    assert res["docs"] == "accepted"
    assert res["text"] == f"As per the fact sheet 2031 document: {doc_answer}. {web_text}"
    assert rec.web_calls == [web_q.replace("{doc}", doc_answer)]


async def test_the_implicit_freshness_standin_does_not_fire_the_split(
    tmp_path: Path,
) -> None:
    server, rec = make_server(
        tmp_path, split_reply=SPLIT_ZORBLAT_AND_WEB, doc_replies={}, web_reply="X"
    )
    res = await miss_turn(server, DW3_QUESTION, "none")
    assert rec.split_calls == []  # no cue: the implicit single-lane question is not split
    assert res["text"] == "The agent answers."


# --- item 3: a status "web" wholedoc result (the partial-answer fall-through) reaches
# the split and is answered per lane ---


async def test_a_status_web_wholedoc_result_reaches_the_split(tmp_path: Path) -> None:
    row = COMBO_ROWS[1]  # rep-006: the Wade house
    question, kind, doc_q, doc_answer, doc_quote, web_q, web_text = row[1], *row[2:]
    server, rec = make_server(
        tmp_path,
        split_reply=_split_reply(kind, doc_q, web_q),
        doc_replies={
            doc_q: json.dumps(
                {"status": "answer", "answer": doc_answer, "file": FILE_A, "quotes": [doc_quote]}
            )
        },
        web_reply=web_text,
    )

    async def on_text(text: str) -> None:
        pass

    # the wholedoc lane's fall-through: the document gave one part, the rest needs the web
    res = await server._docs_miss_turn(
        DocResult(
            "web",
            answer="The document says the Wade house was built in 1860.",
            web_question=web_q,
        ),
        0.1,
        question,
        [{"role": "user", "content": question}],
        on_text,
        None,
        None,
    )
    assert len(rec.split_calls) == 1  # the status "web" fall-through paid for the split
    assert res["compound"] is True
    assert res["docs"] == "accepted"
    assert res["text"] == f"As per the fact sheet 2031 document: {doc_answer}. {web_text}"
    assert rec.web_calls == [web_q]


async def test_a_status_web_result_without_a_cue_keeps_the_existing_answer(
    tmp_path: Path,
) -> None:
    server, rec = make_server(
        tmp_path, split_reply=SPLIT_ZORBLAT_AND_WEB, doc_replies={}, web_reply="X"
    )

    async def on_text(text: str) -> None:
        pass

    res = await server._docs_miss_turn(
        DocResult(
            "web",
            answer="The document says the 2022 figure is 125,124,989.",
            web_question="What is the current population of Japan?",
        ),
        0.1,
        DW3_QUESTION,
        [{"role": "user", "content": DW3_QUESTION}],
        on_text,
        None,
        None,
    )
    assert rec.split_calls == []  # no cue: the existing miss answer stands
    assert res["text"] == "The agent answers."


# --- item 3: degradation - a split failure on a combo row keeps the existing miss line,
# a failed web lookup keeps the document half with a plain admission, a rejected
# document half gets the honest line plus the web half ---


async def test_a_failed_split_on_a_combo_row_keeps_the_existing_miss_line(
    tmp_path: Path,
) -> None:
    row = COMBO_ROWS[2]  # rep-017
    server, rec = make_server(
        tmp_path,
        split_reply=SPLIT_ZORBLAT_AND_WEB,
        doc_replies=_combo_doc_replies(),
        web_reply=row[7],
        split_error=True,  # the split model is down
    )
    res = await miss_turn(server, row[1], "none")
    assert len(rec.split_calls) == 1  # paid for once, then it failed
    assert res["text"] == "The agent answers."  # the existing miss line stands
    assert res["docs"] == "none"


async def test_a_hedged_web_on_a_combo_row_keeps_the_doc_half_and_says_so(
    tmp_path: Path,
) -> None:
    row = COMBO_ROWS[1]  # rep-006
    server, rec = make_server(
        tmp_path,
        split_reply=_split_reply(row[2], row[3], row[6]),
        doc_replies={
            row[3]: json.dumps(
                {"status": "answer", "answer": row[4], "file": FILE_A, "quotes": [row[5]]}
            )
        },
        web_reply=HEDGE,  # the lookup did not actually check the web
    )
    res = await miss_turn(server, row[1], "none")
    assert res["compound"] is True
    assert res["text"] == f"As per the fact sheet 2031 document: {row[4]}. {compound.WEB_MISS_TAIL}"
    assert len(rec.web_calls) == 1  # the hedged lookup still ran (and was not retried)


async def test_a_rejected_doc_half_on_a_combo_row_gets_the_honest_line_plus_the_web(
    tmp_path: Path,
) -> None:
    row = COMBO_ROWS[1]  # rep-006
    server, rec = make_server(
        tmp_path,
        split_reply=_split_reply(row[2], row[3], row[6]),
        doc_replies={
            row[3]: json.dumps(
                {
                    "status": "answer",
                    "answer": row[4],
                    "file": FILE_A,
                    "quotes": ["a phrase that is not in the passage at all"],
                }
            )
        },
        web_reply=row[7],
    )
    res = await miss_turn(server, row[1], "none")
    assert res["compound"] is True
    assert res["docs"] == "check_failed"  # the doc half's verdict is logged
    assert res["text"] == f"{compound.DOCS_DONT_SAY}{row[7]}"
    assert rec.web_calls == [row[6]]
