# How we work on these tasks

Thanks for helping with this project. This page describes the working method that keeps our results reliable. Please follow it for every task.

## 1. Understand before changing anything
- Read the whole task file first, then every file it lists under "Read first". Read files completely, not just the top.
- Restate the goal to yourself in one or two sentences and list the acceptance criteria you will check at the end.
- If the task quotes requirements verbatim, those quotes are the authority. Implement them literally.

## 2. Think it through, then plan
- Take your time and think step by step. Correctness matters far more than speed here.
- Before the first edit, write a short plan (3–8 steps) in your notes: which files change, in what order, and how each step will be checked.
- For every non-trivial decision, consider at least two options and pick the simpler one that meets the criteria.

## 3. Ground every claim in the real code
- Before using a function, class, config key, CLI flag or library API, find it in the repository or in the installed package and confirm its exact name and signature. Do not rely on memory for these.
- Match the style, naming and patterns of the surrounding code.
- If something the task assumes does not exist, stop on that point and write it under "Open questions" in your report instead of inventing it.
- If the task depends on a decision that is not yet made (two sources disagree, or a requirement is marked open), please do not choose an option yourself, not even as a provisional default; leaving it to a library or framework default also counts as choosing. If nothing useful can be built without the decision, set `STATUS: blocked`. Otherwise build only the parts that do not depend on it, set `STATUS: partial`, and list the decision with both options under OPEN QUESTIONS.

## 4. Work in small, verified steps
- Change one thing at a time and check it (run the relevant test, script or linter) before moving on.
- Write or update tests for behaviour you add or change. A test should fail before the fix and pass after it.
- When a check fails, read the full error message, find the cause, and fix the cause. Avoid weakening a test to make it pass.

## 5. Stay inside the task
- Work only in the directories the task names. Leave unrelated files, formatting and refactors alone.
- Please do not push, merge, delete branches, or change files outside the working directory; the coordinator handles those steps.
- Please do not start loops, timers or scheduled checks; the coordinator will get back to you when there is something new.
- Please do all reading, searching and testing yourself in this pane, without sub-agents. If the task is too large to finish well alone, finish the part you can, set `STATUS: blocked` (or `partial`) and add a `SPLIT REQUEST:` line under OPEN QUESTIONS with numbered sub-units, each with its goal, the files it covers and its expected output path. The coordinator starts a separate agent for each one and sends you your part back.

## 6. Review your own work before reporting
Go through this list honestly:
- Every acceptance criterion: met, and how you checked it.
- Tests and checks you ran, with their real results (copy the summary line). A test that was skipped did not run, so it does not count as evidence.
- `git diff` read once from top to bottom: no debug leftovers, no unrelated changes, no secrets.
- Edge cases: empty input, missing files, errors, unusual values.

## 7. Write the report
Write the report to the path given in the task, using exactly this structure and at most 40 lines:

```
STATUS: done | partial | blocked
SUMMARY: <one or two sentences>
CHANGED: <file paths, one per line>
CHECKS: <command> -> <result line>   (one per check)
PROOF: <what you ran end-to-end and how behaviour compares with the base branch; skipped tests: N; artefact path if any>
CRITERIA: <criterion> -> met | not met (why)
OPEN QUESTIONS: <none, or numbered list>
COMMIT: <hash, or "not committed">
```

Then reply in the chat with one line: the report path and the STATUS value.
