"""doc_query: the question as the documents see it (2026-12-05 Pi session cases)."""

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
              "Yes, how many graduated from those?", "Are you sure about that?"):
        assert dq.is_followup(t), t
    for t in ("What are the fundamental courses for a first year?",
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


def test_count_questions_and_switch():
    assert dq.is_count_question("How many Seven Eleven stores are there?")
    assert not dq.is_count_question("Who chairs Embedded and Edge AI?")


def test_off_switch(monkeypatch):
    monkeypatch.setenv("DOC_QUERY_REWRITE", "0")
    c = dq.Carry()
    assert dq.rewrite("How many Seven Eleven stores in the document?", c, CODES) == (
        "How many Seven Eleven stores in the document?"
    )


def test_acronyms_come_from_the_corpus_phrases():
    ac = dq.acronyms_from_phrases(["BS Applied Intelligence", "University of Applied Intelligence"])
    assert ac["BSAI"] == "BS Applied Intelligence" and ac["UAI"] == "University of Applied Intelligence"
    q = dq.rewrite("How many AI courses will a BSAI student take in the first year?", dq.Carry(), (), ac)
    assert "BSAI (BS Applied Intelligence)" in q
    # already written out: no duplicate
    assert dq.expand_acronyms("a BSAI (BS Applied Intelligence) student", ac).count("(") == 1
