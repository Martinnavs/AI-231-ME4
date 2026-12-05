#!/usr/bin/env bash
# pi_sync.sh [sync | mode demo|benchmark|auto]   (make pi-sync, make pi-mode MODE=...)
# Make the Pi's code exactly one git ref, the same way every time:
#   1. exports PI_REF (default HEAD) with git archive, never the working tree, so untracked files and
#      uncommitted edits cannot leak; refuses when tracked files under the synced folders are modified
#   2. rsyncs src, pipeline/src, pipeline/config, config, corpus and scripts to $PI_REPO with --delete
#      (files the repo dropped go too), keeping the Pi's own config/pi.env, profile.md, publish.toml (the demo repository, set on the Pi only) and pi_known_hosts
#   3. makes the shell scripts executable (git on the laptop's disk stores them as 644, and a service whose
#      script is not executable fails with 203/EXEC)
#   4. writes $PI_REPO/.deployed (commit, ref, date, a hash of the dependency files) and warns when the
#      dependency files changed since the last sync: the Pi's venvs are not rebuilt here
#   5. sets the search mode the agent's search server reads (demo = unconstrained Tavily, benchmark = Google
#      first, auto = decided by the Tavily credit thresholds)
#   6. restarts pi-speaker and pi-agent, waits for their ports
#   7. verifies: every synced file matches the ref by checksum, both services are active, the router is
#      reachable from the Pi, and prints the search mode the Pi's search server will use
#   (optional) PI_CORPUS=<ingest dir with corpus.db> PI_CORPUS_RAW=<folder of the raw files>: copies both to
#      $PI_CORPUS_DEST (default ~/me4-corpus) and points --docs-db/--docs-dir in the Pi's pi.env at them, before the restart
#   PI_GLM=on (default) | off: with the freeze flags, also DOC_HARD_MODE (spoken "use GLM"), DOC_EXPORT and DOC_OUTBOX
#      ("give me the file", served on the Pi's port 8765); off leaves them out
#   PI_DOCWEB=on (default) | off: with the freeze flags, also DOC_DOCWEB and DOC_COMPOUND_BUDGET_S=15 (the web half of doc+web questions)
#   PI_DOC_FLAGS=freeze (default) | off | keep: writes the shipped document-lane flags (DOC_LANE=wholedoc, DOC_MULTIFILE,
#      DOC_LOOP, ...) into the Pi's pi.env on every sync (off removes them, keep leaves pi.env as it is). Without them the
#      Pi runs the legacy lane (top-1 file, checks), which is NOT the configuration `make ask` and every reported number
#      use (scripts/ask_docs.py DEFAULT_FLAGS)
# Variables: PI_REF (default HEAD)  PI_RESTART=all|agent|none (default all)
#            PI_CORPUS, PI_CORPUS_RAW, PI_CORPUS_DEST (see above)
#            PI_SEARCH_MODE=demo|benchmark|auto|keep (default demo)  FORCE=1 (sync a ref with local edits)  DRY=1
# `mode` only changes the search mode (the search server reads it on every call, no restart).
source "$(dirname "$0")/lib.sh"
load_env
SYNC_DIRS=(src pipeline/src pipeline/config config corpus scripts)
KEEP=(--exclude=pi.env --exclude=pi.env.bak --exclude=profile.md --exclude=publish.toml --exclude=pi_known_hosts --exclude=__pycache__ '--exclude=*.pyc')
PI_REF=${PI_REF:-HEAD}
PI_RESTART=${PI_RESTART:-all}
PI_DOC_FLAGS=${PI_DOC_FLAGS:-freeze}
PI_GLM=${PI_GLM:-on}
PI_DOCWEB=${PI_DOCWEB:-on}
PI_SEARCH_MODE=${PI_SEARCH_MODE:-demo}
DEPENDENCY_FILES=(pyproject.toml uv.lock pipeline/pyproject.toml pipeline/uv.lock)
mapfile -t SSH_ARGS < <(ssh_opts)
RSH="ssh ${SSH_ARGS[*]}"
REMOTE="$PI_USER@$PI_V4"
cd "$STACK_REPO" || exit 1

set_mode() {
  case "$1" in
    demo | benchmark) pi_ssh "mkdir -p ~/.local/state/voice_agent && echo $1 > ~/.local/state/voice_agent/tavily_mode" ;;
    auto) pi_ssh "rm -f ~/.local/state/voice_agent/tavily_mode" ;;
    keep) ;;
    *) die "search mode must be demo, benchmark, auto or keep, not $1" ;;
  esac
}

show_mode() {
  [ "$DRY" = 1 ] && { say_dry "read the search mode the Pi will use"; return 0; }
  pi_ssh "cd $PI_REPO && PYTHONPATH=src .venv-mcp/bin/python -c 'from voice_agent.tavily_budget import credit_status; print(credit_status()[2])'" 2>/dev/null || echo unknown
}

dependency_hash() {
  local f
  for f in "${DEPENDENCY_FILES[@]}"; do git show "$PI_REF:$f" 2>/dev/null; done | sha256sum | cut -c1-12
}

sync_code() {
  git rev-parse --verify -q "$PI_REF^{commit}" > /dev/null || die "unknown git ref: $PI_REF"
  if [ "$PI_REF" = HEAD ] && [ "${FORCE:-0}" != 1 ] && [ "$DRY" != 1 ]; then
    git diff --quiet HEAD -- "${SYNC_DIRS[@]}" ||
      die "tracked files under ${SYNC_DIRS[*]} have uncommitted changes: commit them, or FORCE=1 to sync the commit without them"
  fi
  # a synced folder the ref does not track (e.g. corpus/ on origin/main) is skipped, not a git archive failure
  local kept=() d
  for d in "${SYNC_DIRS[@]}"; do git cat-file -e "$PI_REF:$d" 2>/dev/null && kept+=("$d"); done
  SYNC_DIRS=("${kept[@]}")
  SHA=$(git rev-parse --short=12 "$PI_REF^{commit}")
  TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
  git archive "$PI_REF" "${SYNC_DIRS[@]}" | tar -x -C "$TMP"
  echo "syncing $PI_REF ($SHA) to $REMOTE:$PI_REPO"
  local previous
  previous=$(pi_ssh "cat $PI_REPO/.deployed 2>/dev/null" 2>/dev/null | sed -n 's/^deps: //p')
  for d in "${SYNC_DIRS[@]}"; do
    run rsync -rlt --delete "${KEEP[@]}" -e "$RSH" "$TMP/$d/" "$REMOTE:$PI_REPO/$d/"
  done
  pi_ssh "cd $PI_REPO && find scripts -name '*.sh' -exec chmod +x {} +"
  DEPS=$(dependency_hash)
  pi_ssh "printf 'commit: $SHA\nref: $PI_REF\ndate: %s\ndeps: $DEPS\n' \"\$(date -Is)\" > $PI_REPO/.deployed"
  if [ -n "$previous" ] && [ "$previous" != "$DEPS" ]; then
    echo "WARNING: the dependency files (pyproject.toml, uv.lock) changed since the last sync: rebuild the Pi's venvs"
  fi
}

# DEFAULT_FLAGS of scripts/ask_docs.py (the freeze configuration) plus DOC_NARRATION=1: the wholedoc lane answers in
# one long step with nothing to show the client, which drops a silent turn after 8 s (fillers.json giveup_s); the
# narration line ("Checking <title>.") is the progress signal that moves that cap to 20 s
FREEZE_DOC_FLAGS="DOC_NARRATION=1 DOC_LANE=wholedoc DOC_MULTIFILE=1 DOC_LOOP=1 DOC_BRIDGE_HOP=1 DOC_SHEET_SQL=1 DOC_SHEET_DATES=1 DOC_AGG_ROUTE=1 DOC_LOOP_SQL_DEDUP=1 DOC_READER_RETRY=1 DOC_QUOTE_NORM=1 DOC_INTENT_COMPARE=1 DOC_CONFLICT=1"

# "use GLM" hard mode (needs the OpenRouter key file on the Pi) and the file export ("give me the file") with its outbox page
GLM_FLAGS="DOC_HARD_MODE=1 DOC_EXPORT=1 DOC_OUTBOX=1"
# the web half of "what the document says, and what is out there" questions: wider detection (DOC_DOCWEB) and a
# compound budget the wholedoc document half does not eat (default 7 s shared by split, document half and web half)
WEB_FLAGS="DOC_DOCWEB=1 DOC_COMPOUND_BUDGET_S=15"

sync_doc_flags() {
  case "$PI_DOC_FLAGS" in
    keep) return 0 ;;
    freeze | off) ;;
    *) die "PI_DOC_FLAGS must be freeze, off or keep, not $PI_DOC_FLAGS" ;;
  esac
  local lines=""
  if [ "$PI_DOC_FLAGS" = freeze ]; then
    lines=$(printf '%s\n' $FREEZE_DOC_FLAGS)
    [ "$PI_GLM" = on ] && lines="$lines"$'\n'"$(printf '%s\n' $GLM_FLAGS)"
    [ "$PI_DOCWEB" = on ] && lines="$lines"$'\n'"$(printf '%s\n' $WEB_FLAGS)"
  fi
  # the block between the markers is ours; the rest of pi.env is kept (a copy goes to pi.env.bak)
  pi_ssh "cd $PI_REPO/config && cp pi.env pi.env.bak && sed -i '/^# --- doc flags (pi_sync) ---\$/,/^# --- end doc flags ---\$/d' pi.env"
  if [ -n "$lines" ]; then
    printf '# --- doc flags (pi_sync) ---\n%s\n# --- end doc flags ---\n' "$lines" |
      pi_ssh "cat >> $PI_REPO/config/pi.env"
  fi
  echo "doc flags on the Pi: ${PI_DOC_FLAGS}"
}

sync_corpus() {
  [ -n "${PI_CORPUS:-}" ] || return 0
  [ -f "$PI_CORPUS/corpus.db" ] || die "PI_CORPUS=$PI_CORPUS has no corpus.db (run make ingest first)"
  [ -f "$PI_CORPUS/corpus.db.fts" ] || die "PI_CORPUS=$PI_CORPUS has no corpus.db.fts: the docs server refuses to start without it (re-run make ingest)"
  [ -d "${PI_CORPUS_RAW:-}" ] || die "PI_CORPUS_RAW must be the folder of the raw files the corpus was ingested from"
  local dest=${PI_CORPUS_DEST:-/home/$PI_USER/me4-corpus} f
  pi_ssh "mkdir -p $dest/raw"
  for f in corpus.db corpus.db.fts corpus.db.sheets.db corpus.db.insights.md; do
    [ -f "$PI_CORPUS/$f" ] && run rsync -t -e "$RSH" "$PI_CORPUS/$f" "$REMOTE:$dest/$f"
  done
  run rsync -rlt --delete --exclude=.rag_cache -e "$RSH" "$PI_CORPUS_RAW/" "$REMOTE:$dest/raw/"
  # AGENT_ARGS in the Pi's pi.env (kept across syncs): replace the two docs flags, keep the rest
  pi_ssh "cd $PI_REPO/config && cp pi.env pi.env.bak && sed -i -E '/^AGENT_ARGS=/{s# --docs-db [^ \"]+##;s# --docs-dir [^ \"]+##;s#\"\$# --docs-db $dest/corpus.db --docs-dir $dest/raw\"#}' pi.env && grep '^AGENT_ARGS=' pi.env"
}

check_corpus() {
  [ "$DRY" = 1 ] && return 0
  local db
  db=$(pi_ssh "sed -n 's/^AGENT_ARGS=.*--docs-db \([^ \"]*\).*/\1/p' $PI_REPO/config/pi.env")
  if [ -z "$db" ]; then echo "WARNING: the Pi's AGENT_ARGS has no --docs-db: the agent reads $HOME's default docs folder, not a corpus (set PI_CORPUS and PI_CORPUS_RAW)"
  elif pi_ssh "test -f $db"; then echo "verify: docs DB on the Pi: $db"
  else echo "WARNING: the Pi's docs DB $db does not exist: the documents are unreachable (set PI_CORPUS and PI_CORPUS_RAW)"; fi
}

restart_services() {
  local units
  case "$PI_RESTART" in
    none) return 0 ;;
    agent) units="pi-agent" ;;
    all) units="pi-speaker pi-agent" ;;
    *) die "PI_RESTART must be all, agent or none, not $PI_RESTART" ;;
  esac
  pi_ssh "systemctl --user reset-failed $units 2>/dev/null; systemctl --user restart $units"
  if [ "$DRY" = 1 ]; then say_dry "wait for ports $PORT_AGENT and $PORT_PI_SPEAKER on the Pi"; return 0; fi
  pi_ssh "for i in \$(seq 1 45); do ss -ltn | grep -q ':$PORT_AGENT ' && ss -ltn | grep -q ':$PORT_PI_SPEAKER ' && exit 0; sleep 2; done; exit 1" ||
    die "the Pi services did not come up in 90 s: journalctl --user -u pi-agent on the Pi"
}

verify() {
  if [ "$DRY" = 1 ]; then say_dry "verify checksums, services, router reachability"; return 0; fi
  local d diff bad=0
  for d in "${SYNC_DIRS[@]}"; do
    diff=$(rsync -rltnc --delete -i "${KEEP[@]}" -e "$RSH" "$TMP/$d/" "$REMOTE:$PI_REPO/$d/" | grep -v '^\.d' || true)
    if [ -n "$diff" ]; then echo "MISMATCH in $d:"; echo "$diff" | head -5; bad=1; fi
  done
  [ "$bad" = 0 ] && echo "verify: every synced file matches $SHA"
  local active
  active=$(pi_ssh "systemctl --user is-active pi-speaker pi-agent" | tr '\n' ' ')
  echo "verify: services $active"
  case "$active" in "active active ") ;; *) bad=1 ;; esac
  local router
  router=$(pi_ssh "curl -s -m3 -o /dev/null -w '%{http_code}' http://$LAPTOP_IP:$PORT_ROUTER/health" 2>/dev/null || true)
  if [ "$router" = 200 ]; then echo "verify: the router answers the Pi"; else echo "WARNING: the router does not answer the Pi (http ${router:-none}): make up on the laptop"; fi
  local lane
  lane=$(pi_ssh "sed -n 's/^DOC_LANE=//p' $PI_REPO/config/pi.env" 2>/dev/null || true)
  if [ "${lane:-legacy}" = wholedoc ]; then echo "verify: the Pi runs the wholedoc lane (the freeze configuration)"
  else echo "WARNING: the Pi runs the legacy lane (no DOC_LANE=wholedoc in pi.env): answers differ from make ask; PI_DOC_FLAGS=freeze"; fi
  local glm
  glm=$(pi_ssh "sed -n 's/^DOC_HARD_MODE=//p' $PI_REPO/config/pi.env" 2>/dev/null || true)
  if [ "${glm:-0}" = 1 ]; then echo "verify: \"use GLM\" hard mode is on (needs the OpenRouter key on the Pi)"
  else echo "verify: \"use GLM\" hard mode is OFF on the Pi (the spoken cue is ignored); PI_GLM=on"; fi
  echo "verify: the search mode on the Pi is $(show_mode)"
  [ "$bad" = 0 ] || die "verification failed"
}

case "${1:-sync}" in
  sync)
    sync_code
    set_mode "$PI_SEARCH_MODE"
    sync_corpus
    sync_doc_flags
    restart_services
    verify
    check_corpus
    echo "Pi is at $SHA ($PI_REF)"
    ;;
  mode)
    [ -n "${2:-}" ] || die "usage: pi_sync.sh mode demo|benchmark|auto"
    set_mode "$2"
    echo "search mode on the Pi: $(show_mode)"
    ;;
  *) die "usage: pi_sync.sh [sync | mode demo|benchmark|auto]" ;;
esac
