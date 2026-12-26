"""
agent_loop.py: Phase 1 of the Althais agent platform. The revenue loop, made measurable.

    clinic event (an 835/837 upload, or the nightly sweep)
      -> a task, scoped to one clinic
      -> the agent PROPOSES a fix, using narrow tools over the existing modules; the rules engine has the final say
      -> a person APPROVES, EDITS or REJECTS it (the review queue)
      -> one idempotent submission to the clearinghouse (Claim.MD's test account or the sandbox; never production here)
      -> the next 835 RECONCILES it: expected vs. actually paid, in the ledger
      -> every step is in the append-only audit log, and reviewers' edits and rejection reasons are kept for the playbooks

Phase 1 makes no model calls. Proposals come from the deterministic Lost Money findings and recovery.py's corrected-claim
builder, checked again by precheck.py's rules before anyone sees them. Every proposal records MODEL ("none") and the
rules version, so when a model joins in Phase 2 the change is visible and the eval (agent_eval.py) can score it.

Hard rules this module keeps
  * Every table carries org_key and every query filters on it. On Postgres the tables also have row-level security
    (enable_rls): a session sees only the clinic set with tenant(), so a missing filter can't leak another clinic's rows.
  * Nothing is submitted without a person's approval. There is no auto-submit.
  * Only test-mode clinics' submissions go anywhere electronically: the sandbox, or Claim.MD's TEST account for clinics
    in CLAIMMD_TEST_ORGS. A real clinic's approved fix is handed to the clinic to send (agent_rollout.py).
    Nothing is ever sent to a production clearinghouse from here.
  * A submission row with a unique idempotency key is written and committed BEFORE the clearinghouse is called, so a
    retry, a double click or a crash can never send the same fix twice. A send whose outcome is unknown is never
    retried automatically: a person checks Claim.MD first.
  * Patient details (names, member IDs, dates, the claim itself) are stored encrypted (crypto_box, purpose "agent").
    The audit log holds no patient data: ids, actions, versions and a hash of the inputs.
  * Credentials never go in a clinic profile (save_profile refuses keys that look like secrets): they stay in Secret Manager.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
from contextlib import contextmanager
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import (Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint, event, select, text)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

import crypto_box
import lost_money as lm
from auth import Base, SessionLocal, engine

MODEL = "none (deterministic rules)"
PROMPT_VERSION = ""
PURPOSE = "agent"
RULE_FILES = ("lost_money.py", "recovery.py", "claim_rules.py", "money_checks.py", "precheck.py", "agent_loop.py", "agent_letters.py")
SUBMITTABLE = ("corrected", "resend")            # fixes that go back electronically, through the test clearinghouse
LETTER_KINDS = ("appeal", "reconsideration")     # letters the clinic sends (agent_letters.py); opt-in per clinic
PLAYBOOK_KINDS = SUBMITTABLE + LETTER_KINDS
MAX_RETRIES = 3
UNKNOWN_AFTER = dt.timedelta(minutes=10)         # a send still "sending" after this needs a person to check Claim.MD


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _version_of(files) -> str:
    h = hashlib.sha256()
    here = os.path.dirname(os.path.abspath(__file__))
    for f in files:
        try:
            with open(os.path.join(here, f), "rb") as fh:
                h.update(fh.read())
        except OSError:
            h.update(f.encode())
    return h.hexdigest()[:12]


RULES_VERSION = _version_of(RULE_FILES)
HOOKS: List = []             # fn(db, org, event, proposal): told when a person decides or a payer answers (opsintel's claims channel)
MODEL_CLIENT = None          # tests put a fake model client here; in the app, agent_model makes the real one when it's on


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Tables
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

class AgentTask(Base):
    """One unit of work for one clinic. Durable: a restart picks queued tasks back up (resume_pending)."""
    __tablename__ = "agent_tasks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    type: Mapped[str] = mapped_column(String(24))                   # analyze_upload | nightly_sweep | fix_claim
    status: Mapped[str] = mapped_column(String(16), index=True, default="queued")
    payload: Mapped[str] = mapped_column(Text, default="{}")        # ids only (case id, file hashes): no patient data
    profile_version: Mapped[int] = mapped_column(Integer, default=0)
    rules_version: Mapped[str] = mapped_column(String(16), default="")
    retries: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    started_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class AgentProposal(Base):
    """What the agent proposes for one claim, and what a person decided."""
    __tablename__ = "agent_proposals"
    __table_args__ = (UniqueConstraint("org_key", "task_id", name="uq_agent_proposal_task"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    task_id: Mapped[int] = mapped_column(Integer, index=True)
    case_id: Mapped[int] = mapped_column(Integer, index=True)       # recovery_cases.id
    kind: Mapped[str] = mapped_column(String(16))                   # corrected | resend
    payer: Mapped[str] = mapped_column(String(128), default="")
    dollars: Mapped[float] = mapped_column(Float, default=0.0)      # expected if it's paid
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)   # open | approved | edited | rejected | superseded
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)   # the rules engine found a problem in the proposed claim
    rules_version: Mapped[str] = mapped_column(String(16), default="")
    model: Mapped[str] = mapped_column(String(64), default=MODEL)
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    profile_version: Mapped[int] = mapped_column(Integer, default=0)
    decided_by: Mapped[str] = mapped_column(String(255), default="")
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    sealed: Mapped[str] = mapped_column(Text, default="")           # encrypted: claim ref, dates, old/new lines, edits, evidence
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class AgentSubmission(Base):
    """One send of one approved fix. The unique idempotency key is what makes a double send impossible."""
    __tablename__ = "agent_submissions"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_agent_submission_key"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    proposal_id: Mapped[int] = mapped_column(Integer, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    edi_sha: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="sending")   # sending | sent | failed | unknown
    environment: Mapped[str] = mapped_column(String(16), default="")      # sandbox | test
    reference: Mapped[str] = mapped_column(String(128), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    sent_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class AgentLedger(Base):
    """Expected vs. actually paid, for every fix that was sent."""
    __tablename__ = "agent_ledger"
    __table_args__ = (UniqueConstraint("org_key", "submission_id", name="uq_agent_ledger_submission"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    proposal_id: Mapped[int] = mapped_column(Integer, index=True)
    submission_id: Mapped[int] = mapped_column(Integer)
    claim_ref: Mapped[str] = mapped_column(String(64), default="", index=True)   # the clinic's claim number (CLM01/CLP01)
    orig_payer_claim_id: Mapped[str] = mapped_column(String(64), default="")
    code: Mapped[str] = mapped_column(String(32), default="")
    expected: Mapped[float] = mapped_column(Float, default=0.0)
    paid: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16), default="waiting", index=True)   # waiting | paid | partial | denied
    sent_day: Mapped[str] = mapped_column(String(10), default="")
    remit_date: Mapped[str] = mapped_column(String(10), default="")
    payer_claim_id: Mapped[str] = mapped_column(String(64), default="")   # on the answering 835
    check: Mapped[str] = mapped_column(String(64), default="")
    carc: Mapped[str] = mapped_column(String(8), default="")
    reconciled_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class AgentAudit(Base):
    """Append-only. Each row's hash covers the previous row's hash (per clinic), and an HMAC keyed with SECRET_KEY covers
    the row, so a changed, inserted or deleted row breaks verify_audit(). No patient data."""
    __tablename__ = "agent_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    actor: Mapped[str] = mapped_column(String(255), default="")
    action: Mapped[str] = mapped_column(String(48))
    task_id: Mapped[int] = mapped_column(Integer, default=0)
    proposal_id: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str] = mapped_column(String(64), default="")
    version: Mapped[str] = mapped_column(String(32), default="")
    input_hash: Mapped[str] = mapped_column(String(64), default="")
    detail: Mapped[str] = mapped_column(String(255), default="")
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    row_hash: Mapped[str] = mapped_column(String(64), default="")
    sig: Mapped[str] = mapped_column(String(64), default="")


class ClinicProfile(Base):
    """A clinic's settings for the agents, versioned: a new save is a new row, and every task records the version it used."""
    __tablename__ = "clinic_profiles"
    __table_args__ = (UniqueConstraint("org_key", "version", name="uq_clinic_profile_version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[str] = mapped_column(Text, default="{}")      # payer mix, contracted rates, enabled playbooks, coding preferences
    created_by: Mapped[str] = mapped_column(String(255), default="")
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class PlaybookRule(Base):
    """A clinic's own rule, learned from its billers' edits and rejections and switched on by an admin.
    add_modifier: always add `mod` to `code` for this payer. suppress: stop proposing `fix` for this payer (and reason code)."""
    __tablename__ = "agent_playbook_rules"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    payer: Mapped[str] = mapped_column(String(128), default="")
    action: Mapped[str] = mapped_column(String(16))                 # add_modifier | suppress
    code: Mapped[str] = mapped_column(String(32), default="")
    mod: Mapped[str] = mapped_column(String(4), default="")
    fix: Mapped[str] = mapped_column(String(64), default="")
    carc: Mapped[str] = mapped_column(String(8), default="")
    status: Mapped[str] = mapped_column(String(16), default="suggested", index=True)   # suggested | active | dismissed
    support: Mapped[int] = mapped_column(Integer, default=0)
    examples: Mapped[str] = mapped_column(Text, default="[]")       # proposal ids and reviewers' reasons (no patient data)
    decided_by: Mapped[str] = mapped_column(String(255), default="")
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


TABLES = ("agent_tasks", "agent_proposals", "agent_submissions", "agent_ledger", "agent_audit", "clinic_profiles", "agent_playbook_rules")
Base.metadata.create_all(engine, tables=[Base.metadata.tables[t] for t in TABLES])


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Tenancy: row-level security on Postgres
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

RLS_SETTING = "app.org_key"


def enable_rls(conn) -> bool:
    """Turn on row-level security for the agent tables (Postgres only; idempotent). FORCE makes it apply to the table
    owner too, which is the app's own database user. Returns True if it ran."""
    if conn.dialect.name != "postgresql":
        return False
    for t in TABLES:
        conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
        conn.execute(text(f"DROP POLICY IF EXISTS {t}_tenant ON {t}"))
        conn.execute(text(f"CREATE POLICY {t}_tenant ON {t} USING (org_key = current_setting('{RLS_SETTING}', true)) "
                          f"WITH CHECK (org_key = current_setting('{RLS_SETTING}', true))"))
    return True


def rls_status(db) -> dict:
    """Whether row-level security actually binds this app's database user (a superuser or BYPASSRLS role ignores it)."""
    if db.bind.dialect.name != "postgresql":
        return {"database": db.bind.dialect.name, "rls": False, "why": "Row-level security is a Postgres feature; tests use SQLite."}
    role = db.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).first()
    forced = db.execute(text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = ANY(:t)"),
                        {"t": list(TABLES)}).all()
    on = all(r[1] and r[2] for r in forced) and len(forced) == len(TABLES)
    binding = on and role is not None and not role[0] and not role[1]
    return {"database": "postgresql", "rls": on, "binding": binding,
            "why": "" if binding else ("The app's database user is a superuser or has BYPASSRLS, so the policies don't bind it: "
                                        "use a separate, non-superuser role for the app." if on else "Policies aren't on yet: run enable_rls().")}


@event.listens_for(Session, "after_begin")
def _set_tenant(session, transaction, connection):
    org = session.info.get("agent_org")
    if org and connection.dialect.name == "postgresql":
        connection.execute(text("SELECT set_config(:k, :v, true)"), {"k": RLS_SETTING, "v": org})


@contextmanager
def tenant(org: str):
    """A session that can see one clinic's agent rows only (and, on Postgres, can't see any other's)."""
    db = SessionLocal()
    db.info["agent_org"] = org
    try:
        yield db
    finally:
        db.close()


def scope(db: Session, org: str) -> Session:
    """Pin an existing request session to one clinic: on Postgres every transaction it begins sets the tenant."""
    was = db.info.get("agent_org")
    if was and was != org and (db.new or db.dirty or db.deleted):
        db.flush()                                            # what's queued belongs to the clinic pinned until now
    db.info["agent_org"] = org
    if db.in_transaction() and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT set_config(:k, :v, true)"), {"k": RLS_SETTING, "v": org})
    return db


try:
    with engine.begin() as _c:
        enable_rls(_c)
except Exception as _e:              # a startup problem here mustn't take the app down; rls_status() reports it
    print(f"[AGENT] row-level security not enabled: {type(_e).__name__}", flush=True)


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Sealing, and the audit log
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _seal(doc: dict) -> str:
    return crypto_box.seal_text(json.dumps(doc, default=str), PURPOSE, "PHI_ENC_KEY")


def _unseal(token: str) -> dict:
    if not token:
        return {}
    try:
        return json.loads(crypto_box.open_text(token, PURPOSE, "PHI_ENC_KEY"))
    except Exception:
        return {}


def input_hash(obj) -> str:
    if obj is None:
        return ""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _audit_key() -> bytes:
    return (os.environ.get("SECRET_KEY") or "dev-secret").encode()


def _row_material(r: AgentAudit) -> str:
    return "|".join([r.prev_hash, r.org_key, r.at.isoformat(), r.actor, r.action, str(r.task_id), str(r.proposal_id),
                     r.model, r.version, r.input_hash, r.detail])


def audit(db: Session, org: str, actor: str, action: str, *, task_id: int = 0, proposal_id: int = 0, inputs=None,
          detail: str = "", model: str = "", version: str = "") -> AgentAudit:
    """Append one event. detail must never carry patient data: ids, counts, dollars and versions only."""
    prev = db.scalar(select(AgentAudit).where(AgentAudit.org_key == org).order_by(AgentAudit.id.desc()).limit(1))
    r = AgentAudit(org_key=org, at=_now().replace(microsecond=0), actor=(actor or "system")[:255], action=action[:48],
                   task_id=task_id or 0, proposal_id=proposal_id or 0, model=(model or "")[:64], version=(version or RULES_VERSION)[:32],
                   input_hash=input_hash(inputs), detail=(detail or "")[:255], prev_hash=prev.row_hash if prev else "0" * 64)
    r.row_hash = hashlib.sha256(_row_material(r).encode()).hexdigest()
    r.sig = hmac.new(_audit_key(), r.row_hash.encode(), hashlib.sha256).hexdigest()
    db.add(r)
    db.flush()
    return r


def resign_after_rename(db: Session, org: str, old: str) -> None:
    """A clinic's name is part of every audit row's signature. When an admin renames it, the chain is checked under the old
    name first, then signed again under the new one, and the rename itself is recorded. A chain that was already broken is
    left broken: re-signing it would hide that."""
    rows = db.scalars(select(AgentAudit).where(AgentAudit.org_key == org).order_by(AgentAudit.id)).all()
    prev = "0" * 64
    for r in rows:                                            # as signed, with the old name
        if r.prev_hash != prev or hashlib.sha256("|".join([r.prev_hash, old] + [_row_material(r)[len(r.prev_hash) + len(r.org_key) + 2:]]).encode()).hexdigest() != r.row_hash:
            return
        prev = r.row_hash
    prev = "0" * 64
    for r in rows:
        r.prev_hash = prev
        r.row_hash = hashlib.sha256(_row_material(r).encode()).hexdigest()
        r.sig = hmac.new(_audit_key(), r.row_hash.encode(), hashlib.sha256).hexdigest()
        prev = r.row_hash
    db.flush()
    audit(db, org, "althais-admin", "clinic_renamed", detail=f"was {old}")


def verify_audit(db: Session, org: str) -> dict:
    rows = db.scalars(select(AgentAudit).where(AgentAudit.org_key == org).order_by(AgentAudit.id)).all()
    prev = "0" * 64
    for r in rows:
        if r.prev_hash != prev:
            return {"ok": False, "rows": len(rows), "brokenAt": r.id, "why": "a row before this one was changed, removed or inserted"}
        if hashlib.sha256(_row_material(r).encode()).hexdigest() != r.row_hash or \
                not hmac.compare_digest(hmac.new(_audit_key(), r.row_hash.encode(), hashlib.sha256).hexdigest(), r.sig):
            return {"ok": False, "rows": len(rows), "brokenAt": r.id, "why": "this row was changed"}
        prev = r.row_hash
    return {"ok": True, "rows": len(rows)}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  The task state machine
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

TRANSITIONS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "fix_claim": {
        "queued": ("running",),
        "running": ("proposed", "failed"),
        "proposed": ("approved", "edited", "rejected"),
        "approved": ("submitted", "failed"),
        "edited": ("submitted", "failed"),
        "submitted": ("reconciled", "failed"),
        "failed": ("queued",),                     # a retry, only for failures before anything was sent
        "rejected": (), "reconciled": (),
    },
    "analyze_upload": {"queued": ("running",), "running": ("done", "failed"), "failed": ("queued",), "done": ()},
    "nightly_sweep": {"queued": ("running",), "running": ("done", "failed"), "failed": ("queued",), "done": ()},
    "payment_check": {"queued": ("running",), "running": ("done", "failed"), "failed": ("queued",), "done": ()},
}
FINAL = ("rejected", "reconciled", "done")


class IllegalTransition(ValueError):
    pass


def move(db: Session, task: AgentTask, new: str, actor: str = "system", detail: str = "", inputs=None) -> AgentTask:
    allowed = TRANSITIONS[task.type].get(task.status, ())
    if new not in allowed:
        raise IllegalTransition(f"A {task.type} task can't go from {task.status} to {new}.")
    if new == "queued":
        if task.retries >= MAX_RETRIES:
            raise IllegalTransition("This task has been retried too many times; a person needs to look at it.")
        if db.scalar(select(AgentSubmission.id).join(AgentProposal, AgentProposal.id == AgentSubmission.proposal_id)
                     .where(AgentProposal.task_id == task.id, AgentProposal.org_key == task.org_key,
                            AgentSubmission.status.in_(("sent", "sending", "unknown", "ready", "withdrawn")))):
            raise IllegalTransition("Something was already sent for this task, so it isn't retried.")
        task.retries += 1
    old, task.status = task.status, new
    if new == "running":
        task.started_at = _now()
    if new in FINAL or new == "failed":
        task.finished_at = _now()
    if new == "failed":
        task.error = (detail or task.error or "")[:2000]
    audit(db, task.org_key, actor, f"task_{new}", task_id=task.id, inputs=inputs, detail=f"{task.type}: {old} -> {new}" + (f". {detail}" if detail else ""))
    return task


def _notify(db: Session, org: str, event: str, proposal) -> None:
    """Tell HOOKS. A listener's failure never breaks the agents' own work: it's logged, without patient data."""
    for fn in list(HOOKS):
        try:
            fn(db, org, event, proposal)
        except Exception as e:                        # noqa: BLE001
            print(f"[agent_loop] hook {getattr(fn, '__name__', fn)} failed on {event}: {type(e).__name__}", flush=True)


def new_task(db: Session, org: str, type_: str, payload: dict, actor: str = "system") -> AgentTask:
    version, _ = current_profile(db, org)
    t = AgentTask(org_key=org, type=type_, status="queued", payload=json.dumps(payload), profile_version=version, rules_version=RULES_VERSION)
    db.add(t)
    db.flush()
    audit(db, org, actor, "task_queued", task_id=t.id, inputs=payload, detail=type_)
    return t


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Clinic profile
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

SECRETISH = re.compile(r"(key|secret|password|passwd|token|credential|bearer|apikey)", re.I)
DEFAULT_PLAYBOOKS = ["corrected", "resend"]


def _secret_keys(obj, path="") -> List[str]:
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if SECRETISH.search(str(k)):
                out.append(f"{path}{k}")
            out += _secret_keys(v, f"{path}{k}.")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += _secret_keys(v, f"{path}{i}.")
    return out


def current_profile(db: Session, org: str) -> Tuple[int, dict]:
    row = db.scalar(select(ClinicProfile).where(ClinicProfile.org_key == org).order_by(ClinicProfile.version.desc()).limit(1))
    if row is None:
        return 0, {"enabledPlaybooks": list(DEFAULT_PLAYBOOKS)}
    try:
        return row.version, json.loads(row.data or "{}")
    except Exception:
        return row.version, {}


def save_profile(db: Session, org: str, data: dict, who: str, note: str = "") -> int:
    """A new version of the clinic's profile. Refuses anything that looks like a credential."""
    if not isinstance(data, dict):
        raise ValueError("The profile is a JSON object.")
    bad = _secret_keys(data)
    if bad:
        raise ValueError(f"Credentials don't go in the clinic profile ({', '.join(bad[:3])}): keep them in Secret Manager.")
    if len(json.dumps(data)) > 200_000:
        raise ValueError("The profile is too large.")
    pb = data.get("enabledPlaybooks", DEFAULT_PLAYBOOKS)
    if not isinstance(pb, list) or any(p not in PLAYBOOK_KINDS for p in pb):
        raise ValueError(f"enabledPlaybooks can hold: {', '.join(PLAYBOOK_KINDS)}.")
    version, _ = current_profile(db, org)
    db.add(ClinicProfile(org_key=org, version=version + 1, data=json.dumps(data), created_by=(who or "")[:255], note=(note or "")[:255]))
    db.flush()
    audit(db, org, who, "profile_saved", inputs=data, detail=f"version {version + 1}")
    return version + 1


def profile_from_analysis(db: Session, org: str, a: "lm.Analysis") -> dict:
    """A first profile from what the files show: payer mix, contracted rates from Clinic setup. No credentials, no patients."""
    mix: Dict[str, int] = {}
    for c in a.claims.values():
        mix[c.payer or "UNKNOWN"] = mix.get(c.payer or "UNKNOWN", 0) + 1
    total = sum(mix.values()) or 1
    rates = {}
    try:
        import clinic_setup
        terms = clinic_setup.terms(db, org)
        rates = {f"{p}|{c}|{'-'.join(m)}": r for (p, c, m), r in (terms.rates or {}).items()}
    except Exception:
        pass
    return {"payerMix": {p: round(n / total, 3) for p, n in sorted(mix.items(), key=lambda x: -x[1])[:20]},
            "contractRates": rates, "enabledPlaybooks": list(DEFAULT_PLAYBOOKS), "codingPreferences": {}}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Tools: narrow, schema-checked wrappers over the existing modules
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

class LineOut(BaseModel):
    code: str
    mods: List[str] = Field(default_factory=list)
    units: float = 1
    charge: float = 0

    @field_validator("code")
    @classmethod
    def _code(cls, v):
        if not re.fullmatch(r"[A-Z0-9]{4,7}", v or ""):
            raise ValueError("not a procedure code")
        return v


class Flag(BaseModel):
    severity: str
    code: str
    message: str


class ProposalOut(BaseModel):
    """The agent's structured output for one claim. Anything that doesn't validate is not shown to a person."""
    case_id: int
    kind: str
    claim_ref: str
    payer: str
    dos: str
    old_lines: List[LineOut] = Field(default_factory=list)
    new_lines: List[LineOut] = Field(default_factory=list)
    edits: List[dict] = Field(default_factory=list)
    dollars: float = Field(ge=0)
    evidence: dict
    flags: List[Flag] = Field(default_factory=list)
    blocked: bool = False
    letter: str = ""
    placeholders: List[str] = Field(default_factory=list)
    citations: List[str] = Field(default_factory=list)
    needs_from_biller: List[str] = Field(default_factory=list)
    playbook_rules: List[int] = Field(default_factory=list)
    chart_quotes: List[str] = Field(default_factory=list)
    note_source: str = ""

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        if v not in PLAYBOOK_KINDS:
            raise ValueError("the agents propose corrected or resent claims, and appeal or reconsideration letters")
        return v


def _lines_of(edi: str) -> Tuple[Optional["lm.Claim"], List[dict]]:
    ds = lm.Dataset()
    ds.add("x.837", edi.encode())
    if not ds.claims:
        return None, []
    c = ds.claims[0]
    return c, [{"code": l.code, "mods": [m for m in l.mods if m], "units": l.units or 1, "charge": round(l.charge, 2)} for l in c.lines]


def tool_read_remittance(a: "lm.Analysis") -> dict:
    """What the payment files say, in counts and dollars (no patient data)."""
    s = a.summary()
    return {"payments": s["payments"], "claims": s["claims"], "found": s["found"], "denialRate": s["denial_rate"], "period": s["period"]}


def tool_get_claim(case) -> Tuple[dict, List[dict]]:
    """The claim as the clinic first sent it, from the 837 saved with the case."""
    import recovery
    doc = recovery._open(case)
    edi = recovery.build_corrected(doc.get("raw") or {}, [], "", "1")
    _, lines = _lines_of(edi)
    return doc, lines


def tool_get_note_excerpt(case) -> Optional[str]:
    """Phase 1 works from payment and claim files only: no visit notes are linked to these cases yet."""
    return None


def tool_check_rules(db: Session, org: str, claim: "lm.Claim") -> List[dict]:
    """The rules engine on the proposed claim. An error here blocks approval: the rules have the final say."""
    import precheck
    res = precheck.check_claims(db, org, [claim])
    ignore = ("late", "late_soon", "future", "duplicate")   # a corrected claim has its own filing window and replaces the original
    return [{"severity": f["severity"], "code": f["code"], "message": f["message"]} for f in res[0]["flags"]
            if f["severity"] in ("error", "warn") and f["code"] not in ignore] if res else []


def tool_compute_impact(case) -> float:
    return round(max(case.expected or 0.0, 0.0), 2)


def tool_propose_fix(db: Session, org: str, case, edits_override: Optional[List[dict]] = None) -> ProposalOut:
    """recovery.py's fix for the case, built as the corrected claim, then checked by the rules engine."""
    import recovery
    doc, old = tool_get_claim(case)
    used_rules: List[int] = []
    if edits_override is not None:
        edits = edits_override
    else:
        edits = recovery.edits_for(case)
        codes = {l["code"] for l in old}
        for r in active_rules(db, org, case.payer, "add_modifier"):
            e = {"op": "add_modifier", "code": r.code, "mod": r.mod}
            if r.code in codes and e not in edits and not any(l["code"] == r.code and r.mod in l["mods"] for l in old):
                edits.append(e)
                used_rules.append(r.id)
    new_edi = recovery._claim_for(case, doc, {"edits": edits}, for_claimmd=True)
    new_claim, new = _lines_of(new_edi)
    if new_claim is None:
        raise ValueError("The corrected claim couldn't be read back.")
    flags = tool_check_rules(db, org, new_claim)
    evidence = {"finding": case.title, "why": case.why, "action": case.action, "carc": case.carc,
                "carcText": lm.CARC.get(case.carc, ""), "rule": case.fix, "remarks": [e for e in (doc.get("evidence") or [])][:10],
                "note": tool_get_note_excerpt(case)}
    return ProposalOut(case_id=case.id, kind=case.kind, claim_ref=case.claim_id, payer=case.payer, dos=case.dos, old_lines=old, new_lines=new,
                       edits=edits, dollars=tool_compute_impact(case), evidence=evidence, flags=flags,
                       blocked=any(f["severity"] == "error" for f in flags), playbook_rules=used_rules)


def tool_propose_letter(db: Session, org: str, case, client=None) -> Tuple[ProposalOut, dict]:
    """agent_letters.py's letter for the case (the model writes the argument when it's on), as a proposal."""
    import agent_letters
    out, meta = agent_letters.propose_letter(db, org, case, client=client)
    evidence = {"finding": case.title, "why": case.why, "action": case.action, "carc": case.carc, "carcText": lm.CARC.get(case.carc, ""),
                "rule": case.kind, "remarks": [], "note": None}
    return ProposalOut(case_id=case.id, kind=case.kind, claim_ref=case.claim_id, payer=case.payer, dos=case.dos, dollars=tool_compute_impact(case),
                       evidence=evidence, flags=out["flags"], blocked=out["blocked"], letter=out["letter"], placeholders=out["placeholders"],
                       citations=out["citations"], needs_from_biller=out["needs_from_biller"], chart_quotes=out["chart_quotes"],
                       note_source=out["note_source"]), meta


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Running tasks
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def on_upload(db: Session, org: str, who: str, pairs: List[Tuple[str, bytes]]) -> AgentTask:
    """A clinic's 835/837 files arrive: keep them (monitor.py), queue an analysis, and run it."""
    import monitor
    scope(db, org)
    shas = [hashlib.sha256(d).hexdigest() for _, d in pairs]
    kept = monitor.add_uploads(db, org, pairs)
    t = new_task(db, org, "analyze_upload", {"files": shas, "kept": kept}, who)
    db.commit()
    run_task(db, t, who)
    return t


def run_task(db: Session, task: AgentTask, actor: str = "system") -> AgentTask:
    scope(db, task.org_key)
    move(db, task, "running", actor)
    db.commit()
    try:
        if task.type in ("analyze_upload", "nightly_sweep", "payment_check"):
            _run_analysis(db, task, actor)
            move(db, task, "done", actor)
        else:
            _run_fix(db, task, actor)
        db.commit()
    except Exception as e:
        db.rollback()
        scope(db, task.org_key)
        task = db.get(AgentTask, task.id)
        if task.status == "running":
            move(db, task, "failed", actor, f"{type(e).__name__}: {str(e)[:300]}")
            db.commit()
    return task


def _run_analysis(db: Session, task: AgentTask, actor: str):
    import monitor
    import recovery
    org = task.org_key
    a, saved = monitor.analyse(db, org, by="Althais agents")
    db.flush()
    if current_profile(db, org)[0] == 0 and (a.claims or a.remits):
        save_profile(db, org, profile_from_analysis(db, org, a), "system", "first profile, from the clinic's files")
        task.profile_version = current_profile(db, org)[0]
    rec = reconcile(db, org, a.remits, actor)
    audit(db, org, actor, "remittance_read", task_id=task.id, inputs=tool_read_remittance(a),
          detail=f"{saved.get('created', 0)} new cases, {rec['reconciled']} reconciled")
    import agent_rollout
    if agent_rollout.paused(db, org):                # payments are still matched to what was sent; nothing new is proposed
        db.commit()
        return
    _, prof = current_profile(db, org)
    enabled = prof.get("enabledPlaybooks") or DEFAULT_PLAYBOOKS
    open_cases = set(db.scalars(select(AgentProposal.case_id).where(AgentProposal.org_key == org, AgentProposal.status.in_(("open", "approved", "edited")))))
    queued_cases = set()
    for t in db.scalars(select(AgentTask).where(AgentTask.org_key == org, AgentTask.type == "fix_claim", AgentTask.status.in_(("queued", "running", "failed")))):
        try:
            queued_cases.add(int(json.loads(t.payload or "{}").get("case")))
        except Exception:
            pass
    RC = recovery.RecoveryCase
    ready = db.scalars(select(RC).where(RC.org_key == org, RC.status == "READY", RC.kind.in_([k for k in enabled if k in SUBMITTABLE]))).all()
    letters = [k for k in enabled if k in LETTER_KINDS]
    if letters:
        ready += db.scalars(select(RC).where(RC.org_key == org, RC.status == "OPEN", RC.kind.in_(letters))).all()
    done_cases = set(db.scalars(select(AgentProposal.case_id).where(AgentProposal.org_key == org, AgentProposal.status == "rejected")))
    fix_tasks = []
    for case in ready:
        if case.id in open_cases or case.id in queued_cases or case.id in done_cases:
            continue
        rule = suppressed_by(db, org, case)
        if rule is not None:
            audit(db, org, actor, "suppressed_by_playbook", task_id=task.id, inputs={"case": case.id, "rule": rule.id}, detail=f"playbook rule {rule.id}")
            continue
        fix_tasks.append(new_task(db, org, "fix_claim", {"case": case.id}, actor))
    db.commit()
    for t in fix_tasks:
        run_task(db, t, actor)
        scope(db, org)


def _run_fix(db: Session, task: AgentTask, actor: str):
    import recovery
    org = task.org_key
    cid = int(json.loads(task.payload or "{}").get("case") or 0)
    case = db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == cid))
    letter = case is not None and case.kind in LETTER_KINDS
    if case is None or case.status != ("OPEN" if letter else "READY"):
        move(db, task, "failed", actor, "The Recovery case is gone or no longer ready.")
        return
    meta = {"model": MODEL, "prompt_version": PROMPT_VERSION}
    try:
        if letter:
            out, meta = tool_propose_letter(db, org, case, client=MODEL_CLIENT)
        else:
            out = tool_propose_fix(db, org, case)
    except (ValueError, ValidationError) as e:
        move(db, task, "failed", actor, f"No proposal: {str(e)[:300]}")
        return
    doc = out.model_dump()
    p = AgentProposal(org_key=org, task_id=task.id, case_id=case.id, kind=out.kind, payer=out.payer[:128], dollars=out.dollars, status="open",
                      blocked=out.blocked, rules_version=RULES_VERSION, model=(meta.get("model") or MODEL)[:64],
                      prompt_version=(meta.get("prompt_version") or "")[:32], profile_version=task.profile_version, sealed=_seal(doc))
    db.add(p)
    db.flush()
    audit(db, org, actor, "proposal_made", task_id=task.id, proposal_id=p.id,
          inputs={"case": case.id, "edits": out.edits, "flags": doc["flags"], "model_input": meta.get("input_hash", "")},
          model=p.model, version=(p.prompt_version or RULES_VERSION),
          detail=f"{out.kind}, ${out.dollars:,.2f}" + (", blocked by the checks" if out.blocked else "") +
                 (f", playbook rules {out.playbook_rules}" if out.playbook_rules else ""))
    move(db, task, "proposed", actor)


def resume_pending(org: Optional[str] = None) -> int:
    """After a restart: run tasks still queued, and flag sends stuck mid-flight for a person to check."""
    n = 0
    orgs = [org] if org else _orgs_with_agent_rows()
    for o in orgs:
        with tenant(o) as db:
            for t in db.scalars(select(AgentTask).where(AgentTask.org_key == o, AgentTask.status == "queued").order_by(AgentTask.id)).all():
                run_task(db, t)
                n += 1
            cutoff = _now() - UNKNOWN_AFTER
            for s in db.scalars(select(AgentSubmission).where(AgentSubmission.org_key == o, AgentSubmission.status == "sending",
                                                             AgentSubmission.created_at < cutoff)).all():
                s.status, s.message = "unknown", "The send didn't finish. Check Claim.MD before trying again."
                audit(db, o, "system", "submission_unknown", proposal_id=s.proposal_id, detail=f"submission {s.id}")
            db.commit()
    return n


def _orgs_with_agent_rows() -> List[str]:
    """Clinics that have a profile. clinic_profiles is under row-level security, so the list comes from the payment
    files (no RLS) and each clinic is checked inside its own scope."""
    import monitor
    with SessionLocal() as db:
        orgs = sorted(set(db.scalars(select(monitor.PaymentFile.org_key))))
    out = []
    for o in orgs:
        with tenant(o) as db:
            if current_profile(db, o)[0]:
                out.append(o)
    return out


def payments_arrived(orgs: List[str]) -> int:
    """New payment files (ERAs Claim.MD delivered, monitor.route_era) for these clinics: read them now, so sent fixes are
    matched to the payer's answer within the hour instead of at the nightly sweep. Clinics without agents are skipped."""
    n = 0
    for o in sorted(set(orgs or [])):
        try:
            with tenant(o) as db:
                scope(db, o)
                if not current_profile(db, o)[0]:
                    continue
                t = new_task(db, o, "payment_check", {"at": _now().isoformat(timespec="minutes")})
                db.commit()
                run_task(db, t)
                n += 1
        except Exception as e:                       # noqa: BLE001  one clinic's problem doesn't stop the others
            print(f"[agent_loop] payment check skipped: {type(e).__name__}", flush=True)
    return n


def sweep_all(now: Optional[dt.datetime] = None) -> int:
    """Nightly: every clinic with a profile gets an analysis of its kept files (new READY cases become proposals, sent
    fixes get reconciled), and tasks stuck queued are resumed."""
    n = 0
    for o in _orgs_with_agent_rows():
        with tenant(o) as db:
            t = new_task(db, o, "nightly_sweep", {"at": (now or _now()).isoformat(timespec="minutes")})
            db.commit()
            run_task(db, t)
            n += 1
    resume_pending()
    return n


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Review: approve, edit, reject
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def proposal_view(p: AgentProposal) -> dict:
    doc = _unseal(p.sealed)
    return {"id": p.id, "taskId": p.task_id, "caseId": p.case_id, "kind": p.kind, "payer": p.payer, "dollars": p.dollars, "status": p.status,
            "blocked": p.blocked, "rulesVersion": p.rules_version, "model": p.model, "promptVersion": p.prompt_version,
            "profileVersion": p.profile_version, "decidedBy": p.decided_by, "reason": p.reason,
            "decidedAt": p.decided_at.isoformat(timespec="seconds") + "Z" if p.decided_at else "",
            "claimRef": doc.get("claim_ref", ""), "dos": doc.get("dos", ""), "oldLines": doc.get("old_lines", []), "newLines": doc.get("new_lines", []),
            "edits": doc.get("edits", []), "editedEdits": doc.get("edited_edits"), "evidence": doc.get("evidence", {}), "flags": doc.get("flags", []),
            "letter": doc.get("letter", ""), "placeholders": doc.get("placeholders", []), "citations": doc.get("citations", []),
            "needsFromBiller": doc.get("needs_from_biller", []), "playbookRules": doc.get("playbook_rules", []),
            "chartQuotes": doc.get("chart_quotes", []), "noteSource": doc.get("note_source", "")}


def _task_of(db, p: AgentProposal) -> AgentTask:
    return db.scalar(select(AgentTask).where(AgentTask.org_key == p.org_key, AgentTask.id == p.task_id))


def decide(db: Session, org: str, pid: int, who: str, decision: str, reason: str = "", edits: Optional[List[dict]] = None,
           attested: bool = False) -> AgentProposal:
    """A person's decision. Rejections need a reason; edits are rebuilt and re-checked by the rules before they count.
    At a real clinic a coding change also needs attested: the person checked that the visit note supports it."""
    import agent_rollout
    import recovery
    signed: List[str] = []
    scope(db, org)
    p = db.scalar(select(AgentProposal).where(AgentProposal.org_key == org, AgentProposal.id == pid))
    if p is None:
        raise LookupError("No such proposal.")
    if p.status != "open":
        raise IllegalTransition(f"This proposal was already {p.status}.")
    task = _task_of(db, p)
    reason = (reason or "").strip()[:1000]
    doc = _unseal(p.sealed)
    if decision == "reject":
        if not reason:
            raise ValueError("Say why it's rejected: the reason trains the playbooks.")
        p.status = "rejected"
    elif decision == "approve":
        if p.blocked:
            raise IllegalTransition("The checks found a problem in this proposal. Edit it, or reject it.")
        if p.kind in LETTER_KINDS and doc.get("placeholders"):
            raise IllegalTransition("Fill in the bracketed parts of the letter first (Edit).")
        signed = agent_rollout.require_attestation(org, doc.get("edits"), attested)
        p.status = "approved"
    elif decision == "edit" and p.kind in LETTER_KINDS:
        import agent_letters
        text_ = next((e.get("text") for e in (edits or []) if isinstance(e, dict) and e.get("op") == "letter"), None)
        if not isinstance(text_, str) or len(text_.strip()) < 80:
            raise ValueError("Send the edited letter: [{\"op\": \"letter\", \"text\": \"...\"}].")
        left = agent_letters.placeholders(text_)
        if left:
            raise IllegalTransition("Fill in the bracketed parts first: " + "; ".join(left[:3])[:300])
        doc.update({"edited_letter": text_[:20000], "letter": text_[:20000], "placeholders": []})
        p.sealed = _seal(doc)
        p.blocked = False                 # a person read and rewrote it
        p.status = "edited"
    elif decision == "edit":
        if not isinstance(edits, list) or not all(isinstance(e, dict) for e in edits):
            raise ValueError("Edits are a list of changes.")
        signed = agent_rollout.require_attestation(org, edits, attested)
        case = db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == p.case_id))
        if case is None:
            raise LookupError("The Recovery case is gone.")
        out = tool_propose_fix(db, org, case, edits_override=edits)
        if out.blocked:
            raise IllegalTransition("The rules engine still finds a problem: " + "; ".join(f.message for f in out.flags if f.severity == "error")[:300])
        doc.update({"edited_edits": edits, "new_lines": [l.model_dump() for l in out.new_lines], "flags": [f.model_dump() for f in out.flags]})
        p.sealed = _seal(doc)
        p.status = "edited"
    else:
        raise ValueError("Approve, edit or reject.")
    p.decided_by, p.decided_at, p.reason = (who or "")[:255], _now(), reason
    move(db, task, {"approve": "approved", "edit": "edited", "reject": "rejected"}[decision], who,
         inputs={"proposal": p.id, "edits": edits, "reason": reason})
    audit(db, org, who, f"proposal_{p.status}", task_id=task.id, proposal_id=p.id, inputs={"edits": edits, "reason": reason},
          model=p.model, detail=(f"reason given" if reason else ""))
    if signed:
        audit(db, org, who, "coding_attested", task_id=task.id, proposal_id=p.id, detail=("the visit note supports " + ", ".join(signed))[:255])
    learn_playbooks(db, org)
    _notify(db, org, "decided", p)
    db.commit()
    return p


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Submission: approved only, exactly once, never production
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def phase1_connector(org: str):
    """Test-mode clinics only: the sandbox, or Claim.MD's TEST account when the clinic is also in CLAIMMD_TEST_ORGS. None for a
    real clinic: a claim in a test account never reaches the payer, but would look sent while its deadline ran out."""
    import clearinghouse as chx
    if not is_sandbox(org):
        return None
    key = os.environ.get("CLAIMMD_TEST_ACCOUNT_KEY", "").strip()
    if key and org in {x.strip() for x in os.environ.get("CLAIMMD_TEST_ORGS", "").split("|") if x.strip()}:
        c = chx.ClaimMD(key, environment="test")
        c.label = "Claim.MD test account"
        return c
    return chx.Sandbox()


def idempotency_key(org: str, proposal_id: int, edits: List[dict]) -> str:
    """From what was approved, not from the file bytes: the 837 carries a timestamp, so it differs on every rebuild."""
    return hashlib.sha256(f"{org}|{proposal_id}|{json.dumps(edits, sort_keys=True)}".encode()).hexdigest()


def submit(db: Session, org: str, pid: int, who: str) -> dict:
    """Send one approved (or edited) proposal. Safe to call any number of times: it sends at most once."""
    import recovery
    scope(db, org)
    p = db.scalar(select(AgentProposal).where(AgentProposal.org_key == org, AgentProposal.id == pid))
    if p is None:
        raise LookupError("No such proposal.")
    if p.status not in ("approved", "edited"):
        raise IllegalTransition("Only approved proposals are sent.")
    task = _task_of(db, p)
    doc = _unseal(p.sealed)
    case = db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == p.case_id))
    if case is None:
        raise LookupError("The Recovery case is gone.")
    import agent_rollout
    if not is_sandbox(org):                          # a real clinic: prepared for the clinic to send, and counted once it says so
        return agent_rollout.hand_off(db, org, p, task, case, doc, who)
    why = agent_rollout.paused(db, org)
    if why:
        return {"ok": False, "status": "paused", "message": why + " Your approval is kept."}
    if p.kind in LETTER_KINDS:
        return _record_letter(db, org, p, task, case, doc, who)
    edits = doc.get("edited_edits") if doc.get("edited_edits") is not None else doc.get("edits", [])
    edi = recovery._claim_for(case, recovery._open(case), {"edits": edits}, for_claimmd=True)
    key = idempotency_key(org, p.id, edits)
    existing = db.scalar(select(AgentSubmission).where(AgentSubmission.idempotency_key == key))
    if existing is not None and existing.status in ("sent", "sending", "unknown"):
        return {"ok": existing.status == "sent", "status": "already_" + existing.status, "submission": existing.id, "reference": existing.reference,
                "environment": existing.environment, "message": existing.message}
    conn = phase1_connector(org)
    # claim the send: the row is committed before the clearinghouse is called
    if existing is None:
        s = AgentSubmission(org_key=org, proposal_id=p.id, idempotency_key=key, edi_sha=hashlib.sha256(edi.encode()).hexdigest(),
                            status="sending", environment=getattr(conn, "environment", ""))
        db.add(s)
        try:
            db.commit()
        except IntegrityError:                       # someone else claimed it a moment ago
            db.rollback()
            scope(db, org)
            s = db.scalar(select(AgentSubmission).where(AgentSubmission.idempotency_key == key))
            return {"ok": s.status == "sent", "status": "already_" + s.status, "submission": s.id, "reference": s.reference}
    else:                                            # a definite earlier failure: nothing reached the clearinghouse
        scope(db, org)
        took = db.execute(AgentSubmission.__table__.update()
                          .where(AgentSubmission.id == existing.id, AgentSubmission.status == "failed")
                          .values(status="sending", attempts=AgentSubmission.attempts + 1))
        db.commit()
        if took.rowcount != 1:
            return {"ok": False, "status": "busy", "message": "Another send of this claim is in progress."}
        s = db.get(AgentSubmission, existing.id)
    scope(db, org)
    audit(db, org, who, "submission_started", task_id=task.id, proposal_id=p.id, inputs={"edi_sha": s.edi_sha},
          detail=f"submission {s.id}, {s.environment}, path: clearinghouse (X12 837)")
    db.commit()
    try:
        res = conn.upload_x12(f"althais-agent-{p.id}.837", edi)
    except Exception as e:
        scope(db, org)
        s = db.get(AgentSubmission, s.id)
        s.status, s.message = "unknown", f"{type(e).__name__}: the clearinghouse may or may not have it. Check Claim.MD before retrying."
        audit(db, org, who, "submission_unknown", task_id=task.id, proposal_id=p.id, detail=f"submission {s.id}")
        db.commit()
        return {"ok": False, "status": "unknown", "submission": s.id, "message": s.message}
    scope(db, org)
    s = db.get(AgentSubmission, s.id)
    task = _task_of(db, p)
    if not res.ok:
        s.status, s.message = "failed", (res.message or "Rejected by the clearinghouse.")[:1000]
        audit(db, org, who, "submission_failed", task_id=task.id, proposal_id=p.id, detail=f"submission {s.id}")
        db.commit()
        return {"ok": False, "status": "failed", "submission": s.id, "message": s.message}
    s.status, s.reference, s.message, s.sent_at = "sent", (res.reference or "")[:128], (res.message or "")[:1000], _now()
    s.environment = res.environment or s.environment
    sent_day = dt.date.today().isoformat()
    db.add(AgentLedger(org_key=org, proposal_id=p.id, submission_id=s.id, claim_ref=case.claim_id, orig_payer_claim_id=case.payer_claim_id or "",
                       code=case.code or "", expected=p.dollars, status="waiting", sent_day=sent_day))
    case.status, case.sent_via, case.sent_at, case.reference = "SENT", "althais", _now(), s.reference
    case.basis_date = max(case.basis_date or "", sent_day)
    recovery._log(case, f"Sent by the Althais agents after {who} approved it ({s.environment}" + (f", reference {s.reference}" if s.reference else "") + ")", who)
    move(db, task, "submitted", who, inputs={"submission": s.id})
    audit(db, org, who, "submission_sent", task_id=task.id, proposal_id=p.id, inputs={"reference": s.reference},
          detail=f"submission {s.id}, {s.environment}, path: clearinghouse (X12 837)")
    _notify(db, org, "sent", p)
    db.commit()
    return {"ok": True, "status": "sent", "submission": s.id, "reference": s.reference, "environment": s.environment, "message": s.message}


def _record_letter(db: Session, org: str, p: AgentProposal, task: AgentTask, case, doc: dict, who: str) -> dict:
    """An approved letter isn't sent by Althais: the clinic mails, faxes or uploads it. Recorded once, and the ledger
    waits for the payer's answer like any other fix."""
    import recovery
    text_ = doc.get("letter") or ""
    key = idempotency_key(org, p.id, [{"op": "letter", "sha": hashlib.sha256(text_.encode()).hexdigest()}])
    existing = db.scalar(select(AgentSubmission).where(AgentSubmission.idempotency_key == key))
    if existing is not None:
        return {"ok": True, "status": "already_" + existing.status, "submission": existing.id, "environment": existing.environment,
                "message": existing.message}
    s = AgentSubmission(org_key=org, proposal_id=p.id, idempotency_key=key, edi_sha=hashlib.sha256(text_.encode()).hexdigest(), status="sent",
                        environment="clinic", reference="letter", sent_at=_now(),
                        message="Letter approved. Download it and send it to the payer's appeals address, fax or portal.")
    db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return {"ok": True, "status": "already_sent"}
    sent_day = dt.date.today().isoformat()
    db.add(AgentLedger(org_key=org, proposal_id=p.id, submission_id=s.id, claim_ref=case.claim_id, orig_payer_claim_id=case.payer_claim_id or "",
                       code=case.code or "", expected=p.dollars, status="waiting", sent_day=sent_day))
    case.status, case.sent_via, case.sent_at, case.reference = "SENT", "clinic", _now(), "letter"
    case.basis_date = max(case.basis_date or "", sent_day)
    recovery._log(case, f"Letter approved by {who} in Agent review; the clinic sends it", who)
    move(db, task, "submitted", who, inputs={"submission": s.id})
    audit(db, org, who, "letter_approved", task_id=task.id, proposal_id=p.id, inputs={"letter_sha": s.edi_sha}, detail=f"submission {s.id}, clinic sends, path: none (a letter the clinic mails or faxes)")
    db.commit()
    return {"ok": True, "status": "sent", "submission": s.id, "environment": "clinic", "reference": "letter", "message": s.message}


def attach_note(db: Session, org: str, pid: int, note: str, who: str) -> AgentProposal:
    """Keep the visit note with the case (encrypted, in the Recovery case's sealed record), retire this draft, and draft
    the letter again from the chart."""
    import recovery
    scope(db, org)
    note = (note or "").strip()
    if len(note) < 80:
        raise ValueError("Paste or upload the whole visit note.")
    p = db.scalar(select(AgentProposal).where(AgentProposal.org_key == org, AgentProposal.id == pid))
    if p is None:
        raise LookupError("No such proposal.")
    if p.kind not in LETTER_KINDS:
        raise ValueError("Visit notes are for letters.")
    if p.status != "open":
        raise IllegalTransition(f"This proposal was already {p.status}.")
    case = db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == p.case_id))
    if case is None:
        raise LookupError("The Recovery case is gone.")
    doc = recovery._open(case)
    doc["visit_note"] = note[:60000]
    case.sealed = recovery._seal(doc)
    recovery._log(case, "Visit note attached in Agent review", who)
    old_task = _task_of(db, p)
    p.status, p.reason, p.decided_by, p.decided_at = "superseded", "Redrafted from the visit note", (who or "")[:255], _now()
    move(db, old_task, "rejected", who, "Replaced by a draft from the visit note")
    audit(db, org, who, "note_attached", task_id=old_task.id, proposal_id=p.id, inputs={"note_sha": hashlib.sha256(note.encode()).hexdigest()},
          detail="visit note attached; redrafting")
    t = new_task(db, org, "fix_claim", {"case": case.id, "after": p.id}, who)
    db.commit()
    run_task(db, t, who)
    scope(db, org)
    newp = db.scalar(select(AgentProposal).where(AgentProposal.org_key == org, AgentProposal.task_id == t.id))
    if newp is None:
        t = db.get(AgentTask, t.id)
        raise ValueError(f"The new draft failed: {t.error or t.status}")
    return newp


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Playbooks: rules each clinic's billers teach the agents
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

MIN_SUPPORT = int(os.environ.get("PLAYBOOK_MIN_SUPPORT") or 3)


def _payer_key(p: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (p or "").lower())


def active_rules(db: Session, org: str, payer: str, action: str) -> List[PlaybookRule]:
    rows = db.scalars(select(PlaybookRule).where(PlaybookRule.org_key == org, PlaybookRule.status == "active", PlaybookRule.action == action)).all()
    return [r for r in rows if _payer_key(r.payer) == _payer_key(payer)]


def suppressed_by(db: Session, org: str, case) -> Optional[PlaybookRule]:
    for r in active_rules(db, org, case.payer, "suppress"):
        if (r.fix or "") == (case.fix or case.kind or "") and (not r.carc or r.carc == (case.carc or "")):
            return r
    return None


def learn_playbooks(db: Session, org: str) -> int:
    """Look at the clinic's decided proposals. The same added modifier in 3+ edits, or the same fix rejected 3+ times
    for one payer, becomes a suggested rule for an admin to switch on. Returns how many new suggestions."""
    import recovery
    decided = db.scalars(select(AgentProposal).where(AgentProposal.org_key == org, AgentProposal.status.in_(("edited", "rejected")))).all()
    adds: Dict[tuple, list] = {}
    rejects: Dict[tuple, list] = {}
    for p in decided:
        doc = _unseal(p.sealed)
        if p.status == "edited" and p.kind in SUBMITTABLE:
            before = {(e.get("op"), e.get("code"), e.get("mod")) for e in doc.get("edits") or []}
            for e in doc.get("edited_edits") or []:
                k = (e.get("op"), e.get("code"), e.get("mod"))
                if k[0] == "add_modifier" and k not in before:
                    adds.setdefault((_payer_key(p.payer), p.payer, k[1], k[2]), []).append({"proposal": p.id, "reason": p.reason[:200]})
        elif p.status == "rejected":
            case = db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == p.case_id))
            fix = (case.fix or case.kind) if case else p.kind
            carc = (case.carc or "") if case else ""
            rejects.setdefault((_payer_key(p.payer), p.payer, fix, carc), []).append({"proposal": p.id, "reason": p.reason[:200]})
    new = 0
    existing = db.scalars(select(PlaybookRule).where(PlaybookRule.org_key == org)).all()

    def find(**kw):
        return next((r for r in existing if all(getattr(r, k) == v for k, v in kw.items() if k != "payer") and _payer_key(r.payer) == kw["payer"]), None)
    for (pk, payer, code, mod), ex in adds.items():
        if len(ex) < MIN_SUPPORT:
            continue
        r = find(payer=pk, action="add_modifier", code=code, mod=mod)
        if r is None:
            r = PlaybookRule(org_key=org, payer=payer, action="add_modifier", code=code or "", mod=mod or "", status="suggested")
            db.add(r)
            existing.append(r)
            new += 1
        r.support, r.examples = len(ex), json.dumps(ex[-10:])
    for (pk, payer, fix, carc), ex in rejects.items():
        if len(ex) < MIN_SUPPORT:
            continue
        r = find(payer=pk, action="suppress", fix=fix, carc=carc)
        if r is None:
            r = PlaybookRule(org_key=org, payer=payer, action="suppress", fix=fix or "", carc=carc or "", status="suggested")
            db.add(r)
            existing.append(r)
            new += 1
        r.support, r.examples = len(ex), json.dumps(ex[-10:])
    if new:
        db.flush()
        audit(db, org, "system", "playbook_suggested", detail=f"{new} new rule suggestion(s) from reviewers' decisions")
    return new


def set_rule(db: Session, org: str, rid: int, status: str, who: str) -> PlaybookRule:
    if status not in ("active", "dismissed"):
        raise ValueError("Turn it on or dismiss it.")
    r = db.scalar(select(PlaybookRule).where(PlaybookRule.org_key == org, PlaybookRule.id == rid))
    if r is None:
        raise LookupError("No such rule.")
    r.status, r.decided_by, r.decided_at = status, (who or "")[:255], _now()
    audit(db, org, who, f"playbook_{status}", inputs={"rule": rid}, detail=f"rule {rid}: {r.action} {r.code} {r.mod} {r.fix} {r.carc}".strip())
    db.commit()
    return r


def rule_view(r: PlaybookRule) -> dict:
    if r.action == "add_modifier":
        text_ = f"For {r.payer}: always add modifier {r.mod} to {r.code}."
    else:
        text_ = f"For {r.payer}: stop proposing '{r.fix}'" + (f" for reason code {r.carc}" if r.carc else "") + "."
    return {"id": r.id, "payer": r.payer, "action": r.action, "code": r.code, "mod": r.mod, "fix": r.fix, "carc": r.carc, "status": r.status,
            "support": r.support, "text": text_, "examples": json.loads(r.examples or "[]"), "decidedBy": r.decided_by}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Reconciliation: what the next 835 says
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def reconcile(db: Session, org: str, remits: List["lm.Remit"], actor: str = "system") -> dict:
    """Match newer payments to sent fixes: paid in full, partly, or denied again. Moves their tasks to reconciled or failed."""
    out = {"reconciled": 0, "paid": 0.0, "denied": 0}
    waiting = db.scalars(select(AgentLedger).where(AgentLedger.org_key == org, AgentLedger.status == "waiting")).all()
    if not waiting:
        return out
    by_claim: Dict[str, List] = {}
    for r in remits:
        if not r.reversed:
            by_claim.setdefault(r.claim_id, []).append(r)
    for e in waiting:
        sub = db.get(AgentSubmission, e.submission_id)
        renumbered = sub.reference if sub is not None and sub.environment == "clinic" and sub.reference not in ("", "letter", e.claim_ref) else ""
        newer = [r for r in by_claim.get(e.claim_ref, []) + (by_claim.get(renumbered, []) if renumbered else []) if (r.date or "") >= e.sent_day
                 and ((r.payer_claim_id and r.payer_claim_id != e.orig_payer_claim_id) or (r.date or "") > e.sent_day)]
        if not newer:
            continue
        r = max(newer, key=lambda x: x.date or "")
        lines = [l for l in r.lines if not e.code or "," in e.code or l.code == e.code] or r.lines
        paid = round(sum(l.paid for l in lines) if lines else r.paid, 2)
        p = db.scalar(select(AgentProposal).where(AgentProposal.org_key == org, AgentProposal.id == e.proposal_id))
        task = _task_of(db, p) if p else None
        e.remit_date, e.payer_claim_id, e.check, e.reconciled_at = (r.date or "")[:10], (r.payer_claim_id or "")[:64], (r.check or "")[:64], _now()
        if paid > 0:
            e.paid = paid
            e.status = "paid" if paid + 0.01 >= e.expected else "partial"
            out["paid"] += paid
            if task and task.status == "submitted":
                move(db, task, "reconciled", actor, inputs={"ledger": e.id, "paid": paid}, detail=f"paid ${paid:,.2f} of ${e.expected:,.2f}")
        else:
            e.status = "denied"
            e.carc = (lm._denial_carc([a for l in lines for a in l.adjustments] + r.adjustments) or "")[:8]
            out["denied"] += 1
            if task and task.status == "submitted":
                move(db, task, "failed", actor, f"Denied again (reason {e.carc}).", inputs={"ledger": e.id})
        audit(db, org, actor, "ledger_reconciled", task_id=task.id if task else 0, proposal_id=e.proposal_id,
              inputs={"ledger": e.id, "paid": e.paid, "status": e.status}, detail=f"{e.status}: ${e.paid:,.2f} of ${e.expected:,.2f}")
        _notify(db, org, "reconciled", p)
        out["reconciled"] += 1
    out["paid"] = round(out["paid"], 2)
    return out


def ledger_view(db: Session, org: str) -> dict:
    rows = db.scalars(select(AgentLedger).where(AgentLedger.org_key == org).order_by(AgentLedger.id.desc()).limit(500)).all()
    done = [r for r in rows if r.status != "waiting"]
    payers = {p.id: p.payer for p in db.scalars(select(AgentProposal).where(AgentProposal.org_key == org)).all()}
    return {"rows": [{"id": r.id, "proposalId": r.proposal_id, "submissionId": r.submission_id, "expected": r.expected, "paid": r.paid,
                      "claimRef": r.claim_ref, "code": r.code, "payer": payers.get(r.proposal_id, ""),
                      "status": r.status, "sentDay": r.sent_day, "remitDate": r.remit_date, "carc": r.carc} for r in rows],
            "totals": {"sent": len(rows), "waiting": len(rows) - len(done), "expected": round(sum(r.expected for r in done), 2),
                       "paid": round(sum(r.paid for r in done), 2)}}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Test mode only: the demo clinic, and the payer's answer
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def is_sandbox(org: str) -> bool:
    import clearinghouse as chx
    return chx.environment_for(org) == "sandbox"


DEMO_CHART_DOS = "2026-11-24"         # the made-up chart's visit (data/demo_chart.txt)


def demo_chart() -> str:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "demo_chart.txt"), encoding="utf-8") as fh:
        return fh.read()


def demo_files(today: Optional[dt.date] = None) -> List[Tuple[str, bytes]]:
    """Six made-up claims with one payment file: two bundled visits that need modifier 25, a Medicare strep test that
    needs QW (three proposals), an injection without its drug and an eligibility denial (both need a person, so no
    proposal), and a clean claim."""
    t = today or dt.date.today()
    d = lambda n: (t - dt.timedelta(days=n)).isoformat()   # noqa: E731
    claims = [
        {"id": "DEMO1001", "payer": "AETNA", "ind": "CI", "dos": d(38), "lines": [("99214", [], 210.0, 1), ("12002", [], 160.0, 1)]},
        {"id": "DEMO1002", "payer": "BLUE CROSS BLUE SHIELD OF TEXAS", "ind": "BL", "dos": d(36), "lines": [("99213", [], 145.0, 1), ("12002", [], 160.0, 1)]},
        {"id": "DEMO1003", "payer": "MEDICARE PART B", "ind": "MB", "dos": d(35), "lines": [("99213", [], 145.0, 1), ("87880", [], 45.0, 1)]},
        {"id": "DEMO1004", "payer": "UNITEDHEALTHCARE", "ind": "CI", "dos": d(34), "lines": [("99213", ["25"], 145.0, 1), ("96372", [], 45.0, 1)]},
        {"id": "DEMO1005", "payer": "AETNA", "ind": "CI", "dos": d(33), "lines": [("99214", [], 210.0, 1)]},
        {"id": "DEMO1006", "payer": "CIGNA", "ind": "CI", "dos": d(32), "lines": [("99213", [], 145.0, 1)]},
        {"id": "DEMO1007", "payer": "BLUE CROSS BLUE SHIELD OF TEXAS", "ind": "BL", "dos": DEMO_CHART_DOS, "patient": ("TESTPATIENT", "MARIA"),
         "lines": [("99214", ["25"], 210.0, 1), ("12002", [], 160.0, 1), ("87880", [], 45.0, 1)]},
    ]
    p = lambda payer, ind, cl: lm.build_835(payer, d(14), cl, ind)   # noqa: E731
    remits = [
        p("AETNA", "CI", [{"id": "DEMO1001", "charge": 370.0, "paid": 160.0, "dos": d(38),
                           "lines": [("99214", [], 210.0, 0.0, 131.0, [("CO", "97", 210.0)], 1), ("12002", [], 160.0, 160.0, 160.0, [], 1)]},
                          {"id": "DEMO1005", "charge": 210.0, "paid": 0.0, "dos": d(33), "lines": [("99214", [], 210.0, 0.0, None, [("CO", "31", 210.0)], 1)]}]),
        p("BLUE CROSS BLUE SHIELD OF TEXAS", "BL", [{"id": "DEMO1002", "charge": 305.0, "paid": 150.0, "dos": d(36),
                                                     "lines": [("99213", [], 145.0, 0.0, 88.0, [("CO", "97", 145.0)], 1), ("12002", [], 160.0, 150.0, 150.0, [("CO", "45", 10.0)], 1)]}]),
        p("MEDICARE PART B", "MB", [{"id": "DEMO1003", "charge": 190.0, "paid": 89.5, "dos": d(35), "ind": "MB",
                                     "lines": [("99213", [], 145.0, 89.5, 89.5, [("CO", "45", 55.5)], 1), ("87880", [], 45.0, 0.0, 16.0, [("CO", "4", 45.0)], 1)]}]),
        p("UNITEDHEALTHCARE", "CI", [{"id": "DEMO1004", "charge": 190.0, "paid": 90.0, "dos": d(34),
                                      "lines": [("99213", ["25"], 145.0, 90.0, 90.0, [("CO", "45", 55.0)], 1), ("96372", [], 45.0, 0.0, 27.0, [("CO", "16", 45.0)], 1)]}]),
        p("CIGNA", "CI", [{"id": "DEMO1006", "charge": 145.0, "paid": 91.0, "dos": d(32), "lines": [("99213", [], 145.0, 91.0, 91.0, [("CO", "45", 54.0)], 1)]}]),
        lm.build_835("BLUE CROSS BLUE SHIELD OF TEXAS", d(4), [{"id": "DEMO1007", "charge": 415.0, "paid": 185.0, "dos": DEMO_CHART_DOS,
                      "lines": [("99214", ["25"], 210.0, 0.0, 124.0, [("CO", "50", 210.0)], 1), ("12002", [], 160.0, 150.0, 150.0, [("CO", "45", 10.0)], 1),
                                ("87880", [], 45.0, 35.0, 35.0, [("CO", "45", 10.0)], 1)]}], "BL"),
    ]
    files = [("demo-claims.837", lm.build_837(claims).encode())]
    files += [(f"demo-payments-{i + 1}.835", r.encode()) for i, r in enumerate(remits)]
    return files


def reset_demo(db: Session, org: str, who: str) -> dict:
    """Test-mode clinics only: clear the agents' work, Recovery cases and kept files, then load the demo claims. The audit
    log is append-only, so it keeps everything and records the reset."""
    import monitor
    import recovery
    if not is_sandbox(org):
        raise PermissionError("Only a clinic in test mode can be reset.")
    scope(db, org)
    for model in (AgentLedger, AgentSubmission, AgentProposal, AgentTask, ClinicProfile, PlaybookRule):
        db.execute(model.__table__.delete().where(model.org_key == org))
    db.execute(recovery.RecoveryCase.__table__.delete().where(recovery.RecoveryCase.org_key == org))
    db.execute(monitor.PaymentFile.__table__.delete().where(monitor.PaymentFile.org_key == org))
    audit(db, org, who, "demo_reset", detail="test-mode clinic reset and loaded with demo claims")
    save_profile(db, org, {"enabledPlaybooks": list(PLAYBOOK_KINDS)}, who, "test clinic: every playbook on")
    db.commit()
    t = on_upload(db, org, who, demo_files())
    scope(db, org)
    n = len(db.scalars(select(AgentProposal.id).where(AgentProposal.org_key == org, AgentProposal.status == "open")).all())
    return {"task": t.id, "proposals": n}


def simulate_answer(db: Session, org: str, who: str) -> dict:
    """Test-mode clinics only: the payer's 835 for every fix still waiting, paying what was expected. Labeled as a test
    file, and run through the same upload path a real payment file takes."""
    if not is_sandbox(org):
        raise PermissionError("The payer's answer can only be simulated for a clinic in test mode.")
    scope(db, org)
    waiting = db.scalars(select(AgentLedger).where(AgentLedger.org_key == org, AgentLedger.status == "waiting")).all()
    if not waiting:
        return {"answered": 0}
    today = dt.date.today().isoformat()
    by_payer: Dict[Tuple[str, str], List[dict]] = {}
    for e in waiting:
        p = db.scalar(select(AgentProposal).where(AgentProposal.org_key == org, AgentProposal.id == e.proposal_id))
        doc = _unseal(p.sealed) if p else {}
        new = doc.get("new_lines") or []
        lines = [l for l in new if not e.code or l["code"] == e.code] or new[:1]
        paid_each = round(e.expected / max(len(lines), 1), 2)
        ind = "MB" if "MEDICARE" in (p.payer if p else "").upper() else "CI"
        by_payer.setdefault((p.payer if p else "PAYER", ind), []).append({
            "id": e.claim_ref, "charge": sum(l["charge"] for l in lines), "paid": round(paid_each * len(lines), 2), "dos": doc.get("dos") or today, "ind": ind,
            "lines": [(l["code"], l["mods"], l["charge"], paid_each, paid_each, [("CO", "45", round(max(l["charge"] - paid_each, 0), 2))], l["units"])
                      for l in lines]})
    files = []
    for (payer, ind), claims in by_payer.items():
        text_ = lm.build_835(payer, today, claims, ind)
        for c in claims:                                  # the answer to a corrected claim carries a new payer claim number
            text_ = text_.replace(f"*ICN{c['id']}*", f"*ICN{c['id']}R*")
        files.append((f"TEST-payer-answer-{len(files) + 1}.835", text_.encode()))
    audit(db, org, who, "test_answer_simulated", detail=f"{len(waiting)} test payments generated (test mode)")
    db.commit()
    t = on_upload(db, org, who, files)
    return {"answered": len(waiting), "task": t.id}


def summary(db: Session, org: str) -> dict:
    """The pipeline strip: found -> proposed -> approved -> sent -> paid."""
    import recovery
    scope(db, org)
    cases = db.scalars(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org,
                                                         recovery.RecoveryCase.status.in_(recovery.OPEN_STATES + ("RECOVERED", "PARTIAL")))).all()
    props = db.scalars(select(AgentProposal).where(AgentProposal.org_key == org)).all()
    led = db.scalars(select(AgentLedger).where(AgentLedger.org_key == org)).all()
    sent_ids = {e.proposal_id for e in led}

    def tot(xs, f):
        return {"count": len(xs), "dollars": round(sum(f(x) for x in xs), 2)}
    return {"found": tot(cases, lambda c: c.expected or 0),
            "proposed": tot([p for p in props if p.status == "open"], lambda p: p.dollars),
            "approved": tot([p for p in props if p.status in ("approved", "edited") and p.id not in sent_ids], lambda p: p.dollars),
            "sent": tot([e for e in led if e.status == "waiting"], lambda e: e.expected),
            "paid": tot([e for e in led if e.status in ("paid", "partial")], lambda e: e.paid),
            "rejected": len([p for p in props if p.status == "rejected"]), "testMode": is_sandbox(org)}
