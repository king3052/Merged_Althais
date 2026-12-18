"""
clinic_program/vbc_eval.py: the VBC module's eval (addendum, Change 4). Synthetic notes and patients only.

    python -m clinic_program.vbc_eval [--visits 400] [--seeds 5] [--model]   → docs/VBC_EVAL.md

HCC suggestions: precision and recall against the generator's truth, per category, and the share of suggestions whose
quote is verbatim in the note (must be 100%). The generator is written to make the rules extractor miss and misfire in
the ways real notes do, so the numbers are not a tautology: about 1 in 6 addressed conditions is phrased in words the
phrase list doesn't have ("sugar diabetes", "cardiac failure"), some addressed conditions are written with a negation
in the sentence ("no COPD exacerbation today; continue tiotropium"), and some sentences mention a condition as a risk
while a MEAT word is present ("discussed the risk of heart failure..."). Distractors the extractor must skip: negated,
family history, past-history lists, already coded, superseded by a more specific code.
Quality gaps: the CSV against the generator's truth (exact match per patient and measure).
--model also runs the model extractor (needs a backend: CHART_BACKEND etc.; synthetic notes only).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import os
import random
import sys
from typing import Dict, List

from clinic_program import vbc

AS_OF = dt.date(2026, 12, 1)
ORG = "org_vbc_eval"

# phrasing per code: in the phrase list, and outside it (the extractor should miss these: recall is measured honestly)
KNOWN = {c: m["phrases"] for c, m in vbc.TEST_MAPPING.items()}
UNKNOWN = {"E11.9": ["sugar diabetes", "adult-onset diabetes"], "E11.22": ["kidney damage from his diabetes"],
           "N18.4": ["advanced renal insufficiency (GFR in the 20s)"], "I50.9": ["cardiac failure", "weak heart pump (EF 30%)"],
           "J44.9": ["chronic bronchitis with fixed obstruction"], "I48.91": ["irregular rhythm consistent with AF"],
           "E66.01": ["BMI of 44 with obesity-related limits"]}
ADDRESSED = ["{c} is stable; continue current medications.", "{c}: reviewed today, plan to recheck labs in 3 months.",
             "Assessment: {c}, improving on current plan.", "{c} remains uncontrolled; increase dose and follow up in 2 weeks.",
             "For {c}, counseled on diet and refilled medications.", "{c} - monitoring, labs ordered today."]
ADDRESSED_NEG = {"J44.9": "No COPD exacerbation today; continue tiotropium.",     # addressed, but a negation precedes it
                 "I50.9": "No signs of heart failure decompensation; continue carvedilol.",
                 "I48.91": "No palpitations from atrial fibrillation today; continue apixaban."}
RISK_FP = {"I50.9": "Discussed the risk of heart failure if blood pressure stays high; continue lisinopril.",
           "E11.9": "Counseled that weight gain raises the risk of type 2 diabetes; plan to recheck in a year."}
NEGATED = ["Denies {c}.", "No history of {c}.", "Negative for {c} on prior workup."]
FAMILY = ["Mother has {c}.", "Family history of {c} in father."]
FILLER = ["Patient presents for a follow-up visit.", "Vitals reviewed.", "Lungs clear to auscultation.", "Heart regular rate.",
          "Return to clinic as needed.", "Medication list reconciled."]


def visit(rng: random.Random, i: int) -> dict:
    codes = list(vbc.TEST_MAPPING)
    truth, lines, coded, addressed = set(), [rng.choice(FILLER)], [], set()
    present = rng.sample(codes, rng.choice([0, 1, 1, 2, 2, 3]))
    if "E11.22" in present and "E11.9" in present:
        present.remove("E11.9")
    for c in present:
        r = rng.random()
        if c in ADDRESSED_NEG and r < 0.1:
            lines.append(ADDRESSED_NEG[c]); truth.add(c); addressed.add(c)
        elif r < 0.25:                                     # history-only: in the PMH list, not addressed today
            lines.insert(0, "PMH: " + rng.choice(KNOWN[c]) + ".")
        else:
            ph = rng.choice(UNKNOWN[c]) if rng.random() < 0.17 else rng.choice(KNOWN[c])
            lines.append(rng.choice(ADDRESSED).format(c=ph[0].upper() + ph[1:]))
            truth.add(c)
            addressed.add(c)
            if rng.random() < 0.3:                         # already coded on the visit: not a suggestion
                coded.append(c)
                truth.discard(c)
    if "E11.22" in addressed and rng.random() < 0.5:         # the general code mentioned too; the specific one wins
        lines.append("Type 2 diabetes managed with metformin, continue.")
    for c in rng.sample(codes, rng.choice([0, 1, 1, 2])):
        if c in present:
            continue
        lines.append(rng.choice(NEGATED + FAMILY).format(c=rng.choice(KNOWN[c])))
    if rng.random() < 0.08:
        c = rng.choice(list(RISK_FP))
        if c not in present:
            lines.append(RISK_FP[c])
    lines.append(rng.choice(FILLER))
    if "E11.22" in coded:
        truth.discard("E11.9")
    return {"patient_id": f"ZZTEST{i:05d}", "visit_id": f"V{i:05d}", "note": " ".join(lines), "coded": coded, "truth": truth}


def patient(rng: random.Random, i: int) -> dict:
    age = rng.randint(30, 88)
    probs = [c for c, p in (("E11.9", .3), ("I10", .45)) if rng.random() < p]
    days = lambda lo, hi: (AS_OF - dt.timedelta(days=rng.randint(lo, hi))).isoformat()   # noqa: E731
    p = {"patient_id": f"ZZTEST{i:05d}", "age": age, "problems": probs, "a1c": None, "bp": None, "colorectal": None}
    if rng.random() < .8:
        p["a1c"] = {"date": days(10, 500), "value": round(rng.uniform(5.5, 11.5), 1)}
    if rng.random() < .85:
        p["bp"] = {"date": days(5, 480), "systolic": rng.randint(110, 165), "diastolic": rng.randint(65, 100)}
    if rng.random() < .6:
        t = rng.choice(list(vbc.SCREEN_YEARS))
        p["colorectal"] = {"date": days(30, 365 * 12), "type": t}
    truth = set()
    if 18 <= age <= 75 and "E11.9" in probs:
        a = p["a1c"]
        if not a or dt.date.fromisoformat(a["date"]) < AS_OF - dt.timedelta(days=365) or a["value"] > 9:
            truth.add("diabetes_a1c")
    if 18 <= age <= 85 and "I10" in probs:
        b = p["bp"]
        if not b or dt.date.fromisoformat(b["date"]) < AS_OF - dt.timedelta(days=365) or b["systolic"] >= 140 or b["diastolic"] >= 90:
            truth.add("blood_pressure")
    if 45 <= age <= 75:
        c = p["colorectal"]
        yrs = vbc.SCREEN_YEARS.get(c["type"]) if c else None
        if not c or (AS_OF - dt.date.fromisoformat(c["date"])).days > 365 * yrs + yrs // 4:
            truth.add("colorectal_screening")
    p["truth"] = truth
    return p


def run(n_visits: int = 400, seeds: int = 5, model_backend=None) -> dict:
    res = {"rules": {"tp": 0, "fp": 0, "fn": 0, "suggestions": 0, "verbatim": 0, "by_cat": {}, "fp_examples": [], "fn_examples": []},
           "model": None, "gaps": {"patients": 0, "rows": 0, "exact": 0, "mismatch": 0}}
    extractors = [("rules", None)] + ([("model", model_backend)] if model_backend else [])
    if model_backend:
        res["model"] = {"tp": 0, "fp": 0, "fn": 0, "suggestions": 0, "verbatim": 0, "by_cat": {}, "fp_examples": [], "fn_examples": []}
    for seed in range(seeds):
        rng = random.Random(seed)
        visits = [visit(rng, seed * 100000 + i) for i in range(n_visits)]
        for name, be in extractors:
            r = res[name]
            for v in (visits if name == "rules" else visits[:min(60, len(visits))]):     # the model costs calls: a sample
                got = vbc.suggest(v["note"], v["coded"], extractor=name, backend=be, synthetic=True)
                codes = {s["icd10"] for s in got}
                r["suggestions"] += len(got)
                r["verbatim"] += sum(1 for s in got if s["quote"] and s["quote"] in v["note"])
                for c in codes | v["truth"]:
                    cat = vbc.TEST_MAPPING[c]["category"]
                    d = r["by_cat"].setdefault(cat, {"tp": 0, "fp": 0, "fn": 0})
                    k = "tp" if c in codes and c in v["truth"] else "fp" if c in codes else "fn"
                    d[k] += 1
                    r[k] += 1
                    ex = r[k + "_examples"] if k != "tp" else None
                    if ex is not None and len(ex) < 4:
                        ex.append(f"{c}: {v['note'][:200]}")
        pats = [patient(rng, seed * 100000 + i) for i in range(n_visits)]
        rows = list(csv.DictReader(io.StringIO(vbc.gaps_csv(ORG, pats, AS_OF))))
        got: Dict[str, set] = {}
        for row in rows:
            got.setdefault(row["patient_ref"], set()).add(row["measure"])
        g = res["gaps"]
        g["patients"] += len(pats)
        g["rows"] += len(rows)
        for p in pats:
            same = got.get(vbc.patient_ref(ORG, p["patient_id"]), set()) == p["truth"]
            g["exact" if same else "mismatch"] += 1
        g["names_or_dobs_in_csv"] = sum(1 for row in rows if "ZZTEST" in ",".join(row.values()))
    for name in ("rules", "model"):
        r = res[name]
        if r:
            r["precision"] = r["tp"] / (r["tp"] + r["fp"]) if r["tp"] + r["fp"] else 1.0
            r["recall"] = r["tp"] / (r["tp"] + r["fn"]) if r["tp"] + r["fn"] else 1.0
    return res


def markdown(res: dict, n_visits: int, seeds: int) -> str:
    def block(name, r):
        rows = "\n".join(f"| {cat} | {d['tp']} | {d['fp']} | {d['fn']} | {d['tp'] / max(1, d['tp'] + d['fp']):.0%} | {d['tp'] / max(1, d['tp'] + d['fn']):.0%} |"
                         for cat, d in sorted(r["by_cat"].items()))
        fps = "\n".join(f"- `{x}`" for x in r["fp_examples"]) or "- none"
        fns = "\n".join(f"- `{x}`" for x in r["fn_examples"]) or "- none"
        return (f"### {name}\n\n| Measure | Result |\n|---|---|\n| Precision | {r['precision']:.1%} ({r['tp']} right of {r['tp'] + r['fp']}) |\n"
                f"| Recall | {r['recall']:.1%} ({r['tp']} found of {r['tp'] + r['fn']}) |\n"
                f"| Suggestions with a verbatim quote from the note | {r['verbatim']}/{r['suggestions']} |\n\n"
                f"| Category | TP | FP | FN | Precision | Recall |\n|---|---|---|---|---|---|\n{rows}\n\n"
                f"Wrong suggestions (examples):\n{fps}\n\nMissed (examples):\n{fns}\n")
    g = res["gaps"]
    return (f"# VBC module eval\n\n**Synthetic notes and patients only** ({seeds} seeds × {n_visits} visits and {n_visits} patients). "
            f"Mapping: {vbc.MAPPING_NOTE} These numbers show how the extractor and the gap rules behave on notes written to "
            "trip them up; they are not a measure of accuracy on real charts, which needs a coder-labelled sample after the BAA.\n\n"
            "## HCC suggestions\n\n" + block("Rules extractor", res["rules"]) +
            ("\n" + block("Model extractor (sample of 60 visits per seed)", res["model"]) if res["model"] else
             "\nModel extractor: not run here (no model backend in this environment; `--model` runs it).\n") +
            "\n## Quality-gap CSV\n\n| Measure | Result |\n|---|---|\n"
            f"| Patients whose gaps exactly match the truth | {g['exact']}/{g['patients']} |\n| Gap rows | {g['rows']} |\n"
            f"| Rows with a chart number, name or birth date | {g['names_or_dobs_in_csv']} |\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--visits", type=int, default=400)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--model", action="store_true")
    a = ap.parse_args()
    be = None
    if a.model:
        import chart_extract
        be = chart_extract.backend_from_env()
    res = run(a.visits, a.seeds, be)
    md = markdown(res, a.visits, a.seeds)
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "VBC_EVAL.md"), "w") as f:
        f.write(md)
    print(md)
    r = res["rules"]
    ok = r["verbatim"] == r["suggestions"] and res["gaps"]["mismatch"] == 0 and res["gaps"]["names_or_dobs_in_csv"] == 0 \
        and r["precision"] >= 0.9 and r["recall"] >= 0.7
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
