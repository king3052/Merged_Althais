"""Oracle Health (Cerner) Millennium as a source for the AI employees, read-only (oracle_health.py does the reading).

    kind "oraclehealth", industry "healthcare", config {"org": <ops org key>, "tenant": "<uuid>", "group": "<group id>"}

A sync, which keeps its place in the connector's cursor (JSON):
    1. visits left over from the last sync ("pending") are read first, by ID;
    2. otherwise a Bulk Data export of the hospital's group is started (Encounter resources changed since "since"),
       or the one already running ("job") is checked. An export that isn't ready within a short wait is left running,
       and the next sync picks it up: a sync never holds a request open for long;
    3. each visit's charges, diagnoses and insurance are read and become the healthcare adapter's encounter and claim
       rows (healthcare_athena.rows_from: the same shape, no patient identity), and "since" moves to the export's
       transactionTime, so the next export only brings what changed.
Nothing is written to Oracle Health. Remittances (denials) don't come from this API; they come from the clinic's 835 files.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import List

from opsintel import connectors as cx

KIND = "oraclehealth"
FIRST_DAYS = 90          # a real hospital's first export reaches this far back; the shared sandbox exports everything


def _oh():
    import oracle_health
    return oracle_health


def _state(cursor: str) -> dict:
    try:
        d = json.loads(cursor) if cursor else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rows(claims: List[dict]) -> List[dict]:
    from opsintel.adapters import healthcare_athena as ha
    return ha.rows_from(claims, dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S"))


class OracleConnector(cx.Connector):
    """The hospital's visits and charges in Oracle Health Millennium (read-only)."""
    kind = KIND

    def describe(self) -> dict:
        return {"kind": self.kind, "access": "read", "simulated": False,
                "what": f"Visits, charges, diagnoses and insurance in Oracle Health (tenant {self.config.get('tenant') or '?'}, "
                        f"group {self.config.get('group') or '?'})."}

    def fetch(self, cursor: str) -> cx.Batch:
        oh = _oh()
        tenant, group = str(self.config.get("tenant") or ""), str(self.config.get("group") or "")
        if not group:
            raise cx.ConnectorError("This connector doesn't have an Oracle Health group ID.")
        gaps = oh.missing()
        if gaps:
            raise cx.ConnectorError("Oracle Health isn't switched on for this server yet: " + ", ".join(gaps) + " not set.")
        st = _state(cursor)
        try:
            client = oh.Client(tenant)
            if st.get("pending"):                              # 1. leftover visits from the last sync
                encs = oh.encounters_by_id(client, [str(x) for x in st["pending"]])
                claims, notes, left = oh.visit_claims(client, encs)
                st["pending"] = left
                return cx.Batch(rows=_rows(claims), cursor=json.dumps(st), notes=notes)
            if not st.get("job"):                              # 2. start an export, or check the one running
                since = st.get("since") or ("" if tenant == oh.SANDBOX_TENANT else _iso(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=FIRST_DAYS)))
                st["job"] = oh.start_export(client, group, since)
            try:
                manifest = oh.poll_export(client, st["job"])
            except oh.ExportGone as e:
                st.pop("job", None)
                return cx.Batch(rows=[], cursor=json.dumps(st), notes=[str(e)])
            if manifest is None:
                return cx.Batch(rows=[], cursor=json.dumps(st), notes=["Oracle Health is still preparing the export. The next sync reads it."])
            encs = oh.read_export(client, manifest)
            claims, notes, left = oh.visit_claims(client, encs)  # 3. each visit's details
            oh.finish_export(client, st["job"])
            st = {"since": str(manifest.get("transactionTime") or _iso(dt.datetime.now(dt.timezone.utc))), "pending": left}
            return cx.Batch(rows=_rows(claims), cursor=json.dumps(st), notes=[f"The export had {len(encs)} visits."] + notes)
        except oh.OracleError as e:
            raise cx.ConnectorError(str(e))

    def check(self) -> dict:
        oh = _oh()
        gaps = oh.missing()
        if gaps:
            return {"ok": False, "text": "Not switched on yet: " + ", ".join(gaps) + " not set on the server."}
        try:
            oh.read_token(str(self.config.get("tenant") or ""), force=True)
            oh.bulk_token(str(self.config.get("tenant") or ""), force=True)
        except oh.OracleError as e:
            return {"ok": False, "text": str(e)}
        return {"ok": True, "text": "Signed in to Oracle Health (both apps). Reads visits, charges, diagnoses and insurance (read-only)."}


cx.KINDS.setdefault(KIND, OracleConnector)


def connect(db, org: str, user, tenant: str = "", group: str = ""):
    """The hospital's Oracle Health visits as a healthcare connector: one per clinic, created on first use, then synced
    and handed to the engine. A different tenant or group points the existing connector at it and starts over."""
    from sqlalchemy import select
    from opsintel import engine, ingest
    from opsintel import models as m
    oh = _oh()
    row = db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.kind == KIND))
    saved = m.unseal(row.config, {}) if row is not None else {}
    tenant = str(tenant or saved.get("tenant") or oh.SANDBOX_TENANT).strip()
    group = str(group or saved.get("group") or "").strip()
    oh.base_url(tenant)                                       # raises OracleError on a malformed tenant
    if not group:
        raise ValueError("Enter the Oracle Health group ID the hospital set up for Althais.")
    cfg = {"org": org, "tenant": tenant, "group": group}
    if row is not None and (saved.get("tenant"), saved.get("group")) != (tenant, group):
        row.config, row.cursor = m.seal(cfg), ""             # a different hospital or group: start from the beginning
        db.commit()
    if row is None:
        row = ingest.create_connector(db, org, name="Oracle Health visits", kind=KIND, industry="healthcare",
                                      config=cfg, actor=user.email, simulated=False)
    run = ingest.sync(db, org, row, user.email)
    engine.tick(db, org)
    return row, run
