# GLM and OnIt hard-set evaluation, 2026-12-05

After the ME4 source-selection and metric-detail follow-up, exact hard-set answers rose from 2/4 to 3/4. Hard spoken scores stayed at 27/54 and scores with details fell from 30/54 to 27/54. Sealed-hard spoken scores rose from 2/52 to 3/52. OnIt led on sealed-hard speech at 5/52. These are single-run results. [Per-question scores and timings](scores.csv)

| Metric | ME4 before follow-up | ME4 after follow-up | OnIt |
|---|---:|---:|---:|
| Hard spoken rubric | 27/54 | 27/54 | 10/54 |
| Hard spoken and details | 30/54 | 27/54 | 19/54 |
| Hard exact answers | 2/4 | 3/4 | 0/4 |
| Sealed-hard spoken rubric | 2/52 | 3/52 | 5/52 |
| Sealed-hard spoken and details | 16/52 | 16/52 | 15/52 |
| Hard median seconds per question | 6.87 | 5.86 | 28.45 |
| Sealed-hard median seconds per question | 5.71 | 3.30 | 33.67 |

The `hrd-006` follow-up returned 295 Beverages SKUs from the named workbook. The `sh-006` follow-up identified the branch and earned one rubric point. The `sh-004` follow-up attached four verified chart details and still earned zero rubric points. OnIt earned 4/9 spoken and 6/9 with details on that question.

## Run conditions

- Each run used the same six-file `me4.zip`, the 14 questions in [`me4zip_hard`](../../../eval/me4zip_hard/questions.jsonl), the six in [`me4zip_sealed_hard`](../../../eval/me4zip_sealed_hard/questions.jsonl), and the 2026-12-04 report date. The corpus SHA-256 is `f67c22ac9fa9c8bedae42a08d563f74dcb97fe3cfb45ea49b0690e1e0fbc2edf`.
- The document model was `z-ai/glm-5.3-flash` pinned to Cohere with medium reasoning. Both harnesses used the ME4 web backend with GLM/Cohere, low reasoning, and a 14-call allowance per set. All three runs used the same Qwen 3.8 27B rubric judge and numeric scorer. Rubric columns count requirements met across the questions. The four exact-answer questions are scored separately.
- Both ME4 runs used RECAP off, V2 analysis, doc+web, the spreadsheet tools, and the registered insight corpus. The pre-follow-up run used the `1e2da01` working tree plus the initial hard-set fixes. Its patch SHA-256 is `cf235da80a52387b8cbbb1a19ca944ea8a9812fbe9e640f11785a449b47927df`. The follow-up code was committed as `d84f3cf`.
- OnIt ran at `e0bbe91` with its own native document retrieval and an 11-step turn limit. Three turns were scored from fresh sessions after their initial runs reused smoke-test history. Two OnIt rows ended with connection errors, which remain in the totals.
- The ME4 follow-up ledger recorded 33 document-model calls at an estimated $0.2292. Web and judge charges are outside that ledger.
