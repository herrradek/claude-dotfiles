#!/usr/bin/env python3
"""Tests for loop/precheck.py: exit codes per signal, STOP file and caps, using temp dirs and a fake crew.sh."""
import datetime as dt
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "loop"))

import precheck  # noqa: E402

NOW = dt.datetime(2026, 12, 5, 23, 0, tzinfo=dt.timezone.utc)


class Env:
    def __init__(self, tmp):
        self.cfg, self.cache = tmp / "cfg", tmp / "cache"
        self.show, self.skills = tmp / "show", tmp / "skills"
        for d in (self.cfg, self.cache, self.show, self.skills):
            d.mkdir()
        self.crew = tmp / "crew.sh"
        self.set_crew("")
        self.needs = tmp / "needs.json"
        self.backlog = tmp / "backlog.md"
        self.extra = {}
        self.write_env()

    def set_crew(self, out, code=0):
        self.crew.write_text(f"#!/bin/sh\ncat <<'EOF'\n{out}\nEOF\nexit {code}\n")
        self.crew.chmod(0o755)

    def write_env(self, **kw):
        self.extra.update(kw)
        vals = {"CREW_SH": self.crew, "SHOW_DIR": self.show, "NEEDS_FILE": self.needs,
                "BACKLOG_FILE": self.backlog, "SKILL_DIRS": self.skills, "STOP_FILE": self.cfg / "loop.STOP",
                **self.extra}
        (self.cfg / "loop.env").write_text("".join(f"{k}={v}\n" for k, v in vals.items()))

    def run(self, now=NOW):
        return precheck.check(self.cfg, self.cache, now=now)

    def record(self, progress=True, now=NOW):
        precheck.record(self.cfg, self.cache, progress=progress, now=now)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def code_reasons(res):
    code, out = res
    return code, [r["signal"] for r in out["reasons"]]


def test_no_signal_exits_10(env):
    assert code_reasons(env.run()) == (10, [])


def test_stop_file_exits_20_first(env):
    (env.cfg / "loop.STOP").write_text("")
    env.set_crew("%1 agent-a done opencode 5% title")
    code, out = env.run()
    assert code == 20 and out["reasons"][0]["signal"] == "stop_file"


def test_crew_done_agent_wakes(env):
    env.set_crew("w1-1  c-3po  done  opencode  12% [oc] 1.0")
    code, out = env.run()
    assert code == 0 and out["reasons"][0]["signal"] == "crew" and "c-3po" in out["reasons"][0]["detail"]


def test_crew_blocked_agent_wakes_working_does_not(env):
    env.set_crew("w1-1  a  working  opencode  12% t\nw1-2  b  blocked  codex  3% t")
    code, out = env.run()
    assert code == 0 and "b" in out["reasons"][0]["detail"] and "a" not in out["reasons"][0]["detail"].split(",")


def test_crew_working_only_is_idle(env):
    env.set_crew("w1-1  a  working  opencode  12% t")
    assert env.run()[0] == 10


def test_crew_failure_is_reported_but_does_not_wake(env):
    env.set_crew("", code=1)
    code, out = env.run()
    assert code == 10 and out["warnings"] and "crew.sh" in out["warnings"][0]


def test_new_show_exit_wakes_and_is_consumed_by_record(env):
    log = env.show / "pytest-run.log"
    log.write_text("start\n[show] exit=1\n")
    code, out = env.run()
    assert code == 0 and out["reasons"][0]["signal"] == "show_exit" and "exit=1" in out["reasons"][0]["detail"]
    env.record()
    assert env.run()[0] == 10
    log.write_text("start\n[show] exit=0\n")
    os.utime(log, (NOW.timestamp() + 60, NOW.timestamp() + 60))
    assert env.run()[0] == 0


def test_running_show_log_without_exit_line_is_ignored(env):
    (env.show / "job.log").write_text("still going\n")
    assert env.run()[0] == 10


def test_needs_change_wakes_after_record(env):
    env.needs.write_text(json.dumps([{"id": 1, "text": "approve", "level": "now", "done": False}]))
    assert code_reasons(env.run()) == (0, ["needs_changed"])
    env.record()
    assert env.run()[0] == 10
    env.needs.write_text(json.dumps([{"id": 1, "text": "approve", "level": "now", "done": True}]))
    assert code_reasons(env.run()) == (0, ["needs_changed"])


def test_missing_needs_file_is_not_a_signal(env):
    assert env.run()[0] == 10


def test_open_backlog_unit_wakes_checked_ones_do_not(env):
    env.backlog.write_text("- [x] done unit\n- [ ] open unit A\n  - [ ] indented open B\n")
    code, out = env.run()
    assert code == 0 and out["reasons"][0]["signal"] == "backlog" and out["reasons"][0]["detail"] == "2 open"
    env.backlog.write_text("- [x] done unit\n")
    assert env.run()[0] == 10


def test_skill_file_newer_than_last_tick_wakes(env):
    env.record(now=NOW)
    f = env.skills / "SKILL.md"
    f.write_text("x")
    os.utime(f, (NOW.timestamp() + 30, NOW.timestamp() + 30))
    code, out = env.run(now=NOW + dt.timedelta(minutes=5))
    assert code == 0 and out["reasons"][0]["signal"] == "skills_newer" and "SKILL.md" in out["reasons"][0]["detail"]


def test_skill_file_older_than_last_tick_is_quiet(env):
    f = env.skills / "SKILL.md"
    f.write_text("x")
    os.utime(f, (NOW.timestamp() - 600, NOW.timestamp() - 600))
    env.record(now=NOW)
    assert env.run(now=NOW + dt.timedelta(minutes=5))[0] == 10


def test_skills_signal_off_before_first_tick(env):
    (env.skills / "SKILL.md").write_text("x")
    assert env.run()[0] == 10


def test_daily_tick_cap_stops(env):
    env.write_env(MAX_TICKS_PER_DAY=2)
    env.backlog.write_text("- [ ] work\n")
    env.record()
    env.record()
    code, out = env.run()
    assert code == 20 and out["reasons"][0]["signal"] == "cap_ticks"


def test_tick_cap_resets_next_day(env):
    env.write_env(MAX_TICKS_PER_DAY=1, MAX_ACTIVE_HOURS=100)
    env.backlog.write_text("- [ ] work\n")
    env.record()
    assert env.run()[0] == 20
    assert env.run(now=NOW + dt.timedelta(days=1))[0] == 0


def test_no_progress_cap_stops_and_progress_resets(env):
    env.write_env(MAX_NO_PROGRESS=2)
    env.record(progress=False)
    env.record(progress=True)
    env.record(progress=False)
    assert env.run()[0] == 10
    env.record(progress=False)
    code, out = env.run()
    assert code == 20 and out["reasons"][0]["signal"] == "cap_no_progress"


def test_active_hours_cap_stops(env):
    env.write_env(MAX_ACTIVE_HOURS=8)
    env.record(now=NOW)
    assert env.run(now=NOW + dt.timedelta(hours=7))[0] == 10
    code, out = env.run(now=NOW + dt.timedelta(hours=9))
    assert code == 20 and out["reasons"][0]["signal"] == "cap_active_hours"


def test_codex_usage_ceiling_stops(env):
    env.write_env(CODEX_USAGE_USED=80, CODEX_USAGE_CEILING=80)
    code, out = env.run()
    assert code == 20 and out["reasons"][0]["signal"] == "cap_codex_usage"


def test_codex_below_ceiling_and_claude_note_echoed(env):
    env.write_env(CODEX_USAGE_USED=10, CODEX_USAGE_CEILING=80, CLAUDE_USAGE_NOTE="weekly 40%")
    code, out = env.run()
    assert code == 10 and out["claude_usage_note"] == "weekly 40%"


def test_bad_config_value_stops_with_clear_reason(env):
    env.write_env(MAX_TICKS_PER_DAY="many")
    code, out = env.run()
    assert code == 20 and out["reasons"][0]["signal"] == "bad_config" and "MAX_TICKS_PER_DAY" in out["reasons"][0]["detail"]


def test_missing_env_file_uses_defaults(tmp_path):
    cfg, cache = tmp_path / "c", tmp_path / "k"
    cfg.mkdir(), cache.mkdir()
    cfg_env = tmp_path / "x"
    code, out = precheck.check(cfg, cache, now=NOW, overrides={"CREW_SH": str(cfg_env), "SHOW_DIR": str(tmp_path / "none"),
                                                              "NEEDS_FILE": str(tmp_path / "n"), "BACKLOG_FILE": str(tmp_path / "b"),
                                                              "SKILL_DIRS": ""})
    assert code in (10, 20)


def test_cli_prints_one_json_line_and_returns_code(env, capsys):
    env.backlog.write_text("- [ ] x\n")
    rc = precheck.main(["--config-dir", str(env.cfg), "--cache-dir", str(env.cache), "check"])
    out = capsys.readouterr().out.strip().splitlines()
    assert rc == 0 and len(out) == 1 and json.loads(out[0])["exit"] == 0


def test_cli_record_and_reset(env, capsys):
    base = ["--config-dir", str(env.cfg), "--cache-dir", str(env.cache)]
    assert precheck.main(base + ["record", "--no-progress"]) == 0
    state = json.loads((env.cache / "loop-state.json").read_text())
    assert state["ticks_today"] == 1 and state["no_progress"] == 1
    assert precheck.main(base + ["reset"]) == 0
    assert not (env.cache / "loop-state.json").exists()


def test_cli_help_and_bare_call(capsys):
    assert precheck.main(["help"]) == 0
    assert "exit 10" in capsys.readouterr().out
    assert precheck.main([]) == 0
