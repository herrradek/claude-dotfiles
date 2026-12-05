#!/bin/zsh
# crew.sh — compact helper for the /herdr orchestration skill.
# Keeps herdr JSON out of the orchestrator's context: every subcommand prints
# one short line per agent or a single status word.
set -u

usage() {
  cat <<'USAGE'
crew.sh — crew helper for /herdr

  crew.sh status                    one line per agent: pane | status | backend | context % | title (OVER-50% flagged)
  crew.sh spawn [--cc|--oc|--cs|--cx] [--web] [--review] [--agent NAME] <name> <cwd>
                                    new herdr workspace -> ready crew agent: OpenCode v2 headless,
                                    reasoning on, by default; --cc = Claude Code on the gateway (CREW_CC_CMD), or CREW_HARNESS=cc;
                                    --cs = Claude Sonnet on the Anthropic account (CREW_CS_CMD);
                                    --agent NAME = (--cs/--cc) run the Claude Code subagent ~/.claude/agents/NAME.md with its
                                    own tools and limits, e.g. spawn --cs --agent advisor advisor <cwd>;
                                    --cx = Codex (second-family reviewer, see SKILL.md);
                                    --web = researcher: OpenCode agent may use webfetch (websearch stays denied)
                                    --review = read-only reviewer profile (opencode/crew-review.json): edits only its
                                    own .work/<name>/, no git writes; OpenCode only
                                    every agent starts without tracker credentials in its env (CREW_SCRUB)
  crew.sh usage [days]              Codex usage limit, reset and per-agent tokens (ledger, default 30 days)
  crew.sh send <target> <brief.md>  one polite pointer sentence to an idle agent (no waiting)
  crew.sh wait <target> [ms]        wait until idle/done/blocked; prints the final state. OpenCode/Codex agents:
                                    '<name> done KILLED' = the turn was interrupted (state 'done 99');
                                    '<name> done NO-REPORT' = no report file newer than the send
                                    (<work>/<name>/report.md, or the .work/<name>/*report*.md the brief names);
                                    Codex 'API-ERROR' adds ': <first error message>' (160 chars, tokens redacted)
                                    exit codes: 0 ok, 3 NO-REPORT, 4 API-ERROR, 5 KILLED/ABORTED, 6 FILTERED, 7 LIMIT, 8 TIMEOUT
                                    (still working); with several notes the cause beats NO-REPORT
  crew.sh waitall <t1> <t2> ...     wait for several agents in turn; prints state per agent (exit code of the last failure)
  crew.sh tail <target> [lines]     last N lines of the agent terminal (default 25)
  crew.sh ctx <target>              context fill of one agent, e.g. 'r2-d2 43%' (OVER-50% when past CREW_CTX_LIMIT)
  crew.sh approve <target>          answer a blocked dialog: folder trust -> Yes, new MCP server -> skip, else press 1 (read it with tail first)
  crew.sh clear <target>            fresh context: /clear (Claude Code) or a new session (OpenCode)
  crew.sh retire <target>           exit claude and close its workspace (only agents you spawned)
  crew.sh dock <agent>...            move running agents into the coordinator's "crew" tab (spawn does this itself)
  crew.sh tidy                      close show.sh panes of the crew tab whose log ends with '[show] exit=' (log stays); LIST
                                    agents in state done with a report and the exact 'CREW retire <name>' line (never retires)
  crew.sh help                      this help

<target> is a herdr agent name (e.g. api-agent) or pane id (e.g. w9:p1).
Example:
  crew.sh spawn api-agent ~/repo && crew.sh send api-agent ~/repo/.work/api-agent/task.md
USAGE
}

die() { print -u2 -- "crew: $*"; exit 1; }
CREW_SCRIPTS="${0:A:h}"   # captured here: inside functions $0 is the function name

# ---- configuration (owner settings file or environment variables, documented in README.md) ----------
# CREW_BASE_URL      OpenAI-compatible endpoint serving the crew model (OpenCode harness)
# CREW_API_KEY_FILE  file holding that endpoint's API key (a path, never the key)
# CREW_MODEL         model id the gateway serves to the crew (the crew model). It must appear in
#                    the agent's process info, which is how crew.sh tells crew panes from paid sessions.
# CREW_CTX_WINDOW    context limit of CREW_MODEL in tokens (also written into the per-agent config)
# CREW_CC_CMD        command that starts a Claude Code crew agent on the gateway (default: claude --model $CREW_MODEL)
# CREW_CC_MENU       optional: text of a launcher menu to wait for; empty = no menu
# CREW_CC_CHOICE     optional: menu option to pick for the crew model; CREW_CS_CHOICE for the Sonnet harness
# CREW_GUARDRAIL_RE  if your gateway rejects prompts, set this to (an extended regex of) its rejection
#                    message; wait then reports FILTERED. Empty = feature off.
# CREW_CS_MODEL      model flag for the --cs harness (default sonnet); CREW_CS_CMD overrides the whole command
# CREW_REPO_GLOB     shell glob of worktrees where crew agents may commit and run docker test containers
#                    (e.g. "$HOME/work/widget-*"); empty = no extra permissions are granted
# CREW_WORK          the coordinator's .work folder (default: <git toplevel>/.work)
# CREW_MAIN_REPO     the coordinator's main checkout; never mountable into an agent's docker container
#                    (default: <git toplevel>)
# CREW_CTX_LIMIT     context fill (%) above which an agent is flagged OVER (default 50)
# Owner settings (gateway, model, paths, launchers): ${CREW_CONFIG:-~/.config/herdr-crew/crew.env}, see
# scripts/crew-config.zsh and config/crew.env.example. An environment variable of the same name wins.
# help works without it.
source "$CREW_SCRIPTS/crew-config.zsh"
CREW_CONFIG_FILE="${CREW_CONFIG:-$HOME/.config/herdr-crew/crew.env}"
[[ "${1:-help}" == (help|how|-h|--help) ]] || crew_config_load "$CREW_CONFIG_FILE" || exit 1
MODEL_TAG="${CREW_MODEL:-}"
REPO_GLOB="${CREW_REPO_GLOB:-}"   # worktrees whose agents may commit and run docker on their own worktree
GUARDRAIL_RE="${CREW_GUARDRAIL_RE:-}"   # extended regex of the gateway's prompt-rejection text
CC_MENU="${CREW_CC_MENU:-}"
CC_CHOICE="${CREW_CC_CHOICE:-}"
CS_CHOICE="${CREW_CS_CHOICE:-}"
filtered() {   # stdin = recent pane text; true when the gateway rejection message is in it
  [[ -n "$GUARDRAIL_RE" ]] && grep -qE -- "$GUARDRAIL_RE"
}

# Credentials: crew agents read untrusted content (MR text, code) and run commands, so they never
# hold tracker credentials. Every exported variable whose name matches CREW_SCRUB is unset before an
# agent starts; model credentials the harness itself needs (CREW_SCRUB_KEEP) stay.
CREW_SCRUB='(GITLAB_*|GLAB_*|GH_*|GITHUB_*|*_TOKEN|*_TOKEN_*|*_PAT|*_SECRET|*_SECRET_*|*PASSWORD*)'
CREW_SCRUB_KEEP='(ANTHROPIC_*|OPENAI_*|OPENCODE_*|CODEX_*|CLAUDE_*)'
CREW_SCRUB_FIXED="GITLAB_TOKEN GITLAB_PRIVATE_TOKEN GLAB_TOKEN GH_TOKEN GITHUB_TOKEN"
scrub_line() {   # the scrub as one line of zsh, for the generated run.sh files
  print -r -- "for v in \${(k)parameters}; do [[ \${parameters[\$v]} == *export* && \$v == $CREW_SCRUB && \$v != $CREW_SCRUB_KEEP ]] && unset \$v; done; unset v"
}
scrub_names() {   # names to unset in a launcher pane: matching exports of this shell plus the fixed list
  local v; local -a out; out=(${=CREW_SCRUB_FIXED})
  for v in ${(k)parameters}; do
    [[ ${parameters[$v]} == *export* && $v == ${~CREW_SCRUB} && $v != ${~CREW_SCRUB_KEEP} ]] && out+=($v)
  done
  print -r -- ${(u)out}
}
zmodload -F zsh/stat b:zstat
# wait/waitall exit codes, one per failure state (documented in `crew.sh help`)
NO_REPORT_RC=3 API_ERROR_RC=4 KILLED_RC=5 FILTERED_RC=6 LIMIT_RC=7 TIMEOUT_RC=8
note_rc() {   # $1 = state note, e.g. "API-ERROR NO-REPORT"; returns the exit code (the cause beats NO-REPORT)
  case "$1" in
    *FILTERED*)                 return $FILTERED_RC ;;
    *LIMIT*)                    return $LIMIT_RC ;;
    *API-ERROR*)                return $API_ERROR_RC ;;
    *KILLED*|*ABORTED*)         return $KILLED_RC ;;
    *TIMEOUT*)                  return $TIMEOUT_RC ;;
    *NO-REPORT*)                return $NO_REPORT_RC ;;
  esac
  return 0
}

work_dir() {   # the coordinator's .work folder: CREW_WORK, else <git top>/.work, else empty
  local top; top=$(git rev-parse --show-toplevel 2>/dev/null)
  print -r -- "${CREW_WORK:-${top:+$top/.work}}"
}

# "No report file after the run = failed dispatch". Each send of a headless
# agent records its time and the report it expects in <agent dir>/sent: the first .work/<name>/*report*.md
# the brief names (file name only, under the work dir), else <work>/<name>/report.md.
record_send() {   # $1 = agent data dir, $2 = name, $3 = brief
  local work rep=""
  work=$(work_dir)
  if [[ -n "$work" ]]; then
    rep=$(grep -oE "\.work/$2/[A-Za-z0-9._-]*report[A-Za-z0-9._-]*\.md" "$3" 2>/dev/null | head -1)
    rep="$work/$2/${${rep:t}:-report.md}"
  fi
  print -r -- "$(date +%s) $rep" > "$1/sent"
}

# true when the last send expected a report that is missing or older than the send; false when it is
# there, or when no report path was known (no work dir)
report_missing() {   # $1 = agent data dir
  local ts rep m
  [[ -s "$1/sent" ]] || return 1
  read -r ts rep < "$1/sent"
  [[ -n "$rep" ]] || return 1
  [[ -f "$rep" ]] || return 0
  zstat -A m +mtime -- "$rep" 2>/dev/null || return 0
  (( m[1] < ts ))
}

# first error message of a failed Codex turn: error.message (or detail) from the newest events file, else the
# "detail" of stderr.log; one line, tokens redacted, at most 160 chars
cx_error_msg() {   # $1 = agent data dir
  local d="$1" msg="" ev; local -a evs; evs=($d/events-*.jsonl(NOm)); ev=${evs[1]:-}
  [[ -n "$ev" ]] && msg=$(jq -R -r 'fromjson? | select(.type=="turn.failed" or .type=="error")
    | (.error.message // .message // .error.detail // .detail // empty)' "$ev" 2>/dev/null | head -1)
  [[ -z "$msg" && -s "$d/stderr.log" ]] && msg=$(grep -o '"detail": *"[^"]*"' "$d/stderr.log" 2>/dev/null | head -1 | sed -E 's/^"detail": *"//; s/"$//')
  [[ -n "$msg" ]] || return 0
  msg=$(print -r -- "$msg" | tr '\n\t' '  ' | perl -pe '
    s/\b(Bearer|Basic)\s+[^\s"\x27]+/$1 [redacted]/gi;
    s/\b(authorization|api[_-]?key|token|secret|password)(["\x27]?\s*[=:]\s*)[^\s,;"\x27]+/$1$2\[redacted]/gi;
    s/\bsk-[A-Za-z0-9_-]{8,}/[redacted]/g; s/\bgh[pousr]_[A-Za-z0-9]{16,}/[redacted]/g;
    s/\bglpa[t]-[A-Za-z0-9_-]{10,}/[redacted]/g; s/\beyJ[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*/[redacted]/g')
  (( ${#msg} > 160 )) && msg="${msg[1,157]}..."
  print -r -- "$msg"
}

# shared tail of oc_wait/cx_wait: appends NO-REPORT, prints the line (+ $4 = detail), returns the failure's exit code
finish_wait() {   # $1 = name, $2 = agent data dir, $3 = note so far, $4 = optional detail
  local note="$3"
  report_missing "$2" && note="${note:+$note }NO-REPORT"
  print -r -- "$1 done${note:+ $note}${4:+: $4}"
  note_rc "$note"
}
need_jq() { command -v jq >/dev/null || die "jq is required (brew install jq)"; }

pane_of() {
  local p; p=$(herdr agent get "$1" 2>/dev/null | jq -r '.result.agent.pane_id // empty')
  local d=""
  if [[ -z "$p" ]]; then   # headless agent (OpenCode or Codex): find its pane by terminal id (stable across moves)
    oc_is "$1" && d=$(oc_dir "$1"); cx_is "$1" && d=$(cx_dir "$1")
  fi
  if [[ -n "$d" ]]; then
    p=$(herdr pane list 2>/dev/null | jq -r --arg t "$(cat "$d/terminal")" '.result.panes[] | select(.terminal_id==$t) | .pane_id' | head -1)
  fi
  print -r -- "$p"
}

backend_of() {
  local pane="$1" info
  info=$(herdr pane process-info --pane "$pane" 2>/dev/null)
  if print -r -- "$info" | grep -q "$MODEL_TAG"; then
    print crew
  elif print -r -- "$info" | grep -q -- "--model $CS_MODEL"; then
    print sonnet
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
# Claude Sonnet harness (--cs): Claude subagents also go through herdr in split screen.
# The --model flag marks the pane as sonnet.
CS_MODEL="${CREW_CS_MODEL:-sonnet}"
CC_CMD="${CREW_CC_CMD:-claude --model $MODEL_TAG}"
CS_CMD="${CREW_CS_CMD:-claude --model $CS_MODEL}"

# ---- OpenCode v2 headless harness ------------------------------------------------------------------
# Why: OpenCode talks the OpenAI format to the gateway. Each brief is one `opencode run --standalone` turn in the agent's pane; later
# briefs continue the same session. Safety lives only in the per-agent copy of OC_CONFIG (no auto-mode
# classifier, no CC hooks); re-run the 18-item probe templates/oc-permission-probe.md after any change.
OC_CONFIG="${CREW_OC_CONFIG:-$CREW_SCRIPTS/../opencode/crew.json}"
OC_REVIEW_CONFIG="${OC_CONFIG:h}/crew-review.json"   # reviewer overlay (spawn --review)
OC_DOCKER_WT="${CREW_DOCKER_WT:-$REPO_GLOB}"  # cwds whose agents may run docker on their own worktree
OC_DATA_ROOT="${CREW_OC_DATA:-$HOME/.cache/crew-opencode}"
OC_MAJOR=2                      # validated major version; another major refuses to start
OC_CTX_WINDOW="${CREW_CTX_WINDOW:-128000}"   # context limit of CREW_MODEL (also written into the per-agent config)

oc_dir() { print -r -- "$OC_DATA_ROOT/$1"; }
oc_is() { [[ "$1" =~ '^[a-z][a-z0-9_-]{0,31}$' && -s "$(oc_dir "$1")/terminal" ]]; }
oc_state() { local f="$(oc_dir "$1")/state"; [[ -s "$f" ]] && head -1 "$f" | cut -d' ' -f1 || print idle; }
oc_env() {   # environment for every opencode call of agent $1
  local d; d=$(oc_dir "$1")
  print -r -- "OPENCODE_CONFIG=${(q)d}/crew.json XDG_DATA_HOME=${(q)d} OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1 OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS=600000"
}
oc_ctx() {   # context fill % of the agent's session, from the last assistant call's input tokens
  local d sid; d=$(oc_dir "$1"); sid=$(cat "$d/session" 2>/dev/null)
  [[ -n "$sid" ]] || { print -- "-"; return; }
  ( cd "$(cat "$d/cwd")" && env ${(z)$(oc_env "$1")} opencode session export "$sid" --standalone 2>/dev/null ) |
    python3 -c 'import json,sys
try:
  d=json.load(sys.stdin); t=[m["tokens"] for m in d.get("messages",[]) if m.get("type")=="assistant" and m.get("tokens")]
  x=t[-1]; print(round(100*(x["input"]+x.get("cache",{}).get("read",0))/'"$OC_CTX_WINDOW"'))
except Exception: print("-")'
}

cmd_status() {
  need_jq
  local be ctx flag
  herdr agent list | jq -r '.result.agents[] | [.pane_id, (.name // "-"), .agent_status, .terminal_title_stripped] | @tsv' |
  while IFS=$'\t' read -r pane name st title; do
    flag=""
    be=$(backend_of "$pane")
    ctx="-"; [[ "$be" == crew || "$be" == sonnet ]] && ctx=$(ctx_of "$pane")
    [[ "$ctx" == <-> ]] && (( ctx > CTX_LIMIT )) && flag=" OVER-${CTX_LIMIT}%"
    printf '%-20s %-12s %-8s %-9s %4s%% %s%s\n' "$pane" "$name" "$st" "$be" "$ctx" "$title" "$flag"
  done
  local d n
  for d in "$OC_DATA_ROOT"/*(N/); do
    n=${d:t}; oc_is "$n" || continue
    pane=$(pane_of "$n"); [[ -n "$pane" ]] || continue
    ctx=$(oc_ctx "$n"); flag=""
    [[ "$ctx" == <-> ]] && (( ctx > CTX_LIMIT )) && flag=" OVER-${CTX_LIMIT}%"
    printf '%-20s %-12s %-8s %-9s %4s%% %s%s\n' "$pane" "$n" "$(oc_state "$n")" crew "$ctx" "[oc] $(cat "$d/version" 2>/dev/null)" "$flag"
  done
  local any_cx=0
  for d in "$CX_DATA_ROOT"/*(N/); do
    n=${d:t}; cx_is "$n" || continue
    pane=$(pane_of "$n"); [[ -n "$pane" ]] || continue
    any_cx=1; ctx=$(cx_ctx "$n"); flag=""
    [[ "$ctx" == <-> ]] && (( ctx > CTX_LIMIT )) && flag=" OVER-${CTX_LIMIT}%"
    printf '%-20s %-12s %-8s %-9s %4s%% %s%s\n' "$pane" "$n" "$(cx_state "$n")" codex "$ctx" "[cx] $(cat "$d/version" 2>/dev/null)" "$flag"
  done
  (( any_cx )) && "$CX_USAGE" --cached 2>/dev/null
  return 0
}

cmd_ctx() {
  if oc_is "${1:-}"; then
    local c; c=$(oc_ctx "$1"); local f=""; [[ "$c" == <-> ]] && (( c > CTX_LIMIT )) && f=" OVER-${CTX_LIMIT}%"
    print -- "$1 ${c}%$f"; return
  fi
  if cx_is "${1:-}"; then
    local c; c=$(cx_ctx "$1"); local f=""; [[ "$c" == <-> ]] && (( c > CTX_LIMIT )) && f=" OVER-${CTX_LIMIT}%"
    print -- "$1 ${c}%$f"; return
  fi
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
  # only the default report and handoff names; named reports (report-wave1.md, report-<unit>.md) stay,
  # because later briefs may point at them
  for f in "$dir"/report.md "$dir"/*.report.md "$dir"/handoff*.md; do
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
  [[ -n "$REPO_GLOB" && "$cwd" == ${~REPO_GLOB} ]] || return 0
  mkdir -p "$cwd/.claude" || return 0
  python3 - "$cwd/.claude/settings.local.json" "$cwd" "$REPO_GLOB" <<'PY' || print -u2 "crew: could not update $cwd/.claude/settings.local.json"
import json, os, sys
path, wt, repo_glob = sys.argv[1:4]
# docker: no network, only this worktree mounted whole (a partial mount of the worktree can break test suites)
rules = ["Bash(git add *)", "Bash(git commit *)", "Bash(git checkout -- *)", "Bash(git restore *)",
         f"Bash(docker run --rm --network none -v {wt}:/repo -w /repo*)"]
data = {}
if os.path.exists(path):
    with open(path) as fh:
        data = json.load(fh)
perms = data.setdefault("permissions", {})
allow = [r for r in perms.get("allow", []) if r != f"Bash(docker run --rm -v {repo_glob}:*)"]   # superseded rule
perms["allow"] = allow
allow.extend(r for r in rules if r not in allow)
# Removals stay with the coordinator: agents list them as
# "REMOVAL REQUEST:" in their report instead of deleting.
deny = perms.setdefault("deny", [])
# worktrees are coordinator-only
deny.extend(r for r in ["Bash(rm *)", "Bash(git clean *)", "Bash(git worktree *)"] if r not in deny)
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
  local harness="${CREW_HARNESS:-oc}"
  local web=0 review=0 agent=""
  while [[ "${1:-}" == --* ]]; do
    case "$1" in --oc) harness=oc ;; --cc) harness=cc ;; --cs) harness=cs ;; --cx) harness=cx ;; --web) web=1 ;; --review) review=1 ;;
      --agent) shift; agent="${1:-}"; [[ -n "$agent" ]] || die "--agent needs a name (a file in ~/.claude/agents/NAME.md)" ;;
      *) die "unknown option: $1" ;; esac
    shift
  done
  [[ "$harness" == oc || "$harness" == cc || "$harness" == cs || "$harness" == cx ]] || die "CREW_HARNESS must be oc, cc, cs or cx"
  (( review )) && [[ "$harness" != oc ]] && die "--review is an OpenCode profile; Claude Code and Codex agents do not have it"
  if [[ -n "$agent" ]]; then
    [[ "$harness" == cs || "$harness" == cc ]] || die "--agent is a Claude Code option; use it with --cs or --cc"
    [[ "$agent" =~ '^[a-z][a-z0-9_-]*$' ]] || die "--agent name must match [a-z][a-z0-9_-]*"
    [[ -f "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/agents/$agent.md" ]] || die "no such agent: ${CLAUDE_CONFIG_DIR:-$HOME/.claude}/agents/$agent.md"
  fi
  local name="${1:-}" cwd="${2:-}"
  [[ -n "$name" && -n "$cwd" ]] || die "usage: crew.sh spawn <name> <cwd>"
  [[ "$name" =~ '^[a-z][a-z0-9_-]{0,31}$' ]] || die "name must match [a-z][a-z0-9_-]{0,31}"
  [[ -d "$cwd" ]] || die "cwd does not exist: $cwd"
  herdr agent get "$name" >/dev/null 2>&1 && die "agent '$name' already exists"
  archive_old_reports "$name"
  if [[ "$harness" == oc ]]; then oc_spawn "$name" "${cwd:A}" "$web" "$review"; return; fi
  if [[ "$harness" == cx ]]; then cx_spawn "$name" "${cwd:A}"; return; fi
  allow_git_in_worktree "$cwd"

  local out pane
  out=$(herdr workspace create --cwd "$cwd" --label "$name" --no-focus) || die "workspace create failed"
  pane=$(print -r -- "$out" | jq -r '.result.root_pane.pane_id // empty')
  [[ -n "$pane" ]] || die "no root pane in: $out"

  sleep 1
  local want=crew choice="${CREW_CC_CHOICE:-}" launch="$CC_CMD"
  [[ "$harness" == cs ]] && { want=sonnet; choice="${CREW_CS_CHOICE:-}"; launch="$CS_CMD"; }
  herdr pane run "$pane" "unset $(scrub_names); $launch ${agent:+--agent $agent }--disallowedTools $NO_SUBAGENT_TOOLS" >/dev/null || die "pane run $launch failed ($pane)"
  if [[ -n "${CREW_CC_MENU:-}" ]]; then
    [[ -n "$choice" ]] || die "CREW_CC_MENU is set but no menu choice for $want (CREW_CC_CHOICE/CREW_CS_CHOICE)"
    herdr pane wait-output "$pane" --match "$CREW_CC_MENU" --timeout 20000 >/dev/null || die "launcher menu did not appear ($pane)"
    herdr pane run "$pane" "$choice" >/dev/null || die "could not choose option $choice ($pane)"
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
  [[ "$(backend_of "$pane")" == "$want" ]] || die "$pane is not running the expected $want backend — refusing to use it"
  herdr agent rename "$pane" "$name" >/dev/null || die "rename failed"
  dock_in_crew_tab "$pane" "$name" >/dev/null
  pane=$(pane_of "$name")
  print -- "ready $name $pane $want"
}

cmd_send() {
  need_jq
  local target="${1:-}" brief="${2:-}"
  [[ -n "$target" && -n "$brief" ]] || die "usage: crew.sh send <target> <brief.md>"
  [[ "$brief" = /* ]] || brief="$PWD/$brief"
  [[ -s "$brief" ]] || die "brief missing or empty: $brief"
  [[ "$brief" != *[[:cntrl:]]* ]] || die "brief path contains control characters"
  if oc_is "$target"; then oc_send "$target" "$brief"; return; fi
  if cx_is "$target"; then cx_send "$target" "$brief"; return; fi
  local pane st
  pane=$(pane_of "$target"); [[ -n "$pane" ]] || die "unknown agent: $target"
  case "$(backend_of "$pane")" in crew|sonnet) ;; *) die "$target is not a crew agent (crew model/Sonnet) — not sending" ;; esac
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
  if oc_is "$target"; then oc_wait "$target" "$ms"; return; fi
  if cx_is "$target"; then cx_wait "$target" "$ms"; return; fi
  herdr agent wait "$target" --timeout "$ms" >/dev/null 2>&1
  local st; st=$(herdr agent get "$target" 2>/dev/null | jq -r '.result.agent.agent_status // empty')
  [[ -n "$st" ]] || st=gone
  local note=""
  if herdr agent read "$target" --source recent-unwrapped --lines 40 2>/dev/null | filtered; then
    note=" FILTERED"
  elif herdr agent read "$target" --source recent-unwrapped --lines 40 2>/dev/null | grep -qi "API Error"; then
    note=" API-ERROR"
  fi
  [[ "$st" == working ]] && note=" TIMEOUT"
  print -- "$target $st$note"
  note_rc "$note"
}

cmd_waitall() {
  [[ $# -gt 0 ]] || die "usage: crew.sh waitall <t1> <t2> ..."
  local t rc=0; for t in "$@"; do cmd_wait "$t" || rc=$?; done
  return $rc
}

cmd_tail() {
  local target="${1:-}" n="${2:-25}"
  [[ -n "$target" ]] || die "usage: crew.sh tail <target> [lines]"
  if oc_is "$target" || cx_is "$target"; then herdr pane read "$(pane_of "$target")" --source recent-unwrapped --lines "$n" 2>/dev/null | tail -n "$n"; return; fi
  herdr agent read "$target" --source recent-unwrapped --lines "$n" | tail -n "$n"
}

cmd_approve() {
  local target="${1:-}"; [[ -n "$target" ]] || die "usage: crew.sh approve <target>"
  oc_is "$target" && die "$target runs OpenCode headless: permission asks are refused automatically, nothing to approve"
  cx_is "$target" && die "$target runs Codex headless (approval never): sandbox escapes are refused, nothing to approve"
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
  if oc_is "$target"; then
    [[ "$(oc_state "$target")" == working ]] && die "$target is working — wait or retire it first"
    local d; d=$(oc_dir "$target"); [[ -f "$d/session" ]] && mv "$d/session" "$d/session.$(date +%Y%m%d-%H%M%S)"
    print -- "cleared $target (next brief starts a new OpenCode session)"; return
  fi
  if cx_is "$target"; then
    [[ "$(cx_state "$target")" == working ]] && die "$target is working — wait or retire it first"
    local d; d=$(cx_dir "$target"); [[ -f "$d/session" ]] && mv "$d/session" "$d/session.$(date +%Y%m%d-%H%M%S)"
    print -- "cleared $target (next brief starts a new Codex thread)"; return
  fi
  herdr agent send-keys "$target" esc >/dev/null; sleep 1
  herdr agent prompt "$target" "/clear" >/dev/null && print -- "cleared $target"
}

cmd_retire() {
  need_jq
  local target="${1:-}"; [[ -n "$target" ]] || die "usage: crew.sh retire <target>"
  if oc_is "$target"; then oc_retire "$target"; return; fi
  if cx_is "$target"; then cx_retire "$target"; return; fi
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
  herdr agent send-keys "$target" ctrl+c >/dev/null 2>&1; sleep 1
  herdr agent get "$target" >/dev/null 2>&1 && { herdr agent send-keys "$target" ctrl+c >/dev/null 2>&1; sleep 2; }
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

cmd_tidy() {
  # Close finished show.sh panes of the coordinator's crew tab; list done agents for the coordinator to retire.
  # Only panes of this tab are looked at (never other workspaces). Agents are never retired here.
  need_jq
  local home tab logdir log name term pane work d rep p n st
  home=$(herdr pane current 2>/dev/null | jq -r '.result.pane.workspace_id // empty')
  [[ -n "$home" ]] || die "tidy: not inside herdr"
  tab=$(herdr tab list --workspace "$home" 2>/dev/null | jq -r '.result.tabs[] | select(.label=="crew") | .tab_id' | head -1)
  [[ -n "$tab" ]] || { print -- "tidy: no crew tab"; return 0; }
  local panes; panes=$(herdr pane list 2>/dev/null | jq -r --arg t "$tab" '.result.panes[] | select(.tab_id==$t) | [.pane_id, .terminal_id] | @tsv')
  logdir=${SHOW_LOG_DIR:-$HOME/.cache/herdr-show}
  for log in "$logdir"/*.log(N); do
    name=${log:t:r}; [[ -s "$log.term" ]] || continue
    [[ "$(tail -n 1 "$log" 2>/dev/null)" == '[show] exit='* ]] || continue
    term=$(<"$log.term"); pane=$(print -r -- "$panes" | awk -F'\t' -v t="$term" '$2==t {print $1; exit}')
    [[ -n "$pane" ]] || continue
    herdr pane close "$pane" >/dev/null 2>&1 && print -- "closed $name (pane $pane, log $log)"
  done
  work=$(work_dir)
  local -a ready
  for d in "$OC_DATA_ROOT"/*(N/) "$CX_DATA_ROOT"/*(N/); do   # headless agents: done, in this tab, report newer than the send
    n=${d:t}
    if oc_is "$n" && [[ "${d:h}" == "$OC_DATA_ROOT" ]]; then st=$(oc_state "$n")
    elif cx_is "$n" && [[ "${d:h}" == "$CX_DATA_ROOT" ]]; then st=$(cx_state "$n"); else continue; fi
    [[ "$st" == done ]] || continue
    pane=$(pane_of "$n"); [[ -n "$pane" ]] && print -r -- "$panes" | grep -q "^${pane}	" || continue
    rep=$work/$n/report.md; [[ -s "$d/sent" ]] && read -r _ rep < "$d/sent"
    [[ -f "${rep:-$work/$n/report.md}" ]] && ! report_missing "$d" && ready+=("$n")
  done
  while IFS=$'\t' read -r n p; do   # herdr-listed agents (Claude Code): done, in this tab, report present
    print -r -- "$panes" | grep -q "^${p}	" && [[ -f "$work/$n/report.md" ]] && ready+=("$n")
  done < <(herdr agent list 2>/dev/null | jq -r '.result.agents[] | select(.agent_status=="done" and .name != null) | [.name, .pane_id] | @tsv')
  for n in ${(u)ready}; do print -- "$n done, report ready: CREW retire $n"; done
  return 0
}

# ---- OpenCode headless implementation -------------------------------------------------------------
oc_spawn() {
  local name="$1" cwd="$2" web="${3:-0}" review="${4:-0}" d out pane ver dwt=""
  d=$(oc_dir "$name")
  [[ -r "$OC_CONFIG" ]] || die "OpenCode config missing: $OC_CONFIG"
  (( review )) && { [[ -r "$OC_REVIEW_CONFIG" ]] || die "reviewer config missing: $OC_REVIEW_CONFIG"; }
  [[ "$cwd" == ${~OC_DOCKER_WT} ]] && dwt="$cwd"
  ver=$(opencode --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
  [[ "${ver%%.*}" == "$OC_MAJOR" ]] || die "OpenCode ${ver:-missing} is not major $OC_MAJOR; re-validate (templates/oc-permission-probe.md) before changing OC_MAJOR"
  oc_is "$name" && die "agent '$name' already exists (OpenCode)"
  [[ -d "$d" ]] && mv "$d" "$d.old-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$d" || die "cannot create $d"
  # per-agent config (scripts/crew_oc_config.py): write access to .work/<name>/ only; docker only on this project
  # worktree with --network none; --web: webfetch allowed (websearch stays denied); --review: reviewer overlay
  # placeholders in crew.json (${CREW_MODEL}, ${HOME}, ...) are filled from the owner settings
  local work top
  top=$(git rev-parse --show-toplevel 2>/dev/null); work="${CREW_WORK:-${top:+$top/.work}}"
  [[ -n "$work" ]] || die "no .work folder: run crew.sh from the coordinator repo or set CREW_WORK"
  HOME="$HOME" CREW_BASE_URL="$CREW_BASE_URL" CREW_API_KEY_FILE="$CREW_API_KEY_FILE" CREW_MODEL="$CREW_MODEL" \
  CREW_CTX_WINDOW="$CREW_CTX_WINDOW" CREW_WORK_ROOT="${work:A}" CREW_MAIN_REPO="${CREW_MAIN_REPO:-${top:-$PWD}}" \
  python3 "$CREW_SCRIPTS/crew_oc_config.py" "$OC_CONFIG" "$d/crew.json" "$name" "$web" "$review" "$dwt" "$OC_REVIEW_CONFIG" ||
    die "could not write $d/crew.json"
  print -r -- "$cwd" > "$d/cwd"; print -r -- "$ver" > "$d/version"; print idle > "$d/state"; print -r -- "$web" > "$d/web"
  if (( review )); then print review > "$d/role"; else print implementer > "$d/role"; fi
  # one turn per brief; the first creates the session, later ones continue it; state/exit go to files
  cat > "$d/run.sh" <<EOS
#!/bin/zsh
set -u
D=${(q)d}
# a killed turn (ctrl+c, closed pane, TERM) must not leave "working": send would refuse the agent forever
crew_end() { local c=\$1; [[ "\$(head -1 \$D/state 2>/dev/null)" == done* ]] && return; (( c )) || c=99; print "done \$c \$(date +%s) \$2" > \$D/state; }
trap 'crew_end \$? ABORTED' EXIT
trap 'crew_end 99 KILLED; exit 99' INT TERM HUP
cd ${(q)cwd} || { print "done 98 \$(date +%s)" > \$D/state; exit 98; }
$(scrub_line)
export $(oc_env "$name")
print "working \$(date +%s)" > \$D/state
MSG="Hi, your next task is described in \$1. Please read it carefully, then carry it out."
if [[ -s \$D/session ]]; then
  opencode run --standalone --session "\$(cat \$D/session)" "\$MSG"; rc=\$?
else
  T="crew-${name}-\$(date +%s)"
  opencode run --standalone --title "\$T" "\$MSG"; rc=\$?
  opencode session list --standalone --format json 2>/dev/null | python3 -c 'import json,sys
t=sys.argv[1]
for s in json.load(sys.stdin):
    if s.get("title")==t: print(s["id"]); break' "\$T" > \$D/session
fi
print "done \$rc \$(date +%s)" > \$D/state
EOS
  chmod 700 "$d/run.sh"
  out=$(herdr workspace create --cwd "$cwd" --label "$name" --no-focus) || die "workspace create failed"
  pane=$(print -r -- "$out" | jq -r '.result.root_pane.pane_id // empty'); [[ -n "$pane" ]] || die "no root pane"
  herdr pane get "$pane" 2>/dev/null | jq -r '.result.pane.terminal_id // empty' > "$d/terminal"
  [[ -s "$d/terminal" ]] || die "no terminal id for $pane"
  dock_in_crew_tab "$pane" "$name" >/dev/null
  pane=$(pane_of "$name"); herdr pane rename "$pane" "$name" >/dev/null 2>&1
  local webtag=""; [[ "$web" == 1 ]] && webtag=" web"; (( review )) && webtag+=" review"
  print -- "ready $name $pane crew opencode-$ver$webtag"
}

oc_send() {
  local name="$1" brief="$2" pane st i
  st=$(oc_state "$name"); [[ "$st" == working ]] && die "$name is working — wait until it is done"
  pane=$(pane_of "$name"); [[ -n "$pane" ]] || die "pane of $name not found"
  record_send "$(oc_dir "$name")" "$name" "$brief"
  herdr pane run "$pane" "$(oc_dir "$name")/run.sh ${(q)brief}" >/dev/null || die "could not start the turn for $name"
  for i in {1..20}; do sleep 1; [[ "$(oc_state "$name")" == working ]] && { print -- "sent $name"; return; }; done
  die "turn did not start for $name — check with: crew.sh tail $name"
}

oc_wait() {
  local name="$1" ms="$2" waited=0 st rc note
  while (( waited < ms )); do
    st=$(oc_state "$name"); [[ "$st" != working ]] && break
    sleep 5; (( waited += 5000 ))
  done
  st=$(oc_state "$name")
  [[ "$st" == working ]] && { print -- "$name working TIMEOUT"; return $TIMEOUT_RC; }
  read -r _ rc _ note < "$(oc_dir "$name")/state"
  [[ -z "$note" && "${rc:-0}" != 0 ]] && note="API-ERROR(exit $rc)"
  herdr pane read "$(pane_of "$name")" --source recent-unwrapped --lines 40 2>/dev/null | filtered && note="FILTERED"
  finish_wait "$name" "$(oc_dir "$name")" "$note"
}

oc_retire() {
  local name="$1" d pane top work shot
  d=$(oc_dir "$name"); pane=$(pane_of "$name")
  top=$(git rev-parse --show-toplevel 2>/dev/null); work="${CREW_WORK:-${top:+$top/.work}}"
  if [[ -n "$pane" ]]; then
    [[ "$(oc_state "$name")" == working ]] && { herdr pane send-keys "$pane" ctrl+c >/dev/null 2>&1; sleep 2; }
    if [[ -n "$work" ]]; then mkdir -p "$work/$name" && shot="$work/$name/last-screen-$(date +%Y%m%d-%H%M%S).txt"
      herdr pane read "$pane" --source recent-unwrapped --lines 200 2>/dev/null > "$shot"; fi
    herdr pane close "$pane" >/dev/null 2>&1
  fi
  mv "$d" "$d.retired-$(date +%Y%m%d-%H%M%S)"   # sessions kept as evidence, nothing deleted
  print -- "retired $name (pane ${pane:-gone})"
}

# ---- Codex headless harness -------------------------------------------------------------------------
# Why: the second-family reviewer (SKILL.md "Second reviewer from another model family"). GPT via a
# Codex under a usage limit, so every turn is
# logged (tokens) in the ledger of codex_usage.py. Each brief is one `codex exec --json`
# turn in the agent's pane; later briefs resume the same thread. Sandbox: workspace-write on the cwd plus
# the agent's own .work/<name>/, no network, approval "never" (escapes are refused, nothing to approve).
CX_DATA_ROOT="${CREW_CX_DATA:-$HOME/.cache/crew-codex}/agents"
CX_USAGE="$CREW_SCRIPTS/codex_usage.py"
CX_VERSION="${CREW_CX_VERSION:-}"   # optional pin, e.g. "0.9" = only 0.9.x starts (0.x minors break freely); empty = any
CX_MODEL="${CREW_CX_MODEL:-}"
CX_EFFORT="${CREW_CX_EFFORT:-high}"
# Docker test suites need the docker socket, which the Codex sandbox opens only with network on
# (probe). Off by default; CREW_CX_NETWORK=true per spawn for units that must run Docker tests.
CX_NETWORK="${CREW_CX_NETWORK:-false}"
[[ "$CX_NETWORK" == true || "$CX_NETWORK" == false ]] || CX_NETWORK=false

cx_dir() { print -r -- "$CX_DATA_ROOT/$1"; }
cx_is() { [[ "$1" =~ '^[a-z][a-z0-9_-]{0,31}$' && -s "$(cx_dir "$1")/terminal" ]]; }
cx_state() { local f="$(cx_dir "$1")/state"; [[ -s "$f" ]] && head -1 "$f" | cut -d' ' -f1 || print idle; }
cx_ctx() {   # context fill % from the thread's last token_count event (input tokens / model window)
  local sid f; sid=$(cat "$(cx_dir "$1")/session" 2>/dev/null)
  [[ -n "$sid" ]] || { print -- "-"; return; }
  f=$(print -l ~/.codex/sessions/**/rollout-*"$sid".jsonl(N) | head -1)
  [[ -n "$f" ]] || { print -- "-"; return; }
  grep '"token_count"' "$f" | tail -1 | jq -r '.payload.info | if . and .model_context_window then
    ((.last_token_usage.input_tokens * 100 / .model_context_window) | round) else "-" end' 2>/dev/null || print -- "-"
}

cx_spawn() {
  local name="$1" cwd="$2" d out pane ver top work
  d=$(cx_dir "$name")
  command -v codex >/dev/null || die "codex not installed (npm install -g @openai/codex)"
  ver=$(codex --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
  [[ -z "$CX_VERSION" || "$ver" == "$CX_VERSION".* ]] || die "Codex ${ver:-missing} is not $CX_VERSION.x; re-run the smoke test (templates/EVAL.md) before changing CREW_CX_VERSION"
  codex login status 2>&1 | grep -q "Logged in" || die "codex is not logged in (run: codex login)"
  cx_is "$name" && die "agent '$name' already exists (Codex)"
  top=$(git rev-parse --show-toplevel 2>/dev/null); work="${CREW_WORK:-${top:+$top/.work}}"
  [[ -n "$work" ]] || die "no .work folder: run crew.sh from the coordinator repo or set CREW_WORK"
  mkdir -p "$work/$name" || die "cannot create $work/$name"
  [[ -d "$d" ]] && mv "$d" "$d.old-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$d" || die "cannot create $d"
  print -r -- "$cwd" > "$d/cwd"; print -r -- "$ver" > "$d/version"; print idle > "$d/state"
  cat > "$d/run.sh" <<EOS
#!/bin/zsh
set -u
D=${(q)d}; U=${(q)CX_USAGE}
# a killed turn (ctrl+c, closed pane, TERM) must not leave "working": send would refuse the agent forever
crew_end() { local c=\$1; [[ "\$(head -1 \$D/state 2>/dev/null)" == done* ]] && return; (( c )) || c=99; print "done \$c \$(date +%s) \$2" > \$D/state; }
trap 'crew_end \$? ABORTED' EXIT
trap 'crew_end 99 KILLED; exit 99' INT TERM HUP
cd ${(q)cwd} || { print "done 98 \$(date +%s)" > \$D/state; exit 98; }
$(scrub_line)
print "working \$(date +%s)" > \$D/state
MSG="Hi, your next task is described in \$1. Please read it carefully, then carry it out."
EV=\$D/events-\$(date +%Y%m%d-%H%M%S).jsonl
before=\$(\$U used 2>/dev/null || print -)
OPTS=(--json ${CX_MODEL:+-m ${(q)CX_MODEL}} -c 'model_reasoning_effort="${CX_EFFORT}"' -c 'sandbox_mode="workspace-write"'
      -c 'approval_policy="never"' -c 'sandbox_workspace_write.network_access=${CX_NETWORK}'
      -c 'sandbox_workspace_write.writable_roots=["${work}/${name}"]' -o \$D/last-message.md)
if [[ -s \$D/session ]]; then set -- resume "\${OPTS[@]}" "\$(cat \$D/session)" "\$MSG"; else set -- "\${OPTS[@]}" "\$MSG"; fi
codex exec "\$@" </dev/null 2>>\$D/stderr.log | tee \$EV | jq --unbuffered -r 'select(.type=="item.completed") | .item |
  if .type=="agent_message" then "» " + .text elif .type=="command_execution" then "\$ " + .command
  elif .type=="file_change" then "~ " + ([.changes[]?.path] | join(" ")) else empty end' 2>/dev/null
rc=\${pipestatus[1]}
[[ -s \$D/session ]] || jq -r 'select(.type=="thread.started") | .thread_id' \$EV | head -1 > \$D/session
note=""
jq -e 'select(.type=="turn.failed" or .type=="error")' \$EV >/dev/null 2>&1 && note=API-ERROR   # top-level only: item errors (e.g. AGENTS.md truncated) are warnings
grep -qi 'usage limit\\|rate limit\\|spend control' \$EV \$D/stderr.log && note=LIMIT
\$U ledger-add ${(q)name} \$EV "\$before" "\$(\$U used 2>/dev/null || print -)" 2>/dev/null
print "done \$rc \$(date +%s) \$note" > \$D/state
EOS
  chmod 700 "$d/run.sh"
  out=$(herdr workspace create --cwd "$cwd" --label "$name" --no-focus) || die "workspace create failed"
  pane=$(print -r -- "$out" | jq -r '.result.root_pane.pane_id // empty'); [[ -n "$pane" ]] || die "no root pane"
  herdr pane get "$pane" 2>/dev/null | jq -r '.result.pane.terminal_id // empty' > "$d/terminal"
  [[ -s "$d/terminal" ]] || die "no terminal id for $pane"
  dock_in_crew_tab "$pane" "$name" >/dev/null
  pane=$(pane_of "$name"); herdr pane rename "$pane" "$name" >/dev/null 2>&1
  print -- "ready $name $pane codex-$ver ${CX_MODEL:-default}/$CX_EFFORT net=$CX_NETWORK ($("$CX_USAGE" --cached 2>/dev/null))"
}

cx_send() {
  local name="$1" brief="$2" pane i
  [[ "$(cx_state "$name")" == working ]] && die "$name is working — wait until it is done"
  pane=$(pane_of "$name"); [[ -n "$pane" ]] || die "pane of $name not found"
  record_send "$(cx_dir "$name")" "$name" "$brief"
  herdr pane run "$pane" "$(cx_dir "$name")/run.sh ${(q)brief}" >/dev/null || die "could not start the turn for $name"
  for i in {1..20}; do sleep 1; [[ "$(cx_state "$name")" == working ]] && { print -- "sent $name"; return; }; done
  die "turn did not start for $name — check with: crew.sh tail $name"
}

cx_wait() {
  local name="$1" ms="$2" waited=0 st rc note
  while (( waited < ms )); do
    [[ "$(cx_state "$name")" != working ]] && break
    sleep 5; (( waited += 5000 ))
  done
  st=$(cx_state "$name")
  [[ "$st" == working ]] && { print -- "$name working TIMEOUT"; return $TIMEOUT_RC; }
  read -r _ rc _ note < "$(cx_dir "$name")/state"
  [[ -z "$note" && "${rc:-0}" != 0 ]] && note="API-ERROR(exit $rc)"
  local detail=""; [[ "$note" == API-ERROR* ]] && detail=$(cx_error_msg "$(cx_dir "$name")")
  finish_wait "$name" "$(cx_dir "$name")" "$note" "$detail"
}

cx_retire() {
  local name="$1" d pane top work shot
  d=$(cx_dir "$name"); pane=$(pane_of "$name")
  top=$(git rev-parse --show-toplevel 2>/dev/null); work="${CREW_WORK:-${top:+$top/.work}}"
  if [[ -n "$pane" ]]; then
    [[ "$(cx_state "$name")" == working ]] && { herdr pane send-keys "$pane" ctrl+c >/dev/null 2>&1; sleep 2; }
    if [[ -n "$work" ]]; then mkdir -p "$work/$name" && shot="$work/$name/last-screen-$(date +%Y%m%d-%H%M%S).txt"
      herdr pane read "$pane" --source recent-unwrapped --lines 200 2>/dev/null > "$shot"; fi
    herdr pane close "$pane" >/dev/null 2>&1
  fi
  mv "$d" "$d.retired-$(date +%Y%m%d-%H%M%S)"   # events and thread id kept as evidence, nothing deleted
  print -- "retired $name (pane ${pane:-gone})"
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
  tidy)    shift; cmd_tidy "$@" ;;
  usage)   shift; "$CX_USAGE" --refresh; "$CX_USAGE" ledger "${1:-30}" ;;
  help|how|-h|--help) usage ;;
  *) usage; exit 2 ;;
esac
