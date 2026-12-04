#!/usr/bin/env python3
"""advisor-readonly: pre-tool guard for Klaudia's advisors (Klaudiusz, Klaus, Krystian).

A PreToolUse hook wired into advisor subagents that only have Bash for
*reading*. It reads the hook input JSON on stdin, takes the Bash command from
tool_input.command, and exits 2 with a reason on stderr when the command would
write anywhere (GitLab API writes, git mutations, network writes, rm outside
/tmp). Compose a command with &&/||/;/|/newline and one write segment is enough
to block the whole thing. `git worktree add --detach`, plain reads, and read
lookalikes (grep, git log, glab api GET) pass.

This is defense in depth, not a full sandbox: a command buried in an opaque
interpreter (e.g. `python3 -c` that shells out) can still slip through. It is
meant to catch the typical and accidental writes, not a determined attacker.

Written in Python (not shell) for robust quoting and tokenisation.
"""
import json
import os
import re
import shlex
import sys

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
GIT_BLOCK = {"push", "commit", "checkout", "switch", "reset", "add", "rebase",
             "cherry-pick", "merge", "clean", "rm", "mv", "am", "apply", "restore"}
GLAB_API_WRITE_FLAGS = ("-f", "-F", "--field", "--raw-field", "--input")
GLAB_OBJ_WRITE = ("create", "note", "merge", "close", "reopen", "update", "approve")
NET_WRITE_FLAGS = (
    "-d", "-F", "-T",
    "--data", "--data-binary", "--data-urlencode", "--data-raw", "--data-ascii",
    "--form", "--json", "--upload-file", "--post-data", "--post-file",
)
PREFIX_CMDS = ("time", "nohup", "command", "exec", "sudo", "xargs")

METHD_RE = re.compile(r"(?:-X\s*|--method\s*|--method=|--request\s*|--request=)([A-Za-z]+)", re.I)
GIT_GLOBAL_OPT = ("--no-pager", "--bare")
GIT_GLOBAL_ARG = ("-C", "-c", "-P")


def _log(msg):
    print(msg, file=sys.stderr)


def split_top(cmd):
    parts, cur = [], []
    quote = None
    n = len(cmd)
    i = 0
    while i < n:
        c = cmd[i]
        if quote:
            cur.append(c)
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            cur.append(c)
            i += 1
            continue
        sep = next((s for s in ("&&", "||", ";", "|", "\n") if cmd.startswith(s, i)), None)
        if sep:
            if "".join(cur).strip():
                parts.append("".join(cur))
            cur = []
            i += len(sep)
            continue
        cur.append(c)
        i += 1
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def _strip_var_assignments(s):
    while True:
        m = re.match(r"\s*[A-Za-z_][A-Za-z0-9_]*=[^ \t;|&]*", s)
        if not m:
            break
        s = s[m.end():].lstrip()
    return s


def strip_prefixes(s):
    """Drop leading shell noise: ( { !  env A=1  A=1  time nohup command exec sudo xargs."""
    s = s.lstrip()
    while s and s[0] in "({!":
        s = s[1:].lstrip()
        s = s.rstrip()
        while s and s[-1] in ")}":
            s = s[:-1].rstrip()
    while True:
        m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)(?=\s|$|\()", s)
        if not m:
            break
        w = m.group(1).lower()
        rest = s[m.end():].lstrip()
        if w == "env":
            s = _strip_var_assignments(rest)
            continue
        if w in PREFIX_CMDS:
            s = rest
            continue
        break
    return _strip_var_assignments(s)


def _method_write(s):
    for mm in METHD_RE.finditer(s):
        if mm.group(1).upper() in WRITE_METHODS:
            return True
    return False


def _glab_classify(s):
    if _method_write(s):
        return "metoda zapisu (glab)"
    if re.search(r"\bapi\b", s):
        for f in GLAB_API_WRITE_FLAGS:
            if re.search(rf"(?<!\w){re.escape(f)}(?!\w)", s):
                return f"glab api z {f} (payload)"
    for sub in GLAB_OBJ_WRITE:
        if re.search(rf"\b(?:mr|issue)(?:\s+|-|\.){sub}\b", s, re.I):
            return f"glab mr/issue {sub}"
    return None


def _git_subcommand(s):
    toks = s.split()
    i = 1
    while i < len(toks):
        a = toks[i]
        if a in GIT_GLOBAL_ARG:
            i += 2
            continue
        if a in GIT_GLOBAL_OPT or a.startswith("--git-dir=") or a.startswith("--work-tree="):
            i += 1
            continue
        break
    return toks[i] if i < len(toks) else ""


def _git_classify(s):
    sub = _git_subcommand(s)
    if not sub:
        return None
    toks = s.split()
    if sub in GIT_BLOCK:
        return f"git {sub}"
    if sub == "worktree":
        if "remove" in toks or "prune" in toks:
            return "git worktree remove/prune"
        return None
    if sub == "branch":
        if "-D" in toks or "-d" in toks:
            return "git branch -d/-D"
        return None
    if sub == "stash":
        if any(x in toks for x in ("drop", "clear", "pop", "apply")):
            return "git stash drop/clear/pop/apply"
        return None
    if sub == "tag":
        if "-d" in toks or "--delete" in toks:
            return "git tag -d"
        return None
    return None


def _net_classify(s):
    if _method_write(s):
        return "curl/http z metodą zapisu"
    for f in NET_WRITE_FLAGS:
        if re.search(rf"(^|\s){re.escape(f)}(?=\s|=|$)", s):
            return f"curl/http z {f}"
    return None


def _rm_classify(s):
    try:
        toks = shlex.split(s)
    except ValueError:
        toks = s.split()
    flags = [t for t in toks[1:] if t.startswith("-")]
    paths = [t for t in toks[1:] if not t.startswith("-")]
    destructive = any(
        re.search(r"[rf]", f.lstrip("-"))
        for f in flags
        if not f.startswith("--")
    ) or any(f in ("--recursive", "--force") for f in flags)
    if not destructive:
        return None
    tmpdirs = {"/tmp"}
    if os.environ.get("TMPDIR"):
        tmpdirs.add(os.path.abspath(os.environ["TMPDIR"]))
    for p in paths:
        if not p:
            continue
        ap = os.path.abspath(os.path.expandvars(os.path.expanduser(p))).rstrip("/") or "/"
        if not any(ap == t.rstrip("/") or ap.startswith(t.rstrip("/") + "/") for t in tmpdirs):
            return f"rm -r/-f poza /tmp i $TMPDIR: {p}"
    return None


def _track_classify(s):
    try:
        toks = shlex.split(s)
    except ValueError:
        toks = s.split()
    if not any(t.endswith("track.py") for t in toks):
        return None
    if "--apply" in toks:
        return "track.py --apply (zapis do trackera)"
    return None


def _classify(s):
    r = _track_classify(s)
    if r:
        return r
    if re.match(r"^git(?:\s|$)", s, re.I):
        return _git_classify(s)
    if re.match(r"^glab(?:\s|$)", s, re.I):
        return _glab_classify(s)
    if re.match(r"^(?:curl|http|wget)(?:\s|$)", s, re.I):
        return _net_classify(s)
    if re.match(r"^rm(?:\s|$)", s):
        return _rm_classify(s)
    return None


_SHELL_CMD = re.compile(r"^(?:bash|sh|zsh|dash|ksh)(?:\s|$)", re.I)


def _scan(s):
    """Recursively unwrap shell wrappers and command substitutions."""
    s = strip_prefixes(s)
    if not s:
        return None
    if _SHELL_CMD.match(s):
        # bash -c "..." -> the quoted inner command is what matters
        cm = re.search(r"-c\s+[\"'](.*?)[\"']\s*$", s, re.DOTALL)
        if cm:
            return _scan(cm.group(1))
    for inner in re.findall(r"\$\(([^)]*)\)", s, re.DOTALL):
        r = _scan(inner)
        if r:
            return r
    for inner in re.findall(r"`([^`]*)`", s, re.DOTALL):
        r = _scan(inner)
        if r:
            return r
    return _classify(s)


def blocked_reason(cmd):
    for seg in split_top(cmd):
        seg = seg.strip()
        if not seg:
            continue
        r = _scan(seg)
        if r:
            return f"{r} (segment: {seg[:120]})"
    return None


def main():
    try:
        data = json.loads(sys.stdin.read())
    except json.JSONDecodeError:
        return 0
    cmd = (data.get("tool_input") or {}).get("command", "")
    if not cmd:
        return 0
    reason = blocked_reason(cmd)
    if not reason:
        return 0
    _log(f"advisor-readonly: ZABLOKOWANE ({reason})")
    _log(f"  komenda: {cmd}")
    _log("  Doradca jest tylko-do-odczytu. Zapis do trackera idzie przez "
         "track.py --apply po suchej próbie; do zbadania repo podaj komendę odczytu.")
    return 2


if __name__ == "__main__":
    sys.exit(main())
