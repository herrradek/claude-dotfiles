# herdr: orchestrate a cheap model crew from Claude Code (skill)

`/herdr <task>` turns the Claude Code session into a coordinator only: it plans,
writes short briefs, dispatches them to crew agents running in
herdr terminal-multiplexer panes, and verifies the results. The real
work runs on a cheap OpenAI-compatible model behind a gateway;
a model from another family (Codex) does blind second reviews of
risky changes. All agents sit in one "crew" tab, one split pane each.

## Contents

| Path | What it is |
|---|---|
| `SKILL.md` | the coordinator's rules: boundaries, workflow, layout, context budget, prompt hygiene, harnesses |
| `templates/METHOD.md` | working method every crew agent follows (plan, ground in real code, test, 40-line report) |
| `templates/brief.md`, `templates/review.md` | task brief and blind-review brief templates |
| `templates/LOOP.md` | loop contract for multi-step work driven by the coordinator |
| `templates/EVAL.md` | how to measure a change to these instructions before relying on it |
| `templates/oc-permission-probe.md` | 79-item probe for the OpenCode permission config (implementer, `--review` reviewer, OpenCode-native tools) |
| `scripts/crew.sh` | `CREW` helper: status, spawn (OpenCode / Claude Code / Sonnet / Codex), send, wait, tail, ctx, approve, clear, retire, dock, tidy, usage; `wait` exit codes 3-8 per failure state, `spawn --agent NAME` runs a Claude Code subagent |
| `scripts/crew-config.zsh` | loader of the owner settings file (`crew.env`): literal `KEY=value` lines, known keys only |
| `scripts/crew_oc_config.py` | builds one agent's OpenCode config from `opencode/crew.json`: fills placeholders, adds the agent's own `.work/<name>/`, the docker rule for its worktree, the `--review` overlay |
| `scripts/show.sh` | runs a long command in a visible, named pane of the `crew` tab and mirrors its output to a log; `--close-on-exit` closes the pane after a clean run |
| `scripts/crew-args.sh` | smaller Claude Code-only variant that passes extra launcher args (`CREW_CLAUDE_ARGS`) |
| `scripts/codex_usage.py` | Codex usage limit, reset and per-agent token ledger |
| `tests/test_crew_failure_paths.zsh` | stubs herdr/opencode/codex and checks the failure paths: killed turns (`done 99 KILLED`), missing or stale report (`NO-REPORT`, exit 3) |
| `opencode/crew.json` | OpenCode config template: gateway provider and the permission rules, an allowlist starting with `"*": "deny"` (the only safety layer for OpenCode agents) |
| `opencode/crew-review.json` | overlay for `crew.sh spawn --review`: read-only reviewer (edits only its own `.work/<name>/`, no git writes, no shell file writers) |
| `config/crew.env.example` | every setting with neutral example values; copy to `~/.config/herdr-crew/crew.env` |
| `tests/test_crew_config.py` | evaluates the generated OpenCode configs with OpenCode's last-match rule (docker forms, wrappers, tracker, secrets, reviewer) |
| `tests/test_crew_sandbox.zsh` | env scrub, per-agent docker rule, `--review`, owner settings, with stubbed herdr/opencode/codex |
| `tests/probe/` | automated permission probe: a scripted fake model (`mock_llm.py`) drives real OpenCode through every probe item in a synthetic throwaway git repo |

## Requirements

- Claude Code (the coordinator), `zsh`, `jq`, `python3`, `git`
- `herdr` terminal multiplexer with its CLI on `PATH`
- OpenCode v2 (default crew harness) and/or Claude Code pointed at your gateway
- an OpenAI-compatible gateway serving a coding model
- optional: Codex CLI, logged in
- optional: Docker, if crew agents should run test suites in throwaway containers

## Install

```sh
cp -r skills/herdr ~/.claude/skills/herdr
alias CREW=~/.claude/skills/herdr/scripts/crew.sh
```

## Configuration (settings file or environment variables)

`crew.sh` reads `${CREW_CONFIG:-~/.config/herdr-crew/crew.env}`: one
`KEY=value` per line, `#` comments, taken literally (no `$VAR`, `~` or `$(...)`
expansion), known `CREW_*` keys only. An environment variable of the same name
wins over the file. `CREW_BASE_URL`, `CREW_API_KEY_FILE` and `CREW_MODEL` are
required: without them every subcommand except `help` stops and names the key.
Start from `config/crew.env.example`.

| Variable | Default | Meaning |
|---|---|---|
| `CREW_MODEL` | required | model id the gateway serves; must appear in a crew pane's process info |
| `CREW_BASE_URL` | required | OpenAI-compatible gateway for OpenCode agents |
| `CREW_API_KEY_FILE` | required | file holding the gateway key (agents are denied any command mentioning it) |
| `CREW_CTX_WINDOW` | `128000` | context window of `CREW_MODEL` |
| `CREW_CC_CMD` | `claude --model $CREW_MODEL` | launches a Claude Code crew agent on the gateway (`--cc`) |
| `CREW_CC_MENU`, `CREW_CC_CHOICE`, `CREW_CS_CHOICE` | empty | optional: text of a launcher menu to wait for, and the option to pick for `--cc` / `--cs` |
| `CREW_GUARDRAIL_RE` | empty | if your gateway rejects prompts, an extended regex of its rejection message; `CREW wait` then reports `FILTERED`. Empty = off |
| `CREW_CS_MODEL`, `CREW_CS_CMD` | `sonnet`, `claude --model sonnet` | the `--cs` fallback harness |
| `CREW_REPO_GLOB` | empty | glob of worktrees where agents may commit and run `docker run --rm --network none -v <their worktree>:/repo -w /repo*`; empty = no docker, no extra Claude Code permissions |
| `CREW_MAIN_REPO` | `<git toplevel>` | a checkout agents must never mount into Docker (e.g. the coordinator's main clone) |
| `CREW_WORK` | `<git toplevel>/.work` | where briefs, reports and claims live; agents may write only to their own `.work/<name>/` |
| `CREW_HARNESS` | `oc` | default harness: `oc`, `cc`, `cs`, `cx` |
| `CREW_CTX_LIMIT` | `50` | context fill (%) flagged as OVER |
| `CREW_TAB` | `on` | `off` disables docking into the "crew" tab |
| `CREW_OC_CONFIG`, `CREW_OC_DATA` | `opencode/crew.json`, `~/.cache/crew-opencode` | OpenCode config template and per-agent state |
| `CREW_CX_MODEL`, `CREW_CX_EFFORT`, `CREW_CX_NETWORK`, `CREW_CX_VERSION`, `CREW_CX_DATA` | Codex default, `high`, `false`, empty (no pin), `~/.cache/crew-codex` | Codex harness |

`opencode/crew.json` holds `${KEY}` placeholders (`${HOME}`, `${CREW_BASE_URL}`,
`${CREW_API_KEY_FILE}`, `${CREW_MODEL}`, `${CREW_CTX_WINDOW}`, `${CREW_WORK_ROOT}`,
`${CREW_MAIN_REPO}`) and `@WORKTREE@` for the one allowed docker mount;
`crew.sh spawn` fills them through `scripts/crew_oc_config.py` and writes a
per-agent copy. A placeholder without a value is an error, never a silently
dropped rule. The docker rule exists only when the agent's cwd matches
`CREW_REPO_GLOB`, so an unset glob means Docker stays denied.

Every agent starts without tracker credentials: variables
such as `GITLAB_*`, `GLAB_*`, `GH_*`, `*_TOKEN`, `*_PAT` are unset
before the agent runs (model credentials stay).

## Tests

```sh
zsh ~/.claude/skills/herdr/tests/test_crew_failure_paths.zsh   # nothing real starts; prints "N passed, 0 failed"
zsh ~/.claude/skills/herdr/tests/test_crew_sandbox.zsh         # env scrub, docker rule, --review, settings file
python3 ~/.claude/skills/herdr/tests/test_crew_config.py       # static evaluation of the permission configs
zsh ~/.claude/skills/herdr/tests/probe/run_probe.sh            # needs OpenCode 2.x and Docker; scripted model, no gateway
```

## Safety notes

- The coordinator never edits project files; agents never push, merge or
  delete. Removals come back as `REMOVAL REQUEST:` lines for a human check.
- OpenCode agents have no classifier and no hooks: `crew.json` is the only
  fence. Re-run `templates/oc-permission-probe.md` after every change to it or
  to the OpenCode version. Known residual risk: a script the agent writes and
  runs, `$()` bodies, redirections to absolute paths.
- Codex agents run in the Codex sandbox (workspace-write, no network by
  default, `.git` read-only). Check the usage limit (`CREW usage`) first.
- Keep briefs plain and polite: some gateways reject prompts.
- `.work/` holds briefs and reports about your code; keep it out of git.

License: TBD by owner.
