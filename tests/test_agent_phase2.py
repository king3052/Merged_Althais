"""Phase 2: the appeal agent (agent_letters.py through agent_model.py) and playbooks learned from billers' decisions."""
import datetime as dt
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import agent_loop as al
import agent_model
import lost_money as lm
from test_agent_loop import _client, _org, _up

TODAY = dt.date.today()
D = lambda n: (TODAY - dt.timedelta(days=n)).isoformat()   # noqa: E731


class FakeModel:
    """Answers like the model would; records every prompt it was sent."""
    model_name = "fake-gemini"

    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, model=None, messages=None, **kw):
        self.prompts.append(messages[0]["content"])
        a = self.answers.pop(0) if self.answers else self.answers_last
        self.answers_last = a
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=a))])


GOOD = json.dumps({"paragraphs": ["The service was medically necessary. [From the visit note: the symptoms and findings that required 99214.]",
                                  "Reason code 50 does not apply because the documentation supports the level of care billed. Please reprocess the claim."],
                   "needs_from_biller": ["The visit note's assessment"], "citations": []})


def appeal_files(carc="50", n=1, payer="AETNA", ind="CI"):
    claims, lines = [], []
    for i in range(n):
        cid = f"AP{carc}{i}"
        claims.append({"id": cid, "payer": payer, "ind": ind, "dos": D(40 + i), "lines": [("99214", [], 210.0, 1)]})
        lines.append({"id": cid, "charge": 210.0, "paid": 0.0, "dos": D(40 + i), "lines": [("99214", [], 210.0, 0.0, None, [("CO", carc, 210.0)], 1)]})
    return [("a.837", lm.build_837(claims).encode()), ("a.835", lm.build_835(payer, D(20), lines, ind).encode())]


def bundled_files(prefix, n, payer="BLUE CROSS BLUE SHIELD OF TEXAS", ind="BL", start=0):
    claims, lines = [], []
    for i in range(start, start + n):
        cid = f"{prefix}{i}"
        claims.append({"id": cid, "payer": payer, "ind": ind, "dos": D(40 + i), "lines": [("99213", [], 145.0, 1), ("12002", [], 160.0, 1)]})
        lines.append({"id": cid, "charge": 305.0, "paid": 150.0, "dos": D(40 + i),
                      "lines": [("99213", [], 145.0, 0.0, 88.0, [("CO", "97", 145.0)], 1), ("12002", [], 160.0, 150.0, 150.0, [("CO", "45", 10.0)], 1)]})
    return [(f"{prefix}{start}.837", lm.build_837(claims).encode()), (f"{prefix}{start}.835", lm.build_835(payer, D(20), lines, ind).encode())]


@pytest.fixture
def clinic(monkeypatch):
    def make(email, name, letters=True, model=None):
        c = _client(email, name)
        org = _org(email)
        monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
        monkeypatch.setattr(al, "MODEL_CLIENT", model)
        if letters:
            with al.tenant(org) as db:
                al.save_profile(db, org, {"enabledPlaybooks": ["corrected", "resend", "appeal", "reconsideration"]}, "test")
                db.commit()
        return c, org
    return make


def test_the_appeal_agent_writes_the_argument_without_seeing_who_the_patient_is(clinic):
    fake = FakeModel([GOOD])
    c, org = clinic("p2-appeal@example.com", "P2 Appeal Clinic", model=fake)
    props = _up(c, appeal_files()).json()["proposals"]
    assert len(props) == 1
    p = props[0]
    assert p["kind"] == "appeal" and p["model"] == "fake-gemini" and p["promptVersion"] == "appeal-v1.1"
    assert "medically necessary" in p["letter"] and "Doe" in p["letter"].title()             # the header has the patient; the code put it there
    sent = fake.prompts[0]
    for secret in ("AP500", "DOE", "PAT", D(40), "MAP500"):                                   # claim number, patient, date of service, member ID
        assert secret not in sent, secret
    assert "CARC 50" in sent and "99214" in sent
    # brackets must be filled before approval
    assert p["placeholders"] and c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).status_code == 409
    filled = al_fill(p["letter"])
    r = c.post(f"/api/agent/proposals/{p['id']}/edit", json={"confirm": True, "reason": "filled from the chart",
                                                             "edits": [{"op": "letter", "text": filled}]}).json()
    assert r["status"] == "sent" and r["environment"] == "clinic"
    assert c.get(f"/api/agent/proposals/{p['id']}/letter.pdf").content[:4] == b"%PDF"
    # the payer overturns it: the ledger reconciles like any fix
    ans = lm.build_835("AETNA", TODAY.isoformat(), [{"id": "AP500", "charge": 210.0, "paid": 105.0, "dos": D(40),
                                                    "lines": [("99214", [], 210.0, 105.0, 105.0, [("CO", "45", 105.0)], 1)]}], "CI")
    _up(c, [("ans.835", ans.replace("ICNAP500", "ICNAP500R").encode())])
    row = c.get("/api/agent/ledger").json()["rows"][0]
    assert row["paid"] == 105.0 and row["status"] in ("paid", "partial")
    acts = [x["action"] for x in c.get("/api/agent/audit").json()["rows"]]
    assert "letter_approved" in acts and "ledger_reconciled" in acts


def al_fill(text):
    import re
    return re.sub(r"\[[^\]]{2,300}\]", "filled in by the biller", text)


def test_an_invented_number_blocks_the_letter(clinic):
    bad = json.dumps({"paragraphs": ["The patient's pulse was 142 and the visit lasted 45 minutes, so 99214 applies."], "needs_from_biller": [], "citations": []})
    c, org = clinic("p2-invent@example.com", "P2 Invent Clinic", model=FakeModel([bad]))
    p = _up(c, appeal_files()).json()["proposals"][0]
    assert p["blocked"] and any(f["code"] == "invented_number" and "142" in f["message"] for f in p["flags"])
    # a person rewriting it clears the block
    r = c.post(f"/api/agent/proposals/{p['id']}/edit", json={"confirm": True, "edits": [{"op": "letter", "text": al_fill(p["letter"]).replace("142", "the documented")}]})
    assert r.json()["status"] == "sent"


def test_with_the_model_off_the_letter_comes_from_the_template(clinic, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    c, org = clinic("p2-off@example.com", "P2 Off Clinic", model=None)
    p = _up(c, appeal_files()).json()["proposals"][0]
    assert p["model"] == "none (template)" and "appealing the denial" in p["letter"]


def test_letters_are_opt_in(clinic):
    c, org = clinic("p2-optin@example.com", "P2 Optin Clinic", letters=False, model=FakeModel([GOOD]))
    assert _up(c, appeal_files()).json()["proposals"] == []


def test_a_payload_with_an_identifier_never_reaches_the_model(clinic, monkeypatch):
    fake = FakeModel([GOOD])
    c, org = clinic("p2-unsafe@example.com", "P2 Unsafe Clinic", model=fake)
    import agent_letters
    monkeypatch.setattr(agent_letters, "appeal_facts", lambda case: f"Claim {case.claim_id} for the patient")
    p = _up(c, appeal_files()).json()["proposals"][0]
    assert fake.prompts == [] and any(f["code"] == "model_skipped" for f in p["flags"]) and p["model"] == "none (template)"
    for payload in ({"x": "Patient: Jane Roe"}, {"x": "seen 2026-10-01"}, {"x": "member W123456789"}, {"x": "call 432-555-0100"}):
        with pytest.raises(agent_model.UnsafePayload):
            agent_model.check_payload(payload)


def test_a_malformed_answer_gets_one_retry_then_nothing_is_proposed_from_it(clinic):
    fake = FakeModel(["not json", "still not json"])
    c, org = clinic("p2-bad@example.com", "P2 Bad Clinic", model=fake)
    p = _up(c, appeal_files()).json()["proposals"][0]
    assert len(fake.prompts) == 2 and p["model"] == "none (template)" and any("shape" in f["message"] for f in p["flags"])
    fake2 = FakeModel(["oops", GOOD])
    out, meta = agent_model.call("appeal_argument", {"facts": "Payer: AETNA. Code 99214.", "references": "(none)"}, agent_model.AppealArgument, client=fake2)
    assert meta.attempts == 2 and out.paragraphs


def test_the_model_is_off_unless_switched_on_and_baa_covered(monkeypatch):
    import ai_client
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    assert not agent_model.enabled()
    monkeypatch.setenv("AGENT_MODEL", "on")
    monkeypatch.setattr(ai_client, "PROVIDER", "groq")
    assert not agent_model.enabled()                                         # Groq has no BAA
    with pytest.raises(agent_model.ModelOff):
        agent_model.call("appeal_argument", {"facts": "Code 99214", "references": ""}, agent_model.AppealArgument)
    monkeypatch.setattr(ai_client, "PROVIDER", "vertex")
    assert agent_model.enabled()


def test_billers_edits_become_a_rule_an_admin_turns_on(clinic):
    c, org = clinic("p2-play@example.com", "P2 Play Clinic", letters=False)
    props = _up(c, bundled_files("PB", 3)).json()["proposals"]
    assert len(props) == 3
    for p in props:
        r = c.post(f"/api/agent/proposals/{p['id']}/edit", json={"confirm": True, "reason": "BCBS wants 59 on the repair",
                                                                 "edits": p["edits"] + [{"op": "add_modifier", "code": "12002", "mod": "59"}]})
        assert r.json()["status"] == "sent"
    rules = c.get("/api/agent/playbooks").json()["rules"]
    assert len(rules) == 1 and rules[0]["status"] == "suggested" and rules[0]["support"] == 3 and "modifier 59 to 12002" in rules[0]["text"]
    assert c.post(f"/api/agent/playbooks/{rules[0]['id']}/activate").status_code == 403          # billers can't; admins can
    admin = _client("p2-play-admin@example.com", "P2 Play Clinic", role="admin")
    assert admin.post(f"/api/agent/playbooks/{rules[0]['id']}/activate").json()["status"] == "active"
    nxt = _up(c, bundled_files("PB", 1, start=3)).json()["proposals"]
    assert len(nxt) == 1
    assert {"op": "add_modifier", "code": "12002", "mod": "59"} in nxt[0]["edits"] and nxt[0]["playbookRules"] == [rules[0]["id"]]
    assert nxt[0]["newLines"][1]["mods"] == ["59"]


def test_repeated_rejections_become_a_rule_that_stops_the_proposals(clinic):
    c, org = clinic("p2-supp@example.com", "P2 Supp Clinic", letters=False)
    props = _up(c, bundled_files("SU", 3, payer="AETNA", ind="CI")).json()["proposals"]
    for p in props:
        c.post(f"/api/agent/proposals/{p['id']}/reject", json={"reason": "Aetna contract bundles these; we write it off"})
    rules = c.get("/api/agent/playbooks").json()["rules"]
    assert len(rules) == 1 and rules[0]["action"] == "suppress"
    admin = _client("p2-supp-admin@example.com", "P2 Supp Clinic", role="admin")
    admin.post(f"/api/agent/playbooks/{rules[0]['id']}/activate")
    assert _up(c, bundled_files("SU", 1, payer="AETNA", ind="CI", start=3)).json()["proposals"] == []
    assert "suppressed_by_playbook" in [x["action"] for x in c.get("/api/agent/audit").json()["rows"]]
    # a dismissed suggestion stays dismissed
    other = c.get("/api/agent/playbooks").json()["rules"][0]
    assert other["status"] == "active"


def test_two_edits_are_not_yet_a_rule(clinic):
    c, org = clinic("p2-two@example.com", "P2 Two Clinic", letters=False)
    for p in _up(c, bundled_files("TW", 2)).json()["proposals"]:
        c.post(f"/api/agent/proposals/{p['id']}/edit", json={"confirm": True, "edits": p["edits"] + [{"op": "add_modifier", "code": "12002", "mod": "59"}]})
    assert c.get("/api/agent/playbooks").json()["rules"] == []


# ── visit notes: letters argued from the chart ──

def test_attaching_the_chart_redrafts_the_letter_from_it_without_the_model_seeing_who(clinic):
    import agent_eval as ae
    stand_in = ae.TemplateModel()
    c, org = clinic("p2-chart@example.com", "P2 Chart Clinic", model=stand_in)
    r = c.post("/api/agent/demo/reset", json={"confirm": True}).json()
    assert r["proposals"] == 4
    letter = [p for p in c.get("/api/agent/proposals").json()["proposals"] if p["kind"] == "appeal"][0]
    assert letter["claimRef"] == "DEMO1007" and not letter["chartQuotes"]
    chart = c.get("/api/agent/demo/chart").json()["text"]
    assert "TESTPATIENT" in chart
    new = c.post(f"/api/agent/proposals/{letter['id']}/note", json={"text": chart}).json()
    assert new["id"] != letter["id"] and new["noteSource"] == "attached in Agent review"
    assert new["promptVersion"] == "appeal-v2.1-chart" and new["chartQuotes"]
    assert any("POSITIVE" in q or "exudate" in q for q in new["chartQuotes"])
    sent = stand_in.prompts[-1]
    for secret in ("TESTPATIENT", "MARIA", "TST900000001", "TEST-000142", "03/14/1991", "432-555-0142", "123 Test St", "DEMO1007", "11/24/2026"):
        assert secret.lower() not in sent.lower(), secret
    assert "exudate" in sent and "POSITIVE" in sent                       # the clinical facts did go
    assert "TESTPATIENT" in new["letter"]                                 # the header (code) has the patient, for the payer
    old = [p for p in c.get("/api/agent/proposals?status=all").json()["proposals"] if p["id"] == letter["id"]][0]
    assert old["status"] == "superseded"
    assert "note_attached" in [x["action"] for x in c.get("/api/agent/audit").json()["rows"]]
    # the brackets that only the clinic can fill still block approval; filled, it goes through
    assert c.post(f"/api/agent/proposals/{new['id']}/approve", json={"confirm": True}).status_code == 409
    ok = c.post(f"/api/agent/proposals/{new['id']}/edit", json={"confirm": True, "edits": [{"op": "letter", "text": al_fill(new["letter"])}]}).json()
    assert ok["status"] == "sent"


def test_a_quote_that_isnt_in_the_chart_blocks_the_letter(clinic):
    liar = json.dumps({"paragraphs": ["The note shows 99214 was necessary."], "chart_quotes": ["patient had a severe allergic reaction"],
                       "needs_from_biller": [], "citations": []})
    c, org = clinic("p2-liar@example.com", "P2 Liar Clinic", model=FakeModel([GOOD, liar]))
    p = _up(c, appeal_files()).json()["proposals"][0]
    note = "Patient: DOE, PAT\nExam: tonsillar exudate and fever, rapid strep positive.\nAssessment: strep pharyngitis, separately evaluated and managed."
    new = c.post(f"/api/agent/proposals/{p['id']}/note", json={"text": note * 2}).json()
    assert new["blocked"] and any(f["code"] == "quote_not_in_chart" for f in new["flags"])


def test_a_note_file_can_be_uploaded_and_short_notes_are_refused(clinic):
    c, org = clinic("p2-file@example.com", "P2 File Clinic", model=FakeModel([GOOD, GOOD]))
    p = _up(c, appeal_files()).json()["proposals"][0]
    assert c.post(f"/api/agent/proposals/{p['id']}/note", json={"text": "too short"}).status_code == 400
    import agent_loop as al_
    r = c.post(f"/api/agent/proposals/{p['id']}/note", files={"file": ("visit.txt", al_.demo_chart().encode(), "text/plain")})
    assert r.status_code == 200 and r.json()["noteSource"] == "attached in Agent review"


def test_the_note_of_a_claim_built_in_althais_is_found_by_claim_number(clinic):
    import auth
    c, org = clinic("p2-link@example.com", "P2 Link Clinic", model=FakeModel([GOOD]))
    with auth.SessionLocal() as db:
        db.add(auth.OrgClaim(org_key=org, claim_id="AP500", patient_name="DOE, PAT", payer="AETNA", codes="[]",
                             note="Exam: exudate and fever. Rapid strep positive. Assessment: pharyngitis, managed separately."))
        db.commit()
    p = _up(c, appeal_files()).json()["proposals"][0]
    assert p["noteSource"] == "the claim built in Althais" and p["promptVersion"] == "appeal-v2.1-chart"


def test_the_model_can_be_on_for_one_clinic_only(monkeypatch):
    import ai_client
    monkeypatch.setattr(ai_client, "PROVIDER", "vertex")
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    monkeypatch.setenv("AGENT_MODEL_ORGS", "Clinic A|Test Clinic")
    assert agent_model.enabled("Test Clinic") and agent_model.enabled("Clinic A") and not agent_model.enabled("Clinic B")
    assert not agent_model.enabled()
    monkeypatch.setattr(ai_client, "PROVIDER", "groq")
    assert not agent_model.enabled("Test Clinic")


def test_the_live_eval_runs_from_the_admin_console(monkeypatch):
    from fastapi.testclient import TestClient
    import ai_client
    import auth
    import main
    import agent_eval as ae
    main.app.dependency_overrides[auth.require_admin] = lambda: True
    monkeypatch.setattr(auth, "current_admin", lambda request: True)
    c = TestClient(main.app)
    monkeypatch.setattr(ai_client, "PROVIDER", "groq")
    assert c.post("/api/admin/agent/eval", json={"suite": "appeals"}).status_code == 400          # never on a non-BAA model
    monkeypatch.setattr(ai_client, "PROVIDER", "vertex")
    stand_in = ae.TemplateModel()
    monkeypatch.setattr(ai_client, "make_client", lambda timeout=40: stand_in)
    r = c.post("/api/admin/agent/eval", json={"suite": "appeals"}).json()
    assert r["cases"] == 13 and r["passed"] == 13
    assert c.post("/api/admin/agent/eval", json={"suite": "rules"}).json()["casesCorrect"] == 50
    main.app.dependency_overrides.clear()
    monkeypatch.setattr(auth, "current_admin", lambda request: False)
    assert TestClient(main.app).post("/api/admin/agent/eval", json={"suite": "appeals"}).status_code == 403
