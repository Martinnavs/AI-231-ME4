# Ticket 431: trusted-source priority lists for web answers (UP first), with provenance tags

Owner idea 2026-12-05: build a list of first-priority websites the agent checks and trusts during web search for UP-related questions. Evidence (Sonnet web verification, `eval/me4zip_hard/web_verification_2026-12-05.md`): official UP pages verified (upd.edu.ph officials page, coe.upd.edu.ph MEng AI, pages.upd.edu.ph AI program and catalog, crs.upd.edu.ph catalog); a blog (engineerdee.com) produced an unverifiable claim the agent had repeated; a UP OVPDX page described a different campus offering. Read `docs/TOMBSTONES.md` first.

## Design (generic registry; UP is the first topic; flag `DOC_TRUSTED_SOURCES`, default OFF; off = every web path byte-identical)
1. `src/voice_agent/trusted_sources.py` (new, stdlib only, no I/O except an optional JSON read): data model `Topic(name, cues: tuple[regex], official: tuple[domain], secondary: tuple[domain], avoid: tuple[domain], note)`; registry loaded from `config/trusted_sources.json` (path override env `TRUSTED_SOURCES_FILE`), falling back to a built-in default with the UP topic when the file is missing or invalid.
   - UP topic seed: cues `UP Diliman`, `UPD`, `University of the Philippines`, `UP Cebu|Manila|Los Ba[nñ]os|Visayas|Mindanao`, `UP <unit>` forms (word-boundary, case-insensitive; a bare `up` never matches); official: `upd.edu.ph`, `up.edu.ph` (subdomains included: `coe.upd.edu.ph`, `pages.upd.edu.ph`, `crs.upd.edu.ph`, `ovpdx.up.edu.ph`); secondary: `ched.gov.ph`, `gov.ph`, `edu.ph` (other institutions' official sites, labelled secondary for UP facts); avoid: `engineerdee.com` (unverified blog) plus a generic list of content-farm patterns left empty by default.
   - Functions: `match_topics(text: str) -> list[Topic]`; `classify(url: str, topics) -> "official"|"secondary"|"avoid"|"other"` (parse the host with `urllib.parse`; match by exact host or `host.endswith("." + domain)` only; lookalikes `upd.edu.ph.evil.com`, `notup.edu.ph`, `upd-edu.ph`, userinfo tricks `https://upd.edu.ph@evil.com/`, ports, uppercase, trailing dot all handled); `search_hint(topics) -> str` (one or two sentences added to the web system prompt: "Check these sites first: <official domains>. Use other sites only to corroborate and say so. Never present a fact that only a non-official site supports as confirmed."); `provenance(sources: Sequence[tuple[str,str]], topics) -> Provenance(official: list[host], secondary: list[host], other: list[host], avoid: list[host])`; `tag(prov) -> str` the short spoken suffix: official present -> ` Official source: <name of first official site spoken without "www">.`; none official -> ` I could not confirm this on an official UP page.`; avoid-only -> ` This comes from an unofficial source I would not rely on.`.
2. Wiring (all behind the flag, topic-gated: a question that matches no topic takes today's path unchanged):
   - `pipeline/src/voice_pipeline/hard_mode.py::make_hard_web` and `scripts/ci_gate.py::make_openrouter_web`: when topics match the question, append `search_hint` to the system prompt; after the reply, compute `provenance` from the citation URLs (the OpenRouter reply's `annotations`); if there is NO official citation and the call budget allows, ONE retry with the official domains named in the question text ("Search upd.edu.ph and up.edu.ph for: <question>"); append `tag(prov)` to the returned text; citations from `avoid` hosts are dropped from the "Sources:" list.
   - `src/voice_agent/mcp_servers/gemini_grounding.py` (production web): when topics match, add `search_hint` to `SYSTEM`/`SYSTEM_RESEARCH` for that call; `Grounded.sources` already carries `(title, uri)`: use `provenance` for the attribution (`attribute`/`source_sentence` say "the official UP Diliman site" when official) and append `tag`; a reply whose only sources are `avoid`/`other` for a matched topic is marked unconfirmed (the existing hedge path `_is_hedged_web` in `doc_reader.py` must treat the unconfirmed tag as a hedge so it is not spoken as a confirmed fact; add the tag text to that check).
   - `doc_reader.py` web half: the tag/provenance sentence stays attached to the web text; no other change.
3. `config/trusted_sources.json` (new): the registry in JSON (UP seed above), with a `"comment"` field explaining how to add a topic (e.g. DTI/e-Presyo for Philippine retail prices could be added later, NOT in this ticket).

## Files
- src/voice_agent/trusted_sources.py (new)
- config/trusted_sources.json (new)
- pipeline/src/voice_pipeline/hard_mode.py (edit: hint + retry + tag in `make_hard_web`)
- scripts/ci_gate.py (edit: the same in `make_openrouter_web` only)
- src/voice_agent/mcp_servers/gemini_grounding.py (edit: hint + attribution + tag, topic-gated)
- pipeline/src/voice_pipeline/doc_reader.py (edit: `_is_hedged_web` also true for the unconfirmed tag)
- tests/test_trusted_sources_431.py (new, root venv), pipeline/tests/test_hard_mode_trusted_431.py (new)
- docs/tickets/431-trusted-sources.md (append Execution Log)

## Acceptance Criteria
1. `classify` table >= 25 cases including all lookalike/userinfo/port/case tricks above (none of the lookalikes may classify official); `match_topics` table >= 14 cases (UP cues vs `pick up`, `grow up`, `up to 5`, `UPS`, `Upton`, other universities).
2. `provenance`/`tag` cases: official only, official + other, none official, avoid only, no sources, matched topic with an empty source list.
3. Web seam with fake transports: matched topic -> hint in the system prompt and a single retry when no official citation, no retry when an official citation is present, no retry and unchanged text for an unmatched question; avoid hosts dropped from "Sources:"; budget/call cap respected.
4. `gemini_grounding` unit tests with the existing fakes: hint present only for matched topics; attribution text names the official site; unconfirmed tag appended; with the flag off the prompts and outputs are byte-identical.
5. `_is_hedged_web` treats the unconfirmed tag as a hedge (test) and still passes its existing tests.
6. Existing `hard_mode`, `ci_gate`, `doc_reader`, `gemini_grounding` tests untouched and green. Ruff-clean (line length 100, sorted imports, `from __future__ import annotations`).

## Non-Goals
No domain restriction of the search engine itself (Google grounding cannot), no new topics beyond UP, no crawling or caching pages, no change to the local document lane, no commits by implementers.

## Execution Log
