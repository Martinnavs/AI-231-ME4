# me4.zip edge cases (conflicts and ambiguity)

Separate from the sealed set (`eval/me4zip_sealed`, do not tune on it) and the probe: these rows test how the
agent behaves when sources disagree or a question has several valid referents. Found 2026-12-04 by the sealed-set
writer and verified by the orchestrator:

- San Juan Corner [PHB-5524]: directory docx = branch manager Glenn Borja; workbook Store Info = Store Manager
  Maria Santos. A good voice answer states both, names each source, and does not silently choose.
- Two San Juan branches (7 San Juan Corner, 81 San Juan Heights, manager Rowena Fernandez).

Scoring type `conflict` is NOT yet implemented in scripts/ci_gate.py: pass = every `must_mention_all` string appears;
partial_credit 0.5 = one of them with a source named; otherwise fail. Until the scorer exists, grade by reading the
trace. Policy to build (ticket 392-adjacent): when retrieval returns two files that give different values for the
same entity field, say so briefly and name both sources.
