# Branch `exp/recap-fix-tickets` — index for review

This branch = the `v2/main` tip (all work to 2026-12-05, everything below) **plus** the
five fix tickets in this directory. All flags are default OFF; nothing here changes
flag-off behaviour.

## What is already done (present on this branch, from `v2/main`)
- The soft-freeze integration (h420 RECAP, h450 insight cards, h431 trusted sources,
  h432 vision OCR fallback, h436 conflicts, p440 packaging) merged into `v2/main`.
- **Insight root cause fixed**: the computed `insights/corpus-insights.md` artifact now gets
  a first-class `files` row at ingest (it previously had only `chunk_data`/`file_cards`, so
  every quote from it was vetoed as an unknown file → abstain). Regression-tested.
- **OpenRouter provider pin** (`CI_GATE_OR_PROVIDER`).
- Full state + numbers: `docs/research/INSIGHT-REGISTRATION-AND-FLAGS-2026-12-05.md`,
  `docs/HANDOFF-AGENT-PROMPT-2026-12-04-PM.md` §11.
- External, repo-independent brief on the hard-question failures:
  `docs/research/HARD-QUESTIONS-AND-RECAP-EXTERNAL-2026-12-05.md`.

## The RECAP tickets (the fix queue)
| ticket | one line |
|---|---|
| `460-recap-confirm-without-citation.md` | a contract is `met` only if the MODEL cites call numbers → with `calls: []` a correct answer is never confirmed → hard mode converts correct answers into abstentions. Confirm by code from the proof's evidence instead. |
| `461-recap-value-bearing-evidence.md` | evidence key lines record `row_count: N`, not the value; the partial speaks `row_count: N`. Record values; speak values. |
| `462-recap-and-analysis-path.md` | the open-ended `sh-*` rows take the analysis path and end with `contracts: []` — the RECAP never engages on the hardest, most multi-part questions. |
| `463-spoken-carries-sections.md` | `sh-005` is 1/9 spoken but 8/9 with sections — the analysis is right, the spoken form throws it away. Biggest hard-set loss. |
| `464-docweb-local-misroute.md` | `DOC_DOCWEB` demotes local-answerable questions (`hrd-012`, `sh-006`) to "Your files do not cover that. On the web, …". Guard web on the intent + a genuine local miss. |

## Suggested order
460 and 461 are small, coupled and directly measurable on the formula rows
(`hrd-006/009/011/014`) — do them first, together. 463 is the largest expected hard-set win.
462 and 464 are independent.

Numbers and the exact failing traces are in the two research docs above, and the raw
evidence pack (run logs, judge logs, per-row RECAP traces, exact commands) is in
`docs/runs/recap-2026-12-05/` — start with its `WHAT-WAS-EXECUTED.md`.
