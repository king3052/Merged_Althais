"""The write channel for claim changes: an agent's corrected claims go to the agents' review queue, not to a payer.

When the operational intelligence engine (opsintel/engine.py) deploys a claim change for a clinic's own Althais files
(connector kind "althais"), this channel hands each claim to agent_loop as a fix_claim task:

    the engine's action        "add modifier 25 to these N claims"                  (prepares; changes nothing outside)
    agent_loop proposal        one per claim: old vs. new lines, evidence, the rules engine's check
    a biller's yes             Approve / Edit / Reject in Agent review               (nothing is sent without it)
    agent_loop submit          one idempotent send (sandbox or Claim.MD test account; never production)
    the next 835               agent_loop.reconcile matches it to the ledger
    back here (on_agent_event) the engine's action and case get what the payer actually paid

So the engine never sends a claim, and a person approves every claim change, claim by claim. Verified savings come only
from 835 payments; a test-mode clinic's simulated payer answer is labelled simulated and never counted as savings.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al
from opsintel import execution
from opsintel import models as m

KIND = "althais"
FINAL = ("paid", "partial", "denied", "rejected")


class ReviewQueueChannel:
    name = "review_queue"
    label = "the agents' review queue"

    def handles(self, row: m.OpsConnector, table: str) -> bool:
        return row.kind == KIND and row.industry == "healthcare" and table == "claims"

    def authorize(self, db: Session, org: str, action, policy) -> tuple:
        if policy.mode == "observe":
            return "block", "Observe mode: Althais doesn't change anything."
        return "execute", ("Prepares corrected claims for Agent review. Nothing reaches a payer until a biller approves each "
                           "claim there.")

    def execute(self, db: Session, org: str, act: m.OpsAction, case: m.OpsCase, steps: List[dict]) -> dict:
        linked: Dict[str, int] = {}
        skipped: List[dict] = []
        new_tasks: List[int] = []
        # The same session as the engine's job: agent_loop commits as it goes, and nothing of the job's is pending yet
        # (h_execute calls a channel before it changes anything). A crash after this point is safe to retry: the next
        # attempt finds the proposals already made and links them instead of making new ones.
        adb = db
        al.scope(adb, org)
        for s in steps:
            cid = str(s.get("key") or "")
            pid, why, tid = _hand_off(adb, org, cid, act.id)
            if pid:
                linked[cid] = pid
            elif tid:
                new_tasks.append(tid)
            else:
                skipped.append({"claim": cid, "why": why})
        adb.commit()
        for tid in new_tasks:                              # run each new task: it becomes a proposal (or fails, with a reason)
            t = al.run_task(adb, adb.get(al.AgentTask, tid), f"agent:ops:{act.id}")
            al.scope(adb, org)
            p = adb.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.task_id == tid))
            cid = _claim_of_task(adb, org, t)
            if p is not None:
                linked[cid] = p.id
            else:
                skipped.append({"claim": cid, "why": (t.error or "No proposal was made.")[:200]})
        n = len(linked)
        waiting = (f"{n} corrected claim{'s' if n != 1 else ''} in Agent review, waiting for a biller's yes; then the payer's answer."
                   if n else "No claim could be prepared: " + "; ".join(f"{x['claim']}: {x['why']}" for x in skipped[:3]))
        return {"applied": n, "where": "prepared in Agent review (a biller approves each before it's sent)", "waiting": waiting[:255],
                "result": {"proposals": sorted(set(linked.values())), "claims": linked, "skipped": skipped[:50]}}


def _claim_of_task(adb: Session, org: str, t: al.AgentTask) -> str:
    import json
    import recovery
    cid = int(json.loads(t.payload or "{}").get("case") or 0)
    rc = adb.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == cid))
    return rc.claim_id if rc else ""


def _hand_off(adb: Session, org: str, claim_id: str, action_id: int):
    """(existing proposal id, "", 0) | (0, "", new task id) | (0, why not, 0) for one claim."""
    import json
    import recovery
    RC = recovery.RecoveryCase
    cases = adb.scalars(select(RC).where(RC.org_key == org, RC.claim_id == claim_id, RC.kind.in_(al.SUBMITTABLE))).all()
    if not cases:
        return 0, "no corrected-claim case for this claim in Recovery (the claim file may not be in Althais)", 0
    for rc in cases:
        p = adb.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.case_id == rc.id,
                                                      al.AgentProposal.status.in_(("open", "approved", "edited"))))
        if p is not None:
            return p.id, "", 0
    for rc in cases:
        for t in adb.scalars(select(al.AgentTask).where(al.AgentTask.org_key == org, al.AgentTask.type == "fix_claim",
                                                        al.AgentTask.status.in_(("queued", "running")))):
            if int(json.loads(t.payload or "{}").get("case") or 0) == rc.id:
                return 0, "", t.id
    ready = next((rc for rc in cases if rc.status == "READY"), None)
    if ready is None:
        return 0, f"already {cases[0].status.lower()} in Recovery", 0
    t = al.new_task(adb, org, "fix_claim", {"case": ready.id, "ops_action": action_id}, f"agent:ops:{action_id}")
    return 0, "", t.id


# ── outcomes: agent_loop tells us when a person decides or a payer answers ───────────────────────────────────

def _state(adb: Session, org: str, pid: int) -> dict:
    p = adb.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.id == pid))
    if p is None:
        return {"state": "gone", "paid": 0.0, "expected": 0.0}
    if p.status == "rejected":
        return {"state": "rejected", "paid": 0.0, "expected": p.dollars}
    led = adb.scalar(select(al.AgentLedger).where(al.AgentLedger.org_key == org, al.AgentLedger.proposal_id == pid)
                     .order_by(al.AgentLedger.id.desc()).limit(1))
    if led is None:
        return {"state": "waiting_yes" if p.status == "open" else "approved", "paid": 0.0, "expected": p.dollars}
    return {"state": led.status if led.status != "waiting" else "sent", "paid": float(led.paid or 0), "expected": float(led.expected or 0)}


def refresh(db: Session, org: str, act: m.OpsAction) -> Optional[dict]:
    """Recompute one handed-off action's outcome from agent_loop's rows; settle its case when every claim is final."""
    from opsintel import engine
    res = m.unseal(act.result, {}) if act.result else {}
    pids = res.get("proposals") or []
    if res.get("channel") != ReviewQueueChannel.name or not pids:
        return None
    states = {str(pid): _state(db, org, int(pid)) for pid in pids}
    paid = round(sum(s["paid"] for s in states.values()), 2)
    fixed = sum(1 for s in states.values() if s["state"] in ("paid", "partial"))
    done = all(s["state"] in FINAL for s in states.values())
    simulated = al.is_sandbox(org)
    outcome = {"targeted": len(pids), "fixed": fixed, "paid": paid, "expected": round(sum(s["expected"] for s in states.values()), 2),
               "states": {k: v["state"] for k, v in states.items()}, "final": done, "basis": "paid on the payer's 835",
               "simulated": simulated, "at": m.now().isoformat()}
    prev = res.get("outcome") or {}
    if prev.get("states") == outcome["states"] and prev.get("paid") == paid and prev.get("final") == done:
        return prev
    res["outcome"] = outcome
    act.result = m.seal(res)
    case = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.id == act.case_id))
    if case is None:
        return outcome
    label = " (test-mode payer answer: SIMULATED, not counted as savings)" if simulated else ""
    if not done:
        answered = sum(1 for v in states.values() if v["state"] in ("paid", "partial", "denied"))
        before = sum(1 for v in (prev.get("states") or {}).values() if v in ("paid", "partial", "denied"))
        if answered != before:                          # say something when a payer answers, not on every click
            engine.event(db, org, "outcome_update", case=case, action_id=act.id, simulated=int(simulated),
                         detail=f"{_tally(states)}{label}")
        return outcome
    f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == case.finding_id))
    engine.event(db, org, "outcome_verified", case=case, agent_id=act.agent_id, action_id=act.id, simulated=int(simulated),
                 detail=f"Payers answered: {fixed} of {len(pids)} corrected claims paid, ${paid:,.2f}{label}")
    if fixed and case.stage in engine.TRANSITIONS and "resolved" in engine.TRANSITIONS.get(case.stage, ()):
        if f is not None and fixed == len(pids):
            f.state = "resolved"
        engine.put(case, outcome={"fixed": fixed, "targeted": len(pids), "value": paid, "paid": paid, "basis": "paid",
                                  "verified_in": "the payer's 835", "simulated": simulated})
        engine.move(db, case, "resolved", detail=f"Paid ${paid:,.2f} on {fixed} of {len(pids)} corrected claims, verified on the payer's 835{label}")
    elif case.stage in ("monitoring", "active"):
        engine.move(db, case, "requires_attention", waiting=f"No corrected claim was paid: {_tally(states)}.")
    return outcome


def _tally(states: Dict[str, dict]) -> str:
    names = {"waiting_yes": "waiting for a biller's yes", "approved": "approved, not sent", "sent": "sent, waiting for the payer",
             "paid": "paid", "partial": "partly paid", "denied": "denied again", "rejected": "rejected by a biller", "gone": "removed"}
    count: Dict[str, int] = {}
    for s in states.values():
        count[s["state"]] = count.get(s["state"], 0) + 1
    return ", ".join(f"{n} {names.get(k, k)}" for k, n in sorted(count.items(), key=lambda kv: -kv[1]))


def on_agent_event(db: Session, org: str, event: str, proposal) -> None:
    """agent_loop.HOOKS: a decision or a payer's answer on a proposal that came from the engine."""
    if proposal is None:
        return
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.status == "done", m.OpsAction.external == 1)).all()
    for a in acts:
        res = m.unseal(a.result, {}) if a.result else {}
        if res.get("channel") == ReviewQueueChannel.name and proposal.id in (res.get("proposals") or []):
            refresh(db, org, a)


CHANNEL = ReviewQueueChannel()
if not any(getattr(c, "name", "") == CHANNEL.name for c in execution.CHANNELS):
    execution.CHANNELS.append(CHANNEL)
if on_agent_event not in al.HOOKS:
    al.HOOKS.append(on_agent_event)
