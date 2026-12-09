"""Ops Agents sensor (opsintel/sensor_api.py): tokens, bearer auth, idempotent ingest, the PHI guard, decisions polling,
results and the audit trail. Fake data only."""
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


def _bare():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


@pytest.fixture(scope="module")
def org():
    admin = _client("sensor-admin@example.test", "Sensor Synthetic Clinic", "admin")
    biller = _client("sensor-biller@example.test", "Sensor Synthetic Clinic", "biller")
    viewer = _client("sensor-viewer@example.test", "Sensor Synthetic Clinic", "viewer")
    other = _client("sensor-other@example.test", "Another Sensor Clinic", "admin")
    return admin, biller, viewer, other


def _token(admin, name="Test sensor"):
    r = admin.post("/api/ops/sensor/tokens", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["token"], r.json()["sensor"]["id"]


def _h(tok):
    return {"Authorization": "Bearer " + tok}


def _audit(org_key, action):
    import agent_loop as al
    import auth
    with auth.SessionLocal() as db:
        return [r.detail for r in db.scalars(select(al.AgentAudit).where(al.AgentAudit.org_key == org_key, al.AgentAudit.action == action))]


def _org_key(email):
    import auth
    import billing_activation as ba
    with auth.SessionLocal() as db:
        return ba.org_of(db.scalar(select(auth.User).where(auth.User.email == email)))


def test_token_is_shown_once_and_stored_hashed(org):
    admin, biller, viewer, _ = org
    tok, tid = _token(admin)
    assert tok.startswith("alt_sensor_") and len(tok) > 40
    import auth
    from opsintel import models as m
    with auth.SessionLocal() as db:
        row = db.get(m.OpsSensorToken, tid)
        assert row.token_hash != tok and len(row.token_hash) == 64 and tok not in json.dumps(admin.get("/api/ops/sensor").json())
    assert biller.post("/api/ops/sensor/tokens", json={"name": "x"}).status_code == 403
    assert viewer.get("/api/ops/sensor").status_code == 403
    assert any(f"token {tid}" in d for d in _audit(_org_key("sensor-admin@example.test"), "ops_sensor_token_created"))


def test_auth_unknown_malformed_and_revoked(org):
    admin, *_ = org
    c = _bare()
    hb = {"sensor_version": "0.1", "hostname": "test-host", "sent_at": "2026-12-09T10:00:00Z"}
    assert c.post("/api/ingest/heartbeat", json=hb).status_code == 401
    assert c.post("/api/ingest/heartbeat", json=hb, headers=_h("alt_sensor_nope")).status_code == 401
    assert c.post("/api/ingest/heartbeat", json=hb, headers={"Authorization": "Token abc"}).status_code == 401
    tok, tid = _token(admin, "to revoke")
    r = c.post("/api/ingest/heartbeat", json=hb, headers=_h(tok))
    assert r.status_code == 200, r.text
    t = next(x for x in admin.get("/api/ops/sensor").json()["tokens"] if x["id"] == tid)
    assert t["online"] and t["last_seen_at"] and t["hostname"] == "test-host"
    assert admin.post(f"/api/ops/sensor/tokens/{tid}/revoke").status_code == 200
    assert c.post("/api/ingest/heartbeat", json=hb, headers=_h(tok)).status_code == 401
    assert c.get("/api/ingest/actions/decisions", headers=_h(tok)).status_code == 401
    assert any(f"token {tid}" in d for d in _audit(_org_key("sensor-admin@example.test"), "ops_sensor_token_revoked"))


def test_batches_are_idempotent_and_limited(org):
    admin, biller, *_ = org
    tok, _ = _token(admin, "ingest")
    c = _bare()
    ev = {"items": [{"external_id": f"oa-evt-{i}", "type": "failed_payment", "severity": "high", "title": f"Payment failed #{i}",
                     "detail": "card declined", "occurred_at": "2026-12-09T10:00:00Z", "source": "fake_data"} for i in range(3)]}
    r1 = c.post("/api/ingest/events", json=ev, headers=_h(tok)).json()
    r2 = c.post("/api/ingest/events", json=ev, headers=_h(tok)).json()
    assert (r1["created"], r1["updated"]) == (3, 0) and (r2["created"], r2["updated"]) == (0, 3)
    iss = {"items": [{"external_id": "oa-iss-1", "title": "Card payments failing", "severity": "critical", "status": "open",
                      "detail": "3 failures in 10 minutes", "first_seen": "2026-12-09T09:50:00Z", "last_seen": "2026-12-09T10:00:00Z"}]}
    assert c.post("/api/ingest/issues", json=iss, headers=_h(tok)).json()["created"] == 1
    iss["items"][0]["status"] = "resolved"
    assert c.post("/api/ingest/issues", json=iss, headers=_h(tok)).json()["updated"] == 1
    home = biller.get("/api/ops/home").json()["sensor"]
    assert home["online"] is False and {e["external_id"] for e in home["events"]} >= {"oa-evt-0", "oa-evt-1", "oa-evt-2"}
    assert [i["status"] for i in home["issues"] if i["external_id"] == "oa-iss-1"] == ["resolved"] and home["issues"][0]["badge"] == "Ops Agents"
    big = {"items": [{"external_id": f"x{i}", "title": "t"} for i in range(501)]}
    assert c.post("/api/ingest/events", json=big, headers=_h(tok)).status_code == 413
    huge = {"items": [{"external_id": "x", "title": "t", "detail": "a" * (1024 * 1024)}]}
    assert c.post("/api/ingest/events", json=huge, headers=_h(tok)).status_code == 413
    assert c.post("/api/ingest/events", json={"items": [{"title": "no id"}]}, headers=_h(tok)).status_code == 400
    assert not _audit(_org_key("sensor-admin@example.test"), "ops_sensor_events_ingested")      # no entry per batch


def test_phi_is_refused_with_paths_and_nothing_stored(org, capsys):
    admin, biller, *_ = org
    tok, _ = _token(admin, "phi")
    c = _bare()
    body = {"items": [{"external_id": "oa-evt-phi-1", "title": "Callback", "detail": "SSN 123-45-6789"},
                      {"external_id": "oa-evt-phi-2", "title": "ok", "patient_name": "Jane Sample"}]}
    r = c.post("/api/ingest/events", json=body, headers=_h(tok))
    assert r.status_code == 422 and r.json()["fields"] == ["items[0].detail", "items[1].patient_name"]
    out = capsys.readouterr().out
    assert "123-45-6789" not in out and "Jane Sample" not in out and "items[0].detail" in out
    rej = _audit(_org_key("sensor-admin@example.test"), "ops_sensor_phi_rejected")
    assert rej and not any("123-45" in d or "Jane" in d for d in rej)
    import auth
    from opsintel import models as m
    with auth.SessionLocal() as db:
        assert db.scalar(select(m.OpsSensorItem).where(m.OpsSensorItem.external_id.like("oa-evt-phi-%"))) is None
    assert c.post("/api/ingest/heartbeat", json={"hostname": "jane.roe@example.com"}, headers=_h(tok)).status_code == 422


def test_actions_decisions_and_results(org):
    admin, biller, viewer, other = org
    tok, _ = _token(admin, "actions")
    c = _bare()
    acts = {"items": [{"external_id": "oa-act-1", "issue_external_id": "oa-iss-1", "title": "Refund a duplicate charge", "description": "refund invoice 4412",
                       "risk": "HIGH", "status": "pending_approval"},
                      {"external_id": "oa-act-2", "issue_external_id": "oa-iss-1", "title": "Email the customer", "description": "template 3",
                       "risk": "HIGH", "status": "pending_approval"}]}
    assert c.post("/api/ingest/actions", json=acts, headers=_h(tok)).json()["created"] == 2
    ap = biller.get("/api/ops/approvals").json()
    pend = {a["external_id"]: a for a in ap["sensor"]}
    assert set(pend) >= {"oa-act-1", "oa-act-2"} and ap["count"] >= 2
    start = c.get("/api/ingest/actions/decisions", headers=_h(tok)).json()
    since = start[-1]["decided_at"] if start else ""

    assert viewer.post(f"/api/ops/sensor/actions/{pend['oa-act-1']['id']}/approve", json={}).status_code == 403
    assert other.post(f"/api/ops/sensor/actions/{pend['oa-act-1']['id']}/approve", json={}).status_code == 404
    assert biller.post(f"/api/ops/sensor/actions/{pend['oa-act-1']['id']}/approve", json={"note": "SSN 123-45-6789"}).status_code == 422
    r = biller.post(f"/api/ops/sensor/actions/{pend['oa-act-1']['id']}/approve", json={"note": "duplicate confirmed"})
    assert r.status_code == 200 and r.json()["action"]["decided_by"] == "sensor-biller@example.test"
    assert biller.post(f"/api/ops/sensor/actions/{pend['oa-act-1']['id']}/reject", json={}).status_code == 409
    assert biller.post(f"/api/ops/sensor/actions/{pend['oa-act-2']['id']}/reject", json={"note": "not needed"}).status_code == 200

    q = "/api/ingest/actions/decisions" + (f"?since={since}" if since else "")
    d = c.get(q, headers=_h(tok)).json()
    assert [(x["external_id"], x["decision"], x["note"]) for x in d][-2:] == [("oa-act-1", "approved", "duplicate confirmed"), ("oa-act-2", "rejected", "not needed")]
    assert all(x["decided_by"] == "sensor-biller@example.test" for x in d[-2:])
    assert c.get("/api/ingest/actions/decisions?since=" + d[-1]["decided_at"].replace("+", "%2B"), headers=_h(tok)).json() == []
    assert c.get("/api/ingest/actions/decisions?since=yesterday", headers=_h(tok)).status_code == 400

    # re-sending the batch keeps the decision
    c.post("/api/ingest/actions", json=acts, headers=_h(tok))
    assert "oa-act-1" not in {a["external_id"] for a in biller.get("/api/ops/approvals").json()["sensor"]}

    assert c.post("/api/ingest/actions/oa-act-2/result", json={"status": "done"}, headers=_h(tok)).status_code == 409
    assert c.post("/api/ingest/actions/oa-act-1/result", json={"status": "maybe"}, headers=_h(tok)).status_code == 400
    assert c.post("/api/ingest/actions/oa-act-1/result", json={"status": "done", "output": "Refund simulated",
                                                                "finished_at": "2026-12-09T10:05:00Z"}, headers=_h(tok)).status_code == 200
    done = {a["external_id"]: a for a in biller.get("/api/ops/approvals").json()["sensor_decided"]}
    assert done["oa-act-1"]["result_status"] == "done" and done["oa-act-1"]["result_output"] == "Refund simulated"
    key = _org_key("sensor-admin@example.test")
    assert _audit(key, "ops_sensor_action_approved") and _audit(key, "ops_sensor_action_rejected") and _audit(key, "ops_sensor_action_result")
    import auth
    from opsintel import models as m
    with auth.SessionLocal() as db:
        assert sum(r.awaiting for r in db.scalars(select(m.OpsSensorRollup).where(m.OpsSensorRollup.org_key == key))) >= 2


def test_tokens_are_per_org(org):
    admin, _, _, other = org
    tok, _ = _token(other, "other org")
    c = _bare()
    c.post("/api/ingest/events", json={"items": [{"external_id": "oa-evt-0", "title": "Other org event"}]}, headers=_h(tok))
    mine = admin.get("/api/ops/sensor").json()
    assert all(e["title"] != "Other org event" for e in mine["events"])
    assert all(t["name"] != "other org" for t in mine["tokens"])


def test_ingest_is_rolled_up_hourly(org):
    """One ops_sensor_ingest_summary per sensor per finished hour instead of one entry per batch; the chain stays valid."""
    import datetime as dt
    import agent_loop as al
    import auth
    from opsintel import models as m
    admin, *_ = org
    tok, tid = _token(admin, "rollup")
    key = _org_key("sensor-admin@example.test")
    c = _bare()
    before = len(_audit(key, "ops_sensor_ingest_summary"))
    for n in range(3):
        c.post("/api/ingest/events", json={"items": [{"external_id": f"roll-e{n}-{i}", "title": "Queue is long"} for i in range(2)]}, headers=_h(tok))
    c.post("/api/ingest/issues", json={"items": [{"external_id": "roll-i1", "title": "Queue keeps growing", "severity": "low"}]}, headers=_h(tok))
    c.post("/api/ingest/actions", json={"items": [{"external_id": "roll-a1", "title": "Add a front desk shift", "status": "pending_approval"}]}, headers=_h(tok))
    assert c.post("/api/ingest/events", json={"items": [{"external_id": "roll-x", "detail": "SSN 123-45-6789"}]}, headers=_h(tok)).status_code == 422
    assert c.post("/api/ingest/events", json={"items": [{"title": "no id"}]}, headers=_h(tok)).status_code == 400
    with auth.SessionLocal() as db:
        r = db.scalar(select(m.OpsSensorRollup).where(m.OpsSensorRollup.token_id == tid))
        assert (r.batches, r.events, r.issues, r.actions, r.awaiting, r.rejected) == (5, 6, 1, 1, 1, 2) and r.written_at is None
    assert len(_audit(key, "ops_sensor_ingest_summary")) == before            # the hour isn't over: nothing written yet
    assert _audit(key, "ops_sensor_phi_rejected")                              # PHI rejections stay individual

    with auth.SessionLocal() as db:                                            # pretend the hour has passed
        r = db.scalar(select(m.OpsSensorRollup).where(m.OpsSensorRollup.token_id == tid))
        r.hour -= dt.timedelta(hours=1)
        db.commit()
    assert c.post("/api/ingest/heartbeat", json={"hostname": "test-host"}, headers=_h(tok)).status_code == 200
    c.post("/api/ingest/heartbeat", json={"hostname": "test-host"}, headers=_h(tok))
    admin.get("/api/ops/governance")
    new = _audit(key, "ops_sensor_ingest_summary")[before:]
    assert len(new) == 1 and "5 batches · 6 events, 1 issues, 1 actions (1 awaiting approval) · 2 rejected" in new[0]
    gov = [x for x in admin.get("/api/ops/governance").json()["audit"] if x["action"] == "ops_sensor_ingest_summary"]
    assert gov and gov[0]["actor"] == "sensor:rollup"
    with auth.SessionLocal() as db:
        assert al.verify_audit(db, key)["ok"]


def test_live_feed_mirrors_every_type_newest_first(org):
    admin, biller, viewer, other = org
    tok, _ = _token(admin, "feed")
    c = _bare()
    kinds = ["lead", "email", "booking", "failed_payment", "app_error", "screen_activity", "activity", "possible_issue"]
    items = [{"external_id": f"oa-evt-9{i:03d}", "type": t, "source": "fake_data", "title": f"Feed {t}",
              "occurred_at": f"2026-12-09T11:{i:02d}:00Z"} for i, t in enumerate(kinds)]
    assert c.post("/api/ingest/events", json={"items": items}, headers=_h(tok)).status_code == 200
    f = biller.get("/api/ops/sensor/feed?limit=200").json()["events"]
    mine = [x for x in f if x["title"].startswith("Feed ")]
    assert [x["type"] for x in mine] == list(reversed(kinds))                    # every type, newest first
    only = biller.get("/api/ops/sensor/feed?type=possible_issue").json()["events"]
    assert only and all(x["type"] == "possible_issue" for x in only)
    assert viewer.get("/api/ops/sensor/feed").status_code == 403
    assert not [x for x in other.get("/api/ops/sensor/feed").json()["events"] if x["title"].startswith("Feed ")]
