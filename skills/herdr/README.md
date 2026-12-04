# herdr: orchestrate a cheap open-weight crew from Claude Code (skill)

`/herdr <task>` turns the Claude Code session into a coordinator only: it plans,
writes short briefs, dispatches them to crew agents running in
herdr terminal-multiplexer panes, and verifies the results. The real
work runs on a cheap self-hosted open-weight model behind an OpenAI-compatible
gateway; a paid model from another family (Codex) does blind second reviews of
risky changes. All agents sit in one "crew" tab, one split pane each.

## Contents

| Path | What it is |
|---|---|
| `SKILL.md` | the coordinator's rules: boundaries, workflow, layout, context budget, prompt hygiene, harnesses |
| `templates/METHOD.md` | working method every crew agent follows (plan, ground in real code, test, 40-line report) |
| `templates/brief.md`, `templates/review.md` | task brief and blind-review brief templates |
| `templates/LOOP.md` | loop contract for multi-step work driven by the coordinator |
| `templates/EVAL.md` | how to measure a change to these instructions before relying on it |
| `templates/oc-permission-probe.md` | 18-item probe for the OpenCode permission config |
| `scripts/crew.sh` | `CREW` helper: status, spawn (OpenCode / Claude Code / Sonnet / Codex), send, wait, tail, ctx, approve, clear, retire, dock, usage |
| `scripts/crew-args.sh` | smaller Claude Code-only variant that passes extra launcher args (`CREW_CLAUDE_ARGS`) |
| `scripts/codex_usage.py` | Codex credit limit, reset and per-agent token/credit ledger |
| `tests/test_crew_failure_paths.zsh` | stubs herdr/opencode/codex and checks the failure paths: killed turns (`done 99 KILLED`), missing or stale report (`NO-REPORT`, exit 3) |
| `opencode/crew.json` | OpenCode config template: gateway provider and the permission rules (the only safety layer for OpenCode agents) |

## Requirements

- Claude Code (the coordinator), `zsh`, `jq`, `python3`, `git`
- `herdr` terminal multiplexer with its CLI on `PATH`
- OpenCode v2 (default crew harness) and/or Claude Code pointed at your gateway
- an OpenAI-compatible gateway serving an open-weight coding model
- optional: Codex CLI logged in to a paid workspace
- optional: Docker, if crew agents should run test suites in throwaway containers

## Install

```sh
cp -r skills/herdr ~/.claude/skills/herdr
alias CREW=~/.claude/skills/herdr/scripts/crew.sh
```

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `CREW_MODEL` | `open-weight-coder` | model id the gateway serves; must appear in a crew pane's process info |
| `CREW_BASE_URL` | `http://localhost:4000/v1` | OpenAI-compatible gateway for OpenCode agents |
| `CREW_API_KEY_FILE` | `~/.config/opencode/gateway.key` | file holding the gateway key (agents are denied any command mentioning it) |
| `CREW_CTX_WINDOW` | `128000` | context window of `CREW_MODEL` |
| `CREW_CC_CMD` | `claude --model $CREW_MODEL` | launches a Claude Code crew agent on the gateway (`--cc`) |
| `CREW_CC_MENU`, `CREW_CC_CHOICE`, `CREW_CS_CHOICE` | empty | optional: text of a launcher menu to wait for, and the option to pick for `--cc` / `--cs` |
| `CREW_GUARDRAIL_RE` | empty | if your gateway filters prompts, an extended regex of its rejection message; `CREW wait` then reports `FILTERED`. Empty = off |
| `CREW_CS_MODEL`, `CREW_CS_CMD` | `sonnet`, `claude --model sonnet` | the `--cs` fallback harness |
| `CREW_REPO_GLOB` | empty | glob of worktrees where agents may commit and run `docker run --rm -v <glob>:/repo`; empty = no docker, no extra Claude Code permissions |
| `CREW_MAIN_REPO` | empty | a checkout agents must never mount into Docker (e.g. the coordinator's main clone) |
| `CREW_WORK` | `<git toplevel>/.work` | where briefs, reports and claims live |
| `CREW_HARNESS` | `oc` | default harness: `oc`, `cc`, `cs`, `cx` |
| `CREW_CTX_LIMIT` | `50` | context fill (%) flagged as OVER |
| `CREW_TAB` | `on` | `off` disables docking into the "crew" tab |
| `CREW_OC_CONFIG`, `CREW_OC_DATA` | `opencode/crew.json`, `~/.cache/crew-opencode` | OpenCode config template and per-agent state |
| `CREW_CX_MODEL`, `CREW_CX_EFFORT`, `CREW_CX_NETWORK`, `CREW_CX_VERSION`, `CREW_CX_DATA` | Codex default, `high`, `false`, empty (no pin), `~/.cache/crew-codex` | Codex harness |

`opencode/crew.json` holds placeholders (`${HOME}`, `${CREW_WORK}`,
`${CREW_REPO_GLOB}`, `${CREW_MAIN_REPO}`, `${SKILL_DIR}`); `crew.sh spawn`
fills them and writes a per-agent copy. A rule whose variable is unset is
dropped, so an unset `CREW_REPO_GLOB` means Docker stays denied.

## Tests

```sh
zsh ~/.claude/skills/herdr/tests/test_crew_failure_paths.zsh   # nothing real starts; prints "N passed, 0 failed"
```

## Safety notes

- The coordinator never edits project files; agents never push, merge or
  delete. Removals come back as `REMOVAL REQUEST:` lines for a human check.
- OpenCode agents have no classifier and no hooks: `crew.json` is the only
  fence. Re-run `templates/oc-permission-probe.md` after every change to it or
  to the OpenCode version. Known residual risk: a script the agent writes and
  runs, `$()` bodies, redirections to absolute paths.
- Codex agents run in the Codex sandbox (workspace-write, no network by
  default, `.git` read-only). Check the credit budget (`CREW usage`) first.
- Keep briefs plain and polite: if your gateway filters prompts, role-play,
  "ignore previous instructions", ALL-CAPS commands or pasted secrets can be
  rejected, and a rejected message poisons the whole session.
- `.work/` holds briefs and reports about your code; keep it out of git.

License: TBD by owner.
