# Baseline on the 20-row blind vague-ask set (current v2 stack, local Qwen3.8-27B, DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1, 15 s budget)

Accuracy 31.2% (5 of 16 answerable right: vague_single 4/8, vague_multi 0/6, vague_followup 1/2), decoys 4/4 refused. Golden full tier on the same stack: 83%. NOTE: this set was written blind of results but is now USED FOR DIAGNOSIS, so it must not be tuned to; a fresh held-out blind set will validate. Propose general mechanisms, not row fixes.

| id | stratum | question (what the user said) | gold | files | outcome | cited file | seconds |
|---|---|---|---|---|---|---|---|
| vag-001 | vague_single | How much battery does the buoy have left on its latest reading? | 81 percent | extra/sheets/kestrel_sensor_readings.csv | accepted/right | extra/sheets/kestrel_sensor_readings.csv | 2.0 |
| vag-002 | vague_single | At what wind speed does the observatory shut down? | 72 km/h | extra/alt/saffron_alerts.json | accepted/right | extra/alt/saffron_alerts.json | 1.0 |
| vag-003 | vague_single | How many clear nights did the observatory get in spring? | 188 | extra/docs/saffron_annual_summary.pdf | accepted/right | extra/docs/saffron_annual_summary.pdf | 1.3 |
| vag-004 | vague_single | When did that Atlanta architect lady start her own first firm? | 1984 | notes/Merrill_Elam.md | none/abstain | - | 1.3 |
| vag-005 | vague_single | How busy was the airport station last year? | 250.8 thousand riders (about 251,000) in 2025 | extra/sheets/brambleton_ridership.xlsx | none/abstain | - | 1.0 |
| vag-006 | vague_single | How much methanol are we allowed to keep in the lab? | 30 litres (bay B-05) | extra/docs/vespera_safety_handbook.docx | none/abstain | - | 2.5 |
| vag-007 | vague_single | By how much did that sensing-efficient robot navigation approach cut the number of scans? | About 45 percent (45.05%): 123.15 scans per episode versus 224.13 | papers/cs-RO/arxiv_2611.34764v1.pdf | accepted/right | papers/cs-RO/arxiv_2611.34764v1.pdf | 3.0 |
| vag-008 | vague_single | How long can people in Japan expect to live these days? | About 84 years (83.996 in 2022) | data/worldbank/csv/life_expectancy.csv | none/abstain | - | 10.2 |
| vag-009 | vague_multi | How much did the spending approval limit go up with the newer travel rules? | 250 dollars (500 to 750) | extra/policies/travel_reimbursement_2024.md, extra/policies/travel_reimbursement_2025_revi | none/abstain | - | 1.2 |
| vag-010 | vague_multi | Roughly how much does the Japanese economy make per person? | About 35,500 US dollars per person (2022) | data/worldbank/csv/gdp_current_usd.csv, data/worldbank/csv/population_total.csv | none/abstain | - | 4.2 |
| vag-011 | vague_multi | Which is more crowded, that Swiss town on Lake Geneva or the Ethiopian zone? | The Swiss town, Blonay: about 386 people per sq km versus about 168 fo | notes/Blonay.md, notes/Blonay.md, notes/East_Gojjam_Zone.md | none/abstain | - | 12.1 |
| vag-012 | vague_multi | Who has more people online, Nigeria or Ethiopia? | Nigeria: about 87.4 million versus about 22.5 million (2022) | data/worldbank/csv/internet_users_pct.csv, data/worldbank/csv/population_total.csv | none/abstain | - | 7.2 |
| vag-013 | vague_multi | How much CO2 does Canada put out in total in a year? | About 576 million tonnes (2022) | data/worldbank/csv/co2_per_capita.csv, data/worldbank/csv/population_total.csv | none/abstain | - | 14.3 |
| vag-014 | vague_multi | If I drive a hundred miles for work, how much more do I get back now than before? | 8 dollars more (70 vs 62 dollars) | extra/policies/travel_reimbursement_2024.md, extra/policies/travel_reimbursement_2025_revi | none/abstain | - | 3.4 |
| vag-015 | vague_decoy | How windy has it been out at the buoy lately? | The documents do not say; the buoy log has depth, salinity, temperatur | extra/sheets/kestrel_sensor_readings.csv | none/right | - | 0.9 |
| vag-016 | vague_decoy | When is the Line 4 express coming back? | The documents do not say; the notice only says it was suspended on 19  | extra/alt/brambleton_dispatch.eml | none/right | - | 0.9 |
| vag-017 | vague_decoy | What's Kenya's unemployment rate these days? | The documents do not say; the tables have no unemployment series. | data/worldbank/csv/under5_mortality.csv | none/right | - | 1.2 |
| vag-018 | vague_decoy | What's the most I can claim for a hotel on a work trip? | The documents do not say; the travel policy covers meals, mileage and  | extra/policies/travel_reimbursement_2025_revised.md | none/right | - | 14.3 |
| vag-019 | vague_followup | How long can people in India expect to live these days? / How does that compare with Nigeria? | Nigeria is lower: 54.079 years versus 71.698 for India, about 17.6 yea | data/worldbank/csv/life_expectancy.csv, data/worldbank/csv/life_expectancy.csv | none/abstain | - | 1.4 |
| vag-020 | vague_followup | How many clear nights did the observatory get in winter? / And how does that compare with summer? | Winter had 214 clear nights, summer 142: 72 fewer in summer | extra/docs/saffron_annual_summary.pdf | accepted/right | extra/docs/saffron_annual_summary.pdf | 4.4 |

Interpretation notes from the question writer (eval/vague_blind/NOTES.md) are in that file. Row details: eval/vague_blind/questions.jsonl.
