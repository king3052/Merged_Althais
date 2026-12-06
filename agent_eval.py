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


class TemplateModel:
    """A stand-in for the model in tests: a plausible, rule-following answer built from the facts it's sent."""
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
        ans = {"paragraphs": [f"We ask that {code} be reconsidered. The denial under CARC {carc} does not reflect the care provided.",
                              f"[From the visit note: why {code} was needed that day.] Please reprocess the claim."],
               "needs_from_biller": ["The relevant part of the visit note"], "citations": refs[:1]}
        return NS(choices=[NS(message=NS(content=json.dumps(ans)))])


def score_appeals(client=None) -> dict:
    """Rubric per case: the payload passed the identifier guard, the answer fit the schema, it names the service, it
    leaves chart facts in [brackets], it invents no numbers, it cites only what it was shown, and no identifier comes
    back in its text. With no client, the real model (AGENT_MODEL=on, AI_PROVIDER=vertex)."""
    import agent_letters
    import agent_model
    rows = []
    for c in appeal_cases():
        facts, refs = agent_letters.appeal_facts(c), agent_letters.references(c)
        ref_text = "\n".join(f"[{r['id']}] {r['text']}" for r in refs) or "(none found)"
        forbid = [c.claim_id, c.payer_claim_id, c.patient, c.member_id, c.dos]
        r = {"case": c.id, "carc": c.carc, "code": c.code}
        try:
            out, meta = agent_model.call("appeal_argument", {"facts": facts, "references": ref_text}, agent_model.AppealArgument,
                                         forbid=forbid, client=client)
        except agent_model.UnsafePayload:
            r.update(ok=False, why="payload carried an identifier")
            rows.append(r)
            continue
        except agent_model.BadAnswer:
            r.update(ok=False, why="answer never fit the schema")
            rows.append(r)
            continue
        text = "\n".join(out.paragraphs)
        checks = {
            "names_service": c.code in text,
            "brackets_for_chart_facts": "[" in text or bool(out.needs_from_biller),
            "no_invented_numbers": not agent_letters.invented_numbers(out.paragraphs, facts + "\n" + ref_text),
            "cites_only_shown": all(x in {r_["id"] for r_ in refs} for x in out.citations),
            "no_identifier_back": not any(f.lower() in text.lower() for f in forbid),
            "length_ok": 30 <= len(text.split()) <= 450,
        }
        r.update(ok=all(checks.values()), checks=checks, model=meta.model, promptVersion=meta.prompt_version, seconds=meta.seconds)
        rows.append(r)
    good = sum(1 for r in rows if r["ok"])
    return {"cases": len(rows), "passed": good, "rows": rows}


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
