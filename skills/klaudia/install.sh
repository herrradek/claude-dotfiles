#!/usr/bin/env zsh
# install.sh: install the klaudia and herdr skills and the advisor agents into a Claude Code config dir.
# Never installs system packages and never touches anything outside --config-dir and the herdr
# settings dir (default ~/.config/herdr-crew). Safe to rerun: a second run changes nothing.
set -u
emulate -L zsh
setopt pipefail

usage() {
  cat <<'USAGE'
install.sh [--config-dir DIR] [--source DIR] [--hook JSON]... [--dry-run]
install.sh help

  --config-dir DIR   Claude Code config dir (default ${CLAUDE_CONFIG_DIR:-~/.claude})
  --source DIR       checkout holding skills/klaudia, skills/herdr and agents/ (default: the
                     checkout this script runs from)
  --hook JSON        also register a hook in settings.json, e.g.
                     '{"event":"PreToolUse","matcher":"Bash","command":"python3 /path/guard.py","timeout":30}'
                     (repeatable; without it settings.json is not touched)
  --dry-run          print what would happen, change nothing

What it does:
  1. skills/klaudia and skills/herdr: copied into DIR/skills. An existing copy is updated in
     place (same-name files are overwritten, extra files are kept), so keep your own settings
     outside the skill folders.
  2. agents/: the advisors, PROTOCOL.md and hooks/advisor-readonly.py are copied into DIR/agents.
  3. settings.json: adds the --hook entries once (backup first, other entries untouched).
  4. ${CREW_CONFIG:-~/.config/herdr-crew/crew.env}: created from herdr's example, only when absent.
  5. prerequisite check: prints what is missing; installs nothing.
At the end it prints the list of things to delete to uninstall.
USAGE
}

SRC="${0:A:h:h:h}"
DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
CREW_ENV="${CREW_CONFIG:-$HOME/.config/herdr-crew/crew.env}"
DRY=0
typeset -a HOOKS

while (( $# )); do
  case "$1" in
    help|-h|--help) usage; exit 0 ;;
    --config-dir) shift; DIR="${1:?--config-dir needs a path}" ;;
    --source) shift; SRC="${1:?--source needs a path}" ;;
    --hook) shift; HOOKS+=("${1:?--hook needs a JSON object}") ;;
    --dry-run) DRY=1 ;;
    *) print -u2 "install: unknown option $1 (try: install.sh help)"; exit 2 ;;
  esac
  shift
done
DIR="${DIR:A}"; SRC="${SRC:A}"
for need in skills/klaudia/SKILL.md skills/herdr/SKILL.md agents/PROTOCOL.md; do
  [[ -f "$SRC/$need" ]] || { print -u2 "install: $SRC/$need not found (is --source the repository root?)"; exit 2; }
done

say() { print -- "$*"; }
act() { # act "<description>" cmd...: run, or only print under --dry-run
  local desc=$1; shift
  if (( DRY )); then say "  [dry-run] $desc"; else say "  $desc"; "$@"; fi
}

check_prereqs() {
  say "prerequisites:"
  local tool req missing_required=0
  for tool in python3 zsh jq glab docker herdr opencode codex; do
    req=optional; [[ "$tool" == (python3|zsh|jq) ]] && req=required
    if command -v "$tool" >/dev/null 2>&1; then
      printf '  %-9s ok       %s\n' "$tool" "$(command -v $tool)"
    else
      printf '  %-9s MISSING  (%s)\n' "$tool" "$req"
      [[ $req == required ]] && missing_required=1
    fi
  done
  if (( missing_required )); then print -u2 "install: a required tool is missing; install it, then rerun"; exit 3; fi
}

copy_tree() { # copy_tree <from> <to>: copy contents, skip VCS and cache folders
  mkdir -p "$2" && tar -C "$1" --exclude .git --exclude __pycache__ --exclude .pytest_cache -cf - . | tar -C "$2" -xf -
}

install_skill() {
  local name=$1
  say "skill $name:"
  act "copy $SRC/skills/$name -> $DIR/skills/$name" copy_tree "$SRC/skills/$name" "$DIR/skills/$name"
}

install_agents() {
  local from="$SRC/agents" to="$DIR/agents" f
  say "agents -> $to:"
  act "mkdir $to/hooks" mkdir -p "$to/hooks"
  for f in klaudiusz.md klaus.md krystian.md kinga.md PROTOCOL.md hooks/advisor-readonly.py; do
    (( DRY )) && { say "  [dry-run] copy $f"; continue }
    # the advisor files name ~/.claude/agents; point them at the chosen config dir
    sed "s#~/.claude/agents#$DIR/agents#g" "$from/$f" > "$to/$f.new" || continue
    if cmp -s "$to/$f.new" "$to/$f" 2>/dev/null; then rm -f "$to/$f.new"; else mv "$to/$f.new" "$to/$f"; say "  copied $f"; fi
  done
  (( DRY )) || chmod +x "$to/hooks/advisor-readonly.py"
}

install_hooks() {
  say "settings.json hooks:"
  (( ${#HOOKS} )) || { say "  none requested (--hook), settings.json untouched"; return; }
  local -a args flag; local h
  for h in $HOOKS; do args+=(--hook "$h"); done
  (( DRY )) && flag=(--dry-run)
  (( DRY )) || mkdir -p "$DIR"
  say "  $(python3 -I "$SRC/skills/klaudia/tools/merge_hooks.py" "$DIR/settings.json" $args $flag)"
}

install_config() {
  say "herdr settings ($CREW_ENV, only when absent):"
  local example="$SRC/skills/herdr/config/crew.env.example"
  if [[ -e "$CREW_ENV" ]]; then say "  crew.env present, kept"
  else act "create crew.env from the herdr example (example values: EDIT IT)" sh -c 'mkdir -p "$(dirname "$1")" && cp "$2" "$1"' _ "$CREW_ENV" "$example"; fi
}

uninstall_list() {
  cat <<LIST
to uninstall, delete:
  $DIR/skills/klaudia
  $DIR/skills/herdr
  $DIR/agents/{klaudiusz,klaus,krystian,kinga}.md $DIR/agents/PROTOCOL.md $DIR/agents/hooks/advisor-readonly.py
  in $DIR/settings.json: the hook entries added with --hook
  $CREW_ENV  (yours after editing, delete only if unwanted)
  $DIR/settings.json.bak-*  (backups the installer made)
LIST
}

say "install into $DIR$( (( DRY )) && print ' (dry run)')"
check_prereqs
install_skill klaudia
install_skill herdr
install_agents
install_hooks
install_config
say ""
uninstall_list
