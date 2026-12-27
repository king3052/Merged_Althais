"""The console's Home, for whoever is signed in: what is waiting for them, what the agents are doing, where the time goes.

    GET /api/program/home     everyone in the clinic. Front desk, providers and viewers get the staff version: no findings,
                              no dollars, no error details, and nothing they can't act on

Staff see the insurance checks an agent handed back (the time of the visit and the reason, never a patient), tasks their
role was asked to show, and whether the clinic is being watched."""
from __future__ import annotations

import json
from typing import List

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import agent_loop as al
from clinic_program import agent_status, guide, observation, openemr, recorder
from clinic_program.models import ProgramFinding
from opsintel.api import _db, _who

router = APIRouter()
STEP = {"start": "Choose how long to watch", "consent": "Get the clinic's signed consent", "baa": "Althais is confirming the agreement", "sites": "Say which sites to watch",
        "people": "Invite the people taking part", "watching": "Start watching"}
ORDER = ("start", "consent", "baa", "sites", "people", "watching")
PROGRAM_ROLE = {"front_desk": "front_desk", "provider": "clinician"}          # sign-in role -> the role a task is recorded for


def staff_agents(status: dict) -> dict:
    """Agent statuses for someone who can't approve anything: no billing agents, no reasons, nothing that reads as their job."""
    out = []
    for a in status["agents"]:
        if a["tone"] == "revenue":
            continue
        a = dict(a, error="", hidden=False, where="")
        if a["state"] == "needs":
            a.update(text="A manager needs to decide", staff=True)
        out.append(a)
    keep = {a["key"] for a in out}
    return {"agents": out, "roles": {}, "names": {n: k for n, k in status["names"].items() if k in keep}, "teammates": {}}


def handed_back(db: Session, org: str) -> List[dict]:
    """Insurance checks from the latest batch that need a person: when the visit is and why. The reason is shown only if it can't name anyone."""
    J = openemr.EhrJob
    rows = list(db.scalars(select(J).where(J.org_key == org, J.workflow == openemr.INSURANCE["id"]).order_by(J.id.desc()).limit(60)))
    if not rows:
        return []
    batch = [j for j in rows if (rows[0].created_at - j.created_at).total_seconds() < 5]
    return [{"at": j.visit, "why": agent_status._safe(j.escalation) or "No reason was recorded."} for j in sorted(batch, key=lambda j: j.visit) if j.status == "stopped"]


def latest_jobs(db: Session, org: str) -> dict:
    """The newest batch of approved agent work: how much is still going, finished, or handed to a person."""
    J = openemr.EhrJob
    rows = list(db.execute(select(J.status, J.created_at).where(J.org_key == org).order_by(J.id.desc()).limit(60)))
    batch = [s for s, at in rows if (rows[0].created_at - at).total_seconds() < 5]
    return {"going": sum(s in ("approved", "running") for s in batch), "done": batch.count("done"), "stopped": batch.count("stopped")}


def view(db: Session, org: str, role: str) -> dict:
    from auth import ROLE_LEVELS
    from opsintel import discovery_agent as da
    level = ROLE_LEVELS.get(role or "viewer", 0)
    staff, admin = level < ROLE_LEVELS["biller"], level >= ROLE_LEVELS["admin"]
    p = observation.current(db, org)
    g = guide.state(db, org)
    watch = {"on": observation.is_recording(p), "status": p.status if p else "", "progress": g["progress"], "joined": len(g["people"]), "steps": g["steps"]}
    out = {"staff": staff, "watching": watch, "handed_back": handed_back(db, org), "waiting": [], "setup": None}
    if staff:
        mine = PROGRAM_ROLE.get(role)
        R = recorder.RecordRequest
        asks = [r.name for r in db.scalars(select(R).where(R.org_key == org, R.status == "open").order_by(R.id)) if r.role in ("", mine)] if mine else []
        out["asked"] = asks[:5]
        return out
    w = out["waiting"]
    n = db.scalar(select(func.count(ProgramFinding.id)).where(ProgramFinding.org_key == org, ProgramFinding.status == "proposed")) or 0
    if n:
        w.append({"key": "findings", "n": n, "title": f"{n} finding{'s' if n != 1 else ''} to look at", "sub": "Say which are real problems. Nothing changes until you do.", "href": "#findings"})
    out["findings_new"] = n
    out["findings"] = db.scalar(select(func.count(ProgramFinding.id)).where(ProgramFinding.org_key == org, ProgramFinding.status != "superseded")) or 0
    J = openemr.EhrJob
    jobs = db.scalar(select(func.count(J.id)).where(J.org_key == org, J.status == "waiting")) or 0
    if jobs:
        w.append({"key": "jobs", "n": jobs, "title": f"{jobs} {'piece' if jobs == 1 else 'pieces'} of agent work to approve", "sub": "The agent starts once you say yes.", "href": "#approvals"})
    if out["handed_back"]:
        k = len(out["handed_back"])
        w.append({"key": "handed", "n": k, "title": f"{k} appointment{'s' if k != 1 else ''} the insurance check handed back", "sub": "Someone should look before the visit.", "href": "#findings"})
    ap = da.approvals(db, org, "")
    if ap["actions"]:
        k = len(ap["actions"])
        w.append({"key": "changes", "n": k, "title": f"{k} change{'s' if k != 1 else ''} to approve", "sub": "Prepared by an agent, not made yet.", "href": "#approvals"})
    if ap["claim_reviews"]:
        k = ap["claim_reviews"]
        w.append({"key": "claims", "n": k, "title": f"{k} drafted claim{'s' if k != 1 else ''} and letters to review" if k != 1 else "1 drafted claim or letter to review", "sub": "Nothing is sent without your approval.", "href": "/agent-review"})
    from opsintel import models as m
    q = db.scalar(select(func.count(m.OpsQuestion.id)).where(m.OpsQuestion.org_key == org, m.OpsQuestion.status == "open")) or 0
    if q and (ap["count"] or n or not admin or not g["next"]):
        w.append({"key": "questions", "n": q, "title": f"{q} question{'s' if q != 1 else ''} from the Discovery Agent", "sub": "Things the records can't answer.", "href": "#agent"})
    out["approvals"] = ap["count"] + jobs
    out["jobs"] = dict(latest_jobs(db, org), waiting=jobs)
    if g["next"] and ((p is None and not n) or (p is not None and p.status == "pending_consent")):
        k = g["next"] or "watching"
        out["setup"] = {"next": k, "title": STEP[k], "step": ORDER.index(k) + 1, "of": len(ORDER), "can": admin, "waiting_on_us": k == "baa"}
    return out


@router.get("/api/program/home")
def home(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "viewer")
    if bad:
        return bad
    out = view(db, org, u.role)
    db.commit()
    return JSONResponse(out, headers={"Cache-Control": "no-store"})
