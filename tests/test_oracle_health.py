"""Oracle Health (Cerner) as a read-only source for the AI employees. Oracle is faked at the HTTP layer (no network);
the shapes and refusals are the ones seen on Oracle's shared sandbox (tenant ec2458f2-...)."""
import json
import types
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

import agent_loop as al
import oracle_health as oh
from opsintel import ingest
from opsintel import models as m
from opsintel.adapters import healthcare_oracle as ho

TEN = oh.SANDBOX_TENANT
BASE = f"https://fhir-ehr-code.cerner.com/r4/{TEN}"
TOKEN_URL = f"https://authorization.cerner.com/tenants/{TEN}/hosts/fhir-ehr-code.cerner.com/protocols/oauth2/profiles/smart-v1/token"
GROUP = "11ec-d16a-b40370f8-9d31-577f11a339c5"
JOB = "https://fhir-ehr-code.cerner.com/bulk-export/jobs/job-1"
FILE = "https://fhir-ehr-code.cerner.com/bulk-export/files/enc-1.ndjson"
CPT = "http://www.ama-assn.org/go/cpt"


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


def _pem(bits=2048):
    k = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    return k, k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


@pytest.fixture
def env(monkeypatch):
    key, pem = _pem()
    for k, v in {"ORACLE_CLIENT_ID": "read-client", "ORACLE_CLIENT_SECRET": "read-secret", "ORACLE_BULK_CLIENT_ID": "bulk-client\n",
                 "ORACLE_JWT_PRIVATE_KEY": pem}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ORACLE_FHIR_HOST", raising=False)
    monkeypatch.delenv("ORACLE_BULK_SCOPE", raising=False)
    oh._tokens.clear()
    monkeypatch.setattr(oh.time, "sleep", lambda s: None)
    return key


def encounter(eid, status="finished", start="2026-11-19T14:00:00Z"):
    return {"resourceType": "Encounter", "id": eid, "status": status, "period": {"start": start},
            "subject": {"reference": "Patient/12724066", "display": "SMART, NANCY"},
            "participant": [{"individual": {"reference": "Practitioner/593923", "display": "Cerner Test, Physician"}}]}


def charges(eid):
    if eid == "E-nocharge":
        return []
    return [
        {"resourceType": "ChargeItem", "id": f"c1-{eid}", "status": "billable", "subject": {"display": "SMART, NANCY"},
         "code": {"coding": [{"system": "https://fhir.cerner.com/ec2458f2/chargeitem-cdm", "code": "1234"}, {"system": CPT, "code": "99214"}]},
         "extension": [{"url": "https://fhir-ext.cerner.com/r4/StructureDefinition/bill-code-modifier",
                        "valueCodeableConcept": {"coding": [{"code": "25"}]}}],
         "priceOverride": {"value": 210.0, "currency": "USD"}, "quantity": {"value": 1}},
        {"resourceType": "ChargeItem", "id": f"c2-{eid}", "status": "billed", "code": {"coding": [{"system": CPT, "code": "12002"}]},
         "priceOverride": {"value": 160.0}},
        {"resourceType": "ChargeItem", "id": f"c3-{eid}", "status": "aborted", "code": {"coding": [{"system": CPT, "code": "99999"}]},
         "priceOverride": {"value": 999.0}},
    ]


CONDITIONS = [
    {"resourceType": "Condition", "code": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "S61.411A"}, {"system": "http://snomed.info/sct", "code": "1"}]}},
    {"resourceType": "Condition", "verificationStatus": {"coding": [{"code": "entered-in-error"}]},
     "code": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "Z99.9"}]}},
]


class Fake:
    """Oracle Health over HTTP. Records every call."""

    def __init__(self, encounters, ready_after=1, coverage=None, location=JOB):
        self.encounters, self.ready_after, self.polls, self.calls = encounters, ready_after, 0, []
        self.coverage = coverage if coverage is not None else [{"resourceType": "Coverage", "status": "active", "order": 1,
                                                               "payor": [{"reference": "Organization/1", "display": "AETNA"}]}]
        self.location, self.export_params, self.deleted, self.posts = location, None, False, []

    @staticmethod
    def resp(status=200, body=None, headers=None, text=None):
        r = types.SimpleNamespace(status_code=status, headers={"content-type": "application/json", **(headers or {})})
        r.json = (lambda: body) if text is None else (lambda: (_ for _ in ()).throw(ValueError()))
        r.text = text if text is not None else json.dumps(body)
        return r

    def bundle(self, res, nxt=None):
        return self.resp(200, {"resourceType": "Bundle", "entry": [{"resource": r} for r in res],
                               "link": ([{"relation": "next", "url": nxt}] if nxt else [])})

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params, headers))
        if url.endswith("/.well-known/smart-configuration"):
            return self.resp(200, {"token_endpoint": TOKEN_URL})
        assert headers and headers.get("Authorization", "").startswith("Bearer "), url
        if url.endswith(f"/Group/{GROUP}/$export"):
            self.export_params = params
            assert headers.get("Prefer") == "respond-async"
            return self.resp(202, None, {"Content-Location": self.location})
        if url == JOB:
            self.polls += 1
            if self.polls < self.ready_after:
                return self.resp(202, None, {"Retry-After": "2", "X-Progress": "running"})
            return self.resp(200, {"transactionTime": "2026-12-18T06:00:00Z", "requiresAccessToken": True,
                                   "output": [{"type": "Encounter", "url": FILE}], "error": []})
        if url == FILE:
            return self.resp(200, text="\n".join(json.dumps(e) for e in self.encounters) + "\n")
        if url == f"{BASE}/ChargeItem":
            return self.bundle(charges(params["context"].split("/", 1)[1]))
        if url == f"{BASE}/Condition":
            return self.bundle(CONDITIONS)
        if url == f"{BASE}/Coverage":
            return self.bundle(self.coverage)
        if url == f"{BASE}/Encounter":
            ids = params["_id"].split(",")
            return self.bundle([encounter(i) for i in ids])
        raise AssertionError("unexpected GET " + url)

    def post(self, url, data=None, auth=None, headers=None, timeout=None):
        assert url == TOKEN_URL
        self.posts.append((data, auth))
        return self.resp(200, {"access_token": "tok-" + ("bulk" if "client_assertion" in data else "read"), "expires_in": 570})

    def delete(self, url, headers=None, timeout=None):
        assert url == JOB
        self.deleted = True
        return self.resp(202, None)


@pytest.fixture
def fake(monkeypatch, env):
    f = Fake([encounter("E1"), encounter("E2"), encounter("E-nocharge"), encounter("E-x", status="cancelled")])
    monkeypatch.setattr(oh.requests, "get", f.get)
    monkeypatch.setattr(oh.requests, "post", f.post)
    monkeypatch.setattr(oh.requests, "delete", f.delete)
    return f


# ---- the signing key and the public key page ----------------------------------------------------------------------

def test_jwks_publishes_only_the_public_key_and_a_stable_thumbprint(env):
    from fastapi.testclient import TestClient
    import main
    r = TestClient(main.app).get(oh.JWKS_PATH)
    assert r.status_code == 200 and r.headers["cache-control"].startswith("public")
    k = r.json()["keys"][0]
    assert set(k) == {"kty", "use", "alg", "kid", "n", "e"} and k["alg"] == "RS384"          # no private parts
    assert k["kid"] == oh.public_jwk()["kid"]
    pub = env.public_key().public_numbers()
    assert int.from_bytes(__import__("base64").urlsafe_b64decode(k["n"] + "=" * (-len(k["n"]) % 4)), "big") == pub.n


def test_jwks_is_404_without_a_key(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.delenv("ORACLE_JWT_PRIVATE_KEY", raising=False)
    assert TestClient(main.app).get(oh.JWKS_PATH).status_code == 404


def test_weak_or_unreadable_keys_are_refused(monkeypatch):
    monkeypatch.setenv("ORACLE_JWT_PRIVATE_KEY", "not a key")
    with pytest.raises(oh.OracleError):
        oh.public_jwk()
    _, small = _pem(1024)
    monkeypatch.setenv("ORACLE_JWT_PRIVATE_KEY", small)
    with pytest.raises(oh.OracleError):
        oh.public_jwk()


def test_client_assertion_is_a_valid_rs384_jwt_for_the_token_endpoint(env):
    tok = oh.client_assertion(TOKEN_URL)
    assert jwt.get_unverified_header(tok)["kid"] == oh.public_jwk()["kid"]
    claims = jwt.decode(tok, env.public_key(), algorithms=["RS384"], audience=TOKEN_URL)
    assert claims["iss"] == claims["sub"] == "bulk-client" and claims["exp"] - claims["iat"] <= 300 and claims["jti"]


# ---- sign-in ---------------------------------------------------------------------------------------------------------

def test_read_sign_in_uses_basic_auth_and_smart_v2_scopes_and_bulk_uses_the_signed_key(fake):
    oh.read_token(TEN)
    oh.bulk_token(TEN)
    (read_data, read_auth), (bulk_data, bulk_auth) = fake.posts
    assert read_auth == ("read-client", "read-secret") and read_data["scope"] == oh.READ_SCOPE and ".rs" in read_data["scope"]
    assert ".read" not in read_data["scope"]                         # the v1 form gets invalid_scope (verified on the sandbox)
    assert bulk_auth is None and bulk_data["client_assertion_type"].endswith("jwt-bearer") and bulk_data["client_assertion"]
    assert bulk_data["scope"] == "system/Encounter.r"                # the scope Oracle granted the Bulk Data app (verified)
    assert jwt.decode(bulk_data["client_assertion"], options={"verify_signature": False})["iss"] == "bulk-client"   # pasted newline stripped
    oh.read_token(TEN)
    assert len(fake.posts) == 2                                       # cached until shortly before it expires


def test_a_refused_sign_in_says_why(monkeypatch, env):
    monkeypatch.setattr(oh.requests, "get", lambda *a, **k: Fake.resp(404, {}))
    monkeypatch.setattr(oh.requests, "post", lambda *a, **k: Fake.resp(400, {"error": "invalid_scope", "error_description": "empty scopes"}))
    with pytest.raises(oh.OracleError, match="invalid_scope"):
        oh.read_token(TEN, force=True)


def test_token_never_goes_to_a_non_oracle_address(env):
    assert oh.trusted(JOB) and oh.trusted("https://fhir-ehr.cerner.com/r4/x") and oh.trusted("https://x.oraclecloud.com/f")
    for bad in ("http://fhir-ehr-code.cerner.com/x", "https://evil.example.com/cerner.com", "https://cerner.com.evil.io/x", "ftp://a.cerner.com"):
        assert not oh.trusted(bad), bad
    with pytest.raises(oh.OracleError, match="isn't an Oracle server"):
        oh.Client(TEN)._get("https://evil.example.com/steal")


def test_malformed_tenant_and_group_are_refused(env):
    with pytest.raises(oh.OracleError):
        oh.base_url("../../x")
    with pytest.raises(oh.OracleError):
        oh.start_export(oh.Client(TEN), "a/../b", "")


# ---- one visit -> a claim, with no patient identity ------------------------------------------------------------------

def test_visit_becomes_a_claim_without_patient_identity():
    c = oh.to_claim(encounter("E1"), charges("E1"), CONDITIONS, [{"payor": [{"reference": "Organization/1", "display": "AETNA"}]}])
    assert c["claim_id"] == "OH-E1" and c["dos"] == "2026-11-19" and c["provider"] == "Cerner Test, Physician"
    assert c["cpt"] == ["99214", "12002"] and c["modifiers"] == ["25"] and c["amount"] == 370.0    # aborted charge left out
    assert c["icd"] == ["S61.411A"]                                                                 # entered-in-error and SNOMED left out
    assert c["payer"] == "AETNA" and c["status"] == "billed"
    assert "NANCY" not in json.dumps(c) and "12724066" not in json.dumps(c)


def test_self_pay_never_reads_the_patients_name_as_payer():
    for ref in ("Patient/12724066", "RelatedPerson/9"):
        assert oh.payer([{"payor": [{"reference": ref, "display": "SMART, NANCY"}]}]) == "Self pay"
    assert oh.payer([{"status": "cancelled", "payor": [{"display": "OLD"}]}, {"status": "active", "order": 1, "payor": [{"display": "BCBS"}]}]) == "BCBS"


def test_modifiers_are_read_tolerantly_and_junk_is_dropped():
    ch = {"extension": [{"url": "x/modifier", "valueCoding": {"code": "rt"}},
                        {"url": "outer", "extension": [{"url": "procedure-modifier", "valueString": "59"}]},
                        {"url": "modifier", "valueString": "not-a-modifier"}]}
    assert oh._modifiers(ch) == ["RT", "59"]


# ---- the connector: export, poll, details, bookmark ---------------------------------------------------------------------

def test_first_sync_exports_the_group_reads_each_visit_and_bookmarks_the_export_time(fake):
    conn = ho.OracleConnector({"org": "o", "tenant": TEN, "group": GROUP})
    b = conn.fetch("")
    assert fake.export_params == {"_type": "Encounter"}             # the shared sandbox: everything on the first export
    claims = {r["claim_id"]: r for r in b.rows if r["_table"] == "claims"}
    assert set(claims) == {"OH-E1", "OH-E2"}                         # no-charge and cancelled visits left out
    assert claims["OH-E1"]["codes"] == "99214-25|12002" and claims["OH-E1"]["charge"] == "370.00" and claims["OH-E1"]["submitted_at"] == ""
    assert "NANCY" not in json.dumps(b.rows)
    assert json.loads(b.cursor) == {"since": "2026-12-18T06:00:00Z", "pending": []}
    assert fake.deleted
    assert not any(u.endswith("/Patient") or "/Patient/" in u for u, _, _ in fake.calls)   # never reads patients


def test_next_sync_only_asks_for_what_changed(fake):
    conn = ho.OracleConnector({"org": "o", "tenant": TEN, "group": GROUP})
    conn.fetch(json.dumps({"since": "2026-12-18T06:00:00Z", "pending": []}))
    assert fake.export_params == {"_type": "Encounter", "_since": "2026-12-18T06:00:00Z"}


def test_a_slow_export_is_left_running_and_picked_up_next_time(fake, monkeypatch):
    monkeypatch.setattr(oh, "POLL_SECONDS", 0)
    fake.ready_after = 99
    conn = ho.OracleConnector({"org": "o", "tenant": TEN, "group": GROUP})
    b = conn.fetch("")
    assert b.rows == [] and json.loads(b.cursor)["job"] == JOB and "still preparing" in b.notes[0]
    fake.ready_after = 0
    started = fake.export_params
    fake.export_params = None
    b2 = conn.fetch(b.cursor)
    assert fake.export_params is None and {r["claim_id"] for r in b2.rows if r["_table"] == "claims"} == {"OH-E1", "OH-E2"}
    assert started == {"_type": "Encounter"}


def test_an_expired_export_starts_over(fake, monkeypatch):
    orig = fake.get

    def gone(url, **k):
        return Fake.resp(404, {}) if url == JOB else orig(url, **k)
    monkeypatch.setattr(oh.requests, "get", gone)
    b = ho.OracleConnector({"org": "o", "tenant": TEN, "group": GROUP}).fetch(json.dumps({"job": JOB, "since": "2026-12-01T00:00:00Z"}))
    st = json.loads(b.cursor)
    assert "job" not in st and st["since"] == "2026-12-01T00:00:00Z" and "expired" in b.notes[0]


def test_visits_beyond_one_syncs_limit_carry_over(fake, monkeypatch):
    monkeypatch.setattr(oh, "MAX_VISITS", 1)
    conn = ho.OracleConnector({"org": "o", "tenant": TEN, "group": GROUP})
    b = conn.fetch("")
    st = json.loads(b.cursor)
    assert st["pending"] == ["E2", "E-nocharge"] and {r["claim_id"] for r in b.rows if r["_table"] == "claims"} == {"OH-E1"}
    b2 = conn.fetch(b.cursor)
    assert {r["claim_id"] for r in b2.rows if r["_table"] == "claims"} == {"OH-E2"}
    assert json.loads(b2.cursor)["pending"] == ["E-nocharge"]
    assert any(u.endswith("/Encounter") and p and p.get("_id") == "E2,E-nocharge" for u, p, _ in fake.calls)


def test_an_export_url_outside_oracle_is_not_followed(fake):
    fake.location = "https://evil.example.com/jobs/1"
    with pytest.raises(Exception, match="isn't an Oracle server"):
        ho.OracleConnector({"org": "o", "tenant": TEN, "group": GROUP}).fetch("")


def test_not_switched_on_says_what_is_missing(monkeypatch):
    for k in ("ORACLE_CLIENT_ID", "ORACLE_CLIENT_SECRET", "ORACLE_BULK_CLIENT_ID", "ORACLE_JWT_PRIVATE_KEY"):
        monkeypatch.delenv(k, raising=False)
    from opsintel import connectors as cx
    with pytest.raises(cx.ConnectorError, match="ORACLE_BULK_CLIENT_ID"):
        ho.OracleConnector({"org": "o", "tenant": TEN, "group": GROUP}).fetch("")


# ---- into the agents' graph, per clinic -----------------------------------------------------------------------------------

def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def test_connect_puts_the_visits_in_the_graph(fake):
    org = "org_oracle_" + uuid.uuid4().hex[:8]
    user = types.SimpleNamespace(email="admin@example.test", organization=org)
    with _db(org) as db:
        row, run = ho.connect(db, org, user, "", GROUP)
        db.commit()
        assert run.status in ("ok", "partial"), run.error
        assert run.received == 4                                       # 2 visits x (encounter + claim)
        assert m.unseal(row.config, {}) == {"org": org, "tenant": TEN, "group": GROUP}
        assert db.scalars(select(m.OpsEntity).where(m.OpsEntity.org_key == org)).all()
        row2, run2 = ho.connect(db, org, user)                         # sync again: same connector, from the bookmark
        assert row2.id == row.id and run2.status in ("ok", "partial") and fake.export_params.get("_since") == "2026-12-18T06:00:00Z"


def test_connect_needs_a_group_and_refuses_another_clinics_connector(env):
    user = types.SimpleNamespace(email="a@b.c", organization="org_y")
    with _db("org_y") as db:
        with pytest.raises(ValueError):
            ho.connect(db, "org_y", user, "", "")
        with pytest.raises(PermissionError):
            ingest.create_connector(db, "org_y", name="x", kind="oraclehealth", industry="healthcare",
                                    config={"org": "org_z", "tenant": TEN, "group": GROUP}, actor="a@b.c")


# ---- over HTTP, as the Integrations button calls it -----------------------------------------------------------------------

def test_endpoint_connects_for_admins_only_and_reports_bad_input(fake):
    from tests.test_opsintel_api import _client
    tag = uuid.uuid4().hex[:6]
    admin = _client(f"oh-admin-{tag}@example.test", f"Oracle Clinic {tag}", "admin")
    biller = _client(f"oh-biller-{tag}@example.test", f"Oracle Clinic {tag}", "biller")
    assert biller.post("/api/ops/oraclehealth", json={"group": GROUP}).status_code == 403
    r = admin.post("/api/ops/oraclehealth", json={"group": "bad/group"})
    assert r.status_code == 200 and r.json()["run"]["status"] == "failed" and "unexpected characters" in r.json()["run"]["error"]
    r = admin.post("/api/ops/oraclehealth", json={"group": GROUP, "tenant": "not-a-tenant"})
    assert r.status_code == 400 and "tenant" in r.json()["error"]
    r = admin.post("/api/ops/oraclehealth", json={"group": GROUP})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["run"]["status"] in ("ok", "partial") and j["run"]["received"] == 4 and j["connector"]["kind"] == "oraclehealth"
    assert "read-secret" not in r.text and "PRIVATE" not in r.text
