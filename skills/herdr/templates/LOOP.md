# Loop contract (coordinator side)

The coordinator runs the loop. Crew agents get one-shot briefs only: a loop, timer or polling request inside a
prompt is easy to get wrong. Fill this in before the loop starts; no contract, no loop.

Autonomous tick (no user present): see the klaudia skill's `ref/loop.md`; it fills the fields below.

| Field | Value |
|---|---|
| Trigger | `CREW waitall` finishing in the background / scheduled wake-up / pipeline result |
| Done | `<one checkable outcome, e.g. green pipeline on branch X, report STATUS: done with PROOF line>` |
| Verify | `<objective command: test summary line, git diff --stat, glab ci status>` |
| Budget | max 3 iterations per problem; `<time limit>` overall |
| Stop and escalate | budget used up, or the next step is outside scope (push to protected branch, merge, settings, people): stop and tell the user |
| Scope | `<worktree / branch>`; the loop never merges and never pushes to protected branches |
| Log | one line per iteration in `<repo>/.work/loop-log.md`: date, step, verification result, decision |
| Claim | unit checked as not delivered and recorded in `<repo>/.work/claims.md` before the first brief |
| Input | resolved only; an open decision stops the loop and goes to the user |
| Isolation | own `.venv`, ports and database/schema per worktree; no two parallel units migrate the same database |
| Review | blind: a fresh agent (`CREW clear` or new spawn) with `templates/review.md`; findings, not approvals, are the record |

## One iteration

1. Wake on the trigger.
2. Run the verify command.
3. Pass → next unit, blind review, or report to the user. Skipped tests count as not passed. Fail with budget left → write a narrow fix brief
   (`task-N.md`) quoting the failing output, `CREW send`, log the line. Fail without budget → stop and escalate.
