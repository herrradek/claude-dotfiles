#!/usr/bin/env python3
"""codex_usage.py: Codex limit, reset and token tracking for /herdr (the Codex leg).

Source of truth: `codex app-server` JSON-RPC `account/rateLimits/read` (the same data the Codex TUI
`/status` uses). On a ChatGPT Business-style workspace with per-user credits this is an individual
credit limit with a periodic reset; 5h/weekly windows (primary/secondary) are shown too whenever the server sends them.

  codex_usage.py                 one line, refreshed when the cache is older than TTL (300 s)
  codex_usage.py --cached        one line from cache only, never blocks; refreshes in background if stale
  codex_usage.py --short         like --cached, compact 'Codex NN% (Ddd DD Mon HH:MM)' for the CC statusline
  codex_usage.py --refresh       force a refresh, print one line
  codex_usage.py --json          the cached snapshot as JSON (refreshed if stale)
  codex_usage.py used            credits used so far (number only, fresh), for before/after deltas
  codex_usage.py ledger-add <agent> <events.jsonl> <credits_before> <credits_after>
                                 append one turn (tokens from `codex exec --json`, credit delta) to the ledger
  codex_usage.py ledger [days]   per-agent totals over the last N days (default 30)
  codex_usage.py help | how      this text, plus how to read the numbers

How to read it: "Limit 3% (30/1000 cr)" = 30 of 1000 credits used this period; "reset" = when it
returns to 0. A credit delta per turn is exact only when one Codex agent runs at a time (parallel
turns share one counter); token counts per turn are always exact.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

CACHE_DIR = os.path.expanduser(os.environ.get("CREW_CX_DATA", "~/.cache/crew-codex"))
CACHE = os.path.join(CACHE_DIR, "usage.json")
LEDGER = os.path.join(CACHE_DIR, "ledger.tsv")
TTL = int(os.environ.get("CODEX_USAGE_TTL", "300"))
RPC_TIMEOUT = 20
LEDGER_HEADER = "ts\tagent\tthread\tinput\tcached\toutput\treasoning\tcredits\n"


def fetch() -> dict:
    """Ask a short-lived app-server for the account limits; raises on any failure."""
    reqs = [
        {"method": "initialize", "id": 1, "params": {"clientInfo": {"name": "crew_usage", "version": "1.0"}}},
        {"method": "initialized"},
        {"method": "account/rateLimits/read", "id": 2},
    ]
    proc = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        proc.stdin.write("".join(json.dumps(r) + "\n" for r in reqs))
        proc.stdin.flush()
        deadline = time.time() + RPC_TIMEOUT
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("id") == 2:
                if "error" in msg:
                    raise RuntimeError(f"rateLimits/read error: {msg['error']}")
                return msg["result"]
        raise RuntimeError("no rateLimits/read answer from codex app-server")
    finally:
        proc.kill()
        proc.wait()


def snapshot(raw: dict) -> dict:
    rl = raw.get("rateLimits") or {}
    ind = rl.get("individualLimit") or {}
    windows = []
    for key in ("primary", "secondary"):
        w = rl.get(key)
        if w:
            windows.append({"name": key, "used_pct": w.get("usedPercent"),
                            "window_min": w.get("windowDurationMins"), "resets_at": w.get("resetsAt")})
    return {
        "fetched_at": int(time.time()),
        "plan": rl.get("planType"),
        "limit": float(ind["limit"]) if ind.get("limit") else None,
        "used": float(ind["used"]) if ind.get("used") else None,
        "remaining_pct": ind.get("remainingPercent"),
        "resets_at": ind.get("resetsAt"),
        "windows": windows,
        "limit_reached": rl.get("rateLimitReachedType"),
        "spend_control_reached": rl.get("spendControlReached"),
    }


def write_cache(snap: dict) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(snap, fh)
    os.replace(tmp, CACHE)


def read_cache():
    try:
        with open(CACHE) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def fresh(force: bool = False) -> dict:
    snap = read_cache()
    if force or not snap or time.time() - snap.get("fetched_at", 0) > TTL:
        snap = snapshot(fetch())
        write_cache(snap)
    return snap


def fmt_reset(ts, with_day: bool) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M" if with_day else "%H:%M")


def line(snap: dict) -> str:
    segs = ["Codex"]
    if snap.get("limit"):
        used, limit = snap.get("used") or 0.0, snap["limit"]
        pct = round(100 * used / limit)
        segs.append(f"Limit {pct}% ({used:.0f}/{limit:.0f} cr)")
        if snap.get("resets_at"):
            segs.append(f"reset {fmt_reset(snap['resets_at'], True)}")
    for w in snap.get("windows", []):
        label = {300: "Session", 10080: "Week"}.get(w.get("window_min"), w["name"])
        seg = f"{label} {round(w.get('used_pct') or 0)}%"
        if w.get("resets_at"):
            seg += f" ({fmt_reset(w['resets_at'], w.get('window_min', 0) > 1440)})"
        segs.append(seg)
    if snap.get("limit_reached") or snap.get("spend_control_reached"):
        segs.append("LIMIT REACHED")
    age = int(time.time() - snap.get("fetched_at", 0))
    if age > 2 * TTL:
        segs.append(f"stale {age // 60}m")
    return " │ ".join(segs)


def short(snap: dict) -> str:
    """Statusline segment in the Claude Code style: 'Codex NN% (Ddd HH:MM)'."""
    if snap.get("limit"):
        pct = round(100 * (snap.get("used") or 0.0) / snap["limit"])
        reset = snap.get("resets_at")
    elif snap.get("windows"):
        w = max(snap["windows"], key=lambda x: x.get("used_pct") or 0)
        pct, reset = round(w.get("used_pct") or 0), w.get("resets_at")
    else:
        return ""
    seg = f"Codex {pct}%"
    if reset:
        seg += f" ({fmt_reset(reset, True)})"
    return seg + (" LIMIT" if snap.get("limit_reached") or snap.get("spend_control_reached") else "")


def cmd_cached(as_short: bool) -> int:
    snap = read_cache()
    if not snap or time.time() - snap.get("fetched_at", 0) > TTL:
        # never block a status line: refresh detached, show what we have
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "--refresh"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    if snap:
        print(short(snap) if as_short else line(snap))
    return 0


def turn_tokens(events_path: str):
    """Sum usage over every turn.completed event of one `codex exec --json` run."""
    tot = {"thread": "-", "input": 0, "cached": 0, "output": 0, "reasoning": 0}
    with open(events_path) as fh:
        for raw in fh:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if ev.get("type") == "thread.started":
                tot["thread"] = ev.get("thread_id", "-")
            elif ev.get("type") == "turn.completed":
                u = ev.get("usage") or {}
                tot["input"] += u.get("input_tokens", 0)
                tot["cached"] += u.get("cached_input_tokens", 0)
                tot["output"] += u.get("output_tokens", 0)
                tot["reasoning"] += u.get("reasoning_output_tokens", 0)
    return tot


def cmd_ledger_add(agent: str, events: str, before: str, after: str) -> int:
    t = turn_tokens(events)
    try:
        credits = f"{float(after) - float(before):.2f}"
    except ValueError:
        credits = "-"
    os.makedirs(CACHE_DIR, exist_ok=True)
    new = not os.path.exists(LEDGER)
    with open(LEDGER, "a") as fh:
        if new:
            fh.write(LEDGER_HEADER)
        fh.write(f"{int(time.time())}\t{agent}\t{t['thread']}\t{t['input']}\t{t['cached']}\t"
                 f"{t['output']}\t{t['reasoning']}\t{credits}\n")
    print(f"{agent} in={t['input']} cached={t['cached']} out={t['output']} reasoning={t['reasoning']} credits={credits}")
    return 0


def cmd_ledger(days: int) -> int:
    if not os.path.exists(LEDGER):
        print("ledger empty (no crew Codex turns yet)")
        return 0
    since = (datetime.now() - timedelta(days=days)).timestamp()
    agg = {}
    with open(LEDGER) as fh:
        next(fh, None)
        for row in fh:
            f = row.rstrip("\n").split("\t")
            if len(f) != 8 or int(f[0]) < since:
                continue
            a = agg.setdefault(f[1], [0, 0, 0, 0.0, 0])
            a[0] += int(f[3]); a[1] += int(f[5]) + int(f[6]); a[4] += 1
            a[3] += float(f[7]) if f[7] != "-" else 0.0
    print(f"{'agent':<14}{'turns':>6}{'input':>12}{'output':>10}{'credits':>9}   last {days} days")
    for name, (inp, out, _, cr, n) in sorted(agg.items()):
        print(f"{name:<14}{n:>6}{inp:>12}{out:>10}{cr:>9.1f}")
    return 0


def main(argv) -> int:
    arg = argv[1] if len(argv) > 1 else ""
    try:
        if arg in ("help", "how", "-h", "--help"):
            print(__doc__)
        elif arg in ("--cached", "--short"):
            return cmd_cached(as_short=arg == "--short")
        elif arg == "--json":
            print(json.dumps(fresh(), indent=1))
        elif arg == "used":
            print(fresh(force=True).get("used") or 0)
        elif arg == "ledger-add" and len(argv) == 6:
            return cmd_ledger_add(*argv[2:6])
        elif arg == "ledger":
            return cmd_ledger(int(argv[2]) if len(argv) > 2 else 30)
        elif arg in ("", "--refresh"):
            print(line(fresh(force=arg == "--refresh")))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        print(f"codex-usage: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
