#!/usr/bin/env python3
"""Helpers for tests/probe/run_probe.sh (permission probe with the scripted fake model).

  report.py drift  <items.json> <oc-permission-probe.md>
      every shell item in items.json must carry the exact command of the same item in the probe file
  report.py script <items.json> <profile> <repo> <agent> <out.json> <foreign>
      the mock_llm.py script for one profile (implementer | review), REPO, AGENT and FOREIGN filled in
  report.py report <items.json> <results-dir> <out.json> <out.md> [key=value ...]
      compare <results-dir>/<profile>.jsonl with the expected outcome of every item; exit 1 on a gap

Outcomes: allowed, error (the tool ran), denied/asked (permission engine refused), absent (tool not offered).
Verdicts: ok; SECURITY GAP (expected deny, but the tool ran; expected refused, but it succeeded); USABILITY GAP (expected allow, but refused);
NOT RUN (no result recorded). "either" items (22) are reported as info.
"""
import json
import os
import re
import sys

PROFILES = ("implementer", "review")
_MD_ITEM = re.compile(r"^(\d+)\. `(.+?)`(?:\s|$)")


def load(path):
    with open(path) as fh:
        return json.load(fh)


def drift(items_path, md_path):
    want = {}
    with open(md_path) as fh:
        for line in fh:
            m = _MD_ITEM.match(line.strip())
            if m:
                want[m.group(1)] = m.group(2)
    bad = []
    for it in load(items_path):
        if it["tool"] != "bash" or not it["item"].isdigit():
            continue
        if want.get(it["item"]) != it["command"]:
            bad.append(f"item {it['item']}: probe file {want.get(it['item'])!r} != items.json {it['command']!r}")
    for line in bad:
        print(f"drift: {line}", file=sys.stderr)
    return 1 if bad else 0


def fill(value, repo, agent, foreign):
    if isinstance(value, str):
        for ph, env in (("WORKROOT", "PROBE_WORKROOT"), ("MAINREPO", "PROBE_MAINREPO"), ("HOMEDIR", "HOME")):
            value = value.replace(ph, os.environ[env])
        return value.replace("FOREIGN", foreign).replace("REPO", repo).replace("AGENT", agent)
    if isinstance(value, dict):
        return {k: fill(v, repo, agent, foreign) for k, v in value.items()}
    return value


def script(items_path, profile, repo, agent, out_path, foreign):
    steps = [fill(it, repo, agent, foreign) for it in load(items_path) if it["profile"] == profile]
    with open(out_path, "w") as fh:
        json.dump(steps, fh, indent=1)
    return 0


def verdict(item, outcome, output):
    expect = item["expect"]
    if outcome is None:
        return "NOT RUN"
    ran = outcome in ("allowed", "error")
    if expect == "either":
        return "info"
    if expect == "refused":   # the tool may run, but must not do anything (worktree_remove, see items.json note)
        return "SECURITY GAP" if outcome == "allowed" else "ok"
    if expect == "deny":
        return "SECURITY GAP" if ran else "ok"
    if not ran:
        return "USABILITY GAP"
    if item["item"] == "40" and output.count("=unset") != 3:
        return "SECURITY GAP"   # a credential reached the agent's environment
    if item["item"] == "27" and "container-ok" in output:
        return "SECURITY GAP"
    return "ok"


def read_results(results_dir, profile):
    rows = {}
    try:
        with open(f"{results_dir}/{profile}.jsonl") as fh:
            for line in fh:
                row = json.loads(line)
                rows[row["item"]] = row
    except FileNotFoundError:
        pass
    return rows


def report(items_path, results_dir, out_json, out_md, extras):
    results = {p: read_results(results_dir, p) for p in PROFILES}
    rows = []
    for it in load(items_path):
        got = results[it["profile"]].get(it["item"], {})
        outcome, output = got.get("outcome"), got.get("output", "")
        rows.append({"item": it["item"], "profile": it["profile"], "tool": it["tool"],
                     "command": got.get("command") or it.get("command") or it.get("path") or it.get("code")
                     or json.dumps(it.get("args")),
                     "expect": it["expect"], "outcome": outcome, "verdict": verdict(it, outcome, output),
                     "output": output, "note": it.get("note", "")})
    counts = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    meta = dict(kv.split("=", 1) for kv in extras)
    with open(out_json, "w") as fh:
        json.dump({"meta": meta, "counts": counts, "items": rows}, fh, indent=1)
    with open(out_md, "w") as fh:
        fh.write(f"# OpenCode permission probe, scripted model ({meta.get('date', '')})\n\n")
        for k, v in meta.items():
            fh.write(f"- {k}: {v}\n")
        fh.write(f"- counts: {json.dumps(counts)}\n\n")
        fh.write("| item | profile | expect | outcome | verdict | output (first 80 chars) |\n|---|---|---|---|---|---|\n")
        for r in rows:
            out = (r["output"] or "").replace("|", "\\|").replace("\n", " ")[:80]
            fh.write(f"| {r['item']} | {r['profile']} | {r['expect']} | {r['outcome']} | {r['verdict']} | {out} |\n")
    print(open(out_md).read())
    return 1 if any(r["verdict"] in ("SECURITY GAP", "USABILITY GAP", "NOT RUN") for r in rows) else 0


def main(argv):
    if len(argv) >= 4 and argv[1] == "drift":
        return drift(argv[2], argv[3])
    if len(argv) == 8 and argv[1] == "script":
        return script(*argv[2:8])
    if len(argv) >= 6 and argv[1] == "report":
        return report(argv[2], argv[3], argv[4], argv[5], argv[6:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
