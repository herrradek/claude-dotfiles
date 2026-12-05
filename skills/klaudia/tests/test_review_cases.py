#!/usr/bin/env python3
"""Every review eval case in evals/review/cases/ matches evals/review/schema.json and its own rules."""
import json
import pathlib
import re

import pytest
from jsonschema import Draft202012Validator

ROOT = pathlib.Path(__file__).resolve().parents[1]
REVIEW = ROOT / "evals" / "review"
SCHEMA = json.loads((REVIEW / "schema.json").read_text())
CASES = sorted((REVIEW / "cases").glob("*.json"))


def load(path):
    return json.loads(path.read_text())


def test_schema_is_valid():
    Draft202012Validator.check_schema(SCHEMA)


def test_the_set_has_the_example_case():
    ids = [load(p)["id"] for p in CASES]
    assert "example-widget" in ids
    assert len(ids) >= 1
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("path", CASES, ids=[p.stem for p in CASES])
def test_case_matches_schema(path):
    errors = sorted(Draft202012Validator(SCHEMA).iter_errors(load(path)), key=lambda e: list(e.path))
    assert not errors, [f"{list(e.path)}: {e.message}" for e in errors]


@pytest.mark.parametrize("path", CASES, ids=[p.stem for p in CASES])
def test_case_rules(path):
    case = load(path)
    assert path.stem == case["id"]
    defect_ids = [d["id"] for d in case["defects"]]
    assert len(defect_ids) == len(set(defect_ids))
    for d in case["defects"]:
        t = d["confirming_test"]
        # The test is red on the reviewed head and green after the fix.
        assert t["fails_on"] == case["head_sha"], d["id"]
        assert t["passes_on"] != case["head_sha"], d["id"]
        if t.get("runner", "pytest") == "pytest":
            assert t["test_id"].split("::")[0] == t["path"].removeprefix("app/"), d["id"]


@pytest.mark.parametrize("path", CASES, ids=[p.stem for p in CASES])
def test_brief_names_no_follow_up_ticket(path):
    """The brief must not point at a defect: no reference to the ticket that later fixed it."""
    case = load(path)
    for d in case["defects"]:
        for issue in re.findall(r"widget#(\d+)", d["fix_ref"]):
            assert not re.search(rf"#{issue}\b", case["brief"]), (d["id"], issue)
