"""chart_extract.py and evals/chart_review_eval.py with a fake model: no network, no cost."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "evals"))
import chart_extract as cx            # noqa: E402
import chart_review_cases as crc     # noqa: E402
import chart_review_eval as ev       # noqa: E402

CASES = crc.by_id()
NONE = {"tests": [], "external_notes": [], "independent_historian": None, "independent_interpretation": [],
        "discussion_with_external": None, "risk": [], "total_minutes": None, "procedures": [], "problems": []}
FACTS = {
    "CR02": dict(NONE,
                 problems=[{"text": "hypertension", "type": "stable_chronic", "addressed": True, "quote": "Essential hypertension, stable on amlodipine"},
                           {"text": "hyperlipidemia", "type": "stable_chronic", "addressed": True, "quote": "Hyperlipidemia, at goal on atorvastatin"}],
                 tests=[{"name": "lipid panel", "action": "reviewed", "read_billed_here": False, "quote": "Reviewed lipid panel from Quest"},
                        {"name": "BMP", "action": "reviewed", "read_billed_here": False, "quote": "Reviewed BMP same date"}],
                 risk=[{"type": "rx_drug_management", "detail": "refills", "quote": "90-day refills sent"}]),
    "CR03": dict(NONE, problems=[{"text": "URI", "type": "self_limited_minor", "addressed": True, "quote": "Dx: Viral URI."}],
                 risk=[{"type": "otc_drug", "detail": "saline", "quote": "OTC saline spray and pseudoephedrine"}]),
    "CR07": dict(NONE, problems=[{"text": "asthma exacerbation", "type": "chronic_with_exacerbation", "addressed": True, "quote": "Asthma exacerbation, moderate."}],
                 independent_historian={"who": "father", "quote": "Brought by father, who reports wheezing"},
                 risk=[{"type": "rx_drug_management", "detail": "prednisolone", "quote": "Prednisolone 2 mg/kg daily x 5 days"}],
                 procedures=[{"type": "nebulizer", "what": "DuoNeb nebulizer", "quote": "DuoNeb nebulizer treatment given in clinic"}]),
    "CR17": dict(NONE, problems=[{"text": "laceration", "type": "acute_uncomplicated", "addressed": True, "quote": "Simple laceration of the left forearm"}],
                 risk=[{"type": "minor_procedure_no_risk_factors", "detail": "repair", "quote": "closed with 6 simple interrupted 4-0 nylon sutures"}]),
}


def fake(answers, covered=False):
    seen = []

    def call(system, user):
        seen.append(user)
        for cid, facts in answers.items():
            if CASES[cid]["note"].split("\n")[1][:30] in user:
                return "```json\n" + json.dumps(facts) + "\n```"
        return "{}"
    call.label, call.covered, call.seen = "fake:test", covered, seen
    return call


def test_review_note_runs_the_rules_on_the_models_facts():
    b = fake(FACTS)
    r = cx.review_note(CASES["CR02"]["note"], CASES["CR02"]["billed"], b, synthetic=True)
    assert r["em"]["supported"] == "99214" and r["em"]["direction"] == "under" and r["dropped"] == []
    assert "Dale" not in b.seen[0] and "Faux" not in b.seen[0]          # the model only sees the de-identified note
    r7 = cx.review_note(CASES["CR07"]["note"], CASES["CR07"]["billed"], b, synthetic=True)
    assert [m["missing"] for m in r7["missed"]] == [["94640"], ["J7620"]]


def test_real_notes_never_go_to_an_uncovered_backend():
    with pytest.raises(cx.NotCovered):
        cx.review_note(CASES["CR02"]["note"], ["99213"], fake(FACTS, covered=False), synthetic=False)
    assert cx.review_note(CASES["CR02"]["note"], ["99213"], fake(FACTS, covered=True), synthetic=False)["em"]


def test_openai_backend_is_covered_only_when_declared(monkeypatch):
    monkeypatch.delenv("CHART_BACKEND_BAA", raising=False)
    assert cx.openai_backend("http://127.0.0.1:9/v1", "medgemma2").covered is False
    monkeypatch.setenv("CHART_BACKEND_BAA", "1")
    assert cx.openai_backend("http://127.0.0.1:9/v1", "medgemma2").covered is True


def test_backend_errors_never_carry_the_note():
    b = cx.openai_backend("http://127.0.0.1:9/v1", "medgemma2", timeout=2)
    with pytest.raises(cx.BackendError) as e:
        b(cx.SYSTEM, "Visit note: SECRET-NOTE-TEXT")
    assert "SECRET-NOTE-TEXT" not in str(e.value)


def test_parse_facts_tolerates_wrappers_and_fills_gaps():
    f = cx.parse_facts('Thinking...\n{"problems": [{"text": "x"}, "junk"], "total_minutes": 5}')
    assert f["problems"] == [{"text": "x"}] and f["tests"] == [] and f["total_minutes"] is None
    with pytest.raises(cx.BackendError):
        cx.parse_facts("{not json")


def test_invented_facts_are_dropped_and_counted():
    bad = dict(FACTS["CR03"], risk=[{"type": "hospitalization_decision", "detail": "x", "quote": "sent to the ED for admission"}])
    r = cx.review_note(CASES["CR03"]["note"], CASES["CR03"]["billed"], fake({"CR03": bad}), synthetic=True)
    assert len(r["dropped"]) == 1 and r["em"]["direction"] == "over"


def test_eval_run_and_score():
    data = ev.run(fake(FACTS), only=list(FACTS), progress=None)
    assert set(data["cases"]) == set(FACTS) and all(v["ok"] for v in data["cases"].values())
    s = ev.score(data)                                    # no coder labels yet: scored against intended
    assert s["truth"] == "intended" and s["cases_scored"] == 3 and s["exact"] == 1.0
    assert s["under_precision"] == 1.0 and s["over_precision"] == 1.0 and s["no_em_flagged"] == "1/1"
    assert "not a coder's labels" in ev.table(s)
    assert ev.gate_failures(s) == []


def test_scoring_against_coder_labels_counts_missed_services():
    data = ev.run(fake(FACTS), only=list(FACTS), progress=None)
    truth = {"CR02": {"em": "99214", "services": []}, "CR03": {"em": "99214", "services": []},
             "CR07": {"em": "99214", "services": ["94640", "J7620", "94760"]}, "CR17": {"em": "none", "services": ["12002"]}}
    s = ev.score(data, truth, "coder")
    assert s["exact"] == round(2 / 3, 3) and s["missed_precision"] == 1.0 and s["missed_recall"] == round(2 / 3, 3)
    assert s["over_precision"] == 0.0                     # CR03: we said over, the coder said it matches
    assert any("over_precision" in x for x in ev.gate_failures(s))


def test_errors_are_recorded_not_raised():
    def boom(system, user):
        raise cx.BackendError("down")
    boom.label, boom.covered = "fake:down", False
    data = ev.run(boom, only=["CR01"], progress=None)
    assert data["cases"]["CR01"]["ok"] is False and ev.score(data)["errors"] == 1
