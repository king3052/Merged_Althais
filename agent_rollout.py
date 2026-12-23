"""
agent_rollout.py: how far the agents may go at each real clinic, and how an approved fix leaves Althais there.

    shadow   the agents propose and people decide; nothing can leave Althais. Where every real clinic starts.
    pilot    approved fixes are handed to the clinic to send, at most PILOT_CAP a day
    live     the same, at most LIVE_CAP a day
    paused   (at any stage) no new proposals, dispatches, hand-offs or EHR work. Clinic admins and Althais can both pause;
             a pause by Althais is lifted only by Althais.

Only an Althais admin moves a clinic up, one stage at a time, and only when checks() for the next stage all pass.
Moving down is always allowed. Test-mode clinics skip all of this: they use the sandbox, and nothing reaches a payer.

The hand-off (real clinics). Althais doesn't send a real clinic's claims itself yet, so an approval doesn't count as sent:

    approved -> hand_off(): submission "ready" -> the clinic sends it from its own system -> confirm_sent(): "sent",
                the ledger starts waiting for the payer
                                               -> withdraw(): "withdrawn", the clinic handles it by hand in Recovery

One submission row per approval (the same idempotency key as every other send), so a fix is handed off and counted once.
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import re
from typing import List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

import agent_loop as al
from auth import Base, engine

router = APIRouter()

STAGES = ("shadow", "pilot", "live")
CAP = {"shadow": 0, "pilot": 10, "live": 100}          # hand-offs a day
MIN_DECISIONS, MIN_AGREEMENT = 10, 0.90                # shadow -> pilot: approved without a change
MIN_ANSWERS, MIN_PAID = 10, 0.70                       # pilot -> live: the payer answered, and paid something
STALE_READY_DAYS, NO_ANSWER_DAYS = 3, 45               # when a hand-off or a silent payer needs a person


class AgentRollout(Base):
    __tablename__ = "agent_rollouts"
    __table_args__ = (UniqueConstraint("org_key", name="uq_agent_rollout"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    stage: Mapped[str] = mapped_column(String(16), default="shadow")
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    paused_by_althais: Mapped[bool] = mapped_column(Boolean, default=False)
    pause_reason: Mapped[str] = mapped_column(String(300), default="")
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=al._now, onupdate=al._now)


Base.metadata.create_all(engine, tables=[AgentRollout.__table__])


def enable_rls(conn) -> bool:
    """The same per-clinic row-level security as the other agent tables (Postgres only)."""
    if conn.dialect.name != "postgresql":
        return False
    t = AgentRollout.__tablename__
    conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
    conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
    conn.execute(text(f"DROP POLICY IF EXISTS {t}_tenant ON {t}"))
    conn.execute(text(f"CREATE POLICY {t}_tenant ON {t} USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                      f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
    return True


try:
    with engine.begin() as _c:
        enable_rls(_c)
except Exception as _e:                                # noqa: BLE001  never take the app down over this
    print(f"[agent_rollout] row-level security not set: {type(_e).__name__}", flush=True)


class RolloutError(ValueError):
    pass


# ── the stage, and the one gate every agent action passes ───────────────────────────────────────────────────────────

def row(db: Session, org: str) -> Optional[AgentRollout]:
    return db.scalar(select(AgentRollout).where(AgentRollout.org_key == org))


def _ensure(db: Session, org: str) -> AgentRollout:
    r = row(db, org)
    if r is None:
        r = AgentRollout(org_key=org, stage="shadow")
        db.add(r)
        db.flush()
    return r


def paused(db: Session, org: str) -> str:
    """Why the agents are stopped here, or "" when they aren't. A pause holds in test mode too."""
    r = row(db, org)
    if r is None or not r.paused:
        return ""
    return "The agents are paused" + (" by Althais" if r.paused_by_althais else "") + (f": {r.pause_reason}" if r.pause_reason else "") + "."


def handed_off_today(db: Session, org: str) -> int:
    start = al._now().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.count(al.AgentSubmission.id)).where(al.AgentSubmission.org_key == org, al.AgentSubmission.environment == "clinic",
                                                                     al.AgentSubmission.created_at >= start)) or 0


# ── the BAA ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def baa_on_file(db: Session, org: str) -> str:
    """How the signed BAA is recorded: confirmed by Althais (observation period), recorded by the clinic, or ""."""
    from clinic_program.models import ObservationPeriod
    if db.scalar(select(ObservationPeriod.id).where(ObservationPeriod.org_key == org, ObservationPeriod.baa_confirmed == 1).limit(1)):
        return "confirmed by Althais"
    import clinic_setup
    b = (clinic_setup.load(db, org).get("baa") or {})
    return f"signed {b['signedAt']}, recorded by the clinic" if b.get("signedAt") else ""


# ── the evidence for moving up ──────────────────────────────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=1)
def _claims_eval() -> float:
    """The corrected-claims agent on its 50 made-up claims. Deterministic, so once per process is enough."""
    from clinic_program import registry
    return registry.eval_score("denials")


def results(db: Session, org: str) -> dict:
    """What people decided, what payers answered, and what is waiting on someone."""
    kinds = al.SUBMITTABLE
    n = dict(db.execute(select(al.AgentProposal.status, func.count(al.AgentProposal.id)).where(
        al.AgentProposal.org_key == org, al.AgentProposal.kind.in_(kinds)).group_by(al.AgentProposal.status)).all())
    decided = sum(n.get(s, 0) for s in ("approved", "edited", "rejected", "withdrawn"))
    unchanged = n.get("approved", 0)                     # a fix the clinic withdrew counts against the agents
    led = list(db.scalars(select(al.AgentLedger).where(al.AgentLedger.org_key == org)))
    answered = [e for e in led if e.status != "waiting"]
    paid = [e for e in answered if e.paid > 0]
    subs = list(db.scalars(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org, al.AgentSubmission.status.in_(("ready", "unknown")))))
    ready = [s for s in subs if s.status == "ready"]
    now, silent = al._now(), (dt.date.today() - dt.timedelta(days=NO_ANSWER_DAYS)).isoformat()
    return {"open": n.get("open", 0), "decided": decided, "unchanged": unchanged, "agreement": round(unchanged / decided, 3) if decided else None,
            "ready": len(ready), "ready_stale": len([s for s in ready if (now - s.created_at).days >= STALE_READY_DAYS]),
            "waiting": len(led) - len(answered), "no_answer": len([e for e in led if e.status == "waiting" and e.sent_day and e.sent_day < silent]),
            "answered": len(answered), "paid": len(paid), "paid_rate": round(len(paid) / len(answered), 3) if answered else None,
            "paid_dollars": round(sum(e.paid for e in paid), 2), "unknown": len(subs) - len(ready),
            "failed_7d": db.scalar(select(func.count(al.AgentTask.id)).where(
                al.AgentTask.org_key == org, al.AgentTask.status == "failed", al.AgentTask.finished_at >= now - dt.timedelta(days=7),
                ~al.AgentTask.error.like("Denied again%"), ~al.AgentTask.error.like("Withdrawn%"))) or 0}


def checks(db: Session, org: str, to: str, res: Optional[dict] = None) -> List[dict]:
    """What must be true before this clinic moves to `to`. Every line is computed from stored records."""
    import monitor
    res = res or results(db, org)
    out = []

    def add(key, title, ok, detail):
        out.append({"key": key, "title": title, "ok": bool(ok), "detail": detail})

    if to == "pilot":
        baa = baa_on_file(db, org)
        add("baa", "Signed BAA on file", baa, baa or "Record it at Clinic setup, or confirm it on the observation period.")
        have = set(db.scalars(select(monitor.PaymentFile.kind).where(monitor.PaymentFile.org_key == org).distinct()))
        add("files", "Claim (837) and payment (835) files loaded", {"835", "837"} <= have, "Have: " + (", ".join(sorted(have)) or "none"))
        ev = _claims_eval()
        add("eval", "Corrected-claims agent passes its test set", ev >= 0.95, f"{ev:.0%} on 50 made-up claims (needs 95%)")
        add("decisions", f"The clinic's billers have decided {MIN_DECISIONS} proposals", res["decided"] >= MIN_DECISIONS, f"{res['decided']} so far")
        add("agreement", f"They approved {MIN_AGREEMENT:.0%} without a change", res["agreement"] is not None and res["agreement"] >= MIN_AGREEMENT,
            "No decisions yet" if res["agreement"] is None else f"{res['unchanged']} of {res['decided']} ({res['agreement']:.0%})")
    if to == "live":
        add("answers", f"Payers have answered {MIN_ANSWERS} sent fixes", res["answered"] >= MIN_ANSWERS, f"{res['answered']} so far")
        add("paid", f"At least {MIN_PAID:.0%} of them were paid", res["paid_rate"] is not None and res["paid_rate"] >= MIN_PAID,
            "No answers yet" if res["paid_rate"] is None else f"{res['paid']} of {res['answered']} ({res['paid_rate']:.0%})")
        add("stale", "Nothing left ready but unsent", res["ready_stale"] == 0, f"{res['ready_stale']} older than {STALE_READY_DAYS} days")
    log = al.verify_audit(db, org)
    add("audit", "Audit log intact", log["ok"], f"{log['rows']} entries" if log["ok"] else f"Broken at entry {log.get('brokenAt')}")
    return out


def view(db: Session, org: str) -> dict:
    r, test = row(db, org), al.is_sandbox(org)
    stage = r.stage if r else "shadow"
    res = results(db, org)
    nxt = None if test or stage == "live" else STAGES[STAGES.index(stage) + 1]
    return {"stage": stage, "test_mode": test, "paused": bool(r and r.paused), "paused_by_althais": bool(r and r.paused_by_althais),
            "pause_reason": r.pause_reason if r else "", "cap": CAP[stage], "today": handed_off_today(db, org), "results": res,
            "next": nxt, "checks": checks(db, org, nxt, res) if nxt else [], "updated_by": r.updated_by if r else ""}


def set_stage(db: Session, org: str, stage: str, who: str) -> AgentRollout:
    if stage not in STAGES:
        raise RolloutError("The stage is shadow, pilot or live.")
    if al.is_sandbox(org):
        raise RolloutError("This clinic is in test mode, so it has no rollout stage.")
    r = _ensure(db, org)
    was, now = STAGES.index(r.stage), STAGES.index(stage)
    if now == was:
        return r
    if now > was + 1:
        raise RolloutError("One stage at a time: shadow, then pilot, then live.")
    if now > was:
        missing = [c["title"] for c in checks(db, org, stage) if not c["ok"]]
        if missing:
            raise RolloutError(f"Not ready for {stage}: " + "; ".join(missing) + ".")
    al.audit(db, org, who, "rollout_stage", detail=f"{r.stage} -> {stage}")
    r.stage, r.updated_by = stage, who[:255]
    db.commit()
    return r


def set_paused(db: Session, org: str, on: bool, who: str, reason: str = "", althais: bool = False) -> AgentRollout:
    r = _ensure(db, org)
    if not on and r.paused and r.paused_by_althais and not althais:
        raise RolloutError("Althais paused the agents here. Contact Althais to turn them back on.")
    r.paused = on
    r.paused_by_althais = on and (althais or r.paused_by_althais)
    r.pause_reason = re.sub(r"\s+", " ", reason or "").strip()[:300] if on else ""
    r.updated_by = who[:255]
    al.audit(db, org, who, "rollout_paused" if on else "rollout_resumed", detail="by Althais" if althais else "by the clinic")
    db.commit()
    return r


# ── a coding change needs a person who checked the note ─────────────────────────────────────────────────────────────

def coding_changes(edits: Optional[List[dict]]) -> List[str]:
    """Edits that change what the clinic says was done. Payment files can't show the visit note supports them."""
    out = []
    for e in edits or []:
        if e.get("op") == "add_modifier":
            out.append(f"modifier {e.get('mod')} on {e.get('code')}")
        elif e.get("op") == "add_line":
            out.append(f"a line for {e.get('code')}")
    return out


def require_attestation(org: str, edits: Optional[List[dict]], attested: bool) -> List[str]:
    """The changes a person signed for. Raises when a real clinic's coding change comes without that."""
    ch = coding_changes(edits)
    if ch and not attested and not al.is_sandbox(org):
        raise ValueError("Check the visit note first, then confirm it supports " + " and ".join(ch) + ".")
    return ch if attested else []


# ── the hand-off ────────────────────────────────────────────────────────────────────────────────────────────────────

def _load(db: Session, org: str, pid: int):
    import recovery
    al.scope(db, org)
    p = db.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.id == pid))
    if p is None:
        raise LookupError("No such proposal.")
    case = db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == p.case_id))
    if case is None:
        raise LookupError("The Recovery case is gone.")
    return p, case, al._unseal(p.sealed), al._task_of(db, p)


def _submission(db: Session, org: str, pid: int):
    return db.scalar(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org, al.AgentSubmission.proposal_id == pid,
                                                      al.AgentSubmission.environment == "clinic").order_by(al.AgentSubmission.id.desc()))


def _edits(doc: dict) -> List[dict]:
    return doc["edited_edits"] if doc.get("edited_edits") is not None else doc.get("edits", [])


def steps(kind: str, doc: dict, case) -> List[str]:
    """What the biller does in the clinic's own billing system. Works with any EHR, and says exactly what changes."""
    if kind in al.LETTER_KINDS:
        return ["Download the letter and attach the visit note.", f"Send it to {case.payer}'s appeals address, fax or portal."]
    out = [f"Open claim {case.claim_id} (visit {case.dos}) in your billing system."]
    for e in _edits(doc):
        if e.get("op") == "add_modifier":
            out.append(f"Add modifier {e['mod']} to {e['code']}.")
        elif e.get("op") == "add_line":
            out.append(f"Add a line: {e['code']}, {float(e.get('units') or 1):g} unit(s) at ${float(e.get('charge') or 0):,.2f}.")
        elif e.get("op") == "set_member_id":
            out.append(f"Change the member ID to {e['value']}.")
    out.append("Send it again as an original claim (frequency code 1)." if kind == "resend" else
               f"Send it as a corrected claim: frequency code 7, original reference number {case.payer_claim_id} (box 22 on a CMS-1500).")
    return out


def hand_off(db: Session, org: str, p, task, case, doc: dict, who: str) -> dict:
    """An approved fix at a real clinic: ready for the clinic to send, once. Nothing is marked sent here."""
    letter = p.kind in al.LETTER_KINDS
    s = _submission(db, org, p.id)
    if s is not None:
        return {"ok": s.status in ("ready", "sent"), "status": "already_" + s.status, "submission": s.id, "environment": "clinic", "message": s.message}
    why = paused(db, org)
    if why:
        return {"ok": False, "status": "paused", "message": why + " Your approval is kept."}
    r = row(db, org)
    stage = r.stage if r else "shadow"
    if stage == "shadow":
        return {"ok": True, "status": "shadow", "message": "Decision recorded. This clinic is in shadow mode, so nothing is sent: Althais is measuring how often you agree with the agents."}
    if handed_off_today(db, org) >= CAP[stage]:
        return {"ok": False, "status": "daily_limit", "message": f"Today's limit of {CAP[stage]} is reached. Your approval is kept: prepare it tomorrow."}
    if case.status != ("OPEN" if letter else "READY"):
        return {"ok": False, "status": "case_moved", "message": f"This claim is already marked {case.status.replace('_', ' ').lower()} in Recovery, so it wasn't prepared again."}
    if letter:
        body, key_edits = doc.get("letter") or "", [{"op": "letter", "sha": hashlib.sha256((doc.get("letter") or "").encode()).hexdigest()}]
    else:
        import recovery
        key_edits = _edits(doc)
        body = recovery._claim_for(case, recovery._open(case), {"edits": key_edits}, for_claimmd=False)      # it must build before anyone is told it's ready
    s = al.AgentSubmission(org_key=org, proposal_id=p.id, idempotency_key=al.idempotency_key(org, p.id, key_edits), environment="clinic", status="ready",
                           edi_sha=hashlib.sha256(body.encode()).hexdigest(), message="Ready. Send it from your own system, then mark it sent here.")
    db.add(s)
    try:
        db.flush()
    except IntegrityError:                             # someone else prepared it a moment ago
        db.rollback()
        return {"ok": True, "status": "already_ready", "environment": "clinic"}
    al.audit(db, org, who, "handoff_ready", task_id=task.id, proposal_id=p.id, inputs={"sha": s.edi_sha}, detail=f"submission {s.id}, path: the clinic sends it")
    db.commit()
    return {"ok": True, "status": "ready", "submission": s.id, "environment": "clinic", "message": s.message}


def _take(db: Session, s, new: str) -> bool:
    """Move a ready submission on, once, even if two people click together."""
    T = al.AgentSubmission.__table__
    return db.execute(T.update().where(T.c.id == s.id, T.c.status == "ready").values(status=new)).rowcount == 1


def confirm_sent(db: Session, org: str, pid: int, who: str, sent_on: str = "", claim_number: str = "") -> dict:
    """The clinic says it sent the fix. Allowed while paused: it records something that already happened."""
    import recovery
    p, case, _, task = _load(db, org, pid)
    s = _submission(db, org, pid)
    if s is None or s.status == "withdrawn":
        raise al.IllegalTransition("This fix isn't ready to send.")
    if s.status == "sent":
        return {"ok": True, "status": "already_sent", "submission": s.id}
    today = dt.date.today()
    try:
        day = dt.date.fromisoformat(sent_on) if sent_on else today
    except ValueError:
        raise ValueError("The date sent should look like 2026-12-23.")
    if day > today or day < s.created_at.date() - dt.timedelta(days=1):
        raise ValueError("The date sent can't be in the future, or before the fix was approved.")
    ref = re.sub(r"[^A-Za-z0-9._-]", "", claim_number or "")[:64]
    if not _take(db, s, "sent"):
        db.rollback()
        return {"ok": True, "status": "already_sent"}
    db.refresh(s)
    s.sent_at, s.reference, s.message = dt.datetime.combine(day, dt.time(12)), ref, "Sent by the clinic."
    db.add(al.AgentLedger(org_key=org, proposal_id=p.id, submission_id=s.id, claim_ref=case.claim_id, orig_payer_claim_id=case.payer_claim_id or "",
                          code=case.code or "", expected=p.dollars, status="waiting", sent_day=day.isoformat()))
    case.status, case.sent_via, case.sent_at, case.reference = "SENT", "clinic", s.sent_at, ref or case.reference
    case.basis_date = max(case.basis_date or "", day.isoformat())
    recovery._log(case, f"Sent by the clinic on {day} (prepared by the Althais agents)", who)
    al.move(db, task, "submitted", who, inputs={"submission": s.id})
    al.audit(db, org, who, "handoff_sent", task_id=task.id, proposal_id=p.id, inputs={"reference": ref}, detail=f"submission {s.id}, sent by the clinic {day}")
    al._notify(db, org, "sent", p)
    db.commit()
    return {"ok": True, "status": "sent", "submission": s.id, "message": "Marked sent. Althais is now watching for the payer's answer."}


def withdraw(db: Session, org: str, pid: int, who: str, reason: str) -> dict:
    """The clinic won't send this one. The case stays open in Recovery for a person; the agents don't propose it again."""
    reason = re.sub(r"\s+", " ", reason or "").strip()[:1000]
    if not reason:
        raise ValueError("Say why it won't be sent.")
    p, _, _, task = _load(db, org, pid)
    s = _submission(db, org, pid)
    if s is None or s.status != "ready" or not _take(db, s, "withdrawn"):
        db.rollback()
        raise al.IllegalTransition("Only a fix that is ready and not yet sent can be withdrawn.")
    db.refresh(s)
    s.message, p.status, p.reason = "Withdrawn by the clinic.", "withdrawn", reason
    al.move(db, task, "failed", who, "Withdrawn before sending.")
    al.audit(db, org, who, "handoff_withdrawn", task_id=task.id, proposal_id=p.id, inputs={"reason": reason}, detail=f"submission {s.id}")
    al._notify(db, org, "decided", p)
    db.commit()
    return {"ok": True, "status": "withdrawn"}


def claim_file(db: Session, org: str, pid: int, who: str) -> bytes:
    """The corrected 837, only for a fix that was approved and handed off."""
    import recovery
    p, case, doc, task = _load(db, org, pid)
    s = _submission(db, org, pid)
    if p.kind in al.LETTER_KINDS or s is None or s.status not in ("ready", "sent"):
        raise LookupError("No claim file is ready for this proposal.")
    edi = recovery._claim_for(case, recovery._open(case), {"edits": _edits(doc)}, for_claimmd=False)
    al.audit(db, org, who, "handoff_downloaded", task_id=task.id, proposal_id=p.id, detail=f"submission {s.id}")
    db.commit()
    return edi.encode()


def card(db: Session, org: str, pid: int) -> dict:
    """The extra a hand-off card shows: the steps, and the payer's deadline."""
    p, case, doc, _ = _load(db, org, pid)
    return {"steps": steps(p.kind, doc, case), "deadline": case.deadline or ""}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  HTTP: the clinic's side
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _db():
    from auth import get_db
    yield from get_db()


def _answer(fn):
    try:
        return fn()
    except LookupError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except al.IllegalTransition as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.get("/api/agent/rollout")
def api_rollout(request: Request, db=Depends(_db)):
    from auth import ROLE_LEVELS
    import agent_review as ar
    u, org, bad = ar._who(request, db)
    return bad or {**view(db, org), "admin": ROLE_LEVELS.get(u.role or "viewer", 0) >= ROLE_LEVELS["admin"]}


@router.post("/api/agent/rollout/{action}")
async def api_pause(action: str, request: Request, db=Depends(_db)):
    import agent_review as ar
    u, org, bad = ar._who(request, db, "admin")
    if bad:
        return bad
    if action not in ("pause", "resume"):
        return JSONResponse({"error": "pause or resume"}, status_code=404)
    b = await ar._body(request)
    return _answer(lambda: {"paused": set_paused(db, org, action == "pause", u.email, str(b.get("reason") or "")).paused})


@router.get("/api/agent/proposals/{pid}/claim.837")
def api_claim_file(pid: int, request: Request, db=Depends(_db)):
    import agent_review as ar
    u, org, bad = ar._who(request, db)
    if bad:
        return bad
    return _answer(lambda: Response(claim_file(db, org, pid, u.email), media_type="application/edi-x12", headers={
        "Content-Disposition": f"attachment; filename=corrected-claim-{pid}.837", "Cache-Control": "no-store"}))


@router.post("/api/agent/proposals/{pid}/sent")
async def api_sent(pid: int, request: Request, db=Depends(_db)):
    import agent_review as ar
    u, org, bad = ar._who(request, db)
    if bad:
        return bad
    b = await ar._body(request)
    if b.get("confirm") is not True:
        return JSONResponse({"error": "Confirm that you sent it."}, status_code=400)
    return _answer(lambda: confirm_sent(db, org, pid, u.email, str(b.get("sent_on") or ""), str(b.get("claim_number") or "")))


@router.post("/api/agent/proposals/{pid}/withdraw")
async def api_withdraw(pid: int, request: Request, db=Depends(_db)):
    import agent_review as ar
    u, org, bad = ar._who(request, db)
    if bad:
        return bad
    b = await ar._body(request)
    return _answer(lambda: withdraw(db, org, pid, u.email, str(b.get("reason") or "")))


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  HTTP: Althais's side (every clinic on one page)
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _clinics(db: Session) -> List[str]:
    from auth import User
    return sorted({(o or "").strip() for o in db.scalars(select(User.organization).distinct()) if (o or "").strip()})


@router.get("/api/admin/agents")
def api_admin_list(request: Request, db=Depends(_db)):
    from auth import current_admin
    if not current_admin(request):
        return JSONResponse({"error": "Althais admins only."}, status_code=401)
    out = []
    for org in _clinics(db):
        try:
            with al.tenant(org) as t:
                out.append({"org": org, **view(t, org)})
        except Exception as e:                         # noqa: BLE001  one clinic's problem doesn't hide the others
            out.append({"org": org, "error": type(e).__name__})
    return {"clinics": out}


@router.post("/api/admin/agents")
async def api_admin_set(request: Request, db=Depends(_db)):
    from auth import current_admin, log_admin_action
    import agent_review as ar
    if not current_admin(request):
        return JSONResponse({"error": "Althais admins only."}, status_code=401)
    b = await ar._body(request)
    org, action = str(b.get("org") or ""), str(b.get("action") or "")
    if org not in _clinics(db):
        return JSONResponse({"error": "No such clinic."}, status_code=404)

    def go():
        with al.tenant(org) as t:
            if action == "stage":
                set_stage(t, org, str(b.get("stage") or ""), "althais-admin")
            elif action in ("pause", "resume"):
                set_paused(t, org, action == "pause", "althais-admin", str(b.get("reason") or ""), althais=True)
            else:
                raise ValueError("stage, pause or resume")
            return {"org": org, **view(t, org)}
    out = _answer(go)
    if isinstance(out, dict):
        log_admin_action(db, "agent_rollout", org, f"{action} {b.get('stage') or ''}".strip())
    return out


ADMIN_PAGE = """<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Agent rollout</title><style>/*STYLE*/
.c{border:1px solid var(--line);border-radius:4px;background:var(--card);padding:14px 16px;margin:12px 0}.h{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.h b{font-size:16px}.pill{padding:1px 9px;border-radius:9px;background:var(--accent-soft);font-size:12px}.pill.bad{background:#fdecea;color:var(--bad)}
.n{color:var(--ink2);font-size:14px;margin:8px 0}.need{color:var(--bad);font-size:14px;margin:6px 0}ul{list-style:none;padding:0;margin:8px 0;font-size:14px}li{padding:2px 0}
.ok{color:var(--good)}.no{color:var(--muted)}.bar{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}button.ghost{background:var(--card);color:var(--ink);border-color:var(--line)}
</style></head><body><main><h1>Agent rollout</h1><p class=sub>How far the agents may go at each clinic. Every clinic starts in shadow and moves up one stage at a time, once every check passes.</p>
<p id=msg></p><div id=out>Loading…</div><p class=more><a href=/admin>Back to admin</a></p></main><script>
const $=i=>document.getElementById(i),e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));let C=[];
async function j(o){const r=await fetch('/api/admin/agents',Object.assign({credentials:'same-origin'},o||{}));const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||r.status);return d}
async function go(i,action,stage){const c=C[i];let reason='';if(action==='pause'){reason=prompt('Why pause the agents at '+c.org+'? The clinic sees this.');if(reason===null)return}
else if(!confirm((action==='resume'?'Turn the agents back on at ':'Move to '+stage+': ')+c.org+'?'))return;
try{await j({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({org:c.org,action,stage,reason})});$('msg').textContent='';load()}catch(x){$('msg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}
const pc=v=>v==null?'–':Math.round(v*100)+'%';
function card(c,i){if(c.error)return `<div class=c><b>${e(c.org)}</b> <span class='pill bad'>couldn't be read: ${e(c.error)}</span></div>`;const r=c.results,need=[];
if(r.ready_stale)need.push(r.ready_stale+' ready but not sent for 3+ days');if(r.no_answer)need.push(r.no_answer+' with no payer answer after 45 days');if(r.unknown)need.push(r.unknown+' with an unknown send');if(r.failed_7d)need.push(r.failed_7d+' failed task(s) this week');
const down={pilot:'shadow',live:'pilot'}[c.stage],ready=c.next&&c.checks.every(k=>k.ok);
return `<div class=c><div class=h><b>${e(c.org)}</b><span class=pill>${c.test_mode?'test mode':e(c.stage)}</span>${c.paused?`<span class='pill bad'>paused${c.paused_by_althais?' by Althais':' by the clinic'}</span>`:''}</div>
<div class=n>${r.open} to review · ${r.decided} decided (${pc(r.agreement)} unchanged) · ${r.ready} ready to send · ${r.waiting} waiting on the payer · ${r.paid} of ${r.answered} paid, $${r.paid_dollars.toLocaleString()}${c.test_mode||!c.cap?'':` · ${c.today} of ${c.cap} today`}</div>
${need.length?`<div class=need>Needs a person: ${need.map(e).join('; ')}</div>`:''}
${c.next?`<ul>${c.checks.map(k=>`<li class=${k.ok?'ok':'no'}>${k.ok?'✓':'○'} ${e(k.title)} <span class=no>· ${e(k.detail)}</span></li>`).join('')}</ul>`:''}
<div class=bar>${c.next?`<button ${ready?'':'disabled'} onclick="go(${i},'stage','${c.next}')">Move to ${c.next}</button>`:''}${down&&!c.test_mode?`<button class=ghost onclick="go(${i},'stage','${down}')">Back to ${down}</button>`:''}
<button class=ghost onclick="go(${i},'${c.paused?'resume':'pause'}')">${c.paused?'Turn back on':'Pause'}</button></div></div>`}
async function load(){try{C=(await j()).clinics;$('out').innerHTML=C.length?C.map(card).join(''):'<p class=sub>No clinics yet.</p>'}catch(x){$('out').innerHTML='<p class=err>'+e(x.message)+'</p>'}}load();
</script></body></html>"""


@router.get("/admin/agents", response_class=HTMLResponse)
def admin_page(request: Request):
    from auth import current_admin
    import lost_money as lm
    if not current_admin(request):
        return RedirectResponse("/admin", status_code=303)
    return HTMLResponse(ADMIN_PAGE.replace("/*STYLE*/", lm.STYLE), headers={"Cache-Control": "no-store"})
