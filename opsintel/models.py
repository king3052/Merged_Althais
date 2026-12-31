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


class OpsChatMessage(Base):
    """One message in an agent's conversation (opsintel/chat.py). Agent messages a person didn't ask for (a problem found,
    a decision needed, a failed sync) have user_email "" and are seen by everyone in the org; a question and its answer
    belong to the person who asked. dedupe stops the same unprompted message being posted twice."""
    __tablename__ = "ops_chat_messages"
    __table_args__ = (UniqueConstraint("org_key", "dedupe", name="uq_ops_chat_dedupe"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    thread: Mapped[str] = mapped_column(String(64), index=True)     # "discovery" or an AgentTemplate.key
    role: Mapped[str] = mapped_column(String(8))                    # agent | user
    kind: Mapped[str] = mapped_column(String(16), default="reply")  # finding | handoff | exception | decision | question | reply
    user_email: Mapped[str] = mapped_column(String(255), default="")
    finding_id: Mapped[int] = mapped_column(Integer, default=0)
    body: Mapped[str] = mapped_column(Text, default="")             # sealed: {"text": markdown, "refs": [...], ...}
    dedupe: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsChatRead(Base):
    """How far each person has read each conversation: the unread dots."""
    __tablename__ = "ops_chat_reads"
    __table_args__ = (UniqueConstraint("org_key", "user_email", "thread", name="uq_ops_chat_read"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    user_email: Mapped[str] = mapped_column(String(255))
    thread: Mapped[str] = mapped_column(String(64))
    last_id: Mapped[int] = mapped_column(Integer, default=0)


# ── autonomous lifecycle (opsintel/engine.py; docs/OPS_PLATFORM.md "Autonomous lifecycle") ──────────────────────

class OpsPolicy(Base):
    """What an organization lets its agents do. Written only through the admin API (autonomy.set_policy, which refuses
    the system actor), read by the engine. mode: observe | supervised | autonomous. grants: sealed JSON
    {action_key: {"allowed": bool, "max_per_day": int, "max_dollars": float}}."""
    __tablename__ = "ops_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), unique=True)
    mode: Mapped[str] = mapped_column(String(16), default="observe")
    paused: Mapped[int] = mapped_column(Integer, default=0)            # the emergency stop: nothing executes while 1
    grants: Mapped[str] = mapped_column(Text, default="")
    workspaces: Mapped[str] = mapped_column(Text, default="")          # JSON {industry: {"mode": str|None, "paused": 0|1}}
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsAgent(Base):
    """A specialized agent the engine developed for this org from a registry template. One per template per org: a new
    problem of the same kind reuses it. status: developing | training | validating | ready | active | improving |
    paused | suspended | failed."""
    __tablename__ = "ops_agents"
    __table_args__ = (UniqueConstraint("org_key", "template_key", name="uq_ops_agent"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    template_key: Mapped[str] = mapped_column(String(64))
    industry: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="developing")
    version: Mapped[int] = mapped_column(Integer, default=1)
    approach: Mapped[str] = mapped_column(String(16), default="rules")     # rules | ml | llm
    model_id: Mapped[int] = mapped_column(Integer, default=0)              # OpsModel in production use, 0 = rules only
    spec: Mapped[str] = mapped_column(Text, default="")                    # sealed: capabilities, systems, criteria, validation
    status_reason: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsCase(Base):
    """One finding's way through Discover -> Investigate -> Develop -> Validate -> Deploy -> Execute -> Learn."""
    __tablename__ = "ops_cases"
    __table_args__ = (UniqueConstraint("org_key", "finding_id", name="uq_ops_case"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    finding_id: Mapped[int] = mapped_column(Integer)
    agent_id: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str] = mapped_column(String(24), default="investigating")
    waiting: Mapped[str] = mapped_column(String(255), default="")          # why it is holding here, in words ("" = moving)
    data: Mapped[str] = mapped_column(Text, default="")                    # sealed: investigation, validation, outcome
    simulated: Mapped[int] = mapped_column(Integer, default=0)             # 1 = the systems involved are demo stand-ins
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsLifecycleEvent(Base):
    """Append-only: every stage change and every action step, as it happened. The activity feed and the agents' chat
    messages are read from here, so nothing on screen is invented."""
    __tablename__ = "ops_lifecycle_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    case_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    agent_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    action_id: Mapped[int] = mapped_column(Integer, default=0)
    event: Mapped[str] = mapped_column(String(32))                          # a stage name, or action_executed, model_promoted, ...
    actor: Mapped[str] = mapped_column(String(255), default="engine")
    detail: Mapped[str] = mapped_column(String(500), default="")            # ids, counts, dollars: never patient data
    simulated: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsAction(Base):
    """One intervention an agent planned. status: planned | awaiting_approval | approved | executing | done | failed |
    rolled_back | declined | blocked. Executed once per idempotency_key; before-images are kept for rollback."""
    __tablename__ = "ops_actions"
    __table_args__ = (UniqueConstraint("org_key", "idempotency_key", name="uq_ops_action"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    case_id: Mapped[int] = mapped_column(Integer, index=True)
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    action_key: Mapped[str] = mapped_column(String(64))
    risk: Mapped[str] = mapped_column(String(8), default="low")
    external: Mapped[int] = mapped_column(Integer, default=1)              # 1 = changes a connected system
    connector_id: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="planned")
    reason: Mapped[str] = mapped_column(String(500), default="")           # why it is waiting, blocked or failed
    dollars: Mapped[float] = mapped_column(Float, default=0.0)             # the money the change touches (limits)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    steps: Mapped[str] = mapped_column(Text, default="")                   # sealed
    before: Mapped[str] = mapped_column(Text, default="")                  # sealed: what each step replaced
    result: Mapped[str] = mapped_column(Text, default="")                  # sealed
    simulated: Mapped[int] = mapped_column(Integer, default=0)
    decided_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    executed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class OpsJob(Base):
    """The engine's persistent queue (same shape as billing_jobs): survives restarts, leased while running, retried
    with backoff, never run twice for one idempotency key."""
    __tablename__ = "ops_jobs"
    __table_args__ = (UniqueConstraint("org_key", "idempotency_key", name="uq_ops_job"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(String(1024), default="{}")       # ids only
    idempotency_key: Mapped[str] = mapped_column(String(191))
    status: Mapped[str] = mapped_column(String(16), default="queued")      # queued | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_run_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, index=True)
    lease_until: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class OpsModel(Base):
    """A specialized model version (opsintel/modeling.py), per org and task, reusable by any agent that needs the task.
    status: candidate | production | rejected | retired. Only the promotion gate moves a candidate to production."""
    __tablename__ = "ops_models"
    __table_args__ = (UniqueConstraint("org_key", "task", "version", name="uq_ops_model"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    task: Mapped[str] = mapped_column(String(64))
    industry: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(24))                           # rules | logreg | ...
    status: Mapped[str] = mapped_column(String(16), default="candidate")
    metrics: Mapped[str] = mapped_column(Text, default="{}")               # holdout metrics, latency, cost (no data)
    params: Mapped[str] = mapped_column(Text, default="")                  # sealed weights
    dataset_hash: Mapped[str] = mapped_column(String(64), default="")
    n_train: Mapped[int] = mapped_column(Integer, default=0)
    n_test: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(500), default="")           # why it was promoted or not
    synthetic: Mapped[int] = mapped_column(Integer, default=0)
    run_id: Mapped[int] = mapped_column(Integer, default=0)                # the training run that produced it
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsTrainingRun(Base):
    """One model-engineering run for a task: dataset construction and its quality report, every candidate trained and
    how it scored, which was selected and why. status: running | done | insufficient_data | failed."""
    __tablename__ = "ops_training_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    task: Mapped[str] = mapped_column(String(64))
    industry: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), default="running")
    trigger: Mapped[str] = mapped_column(String(255), default="")
    dataset: Mapped[str] = mapped_column(Text, default="{}")               # JSON report: sizes, balance, quality checks (no rows)
    candidates: Mapped[str] = mapped_column(Text, default="[]")            # JSON [{kind, label, validation, test, model_id}]
    selected_model_id: Mapped[int] = mapped_column(Integer, default=0)
    promoted: Mapped[int] = mapped_column(Integer, default=0)
    why: Mapped[str] = mapped_column(String(500), default="")
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    synthetic: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class OpsObsPolicy(Base):
    """An organization's observation policy (opsintel/observe.py). One row per org. status: active | paused | terminated.
    sites: JSON [{match: "host[/path-prefix]", app: "name"}]; capture: JSON {switch: bool}."""
    __tablename__ = "ops_obs_policies"
    __table_args__ = (UniqueConstraint("org_key", name="uq_ops_obs_policy"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    sites: Mapped[str] = mapped_column(Text, default="[]")
    capture: Mapped[str] = mapped_column(Text, default="{}")
    healthcare_mode: Mapped[int] = mapped_column(Integer, default=0)       # 1 = patient-identifiable content blocked harder
    retention_days: Mapped[int] = mapped_column(Integer, default=90)
    idle_seconds: Mapped[int] = mapped_column(Integer, default=60)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsObsInvite(Base):
    """A single-use enrollment code for one employee. Only its hash is stored; label (who it is for) is sealed."""
    __tablename__ = "ops_obs_invites"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(Text, default="")                   # sealed
    created_by: Mapped[str] = mapped_column(String(255), default="")
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    used_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    enrollment_id: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsObsEnrollment(Base):
    """One enrolled employee device. pid is the pseudonymous employee id that events carry; label (the person) is sealed
    and shown only to admins. status: active | paused | revoked. paused_by: employee | admin."""
    __tablename__ = "ops_obs_enrollments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    pid: Mapped[str] = mapped_column(String(32), index=True)
    label: Mapped[str] = mapped_column(Text, default="")                   # sealed
    client: Mapped[str] = mapped_column(String(16), default="browser")     # browser | desktop
    client_version: Mapped[str] = mapped_column(String(32), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    paused_by: Mapped[str] = mapped_column(String(16), default="")
    consent_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    last_seen_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsObsEvent(Base):
    """One observed interaction, in the standard schema (docs/AUTONOMOUS_PLATFORM_PLAN.md). Text fields hold only
    redacted labels and path templates, never field values or clipboard contents."""
    __tablename__ = "ops_obs_events"
    __table_args__ = (UniqueConstraint("org_key", "event_id", name="uq_ops_obs_event"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    event_id: Mapped[str] = mapped_column(String(64))
    enrollment_id: Mapped[int] = mapped_column(Integer, index=True)
    pid: Mapped[str] = mapped_column(String(32), index=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    app: Mapped[str] = mapped_column(String(96), default="")
    host: Mapped[str] = mapped_column(String(255), default="")
    page: Mapped[str] = mapped_column(String(255), default="")             # path template: /shipments/:id
    action: Mapped[str] = mapped_column(String(24), index=True)
    label: Mapped[str] = mapped_column(String(160), default="")            # semantic element label, redacted
    field_kind: Mapped[str] = mapped_column(String(24), default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(16), default="browser")
    privacy: Mapped[str] = mapped_column(String(16), default="internal")   # public | internal | restricted
    meta: Mapped[str] = mapped_column(String(1024), default="{}")          # small JSON: counts and flags only
    received_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


# ── the operations team: onboarding, the Discovery Agent, shared memory, AI employees (migration 8) ─────────────

class OpsOrgProfile(Base):
    """What the organization told Althais at onboarding, and how far through onboarding it is. access: JSON
    {departments: [...], systems: [...], records: [...], actions: "read_only" | "propose" | "act_with_approval"}.
    step: 1 setup, 2 connect, 3 permissions, 4 activate, 5 assessment, 6 deploy; completed_at once done."""
    __tablename__ = "ops_org_profiles"
    __table_args__ = (UniqueConstraint("org_key", name="uq_ops_org_profile"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    industry: Mapped[str] = mapped_column(String(32), default="")
    size: Mapped[str] = mapped_column(String(32), default="")
    departments: Mapped[str] = mapped_column(Text, default="[]")
    objectives: Mapped[str] = mapped_column(Text, default="[]")
    systems: Mapped[str] = mapped_column(Text, default="[]")             # what they use: [{name, category}]
    access: Mapped[str] = mapped_column(Text, default="{}")
    step: Mapped[int] = mapped_column(Integer, default=1)
    agent_active: Mapped[int] = mapped_column(Integer, default=0)
    activated_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsAgentRun(Base):
    """One cycle of the Discovery Agent (opsintel/discovery_agent.py): what triggered it and what it did, in counts."""
    __tablename__ = "ops_agent_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    trigger: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="running")   # running | done | failed
    summary: Mapped[str] = mapped_column(Text, default="{}")              # JSON counts, never record contents
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class OpsInvestigation(Base):
    """Something the Discovery Agent is looking into. kind: finding | outcome | coverage. status: open | needs_input |
    concluded | monitoring | closed. body (sealed): hypothesis, checks run with their results, conclusion."""
    __tablename__ = "ops_investigations"
    __table_args__ = (UniqueConstraint("org_key", "key", name="uq_ops_investigation"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    key: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16), default="finding")
    finding_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(16), default="open")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsQuestion(Base):
    """A question (or a request to demonstrate a workflow) the Discovery Agent put to people. status: open | answered |
    dismissed. The answer is sealed and becomes verified knowledge with the person as its source."""
    __tablename__ = "ops_questions"
    __table_args__ = (UniqueConstraint("org_key", "key", name="uq_ops_question"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    key: Mapped[str] = mapped_column(String(160))
    investigation_id: Mapped[int] = mapped_column(Integer, default=0)
    finding_id: Mapped[int] = mapped_column(Integer, default=0)
    audience: Mapped[str] = mapped_column(String(64), default="")
    kind: Mapped[str] = mapped_column(String(16), default="question")    # question | demonstration
    text: Mapped[str] = mapped_column(Text, default="")
    why: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")
    answer: Mapped[str] = mapped_column(Text, default="")                 # sealed
    answered_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    answered_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class OpsKnowledge(Base):
    """Shared organizational memory: one versioned statement about the organization. Every version is kept; current=1
    marks the latest. basis: verified (records or a person said so) | inferred (a pattern or a rule's guess).
    scope: the department it belongs to ("" = organization-wide) so retrieval can respect who may read it.
    sources: JSON [{type, id, label}]."""
    __tablename__ = "ops_knowledge"
    __table_args__ = (UniqueConstraint("org_key", "key", "version", name="uq_ops_knowledge"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    key: Mapped[str] = mapped_column(String(160), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    current: Mapped[int] = mapped_column(Integer, default=1, index=True)
    subject_type: Mapped[str] = mapped_column(String(24), default="")    # organization | department | system | process | problem | solution | employee | outcome | answer | decision
    subject: Mapped[str] = mapped_column(String(255), default="")
    basis: Mapped[str] = mapped_column(String(12), default="verified")
    scope: Mapped[str] = mapped_column(String(64), default="")
    industry: Mapped[str] = mapped_column(String(32), default="")         # the workspace it belongs to ("" = organization-wide)
    text: Mapped[str] = mapped_column(Text, default="")                   # sealed
    sources: Mapped[str] = mapped_column(Text, default="[]")
    created_by: Mapped[str] = mapped_column(String(255), default="discovery_agent")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OpsEmployee(Base):
    """A persistent AI employee: a role (discovery_agent.ROLES) the organization has put to work. Its skills are the
    developed agents (ops_agents) whose templates the role covers. status: active | paused | retired."""
    __tablename__ = "ops_employees"
    __table_args__ = (UniqueConstraint("org_key", "role", name="uq_ops_employee"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(16), default="active")
    objectives: Mapped[str] = mapped_column(Text, default="[]")
    escalate_to: Mapped[str] = mapped_column(String(128), default="")
    hired_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsSkill(Base):
    """A reusable capability across organizations: which rule, which actions and which validation solved a kind of
    problem. Holds no customer data: no org, no records, no dollars; only how many organizations validated it.
    Not tenant-scoped on purpose (it's shared), so nothing organization-specific may ever be written here."""
    __tablename__ = "ops_skills"
    __table_args__ = (UniqueConstraint("key", name="uq_ops_skill"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(160))
    industry: Mapped[str] = mapped_column(String(32))
    rule: Mapped[str] = mapped_column(String(64))
    template: Mapped[str] = mapped_column(String(64))
    actions: Mapped[str] = mapped_column(Text, default="[]")
    approach: Mapped[str] = mapped_column(String(16), default="rules")
    criteria: Mapped[str] = mapped_column(Text, default="[]")
    validated_orgs: Mapped[int] = mapped_column(Integer, default=0)
    org_hashes: Mapped[str] = mapped_column(Text, default="[]")           # salted hashes, only to count distinct orgs
    first_validated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsSensorToken(Base):
    """A token an outside sensor (Ops Agents) uses to send events, issues and proposed actions into one org.
    Only the SHA-256 of the token is kept; the raw token is shown once when it is made. Not in TENANT_TABLES on
    purpose: a request is matched to its token by hash before the org is known, then scoped to that token's org."""
    __tablename__ = "ops_sensor_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(128))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    last_seen_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)       # any authenticated call
    last_heartbeat_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)  # online = within 2 minutes
    sensor_version: Mapped[str] = mapped_column(String(64), default="")
    hostname: Mapped[str] = mapped_column(String(255), default="")
    revoked_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    offline_notified_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)   # push sent for this outage


class OpsSensorItem(Base):
    """One event, issue or proposed action a sensor sent. Upserted on (org, kind, external_id), so a batch can be sent
    twice. Text fields passed the PHI guard (phi_guard.py) before they got here. Actions carry the person's decision
    and the sensor's result once it ran the action."""
    __tablename__ = "ops_sensor_items"
    __table_args__ = (UniqueConstraint("org_key", "kind", "external_id", name="uq_ops_sensor_item"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    token_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(8))                          # event | issue | action
    external_id: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(64), default="")             # event type
    title: Mapped[str] = mapped_column(String(300), default="")
    detail: Mapped[str] = mapped_column(Text, default="")                  # sealed
    severity: Mapped[str] = mapped_column(String(16), default="")         # events and issues
    risk: Mapped[str] = mapped_column(String(16), default="")             # actions
    status: Mapped[str] = mapped_column(String(32), default="")           # as the sensor reported it, or our decision
    source: Mapped[str] = mapped_column(String(64), default="")
    issue_external_id: Mapped[str] = mapped_column(String(128), default="")
    occurred_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)      # events; issues: first_seen
    last_seen: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)        # issues
    decision: Mapped[str] = mapped_column(String(16), default="")         # approved | rejected
    decided_by: Mapped[str] = mapped_column(String(255), default="")
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    result_status: Mapped[str] = mapped_column(String(16), default="")    # done | failed
    result_output: Mapped[str] = mapped_column(Text, default="")          # sealed
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsSensorRollup(Base):
    """One hour of ingest from one sensor token, counted here instead of one audit entry per batch. When the hour has
    passed, sensor_api.close_rollups appends a single ops_sensor_ingest_summary entry to the (append-only, hash-chained)
    audit log and stamps written_at."""
    __tablename__ = "ops_sensor_rollups"
    __table_args__ = (UniqueConstraint("org_key", "token_id", "hour", name="uq_ops_sensor_rollup"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    token_id: Mapped[int] = mapped_column(Integer, index=True)
    hour: Mapped[dt.datetime] = mapped_column(DateTime, index=True)       # UTC, minutes and seconds zero
    batches: Mapped[int] = mapped_column(Integer, default=0)
    events: Mapped[int] = mapped_column(Integer, default=0)               # items received
    issues: Mapped[int] = mapped_column(Integer, default=0)
    actions: Mapped[int] = mapped_column(Integer, default=0)
    awaiting: Mapped[int] = mapped_column(Integer, default=0)             # actions that arrived awaiting approval
    rejected: Mapped[int] = mapped_column(Integer, default=0)             # requests refused: PHI, size or malformed
    written_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class OpsPushSubscription(Base):
    """One browser or installed app that opted in to Web Push (pwa.py), for one person in one org. Notifications sent
    to it carry no clinic or patient details: a fixed sentence and a link into the app."""
    __tablename__ = "ops_push_subscriptions"
    __table_args__ = (UniqueConstraint("endpoint", name="uq_ops_push_endpoint"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    endpoint: Mapped[str] = mapped_column(String(1000))
    p256dh: Mapped[str] = mapped_column(String(255))
    auth: Mapped[str] = mapped_column(String(64))
    user_agent: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    last_sent_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    failures: Mapped[int] = mapped_column(Integer, default=0)


class OpsLibraryItem(Base):
    """A prompt someone at the organization saved to use again (opsintel/tabs.py, the Library page). The text is sealed."""
    __tablename__ = "ops_library"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    sealed: Mapped[str] = mapped_column(Text, default="")                  # {"name", "category", "text"}
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class OpsSchemaMigration(Base):
    __tablename__ = "ops_schema_migrations"
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    applied_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


TENANT_TABLES = ("ops_connectors", "ops_sync_runs", "ops_entities", "ops_events", "ops_relations", "ops_findings",
                 "ops_chat_messages", "ops_chat_reads", "ops_policies", "ops_agents", "ops_cases", "ops_lifecycle_events",
                 "ops_actions", "ops_jobs", "ops_models", "ops_training_runs",
                 "ops_obs_policies", "ops_obs_invites", "ops_obs_enrollments", "ops_obs_events",
                 "ops_org_profiles", "ops_agent_runs", "ops_investigations", "ops_questions", "ops_knowledge", "ops_employees",
                 "ops_sensor_items", "ops_sensor_rollups", "ops_push_subscriptions", "ops_library")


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
