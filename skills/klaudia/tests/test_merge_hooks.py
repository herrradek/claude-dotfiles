"""Tests for tools/merge_hooks.py (installer settings.json merge)."""
import json
import pathlib
import subprocess
import sys

TOOL = pathlib.Path(__file__).resolve().parents[1] / "tools" / "merge_hooks.py"
BASH = json.dumps({"event": "PreToolUse", "matcher": "Bash", "command": "python3 /x/hooks/guard_a.py", "timeout": 30})
AGENT = json.dumps({"event": "PreToolUse", "matcher": "Agent|Task", "command": "python3 /x/hooks/guard_b.py"})


def run(path, *extra):
    p = subprocess.run([sys.executable, "-I", str(TOOL), str(path), *extra], capture_output=True, text=True)
    return p.returncode, p.stdout.strip()


def commands(path):
    data = json.loads(path.read_text())
    return [h["command"] for e in data["hooks"]["PreToolUse"] for h in e["hooks"]]


def test_creates_settings_with_both_hooks_and_is_idempotent(tmp_path):
    s = tmp_path / "settings.json"
    assert run(s, "--hook", BASH, "--hook", AGENT) == (0, "changed")
    assert commands(s) == ["python3 /x/hooks/guard_a.py", "python3 /x/hooks/guard_b.py"]
    entry = json.loads(s.read_text())["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "Bash" and entry["hooks"][0]["timeout"] == 30
    assert run(s, "--hook", BASH, "--hook", AGENT) == (0, "unchanged")
    assert not list(tmp_path.glob("settings.json.bak-*"))


def test_older_entry_with_another_path_is_not_duplicated(tmp_path):
    s = tmp_path / "settings.json"
    s.write_text(json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /old/place/guard_a.py"}]}]}}))
    assert run(s, "--hook", BASH, "--hook", AGENT)[1] == "changed"
    assert commands(s) == ["python3 /old/place/guard_a.py", "python3 /x/hooks/guard_b.py"]


def test_keeps_foreign_entries_and_backs_up(tmp_path):
    s = tmp_path / "settings.json"
    s.write_text(json.dumps({"model": "x", "hooks": {"Stop": [{"hooks": [{"command": "/s.sh"}]}]}}))
    assert run(s, "--hook", BASH)[1] == "changed"
    data = json.loads(s.read_text())
    assert data["model"] == "x" and data["hooks"]["Stop"][0]["hooks"][0]["command"] == "/s.sh"
    assert len(list(tmp_path.glob("settings.json.bak-*"))) == 1


def test_dry_run_writes_nothing(tmp_path):
    s = tmp_path / "settings.json"
    assert run(s, "--hook", BASH, "--dry-run") == (0, "would change")
    assert not s.exists()


def test_no_hook_given_changes_nothing(tmp_path):
    s = tmp_path / "settings.json"
    assert run(s) == (0, "unchanged")
    assert not s.exists()


def test_invalid_json_aborts_without_touching_file(tmp_path):
    s = tmp_path / "settings.json"
    s.write_text("{nope")
    assert run(s, "--hook", BASH)[0] == 2
    assert s.read_text() == "{nope"


def test_bad_hook_spec_is_refused(tmp_path):
    s = tmp_path / "settings.json"
    assert run(s, "--hook", "{not json")[0] == 2
    assert run(s, "--hook", json.dumps({"event": "PreToolUse"}))[0] == 2
    assert not s.exists()
