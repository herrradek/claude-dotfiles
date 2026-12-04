# Measuring a change to crew instructions

Use this for any change to `METHOD.md`, `brief.md`, `SKILL.md` or the pointer sentence in `crew.sh`.
Context files can lower agent success and raise cost (ETH/LogicStar, ICLR 2026, arXiv 2602.11988), so a change is
kept only when it measurably helps. Crew runs on the self-hosted open-weight model cost little, which makes this cheap.

1. Write the criterion as something checkable without judgement, e.g.:
   - report has the 8 header lines in order (`grep -c '^\(STATUS\|SUMMARY\|CHANGED\|CHECKS\|PROOF\|CRITERIA\|OPEN QUESTIONS\|COMMIT\):'`)
   - report is at most 40 lines
   - no `FILTERED` from `CREW wait`
   - the agent ran the test command named in the brief
2. Pick 2–3 small tasks in a scratch repo (e.g. slugify, CSV parser, docs fix) plus 1 task where the new rule should not apply.
3. Spawn N ≥ 3 fresh agents with the new version and N ≥ 3 with the previous one (copy kept under `templates/.prev/`).
   Same tasks, same model, one worktree per agent. Retire them when done.
4. Score each report with the scripted checks; record pass counts.
5. Keep the change if the new version passes in ≥ 80% of runs and the control is not better on any criterion.
6. Add one row to `EVAL-LOG.md` (create it next to this file: date, change, tasks, N, pass counts, decision).

Max 3 agents at once on one workstation (or whatever your model server can serve in parallel).
