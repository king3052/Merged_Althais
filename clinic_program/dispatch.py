"""Phase 4: a confirmed finding goes to the agent that handles its type, or becomes an engineering case.

    approval_required agent  agent_loop fix_claim tasks for the finding's claims (its Recovery cases), through the
                             existing loop unchanged: proposal -> a person approves each -> one idempotent send ->
                             835 reconciliation -> ledger; every step in the hash-chained audit log
    shadow agent             what it would do, computed in memory and sealed: nothing enters Agent review and
                             nothing can be sent
    no agent / disabled      an engineering case: a person builds, tests and approves an agent. Nothing auto-deploys.

The finding is resolved when every live task it started is finished and the payer's 835 shows money on at least one
(agent_loop's "reconciled" hook), with what was paid, from the ledger. Estimates are never counted as resolved money.
"""
from __future__ import annotations

import json
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al
from clinic_program import findings, registry
from clinic_program.models import Dispatch, EngineeringCase, ProgramFinding, seal

LIVE_TASK_DONE = ("rejected", "reconciled", "failed", "done")


class DispatchError(ValueError):
    pass


def _cases_for(db: Session, org: str, f: ProgramFinding, kinds: List[str]):
    """The finding's Recovery cases an agent can work: right kind, ready, not already proposed, queued or rejected."""
    import recovery
    claims = (json.loads(f.evidence or "{}").get("claims") or [])
    if not claims or not kinds:
        return []
    RC = recovery.RecoveryCase
    rows = db.scalars(select(RC).where(RC.org_key == org, RC.claim_id.in_(claims), RC.kind.in_(kinds))).all()
    busy = set(db.scalars(select(al.AgentProposal.case_id).where(al.AgentProposal.org_key == org,
                                                                al.AgentProposal.status.in_(("open", "approved", "edited", "rejected", "withdrawn")))))
    for t in db.scalars(select(al.AgentTask).where(al.AgentTask.org_key == org, al.AgentTask.type == "fix_claim",
                                                   al.AgentTask.status.in_(("queued", "running", "proposed")))):
        try:
            busy.add(int(json.loads(t.payload or "{}").get("case")))
        except (TypeError, ValueError):
            pass
    return [c for c in rows if c.id not in busy and c.status == ("OPEN" if c.kind in al.LETTER_KINDS else "READY")]


def _paths(db: Session, org: str, agent_id: str, finding_id: int, who: str) -> List[dict]:
    """The execution path each of the agent's steps will take (clearinghouse > EHR API > screen), written to the audit log."""
    out = []
    for s in json.loads(next((r.steps for r in registry.entries(db, org) if r.agent_id == agent_id), "[]")):
        c = registry.choose(db, org, s["step"])
        out.append({"step": s["step"], "path": c["path"]})
        al.audit(db, org, who, "program_path", detail=f"finding {finding_id}, {agent_id}, {s['step']}: {c['path']} ({c['why'][:200]})")
    return out


def dispatch(db: Session, org: str, fid: int, who: str) -> Dispatch:
    f = findings.get(db, org, fid)
    if f.status != "confirmed":
        raise DispatchError("Only a confirmed finding can be dispatched. Confirm it first.")
    import agent_rollout
    why = agent_rollout.paused(db, org)
    if why:
        raise DispatchError(why)
    if f.finding_type == "automation_candidate" and not al.is_sandbox(org):
        return _engineering(db, org, f, who)                 # recording and replaying a task is for test systems: here, people at Althais build it
    if f.finding_type == "automation_candidate":
        return _record_request(db, org, f, who)
    agent = registry.match(db, org, f.finding_type)
    if agent is None:
        return _engineering(db, org, f, who)
    spec = registry.BY_ID.get(agent.agent_id, {})
    if agent.agent_id == "autofill" and not al.is_sandbox(org):
        return _engineering(db, org, f, who)                 # shadow mode would only note it down; a clinic that asks gets a person
    paths = _paths(db, org, agent.agent_id, f.id, who)
    if agent.status == "approval_required" and spec.get("case_kinds"):
        cases = _cases_for(db, org, f, spec["case_kinds"])
        if not cases:
            raise DispatchError("None of this finding's claims is ready for the agent (already in Agent review, already decided, "
                                "or not something a corrected claim fixes). Nothing was dispatched.")
        tasks = [al.new_task(db, org, "fix_claim", {"case": c.id, "program_finding": f.id}, who) for c in cases]
        d = Dispatch(org_key=org, finding_id=f.id, agent_id=agent.agent_id, mode="live", task_ids=json.dumps([t.id for t in tasks]),
                     summary=json.dumps({"cases": len(cases), "paths": paths}), status="open", by=who[:255])
        db.add(d)
        findings.move(db, f, "dispatched", who, f"{agent.name}: {len(cases)} claim(s) to Agent review")
        db.commit()
        for t in tasks:                                       # the loop's own runner: proposals land in Agent review
            al.run_task(db, t, who)
            al.scope(db, org)
        return d
    return _shadow(db, org, f, agent, spec, paths, who)


def _shadow(db: Session, org: str, f: ProgramFinding, agent, spec: dict, paths: List[dict], who: str) -> Dispatch:
    would, dollars = [], 0.0
    for c in _cases_for(db, org, f, [k for k in spec.get("case_kinds", []) if k in al.SUBMITTABLE]):
        try:
            p = al.tool_propose_fix(db, org, c)                # read-only: builds the corrected claim in memory
        except Exception as e:                                # noqa: BLE001
            would.append({"case": c.id, "error": type(e).__name__})
            continue
        dollars += p.dollars
        would.append({"case": c.id, "edits": p.edits, "dollars": p.dollars, "blocked": p.blocked})
    summary = {"would_propose": len([w for w in would if "edits" in w]), "dollars": round(dollars, 2), "paths": paths,
               "note": f"{agent.name} is in shadow mode: it records what it would do; nothing reaches Agent review or a payer."}
    if not spec.get("case_kinds"):
        summary["note"] = f"{agent.name} is in shadow mode and doesn't run through the review queue yet: a person acts on the suggested fix."
    d = Dispatch(org_key=org, finding_id=f.id, agent_id=agent.agent_id, mode="shadow", summary=json.dumps(summary),
                 sealed=seal(would) if would else "", status="shadow", by=who[:255])
    db.add(d)
    findings.move(db, f, "dispatched", who, f"{agent.name} (shadow): {summary['would_propose']} would-be proposal(s)")
    db.commit()
    return d


def _record_request(db: Session, org: str, f: ProgramFinding, who: str) -> Dispatch:
    """An automation candidate: no agent exists for this task yet, so ask the people who do it to record it once (the
    recorder turns that into a workflow an agent runs, dry run first and with approval for every write)."""
    from clinic_program import recorder
    q = recorder.request_recording(db, org, f, who)
    d = Dispatch(org_key=org, finding_id=f.id, agent_id="recorder", mode="record", summary=json.dumps({"record_request": q.id, "role": q.role}),
                 status="open", by=who[:255])
    db.add(d)
    findings.move(db, f, "dispatched", who, f"recording requested from {(q.role or 'staff').replace('_', ' ')}")
    db.commit()
    return d


def _engineering(db: Session, org: str, f: ProgramFinding, who: str) -> Dispatch:
    ev = json.loads(f.evidence or "{}")
    case = EngineeringCase(org_key=org, finding_id=f.id, finding_type=f.finding_type,
                           summary=json.dumps({"title": f.title, "counts": ev.get("counts") or {}, "suggested_fix": f.suggested_fix,
                                               "dollars_month": f.estimated_dollars, "hours_month": f.estimated_hours_per_month}),
                           status="open", notes=json.dumps([{"by": who, "note": "Opened from a confirmed finding; no agent handles this type."}]))
    db.add(case)
    db.flush()
    d = Dispatch(org_key=org, finding_id=f.id, agent_id="", mode="engineering", engineering_case_id=case.id,
                 summary=json.dumps({"engineering_case": case.id}), status="open", by=who[:255])
    db.add(d)
    if not al.is_sandbox(org):
        try:
            import ops_alerts
            ops_alerts.notify("A clinic asked Althais to fix something it found", org, every_time=True,
                              detail=f"Request {case.id}: {f.title}" + (f" (about {f.estimated_hours_per_month} hours a month)" if f.estimated_hours_per_month else ""),
                              then="It's on the admin page at /admin/watching, under Requests. The clinic sees each status you set there.")
        except Exception:                                    # noqa: BLE001
            pass
    al.audit(db, org, who, "program_engineering_case", detail=f"case {case.id} for finding {f.id} ({f.finding_type})")
    findings.move(db, f, "dispatched", who, f"engineering case {case.id}: no agent handles {f.finding_type} yet")
    db.commit()
    return d


CASE_FLOW = {"open": {"building", "declined"}, "building": {"testing", "declined"}, "testing": {"approved", "building", "declined"},
             "approved": set(), "declined": set()}


def move_case(db: Session, org: str, cid: int, status: str, who: str, note: str = "") -> EngineeringCase:
    c = db.scalar(select(EngineeringCase).where(EngineeringCase.org_key == org, EngineeringCase.id == cid))
    if c is None:
        raise DispatchError("No such engineering case.")
    if status not in CASE_FLOW.get(c.status, set()):
        raise DispatchError(f"An engineering case that is {c.status} can't become {status}.")
    notes = json.loads(c.notes or "[]") + [{"by": who, "note": (note or f"{c.status} -> {status}")[:500]}]
    c.status, c.notes = status, json.dumps(notes[-50:])
    if status in ("building", "testing") and not c.owner:
        c.owner = who[:255]
    al.audit(db, org, who, "program_engineering_" + status, detail=f"case {c.id}")
    db.commit()
    return c


# ── resolution: the payer's answer, through agent_loop's hook ─────────────────────────────────────────────────────

def _on_agent_event(db: Session, org: str, event: str, proposal) -> None:
    if event not in ("reconciled", "decided"):
        return
    for d in db.scalars(select(Dispatch).where(Dispatch.org_key == org, Dispatch.mode == "live", Dispatch.status == "open")):
        ids = set(json.loads(d.task_ids or "[]"))
        if proposal.task_id not in ids:
            continue
        tasks = list(db.scalars(select(al.AgentTask).where(al.AgentTask.org_key == org, al.AgentTask.id.in_(ids))))
        if not all(t.status in LIVE_TASK_DONE for t in tasks):
            return
        props = list(db.scalars(select(al.AgentProposal.id).where(al.AgentProposal.org_key == org, al.AgentProposal.task_id.in_(ids))))
        paid = sum(l.paid for l in db.scalars(select(al.AgentLedger).where(al.AgentLedger.org_key == org, al.AgentLedger.proposal_id.in_(props))))
        d.status = "done"
        f = db.scalar(select(ProgramFinding).where(ProgramFinding.org_key == org, ProgramFinding.id == d.finding_id))
        if f is not None and f.status == "dispatched" and paid > 0:
            findings.move(db, f, "resolved", "Althais (the payer's 835)", f"paid ${paid:,.2f} on the agent's corrected claims (verified on the 835)")
        return


def register_hooks() -> None:
    if _on_agent_event not in al.HOOKS:
        al.HOOKS.append(_on_agent_event)


def view(db: Session, org: str) -> dict:
    ds = list(db.scalars(select(Dispatch).where(Dispatch.org_key == org).order_by(Dispatch.id.desc()).limit(100)))
    cs = list(db.scalars(select(EngineeringCase).where(EngineeringCase.org_key == org).order_by(EngineeringCase.id.desc()).limit(100)))
    return {"dispatches": [{"id": d.id, "finding_id": d.finding_id, "agent_id": d.agent_id, "mode": d.mode, "status": d.status,
                            "tasks": len(json.loads(d.task_ids or "[]")), "summary": json.loads(d.summary or "{}"), "by": d.by,
                            "at": d.created_at.isoformat() + "Z"} for d in ds],
            "engineering_cases": [{"id": c.id, "finding_id": c.finding_id, "finding_type": c.finding_type, "status": c.status,
                                   "owner": c.owner, "summary": json.loads(c.summary or "{}"), "notes": json.loads(c.notes or "[]"),
                                   "at": c.created_at.isoformat() + "Z"} for c in cs]}
