.DEFAULT_GOAL := help
.PHONY: setup-gate text-up text text-down setup-kitten setup-router pi-sync pi-mode help check test pipeline-sync pipeline-check pipeline-test agent-dryrun agent-server check-all test-all \
        pi-detect up up-laptop up-pi restart-agent down status talk pi-check pi-clips pi-env pi-firewall pi-tune pi-netem \
        spotify-login calibrate doctor-tools addressee-replay chain-eval-list chain-eval-dry chain-eval test-chain \
        setup ingest ocr-status ask ui outbox eval-regression eval-judge freeze-check demo run

help: ## List documented targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:[^#]*## /\t/' | sort | awk -F'\t' '{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# Pi + laptop stack: settings. Override on the command line, e.g. make up ROUTER_MODEL=router-350m-kd-s0 DRY=1
ROUTER_MODEL ?= router-350m-kd-web4-s0-unverified
ROUTER_THREADS ?= 3
GGUF_TOOLS ?= $(HOME)/work/gguf-tools
ENTITIES ?= $(if $(wildcard config/entities-docs.json),config/entities-docs.json,config/entities.json)
KITTEN_VOICE ?= Jasper
KITTEN_SITE ?= $(HOME)/work/tts-bakeoff/venv/lib/python3.12/site-packages
SPEECH_ARGS ?=
AGENT_ARGS ?=
TALK_ARGS ?=
NOTE ?=
PI_START ?= ssh
PI_RUN_SECONDS ?= 7200
PI_ENV_MAX_AGE_MIN ?= 120
DRY ?= 0
export ROUTER_MODEL ROUTER_THREADS GGUF_TOOLS ENTITIES KITTEN_VOICE KITTEN_SITE SPEECH_ARGS AGENT_ARGS TALK_ARGS NOTE PI_START PI_RUN_SECONDS PI_ENV_MAX_AGE_MIN DRY
# pi-detect also takes PI_USER, PI_KEY, PI_REPO, PI_AUDIO_DEVICE, PI_AUDIO_PATTERN on the command line (exported by make).

pi-detect: ## (laptop) find the Pi on the cable, write config/pi.env; read-only on the Pi
	scripts/stack/pi_detect.sh

up: ## (laptop) router, speech server, Pi speaker and device tools, agent server + document path (ME4_UI=1 upload UI, DOC_OUTBOX=1 outbox); detects the Pi first if needed
	scripts/stack/up.sh all

run: up ## (laptop) alias for make up (voice + document stack; ME4_UI=1 starts upload UI, DOC_OUTBOX=1 enables outbox)

up-laptop: ## (laptop) router, speech server, agent server only
	scripts/stack/up.sh laptop

up-pi: ## (laptop) start only the Pi speaker and device tools over ssh
	scripts/stack/up.sh pi

restart-agent: ## (laptop) restart only the agent server (after the Pi tools came up)
	scripts/stack/up.sh agent

down: ## (laptop) stop what make up started: laptop by PID file, then the Pi services
	scripts/stack/down.sh all

status: ## (laptop) read-only: cable, Pi ping, ports. PI_LOGS=1 adds the Pi logs and temperature
	scripts/stack/status.sh $(if $(PI_LOGS),pi)

setup-gate: ## (laptop, network, once) build the changeable-question classifier out/models/eg-e5 (EverGreen, ONNX int8, 118 MB); without it the regex is used
	scripts/export_gate_onnx.sh

text-up: ## (laptop) text mode: router + agent server, no speech server, speaker or Pi (NO_ROUTER=1: Gemini only)
	NO_ROUTER=$(NO_ROUTER) scripts/stack/up.sh text

text: ## (laptop) the terminal chat against the text-mode agent server (make text-up first)
	scripts/text/chat.sh

text-down: ## (laptop) stop what make text-up started
	scripts/stack/down.sh text

talk: ## (laptop) the live loop in the foreground; needs the microphone
	scripts/stack/talk.sh

calibrate: ## (laptop) room calibration + the six baseline phrases + Spotify through the Pi speaker, your voice over it and a background voice (sets --voice-gate-db auto); HEADSET=1 headset mic; QUICK=1 skips music and background; needs you at the mic
	scripts/calibrate.sh $(if $(HEADSET),--headset)

doctor-tools: ## (laptop) what the delegate sandbox can do with git, GitHub, Hugging Face, and whether your profile is in place (free; --offline skips the network)
	.venv/bin/python scripts/delegate_doctor.py

addressee-replay: ## (laptop, free) replay the addressee gate over the logged turns and the benchmark texts; DECL=1 also tries the opt-in statement rule
	.venv/bin/python scripts/addressee_replay.py $(if $(DECL),--declaratives)

chain-eval-list: ## (laptop, free) the chain evaluation scenarios and the estimated cost of one pass
	pipeline/.venv/bin/python scripts/chain_eval.py --list

chain-eval-dry: ## (laptop, free) the chain evaluation against fakes: checks the harness, no network, no spend
	.venv/bin/python scripts/chain_eval.py --dry

chain-eval: ## (laptop, SPENDS about $0.01 per scenario) live chain evaluation; needs YES=1. SEED=n MAX_USD=0.19 ONLY=id,id SEEDS=k
	@test "$(YES)" = "1" || { echo "this calls Gemini, Tavily and the Haiku delegate (about \$$0.08 for all 8 scenarios): add YES=1"; exit 1; }
	pipeline/.venv/bin/python scripts/chain_eval.py --max-usd $(or $(MAX_USD),0.19) --seed $(or $(SEED),1) $(if $(SEEDS),--seeds $(SEEDS)) $(if $(ONLY),--only $(ONLY))

test-chain: ## (laptop, free) the tests behind the addressee gate, the delegate doctor, the chain state, the scratchpad and the chain evaluation
	.venv/bin/python -m pytest -q tests/doc_chat/test_addressee.py tests/mcp_servers tests/agent tests/test_chain_eval.py
	cd pipeline && .venv/bin/python -m pytest -q tests/test_chain_state.py tests/test_chain_wiring.py tests/test_scratchpad.py

entities: ## (laptop) speech names for your corpus: make entities DB=out/me4/corpus.db (adds course codes, titles, titled people to config/entities-docs.json; make up uses that file when it exists)
	@test -n "$(DB)" || { echo "usage: make entities DB=out/<corpus>/corpus.db" >&2; exit 2; }
	uv run python scripts/make_entities.py --db "$(DB)" --merge $(if $(wildcard config/entities-docs.json),config/entities-docs.json,config/entities.json) -o config/entities-docs.json

pi-check: ## (run ON the Pi) config/pi.env, venv, token mode, audio device, the six clips
	scripts/stack/pi_check.sh

pi-sync: ## (laptop) make the Pi's code exactly PI_REF (default HEAD), the same way every time: rsync with --delete, scripts executable, search mode PI_SEARCH_MODE=demo|benchmark|auto|keep (default demo), ship a corpus with PI_CORPUS=<ingest dir> PI_CORPUS_RAW=<raw folder> (copies corpus.db, .fts, .sheets.db and the raw files to the Pi, points --docs-db/--docs-dir at them), restart pi-speaker and pi-agent (PI_RESTART=all|agent|none), verify by checksum
	scripts/stack/pi_sync.sh sync

pi-mode: ## (laptop) only the Pi's search mode, no restart: make pi-mode MODE=demo|benchmark|auto (demo = unconstrained Tavily; benchmark = Google first)
	scripts/stack/pi_sync.sh mode $(MODE)

pi-clips: ## (laptop) regenerate tests/fixtures/pi_echo and rsync it to the Pi
	scripts/stack/pi_clips.sh

pi-env: ## (laptop) copy config/pi.env to the Pi's repo
	scripts/stack/pi_env.sh

pi-firewall: ## (laptop, sudo) open the router, speech and music-resolver ports to the Pi in the cable's firewalld zone
	scripts/stack/pi_firewall.sh

pi-tune: ## (laptop, sudo on the Pi) latency: Pi CPU governor performance + Wi-Fi power save off (both persistent), laptop power profile performance
	scripts/stack/pi_tune.sh

pi-netem: ## (laptop, sudo on the Pi) simulate a poor link on the Pi's Wi-Fi: MODE=cellular|bad|offline|off|status (auto-removed after 30 min)
	scripts/stack/pi_netem.sh $(or $(MODE),status)

# Root project: speech side (lan_speech, doc_chat, audio_engine, bench, voice_agent).
check:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

test:
	uv run pytest -q

# pipeline/: the Pipecat side, a separate uv project with its own lock and venv, because
# pipecat-ai pins onnxruntime~=1.24 and soundfile~=0.13 (see pipeline/pyproject.toml).
pipeline-sync:
	cd pipeline && uv sync

pipeline-check:
	cd pipeline && uv run ruff check . && uv run ruff format --check . && uv run mypy

pipeline-test:
	cd pipeline && uv run pytest -q

# The agent (native Gemini, smart_home + the docs MCP server); reads API keys from ~/.secrets.
# Stress dry run over pipeline/config/eval/agent_prompts.jsonl (costs cents). LIMIT=<n prompts>
agent-dryrun:
	cd pipeline && uv run python -m voice_pipeline.dryrun $(if $(LIMIT),--limit $(LIMIT))

# Agent server for `doc_chat --llm agent` (ws://127.0.0.1:8781). LIVE=<ME2 dashboard URL, optional>
agent-server:
	cd pipeline && uv run python -m voice_pipeline.agent_server $(if $(LIVE),--live $(LIVE))

check-all: check pipeline-check

test-all: test pipeline-test
setup-kitten: ## (laptop, network, once) install the Kitten TTS voice the speech server uses (scripts/setup_kitten.sh; KITTEN_VENV=... to move it)
	scripts/setup_kitten.sh

setup-router: ## (laptop, network, about 250 MB, once) download the published router GGUF and a prebuilt llama.cpp into ~/work/gguf-tools (scripts/setup_router.sh); retrained your own router: scripts/setup_router_gguf.sh
	scripts/setup_router.sh

spotify-login: ## (laptop) one-time Spotify OAuth login via browser
	uv run --offline python scripts/spotify_login.py

# ME4 document stack + demo + evaluation recipes.
FREEZE_FLAGS ?= DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_LOOP_SQL_DEDUP=1,DOC_READER_RETRY=1,DOC_QUOTE_NORM=1,DOC_INTENT_COMPARE=1,DOC_CONFLICT=1
RUFF ?= $(shell command -v ruff 2>/dev/null || echo .venv/bin/ruff)
RUFF_PATHS ?= src pipeline/src scripts/ask_docs.py scripts/ocr_status.py

setup: ## (laptop, network, once) sync root and pipeline venvs and check secret file names (never prints values)
	uv sync
	$(MAKE) pipeline-sync
	@echo "Secret file status (filenames only; values are never read):"
	@for f in "$(HOME)/.secrets/google-ai-studio/api-key.txt" "$(HOME)/.secrets/openrouter/api-key.txt" "$(HOME)/.secrets/tavily/api-key.txt" "$(HOME)/.config/lan_speech_token"; do \
		if [ -e "$$f" ]; then echo "  [present] $$f"; else echo "  [missing] $$f"; fi; \
	done

ingest: ## (laptop|Pi, free unless OCR=vision) ingest ZIP=<zip or folder> [OUT=out/corpus] [OCR=local|vision|auto] [VISION_MAX_USD=0.10]
	@test -n "$(ZIP)" || { echo "usage: make ingest ZIP=<zip-or-folder> [OUT=out/corpus] [OCR=auto|local|vision] [VISION_MAX_USD=0.10]" >&2; exit 2; }
	@out_dir="$(or $(OUT),out/corpus)"; \
	ocr_mode="$(or $(OCR),auto)"; \
	max_usd="$(or $(VISION_MAX_USD),0.10)"; \
	mkdir -p "$$out_dir"; \
	case "$$ocr_mode" in \
		local) \
			echo "ingest: OCR_BACKEND=local"; \
			VOICE_AGENT_RAG_SHEET_SQL=1 OCR_BACKEND=local PYTHONPATH=src .venv/bin/python -m voice_agent.rag.ingest "$(ZIP)" --out "$$out_dir/corpus.db" --ocr ;; \
		vision) \
			echo "ingest: OCR_BACKEND=vision (VISION_OCR_MAX_USD=$$max_usd)"; \
			VOICE_AGENT_RAG_SHEET_SQL=1 OCR_BACKEND=vision VISION_OCR_MAX_USD="$$max_usd" PYTHONPATH=src .venv/bin/python -m voice_agent.rag.ingest "$(ZIP)" --out "$$out_dir/corpus.db" --ocr ;; \
		auto) \
			if [ -s "$(HOME)/.secrets/openrouter/api-key.txt" ]; then \
				echo "ingest: OCR=auto -> OCR_BACKEND=vision (VISION_OCR_MAX_USD=$$max_usd)"; \
				VOICE_AGENT_RAG_SHEET_SQL=1 OCR_BACKEND=vision VISION_OCR_MAX_USD="$$max_usd" PYTHONPATH=src .venv/bin/python -m voice_agent.rag.ingest "$(ZIP)" --out "$$out_dir/corpus.db" --ocr; \
			else \
				echo "ingest: OCR=auto -> OCR_BACKEND=local (no OpenRouter key)"; \
				VOICE_AGENT_RAG_SHEET_SQL=1 OCR_BACKEND=local PYTHONPATH=src .venv/bin/python -m voice_agent.rag.ingest "$(ZIP)" --out "$$out_dir/corpus.db" --ocr; \
			fi ;; \
		*) \
			echo "error: OCR must be local, vision, or auto (got '$$ocr_mode')" >&2; exit 2 ;; \
	esac

ocr-status: ## (laptop|Pi, free) show pending/read/skipped OCR image counts for OUT=<dir or db>
	.venv/bin/python scripts/ocr_status.py "$(or $(OUT),out/corpus)"

ask: ## (laptop|Pi, free with ANSWERER=qwen|fake; spends with gemini) ask one question Q="..." [OUT=out/corpus] [ANSWERER=qwen] [MAX_USD=]
	@test -n "$(Q)" || { echo "usage: make ask Q=\"...\" [OUT=out/corpus] [ANSWERER=qwen|gemini|openrouter|fake] [MAX_USD=0.05]" >&2; exit 2; }
	pipeline/.venv/bin/python scripts/ask_docs.py --out "$(or $(OUT),out/corpus)" --question "$(Q)" --answerer "$(or $(ANSWERER),qwen)" $(if $(MAX_USD),--max-usd "$(MAX_USD)") $(if $(FLAGS),--flags "$(FLAGS)")

ui: ## (laptop|Pi, free) start the LAN document upload UI [PORT=8780] [UI_WORKSPACE=~/me4-workspace]
	UI_WORKSPACE="$(or $(UI_WORKSPACE),$(HOME)/me4-workspace)" PYTHONPATH=src .venv/bin/python -m voice_agent.ui.upload_server --port "$(or $(PORT),8780)"

outbox: ## (laptop|Pi, free) serve the LAN outbox folder [PORT=8765] [OUTBOX_DIR=~/.cache/me4/outbox]
	OUTBOX_DIR="$(or $(OUTBOX_DIR),$(HOME)/.cache/me4/outbox)" PYTHONPATH=pipeline/src pipeline/.venv/bin/python -c 'import signal; from voice_pipeline import outbox; d = outbox.resolve_outbox_dir(); d.mkdir(parents=True, exist_ok=True); box = outbox.Outbox(d); box._refresh_index_locked(); port = int("$(or $(PORT),8765)"); srv = outbox.serve(d, port=port); assert srv is not None, f"could not bind port {port}"; print(f"outbox: {outbox.site_url(port)} ({d})", flush=True); signal.pause()'

eval-regression: ## (laptop, free, needs local Qwen relay) run the Qwen regression battery via scripts/ci_gate.py [GOLDEN=eval/me4zip_sealed] [CORPUS_DIR=out/sql-corpus] [OUT=out/eval-regression]
	@golden="$(or $(GOLDEN),eval/me4zip_sealed)"; \
	corpus_dir="$(or $(CORPUS_DIR),out/sql-corpus)"; \
	out_dir="$(or $(OUT),out/eval-regression)"; \
	mkdir -p "$$out_dir"; \
	if [ ! -f "$$out_dir/corpus.db" ]; then \
		if [ -d "$$corpus_dir/corpus" ]; then cp -a "$$corpus_dir/corpus" "$$out_dir/corpus"; fi; \
		for db in "$$corpus_dir"/corpus.db*; do \
			[ -e "$$db" ] && cp -a "$$db" "$$out_dir/"; \
		done; \
	fi; \
	CI_GATE_BUDGET_S=15 .venv/bin/python scripts/ci_gate.py --stage questions --reuse-corpus --answerer qwen --tier all --golden "$$golden" --flags "$(FREEZE_FLAGS)" --out "$$out_dir"

eval-judge: ## (laptop, free, needs local Qwen relay) run the Qwen rubric judge on RUN=<out dir> GOLD=<eval dir> [JUDGE_OUT=<RUN>/rubric_judge.json]
	@test -n "$(RUN)" && test -n "$(GOLD)" || { echo "usage: make eval-judge RUN=<out-dir> GOLD=<eval-dir> [JUDGE_OUT=<RUN>/rubric_judge.json]" >&2; exit 2; }
	.venv/bin/python scripts/qwen_rubric_judge.py "$(or $(JUDGE_OUT),$(RUN)/rubric_judge.json)" "$(RUN):$(GOLD)"

freeze-check: ## (laptop, free) ruff lint + format check + root and pipeline test suites; prints one-screen PASS/FAIL
	@r_lint=FAIL; r_fmt=FAIL; r_root=FAIL; r_pipe=FAIL; rc=0; \
	if "$(RUFF)" check $(RUFF_PATHS); then r_lint=PASS; else rc=1; fi; \
	if "$(RUFF)" format --check $(RUFF_PATHS); then r_fmt=PASS; else rc=1; fi; \
	if .venv/bin/python -m pytest -q -k "ci_gate or sheet_sql or ocr or upload"; then r_root=PASS; else rc=1; fi; \
	if (cd pipeline && .venv/bin/python -m pytest -q -k "outbox or doc_reader or loop or hard_mode or analyze"); then r_pipe=PASS; else rc=1; fi; \
	printf '\n=== ME4 Freeze Check ===\n'; \
	printf '  %-24s %s\n' 'ruff check' "$$r_lint"; \
	printf '  %-24s %s\n' 'ruff format --check' "$$r_fmt"; \
	printf '  %-24s %s\n' 'root pytest' "$$r_root"; \
	printf '  %-24s %s\n' 'pipeline pytest' "$$r_pipe"; \
	exit $$rc

demo: ## (laptop|Pi, free, offline) ingest examples/sample-corpus and ask two questions end to end offline
	@demo_out="$(or $(OUT),out/demo)"; \
	mkdir -p "$$demo_out"; \
	VOICE_AGENT_RAG_SHEET_SQL=1 OCR_BACKEND=local PYTHONPATH=src .venv/bin/python -m voice_agent.rag.ingest examples/sample-corpus --out "$$demo_out/corpus.db" --ocr; \
	.venv/bin/python scripts/ocr_status.py "$$demo_out"; \
	echo "--- Demo Question 1 ---"; \
	pipeline/.venv/bin/python scripts/ask_docs.py --out "$$demo_out" --question "What is the travel meal per-diem?" --answerer fake; \
	echo "--- Demo Question 2 ---"; \
	pipeline/.venv/bin/python scripts/ask_docs.py --out "$$demo_out" --question "What is the stock and unit price of the USB-C Hub 7-Port?" --answerer fake; \
	echo ""; \
	echo "Next: ask your own question with a live local model (Qwen relay):"; \
	echo "  make ask Q=\"What is the equipment approval threshold?\" OUT=$$demo_out ANSWERER=qwen"

