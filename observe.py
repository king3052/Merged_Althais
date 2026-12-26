"""Workflow observation (the Observer extension's server side): ingest, admin settings, maps, opportunities, handoff.

    the Observer extension (observer/) ──POST /api/observe/ingest──► observe_events (30 days, then purged)
                                                                       │
                                     observe_mining: sessions → screen map → repeated workflows → hours/week
                                                                       │
                       /observe: process map, opportunities (hours + dollars), staff "does this match?", hand to a teammate

What's stored is only what the extension already reduced to screens, buttons and field types. The server checks every
event again (check_event: the exact schema, only the clinic's sites, only vocabulary words, nothing that looks like an
identifier) and refuses the whole batch if one fails; refused content is never stored or logged, only that it happened.

Tables are per clinic with the same row-level security as the agent tables (agent_loop.enable_rls's policy). People are
recorded only with consent: an admin records each staff member's written consent and pairs their browser with a one-time
code; revoking a person revokes their browsers and deletes what they recorded. "Delete everything" deletes every step.

Endpoints (clinic admins configure; billers and admins see the map and opportunities):
    POST /api/observe/ingest                device token: {"events": [...]}
    POST /api/observe/pair                  {"code"}: a one-time pairing code -> a device token (shown once)
    GET  /api/observe/policy                device token: is recording allowed now, on which sites
    GET  /api/observe                       settings, staff, devices, counts
    PUT  /api/observe/settings              admin: sites, dates, extra words, on/off, retention, staff hourly cost
    POST /api/observe/staff                 admin: {name, consentDate, consentNote} (written consent, recorded)
    POST /api/observe/staff/{id}/pair       admin: a pairing code for that person's browser (24 hours, once)
    DELETE /api/observe/staff/{id}          admin: revoke the person, their browsers and delete their steps
    DELETE /api/observe/devices/{id}        admin: revoke one browser
    GET  /api/observe/extension.zip         admin: this clinic's build of the extension
    DELETE /api/observe/data                admin: {"confirm": "DELETE"} every recorded step and validation
    GET  /api/observe/map                   the screen map and the repeated workflows, with hours, re-keying, dollars
    POST /api/observe/workflows/{key}/validate   {"verdict": "yes"|"no", "note"}: does this match how you work?
    POST /api/observe/workflows/{key}/handoff    admin: hand the workflow to a teammate (Denials, Follow-up…)
    POST /api/observe/leak-check            admin, test-mode clinics only: {"terms": [...]} a test system's fake identifiers,
                                            searched for in every stored step (counts only; the terms aren't kept)
    POST /api/observe/demo                  admin, test-mode clinics only: a made-up recording to see the dashboard
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import re
import secrets
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, func, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

import agent_loop as al
import observe_mining as om
import tenancy
from auth import Base, engine

router = APIRouter()
HERE = Path(__file__).resolve().parent
MAX_BATCH, MAX_BODY = 200, 512 * 1024
RETENTION_DEFAULT, RETENTION_RANGE = 30, (7, 90)
PAIR_HOURS = 24
_now = lambda: dt.datetime.utcnow()   # noqa: E731


# ── tables ─────────────────────────────────────────────────────────────────────────────────────────────────────

class ObsSettings(Base):
    __tablename__ = "observe_settings"
    org_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    doc: Mapped[str] = mapped_column(Text, default="{}")
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class ObsStaff(Base):
    __tablename__ = "observe_staff"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(80))                  # a staff member, not a patient: shown to the clinic's admins
    consent_date: Mapped[str] = mapped_column(String(10))
    consent_note: Mapped[str] = mapped_column(String(200), default="")
    consent_by: Mapped[str] = mapped_column(String(255))
    revoked_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class ObsDevice(Base):
    __tablename__ = "observe_devices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    staff_id: Mapped[int] = mapped_column(Integer, index=True)
    pair_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    pair_expires: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    paired_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    last_seen: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class ObsEvent(Base):
    __tablename__ = "observe_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    device_id: Mapped[int] = mapped_column(Integer, index=True)
    staff_id: Mapped[int] = mapped_column(Integer, index=True)
    user_hash: Mapped[str] = mapped_column(String(64))
    session_id: Mapped[str] = mapped_column(String(64))
    ts: Mapped[int] = mapped_column(BigInteger, index=True)
    type: Mapped[str] = mapped_column(String(16))
    app: Mapped[str] = mapped_column(String(24))
    screen_sig: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(12))
    label: Mapped[str] = mapped_column(String(40), default="")
    field_type: Mapped[str] = mapped_column(String(20), default="")
    pos: Mapped[str] = mapped_column(String(120), default="")
    received_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)


class ObsValidation(Base):
    __tablename__ = "observe_validations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    workflow_key: Mapped[str] = mapped_column(String(32), index=True)
    verdict: Mapped[str] = mapped_column(String(8))
    note: Mapped[str] = mapped_column(String(300), default="")
    by: Mapped[str] = mapped_column(String(255))
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class ObsHandoff(Base):
    __tablename__ = "observe_handoffs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    workflow_key: Mapped[str] = mapped_column(String(32), index=True)
    teammate: Mapped[str] = mapped_column(String(24))
    baseline: Mapped[str] = mapped_column(Text, default="{}")       # the workflow as measured when it was handed off
    task_id: Mapped[int] = mapped_column(Integer, default=0)
    by: Mapped[str] = mapped_column(String(255))
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


TABLES = ("observe_settings", "observe_staff", "observe_devices", "observe_events", "observe_validations", "observe_handoffs")
Base.metadata.create_all(engine, tables=[Base.metadata.tables[t] for t in TABLES])
# observe_devices stays outside row-level security: a browser's token (or pairing code) is looked up by its hash before the
# clinic is known. It holds only ids, hashes and times; every other read of it filters by clinic.
RLS_TABLES = tuple(t for t in TABLES if t != "observe_devices")


def enable_rls(conn) -> bool:
    """The agent tables' row-level security policy, on these tables (Postgres only; idempotent; FORCE binds the owner)."""
    if conn.dialect.name != "postgresql":
        return False
    for t in RLS_TABLES:
        conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
        conn.execute(text(f"DROP POLICY IF EXISTS {t}_tenant ON {t}"))
        conn.execute(text(f"CREATE POLICY {t}_tenant ON {t} USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                          f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
    return True


try:
    with engine.begin() as _c:
        enable_rls(_c)
except Exception as _e:                  # never take the app down; agent_review's status shows the agent tables' state
    print(f"[OBSERVE] row-level security not enabled: {type(_e).__name__}", flush=True)


# ── the vocabulary, from the extension itself (one list, read by both) ─────────────────────────────────────────

def _js_list(name: str) -> List[str]:
    src = (HERE / "observer" / "src" / "sanitize.js").read_text()
    m = re.search(r"var " + name + r" = \[(.*?)\];", src, re.S)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


ROUTE_WORDS, SCREENS, LABELS = _js_list("ROUTE_WORDS"), _js_list("SCREENS"), _js_list("LABELS")
EVENT_TYPES = ("screen", "click", "field_edited", "form_submit")
EVENT_KEYS = {"clinic_id", "user_hash", "session_id", "ts", "type", "screen_sig", "element", "app"}
ELEMENT_KEYS = {"role", "label", "fieldType", "pos"}
HEX = re.compile(r"[a-f0-9]{16,64}")
POS = re.compile(r"([a-z][a-z0-9-]{0,15}|x):(\d{1,2}|n)(>([a-z][a-z0-9-]{0,15}|x):(\d{1,2}|n)){0,5}")
SIG = re.compile(r"([a-z0-9.-]+)(/[^ |]*)( \| (.+))?")


def _norm(w: str) -> str:
    return re.sub(r"\s+", " ", str(w or "").lower()).strip()


def vocab(settings: dict) -> dict:
    extra = lambda k: [_norm(w) for w in settings.get(k) or [] if _safe_word(_norm(w))]   # noqa: E731
    return {"routes": set(map(_norm, ROUTE_WORDS)) | set(extra("route_words")), "screens": set(map(_norm, SCREENS)) | set(extra("screens")),
            "labels": set(map(_norm, LABELS)) | set(extra("labels"))}


def _safe_word(w: str) -> bool:
    return bool(w) and len(w) <= 40 and not re.search(r"\d{3,}", w) and not re.search(r"[@?#=&%]", w)


def check_event(ev, settings: dict, v: dict) -> str:
    """The server's own check of one event (the same rules as the extension's sanitize.problem). "" if it's clean."""
    if not isinstance(ev, dict) or set(ev) != EVENT_KEYS:
        return "fields"
    if not isinstance(ev["user_hash"], str) or not HEX.fullmatch(ev["user_hash"]) or not isinstance(ev["session_id"], str) or not HEX.fullmatch(ev["session_id"]):
        return "ids"
    if ev["clinic_id"] != settings.get("clinic_id"):
        return "clinic"
    if not isinstance(ev["ts"], (int, float)) or isinstance(ev["ts"], bool) or not (1.5e12 < ev["ts"] < 4e12):
        return "ts"
    if ev["type"] not in EVENT_TYPES:
        return "type"
    apps = {d["host"]: d["app"] for d in settings.get("domains") or []}
    e = ev["element"]
    if not isinstance(e, dict) or set(e) != ELEMENT_KEYS:
        return "element"
    if not isinstance(e["role"], str) or not re.fullmatch(r"[a-z]{1,12}", e["role"]):
        return "role"
    if e["label"] is not None and (not isinstance(e["label"], str) or e["label"] not in v["labels"]):
        return "label"
    if e["fieldType"] is not None and (not isinstance(e["fieldType"], str) or not re.fullmatch(r"[a-z_]{1,20}", e["fieldType"])):
        return "fieldType"
    if e["pos"] is not None and (not isinstance(e["pos"], str) or not POS.fullmatch(e["pos"])):
        return "pos"
    m = SIG.fullmatch(ev["screen_sig"]) if isinstance(ev["screen_sig"], str) and len(ev["screen_sig"]) <= 300 else None
    if not m:
        return "screen"
    if m.group(1) not in apps or ev["app"] != apps[m.group(1)]:
        return "site"
    if any(s not in ("", ":x") and s not in v["routes"] for s in m.group(2).split("/")[1:]):
        return "path"
    if m.group(4) and m.group(4) not in v["screens"]:
        return "screen name"
    return ""


# ── settings ───────────────────────────────────────────────────────────────────────────────────────────────────

def _slug(org: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", org.lower()).strip("-")[:40] or "clinic"
    return f"{s}-{hashlib.sha256(org.encode()).hexdigest()[:6]}"


def settings(db: Session, org: str) -> dict:
    row = db.get(ObsSettings, org)
    doc = json.loads(row.doc) if row else {}
    doc.setdefault("clinic_id", _slug(org))
    doc.setdefault("clinic_name", org[:60])
    doc.setdefault("domains", [])
    doc.setdefault("enabled", False)
    doc.setdefault("retention_days", RETENTION_DEFAULT)
    doc.setdefault("hourly_cost", 25.0)
    for k in ("route_words", "screens", "labels"):
        doc.setdefault(k, [])
    return doc


def save_settings(db: Session, org: str, body: dict, who: str, server: str) -> dict:
    from observer import build as ob
    cur = settings(db, org)
    doc = dict(cur)
    for k in ("clinic_name", "domains", "route_words", "screens", "labels", "window_start", "window_end", "enabled", "retention_days", "hourly_cost", "screen_frame"):
        if k in body:
            doc[k] = body[k]
    doc["retention_days"] = int(min(max(int(doc.get("retention_days") or RETENTION_DEFAULT), RETENTION_RANGE[0]), RETENTION_RANGE[1]))
    doc["hourly_cost"] = round(min(max(float(doc.get("hourly_cost") or 25.0), 5.0), 300.0), 2)
    doc["enabled"] = bool(doc.get("enabled"))
    if doc["domains"]:
        p = ob.check(dict(doc, server=server), dev=al.is_sandbox(org))       # the same rules as a build: one bad site, no save
        doc.update({k: p[k] for k in ("domains", "route_words", "screens", "labels", "clinic_name", "screen_frame")})
    row = db.get(ObsSettings, org)
    if row is None:
        row = ObsSettings(org_key=org)
        db.add(row)
    row.doc, row.updated_by, row.updated_at = json.dumps(doc), who, _now()
    al.audit(db, org, who, "observe_settings", detail=f"sites: {', '.join(d['host'] for d in doc['domains'])}; on: {doc['enabled']}")
    db.commit()
    return doc


def _window_ok(doc: dict, today: Optional[str] = None) -> bool:
    today = today or _now().date().isoformat()
    return not (doc.get("window_start") and today < doc["window_start"]) and not (doc.get("window_end") and today > doc["window_end"])


def recording_allowed(doc: dict) -> bool:
    return bool(doc.get("enabled")) and bool(doc.get("domains")) and _window_ok(doc)


# ── staff, pairing, devices ────────────────────────────────────────────────────────────────────────────────────

def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def add_staff(db: Session, org: str, name: str, consent_date: str, note: str, who: str) -> ObsStaff:
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:80]
    if not name:
        raise ValueError("Name the person.")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(consent_date or "")):
        raise ValueError("Give the date they signed the consent (YYYY-MM-DD).")
    s = ObsStaff(org_key=org, name=name, consent_date=consent_date, consent_note=str(note or "")[:200], consent_by=who)
    db.add(s)
    db.flush()
    al.audit(db, org, who, "observe_consent_recorded", detail=f"staff {s.id}, signed {consent_date}")
    db.commit()
    return s


def pairing_code(db: Session, org: str, staff_id: int, who: str) -> str:
    s = db.scalar(select(ObsStaff).where(ObsStaff.org_key == org, ObsStaff.id == staff_id, ObsStaff.revoked_at.is_(None)))
    if s is None:
        raise ValueError("No such person, or their consent was withdrawn.")
    code = "-".join(secrets.token_hex(2).upper() for _ in range(3))       # e.g. 4F2A-91C0-7B3E
    db.add(ObsDevice(org_key=org, staff_id=s.id, pair_hash=_h(code), pair_expires=_now() + dt.timedelta(hours=PAIR_HOURS)))
    al.audit(db, org, who, "observe_pairing_code", detail=f"staff {s.id}")
    db.commit()
    return code


def pair(code: str) -> Optional[str]:
    """A pairing code (any clinic) -> a device token, once. The code is found by its hash; the clinic comes from its row."""
    from auth import SessionLocal
    with SessionLocal() as db:
        d = tenancy.owned(db, select(ObsDevice).where(ObsDevice.pair_hash == _h(str(code or "").strip().upper()), ObsDevice.token_hash == "",
                                                      ObsDevice.revoked_at.is_(None)))
        if d is None or (d.pair_expires and d.pair_expires < _now()):
            return None
        org = d.org_key
    with al.tenant(org) as db:
        d = db.scalar(select(ObsDevice).where(ObsDevice.org_key == org, ObsDevice.pair_hash == _h(str(code).strip().upper()), ObsDevice.token_hash == ""))
        if d is None:
            return None
        token = "obs_" + secrets.token_urlsafe(32)
        d.token_hash, d.pair_hash, d.paired_at = _h(token), "", _now()
        al.audit(db, org, "observer", "observe_device_paired", detail=f"device {d.id}, staff {d.staff_id}")
        db.commit()
        return token


def device_of(authorization: str):
    """(org, device, staff) for a bearer token, or None. Looked up by the token's hash, then read in that clinic's scope."""
    from auth import SessionLocal
    tok = (authorization or "").removeprefix("Bearer ").strip()
    if not tok.startswith("obs_"):
        return None
    with SessionLocal() as db:
        d = tenancy.owned(db, select(ObsDevice).where(ObsDevice.token_hash == _h(tok), ObsDevice.revoked_at.is_(None)))
        if d is None:
            return None
        return d.org_key, d.id, d.staff_id


def revoke_staff(db: Session, org: str, staff_id: int, who: str) -> int:
    s = db.scalar(select(ObsStaff).where(ObsStaff.org_key == org, ObsStaff.id == staff_id))
    if s is None:
        raise ValueError("No such person.")
    s.revoked_at = s.revoked_at or _now()
    for d in db.scalars(select(ObsDevice).where(ObsDevice.org_key == org, ObsDevice.staff_id == staff_id)):
        d.revoked_at = d.revoked_at or _now()
    n = db.execute(ObsEvent.__table__.delete().where(ObsEvent.org_key == org, ObsEvent.staff_id == staff_id)).rowcount
    al.audit(db, org, who, "observe_staff_revoked", detail=f"staff {staff_id}; {n} steps deleted")
    db.commit()
    return n


def delete_all(db: Session, org: str, who: str) -> int:
    n = db.execute(ObsEvent.__table__.delete().where(ObsEvent.org_key == org)).rowcount
    db.execute(ObsValidation.__table__.delete().where(ObsValidation.org_key == org))
    al.audit(db, org, who, "observe_data_deleted", detail=f"{n} steps and every validation deleted")
    db.commit()
    return n


# ── ingest ─────────────────────────────────────────────────────────────────────────────────────────────────────

_rate: Dict[int, List[float]] = {}


def _limited(device_id: int, per_min: int = 60) -> bool:
    now = time.time()
    hits = [t for t in _rate.get(device_id, []) if now - t < 60]
    hits.append(now)
    _rate[device_id] = hits
    return len(hits) > per_min


# Called with (db, org, staff_id, events) after a batch is stored, in the same clinic-scoped session. A listener's failure
# never affects ingestion (the clinic program registers one: clinic_program/observation.py).
INGEST_HOOKS: list = []


def ingest(org: str, device_id: int, staff_id: int, events) -> dict:
    with al.tenant(org) as db:
        doc = settings(db, org)
        if not recording_allowed(doc):
            return {"ok": False, "status": 403, "error": "Observation is off for this clinic right now."}
        if not isinstance(events, list) or not 0 < len(events) <= MAX_BATCH:
            return {"ok": False, "status": 400, "error": f"Send 1 to {MAX_BATCH} events."}
        v = vocab(doc)
        reasons = [check_event(e, doc, v) for e in events]
        bad = [r for r in reasons if r]
        if bad:                                               # the whole batch, and nothing of it is kept or echoed
            al.audit(db, org, f"device:{device_id}", "observe_batch_refused", detail=f"{len(bad)} of {len(events)}: {', '.join(sorted(set(bad)))}")
            db.commit()
            return {"ok": False, "status": 422, "error": "The batch didn't pass the server's check; nothing was stored.", "refused": len(bad)}
        for e in events:
            el = e["element"]
            db.add(ObsEvent(org_key=org, device_id=device_id, staff_id=staff_id, user_hash=e["user_hash"], session_id=e["session_id"],
                            ts=int(e["ts"]), type=e["type"], app=e["app"], screen_sig=e["screen_sig"], role=el["role"],
                            label=el["label"] or "", field_type=el["fieldType"] or "", pos=el["pos"] or ""))
        d = db.get(ObsDevice, device_id)
        if d is not None:
            d.last_seen = _now()
        db.commit()
        for fn in list(INGEST_HOOKS):
            try:
                fn(db, org, staff_id, events)
                db.commit()
            except Exception as ex:                    # noqa: BLE001
                db.rollback()
                print(f"[observe] ingest hook {getattr(fn, '__name__', fn)} failed: {type(ex).__name__}", flush=True)
        return {"ok": True, "stored": len(events)}


def purge_all(now: Optional[dt.datetime] = None) -> int:
    """Daily: delete steps older than each clinic's retention (30 days unless the clinic set 7 to 90)."""
    now = now or _now()
    n = 0
    orgs = all_orgs()
    for org in orgs:
        try:
            with al.tenant(org) as db:
                days = settings(db, org)["retention_days"]
                n += db.execute(ObsEvent.__table__.delete().where(ObsEvent.org_key == org,
                                                                  ObsEvent.received_at < now - dt.timedelta(days=days))).rowcount
                db.commit()
        except Exception as e:                                # noqa: BLE001
            print(f"[OBSERVE] purge skipped one clinic: {type(e).__name__}", flush=True)
    return n


def all_orgs() -> List[str]:
    """Every clinic with a user. The observe tables are under row-level security, so they can't list clinics themselves."""
    import billing_activation as ba
    from auth import SessionLocal, User
    out = set()
    with SessionLocal() as db:
        for u in db.scalars(select(User)):
            try:
                out.add(ba.org_of(u))
            except Exception:
                continue
    return sorted(o for o in out if o)


# ── maps, opportunities, validation, handoff ───────────────────────────────────────────────────────────────────

TEAMMATE_FOR = {"denial_follow_up": [("denials", "Denials"), ("followup", "Follow-up")], "claim_entry": [("presend", "Pre-send")],
                "eligibility": [], "payment_posting": [], "prior_auth": [], "other": []}


def _events(db: Session, org: str, days: int = 30) -> List[dict]:
    since = int((time.time() - days * 86400) * 1000)
    rows = db.scalars(select(ObsEvent).where(ObsEvent.org_key == org, ObsEvent.ts >= since).order_by(ObsEvent.ts)).all()
    return [{"user_hash": r.user_hash, "session_id": r.session_id, "ts": r.ts, "type": r.type, "app": r.app, "screen_sig": r.screen_sig,
             "element": {"role": r.role, "label": r.label or None, "fieldType": r.field_type or None, "pos": r.pos or None}} for r in rows]


def _denial_dollars(db: Session, org: str, days: int = 30) -> Optional[dict]:
    """From the clinic's own 835s in Althais: denials found per week and the average dollars expected back on each."""
    import recovery
    since = _now() - dt.timedelta(days=days)
    rows = db.scalars(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.category == "denial",
                                                          recovery.RecoveryCase.created_at >= since)).all()
    if not rows:
        return None
    per_week = len(rows) / days * 7
    avg = sum(r.expected for r in rows) / len(rows)
    return {"denialsPerWeek": round(per_week, 1), "avgExpected": round(avg, 2), "dollarsPerWeek": round(per_week * avg, 2), "days": days,
            "basis": "estimated", "how": f"{len(rows)} denials in your payment files over {days} days = {per_week:.1f} a week, x ${avg:,.2f} "
                                          f"average expected back = ${per_week * avg:,.0f} a week this workflow handles"}


def overview(db: Session, org: str) -> dict:
    doc = settings(db, org)
    ev = _events(db, org)
    sess = om.sessions(ev) if ev else []
    flows = om.workflows(sess) if sess else []
    vals = db.scalars(select(ObsValidation).where(ObsValidation.org_key == org).order_by(ObsValidation.at)).all()
    hands = db.scalars(select(ObsHandoff).where(ObsHandoff.org_key == org).order_by(ObsHandoff.at)).all()
    money = _denial_dollars(db, org)
    for w in flows:
        mine = [x for x in vals if x.workflow_key == w["key"]]
        w["validations"] = {"yes": sum(1 for x in mine if x.verdict == "yes"), "no": sum(1 for x in mine if x.verdict == "no"),
                            "notes": [x.note for x in mine if x.note][-5:]}
        w["validated"] = w["validations"]["yes"] > 0 and w["validations"]["yes"] >= w["validations"]["no"]
        w["staffCostPerWeek"] = round(w["hoursPerWeek"] * doc["hourly_cost"], 2)
        w["dollars"] = money if w["kind"] == "denial_follow_up" else None
        w["teammates"] = [{"key": k, "name": n} for k, n in TEAMMATE_FOR.get(w["kind"], [])]
        h = next((x for x in reversed(hands) if x.workflow_key == w["key"]), None)
        if h is not None:
            base = json.loads(h.baseline)
            now = om.hours_since(ev, w, int(h.at.replace(tzinfo=dt.timezone.utc).timestamp() * 1000))
            w["handoff"] = {"teammate": h.teammate, "at": h.at.isoformat() + "Z", "by": h.by, "baselineHours": base.get("hoursPerWeek"),
                            "since": now}
    scr = [e for e in ev if e["type"] == "screen"]
    act = [e for e in ev if e["type"] == "click"]
    coverage = {"screensNamed": round(sum(1 for e in scr if " | " in e["screen_sig"]) / len(scr), 2) if scr else None,
                "clicksLabelled": round(sum(1 for e in act if e["element"]["label"]) / len(act), 2) if act else None,
                "unnamedScreens": [k for k, _ in om.Counter(e["screen_sig"] for e in scr if " | " not in e["screen_sig"]).most_common(8)]}
    return {"settings": doc, "allowed": recording_allowed(doc), "steps": len(ev), "sessions": len(sess), "coverage": coverage,
            "people": len({e["user_hash"] for e in ev}), "map": om.screen_map(sess) if sess else {"nodes": [], "edges": []}, "workflows": flows,
            "testMode": al.is_sandbox(org)}


def validate(db: Session, org: str, key: str, verdict: str, note: str, who: str) -> dict:
    if verdict not in ("yes", "no"):
        raise ValueError('verdict is "yes" or "no".')
    db.add(ObsValidation(org_key=org, workflow_key=key[:32], verdict=verdict, note=re.sub(r"\s+", " ", str(note or ""))[:300], by=who))
    db.commit()
    return {"ok": True}


def handoff(db: Session, org: str, key: str, teammate: str, who: str) -> dict:
    """Hand a validated workflow to a teammate: record the baseline, and run that teammate now so its proposals land in
    the review queue (agent_loop: a person still approves every claim). Hours are measured again from the next steps."""
    ov = overview(db, org)
    w = next((x for x in ov["workflows"] if x["key"] == key), None)
    if w is None:
        raise ValueError("No such workflow in the last 30 days.")
    if not w["validated"]:
        raise ValueError("Have someone who does this work confirm the map first.")
    allowed = {k for k, _ in TEAMMATE_FOR.get(w["kind"], [])}
    if teammate not in allowed:
        raise ValueError("No teammate does this kind of work yet." if not allowed else f"Hand it to one of: {', '.join(sorted(allowed))}.")
    base = {k: w[k] for k in ("name", "kind", "runs", "runsPerWeek", "hoursPerWeek", "medianMinutes", "daysObserved", "rekeyed", "screens")}
    task_id = 0
    if teammate in ("denials", "followup") and al.current_profile(db, org)[0]:
        t = al.new_task(db, org, "payment_check", {"at": _now().isoformat(timespec="minutes"), "why": "observed workflow handed off"}, who)
        db.commit()
        al.run_task(db, t, who)
        al.scope(db, org)
        task_id = t.id
    db.add(ObsHandoff(org_key=org, workflow_key=key, teammate=teammate, baseline=json.dumps(base), task_id=task_id, by=who))
    al.audit(db, org, who, "observe_handoff", detail=f"{w['name']} -> {teammate}; baseline {w['hoursPerWeek']} h/week")
    db.commit()
    open_n = db.scalar(select(func.count()).select_from(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.status == "open")) or 0
    return {"ok": True, "teammate": teammate, "baselineHours": w["hoursPerWeek"], "openProposals": open_n, "where": "/agent-review"}


def leak_check(db: Session, org: str, terms: List[str]) -> dict:
    """Test-mode clinics: search every stored step for identifiers from a test system (a sandbox's made-up patients).
    The terms are only compared, never stored or logged; the answer is counts per term."""
    terms = [re.sub(r"\s+", " ", str(t)).strip() for t in terms if str(t).strip()][:500]
    rows = db.scalars(select(ObsEvent).where(ObsEvent.org_key == org)).all()
    blob = "\n".join(" ".join([r.screen_sig, r.label, r.field_type, r.pos, r.role, r.app, r.user_hash, r.session_id]) for r in rows).lower()
    hits = {}
    for t in terms:
        w = t.lower()
        pat = r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])" if len(w) <= 4 else re.escape(w)
        n = len(re.findall(pat, blob))
        if n:
            hits[t] = n
    al.audit(db, org, "admin", "observe_leak_check", detail=f"{len(terms)} terms, {len(rows)} steps, {len(hits)} found")
    db.commit()
    return {"steps": len(rows), "terms": len(terms), "found": hits}


# ── the made-up recording for test-mode clinics ────────────────────────────────────────────────────────────────

DEMO_SITES = [{"host": "ehr.test", "app": "ehr"}, {"host": "clearinghouse.test", "app": "clearinghouse"}, {"host": "payer.test", "app": "payer_portal"}]


def demo_events(clinic_id: str, days: int = 5, people: int = 3, seed: int = 7) -> List[dict]:
    """Three made-up billers over five working days: denial follow-ups across the EHR, payer portal and clearinghouse
    (with the member ID copied and re-typed), some eligibility checks, and ordinary clicking in between."""
    import random
    rnd = random.Random(seed)
    out: List[dict] = []
    today = dt.datetime.utcnow().replace(hour=14, minute=0, second=0, microsecond=0)
    E = lambda sig, app, typ="screen", role="page", label=None, ft=None, pos=None: (sig, app, typ, role, label, ft, pos)  # noqa: E731
    follow = [E("ehr.test/denials | denial worklist", "ehr"), E("ehr.test/denials | denial worklist", "ehr", "click", "link", None, None, "tbody:1>tr:n>td:1>a:1"),
              E("ehr.test/patients/:x/claims/:x", "ehr"), E("ehr.test/patients/:x/claims/:x", "ehr", "click", "button", "copy member id", None, "main:1>button:1"),
              E("payer.test/claim-status | claim status", "payer_portal"),
              E("payer.test/claim-status | claim status", "payer_portal", "field_edited", "input", "member id", "member_id", "main:1>form:1>input:1"),
              E("payer.test/claim-status | claim status", "payer_portal", "field_edited", "input", "date of service", "date", "main:1>form:1>input:2"),
              E("payer.test/claim-status | claim status", "payer_portal", "click", "button", "search", None, "main:1>form:1>button:1"),
              E("payer.test/claim-status/results | claim status results", "payer_portal"),
              E("clearinghouse.test/claims/:x/edit | corrected claim", "clearinghouse"),
              E("clearinghouse.test/claims/:x/edit | corrected claim", "clearinghouse", "field_edited", "input", "modifier", "modifier", "main:1>form:1>input:2"),
              E("clearinghouse.test/claims/:x/edit | corrected claim", "clearinghouse", "field_edited", "input", "member id", "member_id", "main:1>form:1>input:1"),
              E("clearinghouse.test/claims/:x/edit | corrected claim", "clearinghouse", "click", "button", "resubmit", None, "main:1>form:1>button:1"),
              E("ehr.test/patients/:x/claims/:x/notes | notes", "ehr"),
              E("ehr.test/patients/:x/claims/:x/notes | notes", "ehr", "field_edited", "textarea", "notes", "free_text", "main:1>form:1>textarea:1"),
              E("ehr.test/patients/:x/claims/:x/notes | notes", "ehr", "click", "button", "mark as worked", None, "main:1>button:5")]
    elig = [E("payer.test/eligibility | eligibility check", "payer_portal"),
            E("payer.test/eligibility | eligibility check", "payer_portal", "field_edited", "input", "member id", "member_id", "main:1>form:1>input:1"),
            E("payer.test/eligibility | eligibility check", "payer_portal", "click", "button", "check eligibility", None, "main:1>form:1>button:1"),
            E("payer.test/eligibility/results | search results", "payer_portal"),
            E("ehr.test/patients/:x/insurance | insurance", "ehr"),
            E("ehr.test/patients/:x/insurance | insurance", "ehr", "field_edited", "input", "member id", "member_id", "main:1>input:2"),
            E("ehr.test/patients/:x/insurance | insurance", "ehr", "click", "button", "save", None, "main:1>button:1")]
    for p in range(people):
        user = hashlib.sha256(f"demo-person-{p}".encode()).hexdigest()[:32]
        for d in range(days):
            t = (today - dt.timedelta(days=days - d)).timestamp() * 1000 + rnd.randint(0, 3600) * 1000
            sess = hashlib.sha256(f"{p}-{d}".encode()).hexdigest()[:32]
            for _ in range(rnd.randint(5, 9)):                       # follow-ups: 6 to 11 minutes each
                for i, (sig, app, typ, role, label, ft, pos) in enumerate(follow):
                    if typ == "screen" and sig.startswith("payer.test/claim-status/results") and rnd.random() < 0.15:
                        continue                                      # some runs skip a screen
                    t += rnd.randint(20, 75) * 1000 if typ == "screen" else rnd.randint(5, 25) * 1000
                    out.append({"clinic_id": clinic_id, "user_hash": user, "session_id": sess, "ts": int(t), "type": typ, "screen_sig": sig,
                                "element": {"role": role, "label": label, "fieldType": ft, "pos": pos}, "app": app})
                t += rnd.randint(30, 120) * 1000
            if p == 0 or rnd.random() < 0.5:                         # eligibility checks: a few a day
                for _ in range(rnd.randint(3, 5)):
                    for sig, app, typ, role, label, ft, pos in elig:
                        t += rnd.randint(10, 40) * 1000
                        out.append({"clinic_id": clinic_id, "user_hash": user, "session_id": sess, "ts": int(t), "type": typ, "screen_sig": sig,
                                    "element": {"role": role, "label": label, "fieldType": ft, "pos": pos}, "app": app})
                    t += rnd.randint(20, 60) * 1000
    return out


def load_demo(db: Session, org: str, who: str, server: str) -> dict:
    if not al.is_sandbox(org):
        raise PermissionError("Only a clinic in test mode can load the made-up recording.")
    doc = save_settings(db, org, {"domains": DEMO_SITES, "enabled": True, "clinic_name": settings(db, org)["clinic_name"]}, who, server)
    al.scope(db, org)
    db.execute(ObsEvent.__table__.delete().where(ObsEvent.org_key == org))
    db.execute(ObsValidation.__table__.delete().where(ObsValidation.org_key == org))
    db.execute(ObsHandoff.__table__.delete().where(ObsHandoff.org_key == org))
    staff = db.scalar(select(ObsStaff).where(ObsStaff.org_key == org, ObsStaff.name == "Demo billers (made up)"))
    if staff is None:
        staff = ObsStaff(org_key=org, name="Demo billers (made up)", consent_date=_now().date().isoformat(), consent_note="test mode", consent_by=who)
        db.add(staff)
        db.flush()
    evs = demo_events(doc["clinic_id"])
    v = vocab(doc)
    assert all(not check_event(e, doc, v) for e in evs)          # the made-up recording passes the same check as real ones
    for e in evs:
        el = e["element"]
        db.add(ObsEvent(org_key=org, device_id=0, staff_id=staff.id, user_hash=e["user_hash"], session_id=e["session_id"], ts=e["ts"],
                        type=e["type"], app=e["app"], screen_sig=e["screen_sig"], role=el["role"], label=el["label"] or "",
                        field_type=el["fieldType"] or "", pos=el["pos"] or ""))
    al.audit(db, org, who, "observe_demo_loaded", detail=f"{len(evs)} made-up steps")
    db.commit()
    return {"steps": len(evs)}


# ── HTTP ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _db():
    from auth import SessionLocal
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _who(request: Request, db, level: str = "biller"):
    import billing_activation as ba
    from auth import ROLE_LEVELS, current_user
    try:
        u = current_user(request, db)
    except Exception:
        u = None
    if u is None:
        return None, None, JSONResponse({"error": "Sign in."}, status_code=401)
    if ROLE_LEVELS.get(u.role, 0) < ROLE_LEVELS[level]:
        return u, None, JSONResponse({"error": "Admins only." if level == "admin" else "Billers and admins only."}, status_code=403)
    org = ba.org_of(u)
    al.scope(db, org)
    return u, org, None


def _server(request: Request) -> str:
    """Where a clinic's extension sends steps: APP_BASE_URL if set, else this host over https (Cloud Run ends TLS in front
    of the app, so the request itself may look like http). Local test hosts (*.test, localhost) keep their own scheme."""
    import os
    env = (os.environ.get("APP_BASE_URL") or os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
    if env:
        return env
    u = request.base_url
    host = (u.hostname or "").lower()
    if host == "localhost" or host == "127.0.0.1" or host.endswith(".test"):
        return str(u).rstrip("/")
    return "https://" + u.netloc


async def _json(request: Request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}


@router.post("/api/observe/ingest")
async def api_ingest(request: Request):
    who = device_of(request.headers.get("authorization", ""))
    if who is None:
        return JSONResponse({"error": "This browser isn't paired, or was revoked."}, status_code=401)
    org, device_id, staff_id = who
    if _limited(device_id):
        return JSONResponse({"error": "Too many batches; slow down."}, status_code=429)
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return JSONResponse({"error": "Batch too large."}, status_code=413)
    try:
        body = json.loads(raw)
    except ValueError:
        return JSONResponse({"error": "Send JSON."}, status_code=400)
    if not isinstance(body, dict) or set(body) != {"events"}:
        return JSONResponse({"error": 'Send {"events": [...]} and nothing else.'}, status_code=400)
    r = ingest(org, device_id, staff_id, body["events"])
    return JSONResponse({k: v for k, v in r.items() if k != "status"}, status_code=200 if r["ok"] else r["status"])


@router.post("/api/observe/pair")
async def api_pair(request: Request):
    body = await _json(request)
    ip = request.client.host if request.client else ""
    if _limited(-abs(hash(ip)) - 1, per_min=10):
        return JSONResponse({"error": "Too many tries; wait a minute."}, status_code=429)
    tok = pair(str(body.get("code") or ""))
    if not tok:
        return JSONResponse({"error": "That code isn't valid (codes work once, for 24 hours)."}, status_code=400)
    return {"token": tok}


@router.get("/api/observe/policy")
def api_policy(request: Request):
    who = device_of(request.headers.get("authorization", ""))
    if who is None:
        return JSONResponse({"error": "This browser isn't paired, or was revoked."}, status_code=401)
    with al.tenant(who[0]) as db:
        doc = settings(db, who[0])
        return {"recording_allowed": recording_allowed(doc), "domains": [d["host"] for d in doc["domains"]],
                "window_start": doc.get("window_start") or "", "window_end": doc.get("window_end") or ""}


@router.get("/api/observe")
def api_state(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    doc = settings(db, org)
    out = {"settings": doc, "allowed": recording_allowed(doc), "testMode": al.is_sandbox(org),
           "steps": db.scalar(select(func.count()).select_from(ObsEvent).where(ObsEvent.org_key == org)) or 0}
    if u.role == "admin":
        staff = db.scalars(select(ObsStaff).where(ObsStaff.org_key == org).order_by(ObsStaff.id)).all()
        devs = db.scalars(select(ObsDevice).where(ObsDevice.org_key == org, ObsDevice.token_hash != "").order_by(ObsDevice.id)).all()
        out["staff"] = [{"id": s.id, "name": s.name, "consentDate": s.consent_date, "consentNote": s.consent_note, "recordedBy": s.consent_by,
                         "revoked": bool(s.revoked_at)} for s in staff]
        out["devices"] = [{"id": d.id, "staff": d.staff_id, "pairedAt": d.paired_at.isoformat() + "Z" if d.paired_at else None,
                           "lastSeen": d.last_seen.isoformat() + "Z" if d.last_seen else None, "revoked": bool(d.revoked_at)} for d in devs]
    return out


@router.put("/api/observe/settings")
async def api_settings(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    from observer import build as ob
    try:
        return {"settings": save_settings(db, org, await _json(request), u.email, _server(request))}
    except (ValueError, ob.PolicyError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/api/observe/staff")
async def api_staff(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _json(request)
    try:
        s = add_staff(db, org, b.get("name"), b.get("consentDate"), b.get("consentNote"), u.email)
        return {"id": s.id}
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/api/observe/staff/{sid}/pair")
def api_pair_code(sid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        return {"code": pairing_code(db, org, sid, u.email), "expiresInHours": PAIR_HOURS}
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.delete("/api/observe/staff/{sid}")
def api_staff_revoke(sid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        return {"deletedSteps": revoke_staff(db, org, sid, u.email)}
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=404)


@router.delete("/api/observe/devices/{did}")
def api_device_revoke(did: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    d = db.scalar(select(ObsDevice).where(ObsDevice.org_key == org, ObsDevice.id == did))
    if d is None:
        return JSONResponse({"error": "No such browser."}, status_code=404)
    d.revoked_at = d.revoked_at or _now()
    al.audit(db, org, u.email, "observe_device_revoked", detail=f"device {did}")
    db.commit()
    return {"ok": True}


@router.delete("/api/observe/data")
async def api_delete(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if (await _json(request)).get("confirm") != "DELETE":
        return JSONResponse({"error": 'Send {"confirm": "DELETE"}: this deletes every recorded step.'}, status_code=400)
    return {"deletedSteps": delete_all(db, org, u.email)}


@router.get("/api/observe/extension.zip")
def api_zip(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    from observer import build as ob
    import tempfile
    doc = settings(db, org)
    if not doc["domains"]:
        return JSONResponse({"error": "List the clinic's sites first."}, status_code=400)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            out = ob.build(dict(doc, server=_server(request)), Path(tmp) / "observer", dev=al.is_sandbox(org))
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for f in sorted(out.rglob("*")):
                    if f.is_file():
                        z.write(f, f.relative_to(out).as_posix())
    except ob.PolicyError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    al.audit(db, org, u.email, "observe_extension_downloaded", detail=f"{len(doc['domains'])} sites")
    db.commit()
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="althais-observer-{doc["clinic_id"]}.zip"'})


@router.get("/api/observe/map")
def api_map(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return overview(db, org)


@router.post("/api/observe/workflows/{key}/validate")
async def api_validate(key: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    b = await _json(request)
    try:
        return validate(db, org, key, str(b.get("verdict") or ""), b.get("note") or "", u.email)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/api/observe/workflows/{key}/handoff")
async def api_handoff(key: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        return handoff(db, org, key, str((await _json(request)).get("teammate") or ""), u.email)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/api/observe/leak-check")
async def api_leak_check(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if not al.is_sandbox(org):
        return JSONResponse({"error": "Only in a test-mode clinic: never paste real patients' details here."}, status_code=403)
    terms = (await _json(request)).get("terms")
    if not isinstance(terms, list):
        return JSONResponse({"error": 'Send {"terms": ["Jane Roe", "MRN004512", ...]}.'}, status_code=400)
    return leak_check(db, org, terms)


@router.post("/api/observe/demo")
def api_demo(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        return load_demo(db, org, u.email, _server(request))
    except PermissionError as e:
        return JSONResponse({"error": str(e)}, status_code=403)


@router.get("/observe", response_class=HTMLResponse)
def page(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad is not None:
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/login?next=/observe", status_code=303) if bad.status_code == 401 else bad
    import observe_page
    return HTMLResponse(observe_page.HTML.replace("__ADMIN__", "true" if u.role == "admin" else "false"))
