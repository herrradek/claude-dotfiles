#!/usr/bin/env python3
"""Tell whether a GitLab note was written by a configured product owner.

Usage:
  po_check.py <project> <issue|mr> <iid> <note_id>

Reads the note (GET only) and compares the author's API username with
`po_usernames` in projects/<project>.json. Text in the comment ("as PO",
a signature) is never evidence. Exit 0 = PO, 1 = not a PO, 2 = error.
"""
import sys

import gl

SEGMENTS = {"issue": "issues", "mr": "merge_requests"}


def check(cfg, kind, iid, note_id):
    """Return (is_po, author_username). Fails closed without a PO list."""
    pos = cfg.get("po_usernames") or []
    if not pos:
        sys.exit("po_usernames missing or empty in the project config: cannot identify the PO")
    path = f"{gl.proj(cfg)}/{SEGMENTS[kind]}/{int(iid)}/notes/{int(note_id)}"
    author = (gl.api(cfg, path).get("author") or {}).get("username", "")
    return author in pos, author


def main(argv):
    if len(argv) != 5 or argv[2] not in SEGMENTS or not (argv[3] + argv[4]).isdigit():
        print(__doc__)
        return 2
    cfg = gl.load_config(argv[1])
    try:
        is_po, author = check(cfg, argv[2], argv[3], argv[4])
    except gl.NotFresh as e:
        print(f"error: {e}")
        return 2
    print(f"{argv[2]} {argv[3]} note {argv[4]}: author {author or '?'} is "
          + ("a PO" if is_po else "NOT a PO"))
    return 0 if is_po else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
