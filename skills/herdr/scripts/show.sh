#!/usr/bin/env zsh
# show.sh: run a long command in a VISIBLE, named herdr pane in the coordinator's "crew" tab.
# Rule: every long-running process is started visibly, never as a hidden
# background job. Output also goes to a log file so the coordinator can read the result.
set -u

usage() {
  cat <<'EOF'
show.sh [--close-on-exit] <name> <cwd> <command...>
                                      run <command> in a new pane labelled <name>
show.sh help                          this text

The pane opens in the "crew" tab of the workspace this coordinator runs in (created if
missing), split from the largest pane. The command runs through zsh -lc, its output is
mirrored to ${SHOW_LOG_DIR:-~/.cache/herdr-show}/<name>.log, and the last line written is
"[show] exit=<code> <time>", so `tail -1 <log>` tells whether it finished. The pane's terminal id is kept in <log>.term so that
`crew.sh tidy` can close the pane once the log ends with "[show] exit=".
--close-on-exit: the pane closes itself right after the "[show] exit=" line is written (the log stays),
but only when the command exited 0 AND its last 5 output lines hold none of API-ERROR, NO-REPORT,
FILTERED, LIMIT, KILLED, ABORTED, TIMEOUT. Otherwise the pane stays open (it is the alarm)
and the log gets a final "[show] kept open: <reason>" line (crew.sh tidy leaves such a pane alone).
Use it for waits whose output is only a log line. Without the flag the pane always stays open.
Example:
  show.sh eval-run ~/src/klaudia python3 -u evals/review/run.py run --case all --reviewer opencode --trials 3
EOF
}
# internal: called by the pane's runner after the exit line; closes the pane or logs why it stays open
if [[ "${1:-}" == __finish ]]; then
  rc=$2; log=$3; pane=$4; reason=""
  kw=$(grep -v '^\[show\] exit=' "$log" | tail -n 5 | grep -owE 'API-ERROR|NO-REPORT|FILTERED|LIMIT|KILLED|ABORTED|TIMEOUT' | head -1)
  (( rc )) && reason="exit=$rc"
  [[ -n "$kw" ]] && reason="${reason:+$reason, }$kw in the last output"
  if [[ -n "$reason" ]]; then print "[show] kept open: $reason" | tee -a "$log"
  else herdr pane close "$pane" >/dev/null 2>&1; fi
  exit 0
fi
close_on_exit=0
[[ "${1:-}" == --close-on-exit ]] && { close_on_exit=1; shift; }
[[ "${1:-help}" == (help|-h|--help) || $# -lt 3 ]] && { usage; [[ $# -ge 3 ]]; exit $?; }
name=$1; cwd=${~2}; shift 2
[[ "$name" =~ '^[a-z][a-z0-9_-]{0,31}$' ]] || { print -u2 "show: bad name '$name'"; exit 2; }
[[ -d "$cwd" ]] || { print -u2 "show: no such dir $cwd"; exit 2; }
command -v jq >/dev/null || { print -u2 "show: jq required"; exit 2; }
logdir=${SHOW_LOG_DIR:-$HOME/.cache/herdr-show}; mkdir -p "$logdir"; log="$logdir/$name.log"
cmd="${(j: :)${(q)@}}"

home=$(herdr pane current 2>/dev/null | jq -r '.result.pane.workspace_id // empty')
[[ -n "$home" ]] || { print -u2 "show: not inside herdr"; exit 1; }
herdr workspace create --cwd "$cwd" --label "$name" --no-focus >/dev/null || { print -u2 "show: workspace create failed"; exit 1; }
ws=$(herdr workspace list | jq -r --arg l "$name" '[.result.workspaces[] | select(.label==$l)] | last | .workspace_id')
pane=$(herdr pane list | jq -r --arg w "$ws" '.result.panes[] | select(.workspace_id==$w) | .pane_id' | head -1)
term=$(herdr pane list | jq -r --arg p "$pane" '.result.panes[] | select(.pane_id==$p) | .terminal_id')
[[ -n "$pane" && -n "$term" ]] || { print -u2 "show: pane not found"; exit 1; }
herdr pane rename "$pane" "$name" >/dev/null 2>&1

tab=$(herdr tab list --workspace "$home" | jq -r '.result.tabs[] | select(.label=="crew") | .tab_id' | head -1)
if [[ -z "$tab" ]]; then
  herdr pane move "$pane" --workspace "$home" --new-tab >/dev/null || { print -u2 "show: move failed"; exit 1; }
  pane=$(herdr pane list | jq -r --arg t "$term" '.result.panes[] | select(.terminal_id==$t) | .pane_id')
  tab=$(herdr pane get "$pane" | jq -r '.result.pane.tab_id')
  herdr tab rename "$tab" crew >/dev/null
else
  any=$(herdr pane list | jq -r --arg t "$tab" '.result.panes[] | select(.tab_id==$t) | .pane_id' | head -1)
  read -r target dir < <(herdr pane layout --pane "$any" | jq -r '.result.layout.panes | max_by(.rect.width*.rect.height) | "\(.pane_id) \(if .rect.width >= 2*.rect.height then "right" else "down" end)"')
  herdr pane move "$pane" --tab "$tab" --target-pane "$target" --split "$dir" --ratio 0.5 >/dev/null || { print -u2 "show: dock failed"; exit 1; }
  pane=$(herdr pane list | jq -r --arg t "$term" '.result.panes[] | select(.terminal_id==$t) | .pane_id')
fi
herdr pane rename "$pane" "$name" >/dev/null 2>&1
print -r -- "$term" > "$log.term"

closer=""
(( close_on_exit )) && closer="; zsh ${(q)${0:A}} __finish \$rc ${(q)log} ${(q)pane}"
runner="{ $cmd ; } 2>&1 | tee ${(q)log}; rc=\${pipestatus[1]}; print \"[show] exit=\$rc \$(date +%H:%M)\" | tee -a ${(q)log}$closer"
: > "$log"
herdr pane run "$pane" "cd ${(q)cwd} && $runner" >/dev/null || { print -u2 "show: run failed"; exit 1; }
print "show: $name running in pane $pane (crew tab), log $log"
