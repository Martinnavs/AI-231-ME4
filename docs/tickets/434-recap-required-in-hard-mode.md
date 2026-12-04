# Ticket 434: the RECAP notebook is REQUIRED on every DeepSeek (hard mode) turn

Owner decision 2026-12-05: "require recap notebook for all deepseek calls, yes a bit expensive but worth the risk".
- Done (v2/main): `DOC_HARD_MODE` (default OFF) now gates the "use DeepSeek" cue (`hard_mode.hard_mode_enabled()`, `agent_server._ask_docs`); the cue is still stripped and the turn takes the default Gemini path with a warning. Reason: hard mode (417) was merged before the RECAP, so it must not run without it.
- To do after tickets 420 and 433 are merged (same files, `doc_loop.py`, `agent_server.py`, `ci_gate.py`): in hard mode the RECAP is ON by default (`DOC_HARD_RECAP` becomes a kill switch: only the value `0` disables it, and a turn with it disabled must log a warning and refuse hard mode); `CI_GATE_HARD_MODE=1` implies the RECAP; the gate and the production wiring both assert it. Then set `DOC_HARD_MODE` on in the freeze flag table.
- Acceptance: a hard-mode turn without the RECAP cannot happen (test), the RECAP trace is present on every hard-mode row (gate test), flag-off/non-hard behaviour unchanged.
