"""The healthcare workflow end to end over HTTP (synthetic data): connect -> map -> discover -> estimate -> recommend
an agent -> a person decides. Plus roles, organization isolation, the signed webhook and the v4 page."""
import hashlib
import hmac
import json

import pytest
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
    assert g["entities"]["encounter"] == 150 and g["entities"]["claim"] == 150
    assert {"src": "encounter", "rtype": "billed_as", "dst": "claim", "count": 150} in g["relations"]
    assert g["events"]["remit_line"] > 150

    s = biller.post("/api/ops/discover").json()
    assert s["industries"] == {"healthcare": 4} and not s["errors"]

    fs = biller.get("/api/ops/findings").json()["findings"]
    rules = [f["rule"] for f in fs]
    assert set(rules) == {"missing_billable_service", "recurring_preventable_denial", "provider_denial_outlier"}
    assert [f["score"] for f in fs] == sorted((f["score"] for f in fs), reverse=True)
    miss = next(f for f in fs if f["rule"] == "missing_billable_service")
    body = miss["finding"]
    assert body["evidence"] and body["impact"]["method"] and body["impact"]["assumptions"] and miss["agent_template"] == "documented_services_check"

    ag = {a["key"]: a for a in biller.get("/api/ops/agents").json()["agents"]}
    assert ag["claim_precheck"]["state"] == "proposed" and ag["claim_precheck"]["existing_module"].startswith("precheck.py")
    assert all(a["requires_approval"] for a in ag.values())

    assert biller.post(f"/api/ops/findings/{miss['id']}/accept").json()["finding"]["state"] == "accepted"
    ov = biller.get("/api/ops/overview").json()
    assert ov["findings"]["open"] == 4 and ov["impact"]["estimated"] > 0
    assert ov["impact"]["verified_savings"] == 0 and ov["agents"]["active"] == 0      # nothing is claimed as saved


def test_aerospace_adds_without_core_changes(clinic):
    admin, biller, *_ = clinic
    assert admin.post("/api/ops/demo/aerospace").status_code == 200
    s = biller.post("/api/ops/discover").json()
    assert s["industries"] == {"aerospace": 3, "healthcare": 4}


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
    assert viewer.get("/ops").status_code == 403
    v4 = biller.get("/v4/intelligence", follow_redirects=False)
    assert v4.status_code == 200 and '"intelligence"' in v4.text            # in this person's allowed pages
    assert viewer.get("/v4/intelligence", follow_redirects=False).status_code == 302   # viewers are sent elsewhere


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
    assert "didn't recognise" in unknown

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
