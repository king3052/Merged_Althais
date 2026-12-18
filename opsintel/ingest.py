"""Sync: connector -> industry adapter -> graph tables, with provenance on every row and health on every connector.

    sync(db, org, connector_row, actor)            pull connectors (csv, rest, database)
    receive(db, org, connector_row, rows, actor)   push connectors (webhook, extension)

Each normalized record gets a sha256 of its canonical form. An entity whose hash hasn't changed is left alone, an event
or relation that already exists isn't added twice, so syncing the same rows again changes nothing. Every row written
names the connector and the sync run it came from.
"""
from __future__ import annotations

import hashlib
import json
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al                           # the hash-chained audit log the agents already use
from opsintel import connectors as cx
from opsintel import models as m
from opsintel import registry
from opsintel.types import Record


def record_hash(r: Record) -> str:
    return hashlib.sha256(json.dumps(r.model_dump(), sort_keys=True, default=str).encode()).hexdigest()


def connector_of(row: m.OpsConnector) -> cx.Connector:
    registry.get(row.industry)                                # an adapter may bring its own connector kind (healthcare: "althais")
    return cx.build(row.kind, m.unseal(row.config))


def _audit(db: Session, org: str, actor: str, action: str, detail: str) -> None:
    al.audit(db, org, actor, action, detail=detail[:255])


def _store(db: Session, org: str, row: m.OpsConnector, run: m.OpsSyncRun, records: List[Record]) -> None:
    existing = {(e.etype, e.ext_id): e for e in db.scalars(select(m.OpsEntity).where(m.OpsEntity.org_key == org))}
    have_events = set(db.scalars(select(m.OpsEvent.record_hash).where(m.OpsEvent.org_key == org)))
    have_rel = {(r.rtype, r.src_type, r.src_ext_id, r.dst_type, r.dst_ext_id)
                for r in db.scalars(select(m.OpsRelation).where(m.OpsRelation.org_key == org))}
    for rec in records:
        h = record_hash(rec)
        if rec.kind == "entity":
            cur = existing.get((rec.etype, rec.ext_id))
            if cur is None:
                cur = m.OpsEntity(org_key=org, industry=row.industry, etype=rec.etype, ext_id=rec.ext_id[:128], attrs=m.seal(rec.attrs),
                                  record_hash=h, connector_id=row.id, source_run_id=run.id, synthetic=row.synthetic)
                db.add(cur)
                existing[(rec.etype, rec.ext_id)] = cur
                run.created += 1
            elif cur.record_hash == h:
                run.unchanged += 1
            else:
                cur.attrs, cur.record_hash, cur.connector_id, cur.source_run_id = m.seal(rec.attrs), h, row.id, run.id
                run.updated += 1
        elif rec.kind == "event":
            if h in have_events:
                run.unchanged += 1
                continue
            db.add(m.OpsEvent(org_key=org, etype=rec.etype, entity_type=rec.entity_type, entity_ext_id=rec.entity_ext_id[:128],
                              at=rec.at[:32], attrs=m.seal(rec.attrs), record_hash=h, connector_id=row.id, source_run_id=run.id))
            have_events.add(h)
            run.created += 1
        else:
            k = (rec.etype, rec.src_type, rec.src_ext_id, rec.dst_type, rec.dst_ext_id)
            if k in have_rel:
                run.unchanged += 1
                continue
            db.add(m.OpsRelation(org_key=org, rtype=rec.etype, src_type=rec.src_type, src_ext_id=rec.src_ext_id[:128],
                                 dst_type=rec.dst_type, dst_ext_id=rec.dst_ext_id[:128], method=rec.method,
                                 confidence=rec.confidence, evidence=rec.evidence[:255], connector_id=row.id, source_run_id=run.id))
            have_rel.add(k)
            run.created += 1


def _health(run: m.OpsSyncRun) -> str:
    if run.status == "failed":
        return "failing"
    if run.rejected and run.rejected >= max(1, run.received // 10):
        return "degraded"
    return "ok"


def _run(db: Session, org: str, row: m.OpsConnector, actor: str, batch_fn) -> m.OpsSyncRun:
    if row.org_key != org:                                    # never trust a connector id from outside
        raise PermissionError("That connector belongs to another organization.")
    if row.access != "read":
        raise PermissionError("Only read-only connectors can sync.")
    run = m.OpsSyncRun(org_key=org, connector_id=row.id, cursor_before=row.cursor or "")
    db.add(run)
    db.flush()
    try:
        batch: cx.Batch = batch_fn()
        run.received = len(batch.rows)
        records, rejected = registry.get(row.industry).normalize(batch.rows)
        run.rejected = len(rejected)
        sp = db.begin_nested()                                # all of this batch's rows, or none of them
        try:
            _store(db, org, row, run, records)
            sp.commit()
        except Exception:
            sp.rollback()
            run.created = run.updated = run.unchanged = 0
            raise
        if batch.cursor:
            row.cursor = batch.cursor
        run.cursor_after = row.cursor or ""
        run.status = "partial" if rejected else "ok"
        run.error = "; ".join(f"row {i + 1}: {why}" for i, why in rejected[:20])
        row.last_error = ""
    except (cx.ConnectorError, ValueError, KeyError) as e:
        run.status, run.error = "failed", str(e)[:2000]
        row.last_error = run.error
    except Exception as e:                                    # a source problem must not take the request down
        run.status, run.error = "failed", f"{type(e).__name__}: {str(e)[:300]}"
        row.last_error = run.error
    run.finished_at = m.now()
    row.last_sync_at = run.finished_at
    row.health = _health(run)
    _audit(db, org, actor, "ops_sync", f"connector {row.id} {row.kind}: {run.status}, +{run.created} ~{run.updated} ={run.unchanged} x{run.rejected}")
    db.commit()
    return run


def sync(db: Session, org: str, row: m.OpsConnector, actor: str) -> m.OpsSyncRun:
    conn = connector_of(row)
    if conn.push:
        raise cx.ConnectorError(f"A {row.kind} connector receives records; there's nothing to pull.")
    cursor = row.cursor or ""
    return _run(db, org, row, actor, lambda: conn.fetch(cursor))


def receive(db: Session, org: str, row: m.OpsConnector, rows: List[dict], actor: str) -> m.OpsSyncRun:
    conn = connector_of(row)
    if not conn.push:
        raise cx.ConnectorError(f"A {row.kind} connector pulls its records.")
    return _run(db, org, row, actor, lambda: conn.accept(rows))


def create_connector(db: Session, org: str, *, name: str, kind: str, industry: str, config: dict, actor: str,
                     synthetic: bool = False, simulated: Optional[bool] = None) -> m.OpsConnector:
    registry.get(industry)                                    # unknown industry: KeyError before anything is stored
    if kind == "althais" and str((config or {}).get("org") or "") != org:   # a clinic's own files, and only its own
        raise PermissionError("An Althais connector reads only its own clinic's files.")
    if kind == "athenahealth" and str((config or {}).get("org") or "") != org:   # a clinic's own athenaOne practice, set by the clinic
        raise PermissionError("An athenahealth connector reads only its own clinic's practice.")
    if kind == "oraclehealth" and str((config or {}).get("org") or "") != org:   # a clinic's own Oracle Health tenant, set by the clinic
        raise PermissionError("An Oracle Health connector reads only its own clinic's data.")
    conn = cx.build(kind, config)
    if config.get("access", "read") != "read":
        raise PermissionError("Connectors are read-only. Write access needs an approved agent (Phase 2).")
    row = m.OpsConnector(org_key=org, name=name[:128] or kind, kind=kind, industry=industry, access="read", config=m.seal(config),
                         synthetic=1 if synthetic else 0, simulated=1 if (conn.simulated if simulated is None else simulated) else 0,
                         created_by=actor[:255])
    db.add(row)
    db.flush()
    _audit(db, org, actor, "ops_connector_add", f"connector {row.id} {kind} {industry}{' synthetic' if synthetic else ''}")
    db.commit()
    return row
