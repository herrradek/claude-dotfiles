#!/usr/bin/env python3
"""Build one crew agent's OpenCode config from opencode/crew.json (called by crew.sh oc_spawn).

OpenCode applies permission rules in order and the LAST matching rule wins (opencode.ai/docs/permissions).
In the object form, key order is rule order, so every rule this script adds is appended at the end
(an existing key is removed first: assigning to it would keep its old position).

- Settings: crew.json names the owner's gateway, model and paths as ${KEY} placeholders (SETTINGS below),
  in rule keys and string values alike. They are filled from `settings` (the CLI reads them from the
  environment, which crew.sh sets from crew.env). Key order is kept, so rule order does not change.
  A placeholder without a value is an error: silently dropping a deny rule would widen the sandbox.
  A value that is exactly "${CREW_CTX_WINDOW}" becomes an integer.
- Docker: crew.json writes the allowed mount as @WORKTREE@. It is replaced by the agent's own worktree
  when crew.sh passes one (worktrees matching CREW_REPO_GLOB only); otherwise every rule naming @WORKTREE@ is dropped,
  so `docker *` deny covers all docker runs.
- Implementer: may edit its own .work/<name>/ folder on top of crew.json.
- Reviewer (--review): crew-review.json replaces `edit` (deny all, then own .work/<name>/ only),
  appends its bash denies (git writes, shell file writers) and appends its other tool keys as they are
  (OpenCode-native tool denies); a "*" key there is refused.
- Tools: crew.json starts its permissions with "*": "deny" (allowlist), so a tool without its own key is
  refused and hidden, e.g. OpenCode v2's execute/automation_*/opencode_* tools.
- --web: webfetch allowed.

CLI: crew_oc_config.py <crew.json> <out.json> <name> <web 0|1> <review 0|1> <worktree or ""> [crew-review.json]
     with HOME and the CREW_* keys of SETTINGS in the environment
"""
import copy
import json
import os
import re
import sys

WORKTREE = "@WORKTREE@"
SETTINGS = ("HOME", "CREW_BASE_URL", "CREW_API_KEY_FILE", "CREW_MODEL", "CREW_CTX_WINDOW", "CREW_WORK_ROOT",
            "CREW_MAIN_REPO")
PATH_SETTINGS = ("HOME", "CREW_WORK_ROOT", "CREW_MAIN_REPO")   # go into permission patterns: plain paths only
_SAFE_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
_PLACEHOLDER = re.compile(r"\$\{([A-Z_]+)\}")


def check_worktree(path):
    """Only a plain absolute path may go into a pattern: no wildcards, spaces, quotes, `~`, `$` or `..`."""
    if not _SAFE_PATH.fullmatch(path or "") or ".." in path.split("/"):
        raise ValueError(f"unsafe worktree path for a docker rule: {path!r}")
    return path.rstrip("/")


def check_settings(settings):
    """Every setting present and non-empty; path settings plain absolute paths (no wildcard, `~`, `$`, `..`)."""
    missing = [k for k in SETTINGS if not (settings or {}).get(k)]
    if missing:
        raise ValueError(f"missing settings: {' '.join(missing)}")
    for key in PATH_SETTINGS:
        if not _SAFE_PATH.fullmatch(settings[key]) or ".." in settings[key].split("/"):
            raise ValueError(f"unsafe path in {key}: {settings[key]!r}")
    if not str(settings["CREW_CTX_WINDOW"]).isdigit():
        raise ValueError(f"CREW_CTX_WINDOW is not an integer: {settings['CREW_CTX_WINDOW']!r}")
    return {k: str(settings[k]).rstrip("/") if k in PATH_SETTINGS else str(settings[k]) for k in SETTINGS}


def _fill(text, settings):
    def one(m):
        if m.group(1) not in settings:
            raise ValueError(f"unknown placeholder ${{{m.group(1)}}} in crew.json")
        return settings[m.group(1)]
    return _PLACEHOLDER.sub(one, text)


def fill_placeholders(node, settings):
    """New tree with ${KEY} filled in every dict key and string value (key order kept)."""
    if isinstance(node, dict):
        return {_fill(k, settings): fill_placeholders(v, settings) for k, v in node.items()}
    if isinstance(node, list):
        return [fill_placeholders(v, settings) for v in node]
    if node == "${CREW_CTX_WINDOW}":
        return int(settings["CREW_CTX_WINDOW"])
    if isinstance(node, str):
        return _fill(node, settings)
    return node


def _append(rules, key, value):
    rules.pop(key, None)
    rules[key] = value


def _substitute(rules, worktree):
    out = {}
    for key, value in rules.items():
        if WORKTREE not in key:
            out[key] = value
        elif worktree:
            out[key.replace(WORKTREE, worktree)] = value
    return out


def build(base, name, worktree=None, review=False, web=False, review_overlay=None, settings=None):
    values = check_settings(settings)
    cfg = fill_placeholders(copy.deepcopy(base), values)
    perm = cfg["permission"]
    wt = check_worktree(worktree) if worktree else None
    if isinstance(perm.get("bash"), dict):
        perm["bash"] = _substitute(perm["bash"], wt)
    if review and not isinstance(perm.get("bash"), dict):
        perm["bash"] = {"*": perm.get("bash", "ask")}
    if not isinstance(perm.get("edit"), dict):
        perm["edit"] = {"*": perm.get("edit", "ask")}
    own = f"{values['CREW_WORK_ROOT']}/{name}/*"
    if review:
        overlay = (review_overlay or {}).get("permission", {})
        perm["edit"] = dict(overlay.get("edit", {"*": "deny"}))
        for key, value in overlay.get("bash", {}).items():
            _append(perm["bash"], key, value)
        for key, value in overlay.items():   # other tool keys (OpenCode-native tool denies) as they are
            if key in ("edit", "bash"):
                continue
            if key == "*":
                raise ValueError('reviewer overlay may not set "*": appended last it would deny every tool')
            _append(perm, key, value)
    _append(perm["edit"], own, "allow")
    if web:
        perm["webfetch"] = "allow"
    return cfg


def main(argv):
    if len(argv) not in (7, 8):
        print(__doc__, file=sys.stderr)
        return 2
    src, dst, name, web, review, worktree = argv[1:7]
    overlay = None
    if review == "1":
        if len(argv) != 8:
            print("crew_oc_config: --review needs crew-review.json", file=sys.stderr)
            return 2
        with open(argv[7]) as fh:
            overlay = json.load(fh)
    with open(src) as fh:
        base = json.load(fh)
    try:
        settings = {k: os.environ.get(k, "") for k in SETTINGS}
        cfg = build(base, name, worktree or None, review == "1", web == "1", overlay, settings)
    except ValueError as exc:
        print(f"crew_oc_config: {exc}", file=sys.stderr)
        return 1
    with open(dst, "w") as fh:
        json.dump(cfg, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
