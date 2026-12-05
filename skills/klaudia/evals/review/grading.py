"""Findings parsing, deterministic grading, pass^k and the report for the review eval.

Grading rule (README "Grading rule", made deterministic):
- A finding FINDS a defect when its file is the defect's file (path-suffix match on whole path
  components, either direction) AND its text (function_or_area + claim) overlaps the defect's
  `function_or_area` tokens by >= AREA_MIN or its `behaviour` tokens by >= BEHAVIOUR_MIN.
  Overlap = |defect tokens that also occur in the finding| / |defect tokens|.
- Tokens: lower case, split on anything that is not a letter or digit (so `_apply_discount` gives
  apply/discount), stop words and tokens shorter than 3 characters dropped, a light suffix stemmer
  (ing/ed/es/s) so "rounded"/"rounding"/"round" meet.
- NEAR MISS (for human adjudication, never counted as found): same file with overlap below both
  thresholds, or overlap at or above a threshold in another file.
- FALSE CLAIM: a finding that finds no defect. Recorded, not judged: a test decides whether it is a new
  real defect (README: a proven new defect is added to the case).
"""
import json
import re

AREA_MIN = 0.4
BEHAVIOUR_MIN = 0.3
KINDS = {"fact": "Fact", "inference": "Inference", "unknown": "Unknown"}
STOP = frozenset("""
the and for with that this from into its are was were not but all any can has have had one own per via
than then when which while who whom whose why how what where there their them they his her our out off
only also each every other same such too very just more most less least some much many will would should
could may might must does did done doing being been use used uses using get gets got make makes made
over under after before between because about above below again further once here both few nor yet
""".split())
_FENCE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)```", re.S)
_ITEM = re.compile(r"^\s*(?:\d+[.)]|[-*])\s*`?([\w./-]+\.\w+):(\d+)`?\s*[-—–:]*\s*(.*)$")
_KIND_TAG = re.compile(r"\((fact|inference|unknown)\)\s*$", re.I)


# ---- parsing ----------------------------------------------------------------------------------------

def _line(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def normalise(raw):
    """One finding dict with the fixed keys; `file` may carry ':line'."""
    file = str(raw.get("file") or "").strip().strip("`")
    line = _line(raw.get("line"))
    m = re.fullmatch(r"(.+?):(\d+)(?:-\d+)?", file)
    if m:
        file, line = m.group(1), line if line is not None else int(m.group(2))
    return {"file": file, "line": line,
            "function_or_area": str(raw.get("function_or_area") or raw.get("function") or "").strip(),
            "claim": str(raw.get("claim") or raw.get("defect") or raw.get("description") or "").strip(),
            "kind": KINDS.get(str(raw.get("kind") or "").strip().lower(), "Unknown")}


def _from_json_blocks(text):
    for block in reversed(_FENCE.findall(text)):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        items = data.get("findings") if isinstance(data, dict) else data
        if isinstance(items, list):
            return [normalise(x) for x in items if isinstance(x, dict)]
    return None


def _from_numbered_items(text):
    out = []
    for raw in text.splitlines():
        m = _ITEM.match(raw)
        if not m:
            continue
        claim = m.group(3).strip()
        tag = _KIND_TAG.search(claim)
        kind = tag.group(1) if tag else ""
        claim = _KIND_TAG.sub("", claim).strip()
        out.append(normalise({"file": m.group(1), "line": m.group(2), "claim": claim, "kind": kind}))
    return out


def parse_findings(text):
    """Findings from a reviewer's final answer: the last parseable ```json block (an object with
    `findings` or a bare list); without one, numbered `file:line — claim (Fact)` items."""
    text = text or ""
    found = _from_json_blocks(text)
    if found is not None:
        return found
    if _FENCE.search(text):
        return []        # a JSON block was there but broken: do not guess from prose
    return _from_numbered_items(text)


# ---- matching ---------------------------------------------------------------------------------------

def _stem(word):
    for suf in ("ing", "ed", "es", "s"):
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)]
    return word


def tokens(text):
    words = re.split(r"[^0-9a-ząćęłńóśźż]+", (text or "").lower())
    return {_stem(w) for w in words if len(w) >= 3 and w not in STOP}


def overlap(defect_text, finding_toks):
    want = tokens(defect_text)
    return round(len(want & finding_toks) / len(want), 3) if want else 0.0


def same_file(a, b):
    pa = [p for p in (a or "").strip("./").split("/") if p]
    pb = [p for p in (b or "").strip("./").split("/") if p]
    if not pa or not pb:
        return False
    n = min(len(pa), len(pb))
    return pa[-n:] == pb[-n:]


def grade(case, findings):
    found, near = set(), []
    hits = [False] * len(findings)
    for i, f in enumerate(findings):
        ftoks = tokens(f"{f.get('function_or_area', '')} {f.get('claim', '')}")
        for d in case["defects"]:
            area = overlap(d["function_or_area"], ftoks)
            beh = overlap(d["behaviour"], ftoks)
            matches = area >= AREA_MIN or beh >= BEHAVIOUR_MIN
            if same_file(f.get("file"), d["file"]):
                if matches:
                    found.add(d["id"])
                    hits[i] = True
                    continue
                reason = "same file, low overlap"
            elif matches:
                reason = "other file, matching behaviour"
            else:
                continue
            near.append({"defect": d["id"], "reason": reason, "finding": i,
                         "area_overlap": area, "behaviour_overlap": beh})
    ids = [d["id"] for d in case["defects"]]
    return {"found": [x for x in ids if x in found], "missed": [x for x in ids if x not in found],
            "recall": len(found) / len(ids), "n_findings": len(findings),
            "near_misses": [n for n in near if n["defect"] not in found or not hits[n["finding"]]],
            "false_claims": [f for f, h in zip(findings, hits) if not h],
            "thresholds": {"area": AREA_MIN, "behaviour": BEHAVIOUR_MIN}}


# ---- pass^k and report ------------------------------------------------------------------------------

def _graded(trials):
    return [t for t in trials if t.get("grade")]


def pass_k(trials):
    """A defect passes only when every graded trial of the case found it."""
    graded = _graded(trials)
    if not graded:
        return {"k": 0, "defects": 0, "passed": [], "pass_k": 0.0}
    ids = graded[0]["grade"]["found"] + graded[0]["grade"]["missed"]
    passed = [d for d in ids if all(d in t["grade"]["found"] for t in graded)]
    return {"k": len(graded), "defects": len(ids), "passed": passed, "pass_k": len(passed) / len(ids)}


def _mean(values):
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def aggregate(reviewer, trials):
    cases, n_found, n_total, n_pass, n_defects = {}, 0, 0, 0, 0
    for cid in sorted({t["case"] for t in trials}):
        ts = [t for t in trials if t["case"] == cid]
        g = _graded(ts)
        pk = pass_k(ts)
        cases[cid] = {"trials": len(ts), "graded": len(g),
                      "recall_mean": _mean([t["grade"]["recall"] for t in g]),
                      "recall_per_trial": [t["grade"]["recall"] for t in g],
                      "found_per_trial": [t["grade"]["found"] for t in g],
                      "pass_k": pk,
                      "false_claims_mean": _mean([len(t["grade"]["false_claims"]) for t in g]),
                      "near_misses": sum(len(t["grade"]["near_misses"]) for t in g),
                      "statuses": [t.get("status") for t in ts]}
        n_found += sum(len(t["grade"]["found"]) for t in g)
        n_total += sum(len(t["grade"]["found"]) + len(t["grade"]["missed"]) for t in g)
        n_pass += len(pk["passed"])
        n_defects += pk["defects"]
    g = _graded(trials)
    overall = {"recall": n_found / n_total if n_total else None,
               "pass_k": n_pass / n_defects if n_defects else None,
               "mean_findings": _mean([t["grade"]["n_findings"] for t in g]),
               "mean_false_claims": _mean([len(t["grade"]["false_claims"]) for t in g]),
               "mean_seconds": _mean([t.get("seconds") for t in trials]),
               "mean_credits": _mean([t.get("credits") for t in trials]),
               "mean_cost_usd": _mean([t.get("cost_usd") for t in trials]),
               "trials": len(trials), "graded": len(g)}
    return {"reviewer": reviewer, "cases": cases, "overall": overall,
            "thresholds": {"area": AREA_MIN, "behaviour": BEHAVIOUR_MIN}}


def _fmt(v, pct=False):
    if v is None:
        return "–"
    return f"{v:.0%}" if pct else (f"{v:.2f}" if isinstance(v, float) else str(v))


def render_markdown(rep):
    head = ("| case | trials | recall (mean) | pass^k | found per trial | false claims (mean) | near misses |\n"
            "|---|---|---|---|---|---|---|")
    rows = []
    for cid, c in rep["cases"].items():
        found = "; ".join(",".join(f) or "-" for f in c["found_per_trial"]) or "-"
        pk = c["pass_k"]
        rows.append(f"| {cid} | {c['graded']}/{c['trials']} | {_fmt(c['recall_mean'], True)} | "
                    f"{len(pk['passed'])}/{pk['defects']} (k={pk['k']}) | {found} | "
                    f"{_fmt(c['false_claims_mean'])} | {c['near_misses']} |")
    o = rep["overall"]
    rows.append(f"| overall | {o['graded']}/{o['trials']} | {_fmt(o['recall'], True)} | {_fmt(o['pass_k'], True)} | "
                f"mean findings {_fmt(o['mean_findings'])} | {_fmt(o['mean_false_claims'])} | – |")
    cost = (f"Mean per trial: {_fmt(o['mean_seconds'])} s, credits {_fmt(o['mean_credits'])}, "
            f"USD {_fmt(o['mean_cost_usd'])}.")
    return f"## {rep['reviewer']}\n\n{head}\n" + "\n".join(rows) + f"\n\n{cost}\n"
