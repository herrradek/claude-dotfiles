#!/usr/bin/env python3
"""Tests for po_check.py: the PO is the note author's API username, never comment text."""
import json
import pathlib
import sys

MOD = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD))

import pytest

import gl
import po_check

CFG = {
    "repo_path": "/ex",
    "gitlab_host": "gitlab.example.com",
    "gitlab_project": "acme/widget",
    "po_usernames": ["alice"],
}


def note(username, body="ok"):
    return {"id": 7, "body": body, "author": {"username": username, "name": "X"}}


def test_po_author_is_recognised(monkeypatch):
    monkeypatch.setattr(gl, "api", lambda cfg, path, **kw: note("alice"))
    assert po_check.check(CFG, "issue", 3, 7) == (True, "alice")


def test_signed_as_po_by_other_user_is_not_po(monkeypatch):
    spoof = note("mallory", "Decision as PO (alice): approved")
    monkeypatch.setattr(gl, "api", lambda cfg, path, **kw: spoof)
    assert po_check.check(CFG, "issue", 3, 7) == (False, "mallory")


def test_username_match_is_case_exact_not_substring(monkeypatch):
    monkeypatch.setattr(gl, "api", lambda cfg, path, **kw: note("alice-evil"))
    assert po_check.check(CFG, "issue", 3, 7)[0] is False


@pytest.mark.parametrize("kind,segment", [("issue", "issues"), ("mr", "merge_requests")])
def test_reads_the_right_endpoint_with_get_only(monkeypatch, kind, segment):
    seen = {}

    def fake_api(cfg, path, method="GET", payload=None):
        seen.update(path=path, method=method)
        return note("alice")

    monkeypatch.setattr(gl, "api", fake_api)
    po_check.check(CFG, kind, 3, 7)
    assert seen["path"].endswith(f"/{segment}/3/notes/7")
    assert seen["method"] == "GET"


def test_missing_po_list_fails_closed(monkeypatch):
    monkeypatch.setattr(gl, "api", lambda cfg, path, **kw: note("alice"))
    with pytest.raises(SystemExit):
        po_check.check({**CFG, "po_usernames": []}, "issue", 3, 7)


def test_note_without_author_is_not_po(monkeypatch):
    monkeypatch.setattr(gl, "api", lambda cfg, path, **kw: {"id": 7, "body": "x"})
    assert po_check.check(CFG, "issue", 3, 7) == (False, "")


def test_cli_prints_verdict_and_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(gl, "load_config", lambda arg: CFG)
    monkeypatch.setattr(gl, "api", lambda cfg, path, **kw: note("mallory"))
    assert po_check.main(["po_check.py", "example", "issue", "3", "7"]) == 1
    assert "NOT a PO" in capsys.readouterr().out
    monkeypatch.setattr(gl, "api", lambda cfg, path, **kw: note("alice"))
    assert po_check.main(["po_check.py", "example", "mr", "3", "7"]) == 0
    assert "PO" in capsys.readouterr().out


def test_example_config_has_po_usernames():
    cfg = json.loads((MOD / "projects" / "example.json").read_text())
    assert cfg["po_usernames"] == ["alice"]
