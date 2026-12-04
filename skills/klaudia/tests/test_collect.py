#!/usr/bin/env python3
"""Tests for collect.py: API error handling, truncation, cache, delta, mrs,
queue, pipeline no_test_job, merged flag. All network/git replaced by fakes
with recorded responses from tests/fixtures/*.json.
"""
import datetime as dt
import json
import pathlib
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import collect
import gl

FIX = pathlib.Path(__file__).resolve().parent / "fixtures"
HERE = collect.HERE
# merged MRs must fall inside the --since window, so stamp them relative to now
_NOW = dt.datetime.now(dt.timezone.utc)
RECENT_MERGED = (_NOW - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
RECENT_UPDATED = (_NOW - dt.timedelta(days=1, hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_fixture(name):
    return json.loads((FIX / name).read_text())


def make_cfg(tmp_path):
    repo = str(pathlib.Path(tmp_path) / "repo")
    return {
        "name": "p", "repo_path": repo, "remote": "origin",
        "branch": "main", "gitlab_host": "gitlab.example.com", "gitlab_project": "g/p",
        "high_priority_label": "priority::high", "done_label": "Done",
        "test_job_patterns": ["test", "pytest"], "bot_users": [], "extra_issue_projects": [],
        "context": [],
    }


class FakeApi:
    """Returns responses by substring match, longest key wins; records calls."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, cfg, path, method="GET", payload=None):
        self.calls.append((method, path))
        best, bestkey = None, ""
        for key, val in self.responses.items():
            if key in path and (best is None or len(key) > len(bestkey)):
                best, bestkey = val, key
        if best is None:
            raise AssertionError(f"no canned response for {method} {path}")
        return best() if callable(best) else best


class FakeGit:
    """git commands: token[1] -> (rc,out,err); optionally raise on a token."""

    def __init__(self, mapping=None, raise_on=None):
        self.mapping = mapping or {}
        self.raise_on = set(raise_on or [])
        self.calls = []

    def __call__(self, cmd, cwd=None, input=None):
        self.calls.append(cmd)
        tok = cmd[1] if len(cmd) > 1 else ""
        if tok in self.raise_on:
            raise gl.NotFresh(f"git {tok} failed: simulated")
        if tok in self.mapping:
            v = self.mapping[tok]
            return v(cmd) if callable(v) else v
        return (0, "", "")


def write_cfg(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(make_cfg(tmp_path)))
    return str(path)


# --- 3.6: HTML proxy (raises NotFresh with raw excerpt) ---

def test_api_html_proxy_raises_with_raw(monkeypatch, tmp_path):
    html = "<html><body>Sign in</body></html>"

    def fake_run(cmd, cwd=None, input=None):
        return 0, html, ""

    monkeypatch.setattr(gl, "run", fake_run)
    with pytest.raises(gl.NotFresh) as ei:
        gl.api(make_cfg(tmp_path), "projects/g/p")
    assert "HTML" in str(ei.value)
    assert ei.value.raw == html


# --- 3.6: 403 dict passed to main -> --out written as fresh:false, exit 2 ---

def test_main_403_writes_fresh_false(monkeypatch, tmp_path):
    git = FakeGit({"fetch": (0, "", "")})
    monkeypatch.setattr(gl, "run", git)

    def api_403(cfg, path, method="GET", payload=None):
        raise gl.NotFresh("GitLab API błąd (1) dla projects/g/p: {\"message\":\"403 Forbidden\"}",
                          raw='{"message":"403 Forbidden"}')

    monkeypatch.setattr(gl, "api", api_403)
    out = tmp_path / "out.json"
    rc = collect.main(["collect.py", "status", write_cfg(tmp_path), "--out", str(out)])
    assert rc == 2
    data = json.loads(out.read_text())
    assert data["fresh"] is False
    assert "403" in data["error"]
    assert data["raw_excerpt"] == '{"message":"403 Forbidden"}'


# --- 3.6: timeout (git fetch raises NotFresh) -> --out fresh:false, exit 2 ---

def test_main_timeout_writes_fresh_false(monkeypatch, tmp_path):
    git = FakeGit(raise_on={"fetch"})
    monkeypatch.setattr(gl, "run", git)
    out = tmp_path / "out.json"
    rc = collect.main(["collect.py", "status", write_cfg(tmp_path), "--out", str(out)])
    assert rc == 2
    data = json.loads(out.read_text())
    assert data["fresh"] is False
    assert "fetch" in data["error"]


# --- 3.1: api_all page limit -> truncated flag ---

def test_api_all_truncated_flag(monkeypatch, tmp_path):
    full = [{"i": n} for n in range(100)]

    def api(cfg, path, method="GET", payload=None):
        return full

    monkeypatch.setattr(gl, "api", api)
    items, truncated = collect.api_all(make_cfg(tmp_path), "x/issues", pages=3)
    assert len(items) == 300
    assert truncated is True


def test_api_all_not_truncated_on_short_last_page(monkeypatch, tmp_path):
    calls = {"n": 0}

    def api(cfg, path, method="GET", payload=None):
        calls["n"] += 1
        return [{"i": 1}] if calls["n"] >= 2 else [{"i": n} for n in range(100)]

    monkeypatch.setattr(gl, "api", api)
    items, truncated = collect.api_all(make_cfg(tmp_path), "x/issues", pages=5)
    assert truncated is False
    assert len(items) == 101


# --- 3.2: merged MR review cache - second run does not re-fetch ---

def test_merged_cache_avoids_second_fetch(monkeypatch, tmp_path):
    collect.CACHE_DIR = tmp_path / "cache"
    cfg = make_cfg(tmp_path)
    merged = [{"iid": 5, "title": "K", "author": {"username": "alice"},
               "merged_by": {"username": "alice"}, "merged_at": RECENT_MERGED,
               "updated_at": RECENT_UPDATED}]
    api = FakeApi({
        "?state=merged&updated_after=": merged,
        "/merge_requests/5/approvals": {"approved_by": []},
        "/merge_requests/5/notes?sort=desc": [],
    })
    monkeypatch.setattr(gl, "api", api)
    first, _ = collect.merged_mrs(cfg, 7)
    calls_after_first = len(api.calls)

    collect.merged_mrs(cfg, 7)
    assert len(first) == 1
    # second run: only the (uncached) list fetch, no approvals/notes calls
    assert len(api.calls) == calls_after_first + 1


# --- 3.3: delta reports only changes ---

def test_delta_reports_changes(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    snaps = tmp_path / "snaps"
    snaps.mkdir(parents=True, exist_ok=True)
    ref = {
        "open_mrs": [{"iid": 1, "title": "A", "author": "alice", "labels": ["x"], "reviewers": ["klaudia"]}],
        "merged": [], "issues": {"open": 3, "open_unassigned": 1, "opened_in_window": 2, "closed_in_window": 1},
        "pipelines": [{"id": 1, "sha": "a", "status": "success"}],
        "gates": {"settings": {"merge_method": "merge"}},
    }
    (snaps / "last.json").write_text(json.dumps({"fresh": True, **ref}))
    cur = {
        "open_mrs": [
            {"iid": 1, "title": "A", "author": "alice", "labels": ["x", "y"], "reviewers": ["klaudia"]},
            {"iid": 2, "title": "B", "author": "dave", "labels": [], "reviewers": []},
        ],
        "merged": [{"iid": 7, "title": "M", "author": "alice"}],
        "issues": {"open": 4, "open_unassigned": 1, "opened_in_window": 2, "closed_in_window": 1},
        "pipelines": [{"id": 1, "sha": "a", "status": "success"}, {"id": 9, "sha": "b", "status": "failed"}],
        "gates": {"settings": {"merge_method": "merge"}},
    }
    monkeypatch.setattr(collect, "status", lambda c, days, sha: cur)
    monkeypatch.setattr(collect, "snapshot_dir", lambda c: snaps)
    res = collect.cmd_delta(cfg, 7, None, "last")
    types = {c["type"] for c in res["changes"]}
    assert "mr_new" in types          # MR #2 appeared
    assert "mr_merged" in types       # MR #7 merged
    assert "labels" in types          # MR #1 label changed x -> x,y
    assert "pipeline" in types        # pipeline #9 is new
    assert "counter" in types         # open 3 -> 4


# --- 3.4: mrs head_changed_since_my_last_note ---

def _mrs_args(iids=(), mine=False, notes=0):
    return types.SimpleNamespace(iids=iids, mine=mine, notes=notes)


def test_mrs_head_changed_flag(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    notes = [{"id": 1, "system": False, "created_at": "2026-10-15T08:00:00Z",
              "author": {"username": "alice"}, "body": "Wtedy head byl ddddeeee1111"}]
    api = FakeApi({
        "user": {"username": "alice"},
        "merge_requests/1": {"iid": 1, "state": "opened", "title": "X", "labels": [],
                             "reviewers": [], "sha": "ffff0000aaaa", "detailed_merge_status": "ready_to_merge"},
        "merge_requests/1/notes?sort=desc": notes,
        "merge_requests/1/approvals": {"approved_by": []},
    })
    monkeypatch.setattr(gl, "api", api)
    res = collect.cmd_mrs(cfg, _mrs_args(iids=[1], mine=True))
    row = res["mrs"][0]
    assert row["head"] == "ffff0000"
    assert row["head_changed_since_my_last_note"] is True


def test_mrs_head_unchanged_when_note_matches(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    notes = [{"id": 2, "system": False, "created_at": "2026-10-15T08:00:00Z",
              "author": {"username": "alice"}, "body": "Dobrze, head to ffff0000aaaa"}]
    api = FakeApi({
        "user": {"username": "alice"},
        "merge_requests/1": {"iid": 1, "state": "opened", "title": "X", "labels": [],
                             "reviewers": [], "sha": "ffff0000aaaa", "detailed_merge_status": "ready_to_merge"},
        "merge_requests/1/notes?sort=desc": notes,
        "merge_requests/1/approvals": {"approved_by": []},
    })
    monkeypatch.setattr(gl, "api", api)
    row = collect.cmd_mrs(cfg, _mrs_args(iids=[1], mine=True))["mrs"][0]
    assert row["head_changed_since_my_last_note"] is False


# --- 3.4: queue needs_reviewer + reviewer history from system notes ---

def test_queue_needs_reviewer_and_events(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    api = FakeApi({
        "merge_requests?state=opened": load_fixture("open_mrs.json"),
        "merge_requests/1/notes?sort=desc": load_fixture("mr_notes.json"),
        "merge_requests/2/notes?sort=desc": [],
    })
    monkeypatch.setattr(gl, "api", api)
    rows = {r["iid"]: r for r in collect.cmd_queue(cfg)["queue"]}
    assert rows[2]["needs_reviewer"] is True      # MR #2: no reviewer, not draft
    assert rows[1]["ready_for_review"] is True    # label workflow::ready
    assert rows[1]["needs_reviewer"] is False
    assert any(e["user"] == "klaudia" and e["event"] == "added" for e in rows[1]["reviewer_events"])


# --- 3.5: green pipeline without a matching test job is flagged ---

def test_pipeline_green_without_test_job(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    pipes = [
        {"id": 11, "sha": "abc", "status": "success", "created_at": "2026-10-15T09:00:00Z"},
        {"id": 12, "sha": "def", "status": "success", "created_at": "2026-10-15T09:10:00Z"},
        {"id": 13, "sha": "ghi", "status": "failed", "created_at": "2026-10-15T09:20:00Z"},
    ]
    api = FakeApi({
        "pipelines?ref=main&per_page=15": pipes,
        "pipelines/11/jobs": [{"name": "build", "status": "success"}],
        "pipelines/12/jobs": [{"name": "build", "status": "success"},
                              {"name": "test-jest", "status": "success"}],
        "pipelines/13/jobs": [{"name": "build", "status": "failed", "failure_reason": "script_failure"}],
    })
    monkeypatch.setattr(gl, "api", api)
    rows = {r["id"]: r for r in collect.pipelines(cfg)}
    assert rows[11]["no_test_job"] is True
    assert rows[12]["no_test_job"] is False
    assert rows[13]["no_test_job"] is False       # flag only counts green
    assert rows[13]["failed_jobs"][0]["reason"] == "script_failure"


# --- 3.4: merged flag no approval and no other note ---

def test_merged_flag(monkeypatch, tmp_path):
    collect.CACHE_DIR = tmp_path / "cache"
    cfg = make_cfg(tmp_path)
    merged = [{"iid": 5, "title": "K", "author": {"username": "alice"},
               "merged_by": {"username": "alice"}, "merged_at": RECENT_MERGED,
               "updated_at": RECENT_UPDATED}]
    api = FakeApi({
        "?state=merged&updated_after=": merged,
        "/merge_requests/5/approvals": {"approved_by": []},
        "/merge_requests/5/notes?sort=desc": [],
    })
    monkeypatch.setattr(gl, "api", api)
    rows = collect.cmd_merged(cfg, 7)["merged"]
    assert rows[0]["no_approval_and_no_other_note"] is True


# --- odbiór 1: remote_branches z pełną nazwą refa (gałęzie zagnieżdżone) ---

def test_branches_metrics_full_names_nested(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)  # remote=origin, branch=main
    for_each = (
        "refs/remotes/origin/main 2026-10-16T10:00:00+02:00\n"
        "refs/remotes/origin/HEAD 2026-10-16T10:00:00+02:00\n"
        "refs/remotes/origin/test/a-b 2026-10-15T09:00:00+02:00\n"
        "refs/remotes/origin/feature/x 2026-10-14T08:00:00+02:00\n"
    )

    def fake_run(cmd, cwd=None, input=None):
        if "for-each-ref" in cmd:
            return 0, for_each, ""
        return 0, "1 0", ""   # rev-list --left-right --count

    monkeypatch.setattr(gl, "run", fake_run)
    res = collect.branches_metrics(cfg)
    names = [r["branch"] for r in res["branches"]]
    assert "test/a-b" in names
    assert "feature/x" in names
    assert res["count"] == 2
    assert "main" not in names
    assert "HEAD" not in names
    assert all(r["branch"].startswith(("test/", "feature/")) for r in res["branches"])


def test_branches_metrics_ahead_behind_and_oldest(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)  # remote=origin, branch=main

    def dt_iso(days_ago):
        ts = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)
        return ts.strftime("%Y-%m-%dT%H:%M:%S+00:00")

    for_each = (
        "refs/remotes/origin/main " + dt_iso(0) + "\n"
        "refs/remotes/origin/new/one " + dt_iso(1) + "\n"
        "refs/remotes/origin/old/thirty " + dt_iso(30) + "\n"
        "refs/remotes/origin/mid/five " + dt_iso(5) + "\n"
    )

    def fake_run(cmd, cwd=None, input=None):
        if "for-each-ref" in cmd:
            return 0, for_each, ""
        return 0, "5 2", ""   # left 5 = behind, right 2 = ahead

    monkeypatch.setattr(gl, "run", fake_run)
    res = collect.branches_metrics(cfg)
    byname = {r["branch"]: r for r in res["branches"]}
    assert byname["old/thirty"]["behind"] == 5
    assert byname["old/thirty"]["ahead"] == 2
    assert byname["new/one"]["ahead"] == 2
    assert res["oldest_unmerged"]["branch"] == "old/thirty"


# --- odbiór 2: status --out pisze pełny plik, na stdout tylko podsumowanie ---

def test_status_out_prints_short_summary(monkeypatch, tmp_path, capsys):
    data = {
        "preflight": {"head": "abc123 2026-10-16T10:00:00+02:00 alice | subj"},
        "git": {"commits_per_week_newest_first": [5, 4, 3, 2]},
        "merged": [], "open_mrs": [], "derived": {"red_main_pipelines": "0/3"},
        "issues": {"open": 2},
        "gates": {}, "pipelines": [], "todo_markers": {}, "remote_branches": {},
    }
    monkeypatch.setattr(collect, "status", lambda c, days, sha: data)
    out = tmp_path / "o.json"
    cfgpath = write_cfg(tmp_path)
    rc = collect.main(["collect.py", "status", cfgpath, "--out", str(out), "--no-snapshot"])
    cap = capsys.readouterr()
    assert rc == 0
    assert len(cap.out) < 2000
    assert "fresh: True" in cap.out
    assert "zapisano:" in cap.out
    saved = json.loads(out.read_text())
    assert saved["fresh"] is True
    assert "issues" in saved
    assert "preflight" in saved


def test_collect_uses_shared_gl():
    assert collect.gl is gl
    assert callable(collect.gl.api)


# --- review fixes: wait-pipeline with a fake clock ---

def _wp_args(target, timeout=900):
    return types.SimpleNamespace(target=target, timeout=timeout)


def test_wait_pipeline_success(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    fake = FakeApi({
        "merge_requests/5": {"head_pipeline": {"id": 9001}},
        "pipelines/9001": {"status": "success", "sha": "abcdef012345"},
        "pipelines/9001/jobs": [{"name": "test", "status": "success"}],
    })
    monkeypatch.setattr(gl, "api", fake)
    res = collect.cmd_wait(cfg, _wp_args("mr:5"))
    assert res["status"] == "success"
    assert res["pipeline"] == 9001
    assert res["failed_jobs"] == []


def test_wait_pipeline_timeout(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    fake = FakeApi({
        "merge_requests/5": {"head_pipeline": {"id": 9001}},
        "pipelines/9001": {"status": "running", "sha": "abc"},
    })
    monkeypatch.setattr(gl, "api", fake)
    ft = {"t": 0.0}
    fake_time = types.SimpleNamespace(
        time=lambda: ft["t"],
        sleep=lambda s: ft.__setitem__("t", ft["t"] + s),
    )
    monkeypatch.setattr(collect, "time", fake_time)
    res = collect.cmd_wait(cfg, _wp_args("mr:5", timeout=10))
    assert res["status"] == "timeout"
    assert res["last"] == "running"


def test_wait_pipeline_no_pipeline_mr(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    fake = FakeApi({"merge_requests/5": {"head_pipeline": None}})
    monkeypatch.setattr(gl, "api", fake)
    res = collect.cmd_wait(cfg, _wp_args("mr:5"))
    assert res == {"fresh": True, "status": "no_pipeline", "mr": 5}


def test_wait_pipeline_no_pipeline_ref(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    fake = FakeApi({"pipelines?ref=feature/x&per_page=1": []})
    monkeypatch.setattr(gl, "api", fake)
    res = collect.cmd_wait(cfg, _wp_args("feature/x"))
    assert res == {"fresh": True, "status": "no_pipeline", "ref": "feature/x"}


def test_wait_pipeline_notfresh_propagates(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)

    def flaky(cfg, path, method="GET", payload=None):
        if path.endswith("pipelines/9001"):
            raise gl.NotFresh("GitLab returned HTML (SSO proxy returned HTML: re-authenticate the network/SSO session; a new token will not fix it).")
        if path.endswith("merge_requests/5"):
            return {"head_pipeline": {"id": 9001}}
        raise AssertionError(f"no canned response for {path}")

    monkeypatch.setattr(gl, "api", flaky)
    with pytest.raises(gl.NotFresh):
        collect.cmd_wait(cfg, _wp_args("mr:5"))


# --- review fixes: truncated flag propagation + tuple shapes ---

def test_issues_truncated_flag(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    full = [{"iid": n, "labels": [], "assignees": [],
             "created_at": "2026-10-15T09:00:00Z"} for n in range(100)]

    def api(cfg, path, method="GET", payload=None):
        if "issues?state=opened" in path:
            return full
        if "issues?state=closed" in path:
            return []
        raise AssertionError(path)

    monkeypatch.setattr(gl, "api", api)
    res = collect.issues(cfg, 7)
    assert res["truncated"] is True
    assert res["open"] == 500          # 5 full pages ingested


def test_issues_not_truncated(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)

    def api(cfg, path, method="GET", payload=None):
        if "state=opened" in path:
            return []
        if "state=closed" in path:
            return []
        raise AssertionError(path)

    monkeypatch.setattr(gl, "api", api)
    res = collect.issues(cfg, 7)
    assert res["truncated"] is False
    assert res["open"] == 0


def test_open_mrs_returns_tuple(monkeypatch, tmp_path):
    cfg = make_cfg(tmp_path)
    api = FakeApi({"merge_requests?state=opened": []})
    monkeypatch.setattr(gl, "api", api)
    rows, truncated = collect.open_mrs(cfg)
    assert rows == []
    assert truncated is False


def test_cmd_merged_includes_truncated(monkeypatch, tmp_path):
    collect.CACHE_DIR = tmp_path / "cache"
    cfg = make_cfg(tmp_path)
    api = FakeApi({
        "?state=merged&updated_after=": [],
    })
    monkeypatch.setattr(gl, "api", api)
    res = collect.cmd_merged(cfg, 7)
    assert res["merged"] == []
    assert res["truncated"] is False


def test_delta_missing_reference_file_exit1(monkeypatch, tmp_path, capsys):
    cfg = make_cfg(tmp_path)
    monkeypatch.setattr(collect, "status", lambda c, days, sha: {})
    rc = collect.main(["collect.py", "delta", write_cfg(tmp_path), "--against", "/nonexistent/x.json"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "nie mogę odczytać pliku odniesienia" in err
    assert "Traceback" not in err
