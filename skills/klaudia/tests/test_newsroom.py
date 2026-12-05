#!/usr/bin/env python3
"""Tests for newsroom/build.py: escaping, beacon, missing sources, needs add/done.
All inputs are fixtures written to tmp_path; no network, no real home dir."""
import datetime as dt
import json
import pathlib
import re
import sys

import pytest

MOD = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD / "newsroom"))
import build

NOW = dt.datetime(2026, 12, 5, 12, 0, 0, tzinfo=dt.timezone.utc)
EVIL = '</script><img src=x onerror=alert(1)>'


def state_of(html):
    m = re.search(r'<script type="application/json" id="state">(.*?)</script>', html, re.S)
    assert m, "state block missing"
    return json.loads(m.group(1))


def collect_fixture(**over):
    d = {"fresh": True, "open_mrs": [{
        "iid": 7, "title": EVIL, "author": "bob", "reviewers": ["alice"],
        "pipeline": "success", "age_days": 1.5, "merge_status": "can_be_merged"}],
        "pipelines": [{"id": 1, "status": "success"}],
        "derived": {"reviewer_queue": {"alice": 2}, "red_main_pipelines": "0/15"}}
    d.update(over)
    return d


def sources(tmp_path, **over):
    base = dict(collect=collect_fixture(), needs=[], crew=None, show_dir=tmp_path / "none",
                hooks_log=tmp_path / "none.log", eval_dir=tmp_path / "none-eval",
                levelup_dir=tmp_path / "none-levelup", targets_file=None)
    base.update(over)
    return base


# --- beacon -----------------------------------------------------------------
@pytest.mark.parametrize("levels,colour", [([], "green"), (["later"], "amber"),
                                           (["later", "now"], "red"), (["now"], "red")])
def test_beacon_colour_follows_needs(levels, colour):
    needs = [{"id": i + 1, "text": "x", "level": lv, "ref": "", "done": False}
             for i, lv in enumerate(levels)]
    assert build.beacon(needs) == colour


def test_done_needs_do_not_light_beacon():
    needs = [{"id": 1, "text": "x", "level": "now", "ref": "", "done": True}]
    assert build.beacon(needs) == "green"


# --- escaping ---------------------------------------------------------------
def test_html_never_contains_raw_script_breakout(tmp_path):
    html = build.render(build.gather(NOW, **sources(tmp_path)), NOW)
    assert EVIL not in html
    assert "<img" not in html
    assert html.count("</script>") == html.count("<script")
    assert state_of(html)["mrs"][0]["title"] == EVIL  # round-trips intact through JSON


def test_template_has_no_innerhtml_and_no_external_resources():
    for f in ("build.py", "template.html"):
        src = (MOD / "newsroom" / f).read_text()
        assert "innerHTML" not in src and "document.write" not in src
    html = build.render(build.gather(NOW, **sources(pathlib.Path("/nonexistent"))), NOW)
    assert not re.search(r'(src|href)="https?://', html)
    assert "—" not in html


def test_needs_text_is_escaped(tmp_path):
    needs = [{"id": 1, "text": EVIL, "level": "now", "ref": EVIL, "done": False}]
    html = build.render(build.gather(NOW, **sources(tmp_path, needs=needs)), NOW)
    assert EVIL not in html


# --- missing sources ----------------------------------------------------------
def test_missing_sources_show_brak_danych(tmp_path):
    s = sources(tmp_path, collect=None)
    st = build.gather(NOW, **s)
    assert st["mrs"] is None and st["crew"] is None and st["hooks"] is None
    assert st["eval"] is None and st["jobs"] is None
    assert all(v["age_s"] is None for k, v in st["sources"].items() if k != "needs")
    html = build.render(st, NOW)
    assert "brak danych" in html
    s = state_of(html)
    assert s["mrs"] is None
    assert {"mrs", "crew", "jobs", "hooks", "eval"} <= set(s["missing"])


# --- sources ------------------------------------------------------------------
def test_hooks_would_block_counted_per_rule_in_last_7_days(tmp_path):
    log = tmp_path / "hooks.log"
    def line(days_ago, mode, would, rules):
        ts = (NOW - dt.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")
        return json.dumps({"ts": ts, "hook": "example_guard", "mode": mode,
                           "would": would, "rules": rules})
    log.write_text("\n".join([
        line(1, "warn", ["deny"], ["X-2"]),
        line(2, "warn", ["deny"], ["X-2"]),
        line(3, "warn", ["warn"], ["X-1"]),       # only a warning, not a would-block
        line(9, "warn", ["deny"], ["X-2"]),       # outside window
        line(1, "block", ["deny"], ["X-3"]),     # real block, not a "would"
        "not json"]) + "\n")
    st = build.gather(NOW, **sources(tmp_path, hooks_log=log))
    assert st["hooks"] == {"X-2": 2}


def test_hooks_empty_log_is_zero_not_missing(tmp_path):
    log = tmp_path / "hooks.log"
    log.write_text("")
    assert build.gather(NOW, **sources(tmp_path, hooks_log=log))["hooks"] == {}


def test_show_jobs_running_and_finished(tmp_path):
    d = tmp_path / "show"
    d.mkdir()
    (d / "a.log").write_text("work\n[show] exit=0 08:37\n")
    (d / "b.log").write_text("work\n[show] exit=2 08:40\n")
    (d / "c.log").write_text("still going\n")
    jobs = {j["name"]: j["state"] for j in build.gather(NOW, **sources(tmp_path, show_dir=d))["jobs"]}
    assert jobs == {"a": "ok", "b": "exit=2", "c": "w toku"}


def test_crew_status_parsed_and_unnamed_panes_skipped():
    out = ("w1:p1               -            idle     OTHER        -% shell\n"
           "w4X:p1R              hera         working  sonnet      13% Hera task\n"
           "Codex │ Limit 9% (9/100 units) │ reset Fri 01 Jan 01:00\n")
    lanes = build.parse_crew(out)
    assert lanes == [{"name": "hera", "state": "working", "kind": "sonnet", "ctx": "13%",
                      "title": "Hera task"}]


def test_eval_latest_report_per_reviewer_only_complete_batches_show_values(tmp_path, monkeypatch):
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "c1.json").write_text("{}")
    (cases / "c2.json").write_text("{}")
    monkeypatch.setitem(build.DEFAULTS, "cases_dir", cases)
    d = tmp_path / "res"
    d.mkdir()
    def rep(day, who, recall, done):
        (d / f"{day}-{who}.json").write_text(json.dumps(
            {"reviewer": who, "batch": day, "overall": {"recall": recall, "pass_k": 0.5, "trials": 3},
             "trials_detail": [{"case": c, "trial": 1, "status": "ok"} for c in done]}))
    rep("2026-12-01", "codex", 0.1, ["c1", "c2"])
    rep("2026-12-04", "codex", 0.9, ["c1", "c2"])
    rep("2026-12-04", "smoke", 1.0, ["c1"])
    ev = {e["reviewer"]: e for e in build.gather(NOW, **sources(tmp_path, eval_dir=d))["eval"]}
    assert ev["codex"]["recall"] == 0.9 and ev["codex"]["batch"] == "2026-12-04" and ev["codex"]["n"] == 2
    assert ev["smoke"]["recall"] is None and ev["smoke"]["pass_k"] is None
    assert (ev["smoke"]["done"], ev["smoke"]["n"]) == (1, 2)
    assert "niepełna partia" in build.render(build.gather(NOW, **sources(tmp_path, eval_dir=d)), NOW)


def test_snapshot_time_comes_from_clock_param(tmp_path):
    html = build.render(build.gather(NOW, **sources(tmp_path)), NOW)
    assert state_of(html)["snapshot"] == "2026-12-05T12:00:00+00:00"


# --- needs add / done -----------------------------------------------------------
def test_needs_add_and_done_roundtrip(tmp_path):
    f = tmp_path / "needs.json"
    a = build.needs_add(f, "Zatwierdz MR 13", "now", "https://x/y")
    b = build.needs_add(f, "Przejrzyj notatki", "later", "notes.md")
    assert (a["id"], b["id"]) == (1, 2)
    assert [n["id"] for n in build.load_needs(f)] == [1, 2]
    build.needs_done(f, 1)
    items = {n["id"]: n for n in build.load_needs(f)}
    assert items[1]["done"] is True and items[2]["done"] is False
    assert build.beacon(build.load_needs(f)) == "amber"


def test_needs_ids_never_reused_after_done(tmp_path):
    f = tmp_path / "needs.json"
    build.needs_add(f, "a", "now", "")
    build.needs_done(f, 1)
    assert build.needs_add(f, "b", "now", "")["id"] == 2


def test_needs_validation(tmp_path):
    f = tmp_path / "needs.json"
    with pytest.raises(build.NewsroomError):
        build.needs_add(f, "x", "urgent", "")
    with pytest.raises(build.NewsroomError):
        build.needs_add(f, "  ", "now", "")
    with pytest.raises(build.NewsroomError):
        build.needs_done(f, 99)


def test_corrupt_needs_file_is_an_error_not_silent_reset(tmp_path):
    f = tmp_path / "needs.json"
    f.write_text("{broken")
    with pytest.raises(build.NewsroomError):
        build.load_needs(f)


def test_cli_help_and_needs(tmp_path, capsys):
    f = tmp_path / "needs.json"
    assert build.main(["help"]) == 0
    assert "needs add" in capsys.readouterr().out
    assert build.main(["--needs-file", str(f), "needs", "add", "Zrob to", "--level", "now", "--ref", "r"]) == 0
    assert build.main(["--needs-file", str(f), "needs", "list"]) == 0
    assert "Zrob to" in capsys.readouterr().out
    assert build.main(["--needs-file", str(f), "needs", "done", "1"]) == 0


# --- Poziomy (cele) ---------------------------------------------------------------
TARGETS = """# Targets

| Metryka | Baseline | L1 | L2 | L3 | Źródło liczby |
|---|---|---|---|---|---|
| Reguły egzekwowane mechanicznie (hook/config) / wszystkie twarde reguły | brak | rejestr | ≥60% | ≥80% | rules |
| Czerwony main po merge (bez infra) | 5/24 | pomiar | ≤3/20 | ≤2/20 | collect |

## Poziom 1

| # | Zadanie | Pliki | Akceptacja | Koszt |
|---|---|---|---|---|
| 1.0 | x | y | z | w |
"""


def snap(week, **vals):
    def m(mid, label, better, v, shown, reason=None):
        return {"id": mid, "label": label, "better": better, "value": v,
                "display": shown if v is not None else "brak danych", "source": "src",
                "at": "2026-12-05T10:00:00+00:00", "reason": reason, "detail": {}}
    return {"week": week, "generated": "2026-12-05T10:00:00+00:00", "metrics": [
        m("rules_enforced", "Reguły", "higher", vals.get("rules"), f"{vals.get('rules')}%"),
        m("red_main_7d_all", "Czerwony main", "lower", vals.get("red"), f"{vals.get('red')}/10",
          reason=vals.get("red_reason")),
        m("learnings_lines", "LEARNINGS", "lower", vals.get("lines"), str(vals.get("lines")))]}


def write_snaps(d, *snaps):
    d.mkdir(exist_ok=True)
    for s in snaps:
        (d / f"{s['week']}.json").write_text(json.dumps(s))
    return d


def test_targets_parsed_from_table_not_hand_typed(tmp_path):
    plan = tmp_path / "targets.md"
    plan.write_text(TARGETS)
    t = build.read_targets(plan)
    assert t["rules_enforced"] == {"L1": "rejestr", "L2": "≥60%", "L3": "≥80%"}
    assert t["red_main_7d_all"]["L2"] == "≤3/20"
    assert "learnings_lines" not in t
    assert build.read_targets(tmp_path / "none.md") is None


def test_levelup_rows_this_week_previous_week_targets_arrow(tmp_path):
    plan = tmp_path / "targets.md"
    plan.write_text(TARGETS)
    d = write_snaps(tmp_path / "lv",
                    snap("2026-W47", rules=10, red=5, lines=150),
                    snap("2026-W48", rules=20, red=3, lines=160),
                    snap("2026-W49", rules=40, red=None, red_reason="GitLab returned HTML", lines=150))
    rows = {r["id"]: r for r in build.read_levelup(d, plan)["rows"]}
    r = rows["rules_enforced"]
    assert (r["this"]["display"], r["prev"]["display"], r["arrow"], r["trend"]) == ("40%", "20%", "↑", "better")
    assert r["targets"]["L3"] == "≥80%"
    red = rows["red_main_7d_all"]
    assert red["this"]["display"] == "brak danych" and "HTML" in red["this"]["reason"]
    assert red["arrow"] is None and red["trend"] is None
    assert rows["learnings_lines"]["arrow"] == "↓" and rows["learnings_lines"]["trend"] == "better"
    assert rows["learnings_lines"]["targets"] is None
    assert build.read_levelup(d, plan)["weeks"] == ["2026-W49", "2026-W48"]


def test_levelup_worse_trend_and_single_snapshot(tmp_path):
    d = write_snaps(tmp_path / "lv", snap("2026-W48", rules=40, red=1, lines=1),
                    snap("2026-W49", rules=30, red=1, lines=1))
    rows = {r["id"]: r for r in build.read_levelup(d, None)["rows"]}
    assert rows["rules_enforced"]["trend"] == "worse" and rows["rules_enforced"]["targets"] is None
    d2 = write_snaps(tmp_path / "one", snap("2026-W49", rules=30, red=1, lines=1))
    one = build.read_levelup(d2, None)
    assert one["rows"][0]["prev"] is None and one["rows"][0]["arrow"] is None


def test_levelup_missing_or_corrupt_dir_is_none(tmp_path):
    assert build.read_levelup(tmp_path / "none", None) is None
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "2026-W49.json").write_text("{nope")
    assert build.read_levelup(tmp_path / "bad", None) is None


def test_levelup_in_state_escaped_and_listed_missing(tmp_path):
    ev = snap("2026-W49", rules=1, red=1, lines=1)
    ev["metrics"][0]["reason"] = EVIL
    ev["metrics"][0]["label"] = EVIL
    d = write_snaps(tmp_path / "lv", ev)
    html = build.render(build.gather(NOW, **sources(tmp_path, levelup_dir=d)), NOW)
    assert EVIL not in html
    assert state_of(html)["levelup"]["rows"][0]["label"] == EVIL
    st = build.gather(NOW, **sources(tmp_path))
    assert st["levelup"] is None and "levelup" in st["missing"]
    assert "Poziomy (cele)" in html


# --- weekly snapshot made by build -------------------------------------------
def build_args(tmp_path):
    collect = tmp_path / "collect.json"
    collect.write_text(json.dumps(collect_fixture()))
    return type("A", (), {"needs_file": str(tmp_path / "needs.json"), "out": str(tmp_path / "out.html"),
                          "project": "example", "collect_json": str(collect)})()


@pytest.fixture
def snapshot_env(tmp_path, monkeypatch):
    lv = tmp_path / "levelup"
    monkeypatch.setitem(build.DEFAULTS, "levelup_dir", lv)
    monkeypatch.setitem(build.DEFAULTS, "eval_dir", tmp_path / "none-eval")
    monkeypatch.setitem(build.DEFAULTS, "show_dir", tmp_path / "none")
    monkeypatch.setitem(build.DEFAULTS, "hooks_log", tmp_path / "none.log")
    monkeypatch.setattr(build, "run_crew", lambda: (None, "off"))
    calls = []

    def fake_snapshot(out_dir):
        calls.append(str(out_dir))
        lv.mkdir(exist_ok=True)
        (lv / f"{build.levelup_week(dt.datetime.now(dt.timezone.utc).astimezone())}.json").write_text(
            json.dumps(snap("x", rules=1, red=0, lines=1) | {"week": "x"}))
        return None
    monkeypatch.setattr(build, "run_snapshot", fake_snapshot)
    return calls


def test_build_creates_missing_week_snapshot_once(tmp_path, snapshot_env, capsys):
    args = build_args(tmp_path)
    build.build_page(args)
    st = state_of(pathlib.Path(args.out).read_text())
    assert len(snapshot_env) == 1
    assert st["levelup_created"] is True
    assert "snapshot tygodnia utworzony teraz" in build.PAGE
    build.build_page(args)
    assert len(snapshot_env) == 1
    assert state_of(pathlib.Path(args.out).read_text())["levelup_created"] is False


def test_build_survives_failing_snapshot(tmp_path, snapshot_env, monkeypatch, capsys):
    monkeypatch.setattr(build, "run_snapshot", lambda d: "boom")
    args = build_args(tmp_path)
    assert build.build_page(args) == 0
    assert state_of(pathlib.Path(args.out).read_text())["levelup_created"] is False
    assert "boom" in capsys.readouterr().err
