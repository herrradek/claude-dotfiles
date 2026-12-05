#!/usr/bin/env python3
"""risk_tier.py: risk tier of a merge request, computed from its changed files and diff.

  risk_tier.py help                         this text (also: how, -h, --help)
  risk_tier.py --mr <iid>                   read the MR's changes from GitLab (read-only GET)
  risk_tier.py --diff FILE|-                unified diff from a file or stdin
  risk_tier.py --diff FILE --paths FILE     plus a list of changed paths (one per line)
  risk_tier.py --paths FILE                 paths only (weaker: no diff rules, no comment-only check)
  options: --project NAME   project config, default example: projects/NAME.json (GitLab) and
                            projects/NAME.risk.json (rules); --config PATH picks another rules file

Tiers (the engine is generic, the patterns are data in projects/<name>.risk.json):
  T0  only docs, WIKI, tests, comments, CI cosmetics
  T1  ordinary code outside the regulated areas (the default)
  T2  the regulated areas the project names in its rules file, typically billing and payment logic,
      database migrations, auth/permissions, PII. T2 deserves a second-family reviewer.
A file's tier comes from the first matching path rule, else from diff-line rules, else T1. A diff
whose changed lines are all comments (or cosmetic CI lines) makes the file T0 whatever its path.
The MR tier is the highest file tier. T2 is never decided by a substring of a path.

Output is JSON: tier, needs_human_look (a frontend change that alters displayed business values; the
tier stays T1 and a person should look), fired (rules at the deciding tier, plus human-look hits,
each with the path and, for diff rules, the matching line), by_tier (file counts), confidence.
How to read a verdict: high = decided by an explicit rule on the evidence given; medium = T1 by
default, T2 by diff line only, or paths without a diff; low = nothing to classify or diff missing.
"""
import argparse
import json
import pathlib
import re
import sys

import gl

HERE = pathlib.Path(__file__).resolve().parent
TIERS = ("T0", "T1", "T2")
RANK = {t: i for i, t in enumerate(TIERS)}


def _regex(spec, field, where):
    flags = re.I if "i" in spec.get("flags", "") else 0
    try:
        return re.compile(spec[field], flags)
    except (re.error, KeyError, TypeError) as e:
        sys.exit(f"bad rules config ({where}): {field}: {e}")


def validate_config(cfg, where="config"):
    """Fail fast on a rules file the engine cannot use."""
    for key in ("path_rules", "diff_rules"):
        ids = set()
        for r in cfg.get(key, []):
            if r.get("tier") not in TIERS:
                sys.exit(f"bad rules config ({where}): {key} {r.get('id')}: tier must be one of {TIERS}")
            if not r.get("id"):
                sys.exit(f"bad rules config ({where}): {key} entry without id")
            _regex(r, "path", where)
            if key == "diff_rules":
                _regex(r, "pattern", where)
            if r.get("exclude"):
                _regex(r, "exclude", where)
            if r["id"] in ids:
                sys.exit(f"bad rules config ({where}): duplicate id {r['id']}")
            ids.add(r["id"])
    for c in cfg.get("cosmetic", []):
        _regex(c, "path", where)
        _regex(c, "pattern", where)
    hl = cfg.get("human_look")
    if hl:
        _regex(hl, "path", where)
        _regex(hl, "pattern", where)
    return cfg


def load_risk_config(arg):
    path = pathlib.Path(arg)
    if not path.exists():
        path = HERE / "projects" / f"{arg}.risk.json"
    if not path.exists():
        sys.exit(f"rules config not found: {arg} (looked in {HERE / 'projects'})")
    try:
        cfg = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        sys.exit(f"rules config {path} is not valid JSON: {e}")
    return validate_config(cfg, str(path))


def parse_diff(text):
    """Unified diff -> {path: [changed lines with their +/- prefix]}. Deleted files keep their old path."""
    files = {}
    current = None
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*) b/(.*)$", raw)
            current = m.group(2) if m else None
            if current is not None:
                files.setdefault(current, [])
        elif raw.startswith("+++ ") and current is not None:
            target = raw[4:]
            if target != "/dev/null" and target.startswith("b/"):
                target = target[2:]
                if target != current:
                    files[target] = files.pop(current, [])
                    current = target
        elif raw.startswith("--- ") or raw.startswith("@@") or current is None:
            continue
        elif raw[:1] in "+-":
            files[current].append(raw)
    return files


def diff_from_changes(changes):
    """GitLab merge request `changes` payload -> unified diff text."""
    out = []
    for c in changes.get("changes", []):
        old, new = c.get("old_path") or c["new_path"], c["new_path"]
        out.append(f"diff --git a/{old} b/{new}\n--- a/{old}\n+++ b/{new}\n{c.get('diff', '')}")
        if not out[-1].endswith("\n"):
            out[-1] += "\n"
    return "".join(out)


def _first(rules, path, key="path"):
    for r in rules:
        if _regex(r, key, "rule").search(path) and not (r.get("exclude") and _regex(r, "exclude", "rule").search(path)):
            return r
    return None


def _is_comment(content, prefixes):
    s = content.strip()
    return s == "" or any(s.startswith(p) for p in prefixes)


def _only_trivial(lines, path, cfg):
    """Rule id when every changed line is blank/comment (or cosmetic for the path), else None."""
    contents = [l[1:] for l in lines]
    if not any(c.strip() for c in contents):
        return None
    ext = pathlib.PurePosixPath(path).suffix.lower()
    prefixes = cfg.get("comment_prefixes", {}).get(ext, [])
    if prefixes and all(_is_comment(c, prefixes) for c in contents):
        return "comment-only"
    for cos in cfg.get("cosmetic", []):
        if _regex(cos, "path", "cosmetic").search(path):
            pat = _regex(cos, "pattern", "cosmetic")
            if all(_is_comment(c, prefixes) or pat.search(c) for c in contents):
                return cos["id"]
    return None


def _classify_file(path, lines, cfg):
    """-> list of fired entries for one file; the first entry decides the file's tier."""
    if lines:
        trivial = _only_trivial(lines, path, cfg)
        if trivial:
            return [{"rule": trivial, "tier": "T0", "path": path}]
    rule = _first(cfg.get("path_rules", []), path)
    if rule:
        return [{"rule": rule["id"], "tier": rule["tier"], "path": path}]
    hits = []
    for r in cfg.get("diff_rules", []):
        if not _regex(r, "path", "rule").search(path):
            continue
        pat = _regex(r, "pattern", "rule")
        for l in lines:
            if pat.search(l[1:]):
                hits.append({"rule": r["id"], "tier": r["tier"], "path": path, "line": l[:200]})
                break
    return hits or [{"rule": "default-code", "tier": "T1", "path": path}]


def TRIVIAL_RULES(cfg):
    return {"comment-only"} | {c["id"] for c in cfg.get("cosmetic", [])}


def _human_look(path, lines, cfg):
    hl = cfg.get("human_look")
    if not hl or not _regex(hl, "path", "human_look").search(path):
        return None
    if hl.get("exclude") and _regex(hl, "exclude", "human_look").search(path):
        return None
    pat = _regex(hl, "pattern", "human_look")
    for l in lines:
        if pat.search(l[1:]):
            return {"rule": hl.get("id", "human-look"), "tier": "T1", "path": path, "line": l[:200]}
    return None


def classify(paths, diff_text, cfg):
    diffs = parse_diff(diff_text or "")
    ordered = list(dict.fromkeys(list(paths or []) + list(diffs)))
    if not ordered:
        return {"tier": "T0", "needs_human_look": False, "files": 0, "fired": [], "by_tier": {},
                "confidence": {"level": "low", "note": "no changed files given, nothing to classify"}}
    per_file = {p: _classify_file(p, diffs.get(p, []), cfg) for p in ordered}
    file_tier = {p: max((e["tier"] for e in entries), key=RANK.get) for p, entries in per_file.items()}
    tier = max(file_tier.values(), key=RANK.get)
    fired = [e for p in ordered for e in per_file[p] if e["tier"] == tier]
    looks = [h for p in ordered if per_file[p][0]["rule"] not in TRIVIAL_RULES(cfg)
             and (h := _human_look(p, diffs.get(p, []), cfg))]
    by_tier = {t: sum(1 for v in file_tier.values() if v == t) for t in TIERS if t in file_tier.values()}
    return {"tier": tier, "needs_human_look": bool(looks), "files": len(ordered),
            "fired": fired + looks, "by_tier": by_tier,
            "confidence": _confidence(tier, fired, bool(diffs), bool(looks))}


def _confidence(tier, fired, has_diff, look):
    by_path = any("line" not in f and f["rule"] != "default-code" for f in fired)
    if tier == "T2":
        level, note = ("high", "T2 by a path rule") if by_path else ("medium", "T2 by a diff line only: check that the line is really the regulated logic")
    elif tier == "T1":
        level, note = "medium", "T1 is the default: no T2 rule fired and not every file is docs/tests/comments"
    else:
        level, note = "high", "every file is docs, WIKI, tests, comments or CI cosmetics"
    if not has_diff:
        note += "; paths only, so diff rules and the comment-only check were not evaluated"
        if tier != "T2":
            level = "medium"
    if look:
        level = "medium" if level == "high" else level
        note += "; needs human look: a frontend change touches displayed business values"
    return {"level": level, "note": note}


def _fetch_mr(project, iid):
    cfg = gl.load_config(project)
    try:
        changes = gl.api(cfg, f"{gl.proj(cfg)}/merge_requests/{iid}/changes")
    except gl.NotFresh as e:
        sys.exit(f"cannot read MR !{iid}: {e}")
    if changes.get("overflow"):
        sys.exit(f"MR !{iid}: GitLab truncated the change list (overflow); refusing to classify a partial list")
    return changes


def build_parser():
    p = argparse.ArgumentParser(prog="risk_tier.py", add_help=False)
    p.add_argument("--mr", type=int)
    p.add_argument("--diff")
    p.add_argument("--paths")
    p.add_argument("--project", default="example")
    p.add_argument("--config")
    return p


def main(argv):
    if len(argv) < 2 or argv[1] in ("help", "how", "-h", "--help"):
        print(__doc__)
        return 0
    args = build_parser().parse_args(argv[1:])
    if args.mr is None and args.diff is None and args.paths is None:
        sys.exit("give --mr IID, --diff FILE|-, or --paths FILE (see: risk_tier.py help)")
    cfg = load_risk_config(args.config or args.project)
    paths, diff, missing = [], "", []
    if args.mr is not None:
        changes = _fetch_mr(args.project, args.mr)
        diff = diff_from_changes(changes)
        paths = [c["new_path"] for c in changes["changes"]]
        missing = [c["new_path"] for c in changes["changes"] if c.get("too_large") or c.get("collapsed")]
    if args.diff:
        diff = sys.stdin.read() if args.diff == "-" else pathlib.Path(args.diff).read_text()
    if args.paths:
        paths = [l.strip() for l in pathlib.Path(args.paths).read_text().splitlines() if l.strip()]
    result = classify(paths, diff, cfg)
    if missing:
        result["confidence"] = {"level": "low", "note": result["confidence"]["note"] + f"; GitLab did not return the diff of {len(missing)} file(s): " + ", ".join(missing[:5])}
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
