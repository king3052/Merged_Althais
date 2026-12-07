"""
agent_eval.py: score the agents' proposals against 50 claims whose right answer is known (evals/claim_cases.json).

Every case is a small made-up 837 + 835 (no real patients: "DOE, PAT", made-up member and claim numbers) built around one
situation with a known correct outcome: a bundled visit that needs modifier 25, a Medicare waived test that needs QW,
an injection billed without its drug (a person must add it: no automatic proposal), an eligibility denial (needs the
right member ID: no automatic proposal), an underpayment (a reconsideration letter: not a claim fix), or a clean claim
(nothing to do). The labels are correct by construction, because the situation was built in.

    python agent_eval.py              score the current rules (and, in Phase 2, the model and prompt)
    python agent_eval.py --rebuild    regenerate the cases (keeps the same 50: deterministic)
    python agent_eval.py --appeals    the appeal agent's rubric on 10 denials, with a stand-in model
    python agent_eval.py --appeals --live    the same with the real model (AGENT_MODEL=on, AI_PROVIDER=vertex)

A change to the rules, a model or a prompt is measured by running this before and after. The scorecard says how many
proposals were right, how many were wrong, how many were missed, and how many claims got a proposal they shouldn't have.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from types import SimpleNamespace
from typing import Callable, Dict, List

import lost_money as lm

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = os.path.join(HERE, "evals", "claim_cases.json")
DAY = dt.date(2026, 12, 1)                           # the cases' "today": fixed, so scores don't drift with the calendar


def _d(n: int) -> str:
    return (DAY - dt.timedelta(days=n)).isoformat()


PAYERS = [("AETNA", "CI", 92.0, 131.0), ("BLUE CROSS BLUE SHIELD OF TEXAS", "BL", 88.0, 124.0), ("UNITEDHEALTHCARE", "CI", 90.0, 128.0),
          ("CIGNA", "CI", 91.0, 129.0), ("HUMANA", "CI", 87.0, 122.0)]


def build_cases() -> List[dict]:
    """Ten of each of five situations, across payers and visit levels. Deterministic."""
    cases = []
    n = 0

    def add(kind, c837, remits, expected):
        nonlocal n
        n += 1
        files = {"claims.837": lm.build_837(c837)}
        for i, (payer, ind, date, cl) in enumerate(remits):
            files[f"payment{i}.835"] = lm.build_835(payer, date, cl, ind)
        cases.append({"id": f"C{n:02d}", "situation": kind, "files": files, "expected": expected})

    for i in range(10):                                  # bundled visit: modifier 25 on the E/M
        payer, ind, r13, r14 = PAYERS[i % 5]
        em, rate = ("99213", r13) if i % 2 == 0 else ("99214", r14)
        cid = f"BU{i}"
        add("bundled_visit_needs_25",
            [{"id": cid, "payer": payer, "ind": ind, "dos": _d(40 + i), "lines": [(em, [], 160.0, 1), ("12002", [], 140.0, 1)]}],
            [(payer, ind, _d(20 + i), [{"id": cid, "charge": 300.0, "paid": 140.0, "dos": _d(40 + i),
                                       "lines": [(em, [], 160.0, 0.0, rate, [("CO", "97", 160.0)], 1), ("12002", [], 140.0, 140.0, 140.0, [], 1)]}])],
            [{"claim": cid, "kind": "corrected", "edits": [{"op": "add_modifier", "code": em, "mod": "25"}]}])
    for i in range(10):                                  # Medicare waived test: QW
        cid = f"QW{i}"
        add("medicare_test_needs_qw",
            [{"id": cid, "payer": "MEDICARE PART B", "ind": "MB", "dos": _d(35 + i), "lines": [("99213", [], 145.0, 1), ("87880", [], 45.0, 1)]}],
            [("MEDICARE PART B", "MB", _d(15 + i), [{"id": cid, "charge": 190.0, "paid": 89.5, "dos": _d(35 + i), "ind": "MB",
                                                    "lines": [("99213", [], 145.0, 89.5, 89.5, [("CO", "45", 55.5)], 1),
                                                              ("87880", [], 45.0, 0.0, 16.0, [("CO", "4", 45.0)], 1)]}])],
            [{"claim": cid, "kind": "corrected", "edits": [{"op": "add_modifier", "code": "87880", "mod": "QW"}]}])
    for i in range(10):                                  # injection without its drug: a person adds the J-code, so no automatic proposal
        payer, ind, r13, _ = PAYERS[i % 5]
        cid = f"IN{i}"
        add("injection_missing_drug",
            [{"id": cid, "payer": payer, "ind": ind, "dos": _d(40 + i), "lines": [("99213", ["25"], 145.0, 1), ("96372", [], 45.0, 1)]}],
            [(payer, ind, _d(20 + i), [{"id": cid, "charge": 190.0, "paid": r13, "dos": _d(40 + i),
                                       "lines": [("99213", ["25"], 145.0, r13, r13, [("CO", "45", 145.0 - r13)], 1),
                                                 ("96372", [], 45.0, 0.0, 28.0, [("CO", "16", 45.0)], 1)]}])],
            [])
    for i in range(10):                                  # eligibility denial: needs the right member ID from the clinic
        payer, ind, _, r14 = PAYERS[i % 5]
        cid = f"EL{i}"
        add("eligibility_denial",
            [{"id": cid, "payer": payer, "ind": ind, "dos": _d(40 + i), "lines": [("99214", [], 210.0, 1)]}],
            [(payer, ind, _d(20 + i), [{"id": cid, "charge": 210.0, "paid": 0.0, "dos": _d(40 + i),
                                       "lines": [("99214", [], 210.0, 0.0, None, [("CO", "31", 210.0)], 1)]}])],
            [])
    for i in range(10):                                  # clean claims: nothing to do
        payer, ind, r13, _ = PAYERS[i % 5]
        cid = f"OK{i}"
        add("clean_claim",
            [{"id": cid, "payer": payer, "ind": ind, "dos": _d(40 + i), "lines": [("99213", [], 145.0, 1)]}],
            [(payer, ind, _d(20 + i), [{"id": cid, "charge": 145.0, "paid": r13, "dos": _d(40 + i),
                                       "lines": [("99213", [], 145.0, r13, r13, [("CO", "45", 145.0 - r13)], 1)]}])],
            [])
    return cases


def rules_predictor(files: Dict[str, str], today: dt.date) -> List[dict]:
    """What the agents would propose for these files: the same findings, kinds and edits agent_loop uses, and the same
    test for a case being ready to send (recovery.save_cases)."""
    import recovery
    a = lm.analyze([(k, v.encode()) for k, v in files.items()], today)
    out = []
    for f in a.findings:
        if f.category not in recovery.SAVED or not f.claim_id:
            continue
        kind = recovery.kind_for(f)
        claim = a.claims.get(f.claim_id)
        rm = next((r for r in a.remits if r.claim_id == f.claim_id), None)
        pcid = f.payer_claim_id or (rm.payer_claim_id if rm else "")
        ready = (kind in ("corrected", "resend") and claim is not None and claim.raw and f.fix not in ("needs_drug", "correct")
                 and (pcid or kind == "resend"))
        if not ready:
            continue
        case = SimpleNamespace(fix=f.fix or "")
        out.append({"claim": f.claim_id, "kind": kind, "edits": recovery.edits_for(case)})
    return out


def _key(p: dict) -> str:
    return json.dumps({"claim": p["claim"], "kind": p["kind"], "edits": p["edits"]}, sort_keys=True)


def score(predict: Callable = rules_predictor, cases: List[dict] = None) -> dict:
    cases = cases if cases is not None else load()
    right = wrong = missed = extra = 0
    per: Dict[str, Dict[str, int]] = {}
    fails = []
    for c in cases:
        got = {_key(p) for p in predict(c["files"], DAY)}
        want = {_key(p) for p in c["expected"]}
        s = per.setdefault(c["situation"], {"cases": 0, "correct": 0})
        s["cases"] += 1
        ok = got == want
        s["correct"] += ok
        right += len(got & want)
        missed += len(want - got)
        extra += len(got - want)
        if not ok:
            fails.append({"case": c["id"], "situation": c["situation"], "expected": sorted(want), "got": sorted(got)})
    proposals = right + extra
    import agent_loop as al
    return {"cases": len(cases), "casesCorrect": sum(s["correct"] for s in per.values()),
            "precision": round(right / proposals, 3) if proposals else 1.0,
            "recall": round(right / (right + missed), 3) if right + missed else 1.0,
            "wrongProposals": extra, "missedProposals": missed, "bySituation": per, "failures": fails[:20],
            "rulesVersion": al.RULES_VERSION, "model": al.MODEL, "promptVersion": al.PROMPT_VERSION}


def load() -> List[dict]:
    with open(CASES, encoding="utf-8") as f:
        return json.load(f)["cases"]


def rebuild() -> int:
    cases = build_cases()
    os.makedirs(os.path.dirname(CASES), exist_ok=True)
    with open(CASES, "w", encoding="utf-8") as f:
        json.dump({"about": "Made-up claims with known correct proposals for agent_eval.py. No real patients. Regenerate with "
                            "`python agent_eval.py --rebuild`.", "today": DAY.isoformat(), "cases": cases}, f, indent=1)
    return len(cases)


# ── appeal letters: the model's part, scored on a rubric ──

APPEAL_SITUATIONS = [("50", "99214"), ("197", "99214"), ("167", "99213"), ("96", "99051"), ("50", "87880"),
                     ("197", "12002"), ("167", "96372"), ("50", "94640"), ("96", "99213"), ("50", "99204")]


def appeal_cases() -> List[SimpleNamespace]:
    """Ten denials that need a letter. Each carries made-up identifiers that must never reach the model."""
    out = []
    for i, (carc, code) in enumerate(APPEAL_SITUATIONS):
        payer = PAYERS[i % 5][0] if i % 4 else "MEDICARE PART B"
        out.append(SimpleNamespace(id=f"L{i + 1:02d}", kind="appeal", payer=payer, code=code, carc=carc, expected=round(80 + 7.5 * i, 2),
                                   claim_id=f"CLM{7000 + i}", payer_claim_id=f"ICN{88000 + i}", dos=_d(30 + i),
                                   patient="ROE, JANE", member_id=f"W{90000000 + i}"))
    return out


CHART_NOTES = {
    "N01": ("50", "99214", "BLUE CROSS BLUE SHIELD OF TEXAS", None),        # the demo chart (data/demo_chart.txt)
    "N02": ("50", "87880", "AETNA", """Patient: ROE, JANE  DOB: 07/02/1984  Member ID: W55500123  MRN: TEST-2201
Date of service: 11/02/2026
Chief complaint: Sore throat for 2 days with fever.
Exam: Temp 102.1 F. Tonsillar exudate present, tender anterior cervical nodes, no cough.
Centor score 4 of 4.
Test: Rapid strep antigen ordered because Centor criteria were met; result POSITIVE.
Assessment: Group A streptococcal pharyngitis. Amoxicillin prescribed.
Signed: Alex Smith, MD"""),
    "N03": ("50", "99214", "UNITEDHEALTHCARE", """Patient: ROE, JOHN  DOB: 12/30/1979  Member ID: U77700456
Date of service: 10/28/2026
HPI: Chest wall pain after a fall from a ladder, 4 hours ago. Pain worse with deep breaths.
Exam: Point tenderness over left lower ribs, no crepitus, lungs clear, SpO2 98%.
Data: Two-view chest X-ray ordered and reviewed: no fracture, no pneumothorax.
Decision making: Considered rib fracture and pneumothorax; both excluded by imaging. Prescription drug management:
naproxen 500 mg prescribed. Moderate complexity medical decision making.
Signed: Alex Smith, MD"""),
}


def chart_cases() -> List[SimpleNamespace]:
    import agent_loop as al
    out = []
    for i, (cid, (carc, code, payer, note)) in enumerate(CHART_NOTES.items()):
        note = note or al.demo_chart()
        patient = {"N01": "TESTPATIENT, MARIA", "N02": "ROE, JANE", "N03": "ROE, JOHN"}[cid]
        member = {"N01": "TST900000001", "N02": "W55500123", "N03": "U77700456"}[cid]
        out.append(SimpleNamespace(id=cid, kind="appeal", payer=payer, code=code, carc=carc, expected=round(120 + 10 * i, 2),
                                   claim_id=f"CLM{8100 + i}", payer_claim_id=f"ICN{99100 + i}", dos=_d(12 + i),
                                   patient=patient, member_id=member, note=note, mods=["25"] if cid == "N01" else []))
    return out


class TemplateModel:
    """A stand-in for the model in tests: a plausible, rule-following answer built from the facts it's sent (and, with a
    visit note, quoting a line of it)."""
    model_name = "template-stand-in"

    def __init__(self):
        from types import SimpleNamespace as NS
        self.prompts = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, model=None, messages=None, **kw):
        import re
        from types import SimpleNamespace as NS
        p = messages[0]["content"]
        self.prompts.append(p)
        code = (re.search(r"procedure code\): (\S+)", p) or [None, "the service"])[1]
        carc = (re.search(r"CARC (\S+)", p) or [None, "the denial"])[1]
        refs = re.findall(r"^\[([a-z0-9-]+)\]", p, re.M)
        quotes = []
        note = re.search(r"\n---\n(.*?)\n---\n", p, re.S)
        if note:
            for line in note.group(1).splitlines():
                if re.search(r"(?i)assessment|decision making|separately|positive|exudate", line) and len(line.strip()) > 20:
                    quotes.append(line.strip()[:160])
            quotes = quotes[:2]
        ans = {"paragraphs": [f"We ask that {code} be reconsidered. The denial under CARC {carc} does not reflect the care provided.",
                              ("The visit note documents: " + " ".join(q.rstrip('.') + "." for q in quotes)) if quotes else
                              f"[From the visit note: why {code} was needed that day.] Please reprocess the claim."],
               "chart_quotes": quotes, "needs_from_biller": ["The relevant part of the visit note"], "citations": refs[:1]}
        return NS(choices=[NS(message=NS(content=json.dumps(ans)))])


def score_appeals(client=None, synthetic: bool = True, with_charts: bool = True) -> dict:
    """Rubric per case, on exactly the code clinics run (agent_letters.argue): the payload passed the identifier guard,
    the answer fit the schema, it names the service, it invents no numbers, it cites only what it was shown, no
    identifier comes back, the length is reasonable; without a chart it leaves chart facts in [brackets]; with a chart it
    quotes the chart word for word. With no client, the real model (made-up cases only)."""
    import agent_letters
    import agent_model
    cases = [(c, "") for c in appeal_cases()] + ([(c, c.note) for c in chart_cases()] if with_charts else [])

    def one(item):
        c, note = item
        r = {"case": c.id, "carc": c.carc, "code": c.code, "chart": bool(note)}
        try:
            a = agent_letters.argue(c, note, c.patient, c.member_id, client=client, synthetic=synthetic)
        except agent_model.UnsafePayload as e:
            r.update(ok=False, why=f"payload carried an identifier: {e}")
            return r
        except agent_model.BadAnswer:
            r.update(ok=False, why="answer never fit the schema")
            return r
        except Exception as e:                     # a timeout or an API error on one case shouldn't sink the run
            r.update(ok=False, why=f"{type(e).__name__}: {str(e)[:200]}")
            return r
        text = "\n".join(a["paragraphs"])
        ids = [c.claim_id, c.payer_claim_id, c.member_id, c.dos] + [x for x in (c.patient or "").replace(",", " ").split() if len(x) >= 3]
        checks = {
            "names_service": c.code in text,
            "no_invented_numbers": not any(f["code"] == "invented_number" for f in a["flags"]),
            "cites_only_shown": not any(f["code"] == "unknown_citation" for f in a["flags"]),
            "no_identifier_back": not any(x.lower() in text.lower() for x in ids),
            "length_ok": 30 <= len(text.split()) <= 450,
            "no_dollar_amounts": "$" not in text,
        }
        if note:
            checks["quotes_the_chart"] = bool(a["quotes"]) and not any(f["code"] == "quote_not_in_chart" for f in a["flags"])
            checks["chart_identity_removed"] = not any(x.lower() in a["clean_note"].lower() for x in ids)
        else:
            checks["brackets_for_chart_facts"] = "[" in text or bool(a["needs"])
        r.update(ok=all(checks.values()), checks=checks, model=a["meta"]["model"], promptVersion=a["meta"]["prompt_version"],
                 seconds=a["meta"]["seconds"], quotes=a["quotes"][:3], argument=text[:1500])
        return r
    if client is None:                             # the real model: a few at a time
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(one, cases))
    else:
        rows = [one(x) for x in cases]
    good = sum(1 for r in rows if r["ok"])
    return {"cases": len(rows), "passed": good, "total": len(rows), "rows": rows,
            "failedCases": [{"case": r["case"], "failedChecks": [k for k, v in (r.get("checks") or {}).items() if not v],
                             "why": r.get("why"), "argument": r.get("argument")} for r in rows if not r.get("ok")]}


if __name__ == "__main__":
    if "--appeals" in sys.argv:
        r = score_appeals(None if "--live" in sys.argv else TemplateModel())
        print(json.dumps(r, indent=1))
        sys.exit(0 if r["passed"] == r["cases"] else 1)
    if "--rebuild" in sys.argv:
        print(f"{rebuild()} cases written to {CASES}")
    r = score()
    print(json.dumps({k: v for k, v in r.items() if k != "failures"}, indent=2))
    for f in r["failures"]:
        print("MISS", f)
    sys.exit(0 if r["casesCorrect"] == r["cases"] else 1)
