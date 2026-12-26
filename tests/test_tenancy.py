"""One clinic can never see another's records (tenancy.py), and nothing leaves for an AI service that isn't covered."""
import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

import ai_client
import auth
import deid
import main
import tenancy
from test_agent_rls import pg  # noqa: F401  a throwaway Postgres with an ordinary owner role

PW = "violet maple harbor 42"


def _join(org, email):
    c = TestClient(main.app)
    return c, c.post("/register", data={"email": email, "password": PW, "full_name": "Pat Test", "organization": org})


@pytest.mark.parametrize("like", ["{}.", "{},", "  {}", "{} !", "{}'"])
def test_a_name_that_would_share_records_is_refused(like):
    org, tag = f"Leak {uuid.uuid4().hex[:6]} Clinic", uuid.uuid4().hex[:6]
    a, r = _join(org, f"a-{tag}@example.com")
    assert r.status_code == 200
    assert a.post("/api/patients", json={"mrn": "M1", "name": "Doe, Jane", "dob": "1980-01-01"}).status_code == 200
    assert _join(like.format(org).upper(), f"b-{tag}@example.com")[1].status_code == 403
    solo, r = _join("", org.lower().replace(" ", ".", 1).replace(" ", "@") + ".example")
    assert r.status_code == 200 and solo.get("/api/patients").json() == []
    assert solo.post("/api/clinic/name", json={"name": like.format(org)}).status_code == 409


def test_every_account_has_a_key_of_its_own():
    ns = tenancy.namespace
    assert ns("Mesa Family Clinic") == "org_mesa_family_clinic"                # existing clinics keep theirs
    keys = [ns("", "a@x.com"), ns("", "b@x.com"), ns("诊所一"), ns("诊所二"), ns("Default"), ns("A x com")]
    assert len(set(keys)) == len(keys) and ns("user:a@x.com") == ns("", "A@x.com ")
    for bad in ("org_mesa", "__network__", "user:x@y.com", "(none)", "default", ns("", "a@x.com")[4:]):
        assert tenancy.reserved(bad), bad


def test_every_clinic_table_is_under_the_rule_or_listed():
    """A new table with an org_key gets the rule by itself; one without an org_key that holds a clinic's files must be added to CHILDREN."""
    t = auth.Base.metadata.tables
    assert set(tenancy.EXEMPT) <= set(t) and all(k in t and p in t for k, (_, p) in tenancy.CHILDREN.items())


def test_the_whole_app_on_postgres(pg):  # noqa: F811
    with pg.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS tenancy_app")
    url = pg.url.render_as_string(hide_password=False) + "&options=-csearch_path%3Dtenancy_app%20-ctimezone%3DUTC"
    env = {**{k: v for k, v in os.environ.items() if k not in ("K_SERVICE", "BILLING_SANDBOX_ORGS")}, "DATABASE_URL": url}
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "tenancy_pg.py")], capture_output=True, text=True, timeout=240, env=env)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout[-1500:] + r.stderr[-3000:]


def test_claude_is_only_called_through_google_on_a_live_server(monkeypatch):
    for k in ("CLAUDE_ON_VERTEX", "ALLOW_UNCOVERED_AI"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up")
    assert ai_client.claude_ready()                                            # a laptop with made-up data
    monkeypatch.setenv("K_SERVICE", "althais")
    assert not ai_client.claude_ready()
    with pytest.raises(ai_client.NotCovered):
        ai_client.anthropic_client().messages.create(model="x", max_tokens=1, messages=[])
    monkeypatch.setenv("CLAUDE_ON_VERTEX", "1")
    assert ai_client.claude_ready()


def test_the_scrubber_takes_out_what_it_used_to_miss_and_keeps_the_medicine():
    t = ("Mark is a 45-year-old man. He came with his wife Maria Lopez and son Luis. Call 4325550188. SSN 123456789. Pain since March 3. On 3/14 Maria drove Mark in. "
         "Mother: Diabetes. Father Died of MI. Strength 5/5, pain 8/10, murmur 2/6. NDC 00093721410. May 3 times daily. Skin mark noted. CPT 99214. WBC 11.2.")
    s = deid.scrubber(t)
    out = s.scrub(t)
    for gone in ("Mark ", "Maria", "Lopez", "Luis", "4325550188", "123456789", "March 3", "3/14"):
        assert gone not in out, (gone, out)
    for kept in ("45-year-old", "Mother: Diabetes", "Father Died of MI", "5/5", "8/10", "2/6", "00093721410", "Skin mark", "99214", "11.2", "wife [RELATIVE]"):
        assert kept in out, (kept, out)
    assert s.restore("[PATIENT] and [RELATIVE]") == "Mark and Maria Lopez"
