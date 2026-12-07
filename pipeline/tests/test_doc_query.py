"""doc_query: the question as the documents see it (2026-12-05 Pi session cases)."""

import pytest

from voice_pipeline import doc_query as dq

CODES = frozenset({"MT 211", "MT 112", "AI 305", "AI 301"})


def test_spoken_forms_become_the_written_ones():
    assert dq.normalize_spoken("AI three zero five, prerequisites?", CODES).startswith("AI 305")
    assert dq.normalize_spoken("How about MT211?", CODES) == "How about MT 211?"
    assert "7-Eleven 7-11" in dq.normalize_spoken("How many Seven Eleven stores", CODES)


def test_recognizer_slip_snaps_to_the_corpus_code_only_when_unambiguous():
    assert dq.normalize_spoken("take MP 211", CODES) == "take MT 211"
    assert dq.normalize_spoken("take MP 999", CODES) == "take MP 999"
    assert dq.normalize_spoken("take XY 211", CODES | {"MT 211", "MP 211"}) == "take XY 211"


def test_scope_filler_is_dropped_not_the_question():
    q = dq.strip_scope("Based on the documents, how many years will a BS in Applied Intelligence take?")
    assert "document" not in q.lower() and "how many years" in q
    assert dq.strip_scope("How many 7-Eleven stores are there in the document?").startswith("How many 7-Eleven stores are there")
    assert dq.strip_scope("in the document") == "in the document"  # nothing else left


def test_store_and_branch_are_both_searched():
    assert "branches" in dq.add_synonyms("How many stores are there?")
    assert dq.add_synonyms("How many branches are there?").endswith("(stores)")
    assert dq.add_synonyms("How many branches and stores?") == "How many branches and stores?"


def test_followup_detection():
    for t in ("How about during his final semester?", "Which courses does it require?",
              "Yes, how many graduated from those?", "Are you sure about that?",
              "How many of those stores come from Cebu City?"):
        assert dq.is_followup(t), t
    for t in ("How many deans are there in UAI as per the document?", "Who are the deans in UAI?",
              "Who is the chancellor of UAI?", "How many faculty have graduated from CMU?",
              "What are the fundamental courses for a first year?",
              "Do I need any prerequisite to enroll in AI 301?", "Who chairs Embedded and Edge AI?"):
        assert not dq.is_followup(t), t


def test_followup_carries_the_subject_and_confirmation_repeats_it():
    c = dq.Carry()
    first = dq.rewrite("If a student wants to take MT 211.", c, CODES)
    assert "context" not in first
    nxt = dq.rewrite("Which courses does it require based on the document?", c, CODES)
    assert "MT 211" in nxt and "document" not in nxt.split("(context")[0]
    again = dq.rewrite("Are you sure about that?", c, CODES)
    assert "MT 211" in again


def test_carry_expires():
    c = dq.Carry()
    c.put("how many units", followup=False, now=1000.0)
    assert c.get(now=1000.0 + dq.CONTEXT_TTL_S + 1) == ""
    assert c.get(now=1001.0) == "how many units"


def test_standalone_question_after_a_followup_resets_the_subject():
    c = dq.Carry()
    dq.rewrite("How many units in the first semester?", c, CODES)
    dq.rewrite("And the second?", c, CODES)
    dq.rewrite("Who chairs Embedded and Edge AI?", c, CODES)
    assert c.get() == "Who chairs Embedded and Edge AI?"


def test_off_switch(monkeypatch):
    monkeypatch.setenv("DOC_QUERY_REWRITE", "0")
    c = dq.Carry()
    assert dq.rewrite("How many Seven Eleven stores in the document?", c, CODES) == (
        "How many Seven Eleven stores in the document?"
    )


_CORPUS = """Summary of Units by Course Category
Course Category Prefix Courses Units % of Program
Applied Intelligence Core AI 23 72 47.4
Mathematics MT 4 12 7.9
Capstone CAP 2 6 3.9
Course Coding System
AI Applied Intelligence (major core, electives)
PE / NT Physical education and national service training (non-major)
Numbering First digit = year level
Bachelor of Science in Applied Intelligence (BSAI)
Vice Chancellor for Research. Vice Chancellor for Administration. Vice Chancellor X. VC-Research VC-Admin VC-Student
University of Applied Intelligence. University of Applied Intelligence.
Effective AY 2027-2028. cumulative GWA of 2.25.
UP UP UP unit price. Unit Price. Unit Price.
"""


def test_lexicon_from_the_corpus_text():
    lx = dq.lexicon_from_text(_CORPUS + " UAI")
    assert lx.prefixes["AI"] == "Applied Intelligence" and lx.prefixes["MT"] == "Mathematics"
    assert lx.prefixes["PE"].startswith("Physical education") and lx.prefixes["NT"] == lx.prefixes["PE"]
    assert lx.acronyms["BSAI"] == "Bachelor of Science in Applied Intelligence"
    assert lx.acronyms["VC"] == "Vice Chancellor" and lx.acronyms["UAI"].startswith("University of")
    assert lx.acronyms["AY"] == "Academic Year" and lx.acronyms["GWA"] == "General Weighted Average"
    assert "UP" not in lx.acronyms  # a table column, not 'Unit Price'


def test_expansion_spells_the_phrase_once_and_leaves_ordinary_words():
    lx = dq.lexicon_from_text(_CORPUS + " UAI")
    q = dq.rewrite("How many AI courses will a BSAI student take, and who is the VC?", dq.Carry(), (), lx)
    assert "AI (applied intelligence) courses" in q and "BSAI (BS applied intelligence)" in q or "(bachelor of science" in q
    assert "VC (vice chancellor)" in q
    # 'Embedded and Edge AI' is not a course prefix: no expansion
    assert "(" not in dq.rewrite("Who chairs Embedded and Edge AI?", dq.Carry(), (), lx).split("?")[0]
    assert dq.expand_acronyms("a BSAI (Bachelor of Science in Applied Intelligence) student", lx).count("(") == 1
    # what the rewrite adds is lowercase: the answer check rejects a capitalised question word
    # the cited passage lacks (key_absent: 'University' of 'UAI (University of ...)')
    out = dq.rewrite("Who is the chancellor of UAI?", dq.Carry(), (), lx)
    assert out == "Who is the chancellor of UAI (university of applied intelligence)?"
    assert dq.expand_acronyms("anything", None) == "anything"


def test_scope_filler_variants_leave_no_stub_and_sorry_stays_sorry():
    q = dq._tidy(dq.strip_scope("How many deans are there in UAI as per the document?"))
    assert q == "How many deans are there in UAI?"
    assert dq.strip_scope("Sorry, I mean how about in mighty mart?").startswith("Sorry")
    assert "organizational chart" in dq.normalize_spoken("Based on the organisational chart, how many deans?")


def test_ensure_doc_files_loads_the_catalogue_once_before_a_read():
    """The wholedoc reader answers 'none' with an empty file list (Pi, 2026-12-05)."""
    import asyncio
    import json

    from voice_pipeline import doc_route
    from voice_pipeline.agent_server import AgentServer

    calls: list[str] = []

    async def call_tool(name, args):
        calls.append(name)
        return json.dumps({"files": [{"name": "me4/a.docx"}, {"name": "me4/b.pdf"}]})

    srv = object.__new__(AgentServer)
    srv.tools = {"docs_status": object()}
    srv.call_tool = call_tool  # type: ignore[method-assign]
    assert doc_route.cached_files(srv) == []
    assert asyncio.run(srv.ensure_doc_files()) == ["me4/a.docx", "me4/b.pdf"]
    asyncio.run(srv.ensure_doc_files())
    assert calls == ["docs_status"]  # asked once, then served from the cache


@pytest.mark.parametrize("model", ["GLM", "G L M"])
def test_glm_cue_stays_out_of_the_context_and_an_immediate_followup_stays_in_glm(model: str):
    c = dq.Carry()
    first = dq.rewrite(
        f"Use {model}, fill out the cycle count sheet in seven eleven and give me the file.",
        c,
        CODES,
    )
    assert dq.has_glm_cue(first)
    follow = dq.rewrite("Yes, could you store it in a file somewhere?", c, CODES)
    assert follow.startswith("use GLM ") and "context: fill out the cycle count" in follow
    assert not dq.has_glm_cue(follow.split("(context:")[1])  # no cue inside the quoted context
    # a standalone question ends it
    alone = dq.rewrite("Who is the chancellor of UAI?", c, CODES)
    assert not dq.has_glm_cue(alone) and not c.glm
    # a plain follow-up of a plain turn is not GLM
    dq.rewrite("How many deans are there?", c, CODES)
    assert not dq.has_glm_cue(dq.rewrite("And their names?", c, CODES))
