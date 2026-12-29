"""What each built agent is doing right now, read from the rows its own work writes. The orbs in the console show this and
nothing else (static/ops/orbs.js); no state here comes from a timer or a guess.

    state      watching   on and idle, or built and not in use
               working    a row says it is running now
               needs      waiting for a person, unsure, or failed (error carries the reason). A failure is never "done"
               done       its latest piece of work finished and nothing is waiting
    on         False when it is paused, turned off or can't run at this clinic: the page dims the orb and says so
    tracked    "full", "partial" (gap says what isn't recorded) or "none"

Order when several are true: working, failed, waiting for a person, done, watching.
Only built agents are here. Roles that don't exist yet (scheduling, prior authorization) get no row and so no orb."""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from typing import Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import agent_loop as al
from clinic_program import observation, openemr, recorder, registry, vbc
from clinic_program.models import Dispatch, ProgramFinding
from opsintel import models as m
from opsintel import phi_guard

SILENT = dt.timedelta(minutes=2)        # an EHR step gives up after 25 seconds, so a "running" job this quiet has lost its browser

# key, name, tone, page, what it does, ops_agents templates that do the same work, registry id
AGENTS = [
    ("discovery", "Discovery Agent", "althais", "#agent", "Finds where the office's time goes and what to fix first.", (), ""),
    ("insurance_check", "Insurance check", "frontdesk", "#findings", "Checks coverage before each visit and notes the answer on the appointment.",
     ("insurance_verification",), "insurance_check"),
    ("record_repeat", "Record and repeat", "althais", "#program", "Repeats a task after someone shows it once.", (), ""),
    ("autofill", "Autofill", "althais", "#autofill", "Captures information once and fills it into the second system.", (), "autofill"),
    ("trials", "Trial matching", "clinical", "#trials", "Lists patients who may qualify for a trial or medicine program.", (), ""),
    ("vbc", "Value-based care", "clinical", "#vbc", "Finds conditions a note documents that the visit didn't code, and overdue screenings.", (), ""),
    ("denials", "Denials", "revenue", "/agent-review", "Drafts corrected claims for a biller to approve.", ("corrected_claim_agent",), "denials"),
    ("appeals", "Appeals", "revenue", "/agent-review", "Drafts appeal letters for a biller to approve.", (), "appeals"),
    ("pre_send", "Pre-send check", "revenue", "/precheck", "Checks new claims for problems that caused earlier denials.", ("claim_precheck",), "pre_send"),
    ("coding_feedback", "Coding feedback", "revenue", "#findings", "Shows the coding habits behind denials.",
     ("documented_services_check", "provider_coding_feedback"), "coding_feedback"),
    ("claim_follow_up", "Claim follow-up", "revenue", "#findings", "Finds claims no payer has answered.", ("claim_follow_up",), ""),
    ("visit_fix", "OpenEMR visit fix", "revenue", "#findings", "Corrects the visit behind a denial.", (), ""),
]
ROLES = {"insurance_verification": ("insurance_check",), "claims": ("pre_send", "claim_follow_up"), "medical_coding": ("coding_feedback",),
         "denial_management": ("denials", "appeals")}
TEAMMATES = {"presend": "pre_send", "followup": "claim_follow_up", "coding": "coding_feedback"}      # teammates.py's keys
GAPS = {
    "discovery": "While it reads a clinic's recorded steps (about two seconds, nightly or by button) it isn't marked as running.",
    "record_repeat": "A run is recorded when it ends, so it never shows as working.",
    "vbc": "Suggestions are recorded, but reading the notes isn't: running and failed reads aren't tracked.",
    "autofill": "Its captures and fills aren't recorded as runs.",
    "trials": "Matching runs when the page asks and isn't recorded.",
}
UNTRACKED = ("autofill", "trials")
RANK = ("working", "failed", "needs", "done", "watching")


def _s(rank: str, text: str, error: str = "", on: bool = True, at: Optional[dt.datetime] = None) -> dict:
    return {"rank": rank, "state": "needs" if rank == "failed" else rank, "text": text, "error": _safe(error), "on": on,
            "at": at.isoformat() + "Z" if at else None}


def _safe(msg: str) -> str:
    msg = " ".join(str(msg or "").split())[:240]
    return "The details are hidden because they may include patient information." if msg and phi_guard.string_hits(msg) else msg


def _n(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def best(items: List[dict]) -> Optional[dict]:
    items = [x for x in items if x]
    return min(items, key=lambda x: RANK.index(x["rank"])) if items else None


# ── one reader per kind of work ─────────────────────────────────────────────────────────────────────────────────────

def _discovery(db: Session, org: str) -> dict:
    from opsintel import discovery_agent as da
    now = m.now()
    job = db.scalar(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.kind == "discovery_agent").order_by(m.OpsJob.id.desc()).limit(1))
    if job is not None and job.status == "running" and job.lease_until and job.lease_until > now:
        return _s("working", "Going through your records")
    if job is not None and job.last_error and not job.last_error.startswith("deferred:") and (job.status == "failed" or (job.status == "queued" and job.attempts)):
        return _s("failed", "Its last run failed" + ("; it will try again" if job.status == "queued" else ""), job.last_error)
    last = db.scalar(select(al.AgentAudit).where(al.AgentAudit.org_key == org, al.AgentAudit.action.in_(("program_discovery_run", "program_discovery_failed")))
                     .order_by(al.AgentAudit.id.desc()).limit(1))
    if last is not None and last.action == "program_discovery_failed":
        return _s("failed", "Its last run failed", last.detail, at=last.at)
    find = db.scalar(select(func.count(ProgramFinding.id)).where(ProgramFinding.org_key == org, ProgramFinding.status == "proposed")) or 0
    asks = db.scalar(select(func.count(m.OpsQuestion.id)).where(m.OpsQuestion.org_key == org, m.OpsQuestion.status == "open")) or 0
    if find or asks:
        return _s("needs", " and ".join(x for x in (_n(find, "finding") + " to confirm" if find else "", _n(asks, "question") + " for your team" if asks else "") if x))
    p = observation.current(db, org)
    if observation.is_recording(p):
        return _s("watching", "Watching how the office works")
    if p is not None and p.status == "paused":
        return _s("watching", "Paused", on=False)
    if da.active(db, org):
        return _s("watching", "On, between runs")
    return _s("watching", "Finished its last look; not watching now" if last is not None else "Not started yet", on=False)


def _look(db: Session, org: str) -> Optional[dict]:
    """The Discovery Agent looking through the EHR's lists right now (records.py)."""
    from clinic_program import tebra_look
    if tebra_look.running(tebra_look._row(db, org)[1]):
        return _s("working", "Looking through Tebra")
    J = openemr.EhrJob
    j = db.scalar(select(J).where(J.org_key == org, J.workflow == "openemr_records").order_by(J.id.desc()).limit(1))
    if j is None or j.status != "running" or dt.datetime.utcnow() - j.updated_at >= SILENT:
        return None
    return _s("working", "Looking through the records")


def _ehr(db: Session, org: str, workflow: str, noun: str) -> Optional[dict]:
    """The latest batch of approved work in the EHR (openemr.py). An older batch is history once a newer one exists."""
    J = openemr.EhrJob
    rows = list(db.scalars(select(J).where(J.org_key == org, J.workflow == workflow).order_by(J.id.desc()).limit(60)))
    if not rows:
        return None
    unfinished = [j for j in rows if j.status in ("waiting", "approved", "running")]
    # jobs of one batch are written in the same moment
    batch = [j for j in rows if j in unfinished or (rows[0].created_at - j.created_at) < dt.timedelta(seconds=5)]
    c, now = Counter(j.status for j in batch), dt.datetime.utcnow()
    over = c["done"] + c["stopped"]
    live = [j for j in batch if j.status == "running" and now - j.updated_at < SILENT]
    ended = [j.updated_at for j in batch if j.status in ("done", "stopped")]
    moving = bool(ended) and now - max(ended) < SILENT                       # one just ended: the browser is picking up the next
    if live or (c["approved"] and moving and not c["running"]):
        return _s("working", f"{over + len(live)} of {len(batch) - c['waiting']} {noun}s")
    if c["running"]:
        return _s("failed", "Stopped part way", "The browser running this went quiet. Check that visit in the EHR before running it again.")
    if c["waiting"]:
        return _s("needs", f"{_n(c['waiting'], noun)} waiting for approval")
    if c["stopped"]:
        stop = next(j for j in batch if j.status == "stopped")
        return _s("needs", f"{c['done']} done, {c['stopped']} handed to a person", stop.escalation, at=stop.updated_at)
    if c["approved"]:
        return _s("watching", f"{_n(c['approved'], noun)} approved, waiting for the browser to start")
    return _s("done", f"{_n(c['done'], noun)} done", at=max(j.updated_at for j in batch))


def _claims(db: Session, org: str, kinds, noun: str) -> Optional[dict]:
    """Denials and appeals: agent_loop's tasks, proposals and sends."""
    import recovery
    T, P, S = al.AgentTask, al.AgentProposal, al.AgentSubmission
    kind_of: Dict[int, str] = {}
    tasks = list(db.scalars(select(T).where(T.org_key == org, T.status.in_(("queued", "running", "failed")))))
    for t in tasks:
        if t.type == "fix_claim":
            try:
                cid = int(json.loads(t.payload or "{}").get("case") or 0)
            except (ValueError, TypeError):
                cid = 0
            kind_of[t.id] = db.scalar(select(recovery.RecoveryCase.kind).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == cid)) or ""
        elif kinds == al.SUBMITTABLE:
            kind_of[t.id] = kinds[0]                 # reading the clinic's files is the denials agent's own work
    mine = [t for t in tasks if kind_of.get(t.id) in kinds]
    running = [t for t in mine if t.status == "running"]
    if running:
        return _s("working", f"Drafting {noun}s" if any(t.type == "fix_claim" for t in running) else "Reading claim and payment files")
    failed = sorted((t for t in mine if t.status == "failed"), key=lambda t: t.id)
    if failed:
        return _s("failed", _n(len(failed), noun) + " failed", failed[-1].error or "No reason was recorded.", at=failed[-1].finished_at)
    subs = list(db.execute(select(S.status, S.message, S.sent_at).join(P, P.id == S.proposal_id)
                           .where(S.org_key == org, P.org_key == org, P.kind.in_(kinds)).order_by(S.id)))
    bad = [s for s in subs if s.status in ("failed", "unknown")]
    if bad:
        return _s("failed", _n(len(bad), "send") + " didn't go through", bad[-1].message or "No reason was recorded.")
    if any(s.status == "sending" for s in subs):
        return _s("working", f"Sending an approved {noun}")
    stat = Counter(db.scalars(select(P.status).where(P.org_key == org, P.kind.in_(kinds))))
    ready = sum(s.status == "ready" for s in subs)
    unsent = max(0, stat["approved"] + stat["edited"] - len(subs))
    if stat["open"] or ready or unsent:
        return _s("needs", ", ".join(x for x in (f"{stat['open']} waiting for approval" if stat["open"] else "",
                                                f"{ready + unsent} approved and ready to send" if ready + unsent else "") if x))
    queued = [t for t in mine if t.status == "queued"]
    if queued:
        return _s("watching", _n(len(queued), "task") + " queued")
    sent = [s for s in subs if s.status == "sent"]
    return _s("done", _n(len(sent), noun) + " sent", at=sent[-1].sent_at) if sent else None


def _ops(db: Session, org: str, templates) -> Optional[dict]:
    """The operational engine's agents (ops_agents) and what they planned or ran (ops_actions)."""
    agents = list(db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.template_key.in_(templates)))) if templates else []
    if not agents:
        return None
    A = m.OpsAction
    acts = list(db.execute(select(A.id, A.case_id, A.status, A.reason, A.executed_at).where(A.org_key == org, A.agent_id.in_([a.id for a in agents])).order_by(A.id)))
    if any(a.status == "executing" for a in acts):
        return _s("working", "Making an approved change")
    held = next((a for a in agents if a.status == "suspended"), None)
    if held is not None:
        return _s("failed", "Stopped by Althais", held.status_reason or "No reason was recorded.")
    latest = {a.case_id: a for a in acts}            # a problem's newest action is what stands
    bad = [a for a in latest.values() if a.status in ("failed", "blocked", "rolled_back")]
    if bad:
        return _s("failed", _n(len(bad), "change") + " didn't go through", bad[-1].reason or "No reason was recorded.")
    wait = sum(a.status == "awaiting_approval" for a in acts)
    if wait:
        return _s("needs", _n(wait, "change") + " waiting for approval")
    if all(a.status == "paused" for a in agents):
        return _s("watching", "Paused", on=False)
    if any(a.status in ("developing", "training", "validating") for a in agents):
        return _s("watching", "Being built and tested", on=False)
    done = [a for a in latest.values() if a.status == "done"]
    if done:
        return _s("done", _n(len(done), "change") + " made", at=max((a.executed_at for a in done if a.executed_at), default=None))
    return _s("watching", "On, waiting for work")


def _recorder(db: Session, org: str) -> dict:
    R, W = recorder.Recording, recorder.WorkflowRun
    recs = list(db.scalars(select(R).where(R.org_key == org, R.status != "retired")))
    last = {w.recording_id: w for w in db.scalars(select(W).where(W.org_key == org).order_by(W.id))}
    stopped = [w for w in last.values() if w.status in ("stopped", "refused") and any(r.id == w.recording_id for r in recs)]
    if stopped:
        w = stopped[-1]
        return _s("failed", "Its last run stopped" if w.status == "stopped" else "Its last run was refused", w.escalation or "No reason was recorded.", at=w.created_at)
    ask = db.scalar(select(func.count(recorder.RecordRequest.id)).where(recorder.RecordRequest.org_key == org, recorder.RecordRequest.status == "open")) or 0
    new = sum(r.status == "recorded" for r in recs)
    if ask or new:
        return _s("needs", " and ".join(x for x in (_n(ask, "task") + " waiting to be shown" if ask else "", _n(new, "recording") + " to set up" if new else "") if x))
    done = [w for w in last.values() if w.status == "done"]
    if done:
        return _s("done", "Last run finished" + (" (practice)" if done[-1].mode == "dry_run" else ""), at=done[-1].created_at)
    return _s("watching", _n(len(recs), "task") + " ready for a practice run" if recs else "Ready; nobody has shown it a task yet")


def _vbc(db: Session, org: str) -> dict:
    n = Counter(db.scalars(select(vbc.VbcSuggestion.status).where(vbc.VbcSuggestion.org_key == org)))
    if n["pending"]:
        return _s("needs", _n(n["pending"], "suggestion") + " to review")
    return _s("done", _n(sum(n.values()), "suggestion") + " reviewed") if n else _s("watching", "Ready; no notes read yet")


# ── all of them ─────────────────────────────────────────────────────────────────────────────────────────────────────

def view(db: Session, org: str) -> dict:
    import agent_rollout
    from opsintel import registry as ops_registry
    al.scope(db, org)
    test, pause = al.is_sandbox(org), agent_rollout.paused(db, org)
    reg = {r.agent_id: r.status for r in registry.entries(db, org)}
    noted = {a for a in db.scalars(select(Dispatch.agent_id).where(Dispatch.org_key == org, Dispatch.mode == "shadow", Dispatch.status == "shadow"))}
    out = []
    for key, name, tone, where, about, templates, rid in AGENTS:
        if key == "discovery":
            s = _look(db, org) or _discovery(db, org)
        elif key == "insurance_check":
            s = best([_ehr(db, org, openemr.INSURANCE["id"], "appointment"), _ops(db, org, templates)])
        elif key == "visit_fix":
            s = _ehr(db, org, openemr.WORKFLOW["id"], "visit")
        elif key == "denials":
            s = best([_claims(db, org, al.SUBMITTABLE, "corrected claim"), _ops(db, org, templates)])
        elif key == "appeals":
            s = _claims(db, org, al.LETTER_KINDS, "letter")
        elif key == "record_repeat":
            s = _recorder(db, org)
        elif key == "vbc":
            s = _vbc(db, org)
        elif key in UNTRACKED:
            s = _s("watching", "Ready to use")
        else:
            s = _ops(db, org, templates)
        s = s or _s("watching", "Suggestions only; nothing to do yet" if reg.get(rid) == "shadow" and rid not in noted else "Ready; nothing to do yet")
        if s["rank"] != "working":                                       # work in progress is shown even as someone turns it off
            if rid and reg.get(rid) == "disabled":
                s = _s("watching", "Turned off", on=False)
            elif key in ("insurance_check", "visit_fix") and not test and s["rank"] == "watching":
                s = _s("watching", "Not available at your clinic yet", on=False)
            elif pause and key in ("insurance_check", "visit_fix", "denials", "appeals") and s["rank"] in ("watching", "done"):
                s = _s("watching", "Paused", on=False)
        out.append({"key": key, "name": name, "tone": tone, "where": where, "about": about, **s,
                    "tracked": "none" if key in UNTRACKED else "partial" if key in GAPS else "full", "gap": GAPS.get(key, "")})
    by = {a["key"]: a for a in out}
    roles = {}
    for r, keys in ROLES.items():
        b = best([by[k] for k in keys])
        roles[r] = {**{k: b[k] for k in ("rank", "state", "error", "on", "at", "tone")}, "key": r,
                    "text": b["text"] if len(keys) == 1 or b["rank"] == "watching" else f"{b['name']}: {b['text']}"}
    names = {a["name"].lower(): a["key"] for a in out}
    for t, tpl in ops_registry.all_templates().items():                  # the activity feed names the engine's agents
        k = next((x[0] for x in AGENTS if t in x[5]), "")
        if k:
            names[tpl.name.lower()] = names[t.lower()] = k
    return {"agents": out, "roles": roles, "names": names, "teammates": TEAMMATES}
