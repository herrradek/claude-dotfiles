"""Shared GitLab helpers for Klaudia's collect.py and track.py.

Both tools live next to this module. Paths to skill files are resolved
relative to this module so the same files work from the staging copy and
from the live ~/.claude/skills/klaudia directory.
"""
import json
import pathlib
import subprocess
import sys
import urllib.parse

HERE = pathlib.Path(__file__).resolve().parent

TIMEOUT = 120


class NotFresh(Exception):
    """Raised when numbers would come from stale or unreachable data."""

    def __init__(self, message, raw=None):
        super().__init__(message)
        self.raw = raw


def run(cmd, cwd=None, input=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, input=input, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise NotFresh(f"timeout po {TIMEOUT}s: {' '.join(cmd)}")
    return p.returncode, p.stdout, p.stderr


def load_config(arg):
    path = pathlib.Path(arg)
    if not path.exists():
        path = HERE / "projects" / f"{arg}.json"
    if not path.exists():
        sys.exit(f"config not found: {arg} (looked in {HERE / 'projects'})")
    cfg = json.loads(path.read_text())
    if cfg.get("repo_path"):
        cfg["repo_path"] = str(pathlib.Path(cfg["repo_path"]).expanduser())
    return cfg


def api(cfg, path, method="GET", payload=None):
    """Call the GitLab API.

    GET is retried up to 3 times on an empty reply (glab's update banner and
    one flaky empty response). Writes are sent exactly once: an empty reply
    after a write means the object changed on the server and we cannot tell
    what happened, so we raise NotFresh instead of posting again (a retry
    could create duplicate notes). HTML (an SSO proxy page) or a non-empty error
    object ({"message": ...} / {"error": ...}) raises NotFresh too.
    """
    is_write = method != "GET"
    cmd = ["glab", "api", "--hostname", cfg["gitlab_host"]]
    if is_write:
        cmd += ["--method", method]
    cmd.append(path)
    if payload is not None:
        cmd += ["--input", "-", "-H", "Content-Type: application/json"]
    attempts = 1 if is_write else 3
    body = ""
    err = ""
    for _ in range(attempts):
        rc, out, err = run(cmd, cwd=cfg["repo_path"], input=json.dumps(payload) if payload is not None else None)
        body = out.lstrip()
        if body:
            break
    if body.startswith("<"):
        raise NotFresh("GitLab returned HTML (SSO proxy returned HTML: re-authenticate the network/SSO session; a new token will not fix it).", raw=body[:500])
    if not body:
        if is_write:
            raise NotFresh("stan nieznany, sprawdź obiekt przed ponowieniem")
        raise NotFresh(f"empty API response for {path}: {err.strip()[:200]}")
    parsed = json.JSONDecoder(strict=False).raw_decode(body)[0]
    if rc != 0 or (isinstance(parsed, dict) and ("message" in parsed or "error" in parsed)):
        detail = parsed if isinstance(parsed, dict) else body[:200]
        raise NotFresh(f"GitLab API błąd ({rc}) dla {path}: {json.dumps(detail, ensure_ascii=False)[:300]}", raw=body[:500])
    return parsed


def proj(cfg):
    return "projects/" + urllib.parse.quote(cfg["gitlab_project"], safe="")
