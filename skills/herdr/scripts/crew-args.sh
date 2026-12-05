#!/bin/zsh
# crew.sh — compact helper for the /herdr orchestration skill.
# Keeps herdr JSON out of the orchestrator's context: every subcommand prints
# one short line per agent or a single status word.
set -u

usage() {
  cat <<'USAGE'
crew-args.sh — Claude Code-only crew helper for /herdr (extra launcher args via CREW_CLAUDE_ARGS)

  crew.sh status                    one line per agent: pane | status | backend | context % | title (OVER-50% flagged)
  crew.sh spawn <name> <cwd>        new herdr workspace -> CREW_CC_CMD (+ optional menu choice) -> ready crew agent
  crew.sh send <target> <brief.md>  one polite pointer sentence to an idle agent (no waiting)
  crew.sh wait <target> [ms]        wait until idle/done/blocked; prints the final state
  crew.sh waitall <t1> <t2> ...     wait for several agents in turn; prints state per agent
  crew.sh tail <target> [lines]     last N lines of the agent terminal (default 25)
  crew.sh ctx <target>              context fill of one agent, e.g. 'r2-d2 43%' (OVER-50% when past CREW_CTX_LIMIT)
  crew.sh approve <target>          answer a blocked dialog: folder trust -> Yes, new MCP server -> skip, else press 1 (read it with tail first)
  crew.sh clear <target>            /clear the agent (fresh context, e.g. after a FILTERED prompt)
  crew.sh retire <target>           exit claude and close its workspace (only agents you spawned)
  crew.sh dock <agent>...            move running agents into the coordinator's "crew" tab (spawn does this itself)
  crew.sh help                      this help

<target> is a herdr agent name (e.g. api-agent) or pane id (e.g. w9:p1).
Example:
  crew.sh spawn api-agent ~/repo && crew.sh send api-agent ~/repo/.work/api-agent/task.md
USAGE
}

die() { print -u2 -- "crew: $*"; exit 1; }
# ---- configuration (owner settings file or environment variables, documented in README.md) ----------
# CREW_BASE_URL      OpenAI-compatible endpoint serving the crew model (OpenCode harness)
# CREW_API_KEY_FILE  file holding that endpoint's API key (a path, never the key)
# CREW_MODEL         model id the gateway serves to the crew (the crew model). It must appear in
#                    the agent's process info, which is how crew.sh tells crew panes from paid sessions.
# CREW_CTX_WINDOW    context limit of CREW_MODEL in tokens (also written into the per-agent config)
# CREW_CC_CMD        command that starts a Claude Code crew agent on the gateway (default: claude --model $CREW_MODEL)
# CREW_CC_MENU       optional: text of a launcher menu to wait for; empty = no menu
# CREW_CC_CHOICE     optional: menu option to pick for the crew model; CREW_CS_CHOICE for the Sonnet harness
# CREW_GUARDRAIL_RE  if your gateway filters prompts, set this to (an extended regex of) its rejection
#                    message; wait then reports FILTERED. Empty = feature off.
# CREW_CS_MODEL      model flag for the --cs harness (default sonnet); CREW_CS_CMD overrides the whole command
# CREW_REPO_GLOB     shell glob of worktrees where crew agents may commit and run docker test containers
#                    (e.g. "$HOME/work/widget-*"); empty = no extra permissions are granted
# CREW_WORK          the coordinator's .work folder (default: <git toplevel>/.work)
# CREW_MAIN_REPO     the coordinator's main checkout; never mountable into an agent's docker container
#                    (default: <git toplevel>)
# CREW_CTX_LIMIT     context fill (%) above which an agent is flagged OVER (default 50)
HERE="${0:A:h}"
# Owner settings: ${CREW_CONFIG:-~/.config/herdr-crew/crew.env}, see scripts/crew-config.zsh
source "$HERE/crew-config.zsh"
[[ "${1:-help}" == (help|how|-h|--help) ]] || crew_config_load "${CREW_CONFIG:-$HOME/.config/herdr-crew/crew.env}" || exit 1
MODEL_TAG="${CREW_MODEL:-}"
REPO_GLOB="${CREW_REPO_GLOB:-}"
CC_MENU="${CREW_CC_MENU:-}"
CC_CHOICE="${CREW_CC_CHOICE:-}"
CC_CMD="${CREW_CC_CMD:-claude --model $MODEL_TAG}"
GUARDRAIL_RE="${CREW_GUARDRAIL_RE:-}"
filtered() {   # stdin = recent pane text; true when the gateway rejection message is in it
  [[ -n "$GUARDRAIL_RE" ]] && grep -qE -- "$GUARDRAIL_RE"
}
need_jq() { command -v jq >/dev/null || die "jq is required (brew install jq)"; }

pane_of() {
  herdr agent get "$1" 2>/dev/null | jq -r '.result.agent.pane_id // empty'
}

backend_of() {
  local pane="$1"
  if herdr pane process-info --pane "$pane" 2>/dev/null | grep -q "$MODEL_TAG"; then
    print crew
  else
    print OTHER
  fi
}

# Context fill of a pane, read from the status line the agent's CLI prints ("Context NN%").
# Prints the number, or "-" when the pane shows none (e.g. an OTHER session or a fresh pane).
ctx_of() {
  local pane="$1" n
  n=$(herdr pane read "$pane" --source recent-unwrapped --lines 8 2>/dev/null | grep -o 'Context [0-9]*%' | tail -1 | tr -dc '0-9')
  print -- "${n:--}"
}

# Above this fill a model gets noticeably worse: no new brief, hand over instead (SKILL.md, "Context budget").
CTX_LIMIT=${CREW_CTX_LIMIT:-50}
# Crew agents never start their own sub-agents: only the coordinator spawns.
# An agent that needs more hands reports a SPLIT REQUEST (METHOD.md section 5).
NO_SUBAGENT_TOOLS="Agent,Task,Workflow,SendMessage,ListAgents"

cmd_status() {
  need_jq
  local be ctx flag
  herdr agent list | jq -r '.result.agents[] | [.pane_id, (.name // "-"), .agent_status, .terminal_title_stripped] | @tsv' |
  while IFS=$'\t' read -r pane name st title; do
    flag=""
    be=$(backend_of "$pane")
    ctx="-"; [[ "$be" == crew ]] && ctx=$(ctx_of "$pane")
    [[ "$ctx" == <-> ]] && (( ctx > CTX_LIMIT )) && flag=" OVER-${CTX_LIMIT}%"
    printf '%-20s %-12s %-8s %-9s %4s%% %s%s\n' "$pane" "$name" "$st" "$be" "$ctx" "$title" "$flag"
  done
}

cmd_ctx() {
  local target="${1:-}"; [[ -n "$target" ]] || die "usage: crew.sh ctx <target>"
  local pane; pane=$(pane_of "$target"); [[ -n "$pane" ]] || die "unknown agent: $target"
  local n; n=$(ctx_of "$pane")
  if [[ "$n" == <-> ]] && (( n > CTX_LIMIT )); then print -- "$target ${n}% OVER-${CTX_LIMIT}%"; else print -- "$target ${n}%"; fi
}


# Move a freshly spawned agent pane into the coordinator's "crew" tab, tiled.
# The tab lives in the workspace of the pane that runs crew.sh (the coordinator),
# so all agents show up under one workspace and on one screen. CREW_TAB=off disables it.
dock_in_crew_tab() {
  # $1 = pane id, $2 = agent name. A moved pane gets a new id, so after every
  # move the pane is looked up again by the agent name, never by the old id.
  local pane="$1" name="${2:-}" home tab target dir
  [[ "${CREW_TAB:-on}" == off ]] && { print -r -- "$pane"; return; }
  home=$(herdr pane current 2>/dev/null | jq -r '.result.pane.workspace_id // empty')
  [[ -n "$home" ]] || { print -r -- "$pane"; return; }
  tab=$(herdr tab list --workspace "$home" 2>/dev/null | jq -r '.result.tabs[] | select(.label=="crew") | .tab_id' | head -1)
  if [[ -z "$tab" ]]; then
    herdr pane move "$pane" --workspace "$home" --new-tab >/dev/null 2>&1 || { print -u2 "crew: dock: move to new tab failed"; print -r -- "$pane"; return; }
    [[ -n "$name" ]] && pane=$(pane_of "$name")
    tab=$(herdr pane get "$pane" 2>/dev/null | jq -r '.result.pane.tab_id // empty')
    if [[ -n "$tab" ]]; then
      herdr tab rename "$tab" crew >/dev/null 2>&1
      herdr tab list --workspace "$home" 2>/dev/null | jq -e --arg t "$tab" '.result.tabs[] | select(.tab_id==$t and .label=="crew")' >/dev/null \
        || print -u2 "crew: dock: could not label tab $tab as crew"
    else
      print -u2 "crew: dock: moved pane not found for '$name'"
    fi
    print -r -- "$pane"; return
  fi
  # split the largest pane in the crew tab: right if it is wide, down otherwise
  local any; any=$(herdr pane list 2>/dev/null | jq -r --arg t "$tab" '.result.panes[] | select(.tab_id==$t) | .pane_id' | head -1)
  read -r target dir < <(herdr pane layout --pane "$any" 2>/dev/null | jq -r '.result.layout.panes | max_by(.rect.width*.rect.height) | "\(.pane_id) \(if .rect.width >= 2*.rect.height then "right" else "down" end)"')
  if [[ -n "$target" ]] && herdr pane move "$pane" --tab "$tab" --target-pane "$target" --split "$dir" --ratio 0.5 >/dev/null 2>&1; then
    [[ -n "$name" ]] && pane=$(pane_of "$name")
  else
    print -u2 "crew: dock: split into crew tab failed (target=${target:-none})"
  fi
  print -r -- "$pane"
}

# Old report files under .work/<name>/ from an earlier unit with the same agent
# name look like fresh results. Move them aside on spawn.
archive_old_reports() {
  local name="$1" top work dir stamp f moved=0
  top=$(git rev-parse --show-toplevel 2>/dev/null)
  work="${CREW_WORK:-${top:+$top/.work}}"
  [[ -n "$work" ]] || return 0
  dir="$work/$name"
  [[ -d "$dir" ]] || return 0
  stamp=$(date +%Y%m%d-%H%M%S)
  setopt local_options null_glob
  for f in "$dir"/report*.md "$dir"/*.report.md "$dir"/*report*.md "$dir"/handoff*.md; do
    [[ -f "$f" ]] || continue
    mkdir -p "$dir/old-$stamp" && mv "$f" "$dir/old-$stamp/" && moved=$((moved+1))
  done
  (( moved )) && print -u2 "crew: moved $moved old report file(s) of '$name' to $dir/old-$stamp"
  return 0
}

# Crew agents in project worktrees (CREW_REPO_GLOB) may stage, commit and restore files
# without a prompt, and may not run rm or git clean. They may also run the
# test suites in throwaway Docker containers that mount such a worktree.
# Merged into that worktree's
# .claude/settings.local.json; keep that file out of git (.gitignore).
allow_git_in_worktree() {
  local cwd="${1:A}"
  [[ "$cwd" == ${~CREW_REPO_GLOB} ]] || return 0
  mkdir -p "$cwd/.claude" || return 0
  python3 - "$cwd/.claude/settings.local.json" "$CREW_REPO_GLOB" <<'PY' || print -u2 "crew: could not update $cwd/.claude/settings.local.json"
import json, os, sys
path, repo_glob = sys.argv[1:3]
rules = ["Bash(git add *)", "Bash(git commit *)", "Bash(git checkout -- *)", "Bash(git restore *)",
         f"Bash(docker run --rm -v {repo_glob}:*)"]
data = {}
if os.path.exists(path):
    with open(path) as fh:
        data = json.load(fh)
perms = data.setdefault("permissions", {})
allow = perms.setdefault("allow", [])
allow.extend(r for r in rules if r not in allow)
# Removals stay with the coordinator: agents list them as
# "REMOVAL REQUEST:" in their report instead of deleting.
deny = perms.setdefault("deny", [])
deny.extend(r for r in ["Bash(rm *)", "Bash(git clean *)"] if r not in deny)
tmp = path + ".tmp"
with open(tmp, "w") as fh:
    json.dump(data, fh, indent=2)
    fh.write("\n")
os.replace(tmp, path)
PY
  return 0
}

cmd_spawn() {
  need_jq
  local name="${1:-}" cwd="${2:-}"
  [[ -n "$name" && -n "$cwd" ]] || die "usage: crew.sh spawn <name> <cwd>"
  [[ "$name" =~ '^[a-z][a-z0-9_-]{0,31}$' ]] || die "name must match [a-z][a-z0-9_-]{0,31}"
  [[ -d "$cwd" ]] || die "cwd does not exist: $cwd"
  herdr agent get "$name" >/dev/null 2>&1 && die "agent '$name' already exists"
  archive_old_reports "$name"
  allow_git_in_worktree "$cwd"

  local out pane
  out=$(herdr workspace create --cwd "$cwd" --label "$name" --no-focus) || die "workspace create failed"
  pane=$(print -r -- "$out" | jq -r '.result.root_pane.pane_id // empty')
  [[ -n "$pane" ]] || die "no root pane in: $out"

  sleep 1
  herdr pane run "$pane" "$CC_CMD --disallowedTools $NO_SUBAGENT_TOOLS ${CREW_CLAUDE_ARGS:-}" >/dev/null || die "pane run $CC_CMD failed ($pane)"
  if [[ -n "${CREW_CC_MENU:-}" ]]; then
    [[ -n "${CREW_CC_CHOICE:-}" ]] || die "CREW_CC_MENU is set but CREW_CC_CHOICE is empty"
    herdr pane wait-output "$pane" --match "$CREW_CC_MENU" --timeout 20000 >/dev/null || die "launcher menu did not appear ($pane)"
    herdr pane run "$pane" "$CREW_CC_CHOICE" >/dev/null || die "could not choose option $CREW_CC_CHOICE ($pane)"
  fi

  # Wait for Claude Code to come up. A first visit to a folder shows a trust
  # dialog whose default is "No, exit", so move to "Yes" before confirming.
  local i st screen
  for i in {1..45}; do
    sleep 2
    screen=$(herdr pane read "$pane" --source visible 2>/dev/null)
    if print -r -- "$screen" | grep -q "I trust this folder"; then
      herdr pane send-keys "$pane" down >/dev/null; sleep 0.5
      herdr pane send-keys "$pane" enter >/dev/null; sleep 3; continue
    fi
    st=$(herdr agent get "$pane" 2>/dev/null | jq -r '.result.agent.agent_status // empty')
    [[ "$st" == idle || "$st" == done ]] && break
  done
  [[ "$st" == idle || "$st" == done ]] || die "agent not ready in $pane (state: ${st:-none}); inspect: herdr pane read $pane --source visible"
  sleep 2
  herdr agent get "$pane" >/dev/null 2>&1 || die "claude exited in $pane; inspect: herdr pane read $pane --source visible"
  [[ "$(backend_of "$pane")" == crew ]] || die "$pane is not running $MODEL_TAG — refusing to use it"
  herdr agent rename "$pane" "$name" >/dev/null || die "rename failed"
  dock_in_crew_tab "$pane" "$name" >/dev/null
  pane=$(pane_of "$name")
  print -- "ready $name $pane crew"
}

cmd_send() {
  need_jq
  local target="${1:-}" brief="${2:-}"
  [[ -n "$target" && -n "$brief" ]] || die "usage: crew.sh send <target> <brief.md>"
  [[ "$brief" = /* ]] || brief="$PWD/$brief"
  [[ -s "$brief" ]] || die "brief missing or empty: $brief"
  local pane st
  pane=$(pane_of "$target"); [[ -n "$pane" ]] || die "unknown agent: $target"
  [[ "$(backend_of "$pane")" == crew ]] || die "$target is not a crew agent — not sending"
  st=$(herdr agent get "$target" | jq -r '.result.agent.agent_status')
  [[ "$st" == idle || "$st" == done ]] || die "$target is $st — wait until it is idle"
  local msg="Hi, your next task is described in $brief. Please read it carefully, then carry it out."
  herdr agent prompt "$target" "$msg" --wait --until working --until blocked --timeout 15000 >/dev/null \
    || die "prompt not confirmed for $target — check with: crew.sh tail $target (do not resend blindly)"
  print -- "sent $target"
}

cmd_wait() {
  need_jq
  local target="${1:-}" ms="${2:-3600000}"
  [[ -n "$target" ]] || die "usage: crew.sh wait <target> [ms]"
  herdr agent wait "$target" --timeout "$ms" >/dev/null 2>&1
  local st; st=$(herdr agent get "$target" 2>/dev/null | jq -r '.result.agent.agent_status // empty')
  [[ -n "$st" ]] || st=gone
  local note=""
  if herdr agent read "$target" --source recent-unwrapped --lines 40 2>/dev/null | filtered; then
    note=" FILTERED"
  elif herdr agent read "$target" --source recent-unwrapped --lines 40 2>/dev/null | grep -qi "API Error"; then
    note=" API-ERROR"
  fi
  print -- "$target $st$note"
}

cmd_waitall() {
  [[ $# -gt 0 ]] || die "usage: crew.sh waitall <t1> <t2> ..."
  local t; for t in "$@"; do cmd_wait "$t"; done
}

cmd_tail() {
  local target="${1:-}" n="${2:-25}"
  [[ -n "$target" ]] || die "usage: crew.sh tail <target> [lines]"
  herdr agent read "$target" --source recent-unwrapped --lines "$n" | tail -n "$n"
}

cmd_approve() {
  local target="${1:-}"; [[ -n "$target" ]] || die "usage: crew.sh approve <target>"
  local screen; screen=$(herdr agent read "$target" --source recent-unwrapped --lines 20 2>/dev/null)
  if print -r -- "$screen" | grep -q "Yes, I trust this folder"; then
    # folder-trust dialog lists "No, exit" first: move down, then confirm
    herdr agent send-keys "$target" down >/dev/null; sleep 0.5
    herdr agent send-keys "$target" enter >/dev/null && print -- "approved $target (folder trust)"
  elif print -r -- "$screen" | grep -q "Enter to continue"; then
    # informational notice that waits for Enter: plain Enter dismisses it
    herdr agent send-keys "$target" enter >/dev/null && print -- "dismissed notice for $target"
  elif print -r -- "$screen" | grep -q "New MCP server found"; then
    # default option is "Continue without using this MCP server"
    herdr agent send-keys "$target" enter >/dev/null && print -- "skipped MCP server for $target"
  else
    herdr agent send-keys "$target" 1 >/dev/null && print -- "approved $target"
  fi
}

cmd_clear() {
  local target="${1:-}"; [[ -n "$target" ]] || die "usage: crew.sh clear <target>"
  herdr agent send-keys "$target" esc >/dev/null; sleep 1
  herdr agent prompt "$target" "/clear" >/dev/null && print -- "cleared $target"
}

cmd_retire() {
  need_jq
  local target="${1:-}"; [[ -n "$target" ]] || die "usage: crew.sh retire <target>"
  local pane ws
  pane=$(pane_of "$target"); [[ -n "$pane" ]] || die "unknown agent: $target"
  ws=$(herdr agent get "$target" | jq -r '.result.agent.workspace_id')
  # Keep the last screen as evidence: an error shown only on screen (not in the transcript)
  # is lost when the pane closes.
  local top work shot
  top=$(git rev-parse --show-toplevel 2>/dev/null); work="${CREW_WORK:-${top:+$top/.work}}"
  if [[ -n "$work" ]]; then
    mkdir -p "$work/$target" && shot="$work/$target/last-screen-$(date +%Y%m%d-%H%M%S).txt"
    herdr agent read "$target" --source recent-unwrapped --lines 200 2>/dev/null > "$shot"
  fi
  herdr agent send-keys "$target" ctrl+c >/dev/null; sleep 1
  herdr agent send-keys "$target" ctrl+c >/dev/null; sleep 2
  # An agent docked in the coordinator's crew tab shares that workspace: close only its pane.
  local wslabel; wslabel=$(herdr workspace get "$ws" 2>/dev/null | jq -r '.result.workspace.label // empty')
  if [[ "$wslabel" == "$target" ]]; then
    herdr workspace close "$ws" >/dev/null && print -- "retired $target ($ws)"
  else
    herdr pane close "$pane" >/dev/null && print -- "retired $target (pane $pane)"
  fi
  if [[ -n "$shot" && -s "$shot" ]] && grep -q "API Error" "$shot"; then
    print -u2 "crew: $target showed an error before retire, see $shot"
  fi
}

cmd_dock() {
  # Move already running agents into the coordinator's "crew" tab (one split pane each).
  need_jq
  (( $# )) || die "usage: crew.sh dock <agent>..."
  local a pane tab label home
  home=$(herdr pane current 2>/dev/null | jq -r '.result.pane.workspace_id // empty')
  for a in "$@"; do
    pane=$(pane_of "$a"); [[ -n "$pane" ]] || { print -- "no-agent $a"; continue; }
    tab=$(herdr pane get "$pane" 2>/dev/null | jq -r '.result.pane.tab_id // empty')
    label=$(herdr tab list --workspace "$home" 2>/dev/null | jq -r --arg t "$tab" '.result.tabs[] | select(.tab_id==$t) | .label')
    if [[ "$label" == crew ]]; then print -- "docked $a (already)"; continue; fi
    dock_in_crew_tab "$pane" "$a" >/dev/null
    print -- "docked $a $(pane_of "$a")"
  done
}

case "${1:-help}" in
  status)  shift; cmd_status "$@" ;;
  spawn)   shift; cmd_spawn "$@" ;;
  send)    shift; cmd_send "$@" ;;
  wait)    shift; cmd_wait "$@" ;;
  waitall) shift; cmd_waitall "$@" ;;
  tail)    shift; cmd_tail "$@" ;;
  ctx)     shift; cmd_ctx "$@" ;;
  approve) shift; cmd_approve "$@" ;;
  clear)   shift; cmd_clear "$@" ;;
  retire)  shift; cmd_retire "$@" ;;
  dock)    shift; cmd_dock "$@" ;;
  help|how|-h|--help) usage ;;
  *) usage; exit 2 ;;
esac
