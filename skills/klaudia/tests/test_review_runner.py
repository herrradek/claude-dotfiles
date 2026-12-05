#!/usr/bin/env python3
"""Tests for evals/review/run.py: findings parsing, grading, pass^k, report, brief and adapter
commands. Synthetic transcripts only: no model, no git, no docker is called here."""
import json
import pathlib
import sys

import pytest

REVIEW = pathlib.Path(__file__).resolve().parents[1] / "evals" / "review"
sys.path.insert(0, str(REVIEW))
import adapters  # noqa: E402
import grading  # noqa: E402
import run  # noqa: E402

CASE = {
    "id": "case-a",
    "mr_iid": 1,
    "mr_title": "feat: cart total with discount and shipping fee",
    "base_sha": "a" * 40,
    "head_sha": "b" * 40,
    "brief": "MR text: apply a discount to the cart total and add a shipping fee." * 2,
    "defects": [
        {"id": "Q1", "file": "app/src/services/cart.py",
         "function_or_area": "cart total over line totals (rounded one by one)",
         "behaviour": "Each line total is rounded to 0.01 on its own, so the lines no longer add up "
                      "to the cart total (0.34 vs 0.33).",
         "confirming_test": {"path": "app/tests/test_x.py", "test_id": "tests/test_x.py::t",
                             "fails_on": "b" * 40, "passes_on": "c" * 40,
                             "image": {"fails_on": "eval-app:1", "passes_on": "x:1"}}},
        {"id": "W1", "file": "app/src/services/validator.py",
         "function_or_area": "_apply_discount (percent applied to items plus shipping)",
         "behaviour": "The shipping fee is discounted together with the line items, so a 100 percent "
                      "discount gives 0 instead of the shipping fee.",
         "confirming_test": {"path": "app/tests/test_y.py", "test_id": "tests/test_y.py::t",
                             "fails_on": "b" * 40, "passes_on": "c" * 40}},
    ],
}

FINAL_JSON = """Review done.

VERDICT: changes needed

```json
{"findings": [
  {"file": "src/services/cart.py", "line": 812, "function_or_area": "compute_cart_total_rows",
   "claim": "Line totals are rounded one by one, so their sum differs from the cart total.", "kind": "Fact"},
  {"file": "app/src/routers/cart.py", "line": 40, "function_or_area": "summary endpoint",
   "claim": "Field order differs from the API docs.", "kind": "Inference"}
], "unknowns": ["whether the client reads the total field by name"]}
```
"""


# ---- parsing ---------------------------------------------------------------------------------------

def test_parse_findings_reads_the_last_json_block():
    found = grading.parse_findings("```json\n{\"findings\": []}\n```\n" + FINAL_JSON)
    assert [f["line"] for f in found] == [812, 40]
    assert found[0]["kind"] == "Fact" and found[1]["kind"] == "Inference"
    assert found[0]["file"] == "src/services/cart.py"


def test_parse_findings_accepts_a_bare_list_and_normalises_fields():
    text = '```json\n[{"file": "a.py:12", "claim": "x breaks", "kind": "fact"}]\n```'
    (f,) = grading.parse_findings(text)
    assert f == {"file": "a.py", "line": 12, "function_or_area": "", "claim": "x breaks", "kind": "Fact"}


def test_parse_findings_unknown_kind_becomes_unknown():
    text = '```json\n{"findings": [{"file": "a.py", "line": "7", "claim": "c", "kind": "maybe"}]}\n```'
    assert grading.parse_findings(text)[0]["kind"] == "Unknown"
    assert grading.parse_findings(text)[0]["line"] == 7


def test_parse_findings_falls_back_to_numbered_file_line_items():
    text = """VERDICT: changes needed
FINDINGS:
1. app/src/services/cart.py:812 — line totals rounded one by one, sum breaks (Fact)
2. `app/src/x.py:3` - something else (Inference)
CRITERIA: n/a"""
    found = grading.parse_findings(text)
    assert [(f["file"], f["line"], f["kind"]) for f in found] == [
        ("app/src/services/cart.py", 812, "Fact"), ("app/src/x.py", 3, "Inference")]
    assert "rounded one by one" in found[0]["claim"]


def test_parse_findings_none_and_garbage():
    assert grading.parse_findings("FINDINGS: none") == []
    assert grading.parse_findings("") == []
    assert grading.parse_findings("```json\n{not json\n```") == []


# ---- token overlap and matching --------------------------------------------------------------------

def test_tokens_stem_split_identifiers_and_drop_stopwords():
    toks = grading.tokens("The totals are Rounded one_by_one in _apply_discount")
    assert {"total", "round", "apply", "discount"} <= toks
    assert "the" not in toks and "are" not in toks


def test_same_file_suffix():
    assert grading.same_file("src/services/cart.py", "app/src/services/cart.py")
    assert grading.same_file("app/src/services/cart.py", "src/services/cart.py")
    assert not grading.same_file("services/cart.py", "app/src/routers/cart.py")
    assert not grading.same_file("art.py", "app/src/services/cart.py")
    assert not grading.same_file("", "app/src/services/cart.py")


def test_grade_finds_by_file_and_area_and_records_false_claims():
    findings = grading.parse_findings(FINAL_JSON)
    g = grading.grade(CASE, findings)
    assert g["found"] == ["Q1"]
    assert g["missed"] == ["W1"]
    assert g["recall"] == 0.5
    assert len(g["false_claims"]) == 1 and g["false_claims"][0]["line"] == 40
    assert g["near_misses"] == []


def test_same_file_with_other_behaviour_is_a_near_miss_not_a_find():
    f = {"file": "app/src/services/cart.py", "line": 5, "function_or_area": "coupon lookup",
         "claim": "Coupon codes are matched case sensitively.", "kind": "Inference"}
    g = grading.grade(CASE, [f])
    assert g["found"] == []
    assert g["near_misses"] == [{"defect": "Q1", "reason": "same file, low overlap", "finding": 0,
                                 "area_overlap": 0.0, "behaviour_overlap": 0.0}]
    assert len(g["false_claims"]) == 1


def test_right_behaviour_in_another_file_is_a_near_miss():
    f = {"file": "app/src/services/pricing.py", "line": 9,
         "function_or_area": "_apply_discount", "claim": "shipping fee discounted along with the line items",
         "kind": "Fact"}
    g = grading.grade(CASE, [f])
    assert g["found"] == []
    assert g["near_misses"][0]["defect"] == "W1"
    assert g["near_misses"][0]["reason"] == "other file, matching behaviour"


def test_behaviour_overlap_alone_is_enough_in_the_same_file():
    f = {"file": "validator.py", "line": 1, "function_or_area": "",
         "claim": "a 100 percent discount also discounts the shipping fee and gives 0", "kind": "Fact"}
    assert grading.grade(CASE, [f])["found"] == ["W1"]


# ---- pass^k and report -----------------------------------------------------------------------------

def trial(case_id, found, missed, n_findings=2, false=0, seconds=60.0, credits=None, cost=None):
    return {"case": case_id, "status": "ok", "seconds": seconds, "credits": credits, "cost_usd": cost,
            "grade": {"found": found, "missed": missed, "n_findings": n_findings,
                      "false_claims": [{}] * false, "near_misses": [],
                      "recall": len(found) / (len(found) + len(missed))}}


def test_pass_k_counts_a_defect_only_when_found_in_every_trial():
    trials = [trial("c", ["A", "B"], ["C"]), trial("c", ["A"], ["B", "C"]), trial("c", ["A", "C"], ["B"])]
    assert grading.pass_k(trials) == {"k": 3, "defects": 3, "passed": ["A"], "pass_k": pytest.approx(1 / 3)}


def test_pass_k_ignores_failed_trials_but_reports_k():
    bad = {"case": "c", "status": "error", "grade": None}
    p = grading.pass_k([trial("c", ["A"], []), bad])
    assert p["k"] == 1 and p["passed"] == ["A"]


def test_aggregate_report_per_case_and_overall():
    trials = [trial("c1", ["A"], ["B"], credits=2.0, seconds=100), trial("c1", ["A", "B"], [], credits=4.0, seconds=200),
              trial("c2", [], ["X"], n_findings=0, credits=1.0, seconds=30)]
    rep = grading.aggregate("codex", trials)
    c1 = rep["cases"]["c1"]
    assert c1["recall_mean"] == pytest.approx(0.75)
    assert c1["pass_k"]["passed"] == ["A"]
    assert rep["overall"]["recall"] == pytest.approx(3 / 5)          # found over all defect-trials
    assert rep["overall"]["pass_k"] == pytest.approx(1 / 3)          # A of {A, B, X}
    assert rep["overall"]["mean_findings"] == pytest.approx(4 / 3)
    assert rep["overall"]["mean_credits"] == pytest.approx(7 / 3)
    assert rep["overall"]["mean_seconds"] == pytest.approx(110)
    md = grading.render_markdown(rep)
    assert "| c1 |" in md and "| overall |" in md


# ---- brief and checkout plan -----------------------------------------------------------------------

def test_brief_has_case_text_docker_command_and_no_defect_hints():
    text = run.build_brief(CASE, "/tmp/co")
    assert CASE["brief"] in text
    assert "docker run --rm --network none -v /tmp/co:/repo -w /repo/app eval-app:1" in text
    assert "/tmp/co/.review/mr.diff" in text
    assert "Fact" in text and "Inference" in text and "Unknown" in text
    for d in CASE["defects"]:
        assert d["behaviour"] not in text and d["function_or_area"] not in text
        assert d["confirming_test"]["path"] not in text


def test_case_image_skips_non_docker_runners():
    case = json.loads(json.dumps(CASE))
    case["defects"][0]["confirming_test"]["image"]["fails_on"] = "host test runner (node_modules)"
    case["defects"][1]["confirming_test"]["image"] = {"fails_on": "crew-widget-app:2", "passes_on": "y"}
    assert run.case_image(case) == "crew-widget-app:2"


def test_load_cases_all_and_one(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps({**CASE, "id": "x"}))
    (tmp_path / "y.json").write_text(json.dumps({**CASE, "id": "y"}))
    assert [c["id"] for c in run.load_cases("all", tmp_path)] == ["x", "y"]
    assert [c["id"] for c in run.load_cases("y", tmp_path)] == ["y"]
    with pytest.raises(SystemExit):
        run.load_cases("z", tmp_path)


# ---- adapters: commands and transcript parsing ----------------------------------------------------

def test_codex_command_is_read_only_by_default():
    cmd = adapters.codex_command("/tmp/co", "/tmp/t/last.md", model="gpt-x", effort="high", docker=False)
    assert cmd[:2] == ["codex", "exec"]
    assert cmd[cmd.index("-s") + 1] == "read-only"
    assert cmd[cmd.index("-C") + 1] == "/tmp/co"
    assert "--ephemeral" in cmd and "--json" in cmd and "--skip-git-repo-check" in cmd
    assert 'approval_policy="never"' in cmd
    assert not any("network_access" in c for c in cmd)


def test_codex_command_with_docker_writes_only_the_throwaway_checkout():
    cmd = adapters.codex_command("/tmp/co", "/tmp/t/last.md", model="gpt-x", effort="ultra", docker=True)
    assert cmd[cmd.index("-s") + 1] == "workspace-write"
    assert "sandbox_workspace_write.network_access=true" in cmd
    assert 'model_reasoning_effort="ultra"' in cmd


def test_claude_command_allows_reads_in_checkout_and_one_docker_form():
    cmd = adapters.claude_command("sonnet", "/tmp/co", "img:1")
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    allowed = cmd[cmd.index("--allowedTools") + 1:]
    assert "Read(//tmp/co/**)" in allowed
    assert "Bash(docker run --rm --network none -v /tmp/co:/repo -w /repo/app img:1 *)" in allowed
    assert not any(a in ("Edit", "Write") or a.startswith(("Edit", "Write")) for a in allowed)
    assert "--no-session-persistence" in cmd


def test_codex_tokens_from_events():
    events = "\n".join(json.dumps(e) for e in [
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "hi"}},
        {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 7}},
    ])
    assert adapters.codex_tokens(events) == {"input": 100, "cached": 60, "output": 7}
    assert adapters.codex_last_message(events) == "hi"


def test_claude_result_parsing():
    out = json.dumps({"type": "result", "result": "final text", "total_cost_usd": 0.42, "num_turns": 9,
                      "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 30},
                      "modelUsage": {"claude-sonnet-5-5": {}}})
    r = adapters.parse_claude_output(out)
    assert r["text"] == "final text" and r["cost_usd"] == 0.42
    assert r["tokens"] == {"input": 10, "output": 20, "cache_read": 30} and r["model"] == "claude-sonnet-5-5"


def test_opencode_final_text_from_json_events():
    lines = [{"type": "text", "part": {"type": "text", "text": "thinking aloud"}},
             {"type": "tool_use", "part": {"type": "tool"}},
             {"type": "text", "part": {"type": "text", "text": "final ```json\n[]\n```"}}]
    assert adapters.opencode_final_text("\n".join(json.dumps(x) for x in lines)) == "final ```json\n[]\n```"


def test_gateway_status_maps_503_to_skip():
    assert adapters.gateway_verdict(503, "") == "skip: gateway returned 503"
    assert adapters.gateway_verdict(200, '{"choices": [{"message": {"content": "ok"}}]}') is None
    assert adapters.gateway_verdict(200, "{}").startswith("skip:")


def test_scrubbed_env_drops_tracker_tokens_keeps_model_credentials():
    env = adapters.scrubbed_env({"GITLAB_TOKEN": "x", "MY_API_TOKEN": "y", "MY_PAT": "z", "OPENAI_API_KEY": "k",
                                 "ANTHROPIC_API_KEY": "a", "PATH": "/bin", "DB_PASSWORD": "p"})
    assert set(env) == {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "PATH"}


def test_registry_names():
    assert set(adapters.REVIEWERS) == {"codex", "opencode", "claude-sonnet", "claude-opus"}


def test_opencode_tokens_sum_step_finish_events():
    lines = [{"type": "step_finish", "part": {"tokens": {"input": 10, "output": 2, "reasoning": 1,
                                                         "cache": {"read": 4}}}},
             {"type": "text", "part": {"text": "x"}},
             {"type": "step_finish", "part": {"tokens": {"input": 5, "output": 3, "reasoning": 0}}}]
    assert adapters.opencode_tokens("\n".join(json.dumps(x) for x in lines)) == {
        "input": 15, "output": 5, "reasoning": 1, "cache_read": 4}


def test_settled_used_waits_until_the_credit_meter_stops_moving():
    reads = iter([700.0, 718.0, 741.0, 741.0, 999.0])
    value, settled = adapters.settled_used(read=lambda: next(reads), gap=0, tries=5, sleep=lambda s: None)
    assert (value, settled) == (741.0, True)


def test_settled_used_reports_an_unsettled_meter():
    reads = iter([1.0, 2.0, 3.0])
    assert adapters.settled_used(read=lambda: next(reads), gap=0, tries=2, sleep=lambda s: None) == (3.0, False)


def test_only_finished_trials_are_graded():
    assert run.gradable("ok") and run.gradable("over-budget")
    assert not any(run.gradable(s) for s in ("budget-killed", "timeout", "error", "skipped"))
