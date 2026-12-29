"""Discovery through Tebra's API (clinic_program/tebra_look.py), against a made-up practice that is as strict as Tebra's guide and
WSDL. The counts prove the rules do what they say. They are not an accuracy figure for a real clinic."""
import datetime as dt
import json
import uuid

import os

import pytest

import agent_loop as al
import auth
import emr_connect  # noqa: F401
import tebra as tb
from clinic_program import screens, tebra_demo as demo, tebra_look as tl
from tests.test_agent_loop import _client, _org
from tests.test_agent_rollout_ui import server  # noqa: F401

SHOTS = os.environ.get("TEB_SHOTS", "")
TODAY = dt.date(2026, 12, 29)


@pytest.mark.parametrize("off", [0, 2, 33, 61, 200])                    # different weekdays and months, a leap year ahead
def test_it_counts_exactly_what_was_planted(off):
    p = demo.Practice(TODAY + dt.timedelta(days=off), seed=off)
    out = tl.look(p.creds, p.today, p.post)
    assert all(v["ok"] for v in out["lists"].values()), out["lists"]
    assert {k: v["hits"] for k, v in out["results"].items()} == demo.TRUTH
    assert set(demo.TRUTH) == set(tl.ABOUT) == {c for _, _, cs in tl.LISTS for c in cs}


def test_it_only_reads():
    p = demo.Practice(TODAY)
    tl.look(p.creds, p.today, p.post)
    assert {op for op, _ in p.calls} <= {"GetAppointments", "GetCharges", "GetPatients", "GetPayments", "GetPractices"} == set(tb.READS)
    with pytest.raises(KeyError):
        tb.read(p.creds, "UpdatePatient", ["ID"], {}, p.post)
    asked = {f for fs in tl.FIELDS.values() for f in fs}
    assert not asked & {"SSN", "SocialSecurityNumber", "Notes", "AddressLine1", "EmailAddress"}


def test_charges_are_asked_for_with_posting_dates():
    """Without them Tebra answers with the last week's postings, which would look like a clinic with nothing to bill."""
    p = demo.Practice(TODAY)
    tl.look(p.creds, p.today, p.post)
    fs = [f for op, f in p.calls if op == "GetCharges"]
    assert fs and all(f["FromPostingDate"] == f["FromServiceDate"] and f["ToPostingDate"] == TODAY.isoformat() for f in fs)


def test_a_list_it_may_not_read_is_reported_and_the_rest_go_on():
    p = demo.Practice(TODAY)
    p.refuse = {"GetAppointments"}
    out = tl.look(p.creds, p.today, p.post)
    assert not out["lists"]["appointments"]["ok"] and "permission to view appointments" in out["lists"]["appointments"]["why"]
    assert "not_closed" not in out["results"] and "no_charges" not in out["results"]      # not a zero: it wasn't checked
    assert out["results"]["denied"]["hits"] == demo.TRUTH["denied"]


@pytest.mark.parametrize("op,col,name", [("GetAppointments", "ConfirmationStatus", "appointments"), ("GetCharges", "EncounterStatus", "charges"), ("GetCharges", "Status", "charges")])
def test_words_it_does_not_know_are_not_counted_as_fine(op, col, name):
    p = demo.Practice(TODAY)
    for r in p.data[op]:
        r[col] = "Zeta"
    out = tl.look(p.creds, p.today, p.post)
    assert not out["lists"][name]["ok"] and "didn't recognize" in out["lists"][name]["why"]


def test_a_wrong_key_or_password_stops_at_once():
    for k, say in (("customer_key", "Customer Key"), ("password", "username or password")):
        p = demo.Practice(TODAY)
        with pytest.raises(tb.TebraError, match=say):
            tl.look({**p.creds, k: "wrong"}, p.today, p.post)
        assert len(p.calls) == 1


def test_it_slows_down_when_tebra_says_so(monkeypatch):
    waits = []
    monkeypatch.setattr(tb, "_sleep", waits.append)
    p = demo.Practice(TODAY)
    p.too_fast = 2
    assert tb.practice_name(p.creds, p.post) == p.name and waits == [2, 5]
    p.too_fast = 9
    with pytest.raises(tb.TebraError, match="limiting"):
        tb.practice_name(p.creds, p.post)


def test_real_calls_are_paced(monkeypatch):
    waits, p = [], demo.Practice(TODAY)
    monkeypatch.setattr(tb, "_sleep", waits.append)
    monkeypatch.setattr(tb, "_post", p.post)
    tl.look(p.creds, p.today)
    assert len(waits) == len(p.calls) - 2 and set(waits) == {tb.PAUSE} and tb.PAUSE > 1        # all but the first, which is a different operation


def test_several_practices_need_a_name():
    p = demo.Practice(TODAY)
    p.data["GetPractices"].append({"ID": "2", "PracticeName": "Second", "Active": "true"})
    with pytest.raises(tb.TebraError, match="2 practices"):
        tb.practice_name(p.creds, p.post)
    assert tb.practice_name({**p.creds, "practice": "Second"}, p.post) == "Second"


# ── in the app ──────────────────────────────────────────────────────────────────────────────────────────────────

def _clinic(monkeypatch, test=True, role="admin"):
    email = f"tl-{uuid.uuid4().hex[:8]}@example.test"
    c = _client(email, "Tl " + uuid.uuid4().hex[:6], role)
    if test:
        monkeypatch.setenv("BILLING_SANDBOX_ORGS", _org(email))
    return c, _org(email)


def _connect(org, p):
    with auth.SessionLocal() as db:
        al.scope(db, org)
        tb._save(db, org, {"secret": tb._seal(json.dumps(p.creds)), "user_hint": "ap••"})


def test_a_test_clinic_gets_the_made_up_practice_and_it_says_so(monkeypatch):
    c, org = _clinic(monkeypatch)
    assert c.get("/api/program/tebra").json()["can_demo"]
    r = c.post("/api/program/tebra/look")
    assert r.status_code == 200, r.text
    look = r.json()["look"]
    assert look["status"] == "done" and look["made_up"] and look["found"] == sum(demo.TRUTH.values()) and look["kinds"] == len(demo.TRUTH)
    fs = [f for f in c.get("/api/program/findings").json()["findings"] if f["finding_type"].startswith(tl.PREFIX)]
    assert len(fs) == len(demo.TRUTH) and all(f["stage"] in dict(screens.STAGES) for f in fs)
    assert all("made-up Tebra practice" in json.dumps(f["evidence"]) for f in fs)
    with auth.SessionLocal() as db:
        al.scope(db, org)
        kept = json.dumps(tl._row(db, org)[1]) + json.dumps(fs)
        assert not any(x["PatientFullName"] in kept for x in demo.Practice().data["GetPatients"])


def test_a_real_clinic_needs_a_connection_and_a_baa(monkeypatch):
    c, org = _clinic(monkeypatch, test=False)
    assert "isn't connected" in c.post("/api/program/tebra/look").json()["error"]
    p = demo.Practice()
    monkeypatch.setattr(tb, "_post", p.post)
    monkeypatch.setattr(tb, "_sleep", lambda s: None)
    _connect(org, p)
    r = c.post("/api/program/tebra/look")
    assert r.status_code == 400 and "BAA" in r.json()["error"] and not p.calls                # nothing was asked of Tebra
    import agent_rollout
    monkeypatch.setattr(agent_rollout, "baa_on_file", lambda db, o: "confirmed by Althais")
    look = c.post("/api/program/tebra/look").json()["look"]
    assert look["status"] == "done" and not look["made_up"] and look["kinds"] == len(demo.TRUTH)
    f = next(f for f in c.get("/api/program/findings").json()["findings"] if f["finding_type"] == tl.PREFIX + "denied")
    assert "Tebra's API" in json.dumps(f["evidence"]) and "made-up" not in json.dumps(f["evidence"])
    # fixed in Tebra, and one list not readable the second time: the fixed one goes, the unread ones stay
    p.data["GetCharges"] = [x for x in p.data["GetCharges"] if "Denial" not in x["Status"]]
    p.refuse = {"GetPatients"}
    look = c.post("/api/program/tebra/look").json()["look"]
    assert [x["name"] for x in look["lists"] if not x["ok"]] == ["patients"]
    now = {f["finding_type"] for f in c.get("/api/program/findings").json()["findings"] if f["status"] == "proposed"}
    assert tl.PREFIX + "denied" not in now and tl.PREFIX + "no_phone" in now


def test_connecting_needs_the_baa_too(monkeypatch):
    c, _ = _clinic(monkeypatch, test=False)
    monkeypatch.setattr(emr_connect, "_gate_medical", lambda u, d: None)
    called = []
    monkeypatch.setattr(tb, "_post", lambda *a: called.append(a))
    r = c.post("/api/integrations/tebra/connect", json={"user": "u", "password": "p", "customer_key": "k"})
    assert r.status_code == 403 and "BAA" in r.json()["error"] and not called


def test_viewers_cannot_start_it(monkeypatch):
    c, _ = _clinic(monkeypatch, role="viewer")
    assert c.post("/api/program/tebra/look").status_code == 403


def test_one_at_a_time(monkeypatch):
    c, org = _clinic(monkeypatch)
    with auth.SessionLocal() as db:
        al.scope(db, org)
        tl._store(db, org, {"status": "running", "beat": al._now().isoformat(), "by": "x"})
    assert "already under way" in c.post("/api/program/tebra/look").json()["error"]
    with auth.SessionLocal() as db:
        al.scope(db, org)
        tl._store(db, org, {"status": "running", "beat": (al._now() - dt.timedelta(seconds=tl.STALE_S + 5)).isoformat(), "by": "x"})
    assert c.get("/api/program/tebra").json()["look"]["status"] == "stopped" and c.post("/api/program/tebra/look").status_code == 200


def test_the_panel_in_a_real_browser(server, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    c, org = _clinic(monkeypatch)
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "url": server} for k, v in c.cookies.items()])
        pg, errors = ctx.new_page(), []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server + "/ops#findings")
        box = pg.locator("#pg-teb")
        box.get_by_text("made-up practice", exact=True).wait_for()
        if SHOTS:
            pg.screenshot(path=SHOTS + "/teb1.png")
        box.get_by_role("button", name="Try it on a made-up practice").click()
        box.get_by_text("It found 84 things of 15 kinds").wait_for()
        pg.get_by_text("9 past appointments were never closed").first.wait_for()
        if SHOTS:
            pg.screenshot(path=SHOTS + "/teb2.png", full_page=True)
        pg.set_viewport_size({"width": 400, "height": 860})
        assert pg.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1
        if SHOTS:
            pg.screenshot(path=SHOTS + "/teb3.png")
        # a list Tebra wouldn't give, on a connected clinic
        with auth.SessionLocal() as db:
            al.scope(db, org)
            tl._store(db, org, {"status": "done", "beat": al._now().isoformat(), "at": al._now().isoformat(), "by": "x", "seconds": 40, "results": {"denied": {"rows": 9, "hits": 2, "oldest": 5}},
                                "lists": {"charges": {"ok": True, "rows": 12, "why": ""}, "patients": {"ok": False, "rows": 0, "why": "Tebra says this user isn't allowed to read <b>patients</b>."}}})
        pg.set_viewport_size({"width": 1280, "height": 1000})
        pg.reload()
        box.get_by_text("Not read: patients.").wait_for()
        assert "<b>patients</b>" in box.inner_text()
        if SHOTS:
            pg.screenshot(path=SHOTS + "/teb4.png")
        assert not errors
        b.close()
