"""Row-level security on the agent tables, on a real Postgres (skipped where Postgres isn't installed).

The app's database user owns the tables, so the policies are FORCEd: without that, an owner bypasses them. This test
runs as an ordinary owner role, as Cloud SQL's app user would be, and checks that one clinic's session can't read or
write another clinic's rows, and a session with no clinic set sees nothing."""
import glob
import os
import shutil
import subprocess
import tempfile
import time

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

import agent_loop as al
import agent_rollout as ro

BIN = os.environ.get("PG_BIN") or (sorted(glob.glob("/usr/lib/postgresql/*/bin")) or [""])[-1]
PORT = 55439


def _as_pg(cmd):
    if os.geteuid() == 0:
        return subprocess.run(["su", "postgres", "-c", cmd], capture_output=True, text=True, timeout=60)
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60)


@pytest.fixture(scope="module")
def pg():
    if not BIN or not os.path.exists(os.path.join(BIN, "initdb")):
        pytest.skip("Postgres isn't installed here")
    d = tempfile.mkdtemp(prefix="agentrls-")
    shutil.chown(d, "postgres") if os.geteuid() == 0 else None
    r = _as_pg(f"{BIN}/initdb -D {d}/data -A trust -U postgres >/dev/null && "
               f"{BIN}/pg_ctl -D {d}/data -o '-p {PORT} -k {d} -c listen_addresses=' -l {d}/log start >/dev/null")
    if r.returncode:
        pytest.skip(f"couldn't start Postgres: {r.stderr[:200]}")
    for _ in range(50):
        if _as_pg(f"{BIN}/pg_isready -h {d} -p {PORT}").returncode == 0:
            break
        time.sleep(0.2)
    admin = create_engine(f"postgresql+psycopg2://postgres@/postgres?host={d}&port={PORT}", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("CREATE ROLE app LOGIN NOSUPERUSER NOBYPASSRLS"))
        c.execute(text("CREATE DATABASE althais OWNER app"))
    admin.dispose()
    eng = create_engine(f"postgresql+psycopg2://app@/althais?host={d}&port={PORT}")
    al.Base.metadata.create_all(eng, tables=[al.Base.metadata.tables[t] for t in al.TABLES])
    with eng.begin() as c:
        assert al.enable_rls(c)
        al.enable_rls(c)                                   # idempotent
        ro.AgentRollout.__table__.create(c)
        assert ro.enable_rls(c) and ro.enable_rls(c)
    yield eng
    eng.dispose()
    _as_pg(f"{BIN}/pg_ctl -D {d}/data stop -m fast >/dev/null")
    shutil.rmtree(d, ignore_errors=True)


def _session(eng, org=None):
    s = sessionmaker(bind=eng)()
    if org:
        s.info["agent_org"] = org
    return s


def test_rls_binds_the_app_user(pg):
    with _session(pg) as s:
        st = al.rls_status(s)
        assert st["rls"] and st["binding"], st


def test_one_clinic_cant_see_or_write_anothers_rows(pg):
    with _session(pg, "Clinic A") as a:
        a.add(al.AgentTask(org_key="Clinic A", type="fix_claim", status="queued", payload="{}"))
        al.audit(a, "Clinic A", "me", "task_queued")
        a.commit()
        assert len(a.scalars(select(al.AgentTask)).all()) == 1          # a query with no filter still only sees Clinic A
        a.add(al.AgentTask(org_key="Clinic B", type="fix_claim", status="queued", payload="{}"))
        with pytest.raises(DBAPIError):                                   # WITH CHECK: can't write another clinic's row
            a.commit()
        a.rollback()
    with _session(pg, "Clinic B") as b:
        assert b.scalars(select(al.AgentTask)).all() == []
        assert b.scalars(select(al.AgentAudit)).all() == []
        assert b.execute(text("UPDATE agent_tasks SET status = 'failed'")).rowcount == 0
        b.commit()
    with _session(pg) as nobody:
        assert nobody.scalars(select(al.AgentTask)).all() == []        # no clinic set: nothing at all
    with _session(pg, "Clinic A") as a:
        assert a.scalars(select(al.AgentTask)).one().status == "queued"
        assert al.verify_audit(a, "Clinic A")["ok"]


def test_scope_survives_commits(pg):
    """The tenant is set again at the start of every transaction, so a session keeps its clinic after a commit."""
    with _session(pg, "Clinic C") as c:
        c.add(al.AgentTask(org_key="Clinic C", type="nightly_sweep", status="queued", payload="{}"))
        c.commit()
        c.add(al.AgentTask(org_key="Clinic C", type="nightly_sweep", status="queued", payload="{}"))
        c.commit()
        assert len(c.scalars(select(al.AgentTask).where(al.AgentTask.type == "nightly_sweep")).all()) == 2


def test_a_clinics_rollout_stage_is_its_own(pg):
    with _session(pg, "Clinic D") as d:
        d.add(ro.AgentRollout(org_key="Clinic D", stage="pilot"))
        d.commit()
        d.add(ro.AgentRollout(org_key="Clinic E", stage="live"))
        with pytest.raises(DBAPIError):                                   # can't set another clinic's stage
            d.commit()
        d.rollback()
    with _session(pg, "Clinic E") as x:
        assert x.scalars(select(ro.AgentRollout)).all() == []
        assert x.execute(text("UPDATE agent_rollouts SET stage = 'live'")).rowcount == 0
        x.commit()
