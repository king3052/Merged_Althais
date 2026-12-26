"""Phase 0 and 1: the observation period, the clinic's consent, and workflow events from both observers.

Lifecycle (one open period per clinic):
    start()            pending_consent. Runs the day-1 revenue assessment on the 837/835 history already in Althais
                       (monitor.analyse: the existing Lost Money analysis) and keeps its counts and dollars.
    record_consent()   the clinic's written consent: who signed, their title, the date, where the signed copy is kept.
    confirm_baa()      an Althais platform admin confirms the signed BAA. Required before a real clinic goes active;
                       a test-mode clinic (synthetic data only) doesn't need it.
    set_status()       activate | pause | resume | complete. activate needs consent (and the BAA unless test mode).

While a period exists, the program keeps the Ops Observer's policy in step: paused unless the period is active, and
element labels switched off for good, so the extension stops sending them. The clinic Observer keeps its own on/off
and per-person consent; the program simply stores none of its events unless the period is active.

Workflow events: both observers call their INGEST_HOOKS after storing a batch; project() keeps only
staff_ref (a server-side hash), role, screen_template, action_type, ts, duration_ms and a hashed session id. Each event
then passes phi.check(); a refused one is counted in phi_rejections, an alert goes to the Althais team (counts only),
and nothing of it is stored.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections import Counter
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import agent_loop as al
from clinic_program import phi
from clinic_program.models import ObservationPeriod, PhiRejection, StaffRole, WorkflowEvent

DEFAULT_DAYS, MIN_DAYS, MAX_DAYS = 14, 3, 60
_now = lambda: dt.datetime.utcnow()   # noqa: E731


class ProgramError(ValueError):
    pass


def _audit(db: Session, org: str, who: str, action: str, detail: str = "") -> None:
    al.audit(db, org, who, "program_" + action, detail=detail[:500])


def _ref(org: str, kind: str, raw) -> str:
    return hashlib.sha256(f"{org}|{kind}|{raw}".encode()).hexdigest()[:16]


# ── the period ─────────────────────────────────────────────────────────────────────────────────────────────────

def current(db: Session, org: str) -> Optional[ObservationPeriod]:
    """The clinic's open period (not complete), or None."""
    return db.scalar(select(ObservationPeriod).where(ObservationPeriod.org_key == org, ObservationPeriod.status != "complete")
                     .order_by(ObservationPeriod.id.desc()).limit(1))


def latest(db: Session, org: str) -> Optional[ObservationPeriod]:
    return db.scalar(select(ObservationPeriod).where(ObservationPeriod.org_key == org).order_by(ObservationPeriod.id.desc()).limit(1))


def view(p: Optional[ObservationPeriod], org: str = "") -> Optional[dict]:
    if p is None:
        return None
    return {"id": p.id, "status": p.status, "start_date": p.start_date, "end_date": p.end_date,
            "consent": {"recorded": bool(p.consent_recorded_at), "signer": p.consent_signer, "title": p.consent_title,
                        "date": p.consent_date, "document": p.consent_document, "recorded_by": p.consent_recorded_by},
            "baa_confirmed": bool(p.baa_confirmed), "test_mode": al.is_sandbox(p.org_key),
            "needs": needs(p), "day1": json.loads(p.day1 or "{}")}


def needs(p: ObservationPeriod) -> List[str]:
    """What still has to happen before the period can go active (empty: ready)."""
    out = []
    if not p.consent_recorded_at:
        out.append("Record the clinic's signed consent.")
    if not p.baa_confirmed and not al.is_sandbox(p.org_key):
        out.append("An Althais admin confirms the signed BAA (until then, this clinic can only use synthetic data).")
    return out


def day1_assessment(db: Session, org: str) -> dict:
    """The existing revenue assessment on the clinic's last 200 days of 837/835 files: counts and dollars only."""
    import monitor
    try:
        a, saved = monitor.analyse(db, org, by="Althais (observation period, day 1)")
    except Exception as e:                       # noqa: BLE001
        return {"ran": False, "why": f"The assessment couldn't run ({type(e).__name__})."}
    if not (a.claims or a.remits):
        return {"ran": False, "why": "No claim or payment files yet. Connect the clearinghouse or upload 837/835 files."}
    s = a.summary()
    return {"ran": True, "at": _now().isoformat(timespec="seconds") + "Z", "claims": s.get("claims"), "payments": s.get("payments"),
            "period": s.get("period"), "found": s.get("found"), "new_cases": saved.get("created", 0)}


def rerun_day1(db: Session, org: str, who: str) -> ObservationPeriod:
    """Run the day-1 assessment again (files often arrive after the period starts)."""
    p = current(db, org)
    if p is None:
        raise ProgramError("This clinic has no open observation period.")
    p.day1 = json.dumps(day1_assessment(db, org))
    _audit(db, org, who, "day1_assessment", "run again")
    db.commit()
    return p


def start(db: Session, org: str, who: str, days: int = DEFAULT_DAYS, start_date: Optional[str] = None) -> ObservationPeriod:
    if current(db, org) is not None:
        raise ProgramError("This clinic already has an observation period. Complete it before starting another.")
    days = int(days or DEFAULT_DAYS)
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise ProgramError(f"An observation period runs {MIN_DAYS} to {MAX_DAYS} days.")
    try:
        s = dt.date.fromisoformat(start_date) if start_date else _now().date()
    except ValueError:
        raise ProgramError("The start date should look like 2026-12-21.")
    p = ObservationPeriod(org_key=org, status="pending_consent", start_date=s.isoformat(),
                          end_date=(s + dt.timedelta(days=days - 1)).isoformat(), created_by=who[:255])
    db.add(p)
    db.flush()
    p.day1 = json.dumps(day1_assessment(db, org))
    _sync_ops_observer(db, org, p)
    _audit(db, org, who, "period_started", f"{p.start_date} to {p.end_date}")
    db.commit()
    return p


_TEXT = re.compile(r"^[\w .,'&()\-/#:]{1,200}$")


def record_consent(db: Session, org: str, who: str, signer: str, title: str, date: str, document: str) -> ObservationPeriod:
    p = current(db, org)
    if p is None:
        raise ProgramError("Start an observation period first.")
    signer, title, document = (re.sub(r"\s+", " ", str(x or "")).strip() for x in (signer, title, document))
    if not (signer and title and document):
        raise ProgramError("Record who signed, their title, and where the signed consent is kept.")
    if any(not _TEXT.match(x) for x in (signer, title, document)):
        raise ProgramError("Use plain text for the signer, title and document reference.")
    try:
        d = dt.date.fromisoformat(str(date))
    except ValueError:
        raise ProgramError("The consent date should look like 2026-12-18.")
    if d > _now().date():
        raise ProgramError("The consent date can't be in the future.")
    p.consent_signer, p.consent_title, p.consent_document = signer[:120], title[:120], document[:200]
    p.consent_date, p.consent_recorded_by, p.consent_recorded_at = d.isoformat(), who[:255], _now()
    _audit(db, org, who, "consent_recorded", f"signed {p.consent_date} by {p.consent_title}")
    db.commit()
    if not p.baa_confirmed and not al.is_sandbox(org):       # the clinic now waits on Althais: tell the team
        try:
            import ops_alerts
            ops_alerts.notify("A clinic is ready and waiting for its BAA to be confirmed", org, detail="Confirm it at /admin/watching")
        except Exception:                                    # noqa: BLE001
            pass
    return p


def confirm_baa(db: Session, org: str, who: str) -> ObservationPeriod:
    """An Althais platform admin confirms the clinic's BAA is signed (the API checks the admin session)."""
    p = current(db, org)
    if p is None:
        raise ProgramError("This clinic has no open observation period.")
    p.baa_confirmed, p.baa_confirmed_by, p.baa_confirmed_at = 1, who[:255], _now()
    _audit(db, org, who, "baa_confirmed", "confirmed by an Althais admin")
    db.commit()
    return p


TRANSITIONS = {"activate": ({"pending_consent"}, "active"), "pause": ({"active"}, "paused"),
               "resume": ({"paused"}, "active"), "complete": ({"active", "paused", "pending_consent"}, "complete")}


def set_status(db: Session, org: str, who: str, action: str) -> ObservationPeriod:
    p = current(db, org)
    if p is None:
        raise ProgramError("This clinic has no open observation period.")
    if action not in TRANSITIONS:
        raise ProgramError("The action is activate, pause, resume or complete.")
    frm, to = TRANSITIONS[action]
    if p.status not in frm:
        raise ProgramError(f"A period that is {p.status.replace('_', ' ')} can't {action}.")
    if to == "active":
        missing = needs(p)
        if missing:
            raise ProgramError(" ".join(missing))
    p.status = to
    _sync_ops_observer(db, org, p)
    _audit(db, org, who, "period_" + to, f"{action}")
    db.commit()
    return p


def is_recording(p: Optional[ObservationPeriod], today: Optional[str] = None) -> bool:
    """Events are kept only while the period is active, consent is recorded, and today is inside its dates."""
    if p is None or p.status != "active" or not p.consent_recorded_at:
        return False
    if not p.baa_confirmed and not al.is_sandbox(p.org_key):
        return False
    if today is None:                                        # dates are the clinic's own: its last evening is already "tomorrow" in UTC
        return p.start_date <= _now().date().isoformat() and not is_over(p)
    return p.start_date <= today <= p.end_date


def is_over(p: ObservationPeriod, now: Optional[dt.datetime] = None) -> bool:
    """Past the last agreed day everywhere in the US (UTC-10 at the latest)."""
    return (now or _now()) >= dt.datetime.combine(dt.date.fromisoformat(p.end_date) + dt.timedelta(days=1), dt.time(10))


def _sync_ops_observer(db: Session, org: str, p: ObservationPeriod) -> None:
    """Keep the Ops Observer in step: labels off for good; observing only while the period is active."""
    from opsintel import observe as ob
    pol = ob.policy(db, org)
    if pol.status == "terminated":
        return
    want = "active" if p.status == "active" else "paused"
    ob.update_policy(db, org, {"status": want, "capture": {"labels": False}, "healthcare_mode": True}, "Althais (observation period)")


# ── staff roles ────────────────────────────────────────────────────────────────────────────────────────────────

def roles(db: Session, org: str) -> Dict[str, str]:
    return {r.staff_ref: r.role for r in db.scalars(select(StaffRole).where(StaffRole.org_key == org))}


def set_role(db: Session, org: str, who: str, staff_ref: str, role: str, commit: bool = True) -> None:
    if role not in phi.ROLES or role == "unknown":
        raise ProgramError("The role is front desk, biller, coder, clinician, manager or other.")
    if not re.fullmatch(r"[0-9a-f]{16}", staff_ref or ""):
        raise ProgramError("Unknown staff reference.")
    row = db.scalar(select(StaffRole).where(StaffRole.org_key == org, StaffRole.staff_ref == staff_ref))
    if row is None:
        row = StaffRole(org_key=org, staff_ref=staff_ref)
        db.add(row)
    row.role, row.set_by = role, who[:255]
    _audit(db, org, who, "staff_role", f"{staff_ref}: {role}")
    if commit:
        db.commit()
    else:
        db.flush()


def staff_refs_for_clinic_observer(db: Session, org: str) -> List[dict]:
    """For the admin's role picker: each consented person in the clinic Observer with their pseudonymous ref.
    Names come from the clinic Observer's own staff list (admins already see it there); only refs are stored here."""
    import observe as obs
    out = []
    for s in db.scalars(select(obs.ObsStaff).where(obs.ObsStaff.org_key == org, obs.ObsStaff.revoked_at.is_(None))):
        out.append({"staff_ref": _ref(org, "clinic", s.id), "name": s.name, "source": "clinic_observer"})
    return out


def staff_refs_for_ops_observer(db: Session, org: str) -> List[dict]:
    from opsintel import models as om
    out = []
    for e in db.scalars(select(om.OpsObsEnrollment).where(om.OpsObsEnrollment.org_key == org, om.OpsObsEnrollment.status != "revoked")):
        label = om.unseal(e.label, {})           # sealed {"label": "..."}: who the enrollment is for, shown to admins only
        name = label.get("label", "") if isinstance(label, dict) else (label if isinstance(label, str) else "")
        out.append({"staff_ref": _ref(org, "ops", e.pid), "name": name, "source": "ops_observer"})
    return out


# ── projection and storage ───────────────────────────────────────────────────────────────────────────────────────

CLINIC_ACTIONS = {"screen": "view", "click": "click", "field_edited": "edit", "form_submit": "submit"}
OPS_ACTIONS = {"navigate": "view", "tab_activate": "view", "app_focus": "view", "window_switch": "view", "click": "click",
               "field_focus": "focus", "field_change": "edit", "form_submit": "submit", "copy": "copy", "paste": "paste",
               "task_start": "task_start", "task_end": "task_end", "idle_start": "idle_start", "idle_end": "idle_end"}
_APP = re.compile(r"[^a-z0-9.\-]+")


def _app(name: str) -> str:
    return (_APP.sub("-", str(name or "").lower()).strip("-") or "app")[:60]


def _path_template(path: str) -> str:
    """A path with anything id-like replaced by :id, lower case, no query or fragment."""
    path = str(path or "/").split("?")[0].split("#")[0].lower()
    segs = []
    for s in path.split("/")[1:]:
        if not s:
            continue
        if s.startswith(":") or re.search(r"\d{3,}", s) or re.fullmatch(r"[0-9a-f\-]{16,}", s) or len(s) > 40:
            segs.append(":id")
        else:
            segs.append(re.sub(r"[^a-z0-9_\-.]", "", s)[:40] or ":id")
    return "/" + "/".join(segs[:12])


def project_clinic(org: str, staff_id: int, ev: dict, role: str) -> dict:
    """A clinic Observer event (observe.py's checked shape) -> the minimal workflow event."""
    sig = str(ev.get("screen_sig") or "")
    m = re.fullmatch(r"([a-z0-9.-]+)(/[^ |]*)( \| (.+))?", sig)
    path = _path_template(m.group(2)) if m else "/"
    name = (" | " + re.sub(r"[^a-z0-9 \-]", "", m.group(4).lower())[:40]) if m and m.group(4) else ""
    return {"staff_ref": _ref(org, "clinic", staff_id), "role": role, "screen_template": f"{_app(ev.get('app'))}:{path}{name}",
            "action_type": CLINIC_ACTIONS.get(ev.get("type"), ""), "ts": int(ev.get("ts") or 0), "duration_ms": 0,
            "session_id": _ref(org, "csession", ev.get("session_id")), "source_event_id": _ref(org, "cevent", f"{staff_id}|{ev.get('session_id')}|{ev.get('ts')}|{ev.get('type')}|{sig}")}


def project_ops(org: str, pid: str, row: dict, role: str) -> dict:
    """An Ops Observer row (opsintel/observe.clean's output) -> the minimal workflow event."""
    ts = row.get("ts")
    ms = int(ts.replace(tzinfo=dt.timezone.utc).timestamp() * 1000) if isinstance(ts, dt.datetime) else int(ts or 0)
    name = ""
    try:                                                     # the screen's name, already checked against the fixed list (observe.hc_screen)
        name = str(json.loads(row.get("meta") or "{}").get("screen") or "")
    except (ValueError, AttributeError):
        pass
    name = " | " + re.sub(r"[^a-z0-9 \-]", "", name.lower())[:40] if name else ""
    return {"staff_ref": _ref(org, "ops", pid), "role": role, "screen_template": f"{_app(row.get('app'))}:{_path_template(row.get('page'))}{name}",
            "action_type": OPS_ACTIONS.get(row.get("action"), ""), "ts": ms, "duration_ms": int(row.get("duration_ms") or 0),
            "session_id": _ref(org, "osession", row.get("session_id")), "source_event_id": _ref(org, "oevent", row.get("event_id"))}


def _extra_words(db: Session, org: str) -> List[str]:
    """Words the clinic added to its Observer's vocabulary (route words and screen names)."""
    try:
        import observe
        doc = observe.settings(db, org)
        return list(doc.get("route_words") or []) + list(doc.get("screens") or [])
    except Exception:                            # noqa: BLE001
        return []


def _alert(org: str, n: int, reasons: Counter) -> None:
    try:
        import ops_alerts
        ops_alerts.notify("program_phi_rejected", org, detail=f"{n} workflow event(s) refused: " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items())))
    except Exception:                            # noqa: BLE001
        pass


def store(db: Session, org: str, source: str, projected: List[dict], now_ms: Optional[int] = None) -> dict:
    """Check and store projected events for the clinic's active period. Returns counts (stored, duplicate, refused, off)."""
    p = current(db, org)
    if not is_recording(p):
        return {"stored": 0, "off": len(projected)}
    roles_now = roles(db, org)
    words = phi.vocabulary(_extra_words(db, org))
    out, refused = {"stored": 0, "duplicate": 0, "refused": 0}, Counter()
    for ev in projected:
        ev = dict(ev, role=roles_now.get(ev.get("staff_ref"), ev.get("role") or "unknown"))
        why = phi.check(ev, now_ms)                       # 1. as sent: anything that looks like PHI is refused and alerted
        if not why:                                       # 2. unknown words collapse to ":x" (a name that doesn't look like one)
            ev["screen_template"] = phi.vocab_template(ev["screen_template"], words)
            why = phi.check(ev, now_ms)
        if why:
            refused[why] += 1
            continue
        sid = str(ev.get("source_event_id") or "")
        if not re.fullmatch(r"[0-9a-f]{16}", sid):
            refused["source_event_id"] += 1
            continue
        if db.scalar(select(WorkflowEvent.id).where(WorkflowEvent.org_key == org, WorkflowEvent.source == source, WorkflowEvent.source_event_id == sid)):
            out["duplicate"] += 1
            continue
        sp = db.begin_nested()
        try:
            db.add(WorkflowEvent(org_key=org, period_id=p.id, staff_ref=ev["staff_ref"], role=ev["role"], screen_template=ev["screen_template"],
                                 action_type=ev["action_type"], ts=ev["ts"], duration_ms=ev["duration_ms"], session_id=ev["session_id"],
                                 source=source, source_event_id=sid))
            db.flush()
            sp.commit()
            out["stored"] += 1
        except IntegrityError:
            sp.rollback()
            out["duplicate"] += 1
    if refused:
        n = sum(refused.values())
        out["refused"] = n
        for reason, c in refused.items():
            db.add(PhiRejection(org_key=org, source=source, reason=reason[:32], count=c))
        _alert(org, n, refused)
    db.flush()
    return out


def _clinic_hook(db: Session, org: str, staff_id: int, events: List[dict]) -> None:
    al.scope(db, org)
    if not is_recording(current(db, org)):
        return
    role = roles(db, org).get(_ref(org, "clinic", staff_id), "unknown")
    store(db, org, "clinic_obs", [project_clinic(org, staff_id, e, role) for e in events])


def _ops_hook(db: Session, org: str, enrollment, rows: List[dict]) -> None:
    al.scope(db, org)
    if not is_recording(current(db, org)):
        return
    role = roles(db, org).get(_ref(org, "ops", enrollment.pid), "unknown")
    # Kinds of action the program has no use for (tab_leave: the person switched away) are left out, not refused:
    # a refusal means "looked like patient data" and raises an alert.
    store(db, org, "ops_obs", [project_ops(org, enrollment.pid, r, role) for r in rows if r.get("action") in OPS_ACTIONS])


def register_hooks() -> None:
    import observe as obs
    from opsintel import observe as oob
    if _clinic_hook not in obs.INGEST_HOOKS:
        obs.INGEST_HOOKS.append(_clinic_hook)
    if _ops_hook not in oob.INGEST_HOOKS:
        oob.INGEST_HOOKS.append(_ops_hook)
    from clinic_program import guide
    if guide.on_enroll not in oob.ENROLL_HOOKS:
        oob.ENROLL_HOOKS.append(guide.on_enroll)


MAX_EVENTS = 300_000                     # what one look at a clinic reads: weeks of work for a dozen people, and it fits the server


def events(db: Session, org: str, period_id: Optional[int] = None, limit: int = MAX_EVENTS) -> List[dict]:
    """The clinic's steps, oldest first; the newest `limit` of them if there are more (every number is per observed day, so
    a shorter stretch gives the same picture). Read as plain columns with repeated text shared: a busy clinic's two weeks
    took most of the server's memory as full database objects."""
    import sys
    E = WorkflowEvent
    q = select(E.staff_ref, E.role, E.screen_template, E.action_type, E.ts, E.duration_ms, E.session_id).where(E.org_key == org)
    if period_id:
        q = q.where(E.period_id == period_id)
    rmap, same = roles(db, org), sys.intern
    out = []
    for ref, role, tpl, act, ts, dur, ses in db.execute(q.order_by(E.ts.desc(), E.id.desc()).limit(limit).execution_options(yield_per=5000)):
        out.append({"staff_ref": same(ref), "role": same(rmap.get(ref, role)), "screen_template": same(tpl), "action_type": same(act), "ts": ts, "duration_ms": dur, "session_id": same(ses)})
    out.reverse()
    return out
