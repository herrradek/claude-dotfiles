#!/usr/bin/env python3
"""Tests for metrics/levelup.py: one fixture per metric, GitLab HTML (a login page) -> brak danych.
No network, no real home dir: every source is a path or a fake api callable."""
import datetime as dt
import json
import pathlib
import re
import sys

import pytest

MOD = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD / "metrics"))
sys.path.insert(0, str(MOD))
import gl  # noqa: E402
import levelup  # noqa: E402

NOW = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=dt.timezone.utc)
CFG = {"gitlab_host": "gitlab.example.com", "gitlab_project": "acme/widget", "repo_path": ".",
       "levelup_user": "alice"}


def iso(days_ago, hours=0):
    return (NOW - dt.timedelta(days=days_ago, hours=hours)).isoformat()


# --- rules ------------------------------------------------------------------
def test_rules_mechanical_ratio_counts_hook_config_check(tmp_path):
    reg = tmp_path / "registry.yaml"
    rules = [{"id": f"R-{i}", "enforcement": e} for i, e in
             enumerate(["hook", "config", "check", "prose", "prose"])]
    reg.write_text("# comment\n" + json.dumps({"version": 1, "rules": rules}))
    m = levelup.rules_enforced(reg, NOW)
    assert m["value"] == pytest.approx(0.6)
    assert m["detail"] == {"enforced": 3, "total": 5}
    assert m["display"] == "60% (3/5)"
    assert m["source"].endswith("registry.yaml")


def test_rules_missing_registry_is_brak_danych(tmp_path):
    m = levelup.rules_enforced(tmp_path / "none.yaml", NOW)
    assert m["value"] is None and m["display"] == "brak danych" and m["reason"]


# --- review eval ------------------------------------------------------------
def result(reviewer, recall, pass_k, graded=3, trials=3):
    return {"reviewer": reviewer, "batch": "b", "overall": {"recall": recall, "pass_k": pass_k,
                                                            "trials": trials, "graded": graded}}


def test_review_takes_latest_file_per_reviewer(tmp_path):
    res, cases = make_batch(tmp_path, "a", "old", ["c1", "c2"], ["c1", "c2"], 1, 0.1, 0.0)
    (res / "2026-12-01-a.json").write_text((res / "2026-12-05-a.json").read_text())
    make_batch(tmp_path, "a", "new", ["c1", "c2"], ["c1", "c2"], 1, 0.5, 0.25)
    make_batch(tmp_path, "b", "bb", ["c1", "c2"], ["c1", "c2"], 1, 0.4, 0.5)
    recall, pass3 = levelup.review_eval(res, NOW, cases_dir=cases)
    assert recall["value"] == 0.5 and recall["detail"]["best"] == "a"
    assert recall["detail"]["per_reviewer"] == {"a": 0.5, "b": 0.4}
    assert pass3["value"] == 0.5 and pass3["detail"]["best"] == "b"


def test_review_no_graded_results_is_brak_danych(tmp_path):
    (tmp_path / "2026-12-04-c.json").write_text(json.dumps(result("c", None, None, graded=0)))
    recall, pass3 = levelup.review_eval(tmp_path, NOW, cases_dir=tmp_path / "nocases")
    assert recall["value"] is None and pass3["value"] is None and recall["reason"]


def test_review_missing_dir(tmp_path):
    recall, _ = levelup.review_eval(tmp_path / "none", NOW)
    assert recall["value"] is None



# --- review eval: only complete batches ---------------------------------------
def make_batch(tmp_path, reviewer, batch, case_ids, done, trials, recall=0.5, pass_k=0.25):
    """Result file + runs/<batch>/<reviewer>/<case>/trial-N/meta.json; `done` = case ids with ok trials."""
    res = tmp_path / "results"
    res.mkdir(exist_ok=True)
    (res / f"2026-12-05-{reviewer}.json").write_text(json.dumps(
        {"reviewer": reviewer, "batch": batch,
         "overall": {"recall": recall, "pass_k": pass_k, "trials": 1, "graded": 1}}))
    for cid in case_ids:
        for n in range(1, trials + 1):
            d = res / "runs" / batch / reviewer / cid / f"trial-{n}"
            d.mkdir(parents=True)
            status = "ok" if cid in done else "error"
            (d / "meta.json").write_text(json.dumps({"case": cid, "trial": n, "status": status,
                                                      "batch": batch, "reviewer": reviewer}))
    cases = tmp_path / "cases"
    cases.mkdir(exist_ok=True)
    for cid in ("c1", "c2"):
        (cases / f"{cid}.json").write_text("{}")
    return res, cases


def test_review_incomplete_batch_is_brak_danych_with_x_of_y(tmp_path):
    res, cases = make_batch(tmp_path, "codex", "smoke", ["c1"], ["c1"], 3)
    recall, pass3 = levelup.review_eval(res, NOW, cases_dir=cases)
    for m in (recall, pass3):
        assert m["value"] is None and m["display"] == "brak danych"
        assert "niepełna partia: 3/6 prób" in m["reason"]


def test_review_failed_trials_do_not_count_as_complete(tmp_path):
    res, cases = make_batch(tmp_path, "codex", "b", ["c1", "c2"], ["c1"], 2)
    recall, _ = levelup.review_eval(res, NOW, cases_dir=cases)
    assert recall["value"] is None and "niepełna partia: 2/4 prób" in recall["reason"]


def test_review_complete_batch_shows_value_with_n_per_reviewer(tmp_path):
    res, cases = make_batch(tmp_path, "codex", "full", ["c1", "c2"], ["c1", "c2"], 3, 0.8, 0.5)
    make_batch(tmp_path, "opencode", "smoke", ["c1"], ["c1"], 1, 1.0, 1.0)
    recall, pass3 = levelup.review_eval(res, NOW, cases_dir=cases)
    assert recall["value"] == 0.8 and recall["detail"]["best"] == "codex"
    assert "n=6 (2 przyp. x 3 prób)" in recall["display"]
    assert "opencode: brak danych (niepełna partia: 1/2 prób)" in recall["display"]
    assert pass3["value"] == 0.5
    assert recall["detail"]["n"]["codex"] == {"cases": 2, "trials": 3, "n": 6}


# --- red main -----------------------------------------------------------------
def fake_api(commits, mr_authors, pipelines, jobs):
    def api(path):
        if "/repository/commits/" in path and path.split("?")[0].endswith("/merge_requests"):
            sha = path.split("/commits/")[1].split("/")[0]
            return [{"author": {"username": mr_authors[sha]}}] if sha in mr_authors else []
        if "/repository/commits?" in path:
            page = int(re.search(r"[?&]page=(\d+)", path).group(1))
            return commits[(page - 1) * 100: page * 100]
        if "/pipelines?" in path:
            sha = path.split("sha=")[1].split("&")[0]
            return pipelines.get(sha, [])
        if "/jobs" in path:
            pid = int(path.split("/pipelines/")[1].split("/")[0])
            return jobs.get(pid, [])
        raise AssertionError(path)
    return api


def merge(sha, days_ago=1, parents=2):
    return {"id": sha, "parent_ids": ["p"] * parents, "committed_date": iso(days_ago)}


def test_red_main_first_pipeline_and_infra_exclusion():
    commits = [merge("s1"), merge("s2"), merge("s3"), merge("s4"), merge("plain", parents=1),
               merge("old", days_ago=9), merge("s5")]
    pipelines = {"s1": [{"id": 12, "status": "success"}, {"id": 10, "status": "failed"}],  # first = 10, failed
                 "s2": [{"id": 20, "status": "success"}],
                 "s3": [{"id": 30, "status": "failed"}],  # infra only
                 "s4": [{"id": 40, "status": "failed"}],  # real failure + infra
                 "s5": []}                                 # no pipeline: not counted
    jobs = {10: [{"failure_reason": "script_failure"}],
            30: [{"failure_reason": "runner_system_failure"}, {"failure_reason": "stuck_or_timeout_failure"}],
            40: [{"failure_reason": "script_failure"}, {"failure_reason": "api_failure"}]}
    authors = {"s1": "alice", "s2": "alice", "s3": "alice", "s4": "bob"}
    api = fake_api(commits, authors, pipelines, jobs)
    allm, mine = levelup.red_main(api, CFG, NOW)
    assert (allm["detail"]["red"], allm["detail"]["total"], allm["detail"]["infra_excluded"]) == (2, 4, 1)
    assert allm["display"] == "2/4"
    assert (mine["detail"]["red"], mine["detail"]["total"]) == (1, 3)
    assert allm["source"].startswith("GitLab")


def test_red_main_pages_through_commits_beyond_the_first_100():
    commits = [merge(f"x{i}", parents=1) for i in range(100)] + [merge("late")]
    api = fake_api(commits, {"late": "alice"}, {"late": [{"id": 1, "status": "success"}]}, {})
    allm, mine = levelup.red_main(api, CFG, NOW)
    assert allm["detail"]["total"] == 1 and mine["detail"]["total"] == 1


def test_red_main_html_from_login_page_is_brak_danych(monkeypatch):
    monkeypatch.setattr(gl, "run", lambda *a, **k: (0, "<html>login</html>", ""))
    allm, mine = levelup.red_main(lambda p: gl.api(CFG, p), CFG, NOW)
    for m in (allm, mine):
        assert m["value"] is None and m["display"] == "brak danych" and "HTML" in m["reason"]


# --- median hours to merge ------------------------------------------------------
def mr(created_hours_before_merge, merged_days_ago):
    merged = NOW - dt.timedelta(days=merged_days_ago)
    return {"created_at": (merged - dt.timedelta(hours=created_hours_before_merge)).isoformat(),
            "merged_at": merged.isoformat()}


def test_median_hours_to_merge_uses_window_and_median():
    mrs = [mr(10, 1), mr(30, 2), mr(100, 3), mr(500, 20)]  # last one outside 14 d
    m = levelup.median_hours_to_merge(lambda p: mrs, CFG, NOW)
    assert m["value"] == 30.0 and m["detail"]["n"] == 3 and m["display"] == "30 h"


def test_median_hours_no_mrs_is_brak_danych():
    m = levelup.median_hours_to_merge(lambda p: [], CFG, NOW)
    assert m["value"] is None and "0 MR" in m["reason"]


def test_median_hours_html_is_brak_danych(monkeypatch):
    monkeypatch.setattr(gl, "run", lambda *a, **k: (0, "<html>", ""))
    m = levelup.median_hours_to_merge(lambda p: gl.api(CFG, p), CFG, NOW)
    assert m["value"] is None and "HTML" in m["reason"]


# --- hooks ----------------------------------------------------------------------
def hook_line(days_ago, rules, mode="warn", would=("deny",)):
    return json.dumps({"ts": (NOW - dt.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S%z"),
                       "mode": mode, "rules": rules, "would": list(would)})


def test_hook_would_block_counts_per_rule_last_7_days(tmp_path):
    log = tmp_path / "hooks.log"
    log.write_text("\n".join([hook_line(1, ["A-1"]), hook_line(2, ["A-1", "B-2"]), hook_line(8, ["A-1"]),
                              hook_line(1, ["C-3"], mode="block"), hook_line(1, ["D-4"], would=("allow",)),
                              "not json"]) + "\n")
    m = levelup.hook_would_block(log, NOW)
    assert m["value"] == 3 and m["detail"]["per_rule"] == {"A-1": 2, "B-2": 1}


def test_hook_log_missing_and_empty(tmp_path):
    assert levelup.hook_would_block(tmp_path / "none.log", NOW)["value"] is None
    (tmp_path / "e.log").write_text("")
    assert levelup.hook_would_block(tmp_path / "e.log", NOW)["value"] == 0


# --- instruction size -------------------------------------------------------------
def test_instruction_size(tmp_path):
    (tmp_path / "k.md").write_text("one two three\nfour\n")
    (tmp_path / "h.md").write_text("five six\n")
    (tmp_path / "L.md").write_text("a\nb\nc\n")
    words, lines = levelup.instruction_size(tmp_path / "k.md", tmp_path / "h.md", tmp_path / "L.md", NOW)
    assert words["value"] == 6 and words["detail"] == {"klaudia": 4, "herdr": 2}
    assert lines["value"] == 3


def test_instruction_size_missing_herdr(tmp_path):
    (tmp_path / "k.md").write_text("one\n")
    words, lines = levelup.instruction_size(tmp_path / "k.md", tmp_path / "nope.md", tmp_path / "none", NOW)
    assert words["value"] is None and "herdr" in words["reason"]
    assert lines["value"] is None


# --- snapshot -----------------------------------------------------------------------
def test_snapshot_file_per_iso_week_overwrites(tmp_path):
    metrics = [levelup.ok("x", "X", "lower", 1, "1", "src", NOW)]
    p1 = levelup.write_snapshot(tmp_path, NOW, metrics)
    assert p1.name == "2026-W49.json"
    p2 = levelup.write_snapshot(tmp_path, NOW + dt.timedelta(days=1), [levelup.ok("x", "X", "lower", 2, "2", "src", NOW)])
    assert p1 == p2 and len(list(tmp_path.glob("*.json"))) == 1
    data = json.loads(p2.read_text())
    assert data["week"] == "2026-W49" and data["metrics"][0]["value"] == 2
    p3 = levelup.write_snapshot(tmp_path, NOW + dt.timedelta(days=7), metrics)
    assert p3.name == "2026-W50.json"


def test_one_failing_metric_does_not_sink_the_run(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(levelup, "rules_enforced", boom)
    paths = levelup.default_paths(tmp_path)
    metrics = levelup.collect_all(NOW, paths, api=lambda p: [], cfg=CFG)
    by_id = {m["id"]: m for m in metrics}
    assert by_id["rules_enforced"]["value"] is None and "kaboom" in by_id["rules_enforced"]["reason"]
    assert "hook_would_block_7d" in by_id


def test_cli_help(capsys):
    assert levelup.main(["help"]) == 0
    assert "levelup.py" in capsys.readouterr().out
    assert levelup.main([]) == 0


# --- configured user -------------------------------------------------------------
def test_per_user_metrics_need_a_configured_user(monkeypatch):
    monkeypatch.delenv("LEVELUP_USER", raising=False)
    cfg = {k: v for k, v in CFG.items() if k != "levelup_user"}
    _, mine = levelup.red_main(fake_api([], {}, {}, {}), cfg, NOW)
    assert mine["value"] is None and "levelup_user" in mine["reason"]
    med = levelup.median_hours_to_merge(lambda p: [], cfg, NOW)
    assert med["value"] is None and "levelup_user" in med["reason"]


def test_user_can_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("LEVELUP_USER", "bob")
    cfg = {k: v for k, v in CFG.items() if k != "levelup_user"}
    assert levelup.my_user(cfg) == "bob"
    assert levelup.my_user(CFG) == "alice"


def test_cache_dir_honours_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("KLAUDIA_CACHE_DIR", str(tmp_path / "c"))
    paths = levelup.default_paths(tmp_path / "home")
    assert paths["out_dir"] == tmp_path / "c" / "levelup"
    assert paths["hooks_log"] == tmp_path / "c" / "hooks.log"
