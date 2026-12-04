#!/usr/bin/env python3
"""Tests for gl.py (shared GitLab helper): retries, write policy, error detection."""
import pathlib
import sys

MOD = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD))

import pytest

import gl

CFG = {"repo_path": "/ex", "gitlab_host": "gitlab.example.com"}


def test_write_empty_reply_runs_once(monkeypatch):
    calls = []

    def fake_run(cmd, cwd=None, input=None):
        calls.append(cmd)
        return 0, "", ""

    monkeypatch.setattr(gl, "run", fake_run)
    with pytest.raises(gl.NotFresh) as ei:
        gl.api(CFG, "projects/1/issues", "POST", {"title": "t"})
    assert len(calls) == 1
    assert "stan nieznany" in str(ei.value)


def test_get_empty_then_nonempty_retries(monkeypatch):
    calls = []

    def fake_run(cmd, cwd=None, input=None):
        calls.append(cmd)
        if len(calls) == 1:
            return 0, "", ""
        return 0, '{"ok": true}', ""

    monkeypatch.setattr(gl, "run", fake_run)
    out = gl.api(CFG, "projects/1/worktrees")
    assert out == {"ok": True}
    assert len(calls) == 2


def test_403_dict_raises(monkeypatch):
    def fake_run(cmd, cwd=None, input=None):
        return 1, '{"message": "403 Forbidden"}', ""

    monkeypatch.setattr(gl, "run", fake_run)
    with pytest.raises(gl.NotFresh) as ei:
        gl.api(CFG, "projects/1/issues")
    assert "403 Forbidden" in str(ei.value)


def test_write_sends_content_type_and_payload(monkeypatch):
    captured = {}

    def fake_run(cmd, cwd=None, input=None):
        captured["cmd"] = cmd
        captured["input"] = input
        return 0, '{"id": 1}', ""

    monkeypatch.setattr(gl, "run", fake_run)
    out = gl.api(CFG, "projects/1/issues", "POST", {"title": "t"})
    cmd = captured["cmd"]
    assert "--method" in cmd
    assert "--input" in cmd
    assert "-H" in cmd
    assert "Content-Type: application/json" in cmd
    assert captured["input"] == '{"title": "t"}'
    assert out == {"id": 1}
