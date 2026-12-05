# Review: <unit title>

Working directory: <absolute path of the author's worktree>   (please read only; make no changes)
Report file: <absolute path>/.work/<reviewer>/review-<unit>.md
Working method: ~/.claude/skills/herdr/templates/METHOD.md (sections 1, 3 and 6 apply)

## What to review
- Brief the author worked from: <absolute path of the author's task.md>
- Author's report: <absolute path of the author's report.md>
- Changes: `git diff <base>...<branch>` in the working directory

This review deliberately starts without the author's working notes: please judge the change only from the brief, the
code and the evidence, not from the author's explanation.

## Please check
1. Every acceptance criterion in the brief: met or not, with the file and line that shows it.
2. Run the test command from the brief yourself and copy the summary line. Count skipped tests; a skipped test is
   not evidence that a criterion is met. Docker is running: use the test command exactly as written (e.g.
   `docker run --rm --network none -v <absolute worktree>:/repo -w /repo/... <prebuilt image> sh -c "..."`, no
   `docker pull`, no installs inside the container). If that exact command is refused, stop and copy the refusal message into the report rather
   than switching to a local venv or another Python version.
3. The author's PROOF line: does the evidence really show what it claims?
4. Edge cases: empty input, errors, unusual values; changes outside the brief's scope; leftover debug code or secrets.

## Report format (at most 40 lines)
```
VERDICT: approve | changes needed
TESTS: <command> -> <summary line, including skipped count>
FINDINGS: <numbered list: file:line — defect — evidence>, or none
CRITERIA: <criterion> -> met | not met (why)
```
Then reply in the chat with one line: the report path and the VERDICT value.
