# CI Gate Report — ins2

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-05T01:08:47+00:00
- **Git SHA:** `b146b2cda83f`
- **Stage:** `parse` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1,DOC_EXPORT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: parse
- **Status:** FAIL
- **Files:** copied=25, checked=390, passed=19, failed=371, symlinks=0
- **Performance:** wall_s=67.26s, peak_rss=422.71 MB
- **Pending exclusions:** 369=16, 359c=1
- **Warm re-ingest:** PASS
- **Interrupted OCR resume:** PASS
- **Mismatches:**
  - `data/worldbank/csv/adult_literacy.csv`: missing from files table (expected status='ok')
  - `data/worldbank/csv/co2_per_capita.csv`: missing from files table (expected status='ok')
  - `data/worldbank/csv/electric_power_use.csv`: missing from files table (expected status='ok')
  - `data/worldbank/csv/gdp_current_usd.csv`: missing from files table (expected status='ok')
  - `data/worldbank/csv/internet_users_pct.csv`: missing from files table (expected status='ok')
  - `data/worldbank/csv/life_expectancy.csv`: missing from files table (expected status='ok')
  - `data/worldbank/csv/population_total.csv`: missing from files table (expected status='ok')
  - `data/worldbank/csv/under5_mortality.csv`: missing from files table (expected status='ok')
  - `data/worldbank/legacy/adult_literacy.xls`: missing from files table (expected status='ok')
  - `data/worldbank/legacy/co2_per_capita.xls`: missing from files table (expected status='ok')
  - `data/worldbank/legacy/electric_power_use.xls`: missing from files table (expected status='ok')
  - `data/worldbank/legacy/internet_users_pct.xls`: missing from files table (expected status='ok')
  - `data/worldbank/legacy/life_expectancy.xls`: missing from files table (expected status='ok')
  - `data/worldbank/legacy/population_total.xls`: missing from files table (expected status='ok')
  - `data/worldbank/xlsx/adult_literacy.xlsx`: missing from files table (expected status='ok')
  - `data/worldbank/xlsx/co2_per_capita.xlsx`: missing from files table (expected status='ok')
  - `data/worldbank/xlsx/electric_power_use.xlsx`: missing from files table (expected status='ok')
  - `data/worldbank/xlsx/gdp_current_usd.xlsx`: missing from files table (expected status='ok')
  - `data/worldbank/xlsx/internet_users_pct.xlsx`: missing from files table (expected status='ok')
  - `data/worldbank/xlsx/life_expectancy.xlsx`: missing from files table (expected status='ok')

