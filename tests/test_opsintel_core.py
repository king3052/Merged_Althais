"""opsintel engines without HTTP: connectors, normalization, ingest (provenance, idempotency, sealing), discovery
(finds what was planted, invents nothing), and the core's independence from any one industry."""
import ast
import hashlib
import hmac
import json
import os
import sqlite3

import pytest
from sqlalchemy import select

from opsintel import connectors as cx
from opsintel import discovery, ingest, migrations, registry, roi, synthetic
from opsintel import graph as gr
from opsintel import models as m
from opsintel.types import AgentTemplate, Finding, ImpactEstimate

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _view(industry, plant=True):
    b = cx.CsvConnector({"tables": synthetic.GENERATORS[industry](plant=plant)}).fetch("")
    recs, bad = registry.get(industry).normalize(b.rows)
    assert bad == []
    g = gr.GraphView("org_test", industry)
    for r in recs:
        if r.kind == "entity":
            g.add_entity(r.etype, r.ext_id, r.attrs)
        elif r.kind == "relation":
            g.add_relation(r.etype, (r.src_type, r.src_ext_id), (r.dst_type, r.dst_ext_id))
        else:
            g.add_event(r.etype, (r.entity_type, r.entity_ext_id), r.at, r.attrs)
    return g


# ── the core knows no industry ─────────────────────────────────────────────────────────────────────────────────

CORE = ["types.py", "models.py", "migrations.py", "connectors.py", "ingest.py", "graph.py", "discovery.py", "roi.py", "registry.py", "api.py",
        "engine.py", "jobs.py", "autonomy.py", "development.py", "modeling.py", "execution.py", "chat.py", "views.py", "workforce.py", "ml.py", "platform.py"]


@pytest.mark.parametrize("fname", CORE)
def test_core_has_no_industry_imports(fname):
    tree = ast.parse(open(os.path.join(HERE, "opsintel", fname)).read())
    banned = {"services", "lost_money", "precheck", "money_checks", "opsintel.adapters.healthcare", "opsintel.adapters.aerospace"}
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        for n in names:
            if fname == "api.py" and n == "lost_money":      # lost_money.STYLE is the app's shared stylesheet, nothing more
                continue
            assert n not in banned and not n.startswith("opsintel.adapters"), f"{fname} imports {n}"


# ── discovery: what was planted, and nothing on clean data ─────────────────────────────────────────────────────

def test_healthcare_finds_the_planted_problems():
    fs = discovery.find(_view("healthcare"))
    rules = {f.rule for f in fs}
    assert rules == set(synthetic.PLANTED["healthcare"])
    miss = next(f for f in fs if f.rule == "missing_billable_service")
    assert miss.title.startswith("87880") and miss.frequency == 8 and miss.status == "verified"
    assert miss.impact.dollars > 0 and miss.impact.inputs["median_paid"] > 0 and miss.impact.basis == "estimated"
    bundle = next(f for f in fs if f.rule == "recurring_preventable_denial" and "reason 97" in f.title)
    assert "no modifier 25" in bundle.cause
    assert bundle.agent_template == "claim_precheck"
    outlier = next(f for f in fs if f.rule == "provider_denial_outlier")
    assert outlier.status == "hypothesis" and "Okafor" in outlier.title and outlier.impact.dollars == 0   # not double-counted


def test_aerospace_uses_the_same_core():
    fs = discovery.find(_view("aerospace"))
    assert {f.rule for f in fs} == set(synthetic.PLANTED["aerospace"])
    sup = next(f for f in fs if f.rule == "recurring_supplier_defect")
    assert sup.frequency == 6 and sup.impact.basis == "observed" and sup.agent_template == "supplier_quality_agent"
    insp = next(f for f in fs if f.rule == "closed_without_inspection")
    assert insp.frequency == 5 and insp.impact.dollars == 0          # no data ties it to cost, so no dollars
    st = next(f for f in fs if f.rule == "station_cycle_time_outlier")
    assert st.status == "hypothesis" and "HEAT-TREAT-2" in st.title and st.impact.dollars == 0 and st.impact.hours > 0


@pytest.mark.parametrize("industry", ["healthcare", "aerospace"])
def test_clean_data_gives_no_findings(industry):
    assert discovery.find(_view(industry, plant=False)) == []


def test_no_rate_no_dollars():
    assert roi.typical([100, 120]) is None              # two examples aren't "typical"
    assert roi.typical([100, 120, 0, 130]) == 120


def test_every_finding_is_evidence_backed_and_ranked():
    fs = discovery.find(_view("healthcare")) + discovery.find(_view("aerospace"))
    for f in fs:
        assert f.evidence and f.impact.method and f.cause and f.intervention
        assert f.agent_template in registry.all_templates()
    scores = [roi.rank_score(f) for f in discovery.find(_view("healthcare"))]
    assert scores == sorted(scores, reverse=True)


def test_types_refuse_unsupported_claims():
    with pytest.raises(ValueError):
        Finding(rule="x", title="x", status="verified", cause="x", frequency=1, confidence=0.5, evidence=[], impact=ImpactEstimate(), intervention="x")
    with pytest.raises(ValueError):
        Finding(rule="x", title="x", status="certain", cause="x", frequency=1, confidence=0.5, evidence=["a:1"], impact=ImpactEstimate(), intervention="x")
    t = registry.all_templates()["claim_precheck"].model_dump()
    t["requires_approval"] = False
    with pytest.raises(ValueError):
        AgentTemplate(**t)


# ── connectors ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_csv_incremental_cursor():
    cfg = {"tables": {"t": "id,updated_at\n1,2026-01-01\n2,2026-01-05\n"}, "cursor_fields": {"t": "updated_at"}}
    b1 = cx.CsvConnector(cfg).fetch("")
    assert len(b1.rows) == 2 and json.loads(b1.cursor) == {"t": "2026-01-05"}
    cfg["tables"]["t"] += "3,2026-01-09\n"
    b2 = cx.CsvConnector(cfg).fetch(b1.cursor)
    assert [r["id"] for r in b2.rows] == ["3"]


def test_rest_get_only_and_simulated_label():
    seen = []
    c = cx.RestConnector({"base_url": "https://api.example.test", "endpoints": {"orders": "/orders"}, "cursor_fields": {"orders": "id"}},
                         http_get=lambda url, h: seen.append(url) or [{"id": 5}, {"id": 7}])
    b = c.fetch("")
    assert seen == ["https://api.example.test/orders"] and json.loads(b.cursor) == {"orders": "7"}
    c.fetch(b.cursor)
    assert seen[-1].endswith("/orders?since=7")
    sim = cx.RestConnector({"simulated": True, "fixtures": {"orders": [{"id": 1}]}})
    assert sim.simulated and sim.fetch("").notes
    with pytest.raises(cx.ConnectorError):
        cx.RestConnector._urllib_get("http://insecure.example", {})


def test_database_connector_is_read_only(tmp_path):
    src = tmp_path / "source.db"
    con = sqlite3.connect(src)
    con.execute("CREATE TABLE orders (id INTEGER, updated TEXT)")
    con.executemany("INSERT INTO orders VALUES (?, ?)", [(1, "a"), (2, "b")])
    con.commit()
    con.close()
    c = cx.DatabaseConnector({"tables": {"orders": ["id"]}, "cursor_fields": {"orders": "updated"}}, url=f"sqlite:///{src}")
    b = c.fetch("")
    assert [r["id"] for r in b.rows] == ["1", "2"]
    eng = c._engine()
    with pytest.raises(Exception):                       # the connection itself refuses writes
        with eng.begin() as conn:
            from sqlalchemy import text
            conn.execute(text("DELETE FROM orders"))
    eng.dispose()
    with pytest.raises(cx.ConnectorError):               # identifiers are validated: no SQL from outside
        list(cx.DatabaseConnector({"tables": {"orders; DROP TABLE x": ["id"]}}, url=f"sqlite:///{src}")._queries({}))
    with pytest.raises(cx.ConnectorError):               # never Althais's own database
        cx.DatabaseConnector({"tables": {"users": ["id"]}}, url=os.environ["DATABASE_URL"]).fetch("")


def test_webhook_signature():
    w = cx.WebhookConnector({"secret": "s3cret"})
    body = b'{"records":[]}'
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert w.verify(body, good) and not w.verify(body, "sha256=00") and not w.verify(body + b" ", good)
    with pytest.raises(cx.ConnectorError):
        w.accept([{"no_table": 1}])


def test_every_connector_is_read_only():
    for k, cls in cx.KINDS.items():
        assert cls.access == "read"
        assert not any(n.startswith(("write", "update", "delete", "post")) for n in dir(cls)), k


# ── ingest: provenance, idempotency, sealing, isolation ────────────────────────────────────────────────────────

def _fresh(db, org):
    for t in (m.OpsFinding, m.OpsRelation, m.OpsEvent, m.OpsEntity, m.OpsSyncRun, m.OpsConnector):
        db.query(t).filter(t.org_key == org).delete()
    db.commit()


def test_ingest_is_idempotent_sealed_and_traceable():
    import auth
    migrations.migrate()
    org = "org_core_test"
    with auth.SessionLocal() as db:
        _fresh(db, org)
        row = ingest.create_connector(db, org, name="SYNTHETIC hc", kind="csv", industry="healthcare", actor="t@example.test", synthetic=True,
                                      config={"tables": synthetic.healthcare(), "cursor_fields": synthetic.CURSORS["healthcare"]})
        r1 = ingest.sync(db, org, row, "t@example.test")
        assert r1.status == "ok" and r1.created > 0 and r1.rejected == 0
        r2 = ingest.sync(db, org, row, "t@example.test")            # cursor: nothing new
        assert r2.status == "ok" and r2.created == 0 and r2.received == 0
        row.cursor = ""                                             # even replaying everything changes nothing
        db.commit()
        r3 = ingest.sync(db, org, row, "t@example.test")
        assert r3.created == 0 and r3.updated == 0 and r3.unchanged == r1.created
        e = db.scalar(select(m.OpsEntity).where(m.OpsEntity.org_key == org, m.OpsEntity.etype == "encounter"))
        assert e.connector_id == row.id and e.source_run_id == r1.id and len(e.record_hash) == 64 and e.synthetic == 1
        attrs = m.unseal(e.attrs)
        assert "patient_name" not in attrs and "dob" not in attrs and "mrn" not in attrs
        rel = db.scalar(select(m.OpsRelation).where(m.OpsRelation.org_key == org, m.OpsRelation.rtype == "billed_as"))
        assert rel.method == "key_match" and "encounter_id" in rel.evidence
    raw = open(auth.DATABASE_URL[len("sqlite:///"):], "rb").read()
    assert b"SYNTHETIC PATIENT" not in raw and b"Rapid strep test performed" not in raw   # names dropped; notes sealed


def test_discovery_run_is_stored_once_and_scoped():
    import auth
    org, other = "org_core_test", "org_core_other"
    with auth.SessionLocal() as db:
        _fresh(db, other)
        s1 = discovery.run(db, org, "t@example.test")
        assert s1["new"] == 5 and s1["industries"] == {"healthcare": 5}   # the five planted kinds (eligibility added)
        s2 = discovery.run(db, org, "t@example.test")
        assert s2["new"] == 0 and s2["updated"] == 5
        assert discovery.run(db, other, "t@example.test")["new"] == 0          # another org sees none of it
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.rule == "missing_billable_service"))
        with pytest.raises(LookupError):
            discovery.decide(db, other, f.id, "dismissed", "x")
        row = db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org))
        with pytest.raises(PermissionError):
            ingest.sync(db, other, row, "x")


def test_bad_rows_are_reported_not_stored():
    recs, bad = registry.get("healthcare").normalize([{"_table": "claims", "codes": "99213"}, {"_table": "mystery"}])
    assert recs == [] and [i for i, _ in bad] == [0, 1]


def test_migrations_are_idempotent():
    import auth
    migrations.migrate()
    assert migrations.migrate() == []
    with auth.engine.begin() as c:
        assert migrations.applied(c) == [s[0] for s in migrations.STEPS]


def test_write_access_is_refused():
    import auth
    with auth.SessionLocal() as db, pytest.raises(PermissionError):
        ingest.create_connector(db, "org_core_test", name="w", kind="csv", industry="healthcare", config={"access": "write", "tables": {}}, actor="x")
