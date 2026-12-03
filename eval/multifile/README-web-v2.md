# Web items v2 (accessed 2026-12-03)

Files: `questions_web_v2.jsonl` (6 file_plus_web rows), `deep_research_v2.jsonl` (4 rows). Originals untouched.
Each web fact has two sources opened with WebFetch (URL + verbatim snippet in `web_sources` / rubric `sources`), and is absent from /tmp/standin/corpus (grepped). Folder halves were re-read against the files.

## Status of the current-facts request
All 10 items are TIMELESS (`web_gold_stable: true`). The owner's later instruction (about half current facts, from reputable sources, primary plus one independent) arrived after the stable set was built. I tried three current facts and could not meet the rule, so none is included:
- Kenya Central Bank Rate (8.75%, MPC 7 Oct 2026): CBK site unreachable from this environment (DNS failure), so the primary was never opened; only Reuters (syndicated) confirmed the October decision. The other outlet found covers the August meeting, so it is not an independent check of the same fact.
- Argentina October 2026 monthly CPI (reported 2.2%): INDEC PDF fetched but unreadable as text; only Buenos Aires Herald confirmed. Search results also mix in October 2025 figures (2.3%), a conflict risk.
- Relativity Terran R first-launch status: no reliable 2026 report found, only 2025 schedule statements.
These are listed as NOT done. If re-attempted from a network that reaches centralbank.go.ke and indec.gob.ar, Kenya CBR (valid until the next MPC decision, 9 Dec 2026) and Argentina CPI (until the next monthly INDEC release, about 15 Dec 2026) are the two best candidates.

## Per item
- mf-009 kept. Cliff Richard born 14 Oct 1940 (Wikipedia, Store norske leksikon). Gold 48.
- mf-010 kept, question reworded so gold is one number (52 = 1993 - 1941). Sources Wikipedia, HistoryLink.
- mf-011 kept. 13th arrondissement (Wikipedia, AP-HP site).
- mf-012 REPLACED. Terran R launch status was time-sensitive and could not be sourced well. New: Eric Schmidt's age in March 2025 (folder says he replaced Ellis then). Born 27 Apr 1955 (Wikipedia, EBSCO). Gold 69. Britannica gives a different birthplace but not a different date.
- mf-013 kept. Ray Wolfinger, political science, UC Berkeley (Wikipedia, University of California notice reposted by Good Authority).
- mf-014 kept. Mount Holyoke, 1837 (Wikipedia, mtholyoke.edu). Charter 1836 vs opening Nov 1837 noted; gold is 1837.
- dr-001 replaced web half (was DataReportal / CAPMAS, unstable): Suez Canal opened 17 Nov 1869 (Wikipedia, History.com); Rosetta Stone found 1799 (Wikipedia, History.com; EBSCO gives 19 July 1799). Rubric requires the year only because Britannica says August.
- dr-002 replaced web half (oil output, inflation): Argentina independence 9 Jul 1816 (Wikipedia, US State Dept Office of the Historian); constitution 1 May 1853 (Wikipedia, Casa Rosada).
- dr-003 replaced web half (Sabarimala pilgrims, tourism): India independence 15 Aug 1947 (Wikipedia, State Dept); Kerala formed 1 Nov 1956 (Wikipedia, Onmanorama). India 2011 census total rejected because sources give conflicting final totals.
- dr-004 replaced web half (UN IGME, IMF): Kenya independence 12 Dec 1963 (Wikipedia, State Dept); 2019 census 47,564,296 (Wikipedia, KNBS). Decoy kept: Kenya adult literacy is empty in csv, xlsx (XML checked), xls (strings checked) and json (null), and appears in no note.
- All "today / compared with now / lately" wording removed from the questions.
