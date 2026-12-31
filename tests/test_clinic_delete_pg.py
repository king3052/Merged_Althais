"""Deleting, exporting and renaming a clinic on Postgres, where row-level security hides a clinic's rows from any session
not pinned to it: nothing may be left behind, and nothing certified that didn't happen. Runs in its own process (the app
binds its database when it's imported)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = os.environ.get("PG_BIN") or (next((str(p) for p in sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)), "") if os.path.isdir("/usr/lib/postgresql") else "")
PORT = 54391

SCRIPT = '''
import json, os, sys, io, zipfile
import tests.conftest, main, auth, agent_loop as al
from sqlalchemy import create_engine, text
from fastapi.testclient import TestClient
from tests.test_agent_loop import _client
main.app.dependency_overrides[auth.require_admin] = lambda: True
adm = TestClient(main.app)
sup = create_engine(os.environ["SUPER"])
def real(org):
    out = {}
    with sup.connect() as d:
        for (t,) in d.execute(text("select table_name from information_schema.columns where column_name='org_key' and table_schema='public'")).all():
            n = d.execute(text(f'select count(*) from "{t}" where org_key=:o'), {"o": org}).scalar()
            if n: out[t] = n
    return out
os.environ["BILLING_SANDBOX_ORGS"] = "Gone Clinic|Kept Clinic"
a, b = _client("a@gone.test", "Gone Clinic", "admin"), _client("b@kept.test", "Kept Clinic", "admin")
for c in (a, b):
    r = c.post("/api/program/demo?dataset=office")
    assert r.status_code == 200, r.text[:500]
kept = real("Kept Clinic")
prev = adm.get("/api/admin/clinics/Gone Clinic/deletion-preview").json()
z = zipfile.ZipFile(io.BytesIO(adm.get("/api/admin/clinics/Gone Clinic/export").content))
r = adm.request("DELETE", "/api/admin/clinics/Gone Clinic", json={"confirm": "Gone Clinic"})
out = {"preview": json.dumps(prev), "export": z.namelist(), "delete": r.status_code, "rows": r.json()["certificate"]["rows"], "left": real("Gone Clinic"), "kept_same": real("Kept Clinic") == kept}
out["rename_open"] = adm.put("/api/admin/clinics/Kept Clinic/name", json={"name": "New Name"}).status_code
b.post("/api/program/period/complete")
out["rename"] = adm.put("/api/admin/clinics/Kept Clinic/name", json={"name": "New Name"}).status_code
out["old"], out["moved"] = real("Kept Clinic"), "workflow_events" in real("New Name")
with al.tenant("New Name") as db: out["audit"] = al.verify_audit(db, "New Name")["ok"]
print("RESULT" + json.dumps(out)); sys.stdout.flush(); os._exit(0)
'''


def _pg(cmd):
    return subprocess.run(["su", "postgres", "-c", cmd] if os.geteuid() == 0 else ["bash", "-c", cmd], capture_output=True, text=True, timeout=60)


def test_a_deleted_clinic_leaves_nothing_behind_on_postgres():
    if not BIN or not os.path.exists(os.path.join(BIN, "initdb")):
        pytest.skip("Postgres isn't installed here")
    d = tempfile.mkdtemp(prefix="wipe-")
    if os.geteuid() == 0:
        shutil.chown(d, "postgres")
    r = _pg(f"{BIN}/initdb -D {d}/data -A trust -U postgres >/dev/null && {BIN}/pg_ctl -D {d}/data -o '-p {PORT} -k {d} -c listen_addresses= -c timezone=UTC' -l {d}/log start >/dev/null")
    if r.returncode:
        pytest.skip(f"couldn't start Postgres: {r.stderr[:200]}")
    try:
        for _ in range(50):
            if _pg(f"{BIN}/pg_isready -h {d} -p {PORT}").returncode == 0:
                break
            time.sleep(0.2)
        _pg(f"{BIN}/psql -h {d} -p {PORT} -U postgres -c 'CREATE ROLE app LOGIN NOSUPERUSER NOBYPASSRLS' -c 'CREATE DATABASE althais OWNER app'")
        env = {**os.environ, "DATABASE_URL": f"postgresql+psycopg2://app@/althais?host={d}&port={PORT}", "SUPER": f"postgresql+psycopg2://postgres@/althais?host={d}&port={PORT}",
               "PYTHONPATH": str(ROOT), "PYTHONWARNINGS": "ignore"}
        p = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, env=env, capture_output=True, text=True, timeout=240)
        line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT")), "")
        assert line, p.stdout[-1500:] + p.stderr[-3000:]
        o = json.loads(line[6:])
    finally:
        _pg(f"{BIN}/pg_ctl -D {d}/data stop -m fast >/dev/null")
        shutil.rmtree(d, ignore_errors=True)
    assert o["delete"] == 200 and o["left"] == {} and o["kept_same"]
    assert o["rows"]["workflow_events"] > 2000 and "workflow_events" in o["preview"] and "tables/workflow_events.json" in o["export"]
    assert o["rename_open"] == 409 and o["rename"] == 200 and o["old"] == {} and o["moved"] and o["audit"]
