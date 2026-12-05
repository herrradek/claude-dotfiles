#!/usr/bin/env python3
"""Tests for risk_tier.py: engine with a tiny config, and the rules in projects/example.risk.json."""
import json
import pathlib
import sys

MOD = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD))

import pytest

import risk_tier

EX = risk_tier.load_risk_config("example")


def diff_of(path, added=(), removed=(), old=None):
    """A unified diff of one file with the given added and removed lines."""
    body = "".join(f"-{l}\n" for l in removed) + "".join(f"+{l}\n" for l in added)
    return (f"diff --git a/{old or path} b/{path}\n--- a/{old or path}\n+++ b/{path}\n"
            f"@@ -1,{len(removed)} +1,{len(added)} @@\n{body}")


def tier(paths, diff="", cfg=EX):
    return risk_tier.classify(paths, diff, cfg)["tier"]


def fired_rules(result):
    return {f["rule"] for f in result["fired"]}


# --- engine ---------------------------------------------------------------

TINY = {
    "name": "tiny",
    "path_rules": [
        {"id": "docs", "tier": "T0", "path": r"^docs/"},
        {"id": "core", "tier": "T2", "path": r"^core/", "exclude": r"^core/ui/"},
    ],
    "diff_rules": [
        {"id": "secret", "tier": "T2", "path": r"^lib/", "pattern": r"api_key"},
    ],
    "comment_prefixes": {".py": ["#"]},
    "human_look": {"path": r"^ui/", "exclude": r"\.test\.", "pattern": r"price"},
}


def test_empty_change_is_t0_with_low_confidence():
    r = risk_tier.classify([], "", TINY)
    assert r["tier"] == "T0"
    assert r["confidence"]["level"] == "low"


def test_tier_is_the_maximum_over_files():
    assert tier(["docs/a.md"], cfg=TINY) == "T0"
    assert tier(["docs/a.md", "other.py"], cfg=TINY) == "T1"
    assert tier(["docs/a.md", "other.py", "core/x.py"], cfg=TINY) == "T2"


def test_path_rule_exclude_is_honoured():
    assert tier(["core/ui/button.py"], cfg=TINY) == "T1"


def test_default_for_unmatched_code_is_t1():
    r = risk_tier.classify(["lib/x.py"], "", TINY)
    assert r["tier"] == "T1"
    assert "default-code" in fired_rules(r)


def test_diff_rule_fires_on_added_line_and_names_it():
    d = diff_of("lib/x.py", added=['key = os.environ["api_key"]'])
    r = risk_tier.classify(["lib/x.py"], d, TINY)
    assert r["tier"] == "T2"
    hit = next(f for f in r["fired"] if f["rule"] == "secret")
    assert hit["path"] == "lib/x.py"
    assert "api_key" in hit["line"]


def test_diff_rule_ignores_context_lines():
    d = ("diff --git a/lib/x.py b/lib/x.py\n--- a/lib/x.py\n+++ b/lib/x.py\n@@ -1,2 +1,2 @@\n"
         " api_key = 1\n-a = 1\n+a = 2\n")
    assert tier(["lib/x.py"], d, TINY) == "T1"


def test_comment_only_diff_demotes_a_regulated_file_to_t0():
    d = diff_of("core/x.py", added=["# explain why", ""], removed=["# old note"])
    r = risk_tier.classify(["core/x.py"], d, TINY)
    assert r["tier"] == "T0"
    assert "comment-only" in fired_rules(r)


def test_comment_plus_code_keeps_the_path_tier():
    d = diff_of("core/x.py", added=["# note", "a = 2"])
    assert tier(["core/x.py"], d, TINY) == "T2"


def test_empty_diff_for_a_file_is_not_comment_only():
    d = "diff --git a/core/x.py b/core/x.py\n--- a/core/x.py\n+++ b/core/x.py\n"
    assert tier(["core/x.py"], d, TINY) == "T2"


def test_unknown_extension_is_never_comment_only():
    d = diff_of("core/data.json", added=["# not a comment in json"])
    assert tier(["core/data.json"], d, TINY) == "T2"


def test_human_look_flags_without_changing_the_tier():
    d = diff_of("ui/page.tsx", added=["const price = 5;"])
    r = risk_tier.classify(["ui/page.tsx"], d, TINY)
    assert r["tier"] == "T1"
    assert r["needs_human_look"] is True


def test_human_look_skips_comment_only_files():
    d = diff_of("ui/page.tsx", added=["// the price is shown here"])
    r = risk_tier.classify(["ui/page.tsx"], d, {**TINY, "comment_prefixes": {".tsx": ["//"]}})
    assert r["tier"] == "T0"
    assert r["needs_human_look"] is False


def test_human_look_skips_tests_and_unrelated_lines():
    d = diff_of("ui/page.tsx", added=["const size = 5;"])
    assert risk_tier.classify(["ui/page.tsx"], d, TINY)["needs_human_look"] is False
    d = diff_of("ui/page.test.tsx", added=["const price = 5;"])
    assert risk_tier.classify(["ui/page.test.tsx"], d, TINY)["needs_human_look"] is False


def test_paths_come_from_the_diff_when_not_given():
    d = diff_of("core/x.py", added=["a = 1"])
    assert risk_tier.classify(None, d, TINY)["tier"] == "T2"


def test_diff_for_a_deleted_file_uses_the_old_path():
    d = ("diff --git a/core/x.py b/core/x.py\ndeleted file mode 100644\n--- a/core/x.py\n+++ /dev/null\n"
         "@@ -1 +0,0 @@\n-a = 1\n")
    assert risk_tier.parse_diff(d) == {"core/x.py": ["-a = 1"]}
    assert tier(None, d, TINY) == "T2"


def test_paths_only_input_lowers_confidence():
    r = risk_tier.classify(["other.py"], "", TINY)
    assert r["confidence"]["level"] == "medium"
    assert "paths only" in r["confidence"]["note"]


def test_t2_by_path_is_high_confidence():
    r = risk_tier.classify(["core/x.py"], "", TINY)
    assert r["confidence"]["level"] == "high"


def test_changes_json_from_gitlab_converts_to_unified_diff():
    changes = {"changes": [{"old_path": "a.py", "new_path": "b.py", "diff": "@@ -1 +1 @@\n-x\n+y\n"}]}
    text = risk_tier.diff_from_changes(changes)
    assert risk_tier.parse_diff(text) == {"b.py": ["-x", "+y"]}


def test_bad_config_is_refused(tmp_path):
    p = tmp_path / "bad.risk.json"
    p.write_text(json.dumps({"name": "x", "path_rules": [{"id": "a", "tier": "T9", "path": "x"}]}))
    with pytest.raises(SystemExit):
        risk_tier.load_risk_config(str(p))
    p.write_text(json.dumps({"name": "x", "path_rules": [{"id": "a", "tier": "T1", "path": "("}]}))
    with pytest.raises(SystemExit):
        risk_tier.load_risk_config(str(p))


# --- example rules: T2 ----------------------------------------------------

@pytest.mark.parametrize("path", [
    "src/widget/services/invoice_totals.py",
    "src/widget/services/pricing.py",
    "src/widget/services/discount.py",
    "src/widget/services/payment_gateway.py",
    "src/widget/models/order.py",
    "src/widget/models/customer.py",
    "src/widget/routers/orders.py",
    "src/widget/routers/auth/login.py",
    "src/widget/auth/tokens.py",
    "migrations/versions/0042_add_refund_table.py",
    "migrations/env.py",
])
def test_regulated_backend_paths_are_t2(path):
    r = risk_tier.classify([path], "", EX)
    assert r["tier"] == "T2", path
    assert any(f["path"] == path for f in r["fired"])


def test_t2_result_names_the_rule_and_path():
    r = risk_tier.classify(["migrations/versions/0043_x.py"], "", EX)
    assert fired_rules(r) == {"migration"}


def test_t2_auth_diff_rule_fires_outside_regulated_paths():
    d = diff_of("src/widget/main.py", added=['    dependencies=[Depends(require_role("admin"))],'])
    r = risk_tier.classify(["src/widget/main.py"], d, EX)
    assert r["tier"] == "T2"
    assert "auth-permission-diff" in fired_rules(r)


def test_auth_words_in_tests_do_not_make_t2():
    d = diff_of("tests/test_x.py", added=['require_role("admin")'])
    assert tier(["tests/test_x.py"], d) == "T0"


# --- example rules: known false positives ----------------------------------

@pytest.mark.parametrize("path", [
    "web/src/pages/Dashboard.tsx",
    "web/src/lib/priceFormat.ts",
    "web/src/components/Sidebar.tsx",
    "web/src/components/useDebounce.ts",
    "src/widget/routers/status.py",
    "src/widget/routers/ping.py",
    "src/widget/models/scratch_events.py",
    "src/widget/services/paging.py",
    "src/widget/services/mailer.py",
])
def test_web_and_unregulated_backend_are_not_t2_by_path(path):
    assert tier([path]) == "T1", path


def test_dependency_bump_is_t1_not_t2():
    paths = ["requirements.txt", "requirements.lock", "web/package.json", "web/package-lock.json"]
    d = diff_of("requirements.txt", added=["somelib==1.2.3"])
    assert tier(paths, d) == "T1"


def test_hook_refactor_in_a_page_is_t1():
    paths = ["web/src/components/useDebounce.ts", "web/src/pages/Dashboard.tsx"]
    d = diff_of("web/src/pages/Dashboard.tsx", added=["const value = useDebounce(query);"])
    r = risk_tier.classify(paths, d, EX)
    assert r["tier"] == "T1"
    assert r["needs_human_look"] is False


def test_docs_named_after_rules_are_t0():
    assert tier(["docs/rounding-notes.md", "docs/payout-flow.md"]) == "T0"


def test_web_displayed_value_change_needs_human_look_but_stays_t1():
    d = diff_of("web/src/lib/cartSummary.ts",
                added=["export function formatDiscountTotal(cart) {"], removed=["  return cart.total;"])
    r = risk_tier.classify(["web/src/lib/cartSummary.ts"], d, EX)
    assert r["tier"] == "T1"
    assert r["needs_human_look"] is True
    assert "web-displayed-values" in fired_rules(r)


# --- example rules: T0 and T1 -------------------------------------------------

@pytest.mark.parametrize("path", [
    "docs/index.md", "docs/architecture.md", "README.md", "CLAUDE.md",
    "tests/test_x.py", "tests/fixtures/data.json",
    "web/src/pages/Dashboard.smoke.test.tsx", "web/src/lib/a.test.ts", "web/src/test/helpers.ts",
    ".gitlab/issue_templates/Bug.md",
])
def test_docs_and_tests_are_t0(path):
    assert tier([path]) == "T0", path


def test_migration_tests_stay_t0_even_though_migrations_are_t2():
    assert tier(["tests/test_migration_0042_add_table.py"]) == "T0"


@pytest.mark.parametrize("path", [
    "scripts/release_notes.py", "Dockerfile", ".gitlab-ci.yml", "scripts/run-checks.sh",
    "web/vite.config.ts", "VERSION", "web/src/news/items.ts",
])
def test_other_code_and_build_files_are_t1(path):
    assert tier([path]) == "T1", path


def test_comment_only_change_in_regulated_file_is_t0():
    p = "src/widget/services/pricing.py"
    d = diff_of(p, added=["    # why the rounding happens last"], removed=["    # old"])
    assert tier([p], d) == "T0"


def test_ci_cosmetic_diff_is_t0_and_real_change_is_t1():
    p = ".gitlab-ci.yml"
    cosmetic = diff_of(p, added=["    # print the request", '    - echo "building"'])
    assert tier([p], cosmetic) == "T0"
    real = diff_of(p, added=["    - pytest -x"], removed=["    - pytest"])
    assert tier([p], real) == "T1"


def test_docstring_comment_block_in_web_file_is_comment_only():
    p = "web/src/lib/slug.ts"
    d = diff_of(p, added=[" * Keep this helper pure.", " * Another line of the block.", " */"],
                removed=[" * Returns a lowercase slug. */"])
    assert tier([p], d) == "T0"


# --- CLI ----------------------------------------------------------------------

def test_help_prints_usage(capsys):
    for word in ("help", "how", "-h", "--help"):
        assert risk_tier.main(["risk_tier.py", word]) == 0
        out = capsys.readouterr().out
        assert "--mr" in out and "projects/" in out and "T2" in out


def test_cli_reads_diff_from_file_and_prints_json(tmp_path, capsys):
    f = tmp_path / "mr.diff"
    f.write_text(diff_of("src/widget/services/pricing.py", added=["x = 1"]))
    assert risk_tier.main(["risk_tier.py", "--diff", str(f)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["tier"] == "T2"
    assert set(out) >= {"tier", "fired", "needs_human_look", "confidence", "files"}


def test_cli_reads_diff_from_stdin_with_paths_file(tmp_path, capsys, monkeypatch):
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO(diff_of("docs/x.md", added=["a"])))
    pf = tmp_path / "paths.txt"
    pf.write_text("docs/x.md\ntests/test_a.py\n")
    assert risk_tier.main(["risk_tier.py", "--diff", "-", "--paths", str(pf)]) == 0
    assert json.loads(capsys.readouterr().out)["tier"] == "T0"


def test_cli_mr_reads_the_changes_endpoint_read_only(monkeypatch, capsys):
    calls = []

    def fake_api(cfg, path, method="GET", payload=None):
        calls.append((path, method))
        return {"changes": [{"old_path": "a.md", "new_path": "docs/a.md", "diff": "@@ -1 +1 @@\n-a\n+b\n"}]}

    monkeypatch.setattr(risk_tier.gl, "api", fake_api)
    assert risk_tier.main(["risk_tier.py", "--mr", "12"]) == 0
    assert calls == [("projects/acme%2Fwidget/merge_requests/12/changes", "GET")]
    assert json.loads(capsys.readouterr().out)["tier"] == "T0"


def test_cli_mr_overflow_is_not_silently_classified(monkeypatch):
    monkeypatch.setattr(risk_tier.gl, "api", lambda *a, **k: {"overflow": True, "changes": []})
    with pytest.raises(SystemExit):
        risk_tier.main(["risk_tier.py", "--mr", "1"])


def test_cli_without_input_is_an_error():
    with pytest.raises(SystemExit):
        risk_tier.main(["risk_tier.py", "--project", "example"])


def test_example_config_is_valid_data():
    assert EX["name"] == "example"
    ids = [r["id"] for r in EX["path_rules"]] + [r["id"] for r in EX["diff_rules"]]
    assert len(ids) == len(set(ids))
