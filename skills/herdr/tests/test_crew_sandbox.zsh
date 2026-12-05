#!/bin/zsh
# Sandbox of crew agents started by scripts/crew.sh:
#   1. env scrub: an agent turn never sees tracker credentials
#   2. the per-agent OpenCode config mounts only the agent's own worktree in docker, and --review gives the
#      read-only reviewer profile
# Nothing real starts: herdr, opencode and codex are PATH shims in a temp dir (same approach as
# tests/test_crew_failure_paths.zsh). Run: zsh tests/test_crew_sandbox.zsh
set -u

CREW="${0:A:h:h}/scripts/crew.sh"
T=$(mktemp -d "${TMPDIR:-/tmp}/crew-sbx.XXXXXX")
T=${T:A}
trap 'pkill -f "$T/" 2>/dev/null; rm -rf "$T"' EXIT

export HOME="$T/home" CREW_OC_DATA="$T/oc" CREW_CX_DATA="$T/cx" CREW_WORK="$T/work" CREW_TAB=off
export CREW_OC_CONFIG="${0:A:h:h}/opencode/crew.json" STUB="$T"
export PATH="$T/bin:$PATH"
mkdir -p "$T/bin" "$HOME/.claude/skills/herdr/scripts" "$CREW_WORK" "$HOME/work/widget-test" "$T/plain"
# owner settings: a temp crew.env with test values, so the generated configs must show them
export CREW_CONFIG="$T/crew.env"
cat > "$CREW_CONFIG" <<CFG
# test settings
CREW_BASE_URL=http://127.0.0.1:9/v1
CREW_API_KEY_FILE="$T/test.key"
CREW_MODEL=test-model-7
CREW_CTX_WINDOW=123456
CREW_WORK=$T/work
CREW_MAIN_REPO=$HOME/work/widget
CREW_REPO_GLOB=$HOME/work/widget-*
CREW_CC_CMD=ccgw
CREW_CC_MENU=1/2
CREW_CC_CHOICE=2
CREW_CS_CHOICE=1
CREW_GUARDRAIL_RE=REJECTED|BLOCKED
CREW_CX_MODEL=gpt-test
CREW_CX_VERSION=0.9
CFG

# credentials a coordinator shell may carry; none of them may reach an agent turn
export GITLAB_TOKEN=s1 GITLAB_PRIVATE_TOKEN=s2 GLAB_TOKEN=s3 GLAB_CONFIG_DIR=s4 MY_SECRET=s5
export CI_JOB_TOKEN=s7 GH_TOKEN=s8 GITHUB_TOKEN=s9 MY_PAT=s10 MY_API_TOKEN=s12
export KEEP_ME=visible
SECRETS=(GITLAB_TOKEN GITLAB_PRIVATE_TOKEN GLAB_TOKEN GLAB_CONFIG_DIR MY_SECRET CI_JOB_TOKEN
         GH_TOKEN GITHUB_TOKEN MY_PAT MY_API_TOKEN)

cat > "$T/bin/herdr" <<'EOF'
#!/bin/zsh
case "$1 $2" in
  "workspace create") l=${@[(i)--label]}; n=${@[l+1]}; print "w-$n:p1 term-$n" >> $STUB/panes
                      print "{\"result\":{\"root_pane\":{\"pane_id\":\"w-$n:p1\"}}}" ;;
  "pane get")  n=${3#w-}; n=${n%:p1}; print "{\"result\":{\"pane\":{\"terminal_id\":\"term-$n\",\"tab_id\":\"t1\"}}}" ;;
  "pane list") print -n '{"result":{"panes":['; s=""
               while read -r p t; do print -n "$s{\"pane_id\":\"$p\",\"terminal_id\":\"$t\"}"; s=,; done < $STUB/panes
               print ']}}' ;;
  "pane run")  zsh -c "$4" </dev/null >>$STUB/pane.log 2>&1 & ;;
  "agent get") exit 1 ;;
  *) exit 0 ;;
esac
EOF
# opencode/codex: a turn dumps its environment, the way an agent's `env` would see it
cat > "$T/bin/opencode" <<'EOF'
#!/bin/zsh
case "$1" in
  --version) print 2.0.0 ;;
  session) print '[]' ;;
  run) env > $STUB/env-oc-$(basename $PWD) ;;
esac
EOF
cat > "$T/bin/codex" <<'EOF'
#!/bin/zsh
case "$1" in
  --version) print codex-cli 0.9.3 ;;
  login) print "Logged in using ChatGPT" ;;
  exec) env > $STUB/env-cx ;;
esac
EOF
printf '#!/bin/zsh\nprint -- -\n' > "$HOME/.claude/skills/herdr/scripts/codex_usage.py"
chmod +x "$T/bin/"* "$HOME/.claude/skills/herdr/scripts/codex_usage.py"
: > "$T/panes"

pass=0 fail=0
check() {
  local desc="$1"; shift
  if "$@"; then pass=$((pass+1)); print -- "ok   $desc"; else fail=$((fail+1)); print -- "FAIL $desc"; fi
}
turn() {  # turn <agent> <env file>: send one brief, wait (max 20 s) for the env dump
  mkdir -p "$CREW_WORK/$1"; print "Task" > "$CREW_WORK/$1/task.md"; rm -f "$2"
  zsh "$CREW" send "$1" "$CREW_WORK/$1/task.md" >/dev/null 2>&1
  local i; for i in {1..40}; do [[ -s "$2" ]] && return 0; sleep 0.5; done; return 1
}
no_secrets() {  # no_secrets <env file>
  local v; for v in $SECRETS; do grep -q "^$v=" "$1" && { print -u2 "  leaked: $v"; return 1; }; done; return 0
}
jqget() { python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["permission"][sys.argv[2]]))' "$@"; }

check "help documents spawn --review" zsh -c "zsh '$CREW' help | grep -q -- '--review'"

# ---- OpenCode implementer in an project worktree
zsh "$CREW" spawn --oc toc "$HOME/work/widget-test" >/dev/null 2>&1
check "[oc] spawn wrote the per-agent config" test -s "$CREW_OC_DATA/toc/crew.json"
check "[oc] turn ran" turn toc "$T/env-oc-widget-test"
check "[oc] no tracker credential in the agent env" no_secrets "$T/env-oc-widget-test"
check "[oc] ordinary env kept (KEEP_ME, OPENCODE_CONFIG)" zsh -c "grep -q '^KEEP_ME=visible' '$T/env-oc-widget-test' && grep -q '^OPENCODE_CONFIG=' '$T/env-oc-widget-test'"
bash_rules=$(jqget "$CREW_OC_DATA/toc/crew.json" bash)
check "[oc] docker allow names the agent's own worktree" zsh -c "print -r -- ${(q)bash_rules} | grep -qF 'docker run --rm --network none -v $HOME/work/widget-test:/repo -w /repo'"
check "[oc] no worktree placeholder left" zsh -c "! grep -q '@WORKTREE@' '$CREW_OC_DATA/toc/crew.json'"
check "[cfg] gateway, model, context and paths from CREW_CONFIG" python3 -c '
import json, sys
c = json.load(open(sys.argv[1])); p = c["provider"]["gateway"]; t = sys.argv[2]
assert p["options"] == {"baseURL": "http://127.0.0.1:9/v1", "apiKey": "{file:" + t + "/test.key}"}, p
assert list(p["models"]) == ["test-model-7"] and p["models"]["test-model-7"]["limit"]["context"] == 123456, p
assert c["model"] == c["small_model"] == "gateway/test-model-7", c["model"]
e = c["permission"]["edit"]; x = c["permission"]["external_directory"]
assert e[t + "/work/*"] == "deny" and list(e)[-1] == t + "/work/toc/*", e
assert x[t + "/work/*"] == "allow" and x[t + "/home/.claude/skills/herdr/templates/*"] == "allow", x
assert c["permission"]["bash"]["docker run* -v " + t + "/home/work/widget:*"] == "deny"
assert "${" not in json.dumps(c)' "$CREW_OC_DATA/toc/crew.json" "$T"
check "[cfg] environment overrides the file" zsh -c "CREW_MODEL=env-model zsh '$CREW' spawn --oc tenv '$T/plain' >/dev/null 2>&1 && grep -q 'gateway/env-model' '$CREW_OC_DATA/tenv/crew.json'"
grep -v '^CREW_MODEL=' "$CREW_CONFIG" > "$T/no-model.env"
missing_key() {
  local out; out=$(CREW_CONFIG="$T/no-model.env" zsh "$CREW" spawn --oc tmiss "$T/plain" 2>&1) && return 1
  [[ "$out" == *'missing required config: CREW_MODEL'* && ! -e "$CREW_OC_DATA/tmiss" ]]
}
check "[cfg] missing required key fails with its name, nothing spawned" missing_key
print 'CREW_BOGUS=1' > "$T/bogus.env"; cat "$CREW_CONFIG" >> "$T/bogus.env"
check "[cfg] unknown key refused" zsh -c "CREW_CONFIG='$T/bogus.env' zsh '$CREW' status 2>&1 | grep -q 'unknown key CREW_BOGUS'"
check "[cfg] help works without a config" zsh -c "CREW_CONFIG='$T/none.env' zsh '$CREW' help | grep -q spawn"

# ---- OpenCode agent outside an project worktree: no docker allow at all
zsh "$CREW" spawn tplain "$T/plain" >/dev/null 2>&1
check "[oc] non-project cwd gets no docker allow" zsh -c "! grep -q 'docker run --rm --network none' '$CREW_OC_DATA/tplain/crew.json'"

# ---- OpenCode reviewer profile
zsh "$CREW" spawn --review yoda "$HOME/work/widget-test" >/dev/null 2>&1
check "[oc] --review spawned" test -s "$CREW_OC_DATA/yoda/crew.json"
edit_rules=$(jqget "$CREW_OC_DATA/yoda/crew.json" edit)
check "[oc] reviewer edit: deny all, allow own .work" zsh -c "print -r -- ${(q)edit_rules} | python3 -c 'import json,sys; e=json.load(sys.stdin); k=list(e); assert e[\"*\"]==\"deny\" and k.index(\"*\")==0, e; assert e[\"$T/work/yoda/*\"]==\"allow\" and k[-1].endswith(\"/yoda/*\"), e'"
check "[oc] reviewer git commit denied" zsh -c "python3 -c 'import json,sys; b=json.load(open(sys.argv[1]))[\"permission\"][\"bash\"]; assert b.get(\"git commit*\")==\"deny\"' '$CREW_OC_DATA/yoda/crew.json'"
check "[oc] reviewer state recorded" test "$(cat "$CREW_OC_DATA/yoda/role" 2>/dev/null)" = review
check "[cc] --review with ccgw is refused" zsh -c "! zsh '$CREW' spawn --cc --review x '$T/plain' >/dev/null 2>&1"

# ---- Codex agent
zsh "$CREW" spawn --cx tcx "$T/plain" >/dev/null 2>&1
check "[cx] turn ran" turn tcx "$T/env-cx"
check "[cx] no tracker credential in the agent env" no_secrets "$T/env-cx"
check "[cx] ordinary env kept" grep -q '^KEEP_ME=visible' "$T/env-cx"

# ---- --agent NAME (advisors as visible Claude Code panes): the flag reaches the claude command line
mkdir -p "$HOME/.claude/agents"; print -- "---" > "$HOME/.claude/agents/advisor.md"
printf '#!/bin/zsh\nprint -r -- "$*" > $STUB/cs-args\nsleep 30\n' > "$T/bin/csstub"; chmod +x "$T/bin/csstub"
spawn_args() {  # spawn_args <spawn options...>: run spawn until the launcher is invoked, print its argv
  rm -f "$STUB/cs-args"
  zsh "$CREW" spawn "$@" >/dev/null 2>&1 &
  local pid=$! i; for i in {1..20}; do [[ -s "$STUB/cs-args" ]] && break; sleep 0.5; done
  kill $pid 2>/dev/null; pkill -f "$T/bin/csstub" 2>/dev/null; cat "$STUB/cs-args" 2>/dev/null
}
export CREW_CS_CMD="csstub --model sonnet"
NOSUB="Agent,Task,Workflow,SendMessage,ListAgents"
args=$(spawn_args --cs --agent advisor tk "$T/plain")
check "[agent] --cs --agent reaches the claude command line" test "$args" = "--model sonnet --agent advisor --disallowedTools $NOSUB"
args=$(spawn_args --cs tnoagent "$T/plain")
check "[agent] without --agent the command line is unchanged" test "$args" = "--model sonnet --disallowedTools $NOSUB"
refused() {  # refused <text> <spawn options...>: spawn fails with <text> and never reaches the launcher
  local want="$1" out; shift; rm -f "$STUB/cs-args"
  out=$(zsh "$CREW" spawn "$@" 2>&1) && return 1
  [[ "$out" == *"$want"* && ! -e "$STUB/cs-args" ]]
}
check "[agent] unknown agent file is refused" refused "no such agent" --cs --agent ghost tg "$T/plain"
check "[agent] bad agent name is refused" refused "must match" --cs --agent 'Bad;x' tb "$T/plain"
check "[agent] --agent with OpenCode is refused" refused "Claude Code option" --oc --agent advisor to "$T/plain"
check "help documents --agent" zsh -c "zsh '$CREW' help | grep -q -- '--agent NAME'"

print -- "---- $pass passed, $fail failed"
(( fail == 0 ))
