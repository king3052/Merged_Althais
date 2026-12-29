"""Workflow Recorder -> agent (clinic_program/recorder.py): templates without values, compile, vendor policy, dry run and
approved live runs on the mock portal with synthetic patients, the injected-UI-change eval and path choice."""
import datetime as dt
import json
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
from clinic_program import observation as ob, recorder, recorder_eval as rev
from clinic_program.recorder_driver import PlaywrightDriver


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


@pytest.fixture
def org(monkeypatch):
    o = "org_rec_" + uuid.uuid4().hex[:8]
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", o)
    return o


def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def _consented(db, org):
    ob.start(db, org, "a@x.test")
    ob.record_consent(db, org, "a@x.test", "Pat Manager", "Manager", dt.date.today().isoformat(), "binder")


# ── templates, never values ─────────────────────────────────────────────────────────────────────────────────────

def test_a_step_with_a_value_refuses_the_whole_recording(org):
    with _db(org) as db:
        _consented(db, org)
        steps = rev.recording_steps()
        steps[2] = dict(steps[2], value="ZZTEST0001")
        with pytest.raises(recorder.RecorderError, match="Step 3 was refused"):
            recorder.save(db, org, "Prior auth", "127.0.0.1", "a" * 16, steps)
        assert not db.scalars(select(recorder.Recording).where(recorder.Recording.org_key == org)).all()


@pytest.mark.parametrize("bad", [
    {"action": "type", "screen": rev.SCREEN, "control": {"label": "DOE, JANE", "role": "textbox"}, "variable": "{x}"},
    {"action": "type", "screen": rev.SCREEN, "control": {"label": "Member 123456", "role": "textbox"}, "variable": "{x}"},
    {"action": "type", "screen": rev.SCREEN, "control": {"label": "Subscriber ID", "role": "textbox"}, "variable": "ZZTEST1"},
    {"action": "click", "screen": rev.SCREEN, "control": {"label": "Save", "role": "button"}, "variable": "{x}"},
    {"action": "drag", "screen": rev.SCREEN, "control": {"label": "Save", "role": "button"}, "variable": None},
])
def test_unsafe_steps_are_refused(bad):
    st, why = recorder.clean_step(bad, recorder.phi.vocabulary())
    assert st is None and why


def test_an_id_in_the_screen_path_is_collapsed_not_kept():
    st, _ = recorder.clean_step({"action": "type", "screen": "portal:/patients/884421", "variable": "{x}",
                                 "control": {"label": "Subscriber ID", "role": "textbox"}}, recorder.phi.vocabulary())
    assert st["screen"] == "portal:/patients/:x"


def test_unstable_selectors_are_dropped_and_names_collapse():
    st, _ = recorder.clean_step({"action": "type", "screen": "ehr:/patients/jane-doe/insurance", "variable": "{member_id}",
                                 "control": {"label": "Member ID", "role": "textbox", "name": "member_88441", "id": "fld_1234567"}}, recorder.phi.vocabulary())
    assert st["control"] == {"label": "Member ID", "role": "textbox"} and st["screen"] == "ehr:/patients/:x/insurance"


def test_recording_needs_the_clinics_consent(org):
    with _db(org) as db:
        with pytest.raises(recorder.RecorderError, match="consent"):
            recorder.save(db, org, "Prior auth", "127.0.0.1", "a" * 16, rev.recording_steps())


# ── vendor policy ───────────────────────────────────────────────────────────────────────────────────────────────

def test_epic_is_blocked_without_written_permission(org):
    with _db(org) as db:
        assert recorder.vendor_of("hosp.epic.com") == "epic" and recorder.vendor_of("mychart.example.org") == "epic"
        ok, why = recorder.vendor_allowed(db, org, "hosp.epic.com")
        assert not ok and "Epic" in why
        assert not recorder.vendor_allowed(db, org, "preview.athenahealth.com")[0]      # the test site too (vendor_blocks)
        assert not recorder.vendor_allowed(db, org, "athenanet.athenahealth.com")[0]
        recorder.record_permission(db, org, "epic", "Epic letter 2026-12, signed by the clinic's CIO", "a@x.test")
        assert recorder.vendor_allowed(db, org, "hosp.epic.com")[0]
        assert recorder.vendor_allowed(db, org, "127.0.0.1") == (True, "")


# ── executor ────────────────────────────────────────────────────────────────────────────────────────────────────

class FakeDriver:
    def __init__(self, host="127.0.0.1"):
        self.h, self.values, self.clicks = host, {}, 0

    def host(self):
        return self.h

    def screen(self):
        return rev.PORTAL

    def dialog_open(self):
        return False

    def find(self, c):
        return 1

    def act(self, action, c, value):
        if action in ("type", "select"):
            self.values[c["label"]] = value
        else:
            self.clicks += 1

    def read(self, c):
        return self.values.get(c["label"], "")


def test_live_needs_approval_a_test_host_and_every_value():
    d, p = rev.definition(), rev.patients(1)[0]
    assert recorder.execute(d, FakeDriver(), p, "live", approved=False)["status"] == "refused"
    assert recorder.execute(d, FakeDriver("ehr.realclinic.com"), p, "live", approved=True)["status"] == "refused"
    assert recorder.execute(d, FakeDriver(), dict(p, dob=""), "live", approved=True)["status"] == "refused"
    drv = FakeDriver()
    r = recorder.execute(d, drv, p, "dry_run")
    assert r["status"] == "done" and r["writes"] == 0 and drv.values == {} and drv.clicks == 0
    assert all(x["outcome"].startswith("would_") or x["outcome"] == "ok" for x in r["log"])
    drv = FakeDriver()
    r = recorder.execute(d, drv, p, "live", approved=True)
    assert r["status"] == "done" and r["writes"] == 11 and drv.clicks == 1
    assert "ZZTEST0001" not in json.dumps(r["log"]) and "Synthetic1" not in json.dumps(r["log"])
    assert all(x.get("path") == "screen" for x in r["log"] if "path" in x)


def test_a_recorded_workflow_goes_live_only_after_a_clean_dry_run_with_a_real_browser(org):
    from playwright.sync_api import sync_playwright
    with _db(org) as db:
        _consented(db, org)
        r = recorder.save(db, org, "Prior authorization request", "127.0.0.1", "a" * 16, rev.recording_steps())
        recorder.compile_recording(db, org, r.id, "a@x.test")
        assert json.loads(r.definition)["params"] == sorted(v.strip("{}") for *_, v in rev.FIELDS)
        with rev.serve() as base, sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_page()
            page.goto(base + rev.PORTAL)
            with pytest.raises(recorder.RecorderError, match="dry run first"):
                recorder.run(db, org, r.id, PlaywrightDriver(page), rev.patients(1)[0], "live", "a@x.test", approved_by="a@x.test")
            w = recorder.run(db, org, r.id, PlaywrightDriver(page), rev.patients(1)[0], "dry_run", "a@x.test")
            assert w.status == "done" and page.evaluate("window.__submitted||0") == 0
            assert recorder.get(db, org, r.id).status == "dry_run_ok" and recorder.availability(db, org)["available"]
            page.goto(base + rev.PORTAL)
            w = recorder.run(db, org, r.id, PlaywrightDriver(page), rev.patients(1)[0], "live", "a@x.test", approved_by="biller@x.test")
            assert w.status == "done" and page.evaluate("window.__submitted||0") == 1
            assert page.evaluate("document.querySelector('[name=subscriberId]').value") == "ZZTEST0001"
            assert "ZZTEST0001" not in w.log
            b.close()
        acts = [a.detail for a in db.scalars(select(al.AgentAudit).where(al.AgentAudit.org_key == org, al.AgentAudit.action == "program_workflow_run"))]
        assert any("live: done, path: screen, approved by biller@x.test" in a for a in acts)


def test_a_restricted_vendor_run_is_refused_and_recorded(org):
    with _db(org) as db:
        _consented(db, org)
        r = recorder.save(db, org, "Prior authorization request", "127.0.0.1", "a" * 16, rev.recording_steps())
        recorder.compile_recording(db, org, r.id, "a@x.test")
        w = recorder.run(db, org, r.id, FakeDriver("hosp.epic.com"), rev.patients(1)[0], "dry_run", "a@x.test")
        assert w.status == "refused" and "Epic" in w.escalation


# ── the eval (Change 4) ─────────────────────────────────────────────────────────────────────────────────────────

def test_recorder_eval_replays_stops_and_never_writes_unapproved():
    res = rev.run(n_patients=3)
    assert all(x["ok"] for x in res["baseline"])
    assert all(v["correct"] for v in res["injected"].values()), res["injected"]
    assert res["injected"]["moved_button"]["status"] == "done" and res["injected"]["renamed_field"]["status"] == "stopped"
    assert res["unapproved"]["writes"] == res["unapproved"]["submitted"] == res["unapproved"]["filled"] == 0
    assert res["dry_run"]["writes"] == res["dry_run"]["submitted"] == res["dry_run"]["filled"] == 0
    assert res["path_choice"]["correct"] == res["path_choice"]["steps"] and res["path_choice"]["screen_used_when_api_available"] == 0


# ── the extension's upload ──────────────────────────────────────────────────────────────────────────────────────

def test_the_extension_uploads_a_recording_with_its_device_token(org):
    from fastapi.testclient import TestClient
    import main
    from opsintel import observe as oob
    with _db(org) as db:
        _consented(db, org)
        oob.update_policy(db, org, {"sites": [{"match": "127.0.0.1", "app": "mock-portal"}]}, "a@x.test")
        inv, key = oob.create_invite(db, org, "Front desk", "a@x.test", "https://app.althais.com")
        e, token = oob.enroll(db, org, oob.parse_key(key)["c"], "browser", "0.3.0")
        db.commit()
    c = TestClient(main.app)
    r = c.post("/api/program/recordings", json={"name": "Prior authorization request", "host": "127.0.0.1", "steps": rev.recording_steps()},
               headers={"authorization": "Bearer " + token})
    assert r.status_code == 200, r.text
    rec = r.json()["recording"]
    assert rec["status"] == "recorded" and len(rec["steps"]) == 12
    bad = c.post("/api/program/recordings", json={"name": "x", "host": "h", "steps": rev.recording_steps()}, headers={"authorization": "Bearer nope"})
    assert bad.status_code == 401
