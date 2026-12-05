#!/usr/bin/env zsh
# smoke.sh: prove install.sh works on a CLEAN Claude Code config dir. No model calls, no network.
# usage: smoke.sh [--source DIR] [--base DIR] [--keep]
#   --source DIR  checkout holding skills/ and agents/ (default: the checkout this script runs from)
#   --base DIR    where the throwaway dirs go (default ${TMPDIR:-/tmp}); removed at the end unless --keep
# Exit 0 only if every check passes.
set -u
HERE="${0:A:h}"
SRC="${HERE:h:h}"; BASE="${TMPDIR:-/tmp}"; KEEP=0
while (( $# )); do
  case "$1" in
    --source) shift; SRC="${1:?}" ;;
    --base) shift; BASE="${1:?}" ;;
    --keep) KEEP=1 ;;
    help|-h|--help) sed -n 2,7p "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) print -u2 "smoke: unknown option $1"; exit 2 ;;
  esac; shift
done
SRC="${SRC:A}"
export PYTHONDONTWRITEBYTECODE=1
W=$(mktemp -d "$BASE/clean-config-XXXXXX") || exit 2
DIR="$W/claude"; mkdir -p "$DIR"
(( KEEP )) || trap 'rm -rf "$W"' EXIT
export CREW_CONFIG="$W/herdr-crew/crew.env"
HOOK='{"event":"PreToolUse","matcher":"Bash","command":"python3 /opt/guards/sample_guard.py","timeout":30}'
INSTALL=(zsh "$HERE/install.sh" --config-dir "$DIR" --source "$SRC" --hook "$HOOK")

typeset -a ROWS; FAIL=0
check() { # check "<name>" cmd...: record PASS/FAIL, keep the output of failures
  local name=$1; shift; local out rc
  out=$("$@" 2>&1); rc=$?
  if (( rc == 0 )); then ROWS+=("PASS|$name"); else ROWS+=("FAIL|$name"); FAIL=1; print -u2 -- "--- $name (rc=$rc)\n$out"; fi
}
tree_hash() { (cd "$1" && find . -name .git -prune -o -type f -print | LC_ALL=C sort | xargs shasum | shasum | cut -d' ' -f1); }

# 1. install on the empty dir
check "install.sh on an empty config dir" "${INSTALL[@]}"
check "skills present (klaudia, herdr)" zsh -c '[[ -f "$1/skills/klaudia/SKILL.md" && -f "$1/skills/herdr/SKILL.md" ]]' _ "$DIR"
check "advisors + PROTOCOL + readonly hook present" zsh -c 'cd "$1/agents" && for f in klaudiusz klaus krystian kinga PROTOCOL; do [[ -f $f.md ]] || exit 1; done && [[ -x hooks/advisor-readonly.py ]] && ! grep -q "~/.claude/agents" klaus.md' _ "$DIR"
check "herdr settings file created from the example" test -s "$CREW_CONFIG"

# 2. idempotency, measured before anything else runs
H1=$(tree_hash "$W"); S1=$(ls "$DIR"/settings.json* | wc -l | tr -d ' ')
check "second install.sh run succeeds" "${INSTALL[@]}"
H2=$(tree_hash "$W"); S2=$(ls "$DIR"/settings.json* | wc -l | tr -d ' ')
check "second run changes nothing (tree hash, no new backup)" zsh -c '[[ "$1" == "$2" && "$3" == "$4" ]]' _ "$H1" "$H2" "$S1" "$S2"

# 3. checks on the installed copy
check "rules_lint.py passes on the example registry" zsh -c 'cd "$1/skills/klaudia" && python3 rules/rules_lint.py rules/registry.example.yaml' _ "$DIR"
check "crew.sh help" zsh -c 'zsh "$1/skills/herdr/scripts/crew.sh" help | grep -q "crew.sh"' _ "$DIR"
check "show.sh help" zsh -c 'zsh "$1/skills/herdr/scripts/show.sh" help | grep -q "show.sh"' _ "$DIR"
check "risk_tier.py classifies a sample path list" zsh -c 'cd "$1/skills/klaudia" && printf "docs/a.md\n" > "$2/paths" && python3 risk_tier.py --paths "$2/paths" | jq -e ".tier == \"T0\"" >/dev/null' _ "$DIR" "$W"
check "registered hook appears exactly once" zsh -c '[[ $(jq "[.hooks.PreToolUse[].hooks[].command | select(contains(\"sample_guard.py\"))] | length" "$1/settings.json") == 1 ]]' _ "$DIR"
check "advisor-readonly.py blocks git push, passes ls" zsh -c '
  h="$1/agents/hooks/advisor-readonly.py"
  echo "{\"tool_input\":{\"command\":\"ls -la\"}}" | python3 "$h" || exit 1
  echo "{\"tool_input\":{\"command\":\"git push origin main\"}}" | python3 "$h"; [[ $? == 2 ]]' _ "$DIR"

# 4. foreign settings survive the merge, an older entry is not duplicated
F="$W/foreign"; mkdir -p "$F"
print -r -- '{"model":"x","hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"/opt/other.sh"}]},{"matcher":"Bash","hooks":[{"type":"command","command":"python3 /old/place/sample_guard.py"}]}],"Stop":[{"hooks":[{"type":"command","command":"/opt/stop.sh"}]}]}}' > "$F/settings.json"
check "merge keeps foreign entries, adds only the missing hook, backs up" zsh -c '
  out=$(python3 -I "$1/tools/merge_hooks.py" "$2/settings.json" --hook "$3" --hook "{\"event\":\"PreToolUse\",\"matcher\":\"Agent|Task\",\"command\":\"python3 /opt/guards/other_guard.py\"}") && [[ $out == changed ]] &&
  [[ $(jq "[.. | .command? // empty] | length" "$2/settings.json") == 4 ]] &&
  [[ $(jq .model "$2/settings.json") == "\"x\"" ]] && ls "$2"/settings.json.bak-* >/dev/null' _ "$DIR/skills/klaudia" "$F" "$HOOK"

print -- "\nsmoke on $DIR"
printf '%-6s %s\n' RESULT CHECK
for r in $ROWS; do printf '%-6s %s\n' "${r%%|*}" "${r#*|}"; done
if (( FAIL )); then print "\nSMOKE FAILED"; exit 1; fi
print "\nSMOKE OK (${#ROWS} checks)"
