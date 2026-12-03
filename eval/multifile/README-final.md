# Final multi-file set (35 questions), 2026-12-03

`final_set.jsonl` = 18 non-web rows from `questions.jsonl` (verified OK by Qwen ticket 341) + 11 file_plus_web rows + 6 deep-research rows
(web halves from `questions_web_v2.jsonl`, `questions_web_current.jsonl`, `deep_research_v2.jsonl`, `deep_research_current.jsonl`).
Folder halves: Qwen tickets 341 and 342, 41 of 41 rows OK. Web halves: agy hydrogen judge (`judge-web-hydrogen.md`): 8 OK, 9 FIX, 0 DROP.
The 9 FIX items were applied in this version (`final_set_v1.jsonl` keeps the set before the fixes):
- current-fact questions are now pinned to the dated decision or event ("after its November 2026 decision", "at the 2026 world championships in Baku"), so the
  gold stays correct after the next rate meetings (Bank of Canada and Fed 9 Dec, Bank of England and ECB 17 Dec);
- mf-013 asks where Ray Wolfinger spent most of his career (Berkeley, after Stanford); mf-014 accepts 1836 (charter) and 1837 (opening);
- dr-002 asks for the first enduring constitution and no longer penalises mentioning 1819 and 1826; dr-c02 names the exact rates asked for.
Not re-verified after the wording changes: a second hydrogen pass over the nine edited rows is optional. SEALED: run each system on this set once; do not tune on it.
