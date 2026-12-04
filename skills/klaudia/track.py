#!/usr/bin/env python3
"""Klaudia's tracker writer: notes, labels, close and new issues via GitLab.

Read-only by default, every write needs --apply. Content always comes
from a file (--body-file) and goes through `glab api --input -`, never from a
quoted command-line argument. Stdlib only, shares gl.py with collect.py.

Usage:
  track.py help|how
  track.py note <project> mr:<iid>|issue:<iid> --body-file F [--expect-sha SHA]
  track.py label <project> mr:<iid>|issue:<iid> --add L [--remove L] [--apply]
  track.py close <project> mr:<iid>|issue:<iid> [--body-file F] [--apply]
  track.py issue <project> --title T --body-file F [--labels L] [--force-new] [--apply]

<project> is a name from projects/<name>.json next to this script, or a path
to such a file. Exit codes: 0 ok (or "already there"), 1 usage/blocked,
2 data not fresh (SSO proxy returned HTML, or API error), 3 head moved since
--expect-sha, 4 unknown @login in the content.

Examples:
  track.py note example mr:12 --body-file review.md --expect-sha a1b2c3d4
  track.py note example issue:7 --body-file answer.md
  track.py label example mr:12 --add workflow::done --remove workflow::blocked --apply
  track.py close example issue:7 --body-file closing.md --apply
  track.py issue example --title "Move the onboarding doc to the docs repo" --body-file spec.md --labels documentation --apply
"""
import argparse
import hashlib
import json
import pathlib
import re
import sys
import urllib.parse

import gl


class Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)


def build_parser():
    p = _Parser(prog="track.py", description="Bezpieczne zapisy Klaudii w GitLabie.")
    sub = p.add_subparsers(dest="command", required=True)

    pn = sub.add_parser("note")
    pn.add_argument("project")
    pn.add_argument("target")
    pn.add_argument("--body-file", required=True)
    pn.add_argument("--expect-sha")
    pn.add_argument("--apply", action="store_true")

    pl = sub.add_parser("label")
    pl.add_argument("project")
    pl.add_argument("target")
    pl.add_argument("--add")
    pl.add_argument("--remove")
    pl.add_argument("--apply", action="store_true")

    pc = sub.add_parser("close")
    pc.add_argument("project")
    pc.add_argument("target")
    pc.add_argument("--body-file")
    pc.add_argument("--apply", action="store_true")

    pi = sub.add_parser("issue")
    pi.add_argument("project")
    pi.add_argument("--title", required=True)
    pi.add_argument("--body-file", required=True)
    pi.add_argument("--labels")
    pi.add_argument("--force-new", action="store_true")
    pi.add_argument("--apply", action="store_true")

    return p


def parse_target(word):
    m = re.match(r"^(mr|issue):(\d+)$", word)
    if not m:
        raise Usage(f"target musi być mr:<iid> albo issue:<iid>, dostałem: {word!r}")
    return m.group(1), int(m.group(2))


def obj_path(cfg, kind, iid):
    return f"{gl.proj(cfg)}/{'merge_requests' if kind == 'mr' else 'issues'}/{iid}"


def notes_path(cfg, kind, iid):
    return f"{obj_path(cfg, kind, iid)}/notes"


def fetch_state(cfg, kind, iid):
    obj = gl.api(cfg, obj_path(cfg, kind, iid))
    notes = gl.api(cfg, f"{notes_path(cfg, kind, iid)}?sort=desc&per_page=20")
    return obj, notes


def read_body(arg):
    try:
        text = pathlib.Path(arg).read_text()
    except OSError as e:
        raise Usage(f"nie mogę odczytać pliku treści {arg}: {e.strerror or e}")
    if not text.strip():
        raise Usage(f"plik treści jest pusty: {arg}")
    return text


def sha_check(obj, expect):
    """--expect-sha may be a short SHA. Return (ok, head-info)."""
    if len(expect) < 7:
        raise Usage("--expect-sha musi mieć co najmniej 7 znaków")
    head = obj.get("sha") or ""
    if not head:
        return False, "brak head na obiekcie"
    if head.startswith(expect):
        return True, ""
    return False, head


_AT = re.compile(r"(?<![\w.])@([A-Za-z0-9_][A-Za-z0-9_.-]*)")


def strip_code(text):
    """Drop fenced code blocks and inline code, which may contain @s that are not mentions."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`[^`]*`", " ", text)
    return text


def extract_logins(text):
    names = set()
    for m in _AT.finditer(strip_code(text)):
        n = m.group(1).rstrip(".-")
        if n and n != "all":
            names.add(n)
    return names


def check_logins(cfg, text):
    """Any @login in the content must be a real project member (exit 4)."""
    names = extract_logins(text)
    if not names:
        return
    proj = gl.proj(cfg)
    found = set()
    for n in names:
        hits = gl.api(cfg, f"{proj}/members/all?query={urllib.parse.quote(n)}")
        found.update(h["username"] for h in hits)
    unknown = sorted(names - found)
    if unknown:
        for n in unknown:
            print(f"nieznany @login (poza członkami projektu): @{n}", file=sys.stderr)
        raise _Blocked(4)


class _Blocked(Exception):
    def __init__(self, code):
        self.code = code


def norm(s):
    return " ".join(s.split())


def find_existing_note(notes, body):
    target = hashlib.sha256(body.encode("utf-8")).hexdigest()
    for n in notes:
        if hashlib.sha256(n.get("body", "").encode("utf-8")).hexdigest() == target:
            return n
    return None


def describe_state(obj, notes):
    parts = [f"state={obj.get('state')}", f"labels={obj.get('labels') or []}"]
    if "sha" in obj:
        parts.append(f"head={obj['sha'][:8]}")
    parts.append(f"notes={len(notes)}")
    if notes:
        last = notes[0]
        parts.append(f"ostatnia: {last['author']['username']} ({last['created_at'][:10]}) {last['body'][:200]!r}")
    return "; ".join(parts)


def print_dryrun(method, path, payload, obj, notes):
    print(f"METODA: {method}")
    print(f"ŚCIEŻKA: {path}")
    shown = {k: (v[:300] + "…" if isinstance(v, str) and len(v) > 300 else v) for k, v in payload.items()}
    print(f"PAYLOAD: {json.dumps(shown, ensure_ascii=False)}")
    print(f"STAN: {describe_state(obj, notes)}")


def obj_url(cfg, kind, iid):
    return f"https://{cfg['gitlab_host']}/{cfg['gitlab_project']}/-/{'merge_requests' if kind == 'mr' else 'issues'}/{iid}"


def note_url(cfg, kind, iid, nid):
    return f"{obj_url(cfg, kind, iid)}#note_{nid}"


def cmd_note(cfg, args, apply):
    kind, iid = parse_target(args.target)
    body = read_body(args.body_file)
    obj, notes = fetch_state(cfg, kind, iid)
    existing = find_existing_note(notes, body)
    if existing is not None:
        print(f"już jest: note {existing['id']}")
        return 0
    check_logins(cfg, body)
    if args.expect_sha and kind == "mr":
        ok, headinfo = sha_check(obj, args.expect_sha)
        if not ok:
            msg = f"head nie pasuje do {args.expect_sha}: {headinfo}; zrób diff przed notatką"
            if apply:
                print(msg, file=sys.stderr)
                return 3
            print(f"OSTRZEŻENIE (dry run): {msg}", file=sys.stderr)
    path = notes_path(cfg, kind, iid)
    payload = {"body": body}
    if not apply:
        print_dryrun("POST", path, payload, obj, notes)
        return 0
    note = gl.api(cfg, path, "POST", payload)
    reread = gl.api(cfg, f"{path}/{note['id']}")
    if norm(reread["body"]) != norm(body):
        print(f"OSTRZEŻENIE: treść po zapisie różni się od wysłanej (nota {note['id']})", file=sys.stderr)
    print(note_url(cfg, kind, iid, note["id"]))
    return 0


def cmd_label(cfg, args, apply):
    kind, iid = parse_target(args.target)
    if not args.add and not args.remove:
        raise Usage("label wymaga --add i/lub --remove")
    obj, notes = fetch_state(cfg, kind, iid)
    payload = {}
    if args.add:
        payload["add_labels"] = args.add
    if args.remove:
        payload["remove_labels"] = args.remove
    if not apply:
        print_dryrun("PUT", obj_path(cfg, kind, iid), payload, obj, notes)
        return 0
    gl.api(cfg, obj_path(cfg, kind, iid), "PUT", payload)
    print(f"{obj_url(cfg, kind, iid)} (labels po zapisie)")
    return 0


def cmd_close(cfg, args, apply):
    kind, iid = parse_target(args.target)
    body = read_body(args.body_file) if args.body_file else None
    obj, notes = fetch_state(cfg, kind, iid)
    payload = {"state_event": "close"}
    if not apply:
        print_dryrun("PUT", obj_path(cfg, kind, iid), payload, obj, notes)
        if body:
            print(f"NOTATKA ZAMYKAJĄCA (pierwsze 300): {''.join(body[:300].splitlines())}")
        return 0
    if body:
        check_logins(cfg, body)
    if obj.get("state") == "closed":
        print(f"już zamknięte: {obj_url(cfg, kind, iid)}")
    else:
        gl.api(cfg, obj_path(cfg, kind, iid), "PUT", payload)
    if body:
        existing = find_existing_note(notes, body)
        if existing is not None:
            print(f"już jest: note {existing['id']}")
        else:
            note = gl.api(cfg, notes_path(cfg, kind, iid), "POST", {"body": body})
            print(note_url(cfg, kind, iid, note["id"]))
    else:
        print(obj_url(cfg, kind, iid))
    return 0


def find_duplicates(cfg, title):
    """One query per word (GitLab ANDs the whole phrase, which can miss). Merge by iid."""
    words = sorted({w for w in re.findall(r"\w+", title) if len(w) > 2}, key=len, reverse=True)[:3]
    if not words:
        return []
    proj = gl.proj(cfg)
    by_id = {}
    count = {}
    for w in words:
        q = urllib.parse.quote(w)
        res = gl.api(cfg, f"{proj}/issues?search={q}&in=title,description&scope=all&state=all&per_page=20")
        for it in res:
            iid = it["iid"]
            if iid not in by_id:
                by_id[iid] = it
                count[iid] = 0
            count[iid] += 1
    return sorted(by_id.values(), key=lambda it: count[it["iid"]], reverse=True)


def cmd_issue(cfg, args, apply):
    title = args.title
    body = read_body(args.body_file)
    if not title.strip():
        raise Usage("issue wymaga --title")
    check_logins(cfg, title + "\n" + body)
    payload = {"title": title, "description": body}
    if args.labels:
        payload["labels"] = args.labels
    hits = find_duplicates(cfg, title)
    if hits:
        print("Duplikaty (otwarte i zamknięte):")
        for i in hits:
            print(f"  #{i['iid']} {i['state']} {i['title']}")
    if not apply:
        print_dryrun("POST", f"{gl.proj(cfg)}/issues", payload, {"state": "brak", "labels": []}, [])
        return 0
    if hits and not args.force_new:
        print("znaleziono duplikaty; potwierdź --force-new, żeby mimo to utworzyć", file=sys.stderr)
        return 1
    iss = gl.api(cfg, f"{gl.proj(cfg)}/issues", "POST", payload)
    print(obj_url(cfg, "issue", iss["iid"]))
    return 0


HELP_EXAMPLES = """\
Przykłady:

  track.py note example mr:12 --body-file review.md --expect-sha a1b2c3d4
  # sucha próba: pokaże metodę, ścieżkę, payload i stan MR. --expect-sha może być
  # skróconym SHA (min. 7 znaków); jeśli head nie pasuje, sucha próba ostrzega,
  # a --apply kończy się kodem 3.

  track.py label example mr:12 --add workflow::done --remove workflow::blocked
  # sucha próba; dodaj --apply, żeby wykonać. add/remove są idempotentne.

  track.py close example issue:7 --body-file closing.md
  # sucha próba; --apply zamknie i doda notatkę kończącą (sucha próba ją pokazuje).

  track.py issue example --title "Move the onboarding doc" --body-file spec.md --labels documentation
  # sucha próba: przeszuka duplikaty po 2 do 3 najdłuższych słowach tytułu (osobno,
  # potem scala) i pokaże trafienia. --apply utworzy; z trafieniami wymaga --force-new.
"""


def run(argv):
    if len(argv) < 2 or argv[1] in ("help", "how", "-h", "--help"):
        print(__doc__)
        print(HELP_EXAMPLES)
        return 0
    args = build_parser().parse_args(argv[1:])
    cfg = gl.load_config(args.project)
    dispatch = {"note": cmd_note, "label": cmd_label, "close": cmd_close, "issue": cmd_issue}
    return dispatch[args.command](cfg, args, args.apply)


def main(argv):
    try:
        return run(argv)
    except SystemExit as e:
        return int(e.code or 0)
    except _Blocked as b:
        return b.code
    except gl.NotFresh as e:
        print(str(e), file=sys.stderr)
        return 2
    except Usage as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
