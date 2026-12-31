"""The healthcare workflow end to end over HTTP (synthetic data): connect -> map -> discover -> estimate -> recommend
an agent -> a person decides. Plus roles, organization isolation, the signed webhook and the v4 page."""
import hashlib
import hmac
import json

import pytest

from opsintel import synthetic
from sqlalchemy import select


def _client(email, org, role):
    from fastapi.testclient import TestClient
    import auth
    import main
    with auth.SessionLocal() as s:
        if not s.scalar(select(auth.User).where(auth.User.email == email)):
            s.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test", organization=org,
                            role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            s.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


@pytest.fixture(scope="module")
def clinic():
    admin = _client("ops-admin@example.test", "Ops Synthetic Clinic", "admin")
    biller = _client("ops-biller@example.test", "Ops Synthetic Clinic", "biller")
    viewer = _client("ops-viewer@example.test", "Ops Synthetic Clinic", "viewer")
    other = _client("ops-other@example.test", "Some Other Clinic", "admin")
    return admin, biller, viewer, other


def test_healthcare_workflow_end_to_end(clinic):
    admin, biller, *_ = clinic
    r = admin.post("/api/ops/demo/healthcare")
    assert r.status_code == 200, r.text
    assert r.json()["connector"]["synthetic"] and r.json()["connector"]["access"] == "read" and r.json()["run"]["created"] > 0

    g = biller.get("/api/ops/graph").json()["industries"]["healthcare"]
    n = 150 + synthetic.HISTORY["healthcare"]                       # the demo carries months of history for the model engine
    assert g["entities"]["encounter"] == n and g["entities"]["claim"] == n
    assert {"src": "encounter", "rtype": "billed_as", "dst": "claim", "count": n} in g["relations"]
    assert g["events"]["remit_line"] > n

    s = biller.post("/api/ops/discover").json()
    assert s["industries"] == {"healthcare": 6} and not s["errors"]

    fs = biller.get("/api/ops/findings").json()["findings"]
    rules = [f["rule"] for f in fs]
    assert set(rules) == {"missing_billable_service", "recurring_preventable_denial", "provider_denial_outlier", "eligibility_denials"}
    assert [f["score"] for f in fs] == sorted((f["score"] for f in fs), reverse=True)
    miss = next(f for f in fs if f["rule"] == "missing_billable_service")
    body = miss["finding"]
    assert body["evidence"] and body["impact"]["method"] and body["impact"]["assumptions"] and miss["agent_template"] == "documented_services_check"

    ag = {a["key"]: a for a in biller.get("/api/ops/agents").json()["agents"]}
    assert ag["claim_precheck"]["state"] == "proposed" and ag["claim_precheck"]["existing_module"].startswith("precheck.py")
    assert all(a["requires_approval"] for a in ag.values())

    assert biller.post(f"/api/ops/findings/{miss['id']}/accept").json()["finding"]["state"] == "accepted"
    ov = biller.get("/api/ops/overview").json()
    assert ov["findings"]["open"] == 6 and ov["impact"]["estimated"] > 0
    assert ov["impact"]["verified_savings"] == 0 and ov["agents"]["active"] == 0      # nothing is claimed as saved


def test_aerospace_adds_without_core_changes(clinic):
    admin, biller, *_ = clinic
    assert admin.post("/api/ops/demo/aerospace").status_code == 200
    s = biller.post("/api/ops/discover").json()
    assert s["industries"] == {"aerospace": 4, "healthcare": 6}


def test_roles(clinic):
    admin, biller, viewer, _ = clinic
    assert viewer.get("/api/ops/findings").status_code == 403
    assert biller.post("/api/ops/demo/healthcare").status_code == 403
    assert biller.post("/api/ops/connectors", json={"kind": "csv", "industry": "healthcare", "config": {"tables": {}}}).status_code == 403
    cid = biller.get("/api/ops/connectors").json()["connectors"][0]["id"]
    assert biller.post(f"/api/ops/connectors/{cid}/sync").status_code == 403
    assert admin.post("/api/ops/connectors", json={"kind": "csv", "industry": "healthcare",
                                                   "config": {"access": "write", "tables": {}}}).status_code == 403
    assert admin.post("/api/ops/connectors", json={"kind": "database", "industry": "healthcare",
                                                   "config": {"url": "postgres://x"}}).status_code == 400


def test_organizations_are_isolated(clinic):
    admin, biller, _, other = clinic
    assert other.get("/api/ops/findings").json()["findings"] == []
    assert other.get("/api/ops/connectors").json()["connectors"] == []
    assert other.get("/api/ops/graph").json()["industries"] == {}
    cid = admin.get("/api/ops/connectors").json()["connectors"][0]["id"]
    fid = biller.get("/api/ops/findings").json()["findings"][0]["id"]
    assert other.post(f"/api/ops/connectors/{cid}/sync").status_code == 404
    assert other.post(f"/api/ops/findings/{fid}/dismiss").status_code == 404
    assert other.post("/api/ops/discover").json()["new"] == 0


def test_signed_webhook(clinic):
    admin, biller, *_ = clinic
    r = admin.post("/api/ops/connectors", json={"kind": "webhook", "industry": "aerospace", "name": "QMS hook"}).json()
    url, secret = r["webhook"]["url"], r["webhook"]["secret"]
    body = json.dumps({"records": [{"_table": "nonconformances", "ncr_id": "NCR-HOOK-1", "part_number": "P-1", "supplier": "S (SYNTHETIC)",
                                    "defect_code": "DIM", "cost": "10"}]}).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    from fastapi.testclient import TestClient
    import main
    anon = TestClient(main.app)
    assert anon.post(url, content=body, headers={"X-Althais-Signature": "sha256=bad"}).status_code == 401
    ok = anon.post(url, content=body, headers={"X-Althais-Signature": sig})
    assert ok.status_code == 200 and ok.json()["run"]["created"] >= 1
    wrong_org = url.split("?")[0] + "?org=org_some_other_clinic"
    assert anon.post(wrong_org, content=body, headers={"X-Althais-Signature": sig}).status_code == 401
    assert "secret" not in json.dumps(admin.get("/api/ops/connectors").json())


def test_page_in_the_app(clinic):
    _, biller, viewer, _ = clinic
    r = biller.get("/ops")
    assert r.status_code == 200 and "Intelligence" in r.text and "/static/ops/workforce.js" in r.text and "Run discovery" not in r.text   # discovery runs continuously
    for page in ("Home", "Discovery Agent", "AI Employees", "Approvals", "Organization", "Advanced Engineering", "Engineering", "Models",
                 "Permissions and safety", "Ask Althais", "Operations", "Connections", "Library"):
        assert page in r.text
    assert "/static/ops/team.js" in r.text and biller.get("/static/ops/team.js").status_code == 200
    assert "/static/ops/platform.js" in r.text and biller.get("/static/ops/platform.js").status_code == 200
    assert viewer.get("/ops").status_code == 200 and viewer.get("/api/ops/home").status_code == 403      # staff get their own Home (tests/test_home_and_monitor.py)
    v4 = biller.get("/v4/intelligence", follow_redirects=False)
    assert v4.status_code == 200 and '"intelligence"' in v4.text            # in this person's allowed pages
    assert viewer.get("/v4/intelligence", follow_redirects=False).status_code == 302   # viewers don't get the graph


def _ndjson(r):
    return [json.loads(x) for x in r.text.splitlines() if x.strip()]


def test_chat_agents_speak_from_the_records(clinic):
    admin, biller, viewer, other = clinic
    t = biller.get("/api/ops/chat").json()
    keys = {x["key"]: x for x in t["threads"]}
    assert t["pinned"][0] == "discovery" and "claim_precheck" in keys and keys["claim_precheck"]["state"] == "proposed"
    assert keys["claim_precheck"]["unread"] >= 1                                   # it spoke first, about its finding

    h = biller.get("/api/ops/chat/claim_precheck").json()
    first = [x for x in h["messages"] if x["kind"] == "finding"]
    assert first and all(x["role"] == "agent" and x["refs"] for x in first)
    assert "Observe mode" in first[0]["text"]                                     # the default: investigate, change nothing
    assert biller.get("/api/ops/chat").json()["threads"][[x["key"] for x in biller.get("/api/ops/chat").json()["threads"]].index("claim_precheck")]["unread"] == 0
    again = biller.get("/api/ops/chat/claim_precheck").json()
    assert len(again["messages"]) == len(h["messages"])                            # unprompted messages are posted once

    fid = first[0]["finding"]
    lines = _ndjson(biller.post("/api/ops/chat/claim_precheck", json={"text": f"What evidence supports #{fid}?"}))
    assert lines[0]["type"] == "question" and lines[-1]["type"] == "done"
    text = "".join(x["text"] for x in lines if x["type"] == "delta")
    assert text == lines[-1]["message"]["text"] and f"#{fid}" in text and "Verified" in text

    money = _ndjson(biller.post("/api/ops/chat/claim_precheck", json={"text": "How much money could this save?"}))[-1]["message"]["text"]
    assert "Verified savings so far: **$0**" in money
    acts = _ndjson(biller.post("/api/ops/chat/claim_precheck", json={"text": "What actions have you taken?"}))[-1]["message"]["text"]
    assert "haven't changed anything" in acts
    unknown = _ndjson(biller.post("/api/ops/chat/claim_precheck", json={"text": "What's the weather?"}))[-1]["message"]["text"]
    assert "only with a language model" in unknown and "What problems" in unknown   # model off: says so, never guesses
    assert lines[-1]["message"]["source"] == "records"

    # a question and its answer are the asker's; another org sees nothing; viewers can't use chat
    assert not any(x["role"] == "user" for x in admin.get("/api/ops/chat/claim_precheck").json()["messages"])
    assert other.get("/api/ops/chat/claim_precheck").status_code == 404 or not other.get("/api/ops/chat/claim_precheck").json()["messages"]
    assert viewer.get("/api/ops/chat").status_code == 403
    assert biller.get("/api/ops/chat/not_an_agent").status_code == 404
    assert biller.post("/api/ops/chat/claim_precheck", json={"text": "  "}).status_code == 400


def test_chat_posts_decisions(clinic):
    _, biller, *_ = clinic
    h = biller.get("/api/ops/chat/claim_precheck").json()
    fid = next(x["finding"] for x in h["messages"] if x["kind"] == "finding")
    biller.post(f"/api/ops/findings/{fid}/dismiss")
    msgs = biller.get("/api/ops/chat/claim_precheck").json()["messages"]
    assert any(x["kind"] == "decision" and "dismissed" in x["text"] for x in msgs)
    n = len(msgs)
    assert len(biller.get("/api/ops/chat/claim_precheck").json()["messages"]) == n
    biller.post(f"/api/ops/findings/{fid}/reopen")


class _FakeModel:
    """Stands in for the Vertex client: records every prompt and answers with whatever JSON it's given."""
    model_name = "fake-vertex"

    def __init__(self, reply=None, fail=None):
        self.prompts, self.reply, self.fail = [], reply, fail
        self.chat = self
        self.completions = self

    def create(self, model, messages, **kw):
        self.prompts.append(messages[-1]["content"])
        if self.fail:
            raise self.fail
        from types import SimpleNamespace as NS
        return NS(choices=[NS(message=NS(content=json.dumps(self.reply)))])


def test_chat_answers_anything_through_the_gateway(clinic, monkeypatch):
    import re
    from opsintel import chat
    admin, biller, viewer, other = clinic
    fid = next(x["finding"] for x in biller.get("/api/ops/chat/claim_precheck").json()["messages"] if x["finding"])
    fake = _FakeModel({"answer": f"Prior authorization is a payer's approval before a service. Problem #{fid} is in your records.",
                       "findings_used": [fid, 999999], "about_records": False})
    monkeypatch.setattr(chat, "MODEL_CLIENT", fake)
    q = "Explain prior authorization to me. My patient Dr. Alan Smith, MRN AB1234567, came in on 2026-03-04."
    done = _ndjson(biller.post("/api/ops/chat/claim_precheck", json={"text": q}))[-1]["message"]
    assert done["source"] == "model" and done["model"] == "fake-vertex" and done["general"] is True
    assert "Prior authorization" in done["text"]
    assert [r["finding"] for r in done["refs"] if "finding" in r] == [fid]             # ids the model made up are dropped
    sent = fake.prompts[-1]
    assert "Smith" not in sent and "AB1234567" not in sent and not re.search(r"20\d\d-\d\d-\d\d", sent)
    assert f"#{fid}" in sent and "Verified savings: $0" in sent and "Autonomy mode" in sent   # the facts it may use
    assert "Explain prior authorization" in sent

    # the conversation so far goes along, so follow-ups work
    fake.reply = {"answer": "As I said above.", "findings_used": [], "about_records": True}
    done = _ndjson(biller.post("/api/ops/chat/claim_precheck", json={"text": "Can you say that more simply?"}))[-1]["message"]
    assert "payer's approval" in fake.prompts[-1] and done["general"] is False

    # a failing model falls back to the records, and the asker still gets an answer
    monkeypatch.setattr(chat, "MODEL_CLIENT", _FakeModel(fail=TimeoutError("slow")))
    done = _ndjson(biller.post("/api/ops/chat/claim_precheck", json={"text": "What problems have you discovered?"}))[-1]["message"]
    assert done["source"] == "records" and f"#{fid}" in done["text"]

    # Discovery can be asked anything too
    monkeypatch.setattr(chat, "MODEL_CLIENT", _FakeModel({"answer": "Six agents.", "findings_used": [], "about_records": True}))
    done = _ndjson(biller.post("/api/ops/chat/discovery", json={"text": "How many agents are there and what's the biggest risk?"}))[-1]["message"]
    assert done["source"] == "model" and done["text"] == "Six agents."


def test_chat_model_is_on_by_default_but_never_sends_real_data_off_baa(monkeypatch):
    import auth
    import ai_client
    from opsintel import chat
    from opsintel import models as m
    monkeypatch.delenv("OPS_CHAT_MODEL", raising=False)
    monkeypatch.setattr(chat, "MODEL_CLIENT", None)
    with auth.SessionLocal() as db:
        org = db.scalar(select(m.OpsConnector.org_key).where(m.OpsConnector.synthetic == 0))
        assert not chat.synthetic_only(db, org)                                    # this org also has a real connector
        monkeypatch.setattr(ai_client, "PROVIDER", "groq")
        assert not chat.model_on(db, org)                                          # so no Groq for it
        monkeypatch.setattr(chat, "synthetic_only", lambda db, org: True)
        assert chat.model_on(db, org)                                              # demo data only: Groq is fine
        client, why = chat.model_route(db, org)
        assert why == "groq-synthetic" and client.model_name == chat.GROQ_CHAT_MODEL
        monkeypatch.setattr(chat, "synthetic_only", lambda db, org: False)        # real data, no BAA: off
        assert not chat.model_on(db, org) and chat.model_route(db, org)[0] is None
        monkeypatch.setattr(ai_client, "PROVIDER", "vertex")
        assert chat.model_on(db, org)                                              # BAA-covered: on for any org
        monkeypatch.setenv("OPS_CHAT_MODEL", "off")
        assert not chat.model_on(db, org) and chat.model_route(db, org)[0] is None


def test_platform_pages_over_http(clinic):
    import base64
    import io
    import openpyxl
    admin, biller, viewer, other = clinic
    ws = {w["key"]: w for w in biller.get("/api/ops/workspaces").json()["workspaces"]}
    assert ws["healthcare"]["connected"] and ws["aerospace"]["connected"]

    cc = biller.get("/api/ops/command?ws=healthcare").json()
    assert cc["industries"] == ["healthcare"] and cc["synthetic"] and cc["impact"]["verified_savings"] == 0
    cols = {c["key"]: c for c in cc["map"]["columns"]}
    assert cols["system"]["nodes"] and cols["process"]["nodes"] and all(n["industry"] == "healthcare" for n in cols["discovery"]["nodes"])

    d = biller.get("/api/ops/discovery?ws=aerospace").json()
    assert d["cases"] and all(c["finding"]["industry"] == "aerospace" for c in d["cases"])
    pr = [c["rank"]["priority"] for c in d["cases"]]
    assert pr == sorted(pr, reverse=True)                                   # ranked by expected value x feasibility x risk
    inv = biller.get(f"/api/ops/investigation/{d['cases'][0]['id']}").json()
    assert inv["hypotheses"] and "trend" in inv and inv["evidence"]

    eng = biller.get("/api/ops/engineering?ws=healthcare").json()
    sol = [s for s in eng["sessions"] if s["type"] == "solution"]
    if sol:
        es = biller.get(f"/api/ops/engineering/{sol[0]['id']}").json()
        assert es["implementation"] and "def " in es["implementation"][0]["code"]     # the actual rule code, not a description
        assert [a["option"] for a in es["architecture"]["alternatives"]] == ["Deterministic rules", "Specialized model", "Language model"]

    # model engineering: admins train, the run is recorded, every candidate is an executable artifact
    assert biller.post("/api/ops/models/train", json={"industry": "healthcare", "task": "claim_line_denial"}).status_code == 403
    tr = admin.post("/api/ops/models/train", json={"industry": "healthcare", "task": "claim_line_denial"}).json()
    assert tr["run"]["status"] == "done" and tr["trained"]
    mid = tr["model"]["id"]
    md = biller.get(f"/api/ops/models/{mid}").json()
    assert md["run"]["id"] == tr["run"]["id"] and md["drift"]["available"] and md["versions"]
    p = biller.post(f"/api/ops/models/{mid}/predict", json={"features": {"payer": "UNITED", "code": "99214", "is_em": 1}}).json()
    assert 0 <= p["probability"] <= 1
    assert other.get(f"/api/ops/models/{mid}").status_code == 404                  # another organization can't see it
    reg = biller.get("/api/ops/models?ws=aerospace").json()
    assert {t["task"] for t in reg["tasks"]} == {"wo_defect", "station_cycle_time"} and all(x["industry"] == "aerospace" for x in reg["models"])
    assert biller.get(f"/api/ops/runs/{tr['run']['id']}").json()["models"]

    wf = biller.get("/api/ops/workflows?ws=healthcare").json()["workflows"][0]
    assert [s["key"] for s in wf["steps"]][:2] == ["visit", "claim"] and any(s["bottleneck"] for s in wf["steps"])

    im = biller.get("/api/ops/attribution").json()
    assert im["summary"]["verified_savings"] == 0 and im["summary"]["labor_hours_saved"] is None

    ig = biller.get("/api/ops/integrations").json()
    status = {c["key"]: c["status"] for c in ig["catalog"]}
    assert status["csv"] == status["postgres"] == status["excel"] == "available" and status["mysql"] == status["fhir"] == "planned"
    assert all(c["schema"] for c in ig["connectors"] if c["kind"] == "csv")

    wb = openpyxl.Workbook()
    sh = wb.active
    sh.title = "Work Orders"
    sh.append(["wo_id", "part_number", "station", "opened_at", "closed_at", "updated_at"])
    sh.append(["WO-1", "P-1", "MACH-1", "2026-01-01T07:00:00", "2026-01-01T09:00:00", "2026-01-01T09:00:00"])
    buf = io.BytesIO()
    wb.save(buf)
    r = admin.post("/api/ops/connectors", json={"kind": "excel", "industry": "aerospace", "name": "Shop export",
                                               "config": {"workbook_b64": base64.b64encode(buf.getvalue()).decode()}})
    assert r.status_code == 200 and r.json()["connector"]["kind"] == "csv"
    assert admin.post("/api/ops/connectors", json={"kind": "excel", "industry": "aerospace", "config": {"workbook_b64": "bm90IGEgZmlsZQ=="}}).status_code == 400

    # governance: a workspace can run in its own mode; agents and non-admins can't change it
    assert biller.put("/api/ops/policy", json={"workspace": "aerospace", "mode": "observe"}).status_code == 403
    g = admin.put("/api/ops/policy", json={"workspace": "aerospace", "mode": "observe"}).json()
    assert g["workspaces"]["aerospace"]["effective_mode"] == "observe"
    gv = biller.get("/api/ops/governance?ws=aerospace").json()
    assert gv["policy"]["effective"]["mode"] == "observe" and all(a["industry"] == "aerospace" for a in gv["policy"]["actions"])
    assert any(x["action"] == "ops_policy" for x in gv["audit"])
    admin.put("/api/ops/policy", json={"workspace": "aerospace", "mode": "inherit"})
    assert viewer.get("/api/ops/command").status_code == 403


def test_autonomous_lifecycle_over_http(clinic):
    from opsintel import jobs
    admin, biller, viewer, other = clinic
    assert biller.put("/api/ops/policy", json={"mode": "supervised"}).status_code == 403          # admins only
    p = admin.put("/api/ops/policy", json={"mode": "supervised"}).json()
    assert p["mode"] == "supervised" and any(a["key"] == "add_documented_line" and a["ceiling"] == "supervised" for a in p["actions"])
    jobs.run_until_idle(200)
    feed = biller.get("/api/ops/feed").json()
    assert feed["engine"]["mode"] == "supervised" and feed["cases"]
    assert {c["stage"] for c in feed["cases"]} <= set(feed["labels"])
    waiting = [a for c in feed["cases"] for a in c["awaiting"]]
    assert waiting, "claim changes wait for approval in supervised mode"
    d = biller.get(f"/api/ops/cases/{feed['cases'][0]['id']}").json()
    assert d["events"] and d["evidence"]
    wf = biller.get("/api/ops/workforce").json()["agents"]
    assert wf and all(a["stats"]["verified_savings"] == 0 for a in wf)                     # nothing claimed as saved
    aid = wf[0]["id"]
    assert biller.post(f"/api/ops/workforce/{aid}/pause").json()["agent"]["status"] == "paused"
    assert biller.post(f"/api/ops/workforce/{aid}/resume").json()["agent"]["status"] == "active"
    act = waiting[0]["id"]
    assert biller.post(f"/api/ops/actions/{act}/rollback").status_code == 403               # rollback is admin-only
    assert biller.post(f"/api/ops/actions/{act}/approve").json()["action"]["status"] == "approved"
    jobs.run_until_idle(200)
    assert other.get(f"/api/ops/cases/{feed['cases'][0]['id']}").status_code == 404        # another org sees nothing
    assert viewer.get("/api/ops/feed").status_code == 403
    assert biller.get("/api/ops/models").json()["gate"]["margin"] > 0
