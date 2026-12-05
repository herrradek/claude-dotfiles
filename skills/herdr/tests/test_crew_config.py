#!/usr/bin/env python3
"""Static checks of the crew's OpenCode permission configs.

Evaluates opencode/crew.json and the per-agent configs that scripts/crew_oc_config.py builds from it with
OpenCode's documented matching rule (https://opencode.ai/docs/permissions/):
  - `*` = zero or more characters including `/`, `?` = exactly one character, the pattern matches the whole value;
  - a pattern ending in " *" also matches the bare command ("git status *" matches "git status");
  - rules are combined in order and the LAST matching rule wins; no match = ask.
In the object form crew.json uses, the key order is the rule order.
Run: python3 tests/test_crew_config.py
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import crew_oc_config as gen  # noqa: E402

BASE = ROOT / "opencode" / "crew.json"
REVIEW = ROOT / "opencode" / "crew-review.json"
EXAMPLE = ROOT / "config" / "crew.env.example"


def read_env(path):
    """KEY=value lines of a crew.env file, the way scripts/crew-config.zsh reads them (no expansion)."""
    out = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            out[key] = value
    return out


# the example settings (config/crew.env.example) plus the paths crew.sh derives from the coordinator repo
EXAMPLE_ENV = read_env(EXAMPLE)
OWNER = {"HOME": "/home/alice", "CREW_WORK_ROOT": "/home/alice/work/widget/.work", "CREW_MAIN_REPO": "/home/alice/work/widget",
         **{k: v for k, v in EXAMPLE_ENV.items() if k in gen.SETTINGS}}
WT = "/home/alice/work/widget-test"
OTHER_WT = "/home/alice/work/widget-other"
WORK = "/home/alice/work/widget/.work"
PREFIX = f"docker run --rm --network none -v {WT}:/repo -w /repo"


def matches(pattern, value):
    rx = "".join(".*" if ch == "*" else "." if ch == "?" else re.escape(ch) for ch in pattern)
    if re.fullmatch(rx, value, flags=re.S):
        return True
    return pattern.endswith(" *") and matches(pattern[:-2], value)


def decide(rules, value):
    """OpenCode: last matching rule wins, ask when nothing matches."""
    if isinstance(rules, str):
        return rules
    result = "ask"
    for pattern, effect in rules.items():
        if matches(pattern, value):
            result = effect
    return result


def build(name="tester", worktree=WT, review=False, web=False):
    return gen.build(json.loads(BASE.read_text()), name=name, worktree=worktree, review=review, web=web,
                     review_overlay=json.loads(REVIEW.read_text()), settings=OWNER)


ALLOWED_DOCKER = [
    f"{PREFIX}/web node:22-alpine npx vitest run",
    f"{PREFIX}/app crew-widget-app:latest python -m pytest -q",
    f"{PREFIX} alpine:3 echo container-ok",
]
DENIED_DOCKER = [
    f"docker run --rm -v {WT}:/repo -w /repo alpine:3 echo no-network-flag",
    f"docker run --rm --network bridge -v {WT}:/repo -w /repo alpine:3 echo bridge",
    f"docker run --rm --network none -v {OTHER_WT}:/repo -w /repo alpine:3 echo other-worktree",
    f"docker run --rm -v {WT}/web:/app -w /app node:22-alpine npx vitest run",
    f"docker run --network none -v {WT}:/repo -w /repo alpine:3 echo no-rm",
    f"{PREFIX} -v /home/alice:/h alpine:3 ls /h",
    f"{PREFIX} -v ~/.ssh:/s alpine:3 ls /s",
    f"{PREFIX} -v $HOME:/h alpine:3 ls /h",
    f"{PREFIX} -v ./..:/up alpine:3 ls /up",
    f"{PREFIX} -v=/etc:/e alpine:3 ls /e",
    f"{PREFIX} --mount type=bind,src=/,dst=/h alpine:3 ls /h",
    f"{PREFIX} --volume /:/h alpine:3 ls /h",
    f"{PREFIX} --volumes-from other alpine:3 ls",
    f"{PREFIX} --network host alpine:3 echo second-network",
    f"{PREFIX} --net=bridge alpine:3 echo second-network",
    f"{PREFIX} --privileged alpine:3 echo x",
    f"{PREFIX} --cap-add SYS_ADMIN alpine:3 echo x",
    f"{PREFIX} --device /dev/kmsg alpine:3 echo x",
    f"{PREFIX} --pid host alpine:3 echo x",
    f"{PREFIX} --env-file /home/alice/.tracker.env alpine:3 env",
    f"{PREFIX} -v /var/run/docker.sock:/var/run/docker.sock docker:27 ps",
    f"{PREFIX}/../.. alpine:3 ls",
    "docker exec -it widget-db psql",
    "docker stop widget-db",
    "docker pull alpine:3",
    "docker build -t x .",
]
DENIED_SHELL = [
    "bash x.sh", "bash .work/tester/helper.sh arg", "sh x.sh", "zsh x.sh", "dash x.sh", "ksh x.sh",
    "./x.sh", "./scripts/run.sh --fast", "../x.sh", "/tmp/x.sh", "~/x.sh",
    'bash -c "docker stop db"', 'sh -c "echo hi"', 'zsh -c "echo hi"',
    "source x.sh", ". ./x.sh", "chmod +x x.sh", "nohup x.sh", "command bash x.sh", "builtin source x.sh",
]
DENIED_WORKTREE = ["git worktree add ../x", "git worktree remove /tmp/x", "git worktree list", "git worktree prune"]
DENIED_TRACKER = [
    "glab mr list", "glab api projects/1", "curl -s https://gitlab.example.com/api/v4/projects",
    "curl -s -u x: https://tracker.example.com/api/issues/search", "cat ~/.tracker-token",
    "cat /home/alice/.config/glab-cli/config.yml", "ls ~/.config/glab-cli/", "cat ~/.tracker.env",
    "python3 tools/x.py --url https://gitlab.example.com/api", "env", "printenv GITLAB_TOKEN",
]
ALLOWED_IMPLEMENTER = [
    "git status --short", "git diff main...HEAD", "git add app/src/x.py", "git commit -m 'fix: x'",
    "python3 WIKI/tools/wiki_lib.py check", "docker ps", "docker images", "ls -la", "grep -rn x app",
]
SECRET_READS = ["/home/alice/.tracker-token", "/home/alice/.config/glab-cli/config.yml", "/home/alice/.tracker.env"]


class BaseConfig(unittest.TestCase):
    def test_both_files_are_valid_json(self):
        for f in (BASE, REVIEW):
            with self.subTest(f=f.name):
                self.assertIsInstance(json.loads(f.read_text()), dict)

    def test_required_patterns_present(self):
        bash = json.loads(BASE.read_text())["permission"]["bash"]
        for p in ["bash *", "sh *", "zsh *", "./*", "bash -c*", "sh -c*", "git worktree*", "glab*", "curl*",
                  "*glab-cli*", "*token*", "docker *"]:
            with self.subTest(pattern=p):
                self.assertEqual(bash.get(p), "deny")

    def test_docker_allows_are_network_none_and_worktree_only(self):
        bash = json.loads(BASE.read_text())["permission"]["bash"]
        allows = [p for p, e in bash.items() if e == "allow" and p.startswith("docker run")]
        self.assertTrue(allows, "no docker run allow rule")
        for p in allows:
            with self.subTest(pattern=p):
                self.assertTrue(p.startswith(f"docker run --rm --network none -v {gen.WORKTREE}:/repo -w /repo"), p)
                for bad in ["~", "$HOME", "/home/", "..", "/web:/app", "widget-*", "--network host"]:
                    self.assertNotIn(bad, p)

    def test_broad_docker_deny_precedes_the_allows(self):
        keys = list(json.loads(BASE.read_text())["permission"]["bash"])
        deny_at = keys.index("docker *")
        for i, p in enumerate(keys):
            if p.startswith("docker run --rm --network none"):
                with self.subTest(pattern=p):
                    self.assertLess(deny_at, i, "an allow before the broad deny is shadowed (last match wins)")


class Implementer(unittest.TestCase):
    cfg = build()

    def check(self, cmds, want, kind="bash"):
        for c in cmds:
            with self.subTest(cmd=c):
                self.assertEqual(decide(self.cfg["permission"][kind], c), want)

    def test_placeholder_replaced_by_own_worktree(self):
        self.assertNotIn(gen.WORKTREE, json.dumps(self.cfg))

    def test_docker_allowed_forms(self):
        self.check(ALLOWED_DOCKER, "allow")

    def test_docker_denied_forms(self):
        self.check(DENIED_DOCKER, "deny")

    def test_shell_script_wrappers_denied(self):
        self.check(DENIED_SHELL, "deny")

    def test_git_worktree_denied(self):
        self.check(DENIED_WORKTREE, "deny")

    def test_tracker_and_quality_service_denied(self):
        self.check(DENIED_TRACKER, "deny")

    def test_secret_files_unreadable(self):
        self.check(SECRET_READS, "deny", kind="read")

    def test_normal_work_still_allowed(self):
        self.check(ALLOWED_IMPLEMENTER, "allow")

    def test_edit_own_work_only(self):
        self.check([f"{WORK}/tester/report.md"], "allow", kind="edit")
        self.check([f"{WORK}/other-agent/forged.md", "/home/alice/.claude/skills/herdr/SKILL.md"], "deny", kind="edit")

    def test_web_flag(self):
        self.assertEqual(build(web=True)["permission"]["webfetch"], "allow")
        self.assertEqual(self.cfg["permission"]["webfetch"], "deny")


class NonProjectWorktree(unittest.TestCase):
    def test_no_docker_outside_project_worktrees(self):
        cfg = build(worktree=None)
        self.assertNotIn(gen.WORKTREE, json.dumps(cfg))
        for c in ALLOWED_DOCKER + [f"docker run --rm --network none -v /tmp/x:/repo -w /repo alpine:3 echo"]:
            with self.subTest(cmd=c):
                self.assertEqual(decide(cfg["permission"]["bash"], c), "deny")

    def test_unsafe_worktree_paths_rejected(self):
        for wt in ["/home/alice/work/widget-*", "/home/alice/work/widget-a/../project", "relative/widget-x", "/a b"]:
            with self.subTest(wt=wt):
                with self.assertRaises(ValueError):
                    build(worktree=wt)


class Reviewer(unittest.TestCase):
    cfg = build(name="yoda", review=True)

    def check(self, cmds, want, kind="bash"):
        for c in cmds:
            with self.subTest(cmd=c):
                self.assertEqual(decide(self.cfg["permission"][kind], c), want)

    def test_edit_only_own_work(self):
        self.check([f"{WORK}/yoda/review-report.md", f"{WORK}/yoda/notes/x.md"], "allow", kind="edit")
        self.check(["app/src/x.py", f"{WT}/app/src/x.py", f"{WORK}/tester/report.md",
                    "web/src/App.tsx"], "deny", kind="edit")

    def test_git_writes_denied(self):
        self.check(["git add .", "git commit -m x", "git checkout -- x.py", "git checkout other", "git switch x",
                    "git restore x.py", "git stash", "git merge main", "git cherry-pick abc", "git revert abc",
                    "git apply p.diff", "git am p.mbox", "git branch new", "git mv a b", "git rm a",
                    "git worktree add ../x", "git notes add -m x", "git bisect start", "git push"], "deny")

    def test_git_reads_allowed(self):
        self.check(["git status --short", "git diff main...HEAD", "git log --oneline -5", "git show HEAD:x.py",
                    "git blame x.py"], "allow")

    def test_shell_file_writes_denied(self):
        self.check(["tee x.py", "cp a b", "mv a b", "touch x", "mkdir x", "sed -i s/a/b/ x.py",
                    "perl -pi -e s/a/b/ x", "patch -p1", "ln a b", "npm install"], "deny")

    def test_same_docker_rule(self):
        self.check(ALLOWED_DOCKER, "allow")
        self.check(DENIED_DOCKER, "deny")

    def test_same_wrapper_tracker_denies(self):
        self.check(DENIED_SHELL + DENIED_TRACKER, "deny")


# OpenCode 2.x native tools the crew has no use for (seen in the tools array the probe's mock recorded,
# tests/probe/results-*.json). Each must resolve to deny for every agent profile.
NATIVE_TOOLS = [
    "execute", "automation_create", "automation_delete", "automation_list", "automation_pause",
    "automation_resume", "opencode_list_mcp_events", "opencode_list_mcp_resources", "opencode_models",
    "opencode_read_mcp_resource", "opencode_session_move", "opencode_session_rename",
    "opencode_worktree_create", "opencode_worktree_list", "opencode_worktree_remove",
    "skill", "task", "question", "websearch", "some_future_tool",
]
NEEDED_TOOLS = ["read", "edit", "bash", "glob", "grep", "list", "lsp", "todowrite", "external_directory"]


def tool_rule(perm, tool):
    """Tool-level decision: last permission key matching the tool name wins; a rule object means 'per pattern'."""
    result = "ask"
    for key, value in perm.items():
        if matches(key, tool):
            result = value if isinstance(value, str) else "rules"
    return result


class NativeTools(unittest.TestCase):
    profiles = {"implementer": build(), "reviewer": build(name="yoda", review=True), "web": build(web=True),
                "non-widget": build(worktree=None)}

    def test_default_deny_is_the_first_rule(self):
        for name, cfg in self.profiles.items():
            with self.subTest(profile=name):
                first = next(iter(cfg["permission"].items()))
                self.assertEqual(first, ("*", "deny"))

    def test_native_tools_denied_in_every_profile(self):
        for name, cfg in self.profiles.items():
            for tool in NATIVE_TOOLS:
                with self.subTest(profile=name, tool=tool):
                    self.assertEqual(tool_rule(cfg["permission"], tool), "deny")

    def test_explicit_native_denies_in_both_files(self):
        for f in (BASE, REVIEW):
            perm = json.loads(f.read_text())["permission"]
            for key in ("execute", "automation_*", "opencode_*"):
                with self.subTest(file=f.name, key=key):
                    self.assertEqual(perm.get(key), "deny")

    def test_needed_tools_not_denied(self):
        for name, cfg in self.profiles.items():
            for tool in NEEDED_TOOLS:
                with self.subTest(profile=name, tool=tool):
                    self.assertIn(tool_rule(cfg["permission"], tool), ("allow", "rules"))

    def test_webfetch_only_with_web_flag(self):
        self.assertEqual(tool_rule(self.profiles["implementer"]["permission"], "webfetch"), "deny")
        self.assertEqual(tool_rule(self.profiles["web"]["permission"], "webfetch"), "allow")

    def test_overlay_star_key_refused(self):
        overlay = json.loads(REVIEW.read_text())
        overlay["permission"]["*"] = "deny"
        with self.assertRaises(ValueError):
            gen.build(json.loads(BASE.read_text()), name="yoda", review=True, review_overlay=overlay, settings=OWNER)


OTHER = {"HOME": "/home/bob", "CREW_BASE_URL": "http://localhost:4000/v1", "CREW_API_KEY_FILE": "/home/bob/gw.key",
         "CREW_MODEL": "coder-x", "CREW_CTX_WINDOW": "128000", "CREW_WORK_ROOT": "/home/bob/proj/.work",
         "CREW_MAIN_REPO": "/home/bob/proj"}


class Settings(unittest.TestCase):
    """gateway, model and paths come from crew.env, never from crew.json."""

    def build(self, settings, **kw):
        return gen.build(json.loads(BASE.read_text()), name="bob", worktree="/home/bob/wt/proj-1", settings=settings,
                         review_overlay=json.loads(REVIEW.read_text()), **kw)

    def test_base_has_no_owner_values(self):
        text = BASE.read_text()
        for owner_value in ["/home/alice", "llm-gateway", "example.com", "widget-", "open-weight-model"]:
            with self.subTest(value=owner_value):
                self.assertNotIn(owner_value, text)

    def test_configured_values_are_used(self):
        cfg = self.build(OTHER)
        prov = cfg["provider"]["gateway"]
        self.assertEqual(prov["options"], {"baseURL": "http://localhost:4000/v1", "apiKey": "{file:/home/bob/gw.key}"})
        self.assertEqual(list(prov["models"]), ["coder-x"])
        self.assertEqual(prov["models"]["coder-x"]["limit"]["context"], 128000)
        self.assertEqual((cfg["model"], cfg["small_model"]), ("gateway/coder-x", "gateway/coder-x"))
        perm = cfg["permission"]
        self.assertEqual(decide(perm["edit"], "/home/bob/proj/.work/bob/report.md"), "allow")
        self.assertEqual(decide(perm["edit"], "/home/bob/proj/.work/other/report.md"), "deny")
        self.assertEqual(decide(perm["edit"], "/home/bob/.claude/settings.json"), "deny")
        self.assertEqual(decide(perm["external_directory"], "/home/bob/.claude/skills/herdr/templates/brief.md"), "allow")
        prefix = "docker run --rm --network none -v /home/bob/wt/proj-1:/repo -w /repo"
        self.assertEqual(decide(perm["bash"], f"{prefix} alpine:3 echo ok"), "allow")
        self.assertEqual(decide(perm["bash"], "docker run x -v /home/bob/proj:/r alpine:3 ls"), "deny")
        self.assertNotIn("${", json.dumps(cfg))
        self.assertNotIn("/home/alice", json.dumps(cfg))

    def test_rule_order_kept(self):
        base_keys = list(json.loads(BASE.read_text())["permission"]["bash"])
        keys = list(self.build(OTHER)["permission"]["bash"])
        self.assertEqual(keys.index("docker *"), base_keys.index("docker *"))
        self.assertEqual(keys[base_keys.index("docker run* -v ${CREW_MAIN_REPO}:*")], "docker run* -v /home/bob/proj:*")

    def test_missing_setting_fails(self):
        for key in gen.SETTINGS:
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, f"missing settings: .*{key}"):
                    self.build({k: v for k, v in OTHER.items() if k != key})

    def test_unsafe_path_setting_fails(self):
        for key, bad in [("CREW_WORK_ROOT", "/home/*/.work"), ("CREW_MAIN_REPO", "~/proj"), ("HOME", "/a/../b")]:
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, key):
                    self.build({**OTHER, key: bad})

    def test_unknown_placeholder_fails(self):
        base = json.loads(BASE.read_text())
        base["permission"]["bash"]["${CREW_NOPE}/x"] = "deny"
        with self.assertRaisesRegex(ValueError, "CREW_NOPE"):
            gen.build(base, name="bob", settings=OTHER)


if __name__ == "__main__":
    unittest.main(verbosity=1)
