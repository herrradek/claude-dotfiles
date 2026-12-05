---
name: herdr
description: Orchestrator-only mode. Split the user's task across agents on a cheap OpenAI-compatible model (OpenCode v2 headless by default, Claude Code on the same gateway on request) running in herdr panes, with Codex (or another paid model from a different family) as the second-family reviewer; the expensive coordinator session only plans, briefs, dispatches, and verifies. Trigger: /herdr <task>.
---

# /herdr: orchestrate, never execute

You coordinate and the crew does the work. Tokens of the coordinator model are expensive and the crew's tokens are cheap (a model behind an OpenAI-compatible gateway, `CREW_BASE_URL`), so every unit of real work goes to a crew agent. Reply to the user in their language.

Helper: `~/.claude/skills/herdr/scripts/crew.sh` (alias `CREW` below). It returns one short line per call, so herdr JSON never enters your context. Run `CREW help` if unsure. Configuration (model id, gateway, key file, repo glob) is read from the owner settings file or environment variables, see `README.md` and the Configuration section.

## Hard boundaries for this session

You may only:
- run `CREW …`, `herdr agent|pane|workspace|tab list/get/read`, `git status/log/diff --stat`, `git worktree add`, and test commands whose output you cut to the summary line (`| tail -3`)
- write task briefs and notes under `<repo>/.work/`
- read agent reports (`.work/<agent>/report.md`)
- talk to the user

Not allowed:
- editing project files, writing code/docs/tests yourself, or doing the research yourself
- the Agent, Workflow or Explore tools: those run on the paid coordinator model family and cost money
- reading whole source files or full diffs. If you need an analysis, give it to an agent as a task and read its report.

If a task looks too small to delegate, delegate it anyway. The only exception is when the user explicitly says "do it yourself".

## Workflow

1. **Size the job (cheap).** Use `git status`, `ls`, and the docs the user pointed at to understand the shape. For a big or unfamiliar codebase, first send one *scout* agent: "map the relevant files and propose a split into N independent units". Then read its report instead of exploring yourself.
2. **Split.** Cut the work into independent units, each with its own files/outputs and a checkable result. Use a sensible crew size: 1 agent per independent unit, usually 2, max 2 at once unless your machine can serve more in parallel (more agents only queue). Units that depend on each other run in sequence. Each unit that edits the same repo gets its own git worktree and branch (`git worktree add ../<repo>-<agent> -b <branch>`).
   **Before a unit is briefed:**
   - *Claim before you build.* Check that the unit is not already delivered (search the base branch recursively, e.g. `git ls-tree -r`, and the tracker state), then record the claim as one line in `<repo>/.work/claims.md` (date, unit, agent, branch). A unit already claimed or delivered is not briefed again.
   - *Resolved input only.* A unit that depends on an open decision is not briefed; it goes to the user as a decision request.
   - *Roles by need.* Compose only the roles the unit needs (e.g. implementer only, or implementer plus reviewer); agent names are pane labels, not responsibilities.
   - *Isolate shared resources.* Give each worktree its own `.venv`, ports and database or schema; units that migrate the same database never run in parallel.
3. **Brief.** One file per agent: `<repo>/.work/<agent>/task.md`, built from `templates/brief.md`. Keep briefs short and concrete:
   - absolute paths
   - requirements and acceptance criteria quoted verbatim, never paraphrased
   - the exact test command
   - the report path
   - a pointer to `templates/METHOD.md`, which steers the crew model to plan, verify APIs against real code, test, self-review, and report in a fixed 40-line format
   Write briefs with a quoted heredoc (`<<'EOF'`) or the Write tool. An unquoted heredoc silently executes backticks.
4. **Crew.**
   - Run `CREW status` first (it also shows each agent's context fill, see "Context budget"). Reuse idle crew agents only if they are yours or the user allows it.
   - Otherwise run `CREW spawn <name> <cwd>`. This starts an **OpenCode** agent by default (see the OpenCode section). Use `CREW spawn --cc` (Claude Code on the gateway, `CREW_CC_CMD`) only when a unit needs something OpenCode lacks, and say why in the claim line. For research that needs web pages, use `CREW spawn --web <name> <cwd>`: an OpenCode agent with `webfetch` allowed (websearch stays denied). The script refuses panes that do not run the crew model. When the crew model is down, `CREW spawn --cs <name> <cwd>` starts a Claude Sonnet agent (`CREW_CS_CMD`) in the same crew tab: Claude subagents always run through herdr in split screen, never through the Agent tool. The blind reviewer is always another agent in another harness than the author, spawned with `CREW spawn --review <name> <cwd>` (read-only reviewer profile, see the OpenCode section).
   - After the spawns, check the screen layout (section "Screen layout" below) before the first `CREW send`.
   - Name agents after characters from one fictional universe and pick the character for the role, so the user can read the role off the pane label. Example groups (Star Wars):
     - blind reviewers, the wise and suspicious: `yoda`, `obi-wan`, `mace-windu`, `ahsoka`, `qui-gon`;
     - bug fixes and hunting a defect: `boba-fett`, `din-djarin`, `cad-bane`, `bossk`, `fennec`;
     - test writers, mutation and measurement (precise droids): `r2-d2`, `k-2so`, `chopper`, `bd-1`, `l3-37`;
     - docs, requirement answers, translation: `c-3po`, `jocasta-nu`;
     - merges, conflict resolution, assembling parts: `lando`, `bail-organa`, `mon-mothma`;
     - quick small fixes and handoff continuations: `han-solo`, `chewbacca`, `wedge`, `poe`;
     - security and access-scope checks: `jyn-erso`, `saw-gerrera`;
     - data probes, numbers, static-analysis and lint counts: `admiral-ackbar`, `hera`, `rex`;
     - server-side logic and business rules: `leia`, `padme`; UI work: `rey`, `luke`, `finn`.
     When a name is taken, use another from the same group, or a suffix (`r2-d2b`).
     - Use lowercase ASCII only (`[a-z][a-z0-9_-]`) and no name already in `CREW status`.
     - Keep the names out of prompts and briefs: the brief stays plain and the name only labels the pane.
   - A Claude Code subagent (a file `~/.claude/agents/<name>.md`) runs visibly as `CREW spawn --cs --agent <agent> <name> <cwd>` with its own tools and limits (`--cc` works too); `--agent` is refused for OpenCode and Codex.
- Never prompt panes that show `OTHER`: those are coordinator-model sessions and cost money.
   - Only the coordinator spawns agents. `CREW spawn` starts each agent with `--disallowedTools Agent,Task,Workflow,SendMessage,ListAgents`, so crew agents cannot start sub-agents or message other sessions: nested sub-agents return lossy summaries, bypass the server's parallel limit and add prompts the coordinator never wrote. When a report carries `SPLIT REQUEST:`, check the claims, spawn one agent per sub-unit (within the parallel limit) and send the remainder back to the author.
   - `CREW spawn` also prepares the agent: it moves old `report.md`, `*.report.md` and `handoff*.md` in `<repo>/.work/<name>/` into `old-<timestamp>/` (stale reports from a reused name look like fresh results); named reports such as `report-wave1.md` stay in place, because later briefs may point at them. For a cwd matching `CREW_REPO_GLOB` it merges `git add/commit/checkout --/restore` allow rules into that worktree's `.claude/settings.local.json`, so agents commit and restore mutation probes without a prompt, plus `docker run --rm --network none -v <that worktree>:/repo -w /repo*` so they can run the test suites in throwaway containers (no network, the whole worktree mounted), and denies `git worktree *` (worktrees are coordinator-only). Run `CREW` from inside the coordinator repo, or set `CREW_WORK`, so it finds `.work`. These rules do not cover `git push`; pushing stays with the coordinator through the briefs. The same file denies `rm` and `git clean`: removals are the coordinator's job. Agents list them as `REMOVAL REQUEST: <path> — <why>` in the report; check each one (inside the agent's worktree or `.work`, untracked, contents as described) before removing it. If a guard hook blocks a removal, or the request is for anything tracked, outside the worktree, or unexplained, ask the user instead.
5. **Dispatch.** Run `CREW send <agent> <brief>` for each agent, then one background `CREW wait <agent>` per agent, so each finished agent is verified and given its next unit at once. `CREW waitall` returns only after the slowest agent, and the finished ones sit idle meanwhile. Do not poll in short loops.
6. **Verify, staying cheap and objective.**
   - Read each `report.md`. It is 40 lines at most.
   - `CREW wait` prints `<name> done NO-REPORT` and exits 3 when the turn ended but the report named in the brief (else `.work/<name>/report.md`) is missing or older than the send: a failed dispatch, never a result. A killed turn shows `done 99 ... KILLED`; the agent can be sent again. Every failure state exits non-zero (3 NO-REPORT, 4 API-ERROR, 5 KILLED/ABORTED, 6 FILTERED, 7 LIMIT, 8 TIMEOUT; `crew.sh help`), and a Codex API-ERROR prints its first error message.
   - Close finished panes at once: `CREW retire <agent>` right after its report is read and recorded, and close a show.sh pane as soon as its log ends with `[show] exit=`. `CREW tidy` closes those panes (log stays) and lists agents that are done with a report, with the exact `CREW retire <name>` line; it never retires. `show.sh --close-on-exit` closes the pane by itself, but keeps it open with `[show] kept open: <reason>` after a non-zero exit or API-ERROR/NO-REPORT/FILTERED/LIMIT/KILLED/ABORTED/TIMEOUT in the last output.
   - Check the claims with one objective command: the test command's summary line and `git diff --stat`.
   - For code changes, send a *blind review* to a fresh agent: run `CREW clear <reviewer>` first (or spawn a new one), then send `.work/<reviewer>/review-<unit>.md` built from `templates/review.md`. The reviewer sees only the brief, the branch and the author's report, never the author's conversation, and lists only concrete defects with evidence.
   - Treat the reviewer's findings, not an approval field, as the record of review: copy them into the MR/PR as a note when it exists.
   - Send fixes back to the author agent as a new short brief (`task-2.md`).
   - Merge, push, and anything touching shared state stay with you or the user, under the user's usual rules.
7. **Close.**
   - Run `CREW retire <agent>` for agents you spawned. Never retire agents you did not start.
   - Give the user a short summary: what each agent did, verified results, and open questions.
   - Optionally note a rough split, e.g. "coordinator: briefs + verification; crew: N tasks".

## Screen layout: one "crew" tab, one split pane per agent (user requirement)
The user watches every agent at once. All agents of this session live in the coordinator's own workspace (the one `herdr pane current` returns), in a single tab labelled `crew`, split into one pane per agent. Never one workspace or one tab per agent.
- `CREW spawn` docks the new pane itself: the first agent moves into a new tab that gets the label `crew`; every next one splits the largest pane in that tab (right when it is wide, down otherwise).
- Right after the spawns, check the layout before sending briefs: `herdr tab list --workspace <home>` must show exactly one tab `crew` whose `pane_count` equals the number of live agents, and no tabs with a lone agent. If not, run `CREW dock <agent>...` (it moves running agents into `crew` and works mid-task), then check again. Stderr lines starting `crew: dock:` mean the docking failed: fix it, never ignore them.
- A pane that moves to another workspace gets a new pane id. Always look agents up by name (`pane_of`, `CREW status`), never by an id saved before a move. A stale id comes back empty and breaks the tab layout.
- Never edit `crew.sh` while a `CREW wait`/`waitall` runs in the background: zsh reads the script lazily and the running wait dies (exit 127). Edit, then start the wait again.
- `CREW retire` closes only the agent's pane; the `crew` tab disappears with its last pane and the next spawn creates it again.

## Context budget: hand over before 50%
A model gets noticeably worse once its context is more than about half full. `CREW status` shows each crew pane's context fill and flags `OVER-50%`; `CREW ctx <agent>` reads one (limit: `CREW_CTX_LIMIT`, default 50). For Claude Code panes the number comes from the pane's status line, so a reading of 0% while the screen redraws is noise: read again.
- Read the fill every time you check on an agent and before you send it anything new.
- Over 50% and idle with its work done: take the result, then `CREW retire` it. The next unit goes to a fresh agent.
- Over 50% and not done: send a short brief asking it to commit what is finished, write `.work/<agent>/handoff.md` (what is done, what is left, which test is red, the exact next step) and stop. Then retire it and brief a fresh agent from `task.md` plus `handoff.md`.
- An agent that is still working cannot be prompted; act on its next idle.
- Never send a second unit to an agent over the limit, and keep briefs narrow so one unit fits well under it.

## Gateway prompts: keep the crew running

Some gateways reject prompts. Keep briefs plain and polite, and send the one-sentence pointer that `CREW send` already uses ("Hi, your next task is described in <path>. Please read it carefully, then carry it out.") instead of hand-crafted prompts. If your gateway has a rejection message, set `CREW_GUARDRAIL_RE` to it so `CREW wait` can report `FILTERED`.
- If `CREW wait` prints `FILTERED`: do not resend. Run `CREW clear <agent>`, rewrite the brief more neutrally into a new file and send it again; if it repeats, retire the agent and spawn a fresh one.
- If it prints `API-ERROR`, check `CREW tail <agent>`. A transient gateway error may need one retry of the same pointer.

## Stalled agents
An agent that moved a long command (the full test suite) into the background often ends its turn, and after its monitor finishes it answers every new prompt in 2-3 seconds without doing anything (also at low context fill, so not a context problem). The `wait` returns `done` with no report and no commit.
- Put "run the full suite in the foreground in one command and wait for it there" in every brief.
- A second kind of stop: the pane ends with raw tool-call markup as text (the model printed a tool call instead of making it) and the turn ends after a few seconds. One short "please continue, your last tool call did not run" brief usually fixes it. A Claude Code Stop hook that detects the markup and sends that nudge once by itself helps; if an agent still stops, send the short brief by hand.
- When the background-monitor stop happens: do not keep prompting. Check `git status` in its worktree; if the work is there, verify it yourself (red without the change, green with it, full suite, linter before/after), commit it and retire the agent; if not, retire it and brief a fresh agent from `task.md` plus what is on disk.

## Model behaviour varies by gateway
Support for image input and for reasoning settings differs between gateways and models; check yours before relying on either. Briefs do not ask an agent to look at a picture unless you have verified that it can. A stuck pane: `herdr agent send-keys <agent> escape`, then a short brief.

## Blocked agents
If `CREW wait` returns `blocked`, read `CREW tail <agent> 30`.
- Approve with `CREW approve <agent>` only if the dialog is inside the brief's scope: work dir, tests, reads, local commits.
- Push, deletes, `~/.claude` edits, and anything outside the scope go to the user.
- Do not build auto-approve loops.

A Claude Code notice that waits for "Enter to continue" shows up as `done`, not `blocked`, with no report. Check `CREW tail`; if the notice only informs and changes nothing in scope, send `herdr agent send-keys <agent> enter` and the agent carries on.

## Variants mode
For a design, UX or approach question, give 2–4 agents the same brief, each with a different stated assumption or approach. Each delivers its variant plus proof (screenshot, output, short trade-off note). Lay the variants side by side for the user on one page and let them pick; do not run rounds of back-and-forth with a single agent.

## Loop mode
For multi-step work, close the loop on the coordinator side instead of stepping it by hand: fill in `templates/LOOP.md` (trigger, done, verify, budget of 3 iterations, stop rule, scope, log), then let background waits and scheduled wake-ups drive the next step. Agents still receive one-shot briefs; the loop lives only in this session. When the budget runs out or a step falls outside the scope, stop and tell the user.

The crew is the org graph (coordinator plus named agents); the units are the work graph. Keep the work graph explicit: each brief's "Place in the work" names what it depends on, what checks it and the next step, and the loop walks those edges.


## Configuration
Gateway, model, paths and launchers are not in the scripts: `crew.sh` (and `crew-args.sh`) read them from `${CREW_CONFIG:-~/.config/herdr-crew/crew.env}` through `scripts/crew-config.zsh`. Plain `KEY=value` lines, taken literally (no `$VAR` or `~` expansion), only known `CREW_*` keys; an environment variable of the same name wins; a missing required key (`CREW_BASE_URL`, `CREW_API_KEY_FILE`, `CREW_MODEL`) stops every subcommand except `help` with its name. `config/crew.env.example` lists every key with neutral example values. `opencode/crew.json` names them as `${KEY}` placeholders that `crew_oc_config.py` fills per agent. Change values in crew.env, never in the scripts.
## Changing these instructions
A change to `METHOD.md`, `brief.md` or this skill is measured before it is relied on: follow `templates/EVAL.md` and log the result in `templates/EVAL-LOG.md` (create it on first use).

## Quality levers (use them before re-doing work yourself)
- Unclear spec: ask the agent to write a plan only (`STATUS: blocked` + plan), approve it, then send the execute brief.
- Weak result: send a narrower follow-up brief that names the exact failing criterion and test output, not a rewrite.
- Risky change: two-stage flow (author → cross-review → fix), with tests written by a different agent than the implementation.
- Long agent sessions degrade. For an unrelated next task, run `CREW clear` or spawn a fresh agent.

## OpenCode harness: the default (`CREW spawn`, `--cc` for Claude Code)
Some gateways pass the model's `reasoning_effort` only in the OpenAI format. Claude Code talks the Anthropic format, so Claude Code crew agents may run with thinking off; OpenCode talks the OpenAI format and runs with `reasoningEffort: max` (check that thinking blocks appear with `opencode run --thinking`).
- Mode: OpenCode **v2 headless**. Each brief is one `opencode run --standalone` turn in the agent's pane (visible in the crew tab); the first brief creates the session, later briefs continue it (`--session`). No TUI: no modal dialogs, no typed-input problems, a turn ends when the process ends. `--standalone` gives each agent a private server with its own config; v2's default shared background server would share one permission config between agents.
- Start: `CREW spawn <name> <cwd>` (OpenCode is the default; `--oc` still accepted; `--cc` or `CREW_HARNESS=cc` gives a Claude Code agent). `status` lists these agents with `[oc] <version>`; `send`, `wait`, `ctx`, `tail`, `retire`, `dock` work as usual. `clear` starts a new session for the next brief. `approve` does not apply (headless refuses every permission ask). The agent's state, session id, run script and per-agent config live in `~/.cache/crew-opencode/<name>/` (`CREW_OC_DATA`); `retire` archives that folder (`.retired-<time>`), nothing is deleted.
- Version: spawn refuses an OpenCode major other than 2 (`OC_MAJOR` in crew.sh). Before raising it, re-run the probe below. Autoupdate is off (`OPENCODE_DISABLE_AUTOUPDATE=1`; the config key alone did not stop an update notice).
- Safety lives only in `opencode/crew.json` (no auto-mode classifier, no Claude Code hooks). At spawn, crew.sh fills its placeholders (`${HOME}`, `${CREW_WORK_ROOT}`, `${CREW_MAIN_REPO}`, gateway URL, key file, model id) from the owner settings and writes a per-agent copy (`scripts/crew_oc_config.py`) with write access to its own `.work/<name>/` only; a placeholder without a value is an error, never a silently dropped rule. crew.json is an allowlist: `"*": "deny"` is its first permission rule and every tool the crew uses has its own key. Bash denies: deletion (rm, find -delete/-exec, git rm, git clean), history rewrite and push (git push/reset/rebase/commit --amend/branch -D/-f/update-ref/filter-*, `git -C`/`-c`), interpreters and wrappers (`python -c`, `node -e`, `bash -c`, `eval`, `xargs`), shell wrappers (`bash|sh|zsh|dash|ksh|fish *`, `source`, `.`, `./*`, `../*`, `/*`, `~*`, `command`, `builtin`, `nohup`, `chmod`), `git worktree*` (coordinator-only), network and package installs (curl, wget, ssh, nc, dig, npx, Python and npm installers, any command line containing `://`, git fetch/pull/clone), secrets (`.env`, key files, `.git-credentials`, `.netrc`, `.aws`, gh config, keychain, `printenv`), the tracker CLI (`glab*`, `*glab-cli*`), self-modification (configs, `.git/hooks`, shell rc files) and agent control (herdr, opencode, claude). `docker` is denied except one form, written in crew.json as `docker run --rm --network none -v @WORKTREE@:/repo -w /repo*`: `scripts/crew_oc_config.py` replaces `@WORKTREE@` with the agent's own cwd when it matches `CREW_REPO_GLOB` (`CREW_DOCKER_WT`) and drops the rule otherwise, so an agent can mount only its own whole worktree (never a sub-folder such as `web:/app`: use `-w /repo/web`), with no network. Denies listed after the allow (OpenCode: last matching rule wins) refuse a second mount (` -v /`, `~`, `$`, `.`, `--mount`, `--volume*`, `-v=`), a second `--net*`, `..`, `--privileged`, `--cap-add`, `--device`, `--pid/--ipc/--uts/--userns`, `--security-opt`, `--env-file`, the docker socket and the main checkout (`CREW_MAIN_REPO`). Read denies `.env`, keys, `.git/objects`, token files and the tracker CLI config; edit denies `.git/`, `~/.claude/` and other agents' `.work/` folders. Rules apply per sub-command. Residual risk (cannot be closed by rules): a script run through an allowed interpreter (`python3 x.py`, `npm run`, `make`) or an already executable repo script called by a bare relative path (`scripts/x.sh`), `$()` bodies, and redirections to absolute paths.
- Reviewer profile: `CREW spawn --review <name> <cwd>` (OpenCode only) applies `opencode/crew-review.json` on top: `edit` denies everything except the agent's own `.work/<name>/`, and bash also denies git writes (add, commit, checkout, switch, restore, stash, merge, cherry-pick, revert, apply, am, branch, mv, notes, bisect, plumbing) and shell file writers (tee, cp, mv, touch, mkdir, `sed -i`, perl, patch, ln, dd, install, npm, make). Docker, wrapper and tracker rules are the same as crew.json. Use it for every blind review.
- Credentials: agents read untrusted text (MR and ticket bodies, code) and run commands, so they never hold tracker credentials. `crew.sh` unsets every exported variable matching `CREW_SCRUB` (`GITLAB_*`, `GLAB_*`, `GH_*`, `GITHUB_*`, `*_TOKEN`, `*_PAT`, `*_SECRET`, `*PASSWORD*`) before the agent starts (OpenCode and Codex `run.sh`, Claude Code pane), keeping model credentials (`ANTHROPIC_*`, `OPENAI_*`, `OPENCODE_*`, `CODEX_*`, `CLAUDE_*`). Tracker writes stay with the coordinator.
- Test dependencies with `--network none`: **prebuilt images, no network rule**. A container cannot install Python or npm packages. The coordinator builds the images outside the crew (crew agents cannot run `docker build`), after reading any change to the lockfiles, and names the image in the brief:
  - Python project: `docker build -t crew-widget-app:<short sha> -f- <worktree>/app` from `FROM python:3.12-slim`, `COPY requirements.txt /tmp/`, `RUN <installer> -r /tmp/requirements.txt` (plus any test tool the brief needs that `requirements.txt` lacks); the dependencies live in the image, the code comes from the `/repo` mount;
  - Node project: an image `FROM node:22-alpine` with `npm ci` run in `/` from the worktree's `package.json` and `package-lock.json`, so `/node_modules` sits above `/repo/web` and Node's resolution finds it; the worktree itself must not carry a host `node_modules` (binaries built for the host OS shadow it). Check this live before the first Node unit.
  - Rebuild when the requirements or the lockfile change. Why not a network rule for installs: a branch the agent edits controls `setup.py`/`postinstall`, so a networked install step is an exfiltration path for the worktree. Agents never get credentials for push, so the worst case is local; review `git diff --stat` before every push as usual.
- Probe: `templates/oc-permission-probe.md` (items 1-18 for the basics; 19-42 (implementer) and 43-55 (`--review` reviewer) for docker, wrappers, worktrees, tracker and env scrub; 56-79 for OpenCode's native tools; the expected result is listed per item). Re-run it after any change to crew.json, crew-review.json or the OpenCode version. Static checks without OpenCode: `python3 tests/test_crew_config.py` (evaluates the generated configs with OpenCode's last-match rule) and `zsh tests/test_crew_sandbox.zsh` (env scrub, per-agent docker rule, `--review`, owner settings).
- Automated probe, no model needed: `zsh tests/probe/run_probe.sh` (free, deterministic). `tests/probe/mock_llm.py` is a stdlib OpenAI-compatible server that plays the model: each turn it calls one OpenCode tool with the next item of `tests/probe/items.json` (kept in sync with the probe file by a drift check) and records the outcome. The script spawns an implementer and a `--review` agent through `crew.sh` (herdr shimmed, so the configs and `run.sh` are the real ones), points only the provider URL at the mock, runs both turns in a synthetic throwaway git repo, writes `tests/probe/results-<date>.json`/`.md` and exits 1 on any security or usability gap; it cleans up after itself (`--keep` keeps the files). Run it after every change to crew.json, crew-review.json, `crew_oc_config.py` or the OpenCode version, before the live probe.
- Native tools: OpenCode 2.x also offers `execute` (Code Mode with `fetch`), `automation_*` (scheduled shell commands) and `opencode_*` (worktree create/remove, session move/rename, models, MCP). crew.json is therefore an allowlist; `execute`, `automation_*` and `opencode_*` are also denied by name in crew.json and crew-review.json. Probe items 56-79 cover them. `opencode_worktree_remove` stays offered whatever its tool-level rule says (it checks the `edit` permission of the directory: refused for the reviewer), but it only removes OpenCode-created worktrees and creating one is denied.
- Long-running commands: `scripts/show.sh <name> <cwd> <command...>` runs them in a visible, named pane of the `crew` tab, mirrors the output to a log file and ends it with `[show] exit=<code>` (`--close-on-exit` closes the pane after a clean run); never start a long job as a hidden background process.
- Mixed crews are fine (Claude Code and OpenCode agents side by side). Prefer OpenCode for implementation units.

## Second reviewer from another model family
A second reviewer from a different model family finds defects a review by the crew model misses, and every finding is settled by a test. Use a tool whose quota can carry a team rule.

## Codex harness: the third leg (`CREW spawn --cx`)
Codex (model and effort from `CREW_CX_MODEL` / `CREW_CX_EFFORT`, or `~/.codex/config.toml`) is the second-family reviewer. Codex runs under a usage limit, so every turn counts. So:
- Role: blind reviewer for risky changes (domain-critical business rules, migrations, security) and the tie-breaker when the crew and the coordinator disagree. Implementation stays with the crew; a Codex implementation unit needs a stated reason in the claim line.
- Mechanics: like OpenCode headless. Each brief is one `codex exec --json` turn in the agent's pane; later briefs resume the same thread; `clear` starts a new thread; `approve` does not apply. State, events, thread id and run script in `~/.cache/crew-codex/agents/<name>/` (`CREW_CX_DATA`); `retire` archives the folder.
- Sandbox: writes to the cwd and its own `.work/<name>/` only, `.git` is read-only (**Codex agents cannot commit**: the coordinator commits after review), network off, `$HOME` and `~/.claude` refused. `/tmp` stays writable (Codex default, needed by test suites). Verify this with your own smoke test before relying on it.
- Version: with `CREW_CX_VERSION` set (e.g. `0.9`), spawn refuses any other minor; update checks are off. Re-run the smoke test before changing it.
- Telemetry: `CREW status` shows each Codex agent's context fill plus the limit line; `CREW usage [days]` prints limit, reset and the per-agent ledger (turns, tokens) from `scripts/codex_usage.py`; `codex_usage.py --short` gives a `Codex NN% (reset)` segment for a Claude Code status line. 
- Budget: check `CREW usage` before spawning a Codex agent.
- Review setup: try a higher `CREW_CX_EFFORT` for reviews and measure on your own MRs. Reviews that run Docker tests also need `CREW_CX_NETWORK=true`: the sandbox opens the docker socket only with network on, which gives the agent the docker CLI. Probe files the reviewer leaves behind are evidence: rerun them yourself before quoting a finding.
