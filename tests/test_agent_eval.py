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


def test_the_appeal_rubric_passes_a_rule_following_model_and_catches_a_bad_one():
    good = ae.score_appeals(ae.TemplateModel())
    assert good["cases"] == 13 and good["passed"] == 13
    assert all(r["checks"]["quotes_the_chart"] and r["checks"]["chart_identity_removed"] for r in good["rows"] if r["chart"])
    stand_in = ae.TemplateModel()
    ae.score_appeals(stand_in)
    sent = "\n".join(stand_in.prompts)
    for c in ae.appeal_cases() + ae.chart_cases():           # nothing identifying ever reached the model
        for secret in (c.claim_id, c.payer_claim_id, c.patient, c.member_id, c.dos) + tuple(c.patient.replace(",", " ").split()):
            assert secret.lower() not in sent.lower(), secret
    for dob in ("03/14/1991", "07/02/1984", "12/30/1979", "432-555-0142", "TEST-2201"):
        assert dob not in sent, dob

    class Inventor(ae.TemplateModel):
        def _create(self, model=None, messages=None, **kw):
            from types import SimpleNamespace as NS
            ans = {"paragraphs": ["The visit lasted 47 minutes and the temperature was 103.2, so the service was necessary."],
                   "needs_from_biller": [], "citations": ["not-a-real-reference"]}
            return NS(choices=[NS(message=NS(content=json.dumps(ans)))])
    bad = ae.score_appeals(Inventor(), with_charts=False)
    assert bad["passed"] == 0
    assert all(not r["checks"]["no_invented_numbers"] and not r["checks"]["cites_only_shown"] for r in bad["rows"])
