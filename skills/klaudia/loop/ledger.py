#!/usr/bin/env python3
"""Intent-before-effect ledger for Klaudia's autonomous loop.

Usage:
  ledger.py help                          this text (also: how, -h, --help; bare call = help)
  ledger.py [--ledger FILE] key <action> <target> <head_sha>
                                          print the idempotency key action:target:sha
  ledger.py [--ledger FILE] intent <key> <action> <target>
                                          write BEFORE any outward action (merge, GitLab note,
                                          label, push). Exit 0 written, 3 key already done
                                          (skip the action), 4 key open (verify live state first).
  ledger.py [--ledger FILE] done <key> <result>
                                          write AFTER the action succeeded. Exit 2 without intent.
  ledger.py [--ledger FILE] check <key>   print {"state": none|open|done, ...}.
                                          Exit 0 done, 10 open, 11 none.
  ledger.py [--ledger FILE] stale [--minutes N]
                                          open intents older than N minutes (default 15), one JSON
                                          per line. Exit 10 if any: a crash left them between
                                          intent and done, so read the live state (glab api,
                                          git ls-remote) before any retry. Never repeat blind.

Default ledger: ~/.cache/klaudia/loop-ledger.jsonl. Append-only: one JSON line per event
({event: intent|done, key, ts, ...}); the state of a key is its latest event.
How to use it in a tick: key -> check -> (none) intent -> do the action -> done.
Stdlib only.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import pathlib
import sys

DEFAULT_LEDGER = pathlib.Path.home() / ".cache" / "klaudia" / "loop-ledger.jsonl"
DEFAULT_STALE_MINUTES = 15
EXIT_OK, EXIT_ERROR, EXIT_DONE, EXIT_OPEN = 0, 2, 3, 4
CHECK_DONE, CHECK_OPEN, CHECK_NONE = 0, 10, 11
STALE_FOUND = 10


class LedgerError(Exception):
    pass


class AlreadyDone(LedgerError):
    pass


class OpenIntent(LedgerError):
    pass


def make_key(action, target, head_sha):
    return f"{action}:{target}:{head_sha}"


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(ts):
    return ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _events(path):
    path = pathlib.Path(path)
    if not path.exists():
        return []
    out = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except ValueError as exc:
            raise LedgerError(f"{path}: line {n} is not JSON ({exc}); repair by hand, do not retry") from exc
    return out


def _state(events):
    """Latest event per key, plus the intent that opened it."""
    keys = {}
    for e in events:
        cur = keys.setdefault(e["key"], {"intent": None, "done": None})
        cur["intent" if e["event"] == "intent" else "done"] = e
    return keys


def _append(path, record):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def check(path, key):
    cur = _state(_events(path)).get(key)
    if not cur or not cur["intent"]:
        return {"key": key, "state": "none"}
    if cur["done"]:
        return {"key": key, "state": "done", "result": cur["done"].get("result"), "ts": cur["done"]["ts"]}
    i = cur["intent"]
    return {"key": key, "state": "open", "action": i["action"], "target": i["target"], "ts": i["ts"]}


def intent(path, key, action, target, now=None):
    st = check(path, key)
    if st["state"] == "done":
        raise AlreadyDone(f"{key}: already done ({st.get('result')}); skip the action")
    if st["state"] == "open":
        raise OpenIntent(f"{key}: intent open since {st['ts']}; read the live state before any retry")
    _append(path, {"event": "intent", "key": key, "action": action, "target": target, "ts": _iso(now or _now())})


def done(path, key, result, now=None):
    if check(path, key)["state"] == "none":
        raise LedgerError(f"{key}: no intent recorded; write the intent before the action")
    _append(path, {"event": "done", "key": key, "result": result, "ts": _iso(now or _now())})


def stale(path, minutes=DEFAULT_STALE_MINUTES, now=None):
    now = now or _now()
    found = []
    for key, cur in _state(_events(path)).items():
        if cur["done"] or not cur["intent"]:
            continue
        i = cur["intent"]
        started = dt.datetime.strptime(i["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        age = int((now - started).total_seconds() // 60)
        if age >= minutes:
            found.append({"key": key, "action": i["action"], "target": i["target"], "ts": i["ts"], "age_min": age})
    return found


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("help", "how", "-h", "--help"):
        print(__doc__)
        return 0
    ap = argparse.ArgumentParser(prog="ledger.py", add_help=False)
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("key")
    p.add_argument("action"), p.add_argument("target"), p.add_argument("head_sha")
    p = sub.add_parser("intent")
    p.add_argument("key"), p.add_argument("action"), p.add_argument("target")
    p = sub.add_parser("done")
    p.add_argument("key"), p.add_argument("result")
    p = sub.add_parser("check")
    p.add_argument("key")
    p = sub.add_parser("stale")
    p.add_argument("--minutes", type=int, default=DEFAULT_STALE_MINUTES)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "key":
            print(make_key(args.action, args.target, args.head_sha))
        elif args.cmd == "intent":
            intent(args.ledger, args.key, args.action, args.target)
        elif args.cmd == "done":
            done(args.ledger, args.key, args.result)
        elif args.cmd == "check":
            st = check(args.ledger, args.key)
            print(json.dumps(st, ensure_ascii=False))
            return {"done": CHECK_DONE, "open": CHECK_OPEN, "none": CHECK_NONE}[st["state"]]
        elif args.cmd == "stale":
            found = stale(args.ledger, args.minutes)
            for f in found:
                print(json.dumps(f, ensure_ascii=False))
            return STALE_FOUND if found else 0
    except AlreadyDone as exc:
        print(f"ledger: {exc}", file=sys.stderr)
        return EXIT_DONE
    except OpenIntent as exc:
        print(f"ledger: {exc}", file=sys.stderr)
        return EXIT_OPEN
    except LedgerError as exc:
        print(f"ledger: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
