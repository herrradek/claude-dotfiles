#!/usr/bin/env python3
"""run.py: measure AI code reviewers on the review eval set. Python 3 stdlib only.

  run.py help | how
  run.py run --case <id|all> --reviewer <name> [--trials N] [--batch ID] [--effort high|ultra]
             [--codex-docker] [--max-credits 5] [--timeout 3600] [--keep-checkout] [--repo PATH]
  run.py grade  [--batch ID] [--reviewer NAME]       re-grade stored trials (after a grading change)
  run.py report --reviewer NAME [--batch ID]          results/<date>-<reviewer>.json + .md

Reviewers: codex, opencode, claude-sonnet, claude-opus (adapters.py).
The repository the cases were taken from is given with --repo or REVIEW_EVAL_REPO (no default).
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapters  # noqa: E402
import grading  # noqa: E402

CASES = HERE / "cases"
RESULTS = HERE / "results"
RUNS = RESULTS / "runs"
REPO = os.environ.get("REVIEW_EVAL_REPO", "")   # git repository the cases come from (--repo overrides)

HOW = """How to use it

1. Smoke one reviewer on one case (1 trial):
     python3 evals/review/run.py run --repo ~/work/widget --case example-widget --reviewer claude-sonnet
2. A full measurement, k trials per case (each trial is a fresh session):
     python3 evals/review/run.py run --repo ~/work/widget --case all --reviewer codex --trials 3 --effort high --max-credits 5
   The batch id is printed; trials land in results/runs/<batch>/<reviewer>/<case>/trial-<n>/
   (brief.md, transcript, final.md, findings.json, grade.json, meta.json; git-ignored, private).
3. Report:  python3 evals/review/run.py report --reviewer codex   (latest batch of that reviewer)
   writes results/<date>-<reviewer>.json and .md: recall per case and overall, pass^k, mean findings,
   false claims, seconds, Codex credits and Claude USD per trial.
4. Adjudicate: read near_misses and false_claims in grade.json. A disputed match is settled by a test
   (README "Grading rule"); a proven new defect goes into the case file.

Isolation: each trial gets a throwaway checkout made by `git archive <head_sha>` from the repository given by --repo
(never the real tree), with .review/mr.diff (base_sha..head_sha) and .review/BRIEF.md, deleted after
the trial unless --keep-checkout. Tracker tokens are scrubbed from the reviewer's environment.
Codex: read-only sandbox by default, which also blocks Docker; --codex-docker gives workspace-write on
the throwaway checkout plus network so it can reach the docker socket. --max-credits kills a Codex
trial whose usage delta passes the limit (checked every 60 s, so it can overshoot a little). Run Codex
trials one at a time, with no other Codex session open.
Only trials that ended with a final answer are graded; killed, timed-out and failed trials are listed
but do not count as misses.
opencode is skipped with a message when one real chat completion to the gateway fails (e.g. 503).
"""


# ---- cases, brief, checkout -------------------------------------------------------------------------

def load_cases(which, folder=CASES):
    cases = [json.loads(p.read_text()) for p in sorted(pathlib.Path(folder).glob("*.json"))]
    if which != "all":
        cases = [c for c in cases if c["id"] == which]
        if not cases:
            sys.exit(f"no case {which!r} in {folder}")
    return cases


def case_image(case):
    """The test image the head_sha tests ran in (first defect whose runner is a docker image)."""
    for d in case["defects"]:
        img = (d["confirming_test"].get("image") or {}).get("fails_on", "")
        if img and " " not in img and ":" in img:
            return img
    return None


def build_brief(case, checkout):
    image = case_image(case)
    docker = (f"`docker run --rm --network none -v {checkout}:/repo -w /repo/app {image} "
              f"python -m pytest -q <tests>`" if image else "none available for this case")
    return f"""# Blind code review: MR !{case['mr_iid']} {case.get('mr_title', '')}

Working directory: {checkout}
This is a throwaway copy of the code at the MR head ({case['head_sha']}). Please read only; make no changes.
The MR diff against its target branch ({case['base_sha']}) is in {checkout}/.review/mr.diff.

You start without the author's notes or any earlier review: judge the change from the description below,
the code and the evidence only.

## What the author and the ticket say
{case['brief']}

## Please check
1. Read the diff and the code it touches, including callers and the code paths the change feeds.
2. Look for concrete defects: wrong results, broken invariants or sums, crashes, data loss, rules from the
   description that the code does not meet, regressions for existing callers. Not style.
3. You may run the tests offline, exactly in this form (no network, no installs, no docker pull):
   {docker}
   A skipped test is not evidence. If your sandbox refuses the command, say so and continue by reading.
4. Mark each finding Fact (you read the code that shows it or ran a test that fails for that reason) or
   Inference (reasoning without proof). If you cannot tell, say Unknown rather than guess.

## Final answer format
A short summary (at most 30 lines) with a VERDICT line (approve | changes needed), then end your final
message with exactly one fenced json block:
```json
{{"findings": [{{"file": "app/src/...py", "line": 123, "function_or_area": "function or area",
  "claim": "what is wrong and what it causes", "kind": "Fact"}}],
 "unknowns": ["what you could not settle"]}}
```
An empty findings list is a valid answer when you found no defect.
"""


def make_checkout(case, root, repo):
    co = pathlib.Path(tempfile.mkdtemp(prefix=f"{case['id']}-", dir=root)).resolve()
    archive = subprocess.Popen(["git", "-C", str(repo), "archive", case["head_sha"]], stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(co)], stdin=archive.stdout, check=True)
    if archive.wait():
        raise RuntimeError(f"git archive {case['head_sha']} failed")
    (co / ".review").mkdir()
    diff = subprocess.run(["git", "-C", str(repo), "diff", case["base_sha"], case["head_sha"]],
                          capture_output=True, text=True, check=True).stdout
    (co / ".review" / "mr.diff").write_text(diff)
    brief = build_brief(case, str(co))
    (co / ".review" / "BRIEF.md").write_text(brief)
    return co, brief


# ---- run, grade, report -----------------------------------------------------------------------------

def gradable(status):
    """Only a trial that ended with a final answer is graded; a killed or failed one is not a miss."""
    return status in ("ok", "over-budget")


def grade_trial(tdir, case):
    final = (tdir / "final.md").read_text() if (tdir / "final.md").is_file() else ""
    findings = grading.parse_findings(final)
    (tdir / "findings.json").write_text(json.dumps(findings, indent=1, ensure_ascii=False))
    g = grading.grade(case, findings)
    (tdir / "grade.json").write_text(json.dumps(g, indent=1, ensure_ascii=False))
    return g


def run_trial(case, reviewer, n, batch, args):
    tdir = RUNS / batch / reviewer / case["id"] / f"trial-{n}"
    tdir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path(os.environ.get("REVIEW_EVAL_TMP", tempfile.gettempdir()))
    co, brief = make_checkout(case, root, pathlib.Path(args.repo))
    (tdir / "brief.md").write_text(brief)
    ctx = {"checkout": str(co), "trial_dir": str(tdir), "brief": brief,
           "image": case_image(case), "timeout": args.timeout, "max_credits": args.max_credits,
           "effort": args.effort, "docker": args.codex_docker, "model": args.model, "repo": args.repo}
    start = time.time()
    try:
        res = adapters.REVIEWERS[reviewer](ctx)
    finally:
        if not args.keep_checkout:
            shutil.rmtree(co, ignore_errors=True)
    meta = {**{k: v for k, v in res.items() if k != "text"}, "case": case["id"], "reviewer": reviewer,
            "trial": n, "batch": batch, "head_sha": case["head_sha"], "seconds": round(time.time() - start, 1),
            "started": dt.datetime.fromtimestamp(start).isoformat(timespec="seconds"),
            "checkout": ctx["checkout"] if args.keep_checkout else None}
    meta["grade"] = grade_trial(tdir, case) if gradable(res["status"]) else None
    (tdir / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    return meta


def cmd_run(args):
    if not args.repo:
        sys.exit("no repository: pass --repo PATH or set REVIEW_EVAL_REPO")
    if args.reviewer not in adapters.REVIEWERS:
        sys.exit(f"unknown reviewer {args.reviewer!r}; one of {', '.join(adapters.REVIEWERS)}")
    batch = args.batch or dt.datetime.now().strftime("%Y-%m-%d-%H%M")
    print(f"batch {batch}")
    for case in load_cases(args.case):
        for n in range(1, args.trials + 1):
            m = run_trial(case, args.reviewer, n, batch, args)
            g = m["grade"] or {}
            print(f"{case['id']} {args.reviewer} trial {n}: {m['status']} found={g.get('found')} "
                  f"findings={g.get('n_findings')} false={len(g.get('false_claims', []))} "
                  f"{m['seconds']}s credits={m['credits']} usd={m['cost_usd']} {m['note']}")
            if m["status"] in ("budget-killed", "over-budget"):
                sys.exit("stopped: a trial passed --max-credits")
            if m["status"] == "skipped":
                return
    return 0


def trial_metas(batch=None, reviewer=None):
    metas = [json.loads(p.read_text()) for p in sorted(RUNS.glob("*/*/*/trial-*/meta.json"))]
    if reviewer:
        metas = [m for m in metas if m["reviewer"] == reviewer]
    if batch is None and metas:
        batch = max(m["batch"] for m in metas)
    return [m for m in metas if m["batch"] == batch], batch


def cmd_grade(args):
    cases = {c["id"]: c for c in load_cases("all")}
    metas, batch = trial_metas(args.batch, args.reviewer)
    for m in metas:
        tdir = RUNS / m["batch"] / m["reviewer"] / m["case"] / f"trial-{m['trial']}"
        m["grade"] = grade_trial(tdir, cases[m["case"]]) if gradable(m["status"]) else None
        (tdir / "meta.json").write_text(json.dumps(m, indent=1, ensure_ascii=False))
    print(f"graded {len(metas)} trials of batch {batch}")


def cmd_report(args):
    metas, batch = trial_metas(args.batch, args.reviewer)
    if not metas:
        sys.exit(f"no trials for {args.reviewer}")
    rep = {**grading.aggregate(args.reviewer, metas), "batch": batch,
           "models": sorted({m.get("model") or "?" for m in metas}),
           "trials_detail": [{k: m.get(k) for k in ("case", "trial", "status", "seconds", "credits", "cost_usd",
                                                    "tokens", "model", "note")} for m in metas]}
    stem = RESULTS / f"{min(m['started'] for m in metas)[:10]}-{args.reviewer}"
    stem.parent.mkdir(parents=True, exist_ok=True)
    stem.with_suffix(".json").write_text(json.dumps(rep, indent=1, ensure_ascii=False))
    md = grading.render_markdown(rep) + f"\nBatch {batch}, models {', '.join(rep['models'])}.\n"
    stem.with_suffix(".md").write_text(md)
    print(md)


def parser():
    p = argparse.ArgumentParser(prog="run.py", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("help")
    sub.add_parser("how")
    r = sub.add_parser("run")
    r.add_argument("--case", required=True)
    r.add_argument("--reviewer", required=True)
    r.add_argument("--trials", type=int, default=1)
    r.add_argument("--batch")
    r.add_argument("--effort", help="Codex reasoning effort (default high)")
    r.add_argument("--model", help="override the adapter's model (Codex: default CREW_CX_MODEL)")
    r.add_argument("--codex-docker", action="store_true", help="Codex: workspace-write on the checkout + network")
    r.add_argument("--max-credits", type=float, help="Codex: kill a trial above this credit delta")
    r.add_argument("--timeout", type=int, default=3600)
    r.add_argument("--keep-checkout", action="store_true")
    r.add_argument("--repo", default=REPO, help="git repository the cases come from (or REVIEW_EVAL_REPO)")
    g = sub.add_parser("grade")
    g.add_argument("--batch")
    g.add_argument("--reviewer")
    rp = sub.add_parser("report")
    rp.add_argument("--reviewer", required=True)
    rp.add_argument("--batch")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.cmd in (None, "help", "how"):
        print(__doc__ + "\n" + HOW)
        return 0
    return {"run": cmd_run, "grade": cmd_grade, "report": cmd_report}[args.cmd](args) or 0


if __name__ == "__main__":
    sys.exit(main())
