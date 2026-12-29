"""Discovery finds every kind of everyday problem, from booking to getting paid: on the demo clinic, on random made-up clinics it wasn't
tuned on, and on the feed as the real extension sends it. Everything here is synthetic; these are not real-clinic numbers."""
import json
import re
import subprocess
import uuid
from pathlib import Path

import pytest

from clinic_program import discover, full_clinic as fc, mining, openemr, practice, screens
from opsintel import observe as ob
from tests.test_agent_loop import _client
from tests.test_agent_rollout_ui import server  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


def test_the_demo_clinic_has_every_problem_and_nothing_else_is_reported():
    missed, extra = fc.check(discover.run(None, fc.week()))
    assert missed == [] and extra == []
    assert {t for t, _ in fc.EXPECT} >= set(practice.TYPES)                      # every kind the agent looks for is in it


def test_every_kind_is_found_on_clinics_it_was_never_tuned_on():
    found = wrong = hidden = 0
    for seed in range(70000, 70040):
        ev, truth = practice.clinic(seed)
        got = discover.run(None, ev)
        g = practice.grade(seed)
        assert got is not None
        hidden += len(truth)
        found += len(truth) - len(g["missed"])
        wrong += len(g["wrong"])
    assert found / hidden >= .95 and found / (found + wrong) >= .88, (found, hidden, wrong)


def _feed(*steps):
    t, out = 1_800_000_000_000, []
    for s, a, after in steps:
        t += after
        out.append({"staff_ref": "x", "role": "biller", "screen_template": s, "action_type": a, "ts": t, "duration_ms": 0, "session_id": "1"})
    return out


def test_a_form_on_a_page_is_not_a_task_and_a_page_that_moves_on_by_itself_is_not_a_step():
    a, b, land = "ehr:/a | patient", "payer-portal:/b | eligibility", "payer-portal:/c | dashboard"
    ts = mining.tasks(_feed((a, "view", 0), (a, "task_start", 2000), (a, "edit", 9000), (b, "view", 9000), (b, "task_start", 900), (b, "focus", 10), (b, "edit", 8000), (b, "submit", 5000),
                            (b, "task_end", 1), (land, "view", 700)))
    assert [t["path"] for t in ts] == [[a, b]] and ts[0]["submits"] == 1


def test_a_clinicians_decision_is_never_offered_to_an_agent():
    names = [f["title"] for f in discover.run(None, fc.week()) if f["finding_type"] == "automation_candidate"]
    assert names and not any(w in n for n in names for w in ("visit note", "lab results", "refill", "ready for the visit", "outside record"))


def test_the_extension_and_the_server_know_the_same_screens():
    urls = [f"http://localhost:8300{'' if end.startswith('/controller') else '/interface'}{end}" + (f"?{k}={v}&pid=7" if k else "?pid=7") for end, k, v, _ in screens.OPENEMR]
    urls += ["http://localhost:8300/interface/nothing.php", "https://elsewhere.test/patients/jane-doe"]
    js = "require('./extension-observe/redact.js');const R=globalThis.AlthaisRedact;console.log(JSON.stringify([%s.map(R.known), %s.map(R.screen)]))" % (json.dumps(urls), json.dumps(ob.HC_SCREENS))
    known, names = json.loads(subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, check=True).stdout)
    assert known == [screens.openemr_screen(u) for u in urls] and known[-2:] == ["", ""] and all(known[:-2])
    assert names == [ob.hc_screen(n) for n in ob.HC_SCREENS] == ob.HC_SCREENS and {r[3] for r in screens.OPENEMR} <= set(ob.HC_SCREENS)


def test_every_outside_system_has_a_page_and_it_talks_to_nobody():
    for app, url, name in fc.S.values():
        if app != "openemr":
            page = (ROOT / url.lstrip("/")).read_text()
            assert "made-up test site" in page
            head = re.search(r"<h1>(.*?)</h1>", page) or re.search(r"<h2>(.*?)</h2>", page)
            assert ob.hc_screen(head.group(1)) == name                           # the page names itself the way the seeded week does
    js = (ROOT / "static/mock-emr/portals.js").read_text()
    assert not re.search(r"fetch\(|XMLHttp|sendBeacon|https?://", js)


def test_todays_work_replaces_only_its_own_rows():
    sql = openemr.work_sql()
    for line in sql.splitlines():
        if line.startswith("DELETE") and "globals" not in line:
            assert re.search(r"BETWEEN 910001 AND 910999;$", line), line
    ids = [int(m) for m in re.findall(r"VALUES \((\d{6}),", sql)]
    assert ids and all(910001 <= i <= 910999 for i in ids) and "TRUNCATE" not in sql and "DROP" not in sql


def test_the_console_shows_the_whole_line_and_a_stage_on_its_own(server, monkeypatch):  # noqa: F811
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    name = "Whole " + uuid.uuid4().hex[:5]
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", name)
    c = _client(f"w-{uuid.uuid4().hex[:5]}@example.test", name, "admin")
    r = c.post("/api/program/demo?dataset=full")
    assert r.status_code == 200, r.text
    assert c.post("/api/program/demo?dataset=full").status_code == 409
    M, fs = c.get("/api/program/map").json(), c.get("/api/program/findings").json()["findings"]
    assert [s["id"] for s in M["stages"]] == [k for k, _ in screens.STAGES] and all(s["tasks"] and s["problems"] and s["hours_month"] for s in M["stages"])
    assert all(f["stage"] for f in fs) and all(t["stage"] for t in M["tasks"])
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1366, "height": 860})
        ctx.add_cookies([{"name": k, "value": v, "url": server} for k, v in c.cookies.items()])
        pg, errors = ctx.new_page(), []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server + "/ops#findings")
        pg.wait_for_selector(".pl-s")
        assert pg.locator(".pl-s").count() == 7 and pg.locator("#pg-calm:not([open])").count() == 1
        assert "Agent ready: insurance check" in pg.locator("#view").inner_text()
        pg.locator(".pl-s", has_text="Getting paid").click()
        pg.wait_for_selector("#pg-fixh:has-text('getting paid')")
        assert pg.locator(".pl-s.on").count() == 1 and pg.locator(".pg-f").count() == sum(1 for f in fs if f["stage"] == "paid")
        other = next(f for f in fs if f["stage"] == "booking")                       # a link to a finding in another stage still gets there
        pg.evaluate("id => OpsProgram.show(id)", other["id"])
        pg.wait_for_selector(f"#pg-f{other['id']}.hl")
        assert not errors, errors
        b.close()


def test_the_schedule_is_dated_by_the_clinics_clock_not_the_databases():
    sql = openemr.appointments_sql()
    assert re.search(r"SET time_zone = '-0[56]:00';\nSET @d = DATE_ADD\(CURDATE", sql)      # nine at night in Texas is still that day
