"""The office-work demo: discovery from watched work alone (no claims anywhere), its task map, and the insurance check
agent: one finding a person confirms, jobs a person approves, test systems only."""
import json
import uuid

import pytest

import agent_loop as al
import auth
from clinic_program import discover, findings, mining, openemr, registry, synthetic, taskmap
from tests.test_agent_loop import _client, _org


@pytest.fixture()
def clinic(monkeypatch):
    tag = uuid.uuid4().hex[:6]
    email = f"office-{tag}@example.test"
    c = _client(email, f"Office Clinic {tag}", "admin")
    org = _org(email)
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    r = c.post("/api/program/demo?dataset=office")
    assert r.status_code == 200, r.text
    assert r.json()["events"]["refused"] == 0 and r.json()["files"] == 0
    return c, org


def _insurance(c):
    return next(f for f in c.get("/api/program/findings").json()["findings"] if f["ehr_workflow"] == "openemr_insurance_check")


@pytest.mark.parametrize("seed", [1, 7, 11, 23, 42])
def test_discovery_finds_each_injected_problem_from_watched_work(seed):
    fs = discover.rank(discover.workflow_findings(synthetic.office_workflow(seed=seed)))
    assert fs[0]["finding_type"] == "automation_candidate" and "Check insurance before a visit" in fs[0]["title"]      # the biggest one, first
    assert {f["finding_type"] for f in fs} == {"automation_candidate", "slow_task", "rework_loop", "double_entry", "slow_handoff"}
    assert not any(w in json.dumps(fs).lower() for w in ("denial", "revenue", "modifier", "remit", "payer pays"))
    assert not any("claim" in " ".join([f["title"], f["suggested_fix"], *f["evidence"]["text"]]).lower() for f in fs)
    assert synthetic.OFFICE_SLOW not in json.dumps(fs) and synthetic.ref(synthetic.OFFICE_SLOW) not in json.dumps(fs)    # no one is named


def test_the_map_counts_the_work_and_names_no_one(clinic):
    c, org = clinic
    m = c.get("/api/program/map").json()
    assert m["people"] == 7 and m["days"] == 5 and m["findings"] == 6 and len(m["tasks"]) == 6
    t = m["tasks"][0]
    assert t["name"] == "Check insurance before a visit" and t["runs"] == 100 and t["people"] == 4 and t["role"] == "front desk"
    assert [p["screen"] for p in t["path"]] == ["schedule", "insurance", "eligibility", "coverage", "appointment"]
    assert max(t["path"], key=lambda p: p["seconds"])["app"] == "payer portal"                                           # where the time goes
    assert abs(sum(p["seconds"] for p in t["path"]) / 60 - t["median_min"]) < 0.8
    assert t["flags"][0]["label"] == "Agent could do it"
    assert not any(synthetic.ref(n) in json.dumps(m) for n, _ in synthetic.OFFICE_STAFF)
    days = m["by_day"]                                                            # the Home chart: the same work, day by day
    assert len(days) == m["days"] and sum(x["runs"] for x in days) == m["runs"] and sum(x["steps"] for x in days) == m["steps"]
    assert all(len(x["tasks"]) == len(m["tasks"]) and sum(x["tasks"]) <= x["hours"] + 0.05 for x in days) and days == sorted(days, key=lambda x: x["day"])
    d = c.get("/api/program").json()
    assert d["has_claims"] is False and d["findings"][0]["id"] == t["flags"][0]["finding"]


def test_a_role_done_by_one_or_two_people_is_not_named():
    evs = [e for e in synthetic.office_workflow() if e["staff_ref"] in (synthetic.ref("office-ma1"), synthetic.ref("office-ma2"))]
    assert all(t["role"] == "staff" for t in taskmap.build(evs, [])["tasks"])


def test_a_day_with_a_few_stray_steps_does_not_shrink_the_monthly_numbers():
    evs = synthetic.office_workflow()
    late = dict(evs[-1], ts=evs[-1]["ts"] + 3 * 86_400_000)
    assert mining.observed_days(evs) == mining.observed_days(evs + [late]) == 5


def test_loading_twice_is_refused(clinic):
    c, _ = clinic
    assert c.post("/api/program/demo?dataset=office").status_code == 409


def test_nothing_runs_until_a_person_confirms_and_approves(clinic):
    c, org = clinic
    f = _insurance(c)
    assert f["matched_agent_id"] == "insurance_check" and "already has an agent" in " ".join(f["evidence"]["text"])
    url = f"/api/program/findings/{f['id']}/ehr-fix"
    assert c.post(url, json={}).status_code == 400                                                                       # not confirmed
    assert c.post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": ""}).status_code == 200
    bad = c.post(url, json={"base": "https://ehr.realclinic.com"})
    assert bad.status_code == 400 and "test system" in bad.json()["error"]
    jobs = c.post(url, json={}).json()["jobs"]
    assert len(jobs) == 8 and all(j["status"] == "waiting" for j in jobs)
    assert c.post(url, json={}).status_code == 400                                                                       # already waiting
    with auth.SessionLocal() as db:
        al.scope(db, org)
        assert openemr.next_job(db, org, "a" * 16) is None                                                               # not approved
        openemr.approve(db, org, [jobs[0]["id"]], "dana@example.test")
        j = openemr.next_job(db, org, "a" * 16)
        assert j["workflow"]["id"] == "openemr_insurance_check" and j["params"] == {"pid": "3", "eid": "900001"}
        assert j["portal"].endswith("testserver") and j["base"] == "http://localhost:8300"
    r = c.get("/api/program/ehr-jobs").json()
    assert r["workflow"]["id"] == "openemr_insurance_check" and r["by_hand_min"] > 5


def test_the_agent_can_be_turned_off(clinic):
    c, org = clinic
    f = _insurance(c)
    c.post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": ""})
    assert c.put("/api/program/registry/insurance_check", json={"status": "disabled"}).status_code == 200
    r = c.post(f"/api/program/findings/{f['id']}/ehr-fix", json={})
    assert r.status_code == 400 and "turned off" in r.json()["error"]
    assert c.put("/api/program/registry/insurance_check", json={"status": "approval_required"}).status_code == 200


def test_only_the_insurance_check_gets_this_agent(clinic):
    c, org = clinic
    other = next(f for f in c.get("/api/program/findings").json()["findings"] if "Book a follow-up" in f["title"] and f["finding_type"] == "automation_candidate")
    assert other["matched_agent_id"] is None and other["ehr_workflow"] == ""
    assert not registry.is_insurance_check({"path": ["ehr:/a | insurance", "ehr:/b | coverage"]})                        # never leaves the EHR
    c.post(f"/api/program/findings/{other['id']}/decide", json={"decision": "confirmed", "note": ""})
    assert c.post(f"/api/program/findings/{other['id']}/dispatch").status_code == 200                                    # a recording request, as before


def test_what_the_agent_reads_never_reaches_the_banner_the_address_or_althais():
    w = openemr.INSURANCE
    kept = {s["save"] for s in w["steps"] if s.get("save")}
    assert kept == {"member", "dob", "copay"}
    for s in w["steps"]:
        for k in ("say", "brief", "path"):
            assert "{$" not in str(s.get(k, "")) and "{note}" not in str(s.get(k, "")), s
    src = (synthetic.__file__.rsplit("/", 2)[0]) + "/extension-observe/src/background.ts"
    # outcomes only, and the counts of a records look (records.clean() keeps whole numbers and nothing else)
    assert 'report(r, { step: st.n, outcome: res.outcome, ...(res.results ? { results: res.results } : {}) })' in open(src).read()
    assert "keep" not in "".join(ln for ln in open(src).read().splitlines() if "report(r," in ln)


def test_the_schedule_sql_can_run_again_and_touches_only_its_own_rows():
    import datetime as dt
    sql = openemr.appointments_sql(dt.date(2026, 12, 28))
    assert sql.count("INSERT INTO `openemr_postcalendar_events`") == 8 + 3
    assert "BETWEEN 900001 AND 900099" in sql and "'2026-12-28'" in sql and "DROP" not in sql
    assert openemr.next_workday(dt.date(2026, 12, 25)) == dt.date(2026, 12, 28)
    pids = [p for _, _, p in openemr.APPOINTMENTS]
    assert len(set(pids)) == 8 and all(1 <= p <= 200 for p in pids)


def test_a_site_approved_by_path_still_counts_as_approved_in_healthcare_mode():
    """A payer portal approved as site.com/provider-tools: its own path isn't an interface word, but it was approved, so it
    stays; whatever comes after it is still filtered."""
    import pathlib
    import subprocess
    root = pathlib.Path(synthetic.__file__).resolve().parent.parent
    js = ("require('./extension-observe/redact.js');const R=globalThis.AlthaisRedact,sites=[{match:'pay.test/provider-tools',app:'p'}],"
          "href='https://pay.test/provider-tools/eligibility/jane-doe?id=9',s=R.siteFor(sites,href),u=R.cleanUrl(href,true,s);"
          "console.log(JSON.stringify([u,!!R.siteFor(sites,u),R.cleanUrl(href,true)]))")
    u, still, plain = json.loads(subprocess.run(["node", "-e", js], cwd=root, capture_output=True, text=True, check=True).stdout)
    assert u == "https://pay.test/provider-tools/eligibility/:x" and still
    assert "provider-tools" not in plain and "jane" not in u + plain


def test_a_real_clinic_can_ask_for_a_fix_but_never_run_the_demo_agent(clinic, monkeypatch):
    c, org = clinic
    f = _insurance(c)
    c.post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": ""})
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", "someone else")                                                           # the same clinic, no longer a test one
    r = c.post(f"/api/program/findings/{f['id']}/ehr-fix", json={})
    assert r.status_code == 400 and "test clinics" in r.json()["error"]
    assert c.get("/api/program/ehr-jobs").json()["jobs"] == []
    assert c.post(f"/api/program/findings/{f['id']}/dispatch").status_code == 200
    d = c.get("/api/program").json()
    assert d["dispatches"][0]["mode"] == "engineering" and d["engineering_cases"][0]["status"] == "open"
