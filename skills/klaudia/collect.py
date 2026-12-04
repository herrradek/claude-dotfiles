#!/usr/bin/env python3
"""Klaudia's data collector: one call, fresh refs, standard metrics as JSON.

Usage:
  collect.py help                         how to use it (also: how, -h, --help)
  collect.py preflight <project>          fetch + API reachability only
  collect.py status <project> [options]   full metric set
      --days N        window for "merged / opened / closed" (default 7)
      --since-sha SHA count commits on main after a declared freeze
      --out FILE      write the JSON to FILE (also on failure) and print a
                      short summary to stdout instead of the full JSON
      --no-snapshot   do not write the snapshot + last.json
  collect.py delta <project> [--against last|PLIK] [--out FILE]
      current status diffed vs last.json (or a file) - only what changed
  collect.py mrs <project> [iid ...] [--mine] [--notes N] [--out FILE]
      per-MR summary; default is open MRs, --mine filters to yours
  collect.py queue <project> [--out FILE] open MRs waiting for review
  collect.py wait-pipeline <project> <mr:IID|REF> [--timeout 900]
      poll a pipeline to its final state, print result and failed jobs
  collect.py merged <project> --since DAYS [--out FILE]
      merged MRs, flagged if no approval and no note by someone else

<project> is a name from projects/<name>.json next to this script, or a path
to such a file. Stdlib only. Per-MR API calls run in parallel (8 workers) and
merged MR reviews are cached in ~/.cache/klaudia/<project>. A full status
also snapshots the result to projects/<project>/snapshots/<ISO>.json and
refreshes last.json. Exit code 2 means "data is not fresh, do not report
numbers" (fetch failed, SSO proxy returned HTML, ambiguous ref, API error).
"""
import argparse
import collections
import concurrent.futures
import datetime as dt
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse

import gl

HERE = gl.HERE
CACHE_DIR = pathlib.Path(os.path.expanduser("~")) / ".cache" / "klaudia"
API_WORKERS = 8
POLL_INTERVAL = 30
TODO_RE = re.compile(r"\b(?:TODO|FIXME|HACK|XXX)\b")
SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")


class Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)


def git(cfg, *args):
    rc, out, err = gl.run(["git", *args], cwd=cfg["repo_path"])
    if "ambiguous" in err:
        raise gl.NotFresh(f"ambiguous ref in git {' '.join(args)}: {err.strip()}")
    if rc != 0:
        raise gl.NotFresh(f"git {' '.join(args)} failed: {err.strip()[:300]}")
    return out.strip()


def api_all(cfg, path, pages=5):
    """Fetch pages of 100; return (items, truncated). True when the page limit
    was reached with every page full."""
    sep = "&" if "?" in path else "?"
    items = []
    truncated = False
    for page in range(1, pages + 1):
        batch = gl.api(cfg, f"{path}{sep}per_page=100&page={page}")
        items.extend(batch)
        if len(batch) < 100:
            break
    else:
        truncated = True
    return items, truncated


def ref(cfg):
    return f"refs/remotes/{cfg['remote']}/{cfg['branch']}"


def age_days(ts):
    return round((dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 86400, 1)


def _parse_ts(ts):
    """Parse a GitLab ISO timestamp (either 'Z' or '+00:00' suffix) to aware datetime."""
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def preflight(cfg):
    rc, _, err = gl.run(["git", "fetch", cfg["remote"], "--prune"], cwd=cfg["repo_path"])
    if rc != 0:
        raise gl.NotFresh(f"git fetch {cfg['remote']} failed: {err.strip()[:300]}")
    gl.api(cfg, gl.proj(cfg))
    head = git(cfg, "log", "-1", "--format=%h %cI %an | %s", ref(cfg))
    return {"fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "ref": ref(cfg), "head": head}


def git_metrics(cfg, since_sha):
    r = ref(cfg)
    weeks = []
    for w in range(4):
        args = ["rev-list", "--count", f"--since={7 * (w + 1)} days ago", r]
        if w:
            args.insert(3, f"--until={7 * w} days ago")
        weeks.append(int(git(cfg, *args)))
    per_day = collections.Counter(git(cfg, "log", "--since=14 days ago", "--format=%cd", "--date=short", r).split())
    authors = collections.Counter(git(cfg, "log", "--since=7 days ago", "--no-merges", "--format=%an", r).splitlines())
    out = {
        "commits_per_week_newest_first": weeks,
        "merges_7d": int(git(cfg, "rev-list", "--count", "--merges", "--since=7 days ago", r)),
        "commits_per_day_14d": dict(sorted(per_day.items())),
        "authors_7d": dict(authors.most_common()),
    }
    if since_sha:
        out["since_sha"] = {
            "sha": since_sha,
            "commits": int(git(cfg, "rev-list", "--count", f"{since_sha}..{r}")),
            "merges": git(cfg, "log", "--merges", "--first-parent", "--format=%h %cI | %s", f"{since_sha}..{r}").splitlines(),
        }
    return out


def branches_metrics(cfg):
    remote = cfg["remote"]
    main = ref(cfg)
    prefix = f"refs/remotes/{remote}/"
    rc, out, err = gl.run(["git", "for-each-ref",
                           "--format=%(refname) %(committerdate:iso8601-strict)",
                           prefix], cwd=cfg["repo_path"])
    if rc != 0:
        raise gl.NotFresh(f"git for-each-ref failed: {err.strip()[:300]}")
    rows = []
    for line in out.splitlines():
        if not line.strip():
            continue
        full, _, cdate = line.partition(" ")
        if not full.startswith(prefix):
            continue
        b = full[len(prefix):]
        if not b or b == cfg["branch"] or b == "HEAD":
            continue
        try:
            ab = git(cfg, "rev-list", "--left-right", "--count", f"{main}...{full}")
        except gl.NotFresh:
            ab = ""
        behind = ahead = 0
        if ab:
            # rev-list --left-right --count main...branch gives "left right":
            # left = commits only in main (= branch is behind), right = only in
            # branch (= branch is ahead).
            parts = ab.split()
            if parts:
                behind = int(parts[0])
            if len(parts) > 1:
                ahead = int(parts[1])
        rows.append({"branch": b, "committer": cdate, "age_days": age_days(cdate),
                     "ahead": ahead, "behind": behind})
    unmerged = [x for x in rows if x["ahead"] > 0]
    oldest_unmerged = max(unmerged, key=lambda x: x["age_days"], default=None)
    return {"count": len(rows), "oldest_unmerged": oldest_unmerged, "branches": rows}


def todo_metrics(cfg):
    rc, out, err = gl.run(["git", "grep", "-c", "-E", "TODO|FIXME|HACK|XXX", ref(cfg)], cwd=cfg["repo_path"])
    if rc not in (0, 1):
        raise gl.NotFresh(f"git grep failed: {err.strip()[:300]}")
    counts = {}
    for line in out.splitlines():
        fn, _, n = line.rpartition(":")
        counts[fn] = int(n) if n.isdigit() else 1
    total = sum(counts.values())
    return {"file_count": len(counts), "total": total,
            "by_file": dict(sorted(counts.items(), key=lambda kv: -kv[1])[:20])}


def mr_review(cfg, m):
    """Approvals and notes by someone other than the author (and not a bot)."""
    p = gl.proj(cfg)
    bots = set(cfg.get("bot_users", []) or [])
    approvals = gl.api(cfg, f"{p}/merge_requests/{m['iid']}/approvals")
    notes, _ = api_all(cfg, f"{p}/merge_requests/{m['iid']}/notes?sort=desc", pages=2)
    human = [n for n in notes if not n["system"] and n["author"]["username"] not in bots]
    others = sorted({n["author"]["username"] for n in human if n["author"]["username"] != m["author"]["username"]})
    last = human[0] if human else None
    approved_by = [a["user"]["username"] for a in approvals.get("approved_by", [])
                   if a.get("user", {}).get("username") not in bots]
    return {
        "approved_by": approved_by,
        "other_reviewers_with_notes": others,
        "last_note": last and {"at": last["created_at"], "by": last["author"]["username"], "text": last["body"][:200]},
    }


def _updated_key(m):
    return str(m.get("updated_at") or m.get("created_at") or f"sha-{(m.get('sha') or '')[:12]}")


def _cache_file(cfg, m):
    return CACHE_DIR / cfg["name"] / f"mr-{m['iid']}-{_updated_key(m)}.json"


def cached_mr_review(cfg, m):
    """Reviews for merged MRs are cached by (iid, updated_at): the server is
    not asked again for an MR that has not changed since the last run."""
    cfile = _cache_file(cfg, m)
    try:
        if cfile.exists():
            data = json.loads(cfile.read_text())
            if data.get("updated_at") == _updated_key(m):
                return data["review"]
    except (OSError, ValueError, KeyError):
        pass
    review = mr_review(cfg, m)
    try:
        cfile.parent.mkdir(parents=True, exist_ok=True)
        cfile.write_text(json.dumps({"updated_at": _updated_key(m), "review": review}, ensure_ascii=False))
    except OSError:
        pass
    return review


def _open_mr_row(cfg, m):
    p = gl.proj(cfg)
    d = gl.api(cfg, f"{p}/merge_requests/{m['iid']}")
    return {
        "iid": m["iid"], "title": m["title"], "author": m["author"]["username"],
        "reviewers": [r["username"] for r in m["reviewers"]], "labels": m["labels"],
        "draft": m["draft"], "age_days": age_days(m["created_at"]), "idle_days": age_days(m["updated_at"]),
        "merge_status": d.get("detailed_merge_status"),
        "pipeline": (d.get("head_pipeline") or {}).get("status"), "head": m["sha"][:8],
        **mr_review(cfg, m),
    }


def open_mrs(cfg):
    items, truncated = api_all(cfg, f"{gl.proj(cfg)}/merge_requests?state=opened")
    with concurrent.futures.ThreadPoolExecutor(max_workers=API_WORKERS) as ex:
        return list(ex.map(lambda m: _open_mr_row(cfg, m), items)), truncated


def _merged_mr_row(cfg, m, since):
    return {"iid": m["iid"], "title": m["title"], "author": m["author"]["username"],
            "merged_by": (m.get("merged_by") or {}).get("username"), "merged_at": m["merged_at"],
            "updated_at": m.get("updated_at"), **cached_mr_review(cfg, m)}


def merged_mrs(cfg, days):
    since_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    since = since_dt.isoformat()
    items, truncated = api_all(cfg, f"{gl.proj(cfg)}/merge_requests?state=merged&updated_after={since}")
    items = [m for m in items if m.get("merged_at") and _parse_ts(m["merged_at"]) >= since_dt]
    with concurrent.futures.ThreadPoolExecutor(max_workers=API_WORKERS) as ex:
        return list(ex.map(lambda m: _merged_mr_row(cfg, m, since), items)), truncated


def _test_jobs_present(cfg, job_names):
    pats = cfg.get("test_job_patterns", []) or []
    for pat in pats:
        rx = re.compile(pat)
        if any(rx.search(n) for n in job_names):
            return True
    return False


def _pipeline_row(cfg, pl):
    jobs, _ = api_all(cfg, f"{gl.proj(cfg)}/pipelines/{pl['id']}/jobs", pages=1)
    names = [j["name"] for j in jobs]
    return {
        "id": pl["id"], "sha": pl["sha"][:8], "status": pl["status"], "created_at": pl["created_at"],
        "jobs": sorted(names),
        "no_test_job": pl["status"] == "success" and not _test_jobs_present(cfg, names),
        "failed_jobs": [{"name": j["name"], "reason": j.get("failure_reason"), "duration": j.get("duration")}
                        for j in jobs if j["status"] == "failed"],
    }


def pipelines(cfg, n=15):
    pls = gl.api(cfg, f"{gl.proj(cfg)}/pipelines?ref={cfg['branch']}&per_page={n}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=API_WORKERS) as ex:
        return list(ex.map(lambda pl: _pipeline_row(cfg, pl), pls))


def issues_extra(cfg, days):
    out = {}
    for projname in (cfg.get("extra_issue_projects", []) or []):
        pp = "projects/" + urllib.parse.quote(projname, safe="")
        opened, truncated = api_all(cfg, f"{pp}/issues?state=opened")
        out[projname] = {"open": len(opened), "truncated": truncated}
    return out


def issues(cfg, days):
    p = gl.proj(cfg)
    since_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    since = since_dt.isoformat()
    opened, opened_trunc = api_all(cfg, f"{p}/issues?state=opened")
    closed, closed_trunc = api_all(cfg, f"{p}/issues?state=closed&updated_after={since}")
    closed_in_window = [i for i in closed if i.get("closed_at") and _parse_ts(i["closed_at"]) >= since_dt]
    high = cfg.get("high_priority_label")
    done_lbl = cfg.get("done_label", "Done")
    opened_in_window = [i for i in opened if _parse_ts(i["created_at"]) >= since_dt]
    high_rows = ([{"iid": i["iid"], "title": i["title"], "assignees": [a["username"] for a in i["assignees"]]}
                  for i in opened if high in i["labels"]]
                 if high else [])
    return {
        "open": len(opened),
        "open_unassigned": sum(1 for i in opened if not i["assignees"]),
        "opened_in_window": len(opened_in_window),
        "closed_in_window": len(closed_in_window),
        "closed_without_mr_hint": [i["iid"] for i in closed_in_window if not i.get("merge_requests_count")],
        "open_with_done_label": sum(1 for i in opened if done_lbl in i["labels"]),
        "labels": dict(collections.Counter(l for i in opened for l in i["labels"]).most_common(25)),
        "high_priority": high_rows,
        "high_priority_unassigned": [{"iid": i["iid"], "title": i["title"]}
                                     for i in opened if high in i["labels"] and not i["assignees"]],
        "extra_projects": issues_extra(cfg, days),
        "truncated": opened_trunc or closed_trunc,
    }


def project_gates(cfg):
    d = gl.api(cfg, gl.proj(cfg))
    keys = ["only_allow_merge_if_pipeline_succeeds", "only_allow_merge_if_all_discussions_are_resolved",
            "merge_method", "merge_pipelines_enabled", "merge_trains_enabled"]
    tags = gl.api(cfg, f"{gl.proj(cfg)}/repository/tags?per_page=10")
    try:
        rules = gl.api(cfg, f"{gl.proj(cfg)}/approval_rules")
    except gl.NotFresh:
        rules = []
    approval_rules = [
        {"name": r.get("name"), "rule_type": r.get("rule_type"), "approvals_required": r.get("approvals_required"),
         "eligible": [u["username"] for u in (r.get("eligible_approvers") or [])]}
        for r in rules if isinstance(r, dict)]
    return {"settings": {k: d.get(k) for k in keys},
            "approval_rules": approval_rules,
            "latest_tags": [{"name": t["name"], "sha": t["commit"]["id"][:8]} for t in tags]}


def derived(data):
    merged = data["merged"]
    load = collections.Counter(r for m in data["open_mrs"] for r in m["reviewers"])
    gate = data["gates"]["settings"]
    red = [p for p in data["pipelines"] if p["status"] == "failed"]
    return {
        "merged_without_approval": [m["iid"] for m in merged if not m["approved_by"]],
        "merged_without_approval_and_without_other_notes":
            [m["iid"] for m in merged if not m["approved_by"] and not m["other_reviewers_with_notes"]],
        "merged_by_author": [m["iid"] for m in merged if m["merged_by"] == m["author"]],
        "red_main_pipelines": f"{len(red)}/{len(data['pipelines'])}",
        "red_main_reasons": dict(collections.Counter(j["reason"] for p in red for j in p["failed_jobs"])),
        "red_main_despite_gate": bool(red) and bool(gate.get("only_allow_merge_if_pipeline_succeeds")),
        "open_mrs_without_reviewer": [m["iid"] for m in data["open_mrs"] if not m["reviewers"] and not m["draft"]],
        "open_mrs_conflict_or_red": [m["iid"] for m in data["open_mrs"]
                                     if m["merge_status"] == "conflict" or m["pipeline"] == "failed"],
        "reviewer_queue": dict(load.most_common()),
    }


def status(cfg, days, since_sha):
    data = {"preflight": preflight(cfg), "window_days": days}
    data["git"] = git_metrics(cfg, since_sha)
    data["remote_branches"] = branches_metrics(cfg)
    data["todo_markers"] = todo_metrics(cfg)
    data["gates"] = project_gates(cfg)
    data["pipelines"] = pipelines(cfg)
    data["open_mrs"], data["open_mrs_truncated"] = open_mrs(cfg)
    data["merged"], data["merged_truncated"] = merged_mrs(cfg, days)
    data["issues"] = issues(cfg, days)
    data["derived"] = derived(data)
    return data


def snapshot_dir(cfg):
    return HERE / "projects" / cfg["name"] / "snapshots"


def persist_snapshot(cfg, data):
    d = snapshot_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    iso = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = d / f"{iso}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    (d / "last.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return path


def load_reference(cfg, against):
    if against and against != "last":
        try:
            return json.loads(pathlib.Path(against).read_text())
        except OSError as e:
            raise Usage(f"nie mogę odczytać pliku odniesienia {against}: {e.strerror or e}")
    path = snapshot_dir(cfg) / "last.json"
    if not path.exists():
        raise Usage("brak last.json; najpierw zrób `status` albo wskaż --against PLIK")
    return json.loads(path.read_text())


def cmd_delta(cfg, days, since_sha, against):
    cur = status(cfg, days, since_sha)
    ref = load_reference(cfg, against)

    def cmap(d, key):
        return {m["iid"]: m for m in d.get(key, [])}

    cur_open, ref_open = cmap(cur, "open_mrs"), cmap(ref, "open_mrs")
    cur_merged, ref_merged = cmap(cur, "merged"), cmap(ref, "merged")
    changes = []
    for iid in sorted(set(cur_open) - set(ref_open)):
        changes.append({"type": "mr_new", "iid": iid, "title": cur_open[iid]["title"],
                        "author": cur_open[iid]["author"]})
    for iid in sorted(set(ref_open) - set(cur_open)):
        changes.append({"type": "mr_done", "iid": iid, "title": ref_open[iid]["title"]})
    for iid in sorted(set(cur_merged) - set(ref_merged)):
        changes.append({"type": "mr_merged", "iid": iid, "title": cur_merged[iid]["title"]})
    for iid in sorted(set(cur_open) & set(ref_open)):
        c, r = cur_open[iid], ref_open[iid]
        if sorted(c["labels"]) != sorted(r.get("labels", [])):
            changes.append({"type": "labels", "iid": iid,
                            "from": sorted(r.get("labels", [])), "to": sorted(c["labels"])})
        if sorted(c["reviewers"]) != sorted(r.get("reviewers", [])):
            changes.append({"type": "reviewers", "iid": iid,
                            "from": sorted(r.get("reviewers", [])), "to": sorted(c["reviewers"])})
    ref_pipes = {p["id"] for p in ref.get("pipelines", [])}
    for p in sorted(cur["pipelines"], key=lambda x: x["id"]):
        if p["id"] not in ref_pipes:
            changes.append({"type": "pipeline", "id": p["id"], "sha": p["sha"], "status": p["status"]})
    if cur["gates"]["settings"] != ref.get("gates", {}).get("settings", {}):
        changes.append({"type": "gates", "from": ref.get("gates", {}).get("settings", {}),
                        "to": cur["gates"]["settings"]})
    for k in ("open", "open_unassigned", "opened_in_window", "closed_in_window"):
        c = cur["issues"].get(k)
        r = ref.get("issues", {}).get(k)
        if c is not None and c != r:
            changes.append({"type": "counter", "key": k, "was": r, "now": c})
    return {"fresh": True, "compared_against": against if against else "last", "changes": changes}


def glab_user(cfg):
    return gl.api(cfg, "user")["username"]


def _last_pipeline_summary(cfg, iid):
    d = gl.api(cfg, f"{gl.proj(cfg)}/merge_requests/{iid}")
    hp = d.get("head_pipeline") or {}
    if not hp.get("id"):
        return None
    jobs, _ = api_all(cfg, f"{gl.proj(cfg)}/pipelines/{hp['id']}/jobs", pages=1)
    return {"id": hp["id"], "status": hp.get("status"),
            "failed_jobs": [{"name": j["name"], "reason": j.get("failure_reason")}
                            for j in jobs if j["status"] == "failed"]}


def _head_changed_since_last_note(head_short, human_notes, me):
    if me is None:
        return None
    for n in human_notes:
        if n["author"]["username"] != me:
            continue
        m = SHA_RE.search(n["body"])
        if m:
            return head_short[:8] != m.group(0)[:8]
    return None


def cmd_mrs(cfg, args):
    p = gl.proj(cfg)
    me = glab_user(cfg) if args.mine else None
    if args.iids:
        selected = [gl.api(cfg, f"{p}/merge_requests/{i}") for i in args.iids]
    else:
        items, _ = api_all(cfg, f"{p}/merge_requests?state=opened")
        selected = items
        if me is not None:
            selected = [d for d in selected
                        if me == d["author"]["username"]
                        or me in [r["username"] for r in d["reviewers"]]]
    n = args.notes or 0
    rows = []
    for d in selected:
        notes, _ = api_all(cfg, f"{p}/merge_requests/{d['iid']}/notes?sort=desc", pages=2)
        human = [x for x in notes if not x["system"]]
        rows.append({
            "iid": d["iid"], "state": d["state"], "title": d["title"],
            "labels": d["labels"], "reviewers": [r["username"] for r in d["reviewers"]],
            "head": d["sha"][:8], "detailed_merge_status": d.get("detailed_merge_status"),
            "last_pipeline": _last_pipeline_summary(cfg, d["iid"]),
            "last_notes": [{"at": x["created_at"], "by": x["author"]["username"], "text": x["body"][:200]}
                           for x in human[:n]],
            "head_changed_since_my_last_note": _head_changed_since_last_note(d["sha"], human, me),
        })
    return {"fresh": True, "mrs": rows}


def _reviewer_events(notes):
    events = []
    for x in notes:
        if not x.get("system"):
            continue
        txt = x["body"]
        removed = any(w in txt for w in ("removed", "unassigned", "from review"))
        for who in re.findall(r"@([A-Za-z0-9_.-]+)", txt):
            events.append({"at": x["created_at"], "user": who, "event": "removed" if removed else "added"})
    return events


def cmd_queue(cfg):
    p = gl.proj(cfg)
    items, _ = api_all(cfg, f"{p}/merge_requests?state=opened")
    rows = []
    for m in items:
        notes, _ = api_all(cfg, f"{p}/merge_requests/{m['iid']}/notes?sort=desc", pages=2)
        rows.append({
            "iid": m["iid"], "title": m["title"], "author": m["author"]["username"],
            "reviewers": [r["username"] for r in m["reviewers"]], "labels": m["labels"],
            "draft": m["draft"], "age_days": age_days(m["created_at"]),
            "needs_reviewer": not m["reviewers"] and not m["draft"],
            "ready_for_review": (not m["draft"])
                and any("ready" in l.lower() for l in m["labels"]),
            "reviewer_events": _reviewer_events(notes),
        })
    rows.sort(key=lambda x: (not x["needs_reviewer"], not x["ready_for_review"], x["age_days"]))
    return {"fresh": True, "queue": rows}


def cmd_wait(cfg, args):
    p = gl.proj(cfg)
    if args.target.startswith("mr:"):
        iid = int(args.target.split(":", 1)[1])
        mr = gl.api(cfg, f"{p}/merge_requests/{iid}")
        hp = mr.get("head_pipeline") or {}
        pid = hp.get("id")
        if not pid:
            return {"fresh": True, "status": "no_pipeline", "mr": iid}
        base = {"mr": iid}
    else:
        pipes = gl.api(cfg, f"{p}/pipelines?ref={args.target}&per_page=1")
        if not pipes:
            return {"fresh": True, "status": "no_pipeline", "ref": args.target}
        pid = pipes[0]["id"]
        base = {"ref": args.target}
    deadline = time.time() + args.timeout
    cur_status = None
    head_sha = ""
    while True:
        pl = gl.api(cfg, f"{p}/pipelines/{pid}")
        cur_status = pl["status"]
        head_sha = pl.get("sha", "")
        if cur_status in ("success", "failed", "canceled", "skipped"):
            break
        if time.time() > deadline:
            return {"fresh": True, **base, "status": "timeout", "last": cur_status, "pipeline": pid}
        time.sleep(POLL_INTERVAL)
    jobs, _ = api_all(cfg, f"{p}/pipelines/{pid}/jobs", pages=1)
    failed = [{"name": j["name"], "reason": j.get("failure_reason")}
              for j in jobs if j["status"] == "failed"]
    return {"fresh": True, **base, "status": cur_status, "pipeline": pid,
            "sha": head_sha[:8], "failed_jobs": failed}


def cmd_merged(cfg, days):
    rows, truncated = merged_mrs(cfg, days)
    for r in rows:
        r["no_approval_and_no_other_note"] = (not r["approved_by"]) and (not r["other_reviewers_with_notes"])
    return {"fresh": True, "since_days": days, "merged": rows, "truncated": truncated}


def build_parser():
    p = _Parser(prog="collect.py", description="Zbiera metryki statusu projektu z GitLaba i gita.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("help")

    ps = sub.add_parser("status")
    ps.add_argument("project")
    ps.add_argument("--days", type=int, default=7)
    ps.add_argument("--since-sha")
    ps.add_argument("--out")
    ps.add_argument("--no-snapshot", action="store_true")

    pp = sub.add_parser("preflight")
    pp.add_argument("project")

    pd = sub.add_parser("delta")
    pd.add_argument("project")
    pd.add_argument("--days", type=int, default=7)
    pd.add_argument("--since-sha")
    pd.add_argument("--against", default="last")
    pd.add_argument("--out")

    pm = sub.add_parser("mrs")
    pm.add_argument("project")
    pm.add_argument("iids", nargs="*", type=int)
    pm.add_argument("--mine", action="store_true")
    pm.add_argument("--notes", type=int, default=0)
    pm.add_argument("--out")

    pq = sub.add_parser("queue")
    pq.add_argument("project")
    pq.add_argument("--out")

    pw = sub.add_parser("wait-pipeline")
    pw.add_argument("project")
    pw.add_argument("target")
    pw.add_argument("--timeout", type=int, default=900)

    pmg = sub.add_parser("merged")
    pmg.add_argument("project")
    pmg.add_argument("--since", type=int, required=True)
    pmg.add_argument("--out")
    return p


def write_out_on_failure(argv, err):
    if "--out" in argv:
        i = argv.index("--out")
        if i + 1 < len(argv):
            pathlib.Path(argv[i + 1]).write_text(json.dumps(err, ensure_ascii=False))


def summarize_status(data, path):
    pre = data["preflight"]
    toks = pre["head"].split()
    print(f"fresh: {data['fresh']}")
    print(f"head: {toks[0] if toks else '?'} {toks[1] if len(toks) > 1 else '?'}")
    print(f"commits 7d: {data['git']['commits_per_week_newest_first'][0]}")
    print(f"merged 7d: {len(data['merged'])}")
    print(f"open MRs: {len(data['open_mrs'])}")
    print(f"red pipelines: {data['derived']['red_main_pipelines']}")
    print(f"issues open: {data['issues']['open']}")
    print(f"zapisano: {path}")


def summarize_generic(data, path):
    print(f"fresh: {data.get('fresh')}")
    for key in ("mrs", "queue", "merged"):
        if key in data:
            print(f"{key}: {len(data[key])}")
    if "changes" in data:
        print(f"changes: {len(data['changes'])}")
    print(f"zapisano: {path}")


def _finish(args, result, summarize_fn):
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if getattr(args, "out", None):
        pathlib.Path(args.out).write_text(text)
        summarize_fn(result, args.out)
    else:
        print(text)
    return 0


def run(argv):
    if len(argv) < 2 or argv[1] in ("help", "how", "-h", "--help"):
        print(__doc__)
        return 0
    args = build_parser().parse_args(argv[1:])
    cfg = gl.load_config(args.project)
    cmd = args.command
    if cmd == "preflight":
        result = preflight(cfg)
        print(json.dumps({"fresh": True, **result}, ensure_ascii=False, indent=1))
        return 0
    if cmd == "status":
        result = status(cfg, args.days, args.since_sha)
        data = {"fresh": True, **result}
        text = json.dumps(data, ensure_ascii=False, indent=1)
        if not args.no_snapshot:
            sfile = persist_snapshot(cfg, data)
            print(f"snapshot: {sfile}", file=sys.stderr)
        if args.out:
            pathlib.Path(args.out).write_text(text)
            summarize_status(data, args.out)
        else:
            print(text)
        return 0
    if cmd == "delta":
        return _finish(args, cmd_delta(cfg, args.days, args.since_sha, args.against), summarize_generic)
    if cmd == "mrs":
        return _finish(args, cmd_mrs(cfg, args), summarize_generic)
    if cmd == "queue":
        return _finish(args, cmd_queue(cfg), summarize_generic)
    if cmd == "wait-pipeline":
        print(json.dumps(cmd_wait(cfg, args), ensure_ascii=False, indent=1))
        return 0
    if cmd == "merged":
        return _finish(args, cmd_merged(cfg, args.since), summarize_generic)
    raise Usage(f"unknown command {cmd}")


def main(argv):
    try:
        return run(argv)
    except SystemExit as e:
        return int(e.code or 0)
    except Usage as e:
        print(str(e), file=sys.stderr)
        return 1
    except gl.NotFresh as e:
        err = {"fresh": False, "error": str(e),
               "raw_excerpt": (getattr(e, "raw", "") or "")[:500]}
        write_out_on_failure(argv, err)
        print(json.dumps(err, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
