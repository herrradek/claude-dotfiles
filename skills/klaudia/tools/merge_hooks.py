#!/usr/bin/env python3
"""Merge hook entries into a Claude Code settings.json, idempotently.

usage: merge_hooks.py SETTINGS_JSON --hook JSON [--hook JSON ...] [--dry-run]

Each --hook is a JSON object: {"event": "PreToolUse", "matcher": "Bash",
"command": "python3 /path/to/guard.py", "timeout": 30} (matcher and timeout optional).
An entry counts as present when any hook command in the same event already runs a script
with the same file name, so reruns and older entries with another path never produce a
duplicate. Other keys and entries are left untouched; a changed file is backed up first as
settings.json.bak-<UTC timestamp>. Prints one line: "changed" or "unchanged"
("would change" with --dry-run). Exit 2 on unreadable JSON or a bad --hook.
"""
import copy
import datetime
import json
import os
import shlex
import shutil
import sys


def script_name(command: str) -> str:
    """File name of the script a hook command runs (its last word), '' when there is none."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    return os.path.basename(words[-1]) if words else ""


def merge(settings: dict, wanted: list) -> dict:
    """Return a new settings dict with the missing hook entries added."""
    out = copy.deepcopy(settings)
    for spec in wanted:
        entries = out.setdefault("hooks", {}).setdefault(spec["event"], [])
        name = script_name(spec["command"])
        present = any(script_name(h.get("command", "")) == name
                      for e in entries for h in e.get("hooks", []))
        if present:
            continue
        hook = {"type": "command", "command": spec["command"]}
        if "timeout" in spec:
            hook["timeout"] = spec["timeout"]
        entry = {"hooks": [hook]}
        if spec.get("matcher"):
            entry = {"matcher": spec["matcher"], **entry}
        entries.append(entry)
    return out


def parse_args(argv: list):
    dry = "--dry-run" in argv
    rest = [a for a in argv if a != "--dry-run"]
    wanted, positional = [], []
    i = 0
    while i < len(rest):
        if rest[i] == "--hook":
            if i + 1 >= len(rest):
                raise ValueError("--hook needs a JSON object")
            spec = json.loads(rest[i + 1])
            if not isinstance(spec, dict) or not spec.get("event") or not spec.get("command"):
                raise ValueError('--hook needs at least "event" and "command"')
            wanted.append(spec)
            i += 2
        else:
            positional.append(rest[i])
            i += 1
    if len(positional) != 1:
        raise ValueError("expected exactly one SETTINGS_JSON")
    return positional[0], wanted, dry


def main(argv: list) -> int:
    try:
        path, wanted, dry = parse_args(argv)
    except ValueError as exc:
        print(f"merge_hooks: {exc}\n{__doc__}", file=sys.stderr)
        return 2
    try:
        current = json.load(open(path)) if os.path.exists(path) else {}
    except (OSError, ValueError) as exc:
        print(f"merge_hooks: cannot read {path}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(current, dict):
        print(f"merge_hooks: {path} is not a JSON object", file=sys.stderr)
        return 2
    merged = merge(current, wanted)
    if merged == current:
        print("unchanged")
        return 0
    if dry:
        print("would change")
        return 0
    if os.path.exists(path):
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        shutil.copy2(path, f"{path}.bak-{stamp}")
    tmp = f"{path}.tmp"
    with open(tmp, "w") as fh:
        json.dump(merged, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    print("changed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
