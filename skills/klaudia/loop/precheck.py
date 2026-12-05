#!/usr/bin/env python3
"""No-LLM precheck for Klaudia's autonomous loop: decides whether the Opus tick is worth starting.

Usage:
  precheck.py help                 this text (also: how, -h, --help; bare call = help)
  precheck.py check                one JSON line on stdout, exit code is the verdict:
                                     exit 0   wake Klaudia (at least one work signal)
                                     exit 10  nothing to do (sleep, spend 0 tokens)
                                     exit 20  stopped (STOP file or a cap); end the loop
  precheck.py record [--progress|--no-progress]
                                   call once at the end of every tick: counts the tick, tracks
                                   consecutive no-progress ticks, marks the signals seen by the
                                   last `check` as consumed. Default --progress.
  precheck.py reset                forget loop state (ticks, no-progress, start time); do it on activation
  Options for all: --config-dir DIR (default ~/.config/klaudia), --cache-dir DIR (default ~/.cache/klaudia)

Checks in order: STOP file, caps, then work signals.
  STOP file    <config>/loop.STOP present -> exit 20. Pause = touch it, resume = rm it.
  Caps         from <config>/loop.env (KEY=VALUE lines, # comments), all optional; the values below are example defaults:
                 MAX_TICKS_PER_DAY=24  MAX_ACTIVE_HOURS=12 (since the first recorded tick)
                 MAX_NO_PROGRESS=3     CODEX_USAGE_USED=<n> + CODEX_USAGE_CEILING=<n> (units of your choice; you update USED)
                 CLAUDE_USAGE_NOTE=<text> (echoed, no check: Claude usage is not readable offline)
               Path overrides: STOP_FILE, CREW_SH, SHOW_DIR, NEEDS_FILE, BACKLOG_FILE, SKILL_DIRS (colon list).
  Signals      crew agents in state done/blocked (crew.sh status); ~/.cache/herdr-show logs with a new
               `[show] exit=`; Newsroom needs changed since the last tick; open units (`- [ ]` lines) in
               BACKLOG_FILE (default <config>/loop-backlog.md); skill files newer than the last tick.
No network. crew.sh status talks to the local herdr only; a failure is a warning, not a wake-up.
State: <cache>/loop-state.json, <cache>/loop-snapshot.json. Stdlib only.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

HOME = pathlib.Path.home()
DEFAULTS = {
    "MAX_TICKS_PER_DAY": 24,
    "MAX_ACTIVE_HOURS": 12,
    "MAX_NO_PROGRESS": 3,
}
INT_KEYS = ("MAX_TICKS_PER_DAY", "MAX_ACTIVE_HOURS", "MAX_NO_PROGRESS", "CODEX_USAGE_USED", "CODEX_USAGE_CEILING")
CREW_LINE = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*(.*)$")
EXIT_LINE = re.compile(r"\[show\] exit=(\d+)")
OPEN_UNIT = re.compile(r"^\s*[-*]\s+\[ \]\s")
WAKE_STATES = ("done", "blocked")
SKILL_EXT = (".md", ".py", ".yaml", ".yml", ".sh", ".json")
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "archive"}
CREW_TIMEOUT = 5
EXIT_WAKE, EXIT_IDLE, EXIT_STOPPED = 0, 10, 20


class ConfigError(Exception):
    pass


def load_env(cfg_dir, overrides=None):
    vals = dict(DEFAULTS)
    path = pathlib.Path(cfg_dir) / "loop.env"
    if path.is_file():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip("'\"")
    vals.update(overrides or {})
    for k in INT_KEYS:
        if k in vals:
            try:
                vals[k] = int(vals[k])
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"{k}={vals[k]!r} is not an integer (fix {path})") from exc
    return vals


def _paths(cfg_dir, vals):
    cfg = pathlib.Path(cfg_dir)
    return {
        "stop": pathlib.Path(vals.get("STOP_FILE") or cfg / "loop.STOP"),
        "crew": pathlib.Path(vals.get("CREW_SH") or HOME / ".claude" / "skills" / "herdr" / "scripts" / "crew.sh"),
        "show": pathlib.Path(vals.get("SHOW_DIR") or HOME / ".cache" / "herdr-show"),
        "needs": pathlib.Path(vals.get("NEEDS_FILE") or cfg / "needs.json"),
        "backlog": pathlib.Path(vals.get("BACKLOG_FILE") or cfg / "loop-backlog.md"),
        "skills": [pathlib.Path(p) for p in str(vals.get("SKILL_DIRS") or
                   f"{HOME}/.claude/skills/klaudia:{HOME}/.claude/skills/herdr").split(":") if p],
    }


def _iso(ts):
    return ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(text):
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def load_state(cache_dir):
    f = pathlib.Path(cache_dir) / "loop-state.json"
    if not f.is_file():
        return {}
    try:
        return json.loads(f.read_text())
    except ValueError:
        return {}


def _write_json(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    os.replace(tmp, path)


def _day(now):
    return now.astimezone().strftime("%Y-%m-%d")


def ticks_today(state, now):
    return state.get("ticks_today", 0) if state.get("day") == _day(now) else 0


# --- signals -----------------------------------------------------------------
def crew_signal(crew_sh):
    try:
        proc = subprocess.run([str(crew_sh), "status"],
                              capture_output=True, text=True, timeout=CREW_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"crew.sh status failed: {exc}"
    if proc.returncode != 0:
        return None, f"crew.sh status exit {proc.returncode}: {proc.stderr.strip()[-120:]}"
    hits = []
    for line in proc.stdout.splitlines():
        m = CREW_LINE.match(line)
        if m and m.group(2) != "-" and "│" not in line and m.group(3) in WAKE_STATES:
            hits.append(f"{m.group(2)}={m.group(3)}")
    return hits, None


def show_exits(show_dir):
    """{log name: {mtime, exit}} for logs whose last line carries `[show] exit=N`."""
    out = {}
    if not show_dir.is_dir():
        return out
    for f in show_dir.glob("*.log"):
        try:
            lines = [x for x in f.read_text(errors="replace").splitlines() if x.strip()]
            m = EXIT_LINE.search(lines[-1]) if lines else None
            if m:
                out[f.stem] = {"mtime": int(f.stat().st_mtime), "exit": int(m.group(1))}
        except OSError:
            continue
    return out


def needs_hash(needs_file):
    if not needs_file.is_file():
        return ""
    try:
        items = json.loads(needs_file.read_text())
    except ValueError:
        return "unreadable"
    key = sorted((str(n.get("id")), bool(n.get("done")), n.get("level")) for n in items if isinstance(n, dict))
    return hashlib.sha1(json.dumps(key).encode()).hexdigest()[:12]


def open_units(backlog):
    if not backlog.is_file():
        return 0
    return sum(1 for line in backlog.read_text(errors="replace").splitlines() if OPEN_UNIT.match(line))


def newer_skill_files(dirs, since_ts, limit=5):
    found = []
    for d in dirs:
        for root, subdirs, files in os.walk(d):
            subdirs[:] = [s for s in subdirs if s not in SKIP_DIRS]
            for name in files:
                if name.endswith(SKILL_EXT):
                    p = os.path.join(root, name)
                    try:
                        if os.stat(p).st_mtime > since_ts:
                            found.append(os.path.relpath(p, d.parent))
                    except OSError:
                        continue
    return sorted(found)[:limit]


# --- verdict -------------------------------------------------------------------
def _stopped(signal, detail, vals):
    return EXIT_STOPPED, {"exit": EXIT_STOPPED, "reasons": [{"signal": signal, "detail": detail}], "warnings": []}


def check(cfg_dir, cache_dir, now=None, overrides=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        vals = load_env(cfg_dir, overrides)
    except ConfigError as exc:
        return _stopped("bad_config", str(exc), {})
    p = _paths(cfg_dir, vals)
    state = load_state(cache_dir)

    if p["stop"].exists():
        return _stopped("stop_file", str(p["stop"]), vals)
    n = ticks_today(state, now)
    if n >= vals["MAX_TICKS_PER_DAY"]:
        return _stopped("cap_ticks", f"{n}/{vals['MAX_TICKS_PER_DAY']} ticks today", vals)
    if state.get("started_at"):
        hours = (now - _parse_iso(state["started_at"])).total_seconds() / 3600
        if hours >= vals["MAX_ACTIVE_HOURS"]:
            return _stopped("cap_active_hours", f"{hours:.1f}h/{vals['MAX_ACTIVE_HOURS']}h since start", vals)
    if state.get("no_progress", 0) >= vals["MAX_NO_PROGRESS"]:
        return _stopped("cap_no_progress", f"{state['no_progress']} ticks without progress", vals)
    used, ceil = vals.get("CODEX_USAGE_USED"), vals.get("CODEX_USAGE_CEILING")
    if used is not None and ceil is not None and used >= ceil:
        return _stopped("cap_codex_usage", f"{used}/{ceil} usage units", vals)

    reasons, warnings = [], []
    hits, err = crew_signal(p["crew"])
    if err:
        warnings.append(err)
    elif hits:
        reasons.append({"signal": "crew", "detail": ",".join(hits)})

    seen = state.get("seen_show", {})
    fresh = {k: v for k, v in show_exits(p["show"]).items() if seen.get(k) != v["mtime"]}
    if fresh:
        reasons.append({"signal": "show_exit", "detail": ",".join(f"{k} exit={v['exit']}" for k, v in sorted(fresh.items()))})

    nh = needs_hash(p["needs"])
    if "needs_hash" in state and state["needs_hash"] != nh or "needs_hash" not in state and nh:
        reasons.append({"signal": "needs_changed", "detail": "Newsroom needs differ from the last tick"})

    units = open_units(p["backlog"])
    if units:
        reasons.append({"signal": "backlog", "detail": f"{units} open"})

    if state.get("last_tick"):
        newer = newer_skill_files(p["skills"], _parse_iso(state["last_tick"]).timestamp())
        if newer:
            reasons.append({"signal": "skills_newer", "detail": ",".join(newer)})

    code = EXIT_WAKE if reasons else EXIT_IDLE
    out = {"exit": code, "reasons": reasons, "warnings": warnings, "ts": _iso(now)}
    if vals.get("CLAUDE_USAGE_NOTE"):
        out["claude_usage_note"] = vals["CLAUDE_USAGE_NOTE"]
    if code == EXIT_WAKE:
        _write_json(pathlib.Path(cache_dir) / "loop-snapshot.json",
                    {"ts": _iso(now), "seen_show": {k: v["mtime"] for k, v in show_exits(p["show"]).items()}, "needs_hash": nh})
    return code, out


def record(cfg_dir, cache_dir, progress=True, now=None, overrides=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    vals = load_env(cfg_dir, overrides)
    p = _paths(cfg_dir, vals)
    state = load_state(cache_dir)
    snap_file = pathlib.Path(cache_dir) / "loop-snapshot.json"
    snap = json.loads(snap_file.read_text()) if snap_file.is_file() else None
    if snap is None:
        snap = {"ts": _iso(now), "seen_show": {k: v["mtime"] for k, v in show_exits(p["show"]).items()},
                "needs_hash": needs_hash(p["needs"])}
    state.update({
        "day": _day(now), "ticks_today": ticks_today(state, now) + 1,
        "started_at": state.get("started_at") or _iso(now),
        "no_progress": 0 if progress else state.get("no_progress", 0) + 1,
        "last_tick": snap["ts"], "seen_show": snap["seen_show"], "needs_hash": snap["needs_hash"],
    })
    _write_json(pathlib.Path(cache_dir) / "loop-state.json", state)
    snap_file.unlink(missing_ok=True)
    return state


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("help", "how", "-h", "--help"):
        print(__doc__)
        return 0
    ap = argparse.ArgumentParser(prog="precheck.py", add_help=False)
    ap.add_argument("--config-dir", default=str(HOME / ".config" / "klaudia"))
    ap.add_argument("--cache-dir", default=str(HOME / ".cache" / "klaudia"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("reset")
    r = sub.add_parser("record")
    g = r.add_mutually_exclusive_group()
    g.add_argument("--progress", dest="progress", action="store_true", default=True)
    g.add_argument("--no-progress", dest="progress", action="store_false")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        code, out = check(args.config_dir, args.cache_dir)
        print(json.dumps(out, ensure_ascii=False))
        return code
    if args.cmd == "record":
        try:
            record(args.config_dir, args.cache_dir, progress=args.progress)
        except ConfigError as exc:
            print(f"precheck: {exc}", file=sys.stderr)
            return 2
        return 0
    for name in ("loop-state.json", "loop-snapshot.json"):
        (pathlib.Path(args.cache_dir) / name).unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
