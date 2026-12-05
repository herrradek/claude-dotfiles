#!/bin/zsh
# show.sh --close-on-exit must never hide a failure; crew.sh wait/waitall exit codes per failure state;
# Codex API-ERROR prints the first error message.
#   1. close only on exit 0 AND no failure keyword in the last output lines; else keep the pane and log "[show] kept open: <reason>"
#   2. wait/waitall: non-zero exit for every failure state, distinct codes (see `crew.sh help`)
#   3. Codex API-ERROR: first error.message/detail from events/stderr, <= 160 chars, tokens redacted
# Nothing real is touched: herdr is a PATH stub, agent states are written by hand.
# Run: zsh tests/test_close_on_exit.zsh
set -u

SCRIPTS="${0:A:h:h}/scripts"
CREW="$SCRIPTS/crew.sh"; SHOW="$SCRIPTS/show.sh"
T=$(mktemp -d "${TMPDIR:-/tmp}/crew-coe.XXXXXX"); T=${T:A}
trap 'pkill -f "$T/" 2>/dev/null; rm -rf "$T"' EXIT

export HOME="$T/home" CREW_OC_DATA="$T/oc" CREW_CX_DATA="$T/cx" CREW_WORK="$T/work" SHOW_LOG_DIR="$T/logs" STUB="$T" CREW_TAB=off
export CREW_OC_CONFIG="$T/crew.json" PATH="$T/bin:$PATH"
mkdir -p "$T/bin" "$HOME" "$CREW_WORK" "$SHOW_LOG_DIR" "$CREW_OC_DATA" "$CREW_CX_DATA"
print '{"permission":{"edit":{}}}' > "$CREW_OC_CONFIG"
export CREW_CONFIG="$T/crew.env"
print -lr -- CREW_BASE_URL=http://127.0.0.1:9/v1 CREW_API_KEY_FILE=$T/test.key CREW_MODEL=test-model \
  CREW_CTX_WINDOW=1000 CREW_MAIN_REPO=$T/main "CREW_REPO_GLOB=$T/widget-*" CREW_CC_CMD=ccgw \
  'CREW_GUARDRAIL_RE=REJECTED|BLOCKED' CREW_CX_MODEL=gpt-test CREW_CX_VERSION=0.172 > "$CREW_CONFIG"

# herdr stub: every `pane close` is logged; `pane run` executes the command; `pane read` prints $STUB/screen.txt
cat > "$T/bin/herdr" <<'PYEOF'
#!/usr/bin/env python3
import json, os, sys
S = os.environ["STUB"]; F = S + "/state.json"
st = json.load(open(F))
a = sys.argv[1:]
def out(o): print(json.dumps({"result": o}))
def save(): json.dump(st, open(F, "w"))
def opt(n): return a[a.index(n) + 1] if n in a else None
k = " ".join(a[:2])
if k == "pane current": out({"pane": {"workspace_id": "wH", "pane_id": "wH:p0"}})
elif k == "tab list": out({"tabs": [t for t in st["tabs"] if t["workspace_id"] == opt("--workspace")]})
elif k == "pane list": out({"panes": st["panes"]})
elif k == "pane get": out({"pane": next(p for p in st["panes"] if p["pane_id"] == a[2])})
elif k == "agent get": sys.exit(1)
elif k == "workspace create":
    n = opt("--label"); st["panes"].append({"pane_id": f"w-{n}:p1", "terminal_id": f"term-{n}", "tab_id": f"w-{n}:t1", "workspace_id": f"w-{n}"})
    st.setdefault("ws", []).append({"label": n, "workspace_id": f"w-{n}"}); save(); out({"root_pane": {"pane_id": f"w-{n}:p1"}})
elif k == "workspace list": out({"workspaces": st.get("ws", [])})
elif k == "pane layout": out({"layout": {"panes": [{"pane_id": a[3], "rect": {"width": 100, "height": 20}}]}})
elif k == "pane move":
    for p in st["panes"]:
        if p["pane_id"] == a[2]: p["pane_id"] = "wH:" + p["terminal_id"]; p["tab_id"] = "tC"; p["workspace_id"] = "wH"
    save()
elif k == "pane close":
    open(S + "/closes.log", "a").write(a[2] + "\n")
    st["panes"] = [p for p in st["panes"] if p["pane_id"] != a[2]]; save()
elif k == "pane read":
    try: sys.stdout.write(open(S + "/screen.txt").read())
    except OSError: pass
elif k == "pane run": os.spawnvp(os.P_NOWAIT, "zsh", ["zsh", "-c", a[3]])
PYEOF
chmod +x "$T/bin/herdr"
python3 - <<'PY'
import json, os
T = os.environ["STUB"]
json.dump({"tabs": [{"tab_id": "tC", "workspace_id": "wH", "label": "crew"}],
           "panes": [{"pane_id": "wH:p0", "terminal_id": "term-main", "tab_id": "tM", "workspace_id": "wH"}], "ws": []},
          open(T + "/state.json", "w"))
PY

pass=0 fail=0
check() { local d="$1"; shift; if "$@"; then pass=$((pass+1)); print -- "ok   $d"; else fail=$((fail+1)); print -- "FAIL $d"; fi }
cwd="$T/cwd"; mkdir -p "$cwd"
closes() { cat "$T/closes.log" 2>/dev/null; }

# ---- 1. show.sh --close-on-exit
# coe <name> <shell snippet>: run it through show.sh --close-on-exit, wait for the exit line (+ the decision)
coe() {
  rm -f "$T/closes.log"
  zsh "$SHOW" --close-on-exit "$1" "$cwd" zsh -c "$2" >/dev/null 2>&1
  local i; for i in {1..60}; do
    grep -q '^\[show\] exit=' "$SHOW_LOG_DIR/$1.log" 2>/dev/null && { sleep 1; break; }; sleep 0.25
  done
}
coe okclean 'echo all good; exit 0'
check "clean exit 0 closes the pane" test "$(closes)" = "wH:term-okclean"
check "closed pane: log ends with the exit line" zsh -c "tail -1 '$SHOW_LOG_DIR/okclean.log' | grep -q '^\[show\] exit=0 '"
coe oldkw 'echo API-ERROR long ago; for i in {1..12}; do echo filler $i; done; exit 0'
check "keyword only in early output (not the last lines) still closes" test "$(closes)" = "wH:term-oldkw"
coe nonzero 'echo hello; exit 3'
check "exit 3 keeps the pane open" test -z "$(closes)"
check "exit 3: log ends with 'kept open: exit=3'" zsh -c "tail -1 '$SHOW_LOG_DIR/nonzero.log' | grep -q '^\[show\] kept open: exit=3'"
i=0
for kw in API-ERROR NO-REPORT FILTERED LIMIT KILLED ABORTED TIMEOUT; do
  i=$((i+1)); n="kw$i"
  coe $n "echo 'x done $kw'; exit 0"
  check "exit 0 with $kw in the last line keeps the pane open" test -z "$(closes)"
  check "$kw: log ends with 'kept open: $kw'" zsh -c "tail -1 '$SHOW_LOG_DIR/$n.log' | grep -q '^\[show\] kept open: .*$kw'"
  check "$kw: exit line still precedes the kept-open line" zsh -c "tail -2 '$SHOW_LOG_DIR/$n.log' | head -1 | grep -q '^\[show\] exit=0 '"
done
check "show.sh help documents the failure rule" zsh -c "zsh '$SHOW' help | grep -qi 'kept open'"

# ---- 2. wait exit codes: agent states written by hand (headless OpenCode and Codex dirs)
mkagent() {  # <root> <name> <state line>   (Codex agents live under <root>/agents)
  [[ "$1" == "$T/cx" ]] && set -- "$T/cx/agents" "${@:2}"
  mkdir -p "$1/$2"; print -r -- "term-$2" > "$1/$2/terminal"; print -r -- "$3" > "$1/$2/state"
}
waitrc() { WOUT=$(zsh "$CREW" wait "$1" 2000 2>&1); WRC=$?; }
t() {  # <desc> <root> <name> <state line> <expected rc> <expected output substring>
  mkagent "$2" "$3" "$4"; waitrc "$3"
  check "$1 (rc=$WRC out='$WOUT')" test "$WRC" -eq "$5" -a "${WOUT#*$6}" != "$WOUT"
}
: > "$T/screen.txt"
t "oc ok -> 0"                   $T/oc a-ok   "done 0 1 "                      0 "a-ok done"
mkagent $T/oc a-nr "done 0 1 "; print -r -- "$(date +%s) $CREW_WORK/a-nr/report.md" > $T/oc/a-nr/sent; waitrc a-nr
check "oc NO-REPORT keeps exit 3 (rc=$WRC)" test $WRC -eq 3 -a "${WOUT#*NO-REPORT}" != "$WOUT"
t "oc exit 1 without note -> API-ERROR, 4" $T/oc a-api  "done 1 1 "            4 "API-ERROR"
t "cx API-ERROR -> 4"            $T/cx c-api  "done 1 1 API-ERROR"             4 "API-ERROR"
t "oc KILLED -> 5"               $T/oc a-kill "done 99 1 KILLED"               5 "KILLED"
t "cx ABORTED -> 5"              $T/cx c-abrt "done 143 1 ABORTED"             5 "ABORTED"
t "oc FILTERED -> 6"             $T/oc a-filt "done 0 1 FILTERED"              6 "FILTERED"
print 'reply REJECTED text' > "$T/screen.txt"
t "oc gateway rejection (pane text) -> 6" $T/oc a-gr "done 0 1 "                  6 "FILTERED"
: > "$T/screen.txt"
t "cx LIMIT -> 7"                $T/cx c-lim  "done 1 1 LIMIT"                 7 "LIMIT"
t "wait timeout (still working) -> 8" $T/oc a-to "working 1"                   8 "TIMEOUT"
# API-ERROR + NO-REPORT: the cause wins over the missing report, both words stay in the output
mkagent $T/cx c-both "done 1 1 API-ERROR"; print -r -- "$(date +%s) $CREW_WORK/c-both/report.md" > $T/cx/agents/c-both/sent; waitrc c-both
check "API-ERROR NO-REPORT -> 4, both words printed (rc=$WRC out='$WOUT')" test $WRC -eq 4 -a "${WOUT#*API-ERROR NO-REPORT}" != "$WOUT"
# waitall: non-zero when any agent failed
WOUT=$(zsh "$CREW" waitall a-ok a-kill 2>&1); WRC=$?
check "waitall with a killed agent exits non-zero (rc=$WRC)" test $WRC -eq 5
WOUT=$(zsh "$CREW" waitall a-ok a-ok 2>&1); WRC=$?
check "waitall of healthy agents exits 0 (rc=$WRC)" test $WRC -eq 0
check "crew help documents the exit codes" zsh -c "zsh '$CREW' help | grep -qE 'exit codes.*3.*4.*5.*6.*7.*8'"

# ---- 3. Codex API-ERROR: first error message next to the state
# fake credentials are assembled at run time so no secret scanner sees a literal
F_SK='sk''-abcdef1234567890FAKE'; F_GH='gh''p_abcdefghijklmnopqrstuvwx'; F_JWT='ey''JhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig12345678'
d="$T/cx/agents/c-msg"; mkagent $T/cx c-msg "done 1 1 API-ERROR"
print -r -- '{"type":"thread.started","thread_id":"t1"}
{"type":"error","message":"stream disconnected before completion"}
{"type":"turn.failed","error":{"message":"second failure"}}' > "$d/events-20261205-085300.jsonl"
waitrc c-msg
check "message from events, first error wins (out='$WOUT')" test "${WOUT#*stream disconnected before completion}" != "$WOUT" -a "${WOUT#*second failure}" = "$WOUT"
check "message on the state line, rc 4" test "${WOUT[(f)1]#c-msg done API-ERROR}" != "${WOUT[(f)1]}" -a $WRC -eq 4
d="$T/cx/agents/c-det"; mkagent $T/cx c-det "done 1 1 API-ERROR"
print -r -- '{"type":"turn.failed","error":{"message":"unexpected status 503 Service Unavailable: {\"detail\":\"upstream unavailable\"}"}}' > "$d/events-1.jsonl"
waitrc c-det
check "message with embedded detail is printed (out='$WOUT')" test "${WOUT#*upstream unavailable}" != "$WOUT"
d="$T/cx/agents/c-err"; mkagent $T/cx c-err "done 1 1 API-ERROR"
print -r -- '503 Service Unavailable: {"detail":"upstream unavailable"}' > "$d/stderr.log"
waitrc c-err
check "falls back to the stderr detail when events carry no message (out='$WOUT')" test "${WOUT#*upstream unavailable}" != "$WOUT"
d="$T/cx/agents/c-long"; mkagent $T/cx c-long "done 1 1 API-ERROR"
print -r -- "{\"type\":\"error\",\"message\":\"$(printf 'z%.0s' {1..400})\"}" > "$d/events-1.jsonl"
waitrc c-long
check "message truncated to 160 chars (line is ${#WOUT[(f)1]} chars)" test ${#WOUT[(f)1]} -le $(( ${#${:-c-long done API-ERROR: }} + 160 + 4 )) -a ${#WOUT[(f)1]} -gt 100
d="$T/cx/agents/c-sec"; mkagent $T/cx c-sec "done 1 1 API-ERROR"
print -r -- "{\"type\":\"error\",\"message\":\"401 Bearer $F_SK and token=$F_GH failed; jwt $F_JWT\"}" > "$d/events-1.jsonl"
waitrc c-sec
check "tokens are redacted (out='$WOUT')" zsh -c "! print -r -- ${(q)WOUT} | grep -qE 'abcdef12345|abcdefghijklmnop|JhbGci|FAKE'"
check "redacted message keeps the surrounding text" test "${WOUT#*failed}" != "$WOUT"
t "cx LIMIT prints plain state" $T/cx c-lim2 "done 1 1 LIMIT" 7 "c-lim2 done LIMIT"
t "cx ok prints nothing extra" $T/cx c-ok "done 0 1 " 0 "c-ok done"
check "clean state line has no message" test "$WOUT" = "c-ok done"

print -- "---- $pass passed, $fail failed"
(( fail == 0 ))
