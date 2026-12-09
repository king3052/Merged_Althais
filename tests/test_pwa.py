"""Installable app (opsintel/pwa.py): manifest, service worker, offline page, push subscriptions, org isolation, the
triggers, and that notification payloads never carry clinic or patient details. Fake data only; no real push is sent."""
import datetime as dt
import json
import re

import pytest
from sqlalchemy import select

from opsintel import pwa

SUB = {"keys": {"p256dh": "BOrlq0eXYH2yRrEt5qzF-fakekey-p256dh-0123456789abcdefABCDEF", "auth": "fake-auth-secret-0123"}}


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
def people():
    return {"admin": _client("pwa-admin@example.test", "PWA Synthetic Clinic", "admin"),
            "biller": _client("pwa-biller@example.test", "PWA Synthetic Clinic", "biller"),
            "viewer": _client("pwa-viewer@example.test", "PWA Synthetic Clinic", "viewer"),
            "other": _client("pwa-other@example.test", "Another PWA Clinic", "admin")}


@pytest.fixture
def sent(monkeypatch):
    """VAPID keys set (fake), sends captured instead of going to a push service, and done inline."""
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "BFakePublicKeyForTests0123456789")
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "fake-private-key-for-tests")
    monkeypatch.setenv("VAPID_SUBJECT", "mailto:ops@example.test")
    monkeypatch.setattr(pwa, "SYNC", True)
    out = []
    monkeypatch.setattr(pwa, "SEND", lambda sub, data, k: out.append((sub.org_key, sub.endpoint, data)) or 201)
    return out


def _sub(client, ep):
    return client.post("/api/ops/push/subscribe", json={"endpoint": ep, **SUB})


# ── the app shell ─────────────────────────────────────────────────────────────────────────────────────────────

def test_manifest_service_worker_and_offline_page(people):
    c = people["admin"]
    mf = c.get("/manifest.webmanifest")
    assert mf.headers["content-type"].startswith("application/manifest+json")
    m = mf.json()
    assert (m["name"], m["short_name"], m["start_url"], m["display"]) == ("Althais", "Althais", "/ops", "standalone")
    sizes = {(i["sizes"], i["purpose"]) for i in m["icons"]}
    assert {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= sizes
    for i in m["icons"]:
        assert c.get(i["src"]).status_code == 200
    sw = c.get("/sw.js")
    assert sw.status_code == 200 and sw.headers["service-worker-allowed"] == "/"
    body = sw.text
    assert "u.pathname.startsWith('/api/')) return;" in body                 # API never touched
    assert "caches.match('/offline')" in body and "wipe()" in body
    assert '"/ops"' not in json.dumps(pwa.SHELL)                              # the /ops page (user and org) is never precached
    assert all(not p.startswith("/api") for p in pwa.SHELL)
    off = c.get("/offline").text
    assert "You’re offline — reconnect to see live operations." in off


def test_ops_page_is_installable_and_signs_out_when_idle(people):
    page = people["admin"].get("/ops").text
    for tag in ('rel=manifest href="/manifest.webmanifest"', "apple-mobile-web-app-capable", "apple-mobile-web-app-status-bar-style",
                "apple-touch-icon", "/static/ops/pwa.js"):
        assert tag in page
    assert "/static/js/session-guard.js" in page                               # idle sign-out now covers /ops too


# ── subscriptions ─────────────────────────────────────────────────────────────────────────────────────────────

def test_push_is_off_without_vapid_keys(people, monkeypatch):
    monkeypatch.delenv("VAPID_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("VAPID_PRIVATE_KEY", raising=False)
    assert people["admin"].get("/api/ops/push/config").json()["enabled"] is False
    assert _sub(people["admin"], "https://push.example.test/off").status_code == 503


def test_subscribe_validate_and_unsubscribe(people, sent):
    admin, biller, viewer, other = people["admin"], people["biller"], people["viewer"], people["other"]
    cfg = admin.get("/api/ops/push/config").json()
    assert cfg["enabled"] and cfg["public_key"] == "BFakePublicKeyForTests0123456789"
    assert viewer.get("/api/ops/push/config").status_code == 403
    assert _sub(admin, "http://insecure.example.test/x").status_code == 400
    assert admin.post("/api/ops/push/subscribe", json={"endpoint": "https://push.example.test/a", "keys": {"p256dh": "x", "auth": "y"}}).status_code == 400
    assert _sub(admin, "https://push.example.test/admin-1").status_code == 200
    assert _sub(admin, "https://push.example.test/admin-1").status_code == 200   # same device again: still one row
    assert _sub(biller, "https://push.example.test/biller-1").status_code == 200
    assert admin.get("/api/ops/push/config").json()["devices"] == 1
    # someone else can't remove my device
    other.post("/api/ops/push/unsubscribe", json={"endpoint": "https://push.example.test/admin-1"})
    biller.post("/api/ops/push/unsubscribe", json={"endpoint": "https://push.example.test/admin-1"})
    assert admin.get("/api/ops/push/config").json()["devices"] == 1
    assert admin.post("/api/ops/push/test").json()["sent"] == 1                # only to my own device
    assert sent[-1][1] == "https://push.example.test/admin-1" and sent[-1][2]["body"] == "Notifications are on"
    admin.post("/api/ops/push/unsubscribe", json={"endpoint": "https://push.example.test/admin-1"})
    assert admin.get("/api/ops/push/config").json()["devices"] == 0


def test_org_isolation(people, sent):
    _sub(people["biller"], "https://push.example.test/iso-mine")
    _sub(people["other"], "https://push.example.test/iso-theirs")
    org = _org("pwa-biller@example.test")
    sent.clear()
    pwa.deliver(org, pwa.payload("approval", "s1"))
    eps = {x[1] for x in sent}
    assert "https://push.example.test/iso-mine" in eps and "https://push.example.test/iso-theirs" not in eps
    assert {x[0] for x in sent} == {org}
    # a browser signed in to a different org now belongs to that org
    _sub(people["other"], "https://push.example.test/iso-mine")
    sent.clear()
    pwa.deliver(org, pwa.payload("approval", "s1"))
    assert "https://push.example.test/iso-mine" not in {x[1] for x in sent}


def test_dead_subscriptions_are_removed(people, sent, monkeypatch):
    _sub(people["admin"], "https://push.example.test/gone")
    monkeypatch.setattr(pwa, "SEND", lambda sub, data, k: 410)
    pwa.deliver(_org("pwa-admin@example.test"), pwa.payload("test"))
    import auth
    from opsintel import models as m
    with auth.SessionLocal() as db:
        assert db.scalar(select(m.OpsPushSubscription).where(m.OpsPushSubscription.endpoint == "https://push.example.test/gone")) is None


# ── triggers and payloads ─────────────────────────────────────────────────────────────────────────────────────

def _org(email):
    import auth
    import billing_activation as ba
    with auth.SessionLocal() as db:
        return ba.org_of(db.scalar(select(auth.User).where(auth.User.email == email)))


PHI_LIKE = ["Jane Sample", "123-45-6789", "MRN 0012345", "Refund invoice INV-PWA-1", "PWA Synthetic Clinic", "jane@example.com"]


def test_new_high_and_medium_actions_push_without_details(people, sent):
    admin = people["admin"]
    _sub(people["biller"], "https://push.example.test/trigger")
    tok = admin.post("/api/ops/sensor/tokens", json={"name": "pwa"}).json()["token"]
    from fastapi.testclient import TestClient
    import main
    c = TestClient(main.app)
    sent.clear()
    items = [{"external_id": "pwa-a1", "title": "Refund invoice INV-PWA-1", "description": "for the duplicate charge", "risk": "HIGH", "status": "pending_approval"},
             {"external_id": "pwa-a2", "title": "Email the customer", "risk": "medium", "status": "pending_approval"},
             {"external_id": "pwa-a3", "title": "Add a note", "risk": "LOW", "status": "pending_approval"},
             {"external_id": "pwa-a4", "title": "Already done", "risk": "HIGH", "status": "executed"}]
    assert c.post("/api/ingest/actions", json={"items": items}, headers={"Authorization": "Bearer " + tok}).status_code == 200
    mine = [x[2] for x in sent if x[1] == "https://push.example.test/trigger"]
    assert len(mine) == 2                                                     # HIGH + MEDIUM waiting; not LOW, not executed
    ids = {a["external_id"]: a["id"] for a in people["biller"].get("/api/ops/approvals").json()["sensor"]}
    assert {p["url"] for p in mine} == {f"/ops#approvals/s{ids['pwa-a1']}", f"/ops#approvals/s{ids['pwa-a2']}"}
    sent.clear()
    c.post("/api/ingest/actions", json={"items": items}, headers={"Authorization": "Bearer " + tok})
    assert not [x for x in sent if x[1] == "https://push.example.test/trigger"]       # a resend is not new: no second push
    for p in mine:
        _no_details(p)


def _no_details(p):
    assert set(p) == {"title", "body", "url", "tag"} and p["title"] == "Althais"
    assert p["body"] in pwa.MESSAGES.values() and pwa.URL_OK.match(p["url"])
    assert re.fullmatch(r"[a-z-]+(-[as]?\d+)?", p["tag"])
    blob = json.dumps(p)
    assert not any(x in blob for x in PHI_LIKE)


def test_every_payload_kind_is_detail_free():
    for kind, ref in (("approval", "a7"), ("approval", "s7"), ("sensor_offline", "3"), ("test", "")):
        _no_details(pwa.payload(kind, ref))
    for bad in ("Jane Sample", "s7 123-45-6789", "", "a"):
        with pytest.raises(ValueError):
            pwa.payload("approval", bad)
    with pytest.raises(ValueError):
        pwa.payload("anything_else")


def test_sensor_offline_pushes_once_per_outage(people, sent):
    import auth
    from opsintel import models as m
    _sub(people["admin"], "https://push.example.test/offline")
    tok = people["admin"].post("/api/ops/sensor/tokens", json={"name": "offline watch"}).json()["sensor"]["id"]
    with auth.SessionLocal() as db:
        t = db.get(m.OpsSensorToken, tok)
        t.last_heartbeat_at = m.now() - dt.timedelta(minutes=5)
        db.commit()
    sent.clear()
    with auth.SessionLocal() as db:
        assert pwa.check_offline(db) >= 1
    got = [x[2] for x in sent if x[1] == "https://push.example.test/offline"]
    assert len(got) == 1 and got[0]["body"] == "An Ops Agents sensor went offline" and got[0]["url"] == "/ops#integrations"
    sent.clear()
    with auth.SessionLocal() as db:
        pwa.check_offline(db)
    assert not [x for x in sent if x[1] == "https://push.example.test/offline"]      # same outage: once
    with auth.SessionLocal() as db:                                                   # back, then gone again: a new outage
        t = db.get(m.OpsSensorToken, tok)
        t.offline_notified_at = m.now() - dt.timedelta(minutes=10)              # the last outage was earlier,
        t.last_heartbeat_at = m.now() - dt.timedelta(minutes=3)                 # it came back, then went quiet again
        db.commit()
        pwa.check_offline(db)
    assert [x for x in sent if x[1] == "https://push.example.test/offline"]


def test_nothing_is_sent_for_rolled_back_work(people, sent):
    import auth
    _sub(people["admin"], "https://push.example.test/rollback")
    sent.clear()
    with auth.SessionLocal() as db:
        pwa.queue(db, _org("pwa-admin@example.test"), "approval", "s99")
        db.rollback()
        db.commit()
    assert not sent
