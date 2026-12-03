"""Assemble eval/golden/questions.jsonl from the sealed multi-file set and the verified waves.

Ids are renumbered gld-001..N in file order (verify_golden.py requires a gapless sequence);
the source id is kept in `source_id`. Run once; the output is then sealed by verify_golden.py.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DROP = {"gld-w2b-001", "gld-w2b-002", "gld-w2b-013"}  # redundant per ticket 377 (reuse cap 3)
WAVES = ["questions_wave1.jsonl", "questions_wave2a.jsonl", "questions_wave2b.jsonl"]
STRATUM = {
    "two_file": "multi_file_existing",
    "multi_hop": "multi_file_existing",
    "decoy": "decoy_existing",
    "file_plus_web": "doc_plus_web_existing",
    "deep_research": "deep_research_existing",
    "deep_research_decoy": "deep_research_existing",
}

# Decoy/web absence targets for the converted (final_set) rows, keyed by source
# id. Entry syntax is documented in verify_golden.py check_decoy_absence:
# str = corpus-wide absent phrase; {"file","absent"|"present"|"line_absent"} =
# per-file invariants. Every phrase was grep-verified 0-hit (or present, for
# empty-cell guards) at ticket 378 assembly. The new wave rows carry their own
# decoy_target inside the wave files.
DECOY_TARGETS = {
    # Germany adult literacy 2022: value must stay absent in all four table formats
    "mf-021": [
        {"file": "data/worldbank/csv/adult_literacy.csv", "present": ["Country: Germany\n"]},
        {"file": "data/worldbank/legacy/adult_literacy.xls", "present": ["| Germany |\n"]},
        {
            "file": "data/worldbank/xlsx/adult_literacy.xlsx",
            "present": ["<t>Germany</t></is></c></row>"],
        },
        {
            "file": "data/worldbank/raw/adult_literacy.json",
            "present": [
                '"country":{"id":"DE","value":"Germany"},"countryiso3code":"DEU","date":"2022","value":null'
            ],
        },
    ],
    # Poland GDP 2023: the series ends at 2022 in every format
    "mf-022": [
        {"file": "data/worldbank/csv/gdp_current_usd.csv", "absent": ["2023"]},
        {"file": "data/worldbank/xlsx/gdp_current_usd.xlsx", "absent": ["2023"]},
        {"file": "data/worldbank/raw/gdp_current_usd.json", "absent": ["2023"]},
    ],
    # birth years of Lubetzki / Wolfinger: no birth info in either deck
    "mf-023": [
        {"file": "decks/Catherine_Lubetzki.pptx", "absent": ["born", "birth"]},
        {"file": "decks/Nicholas_H_Wolfinger.pptx", "absent": ["born"]},
        {"file": "decks/Nicholas_H_Wolfinger.pptx", "line_absent": [["Ray Wolfinger", "\\d"]]},
    ],
    # Dream Garden / museum price: no price anywhere in either file
    "mf-024": [
        {"file": "notes/plain/Favrile_glass.txt", "absent": ["$", "price", "cost"]},
        {"file": "wiki/F/Favrile_glass.html", "absent": ["$", "price", "cost"]},
    ],
    # web rows: the web-only fact must stay out of the corpus document
    "mf-009": [
        {
            "file": "decks/The_Best_of_Me_David_Foster_song.pptx",
            "absent": ["born", "1940", "14 October"],
        }
    ],
    "mf-010": [
        {
            "file": "decks/New_Bedford_Museum_of_Glass.pptx",
            "absent": ["born", "1941", "20 September"],
        }
    ],
    "mf-011": [{"file": "decks/Catherine_Lubetzki.pptx", "absent": ["arrondissement", "75013"]}],
    "mf-012": [{"file": "notes/Relativity_Space.md", "absent": ["born", "1955", "27 April"]}],
    "mf-013": [{"file": "decks/Nicholas_H_Wolfinger.pptx", "absent": ["1931", "2015"]}],
    "mf-014": [{"file": "notes/plain/USS_Lyon.txt", "absent": ["1837", "founded"]}],
    "mf-c01": ["Bank of England"],
    "mf-c02": ["ECB", "deposit facility"],
    "mf-c03": [
        {
            "file": "notes/2012_United_States_Senate_election_in_Wyoming.md",
            "absent": ["Hageman", "Byrd", "2026"],
        }
    ],
    # navbox already lists the 2026 winner (Koga); the city (Baku) is the web-only part
    "mf-c04": [
        {
            "file": "wiki/2/2023_World_Judo_Championships_Women_s_48_kg.html",
            "absent": ["Baku"],
        }
    ],
    "mf-c05": [
        {
            "file": "wiki/1/1997_in_baseball.html",
            "absent": ["Brewers won"],
            "line_absent": [["Brewers", "World Series"], ["Brewers", "2026"]],
        }
    ],
}


def load(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def convert_existing(r: dict) -> dict:
    kind = r["kind"]
    web = bool(r.get("web_needed")) or kind.startswith("deep_research")
    unans = r.get("missing_fact") is not None or kind in ("decoy", "deep_research_decoy")
    rubric = r.get("rubric")
    gold = r.get("gold_answer")
    if gold is None:
        gold = json.dumps(rubric, ensure_ascii=False) if rubric is not None else ""
    out = {
        "id": "",
        "source_id": r["id"],
        "tier": "extended" if web else "core",
        "stratum": STRATUM[kind],
        "difficulty": "hard",
        "turns": [r["question"]],
        "question": r["question"],
        "gold_answer": gold,
        "accepted": r.get("accepted") or [],
        "files": r.get("files") or [],
        # final_set evidence is a prose citation (e.g. "Poland,695607470875.276
        # (2022 column)"), not a verbatim snippet: verify_golden.py skips the
        # substring test for these and only checks the cited file exists.
        "evidence_mode": "descriptive",
        "unanswerable": unans,
        "missing_fact": r.get("missing_fact"),
        "calc": None,
        "calc_text": r.get("calc"),
        "requires": ["web"] if web else [],
        "needs_369": False,
        "needs_359c": False,
        "web_fact": r.get("web_fact"),
        "web_sources": None,
        "valid_until": r.get("as_of"),
        "variant_of": None,
        "scoring": {"type": "refusal" if unans else "judge", "refusal_expected": unans},
        "notes": r.get("notes", ""),
    }
    if r["id"] in DECOY_TARGETS:
        out["decoy_target"] = DECOY_TARGETS[r["id"]]
    if rubric is not None:
        out["rubric"] = rubric
        out["scoring"] = {"type": "rubric", "refusal_expected": unans}
    return out


def normalize_new(r: dict) -> dict:
    out = dict(r)
    out["source_id"] = r["id"]
    calc = out.get("calc")
    if calc and "::" not in calc:
        out["calc_text"] = calc
        out["calc"] = None
    out.setdefault("turns", [r["question"]])
    out["question"] = out["turns"][-1]
    return out


def main() -> None:
    rows = [convert_existing(r) for r in load(ROOT / "multifile" / "final_set.jsonl")]
    assert len(rows) == 35, len(rows)
    for name in WAVES:
        for r in load(HERE / name):
            if r["id"] in DROP:
                continue
            rows.append(normalize_new(r))
    for i, r in enumerate(rows, 1):
        r["id"] = f"gld-{i:03d}"
    (HERE / "questions.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    tiers: dict[str, int] = {}
    for r in rows:
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    print(len(rows), tiers)


if __name__ == "__main__":
    main()
