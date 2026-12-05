#!/usr/bin/env python3
"""Weekly snapshot of process metrics: rules enforced mechanically, review-eval recall, red main, hook warnings.

Usage:
  levelup.py help                this text (also: how, -h, --help)
  levelup.py snapshot [options]  measure everything, write <out-dir>/<YYYY-Www>.json
      --project NAME     collect.py project config (default: $KLAUDIA_PROJECT, else example)
      --out-dir DIR      snapshot directory (default ${KLAUDIA_CACHE_DIR:-~/.cache/klaudia}/levelup)
      --no-gitlab        skip the GitLab metrics (they become "brak danych")
  (a bare call is help; a rerun in the same ISO week overwrites that week's file)

Every value carries its source and a timestamp. A value that cannot be measured is
null with display "brak danych" and a reason; nothing is typed by hand.

Metrics and sources:
  rules_enforced        rules/registry.yaml (else registry.example.yaml): enforcement hook|config|check vs prose
  review_recall/pass3   evals/review/results: latest file per reviewer, headline = best reviewer, counted
                        only from a COMPLETE batch (every case in evals/review/cases, trials 1..k all
                        ok/graded, from runs/<batch>/<reviewer>/*/trial-*/meta.json); otherwise
                        "brak danych (niepełna partia: X/Y prób)"; n = cases x trials shown per reviewer
  red_main_7d_*         GitLab: merge commits on main, last 7 d; first pipeline per merge commit;
                        a failed pipeline whose failed jobs ALL have an infra failure_reason
                        (job_execution_timeout, runner_system_failure, stuck_or_timeout_failure,
                        scheduler_failure, api_failure) is not red but stays in the total;
                        merges without a finished pipeline are left out; author = MR author
  median_hours_merge    GitLab: MRs of the configured user merged in the last 14 d, merged_at - created_at
  hook_would_block_7d   <cache>/hooks.log: WOULD BLOCK (mode warn, would deny) per rule
The configured user is `levelup_user` in the project config (or $LEVELUP_USER); without it the
per-user metrics are "brak danych". GitLab host and project come from the project config.
  instruction_words     words in klaudia SKILL.md + herdr SKILL.md
  learnings_lines       lines in LEARNINGS.md
Stdlib only.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import statistics
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import gl  # noqa: E402

HOME = pathlib.Path(os.path.expanduser("~"))


def cache_dir(home=HOME):
    return pathlib.Path(os.environ.get("KLAUDIA_CACHE_DIR") or pathlib.Path(home) / ".cache" / "klaudia")


def my_user(cfg):
    """The GitLab user the per-user metrics are about: project config `levelup_user`, else $LEVELUP_USER."""
    return (cfg or {}).get("levelup_user") or os.environ.get("LEVELUP_USER") or None
NA = "brak danych"
MECHANICAL = {"hook", "config", "check"}
INFRA_REASONS = {"job_execution_timeout", "runner_system_failure", "stuck_or_timeout_failure",
                 "scheduler_failure", "api_failure"}
RED_WINDOW_DAYS = 7
MERGE_WINDOW_DAYS = 14
HOOK_WINDOW_DAYS = 7
FINISHED = {"success", "failed"}


# --- metric records -------------------------------------------------------------
def _stamp(now):
    return now.isoformat(timespec="seconds")


def ok(mid, label, better, value, display, source, now, detail=None):
    return {"id": mid, "label": label, "better": better, "value": value, "display": display,
            "source": str(source), "at": _stamp(now), "reason": None, "detail": detail or {}}


def na(mid, label, better, source, now, reason):
    return {"id": mid, "label": label, "better": better, "value": None, "display": NA,
            "source": str(source), "at": _stamp(now), "reason": reason, "detail": {}}


LABELS = {
    "rules_enforced": ("Reguły egzekwowane mechanicznie", "higher"),
    "review_recall": ("Recall recenzenta (najlepszy)", "higher"),
    "review_pass3": ("pass^k recenzenta (najlepszy)", "higher"),
    "red_main_7d_all": ("Czerwony main po merge, wszyscy (7 d)", "lower"),
    "red_main_7d_user": ("Czerwony main po merge, użytkownik (7 d)", "lower"),
    "median_hours_merge": ("Mediana do merge, MR użytkownika (14 d)", "lower"),
    "hook_would_block_7d": ("Hooki WOULD BLOCK (7 d)", None),
    "instruction_words": ("Instrukcje: słowa SKILL.md klaudia + herdr", "lower"),
    "learnings_lines": ("LEARNINGS.md: linie", "lower"),
}


def _na(mid, source, now, reason):
    label, better = LABELS[mid]
    return na(mid, label, better, source, now, reason)


def _ok(mid, value, display, source, now, detail=None):
    label, better = LABELS[mid]
    return ok(mid, label, better, value, display, source, now, detail)


def _pct(x):
    return f"{round(x * 100)}%"


# --- file based metrics -----------------------------------------------------------
def rules_enforced(registry, now):
    mid = "rules_enforced"
    try:
        text = pathlib.Path(registry).read_text()
        rules = json.loads(re.sub(r"^\s*#.*$", "", text, flags=re.M))["rules"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return _na(mid, registry, now, f"rejestr nieczytelny: {exc}")
    if not rules:
        return _na(mid, registry, now, "rejestr bez reguł")
    done = sum(1 for r in rules if r.get("enforcement") in MECHANICAL)
    return _ok(mid, done / len(rules), f"{_pct(done / len(rules))} ({done}/{len(rules)})", registry, now,
               {"enforced": done, "total": len(rules)})


COMPLETE_STATUSES = {"ok", "graded"}


def _batch_trials(eval_dir, d):
    """(case, trial, status) of a reviewer's batch: meta.json files, else the result file's trials_detail."""
    runs = eval_dir / "runs" / str(d.get("batch")) / str(d.get("reviewer"))
    metas = []
    for p in sorted(runs.glob("*/trial-*/meta.json")):
        try:
            metas.append(json.loads(p.read_text()))
        except (ValueError, OSError):
            continue
    if not metas:
        metas = [t for t in d.get("trials_detail") or [] if isinstance(t, dict)]
    return [(m.get("case"), m.get("trial"), m.get("status")) for m in metas]


def batch_coverage(eval_dir, d, case_ids):
    """Is the batch complete: every case has trials 1..k, all ok/graded (k = highest trial number planned)?"""
    trials = _batch_trials(eval_dir, d)
    k = max([t for _, t, _ in trials if isinstance(t, int)] or [1])
    good = {(c, t) for c, t, st in trials if st in COMPLETE_STATUSES and c in case_ids}
    done = sum(1 for c in case_ids for t in range(1, k + 1) if (c, t) in good)
    total = len(case_ids) * k
    return {"cases": len(case_ids), "trials": k, "n": total, "done": done,
            "complete": bool(case_ids) and done == total}


def review_eval(eval_dir, now, cases_dir=None):
    eval_dir = pathlib.Path(eval_dir)
    if not eval_dir.is_dir():
        return tuple(_na(m, eval_dir, now, "brak katalogu z wynikami eval") for m in ("review_recall", "review_pass3"))
    case_ids = {p.stem for p in pathlib.Path(cases_dir or ROOT / "evals" / "review" / "cases").glob("*.json")}
    latest = {}
    for f in sorted(eval_dir.glob("*.json")):  # date-prefixed names: last wins
        try:
            d = json.loads(f.read_text())
            latest[d["reviewer"]] = (f.name, d)
        except (ValueError, KeyError, TypeError, OSError):
            continue
    rows = {}
    for who, (name, d) in latest.items():
        o = d.get("overall") or {}
        rows[who] = {"recall": o.get("recall"), "pass_k": o.get("pass_k"), "graded": o.get("graded"),
                     "file": name, "cov": batch_coverage(eval_dir, d, case_ids)}
    incomplete = {w: f"niepełna partia: {r['cov']['done']}/{r['cov']['n']} prób"
                  for w, r in sorted(rows.items()) if not r["cov"]["complete"]}
    results = []
    for mid, key in (("review_recall", "recall"), ("review_pass3", "pass_k")):
        graded = {w: r for w, r in rows.items()
                  if r["cov"]["complete"] and r[key] is not None and r.get("graded")}
        if not graded:
            why = "; ".join(f"{w}: {t}" for w, t in incomplete.items()) or "żaden recenzent nie ma ocenionej próby (graded=0)"
            results.append(_na(mid, eval_dir, now, why))
            continue
        best = max(graded, key=lambda w: graded[w][key])
        c = graded[best]["cov"]
        shown = f"{_pct(graded[best][key])} ({best}, n={c['n']} ({c['cases']} przyp. x {c['trials']} prób))"
        shown += "".join(f"; {w}: brak danych ({t})" for w, t in incomplete.items())
        results.append(_ok(mid, graded[best][key], shown, eval_dir, now,
                           {"best": best, "per_reviewer": {w: x[key] for w, x in sorted(graded.items())},
                            "n": {w: {k: x["cov"][k] for k in ("cases", "trials", "n")} for w, x in sorted(graded.items())},
                            "incomplete": incomplete,
                            "files": {w: x["file"] for w, x in sorted(rows.items())}}))
    return tuple(results)


def hook_would_block(log, now):
    mid = "hook_would_block_7d"
    log = pathlib.Path(log)
    if not log.is_file():
        return _na(mid, log, now, "brak pliku hooks.log")
    cutoff = now - dt.timedelta(days=HOOK_WINDOW_DAYS)
    counts = {}
    for line in log.read_text(errors="replace").splitlines():
        try:
            e = json.loads(line)
            ts = dt.datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%S%z")
        except (ValueError, KeyError, TypeError):
            continue
        if ts < cutoff or e.get("mode") != "warn" or "deny" not in (e.get("would") or []):
            continue
        for rule in e.get("rules") or []:
            counts[rule] = counts.get(rule, 0) + 1
    total = sum(counts.values())
    return _ok(mid, total, str(total), log, now, {"per_rule": dict(sorted(counts.items()))})


def instruction_size(klaudia_skill, herdr_skill, learnings, now):
    words = lines = None
    try:
        k = len(pathlib.Path(klaudia_skill).read_text().split())
    except OSError as exc:
        words = _na("instruction_words", klaudia_skill, now, f"klaudia SKILL.md: {exc}")
    try:
        h = len(pathlib.Path(herdr_skill).read_text().split())
    except OSError as exc:
        words = words or _na("instruction_words", herdr_skill, now, f"herdr SKILL.md: {exc}")
    if words is None:
        words = _ok("instruction_words", k + h, str(k + h), f"{klaudia_skill} + {herdr_skill}", now,
                    {"klaudia": k, "herdr": h})
    try:
        n = len(pathlib.Path(learnings).read_text().splitlines())
        lines = _ok("learnings_lines", n, str(n), learnings, now)
    except OSError as exc:
        lines = _na("learnings_lines", learnings, now, f"LEARNINGS.md: {exc}")
    return words, lines


# --- GitLab metrics ----------------------------------------------------------------
def _since(now, days):
    return urllib.parse.quote((now - dt.timedelta(days=days)).isoformat(timespec="seconds"), safe="")


def _ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def _paged(api, path, max_pages=10):
    items = []
    for page in range(1, max_pages + 1):
        batch = api(f"{path}&per_page=100&page={page}")
        items.extend(batch)
        if len(batch) < 100:
            return items
    raise gl.NotFresh(f"więcej niż {max_pages * 100} wyników dla {path.split('?')[0]}: okno za duże")


def _pipeline_red(api, base, pipeline):
    """True/False for a finished pipeline, None for infra-only failure."""
    if pipeline["status"] == "success":
        return False
    jobs = api(f"{base}/pipelines/{pipeline['id']}/jobs?scope[]=failed&per_page=100")
    reasons = {j.get("failure_reason") for j in jobs}
    return None if jobs and reasons <= INFRA_REASONS else True


def _tally(rows, who=None):
    pick = [r for r in rows if who is None or r["author"] == who]
    red = sum(1 for r in pick if r["red"] is True)
    infra = sum(1 for r in pick if r["red"] is None)
    return red, len(pick), infra


def red_main(api, cfg, now):
    ids = ("red_main_7d_all", "red_main_7d_user")
    user = my_user(cfg)
    base = gl.proj(cfg)
    source = f"GitLab {cfg['gitlab_host']} {cfg['gitlab_project']}"
    try:
        commits = _paged(api, f"{base}/repository/commits?ref_name=main&since={_since(now, RED_WINDOW_DAYS)}")
        cutoff = now - dt.timedelta(days=RED_WINDOW_DAYS)
        rows = []
        skipped = 0
        for c in commits:
            if len(c.get("parent_ids") or []) < 2 or _ts(c["committed_date"]) < cutoff:
                continue
            pipes = [p for p in api(f"{base}/pipelines?sha={c['id']}&per_page=100")]
            if not pipes:
                skipped += 1
                continue
            first = min(pipes, key=lambda p: p["id"])
            if first["status"] not in FINISHED:
                skipped += 1
                continue
            mrs = api(f"{base}/repository/commits/{c['id']}/merge_requests")
            author = (mrs[0].get("author") or {}).get("username") if mrs else None
            rows.append({"sha": c["id"][:8], "author": author, "red": _pipeline_red(api, base, first)})
    except gl.NotFresh as exc:
        return tuple(_na(i, source, now, str(exc)) for i in ids)
    out = []
    for mid, who in zip(ids, (None, user)):
        if mid.endswith("_user") and not user:
            out.append(_na(mid, source, now, "brak levelup_user w konfiguracji projektu i zmiennej LEVELUP_USER"))
            continue
        red, total, infra = _tally(rows, who)
        out.append(_ok(mid, red, f"{red}/{total}", source, now,
                       {"red": red, "total": total, "infra_excluded": infra, "no_finished_pipeline": skipped,
                        "red_shas": [r["sha"] for r in rows if r["red"] is True and who in (None, r["author"])]}))
    return tuple(out)


def median_hours_to_merge(api, cfg, now):
    mid = "median_hours_merge"
    source = f"GitLab {cfg['gitlab_host']} {cfg['gitlab_project']}"
    user = my_user(cfg)
    if not user:
        return _na(mid, source, now, "brak levelup_user w konfiguracji projektu i zmiennej LEVELUP_USER")
    try:
        mrs = api(f"{gl.proj(cfg)}/merge_requests?state=merged&author_username={user}"
                  f"&updated_after={_since(now, MERGE_WINDOW_DAYS)}&per_page=100")
    except gl.NotFresh as exc:
        return _na(mid, source, now, str(exc))
    cutoff = now - dt.timedelta(days=MERGE_WINDOW_DAYS)
    hours = [(_ts(m["merged_at"]) - _ts(m["created_at"])).total_seconds() / 3600
             for m in mrs if m.get("merged_at") and _ts(m["merged_at"]) >= cutoff]
    if not hours:
        return _na(mid, source, now, f"0 MR użytkownika {user} scalonych w ostatnich {MERGE_WINDOW_DAYS} dniach")
    med = round(statistics.median(hours), 1)
    shown = f"{med:g} h"
    return _ok(mid, med, shown, source, now, {"n": len(hours)})


# --- orchestration -----------------------------------------------------------------
def default_paths(home=HOME):
    home = pathlib.Path(home)
    registry = ROOT / "rules" / "registry.yaml"
    if not registry.exists():
        registry = ROOT / "rules" / "registry.example.yaml"
    return {"registry": registry,
            "eval_dir": ROOT / "evals" / "review" / "results",
            "hooks_log": cache_dir(home) / "hooks.log",
            "klaudia_skill": ROOT / "SKILL.md",
            "herdr_skill": ROOT.parent / "herdr" / "SKILL.md",
            "learnings": ROOT / "LEARNINGS.md",
            "out_dir": cache_dir(home) / "levelup"}


def _guard(mids, source, now, fn):
    try:
        res = fn()
    except Exception as exc:  # one broken metric must not sink the snapshot
        return [_na(m, source, now, f"{type(exc).__name__}: {exc}") for m in mids]
    return list(res) if isinstance(res, tuple) else [res]


def collect_all(now, paths, api, cfg):
    out = []
    out += _guard(["rules_enforced"], paths["registry"], now, lambda: rules_enforced(paths["registry"], now))
    out += _guard(["review_recall", "review_pass3"], paths["eval_dir"], now,
                  lambda: review_eval(paths["eval_dir"], now))
    if api is None:
        why = "GitLab pominięty (--no-gitlab)"
        out += [_na(m, "GitLab", now, why) for m in ("red_main_7d_all", "red_main_7d_user", "median_hours_merge")]
    else:
        out += _guard(["red_main_7d_all", "red_main_7d_user"], "GitLab", now, lambda: red_main(api, cfg, now))
        out += _guard(["median_hours_merge"], "GitLab", now, lambda: median_hours_to_merge(api, cfg, now))
    out += _guard(["hook_would_block_7d"], paths["hooks_log"], now, lambda: hook_would_block(paths["hooks_log"], now))
    out += _guard(["instruction_words", "learnings_lines"], paths["klaudia_skill"], now,
                  lambda: instruction_size(paths["klaudia_skill"], paths["herdr_skill"], paths["learnings"], now))
    return out


def week_id(now):
    y, w, _ = now.isocalendar()
    return f"{y}-W{w:02d}"


def write_snapshot(out_dir, now, metrics):
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{week_id(now)}.json"
    doc = {"week": week_id(now), "generated": _stamp(now), "metrics": metrics}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, path)
    return path


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("help", "how", "-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] != "snapshot":
        print(f"nieznane polecenie: {argv[0]}\n{__doc__}", file=sys.stderr)
        return 2
    opts = {"--project": os.environ.get("KLAUDIA_PROJECT", "example"), "--out-dir": None}
    no_gitlab = "--no-gitlab" in argv
    rest = [a for a in argv[1:] if a != "--no-gitlab"]
    while rest:
        if rest[0] not in opts or len(rest) < 2:
            print(__doc__, file=sys.stderr)
            return 2
        opts[rest[0]] = rest[1]
        rest = rest[2:]
    now = dt.datetime.now(dt.timezone.utc).astimezone()
    paths = default_paths()
    cfg = gl.load_config(opts["--project"])
    api = None if no_gitlab else (lambda p: gl.api(cfg, p))
    metrics = collect_all(now, paths, api, cfg)
    path = write_snapshot(opts["--out-dir"] or paths["out_dir"], now, metrics)
    print(f"zapisano: {path}")
    for m in metrics:
        print(f"{m['id']:22} {m['display']}" + (f"  ({m['reason']})" if m["reason"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
