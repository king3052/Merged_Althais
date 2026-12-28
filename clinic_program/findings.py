"""Storing findings, and the people's decisions on them.

    proposed   -> confirmed | rejected        a staff member (biller or admin) decides; their reason is kept
    confirmed  -> dispatched                  dispatch.py hands it to an agent or opens an engineering case
    dispatched -> resolved                    the agent's work is verified (paid on an 835, or the case closed)
    proposed   -> superseded                  a later run no longer finds it and nobody had decided it

A finding is keyed by its fingerprint (type + what it's about), so re-running discovery updates the numbers on the
same finding and never undoes a person's decision. Rejections are kept: a rejected finding is not raised again unless
its numbers grow by half (rejected findings feed the playbooks as "this clinic says this isn't a problem").
"""
from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al
from clinic_program import discover, registry
from clinic_program.models import FindingEvent, ProgramFinding

ALLOWED = {"proposed": {"confirmed", "rejected", "superseded"}, "confirmed": {"dispatched", "rejected"},
           "dispatched": {"resolved"}, "rejected": {"proposed"}, "superseded": {"proposed"}, "resolved": set()}
DECIDERS = {"confirmed", "rejected"}
REGROW = 1.5
_now = lambda: dt.datetime.utcnow()   # noqa: E731


class FindingError(ValueError):
    pass


def _event(db: Session, f: ProgramFinding, new: str, who: str, note: str = "") -> None:
    db.add(FindingEvent(org_key=f.org_key, finding_id=f.id, old=f.status, new=new, by=who[:255], note=note[:500]))
    al.audit(db, f.org_key, who, "program_finding_" + new, detail=f"finding {f.id} ({f.finding_type}): {f.status} -> {new}")
    f.status = new


def move(db: Session, f: ProgramFinding, new: str, who: str, note: str = "") -> ProgramFinding:
    if new not in ALLOWED.get(f.status, set()):
        raise FindingError(f"A {f.status} finding can't become {new}.")
    if new in DECIDERS:
        f.decided_by, f.decided_at, f.decision_note = who[:255], _now(), note[:500]
    _event(db, f, new, who, note)
    db.flush()
    return f


def save_run(db: Session, org: str, found: List[dict], who: str = "Althais (discovery)", scope: Optional[set] = None) -> dict:
    """Store one discovery run's findings. New -> proposed; known -> numbers refreshed, decision kept; gone -> superseded
    (only if nobody decided it). scope: the finding types this run looked for; without it, everything except what's found in the
    records (records.py), which its own look keeps up to date. Returns counts."""
    run_id = uuid.uuid4().hex[:12]
    have = {f.fingerprint: f for f in db.scalars(select(ProgramFinding).where(ProgramFinding.org_key == org))}
    seen, out = set(), {"new": 0, "updated": 0, "reopened": 0, "superseded": 0}
    for d in found:
        fp = d["fingerprint"]
        seen.add(fp)
        agent = registry.match(db, org, d["finding_type"], (d["evidence"] or {}).get("counts"))
        f = have.get(fp)
        if f is None:
            f = ProgramFinding(org_key=org, fingerprint=fp, finding_type=d["finding_type"], status="proposed")
            db.add(f)
            out["new"] += 1
        else:
            out["updated"] += 1
            grew = d["evidence"]["counts"].get("record") and d["evidence"]["counts"]["n"] >= (json.loads(f.evidence or "{}").get("counts") or {}).get("n", 0) * REGROW or \
                   (d["estimated_dollars"] >= f.estimated_dollars * REGROW and d["estimated_dollars"] > 0) or \
                   (d["estimated_hours_per_month"] >= f.estimated_hours_per_month * REGROW and d["estimated_hours_per_month"] > 0)
            if f.status == "superseded" or (f.status == "rejected" and grew):
                db.flush()
                _event(db, f, "proposed", who, "found again" if f.status == "superseded" else "the problem grew by half since it was rejected")
                out["reopened"] += 1
        f.title, f.evidence = d["title"][:300], json.dumps({**d["evidence"], "peer": d.get("peer")})
        f.estimated_dollars, f.estimated_hours_per_month = d["estimated_dollars"], d["estimated_hours_per_month"]
        f.confidence, f.reference_point_used, f.suggested_fix = d["confidence"], d["reference_point_used"], d["suggested_fix"][:2000]
        f.matched_agent_id, f.run_id = (agent.agent_id if agent else None), run_id
    db.flush()
    for fp, f in have.items():
        if fp not in seen and f.status == "proposed" and (f.finding_type in scope if scope is not None else not f.finding_type.startswith("record_")):
            _event(db, f, "superseded", who, "a later run no longer finds it")
            out["superseded"] += 1
    al.audit(db, org, who, "program_discovery_run", detail=f"run {run_id}: " + ", ".join(f"{k} {v}" for k, v in out.items()))
    db.commit()
    return {"run": run_id, **out}


def run_discovery(db: Session, org: str, who: str = "Althais (discovery)", with_hypotheses: bool = True) -> dict:
    """_discover(), with a failure written down: the console must not show a calm agent after a run that broke."""
    try:
        return _discover(db, org, who, with_hypotheses)
    except Exception as e:
        db.rollback()
        al.scope(db, org)
        al.audit(db, org, who, "program_discovery_failed", detail=type(e).__name__)      # the type only: a message could hold a record's contents
        db.commit()
        raise


def _discover(db: Session, org: str, who: str, with_hypotheses: bool) -> dict:
    """Read the clinic's claims and remits (the last 200 days) and its observed workflow, find, store."""
    import monitor
    from clinic_program import observation
    al.scope(db, org)
    a = None
    try:
        a, _ = monitor.analyse(db, org, by="Althais (discovery)")
    except Exception as e:                       # noqa: BLE001
        al.audit(db, org, who, "program_discovery_no_claims", detail=type(e).__name__)
    evs = observation.events(db, org)
    found = discover.run(a, evs, hourly=_hourly(db, org))
    if with_hypotheses:
        from clinic_program import hypotheses
        hypotheses.annotate(org, found)
    res = save_run(db, org, found, who)
    for d in found:                              # keep the model's hypothesis, labelled, on the stored finding
        if d.get("hypothesis"):
            f = db.scalar(select(ProgramFinding).where(ProgramFinding.org_key == org, ProgramFinding.fingerprint == d["fingerprint"]))
            if f is not None:
                f.hypothesis = d["hypothesis"][:600]
    db.commit()
    return {**res, "found": len(found), "events": len(evs), "claims": len(a.claims) if a else 0}


def _hourly(db: Session, org: str) -> float:
    try:
        import observe
        return float(observe.settings(db, org).get("hourly_cost") or discover.DEFAULT_HOURLY)
    except Exception:                            # noqa: BLE001
        return discover.DEFAULT_HOURLY


def get(db: Session, org: str, fid: int) -> ProgramFinding:
    f = db.scalar(select(ProgramFinding).where(ProgramFinding.org_key == org, ProgramFinding.id == fid))
    if f is None:
        raise FindingError("No such finding.")
    return f


def decide(db: Session, org: str, fid: int, who: str, decision: str, note: str = "") -> ProgramFinding:
    if decision not in ("confirmed", "rejected"):
        raise FindingError("Decide confirmed or rejected.")
    f = get(db, org, fid)
    if decision == "rejected" and not (note or "").strip():
        raise FindingError("Say why it isn't a problem; the reason teaches the agents what this clinic considers normal.")
    move(db, f, decision, who, note.strip())
    db.commit()
    return f


def view(f: ProgramFinding, history: Optional[List[FindingEvent]] = None) -> dict:
    from clinic_program import screens
    ev = json.loads(f.evidence or "{}")
    c = ev.get("counts") or {}
    return {"id": f.id, "stage": screens.stage_of(f.finding_type, ev.get("task_key") or c.get("task_key") or "", str(c.get("screen") or "")), "finding_type": f.finding_type, "title": f.title, "status": f.status,
            "estimated_dollars": f.estimated_dollars, "estimated_hours_per_month": f.estimated_hours_per_month,
            "confidence": f.confidence, "reference_point_used": f.reference_point_used, "suggested_fix": f.suggested_fix,
            "matched_agent_id": f.matched_agent_id, "hypothesis": f.hypothesis, "task_key": ev.get("task_key") or "",
            "evidence": {"text": ev.get("text") or [], "counts": ev.get("counts") or {}, "claims": len(ev.get("claims") or []), "peer": ev.get("peer")},
            "decision": next((h.new for h in reversed(history or []) if h.new in DECIDERS), None),
            "decided_by": f.decided_by, "decided_at": f.decided_at.isoformat() + "Z" if f.decided_at else None, "decision_note": f.decision_note,
            "history": [{"from": h.old, "to": h.new, "by": h.by, "note": h.note, "at": h.at.isoformat() + "Z"} for h in (history or [])],
            "ehr_fixable": _ehr_fixable(f), "ehr_workflow": _ehr_workflow(f)}


def _ehr_fixable(f) -> bool:
    from clinic_program import openemr
    try:
        return openemr.fixable(f) is not None
    except Exception:                    # noqa: BLE001  (a view never fails on this)
        return False


def _ehr_workflow(f) -> str:
    from clinic_program import openemr
    try:
        return openemr.workflow_for(f)
    except Exception:                    # noqa: BLE001
        return ""


def ranked(db: Session, org: str, include_closed: bool = False) -> List[dict]:
    q = select(ProgramFinding).where(ProgramFinding.org_key == org)
    if not include_closed:
        q = q.where(ProgramFinding.status.in_(("proposed", "confirmed", "dispatched")))
    fs = list(db.scalars(q))
    hist: Dict[int, List[FindingEvent]] = {}
    for h in db.scalars(select(FindingEvent).where(FindingEvent.org_key == org).order_by(FindingEvent.id)):
        hist.setdefault(h.finding_id, []).append(h)
    order = {"proposed": 0, "confirmed": 1, "dispatched": 2, "resolved": 3, "rejected": 4, "superseded": 5}
    out = [view(f, hist.get(f.id)) for f in fs]
    for v in out:
        v["score"] = discover.score({"estimated_dollars": v["estimated_dollars"], "estimated_hours_per_month": v["estimated_hours_per_month"],
                                     "finding_type": v["finding_type"], "confidence": v["confidence"], "reference_point_used": v["reference_point_used"]})
    return sorted(out, key=lambda v: (order.get(v["status"], 9), -v["score"], v["id"]))
