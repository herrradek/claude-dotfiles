"""Reviewer adapters for the review eval runner. One function per reviewer, registered in REVIEWERS.

Every adapter gets a trial context (dict) and starts a FRESH session (no resume, no shared thread):
  checkout   throwaway copy of head_sha (git archive), the only tree the reviewer may read
  trial_dir  where the transcript, final answer and meta go
  brief      full review brief text
  image      test image of the case (or None)
  timeout    seconds; max_credits (Codex only) kills a run whose credit delta passes it
  effort, docker (Codex options)
It returns {"status": ok|error|skipped|timeout|budget-killed, "text": final answer, "tokens", "credits",
"cost_usd", "model", "note"}. Transcripts are written to trial_dir by the adapter.

Read-only per adapter:
- codex: `codex exec -s read-only` (no writes anywhere, no network, so no Docker either). `docker=True`
  switches to workspace-write limited to the throwaway checkout with network on, because Codex opens the
  docker socket only with network.
- claude-*: `--permission-mode dontAsk` with an allowlist: Read/Grep/Glob inside the checkout and one
  docker form (`docker run --rm --network none -v <checkout>:/repo -w /repo/app <image> ...`); anything
  else is denied without a prompt. No user/project settings or MCP servers are loaded.
- opencode: the herdr crew reviewer profile (crew.json + crew-review.json through
  crew_oc_config.py), docker allowed on the checkout only, edits only in its own work folder.
"""
import fnmatch
import json
import os
import pathlib
import subprocess
import threading
import time
import urllib.error
import urllib.request

HERDR = pathlib.Path(os.environ.get("HERDR_SKILL_DIR", pathlib.Path.home() / ".claude" / "skills" / "herdr"))
CODEX_USAGE = HERDR / "scripts" / "codex_usage.py"
OC_CONFIG = HERDR / "opencode" / "crew.json"
OC_REVIEW_CONFIG = HERDR / "opencode" / "crew-review.json"
OC_CONFIG_SCRIPT = HERDR / "scripts" / "crew_oc_config.py"
CREW_ENV = pathlib.Path(os.environ.get("CREW_CONFIG", pathlib.Path.home() / ".config" / "herdr-crew" / "crew.env"))
SCRUB = ("GITLAB_*", "GLAB_*", "GH_*", "GITHUB_*", "*_TOKEN", "*_TOKEN_*", "*_PAT", "*_SECRET", "*_SECRET_*",
         "*PASSWORD*")
SCRUB_KEEP = ("ANTHROPIC_*", "OPENAI_*", "OPENCODE_*", "CODEX_*", "CLAUDE_*")
POLL_S = 15
CREDIT_POLL_S = 60
MSG = "Please carry out the code review described below.\n\n"


# ---- shared helpers ---------------------------------------------------------------------------------

def scrubbed_env(env=None):
    """Same rule as herdr crew.sh: reviewers never hold tracker credentials."""
    env = dict(os.environ if env is None else env)
    drop = [k for k in env if any(fnmatch.fnmatchcase(k, p) for p in SCRUB)
            and not any(fnmatch.fnmatchcase(k, p) for p in SCRUB_KEEP)]
    return {k: v for k, v in env.items() if k not in drop}


def crew_settings():
    """KEY=value lines of the herdr owner settings (crew.env); an environment variable wins."""
    out = {}
    if CREW_ENV.is_file():
        for raw in CREW_ENV.read_text().splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    out.update({k: v for k, v in os.environ.items() if k.startswith("CREW_")})
    return out


def codex_used():
    try:
        r = subprocess.run(["python3", str(CODEX_USAGE), "used"], capture_output=True, text=True, timeout=60)
        return float(r.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def settled_used(read=None, gap=30, tries=10, sleep=time.sleep):
    """Usage read until two reads `gap` s apart agree. Returns (value, settled)."""
    read = read or codex_used
    prev = read()
    for _ in range(tries):
        sleep(gap)
        cur = read()
        if cur is not None and prev is not None and abs(cur - prev) < 0.01:
            return cur, True
        prev = cur
    return prev, False


def supervise(cmd, *, cwd, env, stdin_text, stdout_path, stderr_path, timeout, credit_guard=None):
    """Run cmd to completion; kill on timeout or when credit_guard() returns True. Returns (rc, status)."""
    with open(stdout_path, "w") as out, open(stderr_path, "w") as err:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
                                stdout=out, stderr=err, text=True)
        if stdin_text:
            threading.Thread(target=lambda: (proc.stdin.write(stdin_text), proc.stdin.close()), daemon=True).start()
        start = last_credit = time.monotonic()
        while proc.poll() is None:
            time.sleep(POLL_S)
            now = time.monotonic()
            if now - start > timeout:
                proc.kill()
                proc.wait()
                return proc.returncode, "timeout"
            if credit_guard and now - last_credit >= CREDIT_POLL_S:
                last_credit = now
                if credit_guard():
                    proc.kill()
                    proc.wait()
                    return proc.returncode, "budget-killed"
        return proc.returncode, "ok" if proc.returncode == 0 else "error"


def result(status, text="", **kw):
    return {"status": status, "text": text, "tokens": kw.get("tokens"), "credits": kw.get("credits"),
            "cost_usd": kw.get("cost_usd"), "model": kw.get("model"), "note": kw.get("note", "")}


# ---- codex ------------------------------------------------------------------------------------------

def codex_command(checkout, last_path, *, model, effort, docker):
    cmd = ["codex", "exec", "--json", "--ephemeral", "--skip-git-repo-check", "-C", checkout,
           "-m", model, "-c", f'model_reasoning_effort="{effort}"', "-c", 'approval_policy="never"',
           "-o", last_path]
    if docker:
        cmd += ["-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=true"]
    else:
        cmd += ["-s", "read-only"]
    return cmd + ["-"]          # prompt from stdin


def _events(text):
    for raw in (text or "").splitlines():
        try:
            yield json.loads(raw)
        except json.JSONDecodeError:
            continue


def codex_tokens(events_text):
    tot = {"input": 0, "cached": 0, "output": 0}
    for e in _events(events_text):
        if e.get("type") == "turn.completed":
            u = e.get("usage") or {}
            tot["input"] += u.get("input_tokens", 0)
            tot["cached"] += u.get("cached_input_tokens", 0)
            tot["output"] += u.get("output_tokens", 0)
    return tot


def codex_last_message(events_text):
    msgs = [e["item"].get("text", "") for e in _events(events_text)
            if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "agent_message"]
    return msgs[-1] if msgs else ""


def run_codex(ctx):
    model = ctx.get("model") or crew_settings().get("CREW_CX_MODEL")
    if not model:
        return result("skipped", note="no Codex model: set CREW_CX_MODEL in crew.env or pass --model")
    t = pathlib.Path(ctx["trial_dir"])
    last = t / "final.md"
    cmd = codex_command(ctx["checkout"], str(last), model=model, effort=ctx.get("effort") or "high",
                        docker=bool(ctx.get("docker")))
    before, settled = settled_used()
    limit = ctx.get("max_credits")

    def guard():
        now = codex_used()
        return before is not None and now is not None and limit is not None and now - before > limit

    rc, status = supervise(cmd, cwd=ctx["checkout"], env=scrubbed_env(), stdin_text=MSG + ctx["brief"],
                           stdout_path=t / "transcript.jsonl", stderr_path=t / "stderr.log",
                           timeout=ctx["timeout"], credit_guard=guard if limit else None)
    after, settled_after = settled_used(tries=6)
    events = (t / "transcript.jsonl").read_text()
    text = last.read_text() if last.is_file() else codex_last_message(events)
    credits = round(after - before, 2) if before is not None and after is not None else None
    if status == "ok" and credits is not None and limit is not None and credits > limit:
        status = "over-budget"
    return result(status, text, tokens=codex_tokens(events), credits=credits, model=model,
                  note=f"exit {rc}; meter settled before={settled} after={settled_after}; sandbox {'workspace-write+network (docker)' if ctx.get('docker') else 'read-only'}")


# ---- claude -----------------------------------------------------------------------------------------

def claude_command(model, checkout, image):
    allowed = [f"Read(/{checkout}/**)", f"Grep(/{checkout}/**)", f"Glob(/{checkout}/**)"]
    if image:
        allowed.append(f"Bash(docker run --rm --network none -v {checkout}:/repo -w /repo/app {image} *)")
    return ["claude", "-p", "--model", model, "--output-format", "json", "--no-session-persistence",
            "--permission-mode", "dontAsk", "--setting-sources", "", "--strict-mcp-config",
            "--tools", "Read,Grep,Glob,Bash", "--allowedTools", *allowed]


def parse_claude_output(text):
    try:
        d = json.loads(text)
    except json.JSONDecodeError:
        return {"text": "", "cost_usd": None, "tokens": None, "model": None, "error": "unparseable output"}
    u = d.get("usage") or {}
    models = list((d.get("modelUsage") or {}).keys())
    return {"text": d.get("result") or "", "cost_usd": d.get("total_cost_usd"),
            "tokens": {"input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0),
                       "cache_read": u.get("cache_read_input_tokens", 0)},
            "model": ",".join(models) or None, "error": "is_error" if d.get("is_error") else None}


def _claude(model):
    def run_claude(ctx):
        t = pathlib.Path(ctx["trial_dir"])
        cmd = claude_command(model, ctx["checkout"], ctx.get("image"))
        rc, status = supervise(cmd, cwd=ctx["checkout"], env=scrubbed_env(), stdin_text=MSG + ctx["brief"],
                               stdout_path=t / "transcript.json", stderr_path=t / "stderr.log",
                               timeout=ctx["timeout"])
        p = parse_claude_output((t / "transcript.json").read_text())
        (t / "final.md").write_text(p["text"])
        if p["error"] and status == "ok":
            status = "error"
        return result(status, p["text"], tokens=p["tokens"], cost_usd=p["cost_usd"], model=p["model"] or model,
                      note=f"exit {rc}")
    run_claude.__name__ = f"run_claude_{model}"
    return run_claude


# ---- opencode (the crew model through the gateway) -----------------------------------------------------

def gateway_verdict(code, body):
    """None when one real chat completion came back with text, else 'skip: <why>'."""
    if code != 200:
        return f"skip: gateway returned {code}"
    try:
        msg = json.loads(body)["choices"][0]["message"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        return "skip: gateway answered 200 without a completion"
    return None if (msg.get("content") or msg.get("reasoning_content")) else "skip: empty completion"


def gateway_check(settings):
    key = pathlib.Path(os.path.expanduser(settings.get("CREW_API_KEY_FILE", ""))).read_text().strip()
    req = urllib.request.Request(
        settings["CREW_BASE_URL"].rstrip("/") + "/chat/completions",
        data=json.dumps({"model": settings["CREW_MODEL"], "max_tokens": 16,
                         "messages": [{"role": "user", "content": "Reply with the word ok."}]}).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return gateway_verdict(r.status, r.read().decode())
    except urllib.error.HTTPError as e:
        return gateway_verdict(e.code, "")
    except (urllib.error.URLError, OSError) as e:
        return f"skip: gateway unreachable ({e})"


def opencode_final_text(events_text):
    texts = [((e.get("part") or {}).get("text") or "") for e in _events(events_text)
             if e.get("type") == "text"]
    texts = [x for x in texts if x.strip()]
    return texts[-1] if texts else ""


def opencode_tokens(events_text):
    tot = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0}
    for e in _events(events_text):
        if e.get("type") == "step_finish":
            t = (e.get("part") or {}).get("tokens") or {}
            tot["input"] += t.get("input", 0)
            tot["output"] += t.get("output", 0)
            tot["reasoning"] += t.get("reasoning", 0)
            tot["cache_read"] += (t.get("cache") or {}).get("read", 0)
    return tot


def run_opencode(ctx):
    settings = crew_settings()
    try:
        verdict = gateway_check(settings)
    except (KeyError, OSError) as e:
        verdict = f"skip: crew settings incomplete ({e})"
    if verdict:
        return result("skipped", note=verdict)
    t = pathlib.Path(ctx["trial_dir"])
    name = "eval-reviewer"
    work = t / "work"
    (work / name).mkdir(parents=True, exist_ok=True)
    cfg = t / "crew.json"
    env = {**os.environ, **{k: settings[k] for k in settings if k.startswith("CREW_")},
           "CREW_WORK_ROOT": str(work), "CREW_MAIN_REPO": ctx["repo"]}
    r = subprocess.run(["python3", str(OC_CONFIG_SCRIPT), str(OC_CONFIG), str(cfg), name, "0", "1",
                        ctx["checkout"], str(OC_REVIEW_CONFIG)], env=env, capture_output=True, text=True)
    if r.returncode:
        return result("error", note=f"crew_oc_config failed: {r.stderr.strip()[:300]}")
    env = scrubbed_env({**os.environ, "OPENCODE_CONFIG": str(cfg), "XDG_DATA_HOME": str(t / "ocdata"),
                        "OPENCODE_DISABLE_CLAUDE_CODE_SKILLS": "1", "OPENCODE_DISABLE_AUTOUPDATE": "1",
                        "OPENCODE_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS": "600000"})
    (t / "brief.md").write_text(ctx["brief"])
    cmd = ["opencode", "run", "--standalone", "--format", "json", "--title", f"eval-{t.name}",
           MSG + ctx["brief"]]
    rc, status = supervise(cmd, cwd=ctx["checkout"], env=env, stdin_text=None,
                           stdout_path=t / "transcript.jsonl", stderr_path=t / "stderr.log",
                           timeout=ctx["timeout"])
    events = (t / "transcript.jsonl").read_text()
    text = opencode_final_text(events)
    (t / "final.md").write_text(text)
    return result(status, text, tokens=opencode_tokens(events), model=settings.get("CREW_MODEL"), note=f"exit {rc}; crew reviewer profile")


REVIEWERS = {
    "codex": run_codex,
    "opencode": run_opencode,
    "claude-sonnet": _claude("sonnet"),
    "claude-opus": _claude("opus"),
}
