# Task: <short title>

Working directory: <absolute path>   (please keep all changes inside it)
Report file: <absolute path>/.work/<agent>/report.md
Working method: ~/.claude/skills/herdr/templates/METHOD.md (please read it first and follow it)

## Place in the work
- Depends on: <unit/branch this builds on, or "nothing">
- Checked by: <the verify command or the reviewer unit that checks this result>
- Next step after this: <what the coordinator does with the result, e.g. blind review, merge, next unit>
- Open decisions: none   (a unit with an open decision is not briefed)
- Isolation: `.venv` at <path in this worktree>; port <n>; database/schema <name>   (shared with nobody)

## Goal
<2–4 sentences: what should exist or work when this is finished, and why.>

## Read first
- <abs path> — <why it matters>

## Requirements (verbatim)
> <quote the accepted requirement / acceptance criteria exactly; do not paraphrase>

## Acceptance criteria
1. <observable, checkable outcome>
2. <test command that must pass, e.g. `.venv/bin/pytest tests/x -q`; a Docker form such as
   `docker run --rm --network none -v <absolute worktree>:/repo -w /repo/app <prebuilt image> sh -c "..."`
   (Docker is running; mount the whole worktree, never only a sub-folder such as web/; no network, so no package installs: the
   coordinator names the prebuilt image; no `docker pull`; if refused, stop and report the message, no venv fallback)>

## Constraints
- <scope limits, files to leave alone, conventions to follow>
- Commit on the current branch with a message like `<type>: <description>` when all checks pass.
- When you change a file that existing code or tests already use (a shared component, layout, router, i18n, a helper), please also run the existing test files that cover it (find them with grep for the file or component name), not only the new tests, in the foreground in one command. If one of them fails because of your change, please leave its expected values as they are and list it under OPEN QUESTIONS, unless the brief says that the old behaviour should change too.

## Context from the coordinator
<only facts the agent cannot find in the repo; keep it short>
