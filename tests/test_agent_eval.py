"""The agents' eval (agent_eval.py): 50 made-up claims with known answers, and the scorer catches a worse predictor."""
import json

import agent_eval as ae


def test_the_cases_are_50_made_up_claims_with_no_real_patients():
    cases = ae.load()
    assert len(cases) == 50 and len({c["id"] for c in cases}) == 50
    assert {c["situation"] for c in cases} == {"bundled_visit_needs_25", "medicare_test_needs_qw", "injection_missing_drug",
                                              "eligibility_denial", "clean_claim"}
    blob = json.dumps(cases)
    assert "DOE*PAT" in blob and blob.count("NM1*IL*1*") == blob.count("NM1*IL*1*DOE*PAT")   # only the placeholder patient
    assert ae.build_cases() == cases                                                          # the file is what the builder makes


def test_the_current_rules_score_and_the_scorecard_names_the_versions():
    r = ae.score()
    assert r["cases"] == 50 and r["casesCorrect"] == 50 and r["precision"] == 1.0 and r["recall"] == 1.0
    assert r["rulesVersion"] and r["model"]


def test_a_worse_predictor_is_caught():
    def eager(files, today):          # proposes a 25 on every claim: the kind of change the eval must flag
        out = ae.rules_predictor(files, today)
        claims = {p["claim"] for p in out}
        import lost_money as lm
        for c in lm.analyze([(k, v.encode()) for k, v in files.items()], today).claims:
            if c not in claims:
                out.append({"claim": c, "kind": "corrected", "edits": [{"op": "add_modifier", "code": "99213", "mod": "25"}]})
        return out
    r = ae.score(eager)
    assert r["wrongProposals"] >= 30 and r["precision"] < 0.5 and r["casesCorrect"] == 20

    def timid(files, today):
        return []
    r = ae.score(timid)
    assert r["recall"] == 0.0 and r["missedProposals"] == 20


def test_the_eval_predicts_what_the_live_loop_proposes(monkeypatch):
    """Three cases through the real loop (upload -> proposals) give exactly the eval's answer."""
    from test_agent_loop import _client, _org, _up
    for case in [c for c in ae.load() if c["id"] in ("C01", "C12", "C25")]:
        email = f"eval-{case['id'].lower()}@example.com"
        c = _client(email, f"Eval {case['id']} Clinic")
        monkeypatch.setenv("BILLING_SANDBOX_ORGS", _org(email))
        props = _up(c, [(k, v.encode()) for k, v in case["files"].items()]).json()["proposals"]
        got = sorted(ae._key({"claim": p["claimRef"], "kind": p["kind"], "edits": p["edits"]}) for p in props)
        assert got == sorted(ae._key(p) for p in case["expected"]), case["id"]
