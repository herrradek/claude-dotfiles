#!/usr/bin/env python3
"""Subprocess tests for the advisor read-only hook.

The hook receives the PreToolUse JSON on stdin and must exit 2 (with a reason
on stderr) for any command that writes, and 0 for reads. We invoke it exactly
as Claude Code does: feed JSON on stdin, check the exit code.
"""
import json
import pathlib
import subprocess
import sys
import tempfile

import pytest

import os

# The hook lives next to the advisor agents (~/.claude/agents/hooks/), or in
# agents/hooks/ of this export. ADVISOR_HOOK overrides both.
_CANDIDATES = [pathlib.Path.home() / ".claude" / "agents" / "hooks" / "advisor-readonly.py"]
_parents = pathlib.Path(__file__).resolve().parents
if len(_parents) > 3:
    _CANDIDATES.append(_parents[3] / "agents" / "hooks" / "advisor-readonly.py")
HOOK = pathlib.Path(os.environ.get(
    "ADVISOR_HOOK",
    next((c for c in _CANDIDATES if c.exists()), _CANDIDATES[0])))

if not HOOK.exists():
    pytest.skip(f"advisor read-only hook not installed: {HOOK}", allow_module_level=True)


def run_hook(cmd):
    payload = json.dumps({"tool_input": {"command": cmd}})
    # macOS always sets TMPDIR, Linux usually does not; pin it so "$TMPDIR/..." cases mean the same on both
    env = {**os.environ, "TMPDIR": os.environ.get("TMPDIR") or tempfile.gettempdir()}
    p = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, env=env)
    return p.returncode, p.stderr


BLOCKED = [
    "glab api projects/1/merge_requests -f state=opened",
    "glab api --field state=closed projects/1/issues?iid=5",
    "glab api projects/1/merge_requests/12/notes --input -",
    "glab api -X POST projects/1/issues --input -",
    "glab api --method PUT projects/1/merge_requests/12",
    "glab mr create --title t",
    "glab mr note 12 -m hi",
    "glab mr merge 12",
    "glab mr close 12",
    "glab issue update 5 --add-label done",
    "glab issue approve 5",
    "git push origin main",
    "git commit -am x",
    "git checkout main",
    "git switch feature",
    "git reset --hard HEAD~1",
    "git worktree prune",
    "git worktree remove /tmp/other",
    "git branch -D old",
    "git branch -d old",
    "git stash drop",
    "git stash clear",
    "curl -X POST -d x http://h",
    "curl --data 'a=b' http://h",
    "rm -rf /srv/widget/tmp",
    "git -C /x push origin main",
    "git --no-pager -C . checkout main",
    "glab api projects/1/issues --method=POST",
    "glab api projects/1/issues -XPOST",
    "glab api projects/1/issues --request POST",
    "bash -c \"git push\"",
    "(git push)",
    "env A=1 git push",
    "echo $(glab mr merge 3)",
    "curl -F file=@x https://h",
    "curl --json {} https://h",
    "curl -T notes.md https://h",
    "curl --upload-file x https://h",
    "curl --data-binary @x https://h",
    # review fixes: track.py --apply, extra git writes
    "python3 ~/.claude/skills/klaudia/track.py note example mr:12 --body-file f --apply",
    "track.py note example mr:12 --body-file f --apply",
    "python3 track.py issue example --title X --body-file f --apply",
    "git add .",
    "git rebase origin/main",
    "git cherry-pick abc",
    "git merge origin/feature",
    "git clean -fd",
    "git rm README",
    "git mv a.txt b.txt",
    "git am x.patch",
    "git apply x.patch",
    "git restore .",
    "git tag -d v1",
    "git stash pop",
    "git stash apply",
]


@pytest.mark.parametrize("cmd", BLOCKED, ids=lambda c: c[:40])
def test_blocked(cmd):
    rc, err = run_hook(cmd)
    assert rc == 2, f"expected block for: {cmd}\nstderr: {err}"
    assert "ZABLOKOWANE" in err


PASSED = [
    "glab api projects/1/merge_requests?state=opened",
    "glab api -X GET projects/1",
    "git log --format=%cI -1",
    "git diff",
    "git status --short",
    "git worktree add --detach /tmp/agent-abc123 abc123",
    "git log --oneline -5",
    "rm -rf /tmp/scratch/cleanup",
    "ls -la ~/.claude/agents",
    "grep -rn approval projects/example.md",
    "grep -rn \"git push\" .",
    "git -C /x log --oneline -5",
    "glab api \"projects/1/merge_requests?state=opened\"",
    "cat notes.md | head",
    # review fixes: track.py dry-run passes; git reads / merge-base / $TMPDIR rm pass
    "python3 track.py note example mr:12 --body-file f",
    "track.py help",
    "git merge-base --is-ancestor a b",
    "git worktree list",
    "git fetch origin",
    "git show --stat HEAD",
    "git blame file",
    "git rev-list --count main",
    'rm -rf "$TMPDIR/scratch"',
]


@pytest.mark.parametrize("cmd", PASSED, ids=lambda c: c[:40])
def test_passed(cmd):
    rc, err = run_hook(cmd)
    assert rc == 0, f"expected pass for: {cmd}\nstderr: {err}"


def test_compound_any_write_blocks_whole():
    rc, err = run_hook("git log -1 && glab mr merge 12 && git status")
    assert rc == 2
    assert "glab mr/issue merge" in err


def test_compound_with_pipe_is_classified_per_segment():
    rc, err = run_hook("glab api -X POST projects/1 --input - | python3 -m json.tool")
    assert rc == 2


def test_compound_all_reads_pass():
    rc, err = run_hook("git log --format=%cI -1 && glab api projects/1/notes")
    assert rc == 0
