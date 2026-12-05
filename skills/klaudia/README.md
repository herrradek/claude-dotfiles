# Klaudia: brutally honest project status (Claude Code skill)

Klaudia is a project-manager persona for Claude Code. When you call her by name
("Klaudia, status") she collects real data from git and the GitLab API, computes
metrics, and reports status, risks, problems and blockers in fixed tables. Her
hard rules: no invented numbers ("brak danych" instead of an estimate), risks
and problems kept apart, criticism of work, never of people. The persona and
most instructions are in Polish; she answers in Polish or English.

Modes: full status, delta since the last snapshot, release go/no-go, writing to
the tracker, settling a disagreement, decision support, handover before leave,
review queue, MR review, "drive the project" and short explanations. For deeper
questions she convenes advisors (see `../../agents/`): Klaudiusz (architecture,
release), Klaus (tests, coverage, mutation), Krystian (security) and Kinga
(domain and regulatory compliance).

## Contents

| Path | What it is |
|---|---|
| `SKILL.md` | persona, hard rules, process, modes, report format |
| `ref/*.md` | per-mode reference: metrics, release checklist, tracker rules, council (advisors), voice |
| `collect.py` | data collector: fetch with exit-code checks, full refs, GitLab API metrics, snapshots, delta, review queue, merged-without-review flag |
| `track.py` | the only write path to GitLab: notes, labels, close, new issue. Dry run by default, `--apply` to write, duplicate search, head-SHA guard, @login check |
| `gl.py` | shared GitLab helper (glab wrapper, SSO-proxy detection, write-once policy) |
| `projects/example.json`, `projects/example.md` | sample project config and project-facts page |
| `rules/rules_lint.py`, `rules/registry.example.yaml` | linter for a registry of hard rules (schema, unique ids, existing source files and lines, conflicting params, near-duplicate statements, hook/config rules with a missing enforcer); the registry here is a made-up example, `python3 rules/rules_lint.py` lints it |
| `tools/mr_merge.sh` | push branch, create MR, SHA-pinned merge and sync main for personal repos in one namespace; needs `MR_MERGE_HOST` and `MR_MERGE_NAMESPACE`, refuses to run without them |
| `evals/review/` | eval of AI code reviewers: `run.py` (run, grade, report; reviewers codex, opencode, claude-sonnet, claude-opus), `grading.py`, `adapters.py`, `schema.json`, README, one synthetic case `cases/example-widget.json`; the repo comes from `--repo` or `REVIEW_EVAL_REPO` |
| `tests/` | pytest suite with synthetic fixtures (no network); includes `test_rules_lint.py`, `test_review_runner.py`, `test_review_cases.py` (needs `jsonschema`) |

## Requirements

- Claude Code
- Python 3.10+ (stdlib only for the scripts; pytest for the tests)
- `git` and `glab` (GitLab CLI) logged in to your GitLab host
- optional: the advisor agents in `../../agents/`, with `PROTOCOL.md` and the read-only hook `hooks/advisor-readonly.py`

## Install

```sh
cp -r skills/klaudia ~/.claude/skills/klaudia
cp -r agents/. ~/.claude/agents/             # optional advisors, PROTOCOL.md and hooks/
```

## Configuration

One JSON file per project in `~/.claude/skills/klaudia/projects/<name>.json`,
copied from `projects/example.json`:

| Key | Meaning |
|---|---|
| `name` | project name used on the command line and for snapshots |
| `repo_path` | local checkout (`~` is expanded) |
| `remote`, `branch` | the primary remote and main branch (do not assume `origin`) |
| `gitlab_host`, `gitlab_project` | e.g. `gitlab.example.com`, `acme/widget` |
| `high_priority_label`, `done_label` | label names used by the issue metrics |
| `test_job_patterns` | substrings that mark a CI job as a test job |
| `extra_issue_projects` | other GitLab projects whose issues count too (e.g. a legacy repo) |
| `bot_users` | accounts whose notes do not count as review |
| `context` | free-text facts shown to Klaudia |

Put project facts (gates, access quirks, what she may do without asking) in
`projects/<name>.md`. Run `python3 collect.py help` and `python3 track.py help`
for usage.

Runtime data: snapshots go to `projects/<name>/snapshots/`, the merged-MR
review cache to `~/.cache/klaudia/<name>`, learnings to `LEARNINGS.md` and the
advisors' learnings to `~/.claude/agents/learnings/`. All of these are created
on first use and listed in `.gitignore`.

## Tests

```sh
# needs pytest, pyyaml and jsonschema installed
cd ~/.claude/skills/klaudia && python3 -m pytest -q
```

`tests/test_advisor_hook.py` tests the advisors' read-only hook
(`~/.claude/agents/hooks/advisor-readonly.py`, `agents/hooks/` of this export,
or `ADVISOR_HOOK=<path>`); the module is skipped when no hook is found. Set
`TMPDIR` when running it in a container: one case removes a `$TMPDIR` path.

## Safety notes

- Every write to GitLab goes through `track.py`: dry run first, `--apply` to
  execute, content from a file, never from a quoted argument. Writes are sent
  once; an empty reply raises instead of retrying (no duplicate notes).
- Exit code 2 from `collect.py` means the data is not fresh (fetch failed, SSO
  proxy returned HTML, ambiguous ref). Klaudia then reports no numbers.
- Merge, approval, project settings and anything on production stay with a
  human. Adjust the autonomy list in `projects/<name>.md` to your team.
- Snapshots and learnings contain your project's real data. Keep them out of
  any public copy of this skill (`.gitignore` does that for git).
- The advisor agents declare a `PreToolUse` hook that blocks writing shell
  commands. Install `agents/hooks/advisor-readonly.py` with them: without the
  file they still run, but nothing stops a write.

License: TBD by owner.
