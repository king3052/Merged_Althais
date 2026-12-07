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
    assert r.status_code == 200 and "Intelligence" in r.text and "Run discovery" in r.text
    assert viewer.get("/ops").status_code == 403
    v4 = biller.get("/v4/intelligence", follow_redirects=False)
    assert v4.status_code == 200 and '"intelligence"' in v4.text            # in this person's allowed pages
    assert viewer.get("/v4/intelligence", follow_redirects=False).status_code == 302   # viewers are sent elsewhere
