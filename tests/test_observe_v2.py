"""Observation v2: frames (the extension and the recorder's replay), staff's own view, automation candidates ->
recording requests through the extension. Synthetic data and test hosts only."""
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

import agent_loop as al
from clinic_program import mining, observation, recorder, recorder_eval as rev, synthetic as sy
from clinic_program.recorder_driver import PlaywrightDriver

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


# ── frames: the extension ───────────────────────────────────────────────────────────────────────────────────────

STUB = """window.__sent=[];window.chrome={runtime:{sendMessage:function(m){if(m.t==='hello')return Promise.resolve({observing:true,
  policy:{sites:[{match:'ehr.example.test',app:'ehr'}],capture:{navigation:true,clicks:true,fields:true,forms:true,clipboard:true,labels:false},healthcare_mode:true}});
  if(m.t==='rec_state')return Promise.resolve({on:false});window.__sent.push(m);return Promise.resolve({})},onMessage:{addListener:function(){}}}};"""


def _inject(frame):
    frame.evaluate(STUB)
    frame.add_script_tag(content=(ROOT / "extension-observe" / "redact.js").read_text())
    frame.add_script_tag(content=(ROOT / "extension-observe" / "content.js").read_text())


def test_an_approved_frame_is_observed_with_its_own_screen_and_an_unapproved_one_is_not():
    from playwright.sync_api import sync_playwright
    shell = "<!doctype html><title>EHR</title><h1>Shell</h1><iframe id=a src='https://ehr.example.test/clinical/charges/88213'></iframe>" \
            "<iframe id=b src='https://ads.other.test/widget'></iframe>"
    inner = "<!doctype html><title>Charges</title><button id=save>Save</button><input aria-label='Units' id=u>"
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.route("https://ehr.example.test/shell", lambda r: r.fulfill(status=200, content_type="text/html", body=shell))
        pg.route("https://ehr.example.test/clinical/**", lambda r: r.fulfill(status=200, content_type="text/html", body=inner))
        pg.route("https://ads.other.test/**", lambda r: r.fulfill(status=200, content_type="text/html", body=inner))
        pg.goto("https://ehr.example.test/shell")
        pg.wait_for_timeout(200)
        work = next(f for f in pg.frames if "clinical" in f.url)
        other = next(f for f in pg.frames if "other.test" in f.url)
        for f in (work, other):
            _inject(f)
        pg.wait_for_timeout(200)
        work.click("#save")
        other.click("#save")
        pg.wait_for_timeout(300)
        sent_work = [m["ev"] for m in work.evaluate("window.__sent") if m.get("t") == "ev"]
        sent_other = [m["ev"] for m in other.evaluate("window.__sent") if m.get("t") == "ev"]
        b.close()
    assert sent_work and all(e.get("meta", {}).get("frame") == 1 for e in sent_work)
    assert any(e["action"] == "click" for e in sent_work) and all("/charges/" in e["url"] and "88213" not in e["url"] for e in sent_work)
    assert sent_other == []                                   # a frame from a host that isn't approved: nothing


def test_the_extension_registers_its_content_script_in_frames():
    bg = (ROOT / "extension-observe" / "background.js").read_text()
    assert "allFrames: true" in bg and "have[0].allFrames" in bg        # an old top-frame-only registration is replaced
    assert json.loads((ROOT / "extension-observe" / "manifest.json").read_text())["version"] == "0.5.1"


def test_the_server_keeps_the_frame_flag_and_nothing_else_new():
    from opsintel import observe as oob
    assert oob.META_KEYS["frame"] is int


# ── frames: the recorder's replay ───────────────────────────────────────────────────────────────────────────────

def test_a_recorded_task_replays_inside_a_frame_and_still_stops_on_a_popup():
    from playwright.sync_api import sync_playwright
    d = rev.definition()
    with rev.serve() as base, sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.goto(base + "/static/mock-emr/portal-frame.html")
        pg.wait_for_timeout(300)
        drv = PlaywrightDriver(pg)
        assert rev.PORTAL in drv.screens()
        r = recorder.execute(d, drv, rev.patients(1)[0], "live", approved=True)
        work = next(f for f in pg.frames if f.url.endswith("portal.html"))
        assert r["status"] == "done" and work.evaluate("window.__submitted||0") == 1
        assert work.evaluate("document.querySelector('[name=subscriberId]').value") == "ZZTEST0001"
        pg.reload()
        pg.wait_for_timeout(300)
        work = next(f for f in pg.frames if f.url.endswith("portal.html"))
        work.evaluate("""() => { const d = document.createElement('div'); d.setAttribute('role', 'dialog'); d.textContent = 'Session expiring';
                                 document.body.append(d); }""")
        r = recorder.execute(d, PlaywrightDriver(pg), rev.patients(2)[1], "live", approved=True)
        assert r["status"] == "stopped" and "dialog" in r["escalation"] and work.evaluate("window.__submitted||0") == 0
        b.close()


# ── staff's own view ────────────────────────────────────────────────────────────────────────────────────────────

def test_about_me_compares_only_with_the_fastest_quarter_and_names_no_one():
    ts = mining.tasks(sy.workflow(days=10, seed=3))
    mine = mining.about(ts, sy.ref(sy.SLOW_BILLER))
    charge = next(t for t in mine if "charges" in t["task_key"])
    assert charge["my_median_min"] > 3 * charge["fastest_quarter_min"]
    assert all(set(t) == {"task_key", "runs", "my_median_min", "loops", "fastest_quarter_min"} for t in mine)
    coder = mining.about(ts, sy.ref("c1"))
    assert all(t["fastest_quarter_min"] is None for t in coder)          # only one coder: nothing to compare with


# ── automation candidates -> recording requests -> the extension ────────────────────────────────────────────────

@pytest.fixture(scope="module")
def clinic():
    from tests.test_agent_loop import _client, _org
    tag = uuid.uuid4().hex[:6]
    admin_e = f"v2-admin-{tag}@example.test"
    admin = _client(admin_e, f"V2 Clinic {tag}", "admin")
    biller = _client(f"v2-biller-{tag}@example.test", f"V2 Clinic {tag}", "biller")
    org = _org(admin_e)
    mp = pytest.MonkeyPatch()
    mp.setenv("BILLING_SANDBOX_ORGS", org)
    assert admin.post("/api/program/demo").status_code == 200
    yield {"admin": admin, "biller": biller, "org": org, "email": admin_e}
    mp.undo()


def _device(org, email, role):
    import auth
    from opsintel import observe as oob
    with auth.SessionLocal() as db:
        al.scope(db, org)
        oob.update_policy(db, org, {"sites": [{"match": "127.0.0.1", "app": "mock-portal"}]}, email)
        inv, key = oob.create_invite(db, org, "Biller desk", email, "https://app.althais.com")
        e, token = oob.enroll(db, org, oob.parse_key(key)["c"], "browser", "0.4.0")
        ref = observation._ref(org, "ops", e.pid)
        observation.set_role(db, org, email, ref, role)
        db.commit()
    return token, ref


def test_a_confirmed_candidate_becomes_a_request_the_extension_sees_and_a_recording_fulfils(clinic):
    from fastapi.testclient import TestClient
    import main
    fs = clinic["biller"].get("/api/program/findings").json()["findings"]
    cand = next(f for f in fs if f["finding_type"] == "automation_candidate" and f["evidence"]["counts"]["role"] == "biller")
    clinic["biller"].post(f"/api/program/findings/{cand['id']}/decide", json={"decision": "confirmed", "note": "billers agree"})
    r = clinic["admin"].post(f"/api/program/findings/{cand['id']}/dispatch")
    assert r.status_code == 200 and r.json()["dispatch"]["mode"] == "record", r.text
    biller_tok, _ = _device(clinic["org"], clinic["email"], "biller")
    desk_tok, _ = _device(clinic["org"], clinic["email"], "front_desk")
    c = TestClient(main.app)
    mine = c.get("/api/program/record-requests", headers={"authorization": "Bearer " + biller_tok}).json()["requests"]
    other = c.get("/api/program/record-requests", headers={"authorization": "Bearer " + desk_tok}).json()["requests"]
    req = next(q for q in mine if q["finding_id"] == cand["id"])
    assert req["role"] == "biller" and req["screens"] and not any(q["finding_id"] == cand["id"] for q in other)
    assert all("ZZTEST" not in json.dumps(q) for q in mine)
    up = c.post("/api/program/recordings", json={"name": req["name"][:100], "host": "127.0.0.1", "steps": rev.recording_steps(), "request_id": req["id"]},
                headers={"authorization": "Bearer " + biller_tok})
    assert up.status_code == 200, up.text
    left = c.get("/api/program/record-requests", headers={"authorization": "Bearer " + biller_tok}).json()["requests"]
    assert not any(q["id"] == req["id"] for q in left)
    import auth
    with auth.SessionLocal() as db:
        al.scope(db, clinic["org"])
        q = db.scalar(select(recorder.RecordRequest).where(recorder.RecordRequest.id == req["id"]))
        assert q.status == "recorded" and q.recording_id == up.json()["recording"]["id"]
    rec = clinic["admin"].get("/api/program/recordings").json()
    assert any(x["id"] == req["id"] and x["status"] == "recorded" for x in rec["requests"])
    assert c.get("/api/program/record-requests", headers={"authorization": "Bearer nope"}).status_code == 401


def test_about_me_answers_only_with_the_device_token_and_only_about_its_owner(clinic):
    from fastapi.testclient import TestClient
    import main
    tok, ref = _device(clinic["org"], clinic["email"], "biller")
    c = TestClient(main.app)
    me = c.get("/api/program/me", headers={"authorization": "Bearer " + tok})
    assert me.status_code == 200 and me.json()["role"] == "biller" and me.json()["events"] == 0     # this browser sent nothing
    assert "never by person" in me.json()["shown_to_managers"]
    assert c.get("/api/program/me").status_code == 401


def test_openemr_screens_are_told_apart_and_names_still_hidden():
    """The browser and server lists match; OpenEMR's own screen words pass; anything else in a path or label is hidden."""
    from opsintel import observe as oob
    src = (ROOT / "extension-observe" / "src" / "redact.ts").read_text().splitlines()
    ts = lambda n: set(json.loads(next(l for l in src if l.startswith("const " + n)).split("(", 1)[1].rsplit(")", 1)[0]))   # noqa: E731
    assert ts("ALTHAIS_HC_ROUTES") == set(oob.HC_ROUTE_WORDS) and ts("ALTHAIS_HC_WORDS") == set(oob.HC_WORDS)
    assert {"finder", "patient_file", "fee_sheet"} <= oob.HC_ROUTE_WORDS and "fee sheet" in oob.HC_WORDS
    assert not {"zztest-004", "drew", "jane-doe", "jane doe"} & (oob.HC_ROUTE_WORDS | oob.HC_WORDS)
