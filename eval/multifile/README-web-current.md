# Current-fact web items (accessed 2026-12-03)

Files: `questions_web_current.jsonl` (5 file_plus_web, mf-c01..c05), `deep_research_current.jsonl` (2 deep_research, dr-c01..c02). All `web_gold_stable: false`, each with `valid_until`. Facts chosen from what was reachable first, then paired with a folder fact (read from the files). No fact appears in /tmp/standin/corpus (grepped). Existing files untouched.

## Items
| id | web fact (dated report) | sources (primary / independent) | valid_until |
|---|---|---|---|
| mf-c01 | BoE Bank Rate 4% (MPC, published 5 Nov 2026); folder: UK 2022 GDP / population -> about $47,035 per head | bankofengland.co.uk Nov 2026 summary / AFP via Kuwait Times | 17 Dec 2026 |
| mf-c02 | ECB deposit facility rate 2.50% (29 Oct 2026); folder: Germany 2022 GDP / population -> about $50,507 per head | ecb.europa.eu press release / Cyprus Mail | December 2026 ECB decision (date not verified) |
| mf-c03 | Hageman won Wyoming Senate seat 3 Nov 2026; folder: 2012 note, Barrasso won | Cowboy State Daily, WyoFile (AP call), CBS News incoming-senators list | next Wyoming Senate election / vacancy |
| mf-c04 | Wakana Koga won 48 kg at Baku 2026 worlds over Scutto; folder: 2023 winner Tsunoda | Euronews 4 Oct 2026 / OA Sport 4 Oct 2026 | 2027 worlds |
| mf-c05 | Brewers beat Rays 4-1 in games, 28 Oct 2026; folder: 1997 Marlins; gold 29 years | AP text via CTV and a local station / CBS Sports | 2027 World Series |
| dr-c01 | Bank of Canada 2.5% (28 Oct 2026) and Fed 3.75-4.00% (28 Oct 2026, 10-2) with Canada/US population and GDP 2022 | bankofcanada.ca / Al Jazeera; federalreserve.gov / Fortune | 9 Dec 2026 |
| dr-c02 | BoE 4% and ECB 2.50% with France/Germany/UK life expectancy, population, internet use 2022 | as above | 17 Dec 2026 |

## Weaker items (kept, flagged in `notes`)
- mf-c03: Wyoming Secretary of State results PDF not readable; sources are state outlets plus CBS News list. Moderate confidence.
- mf-c04: IJF pages for Baku not found by fetch; two established outlets agree (Euronews, OA Sport). Moderate confidence.
- mf-c05: mlb.com returned HTTP 406, so the league site was not opened; AP text and CBS Sports agree.
- BoE web fact is reused in mf-c01 and dr-c02, ECB in mf-c02 and dr-c02 (different folder halves).

## Dropped (could not meet rule 2)
- Bank of Japan 1.25% (30 Oct 2026, reported 8-1): boj.or.jp statement PDF fetched but unreadable; independent confirmation only from Trading Economics and a small wire summary. Dropped.
- International Emmys 2026 Best Drama (Carême, 23 Nov 2026): iemmys.tv gave no winners text, Apple newsroom page empty; only Gulf News, Hola and MacDailyNews (a blog-style site, rejected). Dropped despite a good folder pair (42nd Emmys, 2014).
- Senate Republican whip Barrasso re-elected 10 Nov 2026: Deseret News plus partisan or local outlets only, no wire or primary. Dropped.
- Relativity Terran R launch status: not retried.

## Notes for graders
- BoE vote: the Bank says 8-1; one trading site said 9-0. Items do not ask for the vote.
- Fed 10-2 vote (Cook, Hammack for a hike) is optional extra only.
- Per-head GDP figures use the folder's 2022 World Bank values and are not "current".
