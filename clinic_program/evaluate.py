"""The program's eval: synthetic clinics with injected problems -> discovery -> dispatch, scored against the ground truth.

    python -m clinic_program.evaluate            10 seeds x 3 scenarios, writes docs/CLINIC_PROGRAM_EVAL.md
    python -m clinic_program.evaluate --seeds 3  quicker

Scenarios
    strong   the problems as synthetic.py builds them (a 4x slower biller, 40% loops, 85% AETNA denials, ...)
    subtle   the same problems, weaker (1.8x slower, 25% loops, 45% denials, 6 underpaid lines, a 35% UHC shift)
    clean    the same clinic with nothing injected: every finding here is a false positive

Scored per injected problem: detected (the finding with its exact key), the finding's estimate against the number the
problem was built with, and where it was dispatched (registry match with default statuses: the denials agent is in
approval_required because it passes its eval; every other agent starts in shadow). Findings that match no injected
problem (and aren't one it legitimately causes) are false positives.

These are SYNTHETIC results: they show the detectors find what was built into made-up data and stay quiet on a clean
made-up clinic. They are not real-world accuracy. Real clinics are messier (mixed tasks, partial data, odd payers).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import statistics as st
from typing import Dict, List

import lost_money as lm
from clinic_program import discover, registry, synthetic as sy

SUBTLE = {"SLOW_FACTOR": 1.8, "LOOP_RATE": 0.25, "AETNA_BUNDLE_RATE": 0.45, "UNDERPAID": 6, "UHC_SHIFT_RATE": 0.35}
DEFAULT_STATUS = {a["agent_id"]: ("approval_required" if a["agent_id"] == "denials" else "shadow") for a in registry.CATALOGUE}


@contextlib.contextmanager
def strength(overrides: Dict[str, float]):
    old = {k: getattr(sy, k) for k in overrides}
    try:
        for k, v in overrides.items():
            setattr(sy, k, v)
        yield
    finally:
        for k, v in old.items():
            setattr(sy, k, v)


def dispatch_target(finding_type: str) -> str:
    """Where a finding of this type goes with default statuses (the same order registry.match uses)."""
    cands = [a for a in registry.CATALOGUE if finding_type in a["problem_types"]]
    cands.sort(key=lambda a: (0 if DEFAULT_STATUS[a["agent_id"]] == "approval_required" else 1, registry.CATALOGUE.index(a)))
    return cands[0]["agent_id"] if cands else "engineering"


def _matches(f: dict, truth: dict) -> bool:
    if f["finding_type"] != truth["finding_type"]:
        return False
    if truth["finding_type"] == "payer_shift":
        return f["title"].startswith(truth["key"] + "'s")
    return f["fingerprint"] == discover.fingerprint(truth["finding_type"], truth["key"])


def run_one(scenario: str, seed: int, days: int = 10) -> dict:
    inject = scenario != "clean"
    ctx = strength(SUBTLE) if scenario == "subtle" else contextlib.nullcontext()
    with ctx:
        ev = sy.workflow(days=days, seed=seed, inject=inject)
        files, ct = sy.claims(seed=seed, inject=inject)
        a = lm.analyze(files, dt.date.today())
        found = discover.run(a, ev)
        months = discover._months(a)
        truths = sy.ground_truth(days, ct, months) if inject else []
    rows, explained = [], set()
    for t in truths:
        hit = next((f for f in found if _matches(f, t)), None)
        row = {"problem": t["id"], "type": t["finding_type"], "detected": hit is not None, "expected_dispatch": t["dispatch"],
               "dispatched_to": dispatch_target(t["finding_type"]) if hit else None}
        if hit:
            explained.add(hit["fingerprint"])
            for metric, field in (("hours_per_month", "estimated_hours_per_month"), ("dollars_per_month", "estimated_dollars")):
                if metric in t and t[metric]:
                    row["truth"], row["estimate"] = t[metric], hit[field]
                    row["error_pct"] = round(abs(hit[field] - t[metric]) / t[metric] * 100, 1)
        rows.append(row)
    allowed_also = {x for t in truths for x in t.get("also", [])}
    opps = [f for f in found if f["finding_type"] in discover.OPPORTUNITIES]
    found = [f for f in found if f["finding_type"] not in discover.OPPORTUNITIES]     # opportunities aren't problems
    false_pos = [f for f in found if f["fingerprint"] not in explained and f["finding_type"] not in allowed_also]
    secondary = [f["finding_type"] for f in found if f["fingerprint"] not in explained and f["finding_type"] in allowed_also]
    return {"scenario": scenario, "seed": seed, "problems": rows, "false_positives": [{"type": f["finding_type"], "title": f["title"]} for f in false_pos],
            "secondary": secondary, "findings": len(found),
            # automation candidates: the routine tasks should be offered; the deliberately non-routine one (working
            # denials: same screens, a different back-and-forth every time) never should
            "candidates": len(opps), "nonroutine_offered": sum(1 for f in opps if "denials" in json.dumps(f["evidence"]))}


def run(seeds: int = 10) -> dict:
    runs = [run_one(s, seed) for s in ("strong", "subtle", "clean") for seed in range(1, seeds + 1)]
    summary = {}
    for scen in ("strong", "subtle", "clean"):
        rs = [r for r in runs if r["scenario"] == scen]
        per: Dict[str, dict] = {}
        for r in rs:
            for p in r["problems"]:
                s = per.setdefault(p["problem"], {"type": p["type"], "runs": 0, "detected": 0, "dispatch_ok": 0, "errors": [],
                                                   "expected_dispatch": p["expected_dispatch"]})
                s["runs"] += 1
                s["detected"] += p["detected"]
                s["dispatch_ok"] += p["detected"] and p["dispatched_to"] == p["expected_dispatch"]
                if "error_pct" in p:
                    s["errors"].append(p["error_pct"])
        summary[scen] = {"runs": len(rs), "false_positives": sum(len(r["false_positives"]) for r in rs),
                         "candidates_per_run": round(sum(r["candidates"] for r in rs) / max(len(rs), 1), 1),
                         "nonroutine_offered": sum(r["nonroutine_offered"] for r in rs),
                         "fp_examples": [fp for r in rs for fp in r["false_positives"]][:5],
                         "problems": {k: {**{x: v[x] for x in ("type", "runs", "detected", "dispatch_ok", "expected_dispatch")},
                                          "median_error_pct": round(st.median(v["errors"]), 1) if v["errors"] else None}
                                      for k, v in per.items()}}
    return {"generated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z", "seeds": seeds, "summary": summary, "runs": runs}


def markdown(res: dict) -> str:
    s = res["summary"]
    out = ["# Clinic program eval (synthetic)", "",
           f"Generated {res['generated']} by `python -m clinic_program.evaluate` ({res['seeds']} seeds per scenario).", "",
           "**These are synthetic results.** The clinics, staff, claims and payers are made up, and the problems were built in "
           "on purpose. They show the detectors find what was injected and stay quiet on a clean clinic. They are **not** "
           "real-world accuracy: real clinics mix tasks, have partial data and payers that don't behave like a generator.", ""]
    for scen, title in (("strong", "Strong problems (as built in synthetic.py)"), ("subtle", "Subtle problems (weaker versions)")):
        out += [f"## {title}", "", "| Problem | Finding type | Detected | Dispatched correctly | Expected dispatch | Median estimate error |",
                "|---|---|---|---|---|---|"]
        for k, v in s[scen]["problems"].items():
            err = f"{v['median_error_pct']}%" if v["median_error_pct"] is not None else "n/a (no dollar/hour truth)"
            out.append(f"| {k} | `{v['type']}` | {v['detected']}/{v['runs']} | {v['dispatch_ok']}/{v['runs']} | {v['expected_dispatch']} | {err} |")
        out += ["", f"False positives: **{s[scen]['false_positives']}** across {s[scen]['runs']} runs.", ""]
        if s[scen]["fp_examples"]:
            out += ["Examples:", *[f"- `{x['type']}`: {x['title']}" for x in s[scen]["fp_examples"]], ""]
    out += ["## Clean clinic (nothing injected)", "", f"False positives: **{s['clean']['false_positives']}** across {s['clean']['runs']} runs "
            "(every problem finding on a clean clinic counts as one).", "",
            "## Automation candidates", "",
            "Opportunities, not problems: a clean clinic still has routine work worth handing to an agent, so they aren't false positives. "
            "The check is that the non-routine task built in (working denials: the same screens, a different back-and-forth every run) is never offered.", "",
            "| Scenario | Candidates per run | Non-routine task offered |", "|---|---|---|",
            *[f"| {k} | {s[k]['candidates_per_run']} | {s[k]['nonroutine_offered']} |" for k in ("strong", "subtle", "clean")], ""]
    if s["clean"]["fp_examples"]:
        out += ["Examples:", *[f"- `{x['type']}`: {x['title']}" for x in s["clean"]["fp_examples"]], ""]
    out += ["## How to read this", "",
            "- **Detected** means a finding with the exact key (payer + code + modifiers, the task, the handoff) of the injected problem.",
            "- **Secondary findings** an injected problem legitimately causes (AETNA's missing modifier 25 is also a coding risk and a set of "
            "fixable denials) are not counted as false positives; anything else is.",
            "- **Dispatch** uses default registry statuses: the denials agent is `approval_required` (it scores 50/50 on `agent_eval.py`); "
            "appeals, pre-send, coding feedback and Autofill start in `shadow` until their evals pass; workflow problems have no agent and "
            "become engineering cases.",
            "- **Estimate error** compares the finding's monthly hours or dollars with the number the problem was built with "
            "(e.g. 18 extra minutes x 4 charge entries a day x 21.7 working days for the slow biller).", ""]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "CLINIC_PROGRAM_EVAL.md"))
    args = ap.parse_args(argv)
    res = run(args.seeds)
    with open(args.out, "w") as fh:
        fh.write(markdown(res))
    s = res["summary"]
    print(json.dumps({k: {"false_positives": v["false_positives"], "detected": {p: f"{x['detected']}/{x['runs']}" for p, x in v["problems"].items()}}
                      for k, v in s.items()}, indent=1))
    strong = s["strong"]["problems"]
    ok = all(v["detected"] == v["runs"] and v["dispatch_ok"] == v["runs"] for v in strong.values()) and s["clean"]["false_positives"] == 0 \
        and all(s[k]["nonroutine_offered"] == 0 for k in s)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
