#!/usr/bin/env python3
"""Tests for track.py using a monkeypatched gl.api (no network, no writes)."""
import pathlib
import sys

MOD = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD))

import gl
import track


class FakeApi:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, cfg, path, method="GET", payload=None):
        self.calls.append((method, path, payload))
        for key, val in self.responses.items():
            if path.endswith(key):
                return val
        raise AssertionError(f"no canned response for {method} {path}")


def body(tmp_path, text):
    f = tmp_path / "b.md"
    f.write_text(text)
    return f


MR_OBJ = {"state": "opened", "labels": ["review"], "sha": "a1b2c3d4e5f6", "iid": 12, "id": 120}
NOTE_POST = {"id": 999, "body": "sent", "author": {"username": "klaudia"}}
MEMBERS = {"members/all?query=alice": [{"username": "alice"}]}


def test_note_dry_run_prints_and_does_not_write(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        **MEMBERS,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(body(tmp_path, "hello @alice"))])
    out = capsys.readouterr().out
    assert rc == 0
    assert "METODA: POST" in out
    assert "merge_requests/12/notes" in out
    assert "state=opened" in out
    assert "head=a1b2c3d4" in out
    methods = [m for m, _, _ in fake.calls]
    assert "POST" not in methods


def test_note_apply_posts_and_returns_url(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        "merge_requests/12/notes/999": {"body": "hello @alice", "id": 999},
        **MEMBERS,
    })
    fake.responses["merge_requests/12/notes"] = NOTE_POST
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(body(tmp_path, "hello @alice")), "--apply"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "note_999" in out
    post = [c for c in fake.calls if c[0] == "POST"]
    assert len(post) == 1
    assert post[0][2] == {"body": "hello @alice"}


def test_note_idempotent_existing_content(monkeypatch, tmp_path, capsys):
    text = "Review: ok"
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [{"id": 5, "body": text, "author": {"username": "x"}}],
        "merge_requests/12": MR_OBJ,
        **MEMBERS,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(body(tmp_path, text)), "--apply"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "już jest: note 5" in out
    assert all(m != "POST" for m, _, _ in fake.calls)


def test_expect_sha_mismatch_exit3(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        **MEMBERS,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(body(tmp_path, "hi @alice")),
                     "--expect-sha", "ffffffff", "--apply"])
    err = capsys.readouterr().err
    assert rc == 3
    assert "head nie pasuje do" in err
    assert all(m != "POST" for m, _, _ in fake.calls)


def test_unknown_login_exit4(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        "members/all?query=nieznajomy": [],
        "members/all?query=alice": [{"username": "alice"}],
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(body(tmp_path, "hi @alice @nieznajomy")), "--apply"])
    err = capsys.readouterr().err
    assert rc == 4
    assert "@nieznajomy" in err


def test_issue_dry_run_lists_duplicates(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "in=title,description&scope=all&state=all&per_page=20": [
            {"iid": 7, "state": "opened", "title": "Move the onboarding doc to docs"}],
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "issue", "example", "--title", "Move the onboarding doc to the docs repo",
                     "--body-file", str(body(tmp_path, "opis bez @"))])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Duplikaty" in out
    assert "#7" in out
    assert all(m != "POST" for m, _, _ in fake.calls)


def test_short_sha_passes(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        "merge_requests/12/notes/999": {"body": "hello @alice", "id": 999},
        **MEMBERS,
    })
    fake.responses["merge_requests/12/notes"] = NOTE_POST
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(body(tmp_path, "hello @alice")),
                     "--expect-sha", "a1b2c3d4", "--apply"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "note_999" in captured.out


def test_wrong_sha_dry_run_warns_not_exit(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        **MEMBERS,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(body(tmp_path, "hi @alice")),
                     "--expect-sha", "fffffff"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "OSTRZEŻENIE" in captured.err
    assert all(m != "POST" for m, _, _ in fake.calls)


def test_login_email_and_trailing_dot_ignored(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        "members/all?query=bob": [{"username": "bob"}],
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file",
                     str(body(tmp_path, "kontakt alice@example.com zobacz @bob."))])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert all("example.com" not in p for _, p, _ in fake.calls)


def test_code_block_logins_ignored(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file",
                     str(body(tmp_path, "```\n@alice\n```"))])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert all("members/all" not in p for _, p, _ in fake.calls)


def test_find_duplicates_merges_per_word(monkeypatch):
    calls = []

    def fake(cfg, path, method="GET", payload=None):
        calls.append(path)
        if "search=alfa&" in path:
            return [{"iid": 1, "title": "alfa x", "state": "opened"}]
        if "search=bravo&" in path:
            return [{"iid": 1, "title": "alfa x", "state": "opened"},
                    {"iid": 2, "title": "bravo y", "state": "closed"}]
        if "search=charlie&" in path:
            return [{"iid": 2, "title": "bravo y", "state": "closed"},
                    {"iid": 3, "title": "charlie z", "state": "opened"}]
        return []

    monkeypatch.setattr(gl, "api", fake)
    hits = track.find_duplicates({"gitlab_project": "acme/widget"}, "alfa bravo charlie")
    assert len(calls) == 3
    ids = [h["iid"] for h in hits]
    assert ids[-1] == 3
    assert 1 in ids[:2] and 2 in ids[:2]


def test_collect_imports_shared_gl(capsys):
    import collect
    assert collect.gl is gl
    assert callable(collect.gl.api)
    assert collect.git_metrics is not None


# --- review fixes: label, close, missing body file ---

def test_label_dry_run_no_put(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "label", "example", "mr:12", "--add", "workflow::done"])
    methods = [m for m, _, _ in fake.calls]
    assert rc == 0
    assert "PUT" not in methods
    assert "METODA: PUT" in capsys.readouterr().out


def test_label_apply_one_put(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "label", "example", "mr:12", "--add", "workflow::done", "--remove", "todo", "--apply"])
    puts = [c for c in fake.calls if c[0] == "PUT"]
    assert rc == 0
    assert len(puts) == 1
    assert puts[0][2] == {"add_labels": "workflow::done", "remove_labels": "todo"}


def test_close_apply_with_note(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
        "merge_requests/12/notes": {"id": 501, "body": "zamykam"},
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "close", "example", "mr:12",
                     "--body-file", str(body(tmp_path, "zamykam")), "--apply"])
    methods = [m for m, _, _ in fake.calls]
    assert rc == 0
    assert methods.count("PUT") == 1
    assert methods.count("POST") == 1
    assert any(c[0] == "PUT" and c[2] == {"state_event": "close"} for c in fake.calls)


def test_close_apply_without_note(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "close", "example", "mr:12", "--apply"])
    methods = [m for m, _, _ in fake.calls]
    assert rc == 0
    assert methods.count("PUT") == 1
    assert "POST" not in methods


def test_close_already_closed_skips_put(monkeypatch, tmp_path, capsys):
    closed = {**MR_OBJ, "state": "closed"}
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": closed,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "close", "example", "mr:12", "--apply"])
    assert rc == 0
    assert not any(m == "PUT" for m, _, _ in fake.calls)
    assert "już zamknięte" in capsys.readouterr().out


def test_close_note_idempotent(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [{"id": 60, "body": "zamykam"}],
        "merge_requests/12": MR_OBJ,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "close", "example", "mr:12",
                     "--body-file", str(body(tmp_path, "zamykam")), "--apply"])
    methods = [m for m, _, _ in fake.calls]
    assert rc == 0
    assert methods.count("PUT") == 1          # closes (open object)
    assert "POST" not in methods              # closing note already there
    assert "już jest: note 60" in capsys.readouterr().out


def test_missing_body_file_exit1(monkeypatch, tmp_path, capsys):
    fake = FakeApi({
        "merge_requests/12/notes?sort=desc&per_page=20": [],
        "merge_requests/12": MR_OBJ,
    })
    monkeypatch.setattr(gl, "api", fake)
    rc = track.main(["track.py", "note", "example", "mr:12", "--body-file", str(tmp_path / "nope.md")])
    err = capsys.readouterr().err
    assert rc == 1
    assert "nie mogę odczytać pliku treści" in err
    assert "Traceback" not in err
