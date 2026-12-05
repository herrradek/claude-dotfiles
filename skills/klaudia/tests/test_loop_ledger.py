#!/usr/bin/env python3
"""Tests for loop/ledger.py: intent-before-effect ledger and the stale-intent report."""
import datetime as dt
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "loop"))

import ledger  # noqa: E402

T0 = dt.datetime(2026, 12, 5, 22, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
def lg(tmp_path):
    return tmp_path / "sub" / "ledger.jsonl"


def test_make_key_joins_action_target_and_sha():
    assert ledger.make_key("merge", "widget!42", "abc123") == "merge:widget!42:abc123"


def test_check_unknown_key_is_none(lg):
    assert ledger.check(lg, "k1")["state"] == "none"


def test_intent_then_check_is_open(lg):
    ledger.intent(lg, "k1", "note", "widget!42", now=T0)
    assert ledger.check(lg, "k1")["state"] == "open"


def test_done_closes_the_intent_and_keeps_result(lg):
    ledger.intent(lg, "k1", "note", "widget!42", now=T0)
    ledger.done(lg, "k1", "note id 77", now=T0)
    st = ledger.check(lg, "k1")
    assert st["state"] == "done" and st["result"] == "note id 77"


def test_done_without_intent_is_rejected(lg):
    with pytest.raises(ledger.LedgerError, match="no intent"):
        ledger.done(lg, "k1", "x", now=T0)


def test_intent_on_done_key_is_refused_as_already_done(lg):
    ledger.intent(lg, "k1", "note", "t", now=T0)
    ledger.done(lg, "k1", "ok", now=T0)
    with pytest.raises(ledger.AlreadyDone):
        ledger.intent(lg, "k1", "note", "t", now=T0)


def test_intent_on_open_key_is_refused_until_live_state_is_verified(lg):
    ledger.intent(lg, "k1", "note", "t", now=T0)
    with pytest.raises(ledger.OpenIntent):
        ledger.intent(lg, "k1", "note", "t", now=T0)


def test_ledger_is_append_only(lg):
    ledger.intent(lg, "k1", "note", "t", now=T0)
    ledger.done(lg, "k1", "ok", now=T0)
    lines = lg.read_text().splitlines()
    assert [json.loads(x)["event"] for x in lines] == ["intent", "done"]


def test_stale_reports_only_open_intents_older_than_threshold(lg):
    ledger.intent(lg, "old", "merge", "a", now=T0)
    ledger.intent(lg, "fresh", "merge", "b", now=T0 + dt.timedelta(minutes=50))
    ledger.intent(lg, "closed", "merge", "c", now=T0)
    ledger.done(lg, "closed", "ok", now=T0)
    stale = ledger.stale(lg, minutes=15, now=T0 + dt.timedelta(minutes=60))
    assert [s["key"] for s in stale] == ["old"]
    assert stale[0]["age_min"] == 60


def test_stale_on_missing_ledger_is_empty(lg):
    assert ledger.stale(lg, minutes=15, now=T0) == []


def test_corrupt_line_is_an_error_not_silently_skipped(lg):
    lg.parent.mkdir(parents=True)
    lg.write_text("not json\n")
    with pytest.raises(ledger.LedgerError, match="line 1"):
        ledger.check(lg, "k1")


def test_cli_exit_codes(lg, capsys):
    base = ["--ledger", str(lg)]
    assert ledger.main(base + ["check", "k1"]) == 11
    assert ledger.main(base + ["intent", "k1", "note", "t"]) == 0
    assert ledger.main(base + ["check", "k1"]) == 10
    assert ledger.main(base + ["intent", "k1", "note", "t"]) == 4
    assert ledger.main(base + ["done", "k1", "ok"]) == 0
    assert ledger.main(base + ["check", "k1"]) == 0
    assert ledger.main(base + ["intent", "k1", "note", "t"]) == 3
    assert ledger.main(base + ["done", "zzz", "ok"]) == 2


def test_cli_stale_exit_10_when_any(lg, capsys):
    base = ["--ledger", str(lg)]
    ledger.intent(lg, "k1", "note", "t", now=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=90))
    assert ledger.main(base + ["stale", "--minutes", "15"]) == 10
    assert '"k1"' in capsys.readouterr().out


def test_cli_help_and_bare_call(capsys):
    assert ledger.main(["help"]) == 0
    assert "intent" in capsys.readouterr().out
    assert ledger.main([]) == 0
