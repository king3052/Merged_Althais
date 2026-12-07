"""Tables for the operational intelligence platform. Every table carries org_key, every query filters on it, and on
Postgres each table gets the same row-level security policy as the agent tables (agent_loop.enable_rls), keyed on the
same setting, so agent_loop.scope(db, org) pins these tables too.

Record attributes, connector settings and finding evidence can hold patient data: they are sealed (crypto_box, purpose
"ops") before they reach the database, and opened only inside a request already scoped to that org.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Any, Optional

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

import crypto_box
from auth import Base

PURPOSE, ENV = "ops", "PHI_ENC_KEY"
RLS_SETTING = "app.org_key"            # the same setting agent_loop.scope() sets


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def seal(obj: Any) -> str:
    return crypto_box.seal_text(json.dumps(obj, default=str, sort_keys=True), PURPOSE, ENV)


def unseal(token: str, default: Any = None) -> Any:
    if not token:
        return {} if default is None else default
    return json.loads(crypto_box.open_text(token, PURPOSE, ENV))


class OpsConnector(Base):
    __tablename__ = "ops_connectors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16))                 # csv | rest | webhook | database | extension
    industry: Mapped[str] = mapped_column(String(32))             # adapter name (registry.py)
    access: Mapped[str] = mapped_column(String(8), default="read")
    config: Mapped[str] = mapped_column(Text, default="")         # sealed: URLs, table names, webhook secret, CSV rows
    cursor: Mapped[str] = mapped_column(Text, default="")         # incremental sync position: JSON {table: last value}
    synthetic: Mapped[int] = mapped_column(Integer, default=0)    # 1 = demo data made up by opsintel/synthetic.py
    simulated: Mapped[int] = mapped_column(Integer, default=0)    # 1 = no real system behind it (a stand-in)
    health: Mapped[str] = mapped_column(String(16), default="new")   # new | ok | degraded | failing
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_sync_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsSyncRun(Base):
    __tablename__ = "ops_sync_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    connector_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="running")   # running | ok | partial | failed
    received: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    cursor_before: Mapped[str] = mapped_column(Text, default="")
    cursor_after: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class OpsEntity(Base):
    __tablename__ = "ops_entities"
    __table_args__ = (UniqueConstraint("org_key", "etype", "ext_id", name="uq_ops_entity"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    industry: Mapped[str] = mapped_column(String(32), default="")
    etype: Mapped[str] = mapped_column(String(48), index=True)
    ext_id: Mapped[str] = mapped_column(String(128))
    attrs: Mapped[str] = mapped_column(Text, default="")          # sealed
    record_hash: Mapped[str] = mapped_column(String(64), default="")   # sha256 of the normalized record: provenance + change detection
    connector_id: Mapped[int] = mapped_column(Integer, default=0)
    source_run_id: Mapped[int] = mapped_column(Integer, default=0)
    synthetic: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsEvent(Base):
    __tablename__ = "ops_events"
    __table_args__ = (UniqueConstraint("org_key", "record_hash", name="uq_ops_event"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    etype: Mapped[str] = mapped_column(String(48), index=True)
    entity_type: Mapped[str] = mapped_column(String(48), default="")
    entity_ext_id: Mapped[str] = mapped_column(String(128), default="")
    at: Mapped[str] = mapped_column(String(32), default="")
    attrs: Mapped[str] = mapped_column(Text, default="")          # sealed
    record_hash: Mapped[str] = mapped_column(String(64))
    connector_id: Mapped[int] = mapped_column(Integer, default=0)
    source_run_id: Mapped[int] = mapped_column(Integer, default=0)


class OpsRelation(Base):
    __tablename__ = "ops_relations"
    __table_args__ = (UniqueConstraint("org_key", "rtype", "src_type", "src_ext_id", "dst_type", "dst_ext_id", name="uq_ops_relation"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    rtype: Mapped[str] = mapped_column(String(48))
    src_type: Mapped[str] = mapped_column(String(48))
    src_ext_id: Mapped[str] = mapped_column(String(128))
    dst_type: Mapped[str] = mapped_column(String(48))
    dst_ext_id: Mapped[str] = mapped_column(String(128))
    method: Mapped[str] = mapped_column(String(16), default="key_match")
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    evidence: Mapped[str] = mapped_column(String(255), default="")   # how it was established: field names, never values
    connector_id: Mapped[int] = mapped_column(Integer, default=0)
    source_run_id: Mapped[int] = mapped_column(Integer, default=0)


class OpsFinding(Base):
    __tablename__ = "ops_findings"
    __table_args__ = (UniqueConstraint("org_key", "fingerprint", name="uq_ops_finding"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    industry: Mapped[str] = mapped_column(String(32))
    rule: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))           # rule + its evidence: the same finding isn't stored twice
    status: Mapped[str] = mapped_column(String(16))                # verified | hypothesis
    state: Mapped[str] = mapped_column(String(16), default="open")   # open | accepted | dismissed | resolved
    title: Mapped[str] = mapped_column(String(255))
    frequency: Mapped[int] = mapped_column(Integer, default=1)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    impact_dollars: Mapped[float] = mapped_column(Float, default=0.0)
    impact_basis: Mapped[str] = mapped_column(String(16), default="estimated")
    difficulty: Mapped[str] = mapped_column(String(8), default="medium")
    risk: Mapped[str] = mapped_column(String(8), default="low")
    score: Mapped[float] = mapped_column(Float, default=0.0)        # roi.rank_score
    agent_template: Mapped[str] = mapped_column(String(64), default="")
    body: Mapped[str] = mapped_column(Text, default="")             # sealed: the full Finding (cause, evidence, method, details)
    discovery_run: Mapped[str] = mapped_column(String(32), default="")
    decided_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsSchemaMigration(Base):
    __tablename__ = "ops_schema_migrations"
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    applied_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


TENANT_TABLES = ("ops_connectors", "ops_sync_runs", "ops_entities", "ops_events", "ops_relations", "ops_findings")


def enable_rls(conn) -> bool:
    """Row-level security for the ops tables (Postgres only; idempotent). Same policy shape as agent_loop.enable_rls."""
    if conn.dialect.name != "postgresql":
        return False
    for t in TENANT_TABLES:
        conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
        conn.execute(text(f"DROP POLICY IF EXISTS {t}_tenant ON {t}"))
        conn.execute(text(f"CREATE POLICY {t}_tenant ON {t} USING (org_key = current_setting('{RLS_SETTING}', true)) "
                          f"WITH CHECK (org_key = current_setting('{RLS_SETTING}', true))"))
    return True
