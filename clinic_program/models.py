"""The clinic program's tables (docs/CLINIC_PROGRAM.md §4). Every table carries org_key (the clinic) and every query in
the package filters on it; on Postgres the tables also get the agent tables' row-level security policy, so a session
pinned to one clinic with agent_loop.scope()/tenant() can't see another clinic's rows.

Nothing here holds patient data: workflow_events has no free-text column, findings carry counts and codes, and the one
sealed column (a shadow dispatch's would-be proposals) is encrypted with crypto_box like agent_loop's proposals.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Float, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

import agent_loop as al
import crypto_box
from auth import Base, engine

_now = lambda: dt.datetime.utcnow()   # noqa: E731
PURPOSE = "program"


def seal(doc) -> str:
    return crypto_box.seal_text(json.dumps(doc, default=str), PURPOSE, "PHI_ENC_KEY")


def unseal(token: str, default=None):
    if not token:
        return default
    try:
        return json.loads(crypto_box.open_text(token, PURPOSE, "PHI_ENC_KEY"))
    except Exception:
        return default


class ObservationPeriod(Base):
    """One clinic's observation window. status: pending_consent -> active -> paused <-> active -> complete.
    The clinic's consent (who signed, their title, when, which document) is recorded before it can go active."""
    __tablename__ = "observation_periods"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending_consent", index=True)
    start_date: Mapped[str] = mapped_column(String(10))
    end_date: Mapped[str] = mapped_column(String(10))
    consent_signer: Mapped[str] = mapped_column(String(120), default="")      # a clinic official, not a patient
    consent_title: Mapped[str] = mapped_column(String(120), default="")
    consent_date: Mapped[str] = mapped_column(String(10), default="")
    consent_document: Mapped[str] = mapped_column(String(200), default="")    # where the signed copy is kept
    consent_recorded_by: Mapped[str] = mapped_column(String(255), default="")
    consent_recorded_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    baa_confirmed: Mapped[int] = mapped_column(Integer, default=0)            # 1 once an Althais admin confirms the signed BAA
    baa_confirmed_by: Mapped[str] = mapped_column(String(255), default="")
    baa_confirmed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    day1: Mapped[str] = mapped_column(Text, default="{}")                     # the day-1 assessment: counts and dollars only
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class WorkflowEvent(Base):
    """One observed step, in the spec's minimal shape. There is deliberately no free-text column."""
    __tablename__ = "workflow_events"
    __table_args__ = (UniqueConstraint("org_key", "source", "source_event_id", name="uq_workflow_event"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    period_id: Mapped[int] = mapped_column(Integer, index=True)
    staff_ref: Mapped[str] = mapped_column(String(24), index=True)           # pseudonymous: a hash, never a name
    role: Mapped[str] = mapped_column(String(16), default="unknown")
    screen_template: Mapped[str] = mapped_column(String(160))                # "app:/claims/:id/edit" (ids stripped)
    action_type: Mapped[str] = mapped_column(String(16))
    ts: Mapped[int] = mapped_column(BigInteger, index=True)                   # epoch milliseconds, UTC
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(12))                           # clinic_obs | ops_obs | synthetic
    source_event_id: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class StaffRole(Base):
    __tablename__ = "program_staff_roles"
    __table_args__ = (UniqueConstraint("org_key", "staff_ref", name="uq_program_staff_role"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    staff_ref: Mapped[str] = mapped_column(String(24))
    role: Mapped[str] = mapped_column(String(16))
    set_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class PhiRejection(Base):
    """That something was refused, and why. Never what it was."""
    __tablename__ = "phi_rejections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    source: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(String(32))
    count: Mapped[int] = mapped_column(Integer, default=1)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)


class ProgramFinding(Base):
    """The unified Finding (docs/CLINIC_PROGRAM.md §4). status: proposed | confirmed | rejected | dispatched | resolved
    (| superseded: a later run no longer finds it and nobody had decided it)."""
    __tablename__ = "program_findings"
    __table_args__ = (UniqueConstraint("org_key", "fingerprint", name="uq_program_finding"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    finding_type: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(300))
    evidence: Mapped[str] = mapped_column(Text, default="{}")                 # {"text": [...], "counts": {...}, "claims": [ids]}
    estimated_dollars: Mapped[float] = mapped_column(Float, default=0.0)      # per month
    estimated_hours_per_month: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[str] = mapped_column(String(8), default="medium")      # high | medium | low
    reference_point_used: Mapped[str] = mapped_column(String(16))             # outcomes | variance | rules | peers
    suggested_fix: Mapped[str] = mapped_column(Text, default="")
    hypothesis: Mapped[str] = mapped_column(Text, default="")                 # model-drafted, labelled; never a number
    matched_agent_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="proposed", index=True)
    run_id: Mapped[str] = mapped_column(String(32), default="")
    decided_by: Mapped[str] = mapped_column(String(255), default="")
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class FindingEvent(Base):
    __tablename__ = "program_finding_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    finding_id: Mapped[int] = mapped_column(Integer, index=True)
    old: Mapped[str] = mapped_column(String(12))
    new: Mapped[str] = mapped_column(String(12))
    by: Mapped[str] = mapped_column(String(255))
    note: Mapped[str] = mapped_column(String(500), default="")
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class AgentRegistryEntry(Base):
    """One agent Althais can dispatch. Per clinic, seeded from the global catalogue (registry.CATALOGUE) so a clinic's
    admin can disable an agent for that clinic without touching others. status: shadow | approval_required | disabled."""
    __tablename__ = "agent_registry"
    __table_args__ = (UniqueConstraint("org_key", "agent_id", name="uq_agent_registry"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    agent_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    problem_types: Mapped[str] = mapped_column(Text, default="[]")
    tools: Mapped[str] = mapped_column(Text, default="[]")
    steps: Mapped[str] = mapped_column(Text, default="[]")                    # [{step, paths: [{path, available, why}]}]
    eval_score: Mapped[float] = mapped_column(Float, default=0.0)
    eval_set: Mapped[str] = mapped_column(String(120), default="")
    min_eval: Mapped[float] = mapped_column(Float, default=0.95)
    status: Mapped[str] = mapped_column(String(20), default="shadow")
    runs_on: Mapped[str] = mapped_column(String(120), default="")
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class Dispatch(Base):
    """A confirmed finding handed to an agent (live or shadow) or turned into an engineering case."""
    __tablename__ = "program_dispatches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    finding_id: Mapped[int] = mapped_column(Integer, index=True)
    agent_id: Mapped[str] = mapped_column(String(40), default="")
    mode: Mapped[str] = mapped_column(String(12))                             # live | shadow | engineering
    task_ids: Mapped[str] = mapped_column(Text, default="[]")                 # agent_loop task ids
    engineering_case_id: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[str] = mapped_column(Text, default="{}")                  # counts only
    sealed: Mapped[str] = mapped_column(Text, default="")                     # shadow: the would-be proposals, encrypted
    status: Mapped[str] = mapped_column(String(16), default="open")
    by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class EngineeringCase(Base):
    """A confirmed problem no agent handles yet. A person builds, tests and approves the agent; nothing auto-deploys.
    status: open -> building -> testing -> approved | declined."""
    __tablename__ = "engineering_cases"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    finding_id: Mapped[int] = mapped_column(Integer, index=True)
    finding_type: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(Text, default="")                    # what the finding says, counts only
    status: Mapped[str] = mapped_column(String(12), default="open")
    owner: Mapped[str] = mapped_column(String(255), default="")
    notes: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


TABLES = ("observation_periods", "workflow_events", "program_staff_roles", "phi_rejections", "program_findings",
          "program_finding_events", "agent_registry", "program_dispatches", "engineering_cases")
Base.metadata.create_all(engine, tables=[Base.metadata.tables[t] for t in TABLES])


def enable_rls(conn) -> bool:
    """The agent tables' row-level security policy on these tables (Postgres only; idempotent; FORCE binds the owner)."""
    if conn.dialect.name != "postgresql":
        return False
    for t in TABLES:
        conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
        conn.execute(text(f"DROP POLICY IF EXISTS {t}_tenant ON {t}"))
        conn.execute(text(f"CREATE POLICY {t}_tenant ON {t} USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                          f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
    return True


try:
    with engine.begin() as _c:
        enable_rls(_c)
except Exception as _e:                  # never take the app down; the program's status endpoint reports RLS state
    print(f"[PROGRAM] row-level security not enabled: {type(_e).__name__}", flush=True)
