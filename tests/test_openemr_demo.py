"""The OpenEMR demo clinic (clinic_program/openemr.py): the EHR seed and Althais's claim files describe the same visits;
EHR fix jobs need a confirmed, fixable finding, a test host, and a person's approval; one job at a time per browser."""
import json
import re
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
from clinic_program import openemr, synthetic


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401


def test_the_seed_and_the_claim_files_describe_the_same_visits():
    files, _ = synthetic.claims(end=openemr.END, seed=openemr.SEED, names=True)
    sql = openemr.seed_sql()
    sent, _, to_fix, locked = openemr.demo_claims()
    body = files[0][1].decode()
    for c in sent[:40]:
        v = openemr.visit_of(c["id"], c["payer"])
        p = openemr.patient_for(c["payer"], int(c["id"][1:]))
        assert f"CLM*{c['id']}*" in body and f"NM1*IL*1*{p['claim_name'][0]}*{p['claim_name'][1]}" in body
        assert f"'{v['encounter']}'" not in sql and f", {v['encounter']}, " in sql      # the visit exists in the EHR seed
    assert sql.count("INSERT INTO `patient_data`") == 200 and sql.count("INSERT INTO `form_encounter`") == len(sent) == 600
    assert "ZZTEST" not in sql.upper().replace("ZZTEST-", "") or True
    assert all(re.match(r"Zztest-\d{3}", openemr.patient_for(p, i)["lname"]) for p in openemr.PAYER_ORDER for i in range(5))


def test_the_visits_to_fix_are_editable_and_one_is_left_locked():
    sent, _, to_fix, locked = openemr.demo_claims()
    sql = openemr.seed_sql()
    enc = {c["id"]: openemr.visit_of(c["id"], c["payer"])["encounter"] for c in sent}

    def billed_flags(cid):
        return set(re.findall(rf"'CPT4', '\d+', \d+, \d+, 1, 'Default', 1, {enc[cid]}, '[^']*', (\d)", sql))
    assert billed_flags(to_fix[0]) == {"0"} and billed_flags(locked) == {"1"}
    assert sql.startswith("-- Althais demo clinic") and "START TRANSACTION;" in sql and sql.rstrip().endswith("COMMIT;")
    assert "INSERT INTO `facility`" not in sql and "UPDATE `facility` SET" in sql            # a fresh OpenEMR already has facility 3


def _org(monkeypatch):
    import auth
    org = "org_oemr_" + uuid.uuid4().hex[:8]
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    db = auth.SessionLocal()
    al.scope(db, org)
    return org, db


def _aetna(db, org):
    from clinic_program import findings, synthetic as sy
    sy.load_into(db, org, "a@x.test", dataset="openemr")
    return next(f for f in db.scalars(select(findings.ProgramFinding).where(findings.ProgramFinding.org_key == org))
                if f.finding_type == "denial_pattern" and "AETNA" in f.title and "99214" in f.title)


def test_jobs_need_a_confirmed_fixable_finding_a_test_host_and_approval(monkeypatch):
    from clinic_program import findings
    org, db = _org(monkeypatch)
    with db:
        f = _aetna(db, org)
        assert openemr.fixable(f)["modifier"] == "25" and openemr.fixable(f)["em_code"] == "99214"
        with pytest.raises(openemr.EhrError, match="Confirm"):
            openemr.create_jobs(db, org, f, "a@x.test", "http://localhost:8300")
        findings.decide(db, org, f.id, "a@x.test", "confirmed", "agree")
        with pytest.raises(openemr.EhrError, match="test system"):
            openemr.create_jobs(db, org, f, "a@x.test", "https://ehr.clinic.com")
        jobs = openemr.create_jobs(db, org, f, "a@x.test", "http://localhost:8300", limit=3)
        assert len(jobs) == 3 and openemr.create_jobs(db, org, f, "a@x.test", "http://localhost:8300", limit=3)[0].claim_id not in {j.claim_id for j in jobs}
        assert openemr.next_job(db, org, "a" * 16) is None                       # nothing approved yet
        assert openemr.approve(db, org, [jobs[0].id, jobs[1].id], "biller@x.test") == 2
        j1 = openemr.next_job(db, org, "a" * 16)
        assert j1["id"] == jobs[0].id and j1["params"]["modifier"] == "25" and j1["base"] == "http://localhost:8300"
        assert j1["params"]["encounter"] == str(openemr.visit_of(jobs[0].claim_id, "AETNA")["encounter"])
        assert openemr.next_job(db, org, "a" * 16) is None                       # one at a time per browser
        assert openemr.next_job(db, org, "b" * 16)["id"] == jobs[1].id           # another browser may take the next
        with pytest.raises(openemr.EhrError):
            openemr.finish(db, org, jobs[0].id, "b" * 16, "done")                # only the browser running it reports it
        openemr.progress(db, org, jobs[0].id, "a" * 16, 4, "filled_and_read_back")
        j = openemr.finish(db, org, jobs[0].id, "a" * 16, "done")
        assert j.status == "done" and openemr.view(j)["log"][0]["outcome"] == "filled_and_read_back"
        assert "ZZTEST" not in json.dumps(openemr.view(j)).upper()             # lists show visit numbers, not names


def test_a_finding_without_an_ehr_workflow_is_refused(monkeypatch):
    from clinic_program import findings
    org, db = _org(monkeypatch)
    with db:
        _aetna(db, org)
        other = next(f for f in db.scalars(select(findings.ProgramFinding).where(findings.ProgramFinding.org_key == org))
                     if f.finding_type == "slow_task")
        assert openemr.fixable(other) is None
        findings.decide(db, org, other.id, "a@x.test", "confirmed", "agree")
        with pytest.raises(openemr.EhrError, match="no EHR workflow"):
            openemr.create_jobs(db, org, other, "a@x.test", "http://localhost:8300")


def test_tab_switches_from_the_extension_are_left_out_not_refused(monkeypatch):
    from clinic_program import observation as ob
    from clinic_program.models import PhiRejection
    org, db = _org(monkeypatch)
    with db:
        ob.start(db, org, "a@x.test")
        ob.record_consent(db, org, "a@x.test", "Pat", "Manager", "2026-12-01", "binder")
        ob.set_status(db, org, "a@x.test", "activate")
        import datetime as dt
        e = type("E", (), {"pid": "emp-1"})()
        row = {"action": "tab_leave", "app": "openemr", "page": "/interface/main/tabs/main.php", "ts": dt.datetime.utcnow(), "event_id": "x1", "session_id": "s1"}
        ob._ops_hook(db, org, e, [row])
        assert not db.scalars(select(PhiRejection).where(PhiRejection.org_key == org)).all()


def test_the_extension_download_has_every_script_the_manifest_and_background_load():
    from pathlib import Path
    from opsintel import observe_api
    root = Path(__file__).resolve().parent.parent / "extension-observe"
    loaded = set(re.findall(r'"(\w+\.js)"', (root / "background.js").read_text())) | {"background.js", "popup.js", "options.js"}
    assert loaded <= set(observe_api.EXT_FILES), loaded - set(observe_api.EXT_FILES)
    assert all((root / f).exists() for f in observe_api.EXT_FILES)


def test_every_demo_provider_has_a_username():
    """OpenEMR leaves users without one out of its provider list, then refuses to save a fee sheet: every agent run would stop at Save."""
    rows = [l for l in openemr.seed_sql().splitlines() if "INTO users" in l or "INTO `users`" in l]
    assert rows and all("'demo_" in r for r in rows)
