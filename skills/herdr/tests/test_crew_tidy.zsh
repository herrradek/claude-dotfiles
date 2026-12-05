#!/bin/zsh
# crew.sh tidy and show.sh --close-on-exit (close finished panes promptly).
#   1. tidy closes only show.sh panes whose log ends with "[show] exit=" and that sit in the coordinator's crew tab
#   2. tidy only LISTS done agents with a report (exact `CREW retire <name>` line), it never retires
#   3. show.sh --close-on-exit issues `herdr pane close` after the exit line; the log stays
# Nothing real is touched: herdr is a stateful PATH stub (python, state in $STUB/state.json).
# Run: zsh tests/test_crew_tidy.zsh
set -u

SCRIPTS="${0:A:h:h}/scripts"
CREW="$SCRIPTS/crew.sh"; SHOW="$SCRIPTS/show.sh"
T=$(mktemp -d "${TMPDIR:-/tmp}/crew-tidy.XXXXXX"); T=${T:A}
trap 'pkill -f "$T/" 2>/dev/null; rm -rf "$T"' EXIT

export HOME="$T/home" CREW_OC_DATA="$T/oc" CREW_CX_DATA="$T/cx" CREW_WORK="$T/work" SHOW_LOG_DIR="$T/logs" STUB="$T"
export CREW_OC_CONFIG="$T/crew.json" PATH="$T/bin:$PATH"
mkdir -p "$T/bin" "$HOME" "$CREW_WORK" "$SHOW_LOG_DIR" "$CREW_OC_DATA" "$CREW_CX_DATA"
print '{"permission":{"edit":{}}}' > "$CREW_OC_CONFIG"
export CREW_CONFIG="$T/crew.env"
print -lr -- CREW_BASE_URL=http://127.0.0.1:9/v1 CREW_API_KEY_FILE=$T/test.key CREW_MODEL=test-model \
  CREW_CTX_WINDOW=1000 CREW_MAIN_REPO=$T/main "CREW_REPO_GLOB=$T/widget-*" CREW_CC_CMD=ccgw \
  'CREW_GUARDRAIL_RE=REJECTED|BLOCKED' CREW_CX_MODEL=gpt-test CREW_CX_VERSION=0.172 > "$CREW_CONFIG"

# Stateful herdr stub. home workspace wH has tab tC (label crew); wOther is a foreign workspace with its own
# crew tab. Every `pane close` is appended to closes.log and the pane disappears.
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
elif k == "agent list": out({"agents": st["agents"]})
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
elif k == "pane run": os.spawnvp(os.P_NOWAIT, "zsh", ["zsh", "-c", a[3]])
PYEOF
chmod +x "$T/bin/herdr"
python3 - <<'PY'
import json, os
T = os.environ["STUB"]
pane = lambda p, t, w, term: {"pane_id": p, "terminal_id": term, "tab_id": t, "workspace_id": w}
json.dump({
  "tabs": [{"tab_id": "tC", "workspace_id": "wH", "label": "crew"}, {"tab_id": "tO", "workspace_id": "wOther", "label": "crew"}],
  "panes": [pane("wH:p0", "tM", "wH", "term-main"),
            pane("wH:p1", "tC", "wH", "term-fin"), pane("wH:p2", "tC", "wH", "term-run"),
            pane("wH:p3", "tC", "wH", "term-oc"), pane("wH:p4", "tC", "wH", "term-oc2"),
            pane("wH:p5", "tC", "wH", "term-ds"),
            pane("wOther:p1", "tO", "wOther", "term-foreign")],
  "agents": [{"pane_id": "wH:p5", "name": "dsdone", "agent_status": "done", "tab_id": "tC"},
             {"pane_id": "wH:p0", "name": "coord", "agent_status": "done", "tab_id": "tM"}],
  "ws": []}, open(T + "/state.json", "w"))
PY
# show.sh logs: <name>.log plus <name>.log.term (terminal id of the pane, written by show.sh)
mklog() { print -r -- "$2" > "$SHOW_LOG_DIR/$1.log"; print -r -- "$3" > "$SHOW_LOG_DIR/$1.log.term"; }
mklog fin     $'work\n[show] exit=0 08:20' term-fin
mklog run     $'work in progress' term-run
mklog foreign $'x\n[show] exit=0 08:21' term-foreign
# headless agents (OpenCode data dirs): oc done + report, oc2 done but no report; dsdone is a herdr-listed agent
mkoc() { mkdir -p "$CREW_OC_DATA/$1"; print -r -- "term-$1" > "$CREW_OC_DATA/$1/terminal"; print -r -- "done 0 1 " > "$CREW_OC_DATA/$1/state"; }
mkoc oc; mkoc oc2
mkdir -p "$CREW_WORK/oc" "$CREW_WORK/oc2" "$CREW_WORK/dsdone"; print ok > "$CREW_WORK/oc/report.md"; print ok > "$CREW_WORK/dsdone/report.md"
print -r -- "1 $CREW_WORK/oc/report.md" > "$CREW_OC_DATA/oc/sent"; touch -t 203001010000 "$CREW_WORK/oc/report.md"

pass=0 fail=0
check() { local d="$1"; shift; if "$@"; then pass=$((pass+1)); print -- "ok   $d"; else fail=$((fail+1)); print -- "FAIL $d"; fi }
closes() { cat "$T/closes.log" 2>/dev/null; }
has() { grep -qF -- "$1" <<<"$2"; }

check "crew help documents tidy" zsh -c "zsh '$CREW' help | grep -q 'crew.sh tidy'"
out=$(zsh "$CREW" tidy 2>&1); print -r -- "$out" | sed 's/^/     | /'
check "tidy closes the finished show pane in the own crew tab" test "$(closes)" = "wH:p1"
check "tidy leaves the unfinished show pane and the foreign pane" zsh -c "! grep -qE 'wH:p2|wOther' '$T/closes.log'"
check "tidy reports the closed pane" has "closed fin" "$out"
check "tidy keeps the log of a closed pane" test -s "$SHOW_LOG_DIR/fin.log"
check "tidy lists a done headless agent with report: exact retire line" has "CREW retire oc" "$out"
check "tidy lists a done herdr agent with report" has "CREW retire dsdone" "$out"
check "tidy skips a done agent without report" zsh -c "! print -r -- ${(q)out} | grep -q 'retire oc2'"
check "tidy ignores agents outside the crew tab" zsh -c "! print -r -- ${(q)out} | grep -q 'retire coord'"
check "tidy never retires or closes an agent pane" test "$(closes)" = "wH:p1"
check "tidy leaves oc data dir in place (not retired)" test -d "$CREW_OC_DATA/oc"
out2=$(zsh "$CREW" tidy 2>&1)
check "second tidy closes nothing more" test "$(closes)" = "wH:p1"
check "second tidy still lists the agents" has "CREW retire oc" "$out2"

# ---- show.sh --close-on-exit
rm -f "$T/closes.log"
cwd="$T/cwd"; mkdir -p "$cwd"
zsh "$SHOW" --close-on-exit waitx "$cwd" sh -c 'echo hello; exit 0' >/dev/null 2>&1
for i in {1..40}; do [[ -s "$T/closes.log" ]] && break; sleep 0.25; done
check "show.sh --close-on-exit closes its pane" test "$(closes)" = "wH:term-waitx"
check "show.sh log ends with the exit line (written before the close)" zsh -c "tail -1 '$SHOW_LOG_DIR/waitx.log' | grep -q '^\[show\] exit=0 '"
check "show.sh records the terminal id for tidy" test "$(cat "$SHOW_LOG_DIR/waitx.log.term" 2>/dev/null)" = term-waitx
rm -f "$T/closes.log"
zsh "$SHOW" keep "$cwd" sh -c 'echo hi' >/dev/null 2>&1; sleep 2
check "show.sh without the flag leaves the pane open" test -z "$(closes)"
check "show.sh help documents --close-on-exit" zsh -c "zsh '$SHOW' help | grep -q -- '--close-on-exit'"

print -- "---- $pass passed, $fail failed"
(( fail == 0 ))
