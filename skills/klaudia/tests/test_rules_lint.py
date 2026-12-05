#!/usr/bin/env python3
"""Tests for rules/rules_lint.py: one fixture registry per check, plus the example registry."""
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rules"))

import rules_lint  # noqa: E402


@pytest.fixture
def src(tmp_path):
    """A source file with 10 lines that rules can cite."""
    f = tmp_path / "SOURCE.md"
    f.write_text("".join(f"line {i}\n" for i in range(1, 11)))
    return f


@pytest.fixture
def hook(tmp_path):
    f = tmp_path / "guard.sh"
    f.write_text("#!/bin/sh\nexit 0\n")
    return f


def rule(src, **over):
    base = {
        "id": "GL-001",
        "statement": "Every GitLab note written under alice starts with the Klaudia signature line.",
        "scope": "all",
        "source": [f"{src}:3"],
        "date_added": "2026-01-14",
        "enforcement": "prose",
        "enforced_by": None,
        "hookable": {"value": True, "why": "a PreToolUse hook can read the note body before the POST"},
        "params": {},
    }
    base.update(over)
    return base


def write_registry(tmp_path, rules):
    f = tmp_path / "registry.yaml"
    f.write_text(json.dumps({"version": 1, "rules": rules}, ensure_ascii=False, indent=1))
    return f


def codes(findings):
    return sorted(f.code for f in findings)


# --- loading -----------------------------------------------------------------

def test_load_reads_json_compatible_yaml(tmp_path, src):
    reg = write_registry(tmp_path, [rule(src)])
    rules = rules_lint.load(reg)
    assert [r["id"] for r in rules] == ["GL-001"]


def test_load_skips_yaml_comment_header(tmp_path, src, monkeypatch):
    reg = write_registry(tmp_path, [rule(src)])
    reg.write_text("# header comment\n" + reg.read_text())
    monkeypatch.setitem(sys.modules, "yaml", None)  # force the json fallback
    assert [r["id"] for r in rules_lint.load(reg)] == ["GL-001"]


# --- clean registry ----------------------------------------------------------

def test_clean_registry_has_no_errors(src):
    errors, warnings = rules_lint.lint([rule(src)])
    assert errors == [] and warnings == []


# --- unique ids --------------------------------------------------------------

def test_duplicate_id_is_an_error(src):
    a = rule(src)
    b = rule(src, statement="Merge only with the head SHA pinned in the merge API call.")
    errors, _ = rules_lint.lint([a, b])
    assert "DUP-ID" in codes(errors)


def test_malformed_id_is_an_error(src):
    errors, _ = rules_lint.lint([rule(src, id="gl1")])
    assert "BAD-ID" in codes(errors)


# --- required fields and enums -----------------------------------------------

def test_missing_field_is_an_error(src):
    r = rule(src)
    del r["scope"]
    errors, _ = rules_lint.lint([r])
    assert "MISSING-FIELD" in codes(errors)


def test_unknown_scope_and_enforcement_are_errors(src):
    errors, _ = rules_lint.lint([rule(src, scope="galaxy", enforcement="vibes")])
    assert codes(errors).count("BAD-ENUM") == 2


def test_hookable_needs_value_and_reason(src):
    errors, _ = rules_lint.lint([rule(src, hookable={"value": True})])
    assert "BAD-HOOKABLE" in codes(errors)


# --- source paths ------------------------------------------------------------

def test_missing_source_file_is_an_error(src, tmp_path):
    errors, _ = rules_lint.lint([rule(src, source=[f"{tmp_path}/nope.md:1"])])
    assert "SOURCE-MISSING" in codes(errors)


def test_source_line_past_end_of_file_is_an_error(src):
    errors, _ = rules_lint.lint([rule(src, source=[f"{src}:99"])])
    assert "SOURCE-LINE" in codes(errors)


def test_source_line_range_is_accepted(src):
    errors, _ = rules_lint.lint([rule(src, source=[f"{src}:2-9"])])
    assert errors == []


def test_source_without_line_is_an_error(src):
    errors, _ = rules_lint.lint([rule(src, source=[str(src)])])
    assert "SOURCE-FORMAT" in codes(errors)


def test_empty_source_list_is_an_error(src):
    errors, _ = rules_lint.lint([rule(src, source=[])])
    assert "SOURCE-FORMAT" in codes(errors)


def test_tilde_source_path_is_expanded(src, monkeypatch):
    monkeypatch.setenv("HOME", str(src.parent))
    errors, _ = rules_lint.lint([rule(src, source=["~/SOURCE.md:1"])])
    assert errors == []


# --- params conflicts --------------------------------------------------------

def test_same_param_key_with_different_values_is_a_conflict(src):
    a = rule(src, id="CREW-001", statement="At most two writing agents run in parallel.",
             params={"crew.max_writers": 2})
    b = rule(src, id="CREW-002", statement="Crew size is capped for the shared machine.",
             params={"crew.max_writers": 10})
    errors, _ = rules_lint.lint([a, b])
    assert "CONFLICT" in codes(errors)
    msg = [e.message for e in errors if e.code == "CONFLICT"][0]
    assert "CREW-001" in msg and "CREW-002" in msg and "crew.max_writers" in msg


def test_same_param_key_with_same_value_is_fine(src):
    a = rule(src, id="CREW-001", statement="At most two writing agents run in parallel.",
             params={"crew.max_writers": 2})
    b = rule(src, id="CREW-002", statement="Each unit has exactly one writer within the writer cap.",
             params={"crew.max_writers": 2})
    errors, _ = rules_lint.lint([a, b])
    assert errors == []


def test_params_must_be_a_mapping(src):
    errors, _ = rules_lint.lint([rule(src, params=[3])])
    assert "BAD-PARAMS" in codes(errors)


# --- near duplicates ---------------------------------------------------------

def test_near_duplicate_statements_are_a_warning(src):
    a = rule(src, id="MERGE-001", statement="Never approve a merge request from the alice account.")
    b = rule(src, id="MERGE-002", statement="Never approve any merge request from the alice account.")
    errors, warnings = rules_lint.lint([a, b])
    assert errors == []
    assert codes(warnings) == ["DUPLICATE"]


def test_different_statements_are_not_duplicates(src):
    a = rule(src, id="MERGE-001", statement="Never approve a merge request from the alice account.")
    b = rule(src, id="MERGE-002", statement="Pin every merge to the reviewed head SHA through the API.")
    _, warnings = rules_lint.lint([a, b])
    assert warnings == []


def test_jaccard_normalizes_case_and_punctuation():
    assert rules_lint.jaccard("Never merge, own MRs!", "never MERGE own mrs") == 1.0


# --- enforcement -------------------------------------------------------------

def test_hook_without_enforced_by_is_an_error(src):
    errors, _ = rules_lint.lint([rule(src, enforcement="hook", enforced_by=None)])
    assert "ENFORCER-MISSING" in codes(errors)


def test_config_with_missing_enforcer_file_is_an_error(src, tmp_path):
    errors, _ = rules_lint.lint([rule(src, enforcement="config", enforced_by=f"{tmp_path}/crew.json")])
    assert "ENFORCER-MISSING" in codes(errors)


def test_hook_with_existing_enforcer_is_fine(src, hook):
    errors, _ = rules_lint.lint([rule(src, enforcement="hook", enforced_by=str(hook))])
    assert errors == []


def test_prose_with_enforcer_pointing_nowhere_is_an_error(src, tmp_path):
    errors, _ = rules_lint.lint([rule(src, enforced_by=f"{tmp_path}/ghost.sh")])
    assert "ENFORCER-MISSING" in codes(errors)


# --- summary and CLI ---------------------------------------------------------

def test_summary_counts_and_hookable_prose_list(src, hook):
    rules = [
        rule(src, id="GL-001"),
        rule(src, id="GL-002", statement="Merge is pinned to the reviewed head SHA.",
             enforcement="hook", enforced_by=str(hook), scope="project"),
        rule(src, id="GL-003", statement="Be warm and specific when thanking people.",
             hookable={"value": False, "why": "tone cannot be checked by a script"}),
    ]
    text = rules_lint.summary(rules)
    assert "prose" in text and "hook" in text and "project" in text
    assert "GL-001" in text.split("Hookable but prose")[1]
    assert "GL-003" not in text.split("Hookable but prose")[1]


def test_cli_exit_codes(tmp_path, src):
    good = write_registry(tmp_path, [rule(src)])
    assert rules_lint.main([str(good)]) == 0
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    bad = write_registry(bad_dir, [rule(src), rule(src)])
    assert rules_lint.main([str(bad)]) == 1


def test_cli_warnings_alone_exit_zero(tmp_path, src):
    a = rule(src, id="MERGE-001", statement="Never approve a merge request from the alice account.")
    b = rule(src, id="MERGE-002", statement="Never approve any merge request from the alice account.")
    assert rules_lint.main([str(write_registry(tmp_path, [a, b]))]) == 0


def test_cli_help_subcommand(capsys):
    assert rules_lint.main(["help"]) == 0
    assert "registry" in capsys.readouterr().out.lower()


# --- the example registry ----------------------------------------------------

def test_example_registry_lints_without_errors():
    reg = ROOT / "rules" / "registry.example.yaml"
    rules = rules_lint.load(reg)
    errors, _ = rules_lint.lint(rules, reg.parent)
    assert errors == [], "\n".join(f"{e.code} {e.message}" for e in errors)
    assert 5 <= len(rules) <= 8


def test_relative_source_is_read_from_the_base_folder(tmp_path):
    (tmp_path / "NOTES.md").write_text("a\nb\nc\n")
    r = rule(tmp_path / "NOTES.md", source=["NOTES.md:2"])
    assert rules_lint.lint([r], tmp_path)[0] == []
    assert "SOURCE-MISSING" in codes(rules_lint.lint([r], tmp_path / "elsewhere")[0])
