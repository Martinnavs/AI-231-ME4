# CI Gate Report — gate-parse-v2

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-03T07:40:42+00:00
- **Git SHA:** `7e6f1c4f9c95`
- **Stage:** `parse` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `(default-off)`
- **Pi limits:** `off` — pi-limits disabled via --pi-limits off
- **Manifest seal:** `verified`

## Stage: parse
- **Status:** FAIL
- **Files:** copied=406, checked=390, passed=385, failed=5, symlinks=0
- **Performance:** wall_s=167.603s, peak_rss=722.57 MB
- **Pending exclusions:** 369=16, 359c=1
- **Warm re-ingest:** FAIL
- **Interrupted OCR resume:** PASS
- **Mismatches:**
  - `extra/scans/brambleton_fares_table_scan.pdf`: n_chunks=0 < min_chunks=1
  - `extra/scans/kestrel_grant_clean.pdf`: n_chunks=0 < min_chunks=1
  - `extra/scans/orchid_notice_lowcontrast.pdf`: n_chunks=0 < min_chunks=1
  - `extra/scans/saffron_bulletin_twocol.pdf`: n_chunks=0 < min_chunks=1
  - `extra/scans/vespera_memo_noisy.pdf`: n_chunks=0 < min_chunks=1

