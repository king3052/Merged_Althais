"""Row-level security on revenue_assessments, on a real Postgres (skipped where Postgres isn't installed). Same setup as
test_agent_rls.py: the app user owns the tables and the policy is FORCEd."""
import os
import shutil
import tempfile
import time

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

import agent_loop as al
import assessment as A
from tests.test_agent_rls import BIN, _as_pg

PORT = 55441


@pytest.fixture(scope="module")
def pg():
    if not BIN or not os.path.exists(os.path.join(BIN, "initdb")):
        pytest.skip("Postgres isn't installed here")
    d = tempfile.mkdtemp(prefix="assessrls-")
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
    A.Base.metadata.create_all(eng, tables=[A.RevenueAssessment.__table__, A.AssessmentShare.__table__])
    with eng.begin() as c:
        assert A.enable_rls(c)
        A.enable_rls(c)
    yield eng
    eng.dispose()
    _as_pg(f"{BIN}/pg_ctl -D {d}/data stop -m fast >/dev/null")
    shutil.rmtree(d, ignore_errors=True)


def test_assessments_are_per_clinic_and_share_links_open_the_right_one(pg):
    doc = A.sample()
    S = sessionmaker(bind=pg)
    with S() as a:
        row = A.save(a, "Clinic A", "me", doc)
        token = A.share(a, "Clinic A", row.id, "me")
        a.commit()
        aid = row.id
    with S() as b:
        assert b.scalars(select(A.RevenueAssessment)).all() == []           # no clinic set: nothing
        with pytest.raises(HTTPException):
            A.load(b, "Clinic B", aid)                                       # another clinic: not found
        b.rollback()
        al.scope(b, "Clinic B")
        b.add(A.RevenueAssessment(org_key="Clinic A", sealed=""))
        with pytest.raises(DBAPIError):                                      # can't write another clinic's row
            b.commit()
        b.rollback()
    with S() as anon:                                                        # what /a/{token} does
        s = anon.scalar(select(A.AssessmentShare).where(A.AssessmentShare.token_hash == A._sha(token.encode())))
        _, got = A.load(anon, s.org_key, s.assessment_id)
        assert got["section_a"]["recoverable_now"] == doc["section_a"]["recoverable_now"]
