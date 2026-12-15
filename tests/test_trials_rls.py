"""Row-level security on trial_store, on a real Postgres (skipped where Postgres isn't installed)."""
import os
import shutil
import tempfile
import time

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

import agent_loop as al
import trials_page as TP
from tests.test_agent_rls import BIN, _as_pg

PORT = 55442


@pytest.fixture(scope="module")
def pg():
    if not BIN or not os.path.exists(os.path.join(BIN, "initdb")):
        pytest.skip("Postgres isn't installed here")
    d = tempfile.mkdtemp(prefix="trialsrls-")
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
    TP.Base.metadata.create_all(eng, tables=[TP.TrialStore.__table__])
    with eng.begin() as c:
        assert TP.enable_rls(c)
    yield eng
    eng.dispose()
    _as_pg(f"{BIN}/pg_ctl -D {d}/data stop -m fast >/dev/null")
    shutil.rmtree(d, ignore_errors=True)


def test_trial_store_is_per_clinic(pg):
    S = sessionmaker(bind=pg)
    with S() as a:
        al.scope(a, "Clinic A")
        a.add(TP.TrialStore(org_key="Clinic A", kind="patients", key="panel", sealed="x"))
        a.commit()
    with S() as b:
        assert b.scalars(select(TP.TrialStore)).all() == []
        al.scope(b, "Clinic B")
        assert b.scalars(select(TP.TrialStore)).all() == []
        b.add(TP.TrialStore(org_key="Clinic A", kind="program", key="p", sealed="x"))
        with pytest.raises(DBAPIError):
            b.commit()
