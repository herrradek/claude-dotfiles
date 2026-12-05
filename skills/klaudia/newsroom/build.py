#!/usr/bin/env python3
"""Klaudia's Newsroom: one self-contained HTML page that says what waits for its owner.

Usage:
  build.py help                         this text (also: how, -h, --help)
  build.py build [options]              collect sources, write the page (bare call = help)
      --out FILE          target (default ${KLAUDIA_CACHE_DIR:-~/.cache/klaudia}/newsroom.html)
      --project NAME      collect.py project (default: $KLAUDIA_PROJECT, else example)
      --collect-json FILE reuse an existing `collect.py status` JSON (skips the run)
      --needs-file FILE   needs list (default ~/.config/klaudia/needs.json)
  build.py needs add "<text>" --level now|later [--ref URL|FILE]
  build.py needs done <id>
  build.py needs list

Every number on the page comes from a source: `collect.py status` (open MRs,
queue, main pipelines, metrics), needs.json, `crew.sh status` (crew lanes),
~/.cache/herdr-show/*.log (show.sh jobs, last line `[show] exit=N`), the hooks
log (WOULD BLOCK count per rule, last 7 days), the review eval results and the weekly
weekly metric snapshots (metrics/levelup.py; `build` creates the current ISO week's snapshot when it is missing;
optional targets parsed from a markdown table with L1, L2, L3 columns in $NEWSROOM_TARGETS_FILE).
A source that is absent or failed shows "brak danych" and is listed in
state.missing. Beacon: red if any open `now` need, amber if only `later`,
green if none. Data travels in a <script type="application/json"> block with
'<' escaped; the page builds its DOM with textContent only. Stdlib only.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

HOME = pathlib.Path(os.path.expanduser("~"))
CACHE = pathlib.Path(os.environ.get("KLAUDIA_CACHE_DIR") or HOME / ".cache" / "klaudia")
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "metrics"))
import levelup  # noqa: E402

COLLECT = HERE.parent / "collect.py"
CREW_SH = HERE.parent.parent / "herdr" / "scripts" / "crew.sh"
DEFAULTS = {
    "out": CACHE / "newsroom.html",
    "needs": HOME / ".config" / "klaudia" / "needs.json",
    "show_dir": HOME / ".cache" / "herdr-show",
    "hooks_log": CACHE / "hooks.log",
    "eval_dir": HERE.parent / "evals" / "review" / "results",
    "levelup_dir": CACHE / "levelup",
    "cases_dir": HERE.parent / "evals" / "review" / "cases",
    "targets_file": pathlib.Path(os.environ["NEWSROOM_TARGETS_FILE"]) if os.environ.get("NEWSROOM_TARGETS_FILE") else None,
}
# metric id (metrics/levelup.py) -> start of its row label in the targets table
TARGET_ROWS = {"rules_enforced": "Reguły egzekwowane", "review_recall": "Recall recenzenta",
             "review_pass3": "Recall recenzenta", "red_main_7d_all": "Czerwony main",
             "red_main_7d_user": "Czerwony main", "median_hours_merge": "Mediana do merge"}
LEVELS = ("now", "later")
HOOK_WINDOW_DAYS = 7
MAX_JOBS = 20
SUBPROCESS_TIMEOUT = 180
CREW_LINE = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*(.*)$")
EXIT_LINE = re.compile(r"\[show\] exit=(\d+)")


class NewsroomError(Exception):
    pass


# --- needs ------------------------------------------------------------------
def load_needs(path):
    path = pathlib.Path(path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise NewsroomError(f"{path}: nie da sie odczytac listy ({exc}); popraw plik recznie") from exc
    if not isinstance(data, list):
        raise NewsroomError(f"{path}: oczekiwana lista, jest {type(data).__name__}")
    return data


def _save_needs(path, items):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, path)


def needs_add(path, text, level, ref):
    if level not in LEVELS:
        raise NewsroomError(f"level musi byc jednym z: {', '.join(LEVELS)}")
    if not text.strip():
        raise NewsroomError("tekst nie moze byc pusty")
    items = load_needs(path)
    new = {"id": max([n.get("id", 0) for n in items], default=0) + 1, "text": text.strip(),
           "level": level, "ref": ref or "", "done": False,
           "added": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    _save_needs(path, [*items, new])
    return new


def needs_done(path, need_id):
    items = load_needs(path)
    if not any(n.get("id") == need_id for n in items):
        raise NewsroomError(f"brak pozycji o id {need_id}")
    _save_needs(path, [{**n, "done": True} if n.get("id") == need_id else n for n in items])


def beacon(needs):
    open_levels = {n.get("level") for n in needs if not n.get("done")}
    return "red" if "now" in open_levels else "amber" if "later" in open_levels else "green"


# --- source readers ---------------------------------------------------------
def parse_crew(text):
    lanes = []
    for line in text.splitlines():
        m = CREW_LINE.match(line)
        if not m or "│" in line or m.group(2) == "-":
            continue
        lanes.append({"name": m.group(2), "state": m.group(3), "kind": m.group(4),
                      "ctx": m.group(5), "title": m.group(6).strip()})
    return lanes


def _age(path, now):
    try:
        return max(0, int(now.timestamp() - pathlib.Path(path).stat().st_mtime))
    except OSError:
        return None


def read_jobs(show_dir, now):
    show_dir = pathlib.Path(show_dir)
    if not show_dir.is_dir():
        return None
    jobs = []
    for f in sorted(show_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_JOBS]:
        lines = [x for x in f.read_text(errors="replace").splitlines() if x.strip()]
        last = lines[-1] if lines else ""
        m = EXIT_LINE.search(last)
        state = "w toku" if not m else "ok" if m.group(1) == "0" else f"exit={m.group(1)}"
        jobs.append({"name": f.stem, "state": state, "age_s": _age(f, now), "last": last[:160]})
    return jobs


def read_hooks(log, now):
    log = pathlib.Path(log)
    if not log.is_file():
        return None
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
    return dict(sorted(counts.items()))


def read_eval(eval_dir, cases_dir=None):
    """Latest report per reviewer; recall / pass^k only from a complete batch (see levelup.batch_coverage)."""
    eval_dir = pathlib.Path(eval_dir)
    if not eval_dir.is_dir():
        return None
    case_ids = {p.stem for p in pathlib.Path(cases_dir or DEFAULTS["cases_dir"]).glob("*.json")}
    latest = {}
    for f in sorted(eval_dir.glob("*.json")):  # date-prefixed names: last wins
        try:
            d = json.loads(f.read_text())
            latest[d["reviewer"]] = d
        except (ValueError, KeyError, TypeError):
            continue
    out = []
    for who, d in sorted(latest.items()):
        o = d.get("overall") or {}
        cov = levelup.batch_coverage(eval_dir, d, case_ids)
        full = cov["complete"]
        out.append({"reviewer": who, "batch": d.get("batch"),
                    "recall": o.get("recall") if full else None, "pass_k": o.get("pass_k") if full else None,
                    "trials": o.get("trials"), "n": cov["n"], "done": cov["done"], "complete": full})
    return out


def read_targets(targets_file):
    """Targets L1/L2/L3 per metric id, parsed from a markdown metric table (header has L1, L2, L3)."""
    try:
        lines = pathlib.Path(targets_file).read_text().splitlines()
    except (OSError, TypeError):
        return None
    rows, cols = {}, None
    for line in lines:
        if not line.startswith("|"):
            cols = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cols is None:
            cols = {n: cells.index(n) for n in ("L1", "L2", "L3")} if {"L1", "L2", "L3"} <= set(cells) else False
        elif cols and len(cells) > max(cols.values()) and not set("".join(cells)) <= set("-: "):
            rows[cells[0]] = {n: cells[i] for n, i in cols.items()}
    out = {}
    for mid, prefix in TARGET_ROWS.items():
        hit = next((t for label, t in rows.items() if label.startswith(prefix)), None)
        if hit:
            out[mid] = hit
    return out or None


def _load_snapshots(levelup_dir, keep=2):
    snaps = []
    for f in sorted(pathlib.Path(levelup_dir).glob("*.json"), reverse=True):
        try:
            d = json.loads(f.read_text())
            if isinstance(d.get("metrics"), list) and d.get("week"):
                snaps.append(d)
        except (ValueError, OSError, AttributeError):
            continue
        if len(snaps) == keep:
            break
    return snaps


def _arrow(this, prev, better):
    a, b = this.get("value"), (prev or {}).get("value")
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return None, None
    arrow = "↑" if a > b else "↓" if a < b else "→"
    if better is None:
        return arrow, None
    if a == b:
        return arrow, "same"
    return arrow, "better" if (a > b) == (better == "higher") else "worse"


def read_levelup(levelup_dir, targets_file):
    if levelup_dir is None or not pathlib.Path(levelup_dir).is_dir():
        return None
    snaps = _load_snapshots(levelup_dir)
    if not snaps:
        return None
    targets = read_targets(targets_file) if targets_file else None
    prev_by_id = {m.get("id"): m for m in snaps[1]["metrics"]} if len(snaps) > 1 else {}
    rows = []
    for m in snaps[0]["metrics"]:
        prev = prev_by_id.get(m.get("id"))
        arrow, trend = _arrow(m, prev, m.get("better"))
        rows.append({"id": m.get("id"), "label": m.get("label"), "better": m.get("better"), "this": m,
                     "prev": prev, "arrow": arrow, "trend": trend,
                     "targets": (targets or {}).get(m.get("id"))})
    return {"weeks": [s["week"] for s in snaps], "rows": rows}


def _mrs(collect):
    if not collect:
        return None
    mrs = collect.get("open_mrs")
    if mrs is None:
        return None
    return [{"iid": m.get("iid"), "title": m.get("title"), "author": m.get("author"),
             "reviewers": m.get("reviewers") or [], "pipeline": m.get("pipeline"),
             "age_days": m.get("age_days"), "merge_status": m.get("merge_status"),
             "draft": m.get("draft")} for m in sorted(mrs, key=lambda m: -(m.get("iid") or 0))]


def _metrics(collect):
    if not collect:
        return None
    d = collect.get("derived") or {}
    pipes = collect.get("pipelines")
    by_status = {}
    for p in pipes or []:
        by_status[p.get("status")] = by_status.get(p.get("status"), 0) + 1
    issues = collect.get("issues") or {}
    return {"open_mrs": len(collect["open_mrs"]) if "open_mrs" in collect else None,
            "merged": len(collect["merged"]) if "merged" in collect else None,
            "window_days": collect.get("window_days"),
            "merges_7d": (collect.get("git") or {}).get("merges_7d"),
            "red_main": d.get("red_main_pipelines"),
            "main_pipelines": by_status if pipes is not None else None,
            "queue": d.get("reviewer_queue"),
            "issues_open": issues.get("open"),
            "conflict_or_red": len(d["open_mrs_conflict_or_red"]) if "open_mrs_conflict_or_red" in d else None}


# --- gather / render ----------------------------------------------------------
def gather(now, collect, needs, crew, show_dir, hooks_log, eval_dir, ages=None, levelup_dir=None, targets_file=None,
           levelup_created=False):
    ages = ages or {}
    lanes = parse_crew(crew) if crew is not None else None
    state = {"snapshot": now.isoformat(timespec="seconds"),
             "beacon": beacon(needs),
             "needs": [n for n in needs if not n.get("done")],
             "mrs": _mrs(collect), "metrics": _metrics(collect), "crew": lanes,
             "jobs": read_jobs(show_dir, now), "hooks": read_hooks(hooks_log, now),
             "eval": read_eval(eval_dir), "levelup": read_levelup(levelup_dir, targets_file),
             "levelup_created": bool(levelup_created),
             "sources": {"collect": {"age_s": ages.get("collect") if collect else None},
                         "needs": {"age_s": ages.get("needs")},
                         "crew": {"age_s": ages.get("crew") if crew is not None else None},
                         "jobs": {"age_s": _age(show_dir, now)},
                         "hooks": {"age_s": _age(hooks_log, now)},
                         "eval": {"age_s": _age(eval_dir, now)},
                         "levelup": {"age_s": _age(levelup_dir, now) if levelup_dir else None}}}
    state["missing"] = sorted(k for k in ("mrs", "metrics", "crew", "jobs", "hooks", "eval", "levelup")
                              if state[k] is None)
    return state


def embed(state):
    raw = json.dumps(state, ensure_ascii=True, separators=(",", ":"))
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render(state, now):
    return PAGE.replace("__STATE__", embed(state))


# --- running the external sources ----------------------------------------------
def run_collect(project, tmpdir):
    out = pathlib.Path(tmpdir) / "collect.json"
    proc = subprocess.run([sys.executable, str(COLLECT), "status", project, "--out", str(out),
                           "--no-snapshot"], capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT)
    if proc.returncode != 0 or not out.exists():
        return None, f"collect.py exit {proc.returncode}: {(proc.stderr or proc.stdout).strip()[-200:]}"
    data = json.loads(out.read_text())
    return (data, None) if data.get("fresh") else (None, "dane nieswieze (collect.py: fresh=false)")


def levelup_week(now):
    return levelup.week_id(now)


def run_snapshot(out_dir):
    """Run `levelup.py snapshot` into out_dir; None on success, else the error text."""
    try:
        proc = subprocess.run([sys.executable, str(HERE.parent / "metrics" / "levelup.py"), "snapshot",
                               "--out-dir", str(out_dir)], capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    return None if proc.returncode == 0 else f"levelup.py exit {proc.returncode}: {proc.stderr.strip()[-200:]}"


def ensure_week_snapshot(levelup_dir, now):
    """Create the current ISO week's snapshot when missing. Returns (created, error)."""
    if (pathlib.Path(levelup_dir) / f"{levelup_week(now)}.json").exists():
        return False, None
    err = run_snapshot(levelup_dir)
    return err is None, err


def run_crew():
    proc = subprocess.run(["zsh", str(CREW_SH), "status"], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        return None, f"crew.sh exit {proc.returncode}: {proc.stderr.strip()[-200:]}"
    return proc.stdout, None


def build_page(args):
    now = dt.datetime.now(dt.timezone.utc).astimezone()
    needs = load_needs(args.needs_file)
    failures = []
    if args.collect_json:
        collect, err = json.loads(pathlib.Path(args.collect_json).read_text()), None
        collect_age = _age(args.collect_json, now)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                collect, err = run_collect(args.project, tmp)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                collect, err = None, str(exc)
        collect_age = 0
    if err:
        failures.append(f"collect: {err}")
    try:
        crew, err = run_crew()
    except (OSError, subprocess.SubprocessError) as exc:
        crew, err = None, str(exc)
    if err:
        failures.append(f"crew: {err}")
    created, err = ensure_week_snapshot(DEFAULTS["levelup_dir"], now)
    if err:
        failures.append(f"levelup snapshot: {err}")
    state = gather(now, collect, needs, crew, DEFAULTS["show_dir"], DEFAULTS["hooks_log"],
                   DEFAULTS["eval_dir"], levelup_dir=DEFAULTS["levelup_dir"], targets_file=DEFAULTS["targets_file"],
                   levelup_created=created,
                   ages={"collect": collect_age, "crew": 0,
                                               "needs": _age(args.needs_file, now)})
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(state, now))
    print(f"zapisano: {out} ({out.stat().st_size} B), beacon: {state['beacon']}")
    for f in failures:
        print(f"zrodlo niedostepne: {f}", file=sys.stderr)
    if state["missing"]:
        print("brak danych: " + ", ".join(state["missing"]))
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("help", "how", "-h", "--help"):
        print(__doc__)
        return 0
    p = argparse.ArgumentParser(prog="build.py", add_help=False)
    p.add_argument("--needs-file", default=str(DEFAULTS["needs"]))
    p.add_argument("--out", default=str(DEFAULTS["out"]))
    p.add_argument("--project", default=os.environ.get("KLAUDIA_PROJECT", "example"))
    p.add_argument("--collect-json")
    p.add_argument("cmd", nargs="?", default="build", choices=["build", "needs"])
    p.add_argument("rest", nargs="*")
    p.add_argument("--level", default="later")
    p.add_argument("--ref", default="")
    try:
        args = p.parse_args(argv)
        if args.cmd == "build":
            return build_page(args)
        return _needs_cmd(args)
    except NewsroomError as exc:
        print(f"blad: {exc}", file=sys.stderr)
        return 1
    except SystemExit:
        print(__doc__, file=sys.stderr)
        return 2


def _needs_cmd(args):
    sub = args.rest[0] if args.rest else ""
    if sub == "add" and len(args.rest) == 2:
        n = needs_add(args.needs_file, args.rest[1], args.level, args.ref)
        print(f"dodano #{n['id']} ({n['level']}): {n['text']}")
    elif sub == "done" and len(args.rest) == 2 and args.rest[1].isdigit():
        needs_done(args.needs_file, int(args.rest[1]))
        print(f"zamknieto #{args.rest[1]}")
    elif sub == "list" and len(args.rest) == 1:
        for n in load_needs(args.needs_file):
            print(f"#{n['id']} [{n['level']}] {'x' if n.get('done') else ' '} {n['text']} {n.get('ref', '')}")
    else:
        raise NewsroomError('uzycie: needs add "<tekst>" --level now|later --ref X | needs done <id> | needs list')
    return 0


PAGE = (HERE / "template.html").read_text() if (HERE / "template.html").exists() else ""

if __name__ == "__main__":
    sys.exit(main())
