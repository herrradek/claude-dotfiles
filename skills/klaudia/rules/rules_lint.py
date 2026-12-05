#!/usr/bin/env python3
"""Lint the registry of hard rules that govern Klaudia and the herdr crew.

Usage:
  python3 rules_lint.py [REGISTRY]      lint (default: registry.example.yaml next to this script; relative source and enforcer paths are read from the registry's folder)
  python3 rules_lint.py help            this text

Checks (ERROR = exit 1, WARN = report only):
  ERROR MISSING-FIELD / BAD-ID / BAD-ENUM / BAD-HOOKABLE / BAD-PARAMS  schema
  ERROR DUP-ID            two rules share an id
  ERROR SOURCE-FORMAT     source entry is not "path:line" or "path:start-end"
  ERROR SOURCE-MISSING    cited file does not exist
  ERROR SOURCE-LINE       cited line is past the end of the file
  ERROR CONFLICT          two rules set the same params key to different values
  ERROR ENFORCER-MISSING  hook/config rule without an existing enforced_by file,
                          or any enforced_by path that does not exist
  WARN  DUPLICATE         statements with normalized token Jaccard >= 0.8

The registry is JSON-compatible YAML: PyYAML is used when importable, json otherwise.
Stdlib only otherwise.
"""
from __future__ import annotations

import itertools
import json
import os
import pathlib
import re
import sys
from collections import Counter
from dataclasses import dataclass

REQUIRED = ("id", "statement", "scope", "source", "date_added",
            "enforcement", "enforced_by", "hookable", "params")
SCOPES = ("project", "all", "herdr", "klaudia")
ENFORCEMENTS = ("hook", "config", "check", "prose")
NEEDS_ENFORCER = ("hook", "config")
ID_RE = re.compile(r"^[A-Z]+-\d{3}$")
SOURCE_RE = re.compile(r"^(?P<path>.+):(?P<start>\d+)(?:-(?P<end>\d+))?$")
DUPLICATE_THRESHOLD = 0.8
DEFAULT_REGISTRY = pathlib.Path(__file__).resolve().parent / "registry.example.yaml"


@dataclass(frozen=True)
class Finding:
    code: str
    message: str


def load(path) -> list[dict]:
    text = pathlib.Path(path).read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
    except ImportError:
        body = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        data = json.loads(body)
    rules = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(rules, list):
        raise ValueError(f"{path}: expected a list under 'rules'")
    return rules


def _expand(path: str, base: pathlib.Path | None = None) -> pathlib.Path:
    """~ is expanded; a relative path is read from `base` (the registry's folder) when given."""
    p = pathlib.Path(os.path.expanduser(path))
    return base / p if base is not None and not p.is_absolute() else p


def _line_count(path: pathlib.Path) -> int:
    with path.open("rb") as fh:
        return sum(1 for _ in fh)


def tokens(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def jaccard(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta and not tb:
        return 1.0
    return len(ta & tb) / len(ta | tb)


def _check_schema(r: dict, rid: str) -> list[Finding]:
    out = [Finding("MISSING-FIELD", f"{rid}: missing field '{k}'") for k in REQUIRED if k not in r]
    if "id" in r and not ID_RE.match(str(r["id"])):
        out.append(Finding("BAD-ID", f"{rid}: id must look like GL-001"))
    if "scope" in r and r["scope"] not in SCOPES:
        out.append(Finding("BAD-ENUM", f"{rid}: scope '{r['scope']}' not in {SCOPES}"))
    if "enforcement" in r and r["enforcement"] not in ENFORCEMENTS:
        out.append(Finding("BAD-ENUM", f"{rid}: enforcement '{r['enforcement']}' not in {ENFORCEMENTS}"))
    h = r.get("hookable")
    if "hookable" in r and not (isinstance(h, dict) and isinstance(h.get("value"), bool)
                                and str(h.get("why", "")).strip()):
        out.append(Finding("BAD-HOOKABLE", f"{rid}: hookable needs {{value: bool, why: text}}"))
    if "params" in r and not isinstance(r["params"], dict):
        out.append(Finding("BAD-PARAMS", f"{rid}: params must be a mapping"))
    return out


def _check_sources(r: dict, rid: str, base: pathlib.Path | None = None) -> list[Finding]:
    sources = r.get("source")
    if not isinstance(sources, list) or not sources:
        return [Finding("SOURCE-FORMAT", f"{rid}: source must be a non-empty list")]
    out = []
    for s in sources:
        m = SOURCE_RE.match(str(s))
        if not m:
            out.append(Finding("SOURCE-FORMAT", f"{rid}: '{s}' is not path:line"))
            continue
        path = _expand(m["path"], base)
        if not path.is_file():
            out.append(Finding("SOURCE-MISSING", f"{rid}: {m['path']} does not exist"))
            continue
        last = int(m["end"] or m["start"])
        n = _line_count(path)
        if last > n or int(m["start"]) < 1:
            out.append(Finding("SOURCE-LINE", f"{rid}: {s} past end of file ({n} lines)"))
    return out


def _check_enforcer(r: dict, rid: str, base: pathlib.Path | None = None) -> list[Finding]:
    by = r.get("enforced_by")
    if by and not _expand(str(by), base).exists():
        return [Finding("ENFORCER-MISSING", f"{rid}: enforced_by {by} does not exist")]
    if r.get("enforcement") in NEEDS_ENFORCER and not by:
        return [Finding("ENFORCER-MISSING", f"{rid}: enforcement {r['enforcement']} needs enforced_by")]
    return []


def _check_ids(rules: list[dict]) -> list[Finding]:
    counts = Counter(str(r.get("id")) for r in rules)
    return [Finding("DUP-ID", f"{rid} appears {n} times") for rid, n in counts.items() if n > 1]


def _check_conflicts(rules: list[dict]) -> list[Finding]:
    seen: dict[str, tuple[str, object]] = {}
    out = []
    for r in rules:
        params = r.get("params")
        if not isinstance(params, dict):
            continue
        for key, val in params.items():
            if key in seen and seen[key][1] != val:
                first_id, first_val = seen[key]
                out.append(Finding("CONFLICT", f"{key}: {first_id}={first_val!r} vs {r.get('id')}={val!r}"))
            seen.setdefault(key, (str(r.get("id")), val))
    return out


def _check_duplicates(rules: list[dict]) -> list[Finding]:
    out = []
    for a, b in itertools.combinations(rules, 2):
        score = jaccard(str(a.get("statement", "")), str(b.get("statement", "")))
        if score >= DUPLICATE_THRESHOLD:
            out.append(Finding("DUPLICATE", f"{a.get('id')} ~ {b.get('id')} (Jaccard {score:.2f})"))
    return out


def lint(rules: list[dict], base: pathlib.Path | None = None) -> tuple[list[Finding], list[Finding]]:
    errors = _check_ids(rules)
    for r in rules:
        rid = str(r.get("id", "<no id>"))
        errors += _check_schema(r, rid) + _check_sources(r, rid, base) + _check_enforcer(r, rid, base)
    errors += _check_conflicts(rules)
    return errors, _check_duplicates(rules)


def _table(title: str, counter: Counter, keys) -> list[str]:
    lines = [f"| {title} | rules |", "|---|---|"]
    lines += [f"| {k} | {counter.get(k, 0)} |" for k in keys]
    return lines


def summary(rules: list[dict]) -> str:
    by_enf = Counter(r.get("enforcement") for r in rules)
    by_scope = Counter(r.get("scope") for r in rules)
    lines = [f"Rules: {len(rules)}", ""]
    lines += _table("enforcement", by_enf, ENFORCEMENTS) + [""]
    lines += _table("scope", by_scope, SCOPES) + [""]
    todo = [r for r in rules if r.get("enforcement") == "prose"
            and isinstance(r.get("hookable"), dict) and r["hookable"].get("value") is True]
    lines.append(f"Hookable but prose: {len(todo)}")
    lines += [f"- {r['id']}: {r['statement']}" for r in todo]
    return "\n".join(lines)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("help", "-h", "--help"):
        print(__doc__)
        return 0
    path = pathlib.Path(argv[0]) if argv else DEFAULT_REGISTRY
    rules = load(path)
    errors, warnings = lint(rules, path.resolve().parent)
    print(summary(rules))
    print()
    for f in errors:
        print(f"ERROR {f.code} {f.message}")
    for f in warnings:
        print(f"WARN  {f.code} {f.message}")
    conflicts = sum(1 for f in errors if f.code == "CONFLICT")
    print(f"lint: {len(rules)} rules, {len(errors)} errors ({conflicts} CONFLICT), "
          f"{len(warnings)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
