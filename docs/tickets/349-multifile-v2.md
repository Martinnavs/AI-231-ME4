# Ticket 349: multi-file answers on v2 (two arms, behind flags)

Brief: `.scratch/handoff/349-brief.md`. Flags (both default OFF): `DOC_MULTIFILE` (arm A: 2 to 3 file reader context when the question names two things, per-file quote verification, computed answers when each cited quote verifies), `DOC_TOOL_LOOP` (arm B: bounded tool loop).

## Execution Log

- 2026-12-03 Qwen (ran out of time before reporting; the diff was on disk uncommitted): implemented both arms in `doc_reader.py` and `dbindex.py` (`multifile_context`), wired the flags in `agent_server.py` and `bench_baselines.py` (new `--set multifile_dev`), tests `tests/test_multifile_349.py` and `pipeline/tests/test_multifile_349.py`. It also changed `uv.lock` by running `uv` in the worktree; the orchestrator reverted that.
- 2026-12-03 orchestrator verification: ruff clean; new tests pass (26 root, plus 33 more pipeline tests than the base); pipeline suite 1874 passed, 6 failed, the same 6 that fail on `v2/main` (ticket 358).
- Dev results (Qwen relay, 18 rows: 8 two_file, 6 multi_hop, 2 computed, 2 decoy; verdicts from the Qwen judge, the orchestrator re-read every row):

| config | answerable right (of 16) | wrong | abstained | decoys refused (of 2) | tokens in | s p50 / max |
|---|---|---|---|---|---|---|
| baseline (flags off) | 2 | 0 | 14 | 2 | 151,761 | 2.2 / 6.2 |
| arm A (DOC_MULTIFILE) | 11 | 1 | 4 | 2 | 566,679 | 4.6 / 20.6 |
| arm B (DOC_TOOL_LOOP) | 0 to 2 (judge: 2 right of 18 incl. decoys) | 0 | 16 | see run file | 577,209 | 4.0 / 15.2 |

- The one wrong answer (arm A): mfd-005 "who is older, Anders Grubb (born 1944) or Phil Spence (born 1954)": said Phil Spence. A comparison-direction flip; Fable's review (docs/research/RAG-TECHNIQUES-FABLE-2026-12-03.md, rank 6) proposes computing the direction in code. The 4 abstentions are mfd-007, 008 (the calculator cannot take dates: add `days_between`, ticket 363), 011 and 013 (multi-hop).
- Arm A uses 3.7 times the baseline's input tokens and its slowest row took 20.6 s, far over the 6 to 10 s budget: it must take page windows per question segment, not whole files (queue row 14).
- Arm B did not work (about as many abstentions as the baseline): kept behind its flag as a record, not for adoption.
- Not done: the Gemini run on the dev set and the sealed set (needs the owner's permission and an estimate; policy: Gemini only after merge to `v2/main`).
