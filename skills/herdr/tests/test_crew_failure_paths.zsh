#!/bin/zsh
# Failure paths of the headless crew harnesses (OpenCode, Codex) in scripts/crew.sh.
#   1. a killed turn must not leave "working" in the state file (trap in the generated run.sh)
#   2. wait must flag a turn that left no report, or only a report older than the send (NO-REPORT, exit 3)
# Nothing real starts: herdr, opencode, codex and codex_usage.py are PATH/HOME shims in a temp dir.
# Run: zsh tests/test_crew_failure_paths.zsh
set -u
zmodload -F zsh/stat b:zstat

CREW="${0:A:h:h}/scripts/crew.sh"
T=$(mktemp -d "${TMPDIR:-/tmp}/crew-test.XXXXXX")
trap 'pkill -f "$T/" 2>/dev/null; rm -rf "$T"' EXIT

export HOME="$T/home" CREW_OC_DATA="$T/oc" CREW_CX_DATA="$T/cx" CREW_WORK="$T/work" CREW_TAB=off
export CREW_OC_CONFIG="$T/crew.json" STUB="$T"
export PATH="$T/bin:$PATH"
mkdir -p "$T/bin" "$HOME/.claude/skills/herdr/scripts" "$CREW_WORK"
print '{"permission":{"edit":{}}}' > "$CREW_OC_CONFIG"
# owner settings: every required key, test values
export CREW_CONFIG="$T/crew.env"
print -lr -- CREW_BASE_URL=http://127.0.0.1:9/v1 CREW_API_KEY_FILE=$T/test.key CREW_MODEL=test-model \
  CREW_CTX_WINDOW=1000 CREW_MAIN_REPO=$T/main "CREW_REPO_GLOB=$T/widget-*" CREW_CC_CMD=ccgw \
  'CREW_GUARDRAIL_RE=REJECTED|BLOCKED' CREW_CX_MODEL=gpt-test CREW_CX_VERSION=0.9 > "$CREW_CONFIG"

# herdr: workspace create -> pane w-<label>:p1 with terminal term-<label>; pane run starts the command in
# the background (pid saved per pane) the way a real pane would.
cat > "$T/bin/herdr" <<'EOF'
#!/bin/zsh
case "$1 $2" in
  "workspace create") l=${@[(i)--label]}; n=${@[l+1]}; print "w-$n:p1 term-$n" >> $STUB/panes
                      print "{\"result\":{\"root_pane\":{\"pane_id\":\"w-$n:p1\"}}}" ;;
  "pane get")  n=${3#w-}; n=${n%:p1}; print "{\"result\":{\"pane\":{\"terminal_id\":\"term-$n\",\"tab_id\":\"t1\"}}}" ;;
  "pane list") print -n '{"result":{"panes":['; s=""
               while read -r p t; do print -n "$s{\"pane_id\":\"$p\",\"terminal_id\":\"$t\"}"; s=,; done < $STUB/panes
               print ']}}' ;;
  "pane run")  zsh -c "exec $4" </dev/null >>$STUB/pane.log 2>&1 &
               print $! > $STUB/pid-${3%%:*} ;;
  "agent get") exit 1 ;;
  *) exit 0 ;;
esac
EOF
# opencode/codex: one turn behaves as $STUB/mode says: ok (2 s, exit 0), fail (exit 1), hang, kill9 (SIGKILL itself)
cat > "$T/bin/opencode" <<'EOF'
#!/bin/zsh
case "$1" in
  --version) print 2.0.0 ;;
  session) print '[]' ;;
  run) case "$(cat $STUB/mode)" in ok) sleep 2 ;; fail) sleep 2; exit 1 ;; hang) sleep 60 ;; kill9) sleep 2; kill -9 $$ ;; esac ;;
esac
EOF
cat > "$T/bin/codex" <<'EOF'
#!/bin/zsh
case "$1" in
  --version) print codex-cli 0.9.3 ;;
  login) print "Logged in using ChatGPT" ;;
  exec) case "$(cat $STUB/mode)" in ok) sleep 2 ;; fail) sleep 2; exit 1 ;; hang) sleep 60 ;; kill9) sleep 2; kill -9 $$ ;; esac ;;
esac
EOF
printf '#!/bin/zsh\nprint -- -\n' > "$HOME/.claude/skills/herdr/scripts/codex_usage.py"
chmod +x "$T/bin/"* "$HOME/.claude/skills/herdr/scripts/codex_usage.py"
: > "$T/panes"

pass=0 fail=0
check() {  # check <description> <command...>
  local desc="$1"; shift
  if "$@"; then pass=$((pass+1)); print -- "ok   $desc"; else fail=$((fail+1)); print -- "FAIL $desc"; fi
}
state_of() { head -1 "$1/state" 2>/dev/null | cut -d' ' -f1-2; }
settle() {  # wait (max 20 s) until the turn left "working"
  local i; for i in {1..40}; do [[ "$(state_of "$1")" == working* ]] || return 0; sleep 0.5; done; return 1
}
brief() { mkdir -p "$CREW_WORK/$1"; print -r -- "${2:-Task for $1: write .work/$1/report.md}" > "$CREW_WORK/$1/task.md"; print -r -- "$CREW_WORK/$1/task.md"; }
send() { print "$2" > "$T/mode"; zsh "$CREW" send "$1" "$(brief "$1" "${3:-}")" >/dev/null; }
wait_out() { WOUT=$(zsh "$CREW" wait "$1" 2000); WRC=$?; }
age() { touch -t "$(date -v-1H +%Y%m%d%H%M.%S)" "$1"; }   # make a file one hour old

check "help still prints usage" zsh -c "zsh '$CREW' help | grep -q 'crew.sh wait'"
check "help documents NO-REPORT exit code" zsh -c "zsh '$CREW' help | grep -q 'NO-REPORT'"

for h in oc cx; do
  a="t$h"
  if [[ $h == oc ]]; then d="$CREW_OC_DATA/$a"; else d="$CREW_CX_DATA/agents/$a"; fi
  zsh "$CREW" spawn --$h "$a" "$T" >/dev/null 2>&1
  check "[$h] spawn wrote run.sh" test -x "$d/run.sh"
  rep="$CREW_WORK/$a/report.md"

  # normal turn + fresh report -> done, exit 0
  send "$a" ok; settle "$d"; print report > "$rep"
  check "[$h] normal exit records done 0" test "$(state_of "$d")" = "done 0"
  wait_out "$a"
  check "[$h] wait with fresh report -> '$a done', exit 0 (got '$WOUT' rc=$WRC)" test "$WOUT" = "$a done" -a $WRC -eq 0

  # report left over from the previous turn -> NO-REPORT
  age "$rep"; send "$a" ok; settle "$d"; wait_out "$a"
  check "[$h] wait with stale report -> NO-REPORT, exit 3 (got '$WOUT' rc=$WRC)" test "$WOUT" = "$a done NO-REPORT" -a $WRC -eq 3

  # no report at all -> NO-REPORT
  rm -f "$rep"; send "$a" ok; settle "$d"; wait_out "$a"
  check "[$h] wait without report -> NO-REPORT, exit 3 (got '$WOUT' rc=$WRC)" test "$WOUT" = "$a done NO-REPORT" -a $WRC -eq 3

  # the brief names its own report file -> that one counts, report.md does not
  print stale > "$rep"; age "$rep"
  print ok > "$T/mode"
  zsh "$CREW" send "$a" "$(brief "$a" "Write your findings to .work/$a/report-wave2.md please.")" >/dev/null
  settle "$d"; print report > "$CREW_WORK/$a/report-wave2.md"; wait_out "$a"
  check "[$h] report named in the brief is the one checked (got '$WOUT' rc=$WRC)" test "$WOUT" = "$a done" -a $WRC -eq 0

  # turn killed (TERM to run.sh, then to its child, as ctrl+c / pane close does) -> not "working"
  send "$a" hang; sleep 1; p=$(cat "$T/pid-w-$a")
  kill -TERM "$p"; pkill -TERM -P "$p"; settle "$d"
  check "[$h] killed run.sh leaves 'done 99', not working (got '$(state_of "$d")')" test "$(state_of "$d")" = "done 99"
  wait_out "$a"
  check "[$h] wait after a kill says KILLED (got '$WOUT')" test "${WOUT#*KILLED}" != "$WOUT"

  # HUP (pane closed) is handled as well
  send "$a" hang; sleep 1; p=$(cat "$T/pid-w-$a")
  kill -HUP "$p"; pkill -TERM -P "$p"; settle "$d"
  check "[$h] HUP to run.sh leaves 'done 99' (got '$(state_of "$d")')" test "$(state_of "$d")" = "done 99"

  # the agent process itself dies by SIGKILL -> run.sh survives and records the real code
  send "$a" kill9; settle "$d"
  check "[$h] agent killed with -9 records done 137 (got '$(state_of "$d")')" test "$(state_of "$d")" = "done 137"

  # a killed turn does not block the next send
  check "[$h] next send accepted after a kill" send "$a" ok
  settle "$d"
done

print -- "---- $pass passed, $fail failed"
(( fail == 0 ))
