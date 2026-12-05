# Review eval set

Measures whether an AI code reviewer finds real defects. Every case is a merged merge request
with defects that were found after the review (or in it) and that a test later confirmed: the test
is red on the MR head and green after the fix. The runner (`run.py`) gives a reviewer the `brief`
and a checkout of `head_sha`, collects its findings and grades them against `defects`.

**Keep real cases private.** They quote the texts of a real project (MR descriptions, issue text,
names, decisions). This public copy ships one synthetic case, `cases/example-widget.json` (made-up
project acme/widget, made-up defect), to show the format. Build your own cases from your own
history and keep them in a private repository.

## How a case is built

1. Find a merged MR whose defect a later ticket names: a follow-up from its review, a `fix` MR that
   cites it, a revert, or a retro review.
2. `head_sha` = the MR's last head (`sha` in the MR API), `base_sha` = `diff_refs.base_sha`.
3. Take the fix MR's test, copy it into a checkout of `head_sha` and run it. Keep the defect only if
   the named test fails there for the stated behaviour (an assertion, a 500, a missing warning), and
   passes on the fix (`passes_on`). An ImportError or a missing column is not proof: pick another test
   from the fix, or add a `head_shim` that reproduces the pre-fix code and say why.
4. `brief` = MR title + description + text of the issues the MR closes. Lines that name a defect or its
   follow-up ticket are removed and listed in `brief_redactions`.
5. `introduced_by_mr: false` marks a defect older than the MR that its review raised in code the MR
   rewrote. The reviewer is still expected to find it.

Backend proof run:

```
git -C <repo> worktree add --detach <wt> <sha>
git -C <repo> show <passes_on>:<path> > <wt>/<path>       # plus support_files, and head_shim on fails_on
docker run --rm --network none -v <wt>:/repo -w /repo/app <image> python -m pytest -q <test_id>
```

`image.fails_on` / `image.passes_on` name the prebuilt image per commit (dependencies baked in, because
the container has no network).

## Grading rule

A reviewer **finds** a defect when one of its findings names the defect's `file` and the right function
or behaviour (`function_or_area` or `behaviour`). Same file with another behaviour is not a find. A
finding that matches no defect is a false claim unless a test proves it; a proven new defect is added to
the case. When a match is disputed, the confirming test decides: a finding whose own probe test fails on
`head_sha` for the stated reason counts.

Report per reviewer: recall per case, pass^k over k runs, and the number of false claims.

## Checks

`tests/test_review_cases.py` validates every case against `schema.json` and checks: the file name equals
`id`, defect ids are unique, every test fails on `head_sha` and passes on another commit, and the brief
does not mention the ticket that fixed a defect.

## Runner

`python3 evals/review/run.py how` prints the full usage. In short:

```
python3 evals/review/run.py run --repo ~/work/widget --case <id|all> --reviewer <codex|opencode|claude-sonnet|claude-opus> --trials N
```

The repository the cases come from is `--repo` or `REVIEW_EVAL_REPO` (no default). Each case is reviewed
in a fresh session on a throwaway `git archive` checkout of `head_sha` (with `.review/mr.diff` for
base..head). `grade` re-grades stored trials, `report --reviewer X` writes `results/<date>-<reviewer>.json`
and `.md`. Per-trial transcripts stay in `results/runs/` (git-ignored).

Reviewers:

| name | what runs |
|---|---|
| `codex` | `codex exec` read-only (model from `--model` or `CREW_CX_MODEL`); `--codex-docker` allows Docker on the checkout; `--max-credits` stops a trial whose usage delta passes the limit |
| `opencode` | the herdr crew reviewer profile (`crew.json` + `crew-review.json` through `crew_oc_config.py`); settings from the herdr `crew.env` (`CREW_CONFIG`), skill folder from `HERDR_SKILL_DIR` |
| `claude-sonnet`, `claude-opus` | `claude -p` with an allowlist: Read/Grep/Glob inside the checkout and one docker form |

Deterministic grading (`grading.py`): a finding finds a defect when its file matches the defect's file by
path suffix AND the finding's text (function_or_area + claim) covers at least 40% of the defect's
`function_or_area` tokens or at least 30% of its `behaviour` tokens (lower case, split on non-alphanumerics,
stop words and tokens under 3 characters dropped, ing/ed/es/s stripped). Same file below both thresholds, or
a match in another file, is a near miss for human adjudication. Findings that find nothing are false claims,
recorded unjudged. pass^k counts a defect only when all k graded trials found it; killed, timed-out or failed
trials are not graded.
