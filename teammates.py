"""The clinic's AI teammates: one roster, one "Needs a yes" list, one morning brief, over the work the agents already do.

A teammate is a name over agents that exist elsewhere, not a new engine:

    Denials     agent_loop.py: corrected claims, resends and appeal letters for denials (Agent review), and the
                operational engine's corrected-claim agent
    Pre-send    opsintel's claim_precheck agent: learns a recurring denial and checks new claims for it (precheck.py)
    Follow-up   opsintel's claim_follow_up agent: claims no payer has answered
    Coding      opsintel's documented_services_check and provider_coding_feedback agents

Status is read from their rows: "Needs a yes" when something waits for a person, "Working" when work is in flight,
otherwise "Idle". Nothing here acts; approving still happens where the work lives (Agent review, the ops Discovery card).

The morning brief is counts and dollars only: no patient, claim number or member ID. It goes to people in the clinic who
an admin picked (only users of that clinic can be picked), once a day, and the same text is posted to the Discovery chat.

    GET  /api/team                the roster with statuses and counts
    GET  /api/team/needs-yes      everything waiting for a person, newest first, each with where to decide it
    GET  /api/team/brief          today's brief (preview)
    PUT  /api/team/brief          admin: {"to": [emails of this clinic's users]} (empty list: off)
    POST /api/team/brief/send     admin: send today's brief now (once per day; again only with {"force": true})
    POST /api/team/demo           admin, test-mode clinics only: reset and load the teammates demo
"""
from __future__ import annotations

import datetime as dt
import html
import os
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import agent_loop as al

router = APIRouter()

TEAM = [
    {"key": "denials", "name": "Denials", "role": "Turns denials into corrected claims and appeal letters, waits for a biller's yes, "
                                                  "and checks the payer's next payment.",
     "templates": ["corrected_claim_agent"], "where": "/agent-review"},
    {"key": "presend", "name": "Pre-send", "role": "Learns which denials keep coming back and checks new claims for them before they go out.",
     "templates": ["claim_precheck"], "where": "/precheck"},
    {"key": "followup", "name": "Follow-up", "role": "Finds claims no payer has answered and lists them for chasing, oldest first.",
     "templates": ["claim_follow_up"], "where": "/ops#discovery"},
    {"key": "coding", "name": "Coding", "role": "Finds services the note documents that the claim leaves off, and coding habits behind denials.",
     "templates": ["documented_services_check", "provider_coding_feedback"], "where": "/ops#discovery"},
]
LETTERS = al.LETTER_KINDS


def _ops(db: Session, org: str):
    from opsintel import models as m
    findings = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(("open", "accepted")))).all()
    agents = {a.id: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)).all()
    cases = db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org)).all()
    return m, findings, agents, acts, cases


def _paid(m, acts) -> Dict[str, float]:
    """Paid outcomes of these agents' own changes. Claims handed to the review queue are counted once, under Denials
    (its ledger), not again under the agent that prepared them."""
    real = sim = 0.0
    for a in acts:
        res = m.unseal(a.result, {}) if a.result else {}
        if res.get("channel") == "review_queue":
            continue
        o = res.get("outcome") or {}
        if str(o.get("basis", "")).startswith("paid"):
            sim += float(o.get("paid") or 0) if o.get("simulated") else 0.0
            real += 0.0 if o.get("simulated") else float(o.get("paid") or 0)
    return {"verified": round(real, 2), "simulated": round(sim, 2)}


def roster(db: Session, org: str) -> List[dict]:
    al.scope(db, org)
    m, findings, agents, acts, cases = _ops(db, org)
    props = db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org)).all()
    ledger = db.scalars(select(al.AgentLedger).where(al.AgentLedger.org_key == org)).all()
    queued = db.scalar(select(func.count()).select_from(al.AgentTask).where(al.AgentTask.org_key == org,
                                                                             al.AgentTask.status.in_(("queued", "running")))) or 0
    test = al.is_sandbox(org)
    out = []
    for t in TEAM:
        mine = [a for a in agents.values() if a.template_key in t["templates"]]
        ids = {a.id for a in mine}
        my_acts = [a for a in acts if a.agent_id in ids]
        my_find = [f for f in findings if f.agent_template in t["templates"]]
        waiting = [a for a in my_acts if a.status == "awaiting_approval"]
        active = [c for c in cases if c.agent_id in ids and c.stage in ("developing", "training", "validating", "deploying", "active", "monitoring")]
        row = {"key": t["key"], "name": t["name"], "role": t["role"], "where": t["where"], "found": len(my_find),
               "found_dollars": round(sum(f.impact_dollars for f in my_find), 2), "needs_yes": len(waiting),
               "needs_yes_dollars": round(sum(a.dollars for a in waiting), 2), "working": len(active),
               "paused": any(a.status in ("paused", "suspended") for a in mine), **{"paid": _paid(m, my_acts)}}
        if t["key"] == "denials":
            open_p = [p for p in props if p.status == "open"]
            row["needs_yes"] += len(open_p)
            row["needs_yes_dollars"] = round(row["needs_yes_dollars"] + sum(p.dollars for p in open_p), 2)
            row["working"] += queued + sum(1 for e in ledger if e.status == "waiting")
            done = [e for e in ledger if e.status in ("paid", "partial")]
            got = round(sum(e.paid for e in done), 2)
            row["paid"] = {"verified": 0.0 if test else got, "simulated": got if test else 0.0}
            row["sent_waiting"] = sum(1 for e in ledger if e.status == "waiting")
        if t["key"] == "presend":
            import precheck
            row["learned_checks"] = len(precheck.learned_rules(db, org))
        if t["key"] == "followup":
            row["claims_unanswered"] = sum(f.frequency for f in my_find if f.rule == "claims_without_response")
        row["status"] = "Paused" if row["paused"] else "Needs a yes" if row["needs_yes"] else "Working" if row["working"] else "Idle"
        out.append(row)
    return out


def needs_yes(db: Session, org: str) -> List[dict]:
    """Everything waiting for a person, each with where it's decided. No patient data: payer, kind, dollars, ids."""
    al.scope(db, org)
    from opsintel import registry
    m, findings, agents, acts, cases = _ops(db, org)
    labels = {k: a.label for k, a in registry.all_actions().items()}
    team_of = {tk: t["name"] for t in TEAM for tk in t["templates"]}
    items = []
    for p in db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.status == "open")):
        what = {"corrected": "Corrected claim", "resend": "Resend", "appeal": "Appeal letter", "reconsideration": "Reconsideration letter"}.get(p.kind, p.kind)
        items.append({"kind": "proposal", "id": p.id, "teammate": "Denials", "title": f"{what} for {p.payer.title() or 'a payer'}",
                      "dollars": p.dollars, "blocked": bool(p.blocked), "at": p.created_at.isoformat() + "Z" if p.created_at else None,
                      "where": "/agent-review", "how": "Approve, edit or reject in Agent review"})
    for a in acts:
        if a.status != "awaiting_approval":
            continue
        ag = agents.get(a.agent_id)
        items.append({"kind": "ops_action", "id": a.id, "teammate": team_of.get(ag.template_key if ag else "", "Agents"),
                      "title": labels.get(a.action_key, a.action_key), "dollars": a.dollars, "blocked": False,
                      "at": a.created_at.isoformat() + "Z" if a.created_at else None, "where": "/ops#discovery",
                      "how": "Approve or decline on the Discovery card"})
    for r in db.scalars(select(al.PlaybookRule).where(al.PlaybookRule.org_key == org, al.PlaybookRule.status == "suggested")):
        v = al.rule_view(r)
        items.append({"kind": "playbook", "id": r.id, "teammate": "Denials", "title": "Learned rule: " + v["text"], "dollars": 0.0, "blocked": False,
                      "at": r.created_at.isoformat() + "Z" if r.created_at else None, "where": "/agent-review#playbooks",
                      "how": "An admin turns it on or dismisses it"})
    items.sort(key=lambda x: x["at"] or "", reverse=True)
    return items


# ── the morning brief ─────────────────────────────────────────────────────────────────────────────────────────

def _money(v: float) -> str:
    return f"${v:,.0f}"


def brief(db: Session, org: str, now: Optional[dt.datetime] = None) -> dict:
    """Counts and dollars since yesterday morning, plus what waits for a yes. No patient or claim identifiers."""
    now = now or dt.datetime.utcnow()
    since = now - dt.timedelta(days=1)
    al.scope(db, org)
    m, findings, agents, acts, cases = _ops(db, org)
    team = roster(db, org)
    waiting = needs_yes(db, org)
    new_found = [f for f in findings if f.created_at and f.created_at >= since]
    led = db.scalars(select(al.AgentLedger).where(al.AgentLedger.org_key == org, al.AgentLedger.reconciled_at.is_not(None),
                                                  al.AgentLedger.reconciled_at >= since)).all()
    paid = round(sum(e.paid for e in led if e.status in ("paid", "partial")), 2)
    test = al.is_sandbox(org)
    lines = []
    if waiting:
        lines.append(f"{len(waiting)} thing{'s' if len(waiting) != 1 else ''} need{'s' if len(waiting) == 1 else ''} your yes "
                     f"({_money(sum(x['dollars'] for x in waiting))} at stake).")
    if new_found:
        lines.append(f"Found {len(new_found)} new problem{'s' if len(new_found) != 1 else ''} worth an estimated "
                     f"{_money(sum(f.impact_dollars for f in new_found))}.")
    if led:
        lines.append(f"Payers answered {len(led)} fix{'es' if len(led) != 1 else ''}: {_money(paid)} paid"
                     + (" (test mode: simulated answers, not real money)." if test else "."))
    for t in team:
        bits = []
        if t["needs_yes"]:
            bits.append(f"{t['needs_yes']} waiting for a yes")
        if t.get("sent_waiting"):
            bits.append(f"{t['sent_waiting']} sent, waiting for the payer")
        if t.get("learned_checks"):
            bits.append(f"{t['learned_checks']} learned check{'s' if t['learned_checks'] != 1 else ''} on new claims")
        if t.get("claims_unanswered"):
            bits.append(f"{t['claims_unanswered']} claims with no payer answer")
        if bits:
            lines.append(f"{t['name']}: " + ", ".join(bits) + ".")
    if not lines:
        lines.append("Nothing new since yesterday, and nothing waiting for you.")
    day = now.date().isoformat()
    return {"day": day, "subject": f"Althais morning brief: {len(waiting)} waiting for a yes" if waiting else "Althais morning brief",
            "lines": lines, "needs_yes": len(waiting), "test_mode": test, "team": [{"name": t["name"], "status": t["status"]} for t in team]}


def _base_url() -> str:
    return (os.environ.get("APP_BASE_URL") or os.environ.get("PUBLIC_BASE_URL") or "https://app.althais.com").rstrip("/")


def brief_html(b: dict) -> str:
    items = "".join(f"<li style='margin:6px 0'>{html.escape(x)}</li>" for x in b["lines"])
    team = " · ".join(f"{html.escape(t['name'])}: {html.escape(t['status'])}" for t in b["team"])
    return (f"<div style='font-family:Inter,Arial,sans-serif;max-width:560px;color:#1d2433'>"
            f"<h2 style='font-weight:600;font-size:18px'>Good morning. Here's what your Althais teammates did.</h2><ul>{items}</ul>"
            f"<p style='color:#5b6478;font-size:13px'>{team}</p>"
            f"<p><a href='{_base_url()}/ops' style='color:#2f5bea'>Open Althais</a> to approve, edit or reject. Nothing is sent to a payer "
            f"without a person's yes.</p><p style='color:#8a93a6;font-size:12px'>Counts and dollars only: this email never carries patient details.</p></div>")


def _settings(db: Session, org: str) -> dict:
    _, prof = al.current_profile(db, org)
    return prof.get("morningBrief") or {}


def clinic_emails(db: Session, org: str) -> set:
    import auth
    import billing_activation as ba
    out = set()
    for u in db.scalars(select(auth.User).where(auth.User.active == 1)):
        try:
            if ba.org_of(u) == org:
                out.add((u.email or "").strip().lower())
        except Exception:
            continue
    return out


def set_recipients(db: Session, org: str, emails: List[str], who: str) -> dict:
    al.scope(db, org)
    want = sorted({(e or "").strip().lower() for e in emails if (e or "").strip()})
    allowed = clinic_emails(db, org)
    bad = [e for e in want if e not in allowed]
    if bad:
        raise ValueError("Only people with an Althais login at this clinic can get the brief: " + ", ".join(bad[:5]))
    _, prof = al.current_profile(db, org)
    prof = dict(prof)
    prof["morningBrief"] = {**(prof.get("morningBrief") or {}), "to": want}
    al.save_profile(db, org, prof, who, "morning brief recipients")
    db.commit()
    return prof["morningBrief"]


def send_brief(db: Session, org: str, now: Optional[dt.datetime] = None, force: bool = False) -> dict:
    """Post today's brief to the Discovery chat and email it to the recipients. Once per day unless forced."""
    import auth
    from opsintel import chat
    from opsintel import models as m
    al.scope(db, org)
    b = brief(db, org, now)
    to = _settings(db, org).get("to") or []
    key = f"brief:{b['day']}"
    have = db.scalar(select(m.OpsChatMessage.id).where(m.OpsChatMessage.org_key == org, m.OpsChatMessage.dedupe == key))
    if have and not force:
        return {"sent": 0, "already": True, "brief": b}
    if not have:
        chat._post(db, org, chat.DISCOVERY, "agent", "brief", "**Morning brief**\n\n" + "\n".join(f"- {x}" for x in b["lines"]), dedupe=key)
    allowed = clinic_emails(db, org)
    sent = 0
    for e in to:
        if e in allowed and auth.send_email(e, b["subject"], brief_html(b)):
            sent += 1
    al.audit(db, org, "system", "morning_brief", detail=f"{b['day']}: {sent} email(s), {b['needs_yes']} waiting")
    db.commit()
    return {"sent": sent, "already": False, "brief": b}


def send_all(now: Optional[dt.datetime] = None) -> int:
    """Daily: every clinic that picked recipients gets its brief once."""
    from opsintel import models as m
    now = now or dt.datetime.utcnow()
    from auth import SessionLocal
    with SessionLocal() as db:
        orgs = sorted(set(db.scalars(select(m.OpsConnector.org_key))) | set(db.scalars(select(al.AgentProposal.org_key))))
    n = 0
    for org in orgs:
        try:
            with al.tenant(org) as db:
                al.scope(db, org)
                if _settings(db, org).get("to"):
                    n += send_brief(db, org, now)["sent"]
        except Exception as e:                                    # noqa: BLE001  one clinic's problem doesn't stop the rest
            print(f"[brief] {type(e).__name__} for one clinic", flush=True)
    return n


# ── cards for the browser extension: what the teammates know about the claim on screen ─────────────────────

def claim_cards(db: Session, org: str, claim_id: str, codes: List[str], line_mods: List[dict], payer: str = "", base: str = "") -> List[dict]:
    """For the claim open in the EHR: a corrected claim waiting for a yes or for the payer (Denials), a learned check that
    applies (Pre-send), no payer answer yet (Follow-up). Codes, payer and dollars only; nothing about the patient."""
    import lost_money as lm
    import precheck
    import recovery
    from opsintel import models as m
    al.scope(db, org)
    base = (base or _base_url()).rstrip("/")
    cards: List[dict] = []
    cid = (claim_id or "").strip()
    if cid:
        RC = recovery.RecoveryCase
        cases = {c.id: c for c in db.scalars(select(RC).where(RC.org_key == org, RC.claim_id == cid))}
        if cases:
            props = db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.case_id.in_(list(cases)))
                               .order_by(al.AgentProposal.id.desc())).all()
            sent = {e.proposal_id: e for e in db.scalars(select(al.AgentLedger).where(al.AgentLedger.org_key == org,
                                                                                    al.AgentLedger.proposal_id.in_([p.id for p in props] or [0])))}
            for p in props[:3]:
                v = al.proposal_view(p)
                change = "; ".join(_edit_text(e) for e in (v.get("editedEdits") or v.get("edits") or []))[:200]
                what = {"corrected": "A corrected claim", "resend": "A resend", "appeal": "An appeal letter", "reconsideration": "A reconsideration letter"}.get(p.kind, "A fix")
                e = sent.get(p.id)
                if p.status == "open":
                    cards.append({"teammate": "Denials", "tone": "warn", "title": f"{what} is waiting for your yes",
                                  "text": (change + ". " if change else "") + f"Expected about ${p.dollars:,.0f} if the payer pays.",
                                  "link": base + "/agent-review", "action": "Review in Althais"})
                elif e is not None and e.status == "waiting":
                    cards.append({"teammate": "Denials", "tone": "info", "title": f"{what} was sent {e.sent_day}",
                                  "text": "Waiting for the payer's answer; Althais matches it to the next payment file.", "link": base + "/agent-review", "action": "See it"})
                elif e is not None and e.status in ("paid", "partial"):
                    cards.append({"teammate": "Denials", "tone": "ok", "title": f"Paid ${e.paid:,.2f} after the fix",
                                  "text": f"The payer answered on {e.remit_date}.", "link": base + "/agent-review", "action": "See it"})
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.rule == "claims_without_response",
                                                 m.OpsFinding.state.in_(("open", "accepted"))))
        if f is not None:
            hit = next((d for d in (m.unseal(f.body).get("details") or []) if d.get("claim") == cid), None)
            if hit:
                cards.append({"teammate": "Follow-up", "tone": "warn", "title": f"No answer from the payer in {hit.get('days')} days",
                              "text": "Check the claim's status with the payer, and resend it if they don't have it, before the filing limit.",
                              "link": base + "/ops#discovery", "action": "See the worklist"})
    rules = precheck.learned_rules(db, org)
    if rules and codes:
        mods: Dict[str, List[str]] = {}
        for x in line_mods or []:
            mods.setdefault(str(x.get("code") or "").upper(), []).append(str(x.get("mod") or "").upper())
        c = lm.Claim(claim_id=cid or "screen", payer=payer, lines=[lm.Line(code=k, mods=mods.get(k, [])) for k in codes])
        flags: List[dict] = []
        precheck._apply_learned(rules, c, flags)
        for fl in flags:
            cards.append({"teammate": "Pre-send", "tone": "error" if fl["severity"] == "error" else "warn", "title": "Learned from your denials",
                          "text": fl["message"], "fix": fl.get("fix", ""), "link": base + "/precheck", "action": "Pre-send checks"})
    return cards


def _edit_text(e: dict) -> str:
    op = e.get("op")
    if op == "add_modifier":
        return f"add modifier {e.get('mod')} to {e.get('code')}"
    if op == "remove_modifier":
        return f"remove modifier {e.get('mod')} from {e.get('code')}"
    if op == "add_line":
        return f"add {e.get('code')}"
    return str(op or "change").replace("_", " ")


# ── the teammates demo (test-mode clinics only) ──────────────────────────────────────────────────────────────

def demo_files() -> list:
    """agent_loop's demo claims, plus made-up claims that give each teammate something real to do: three more 99214s
    denied as bundled (a recurring pattern the Pre-send teammate learns), 99214s paid normally (so there's a typical
    rate), and two claims no payer has answered (Follow-up)."""
    import lost_money as lm
    t = dt.date.today()
    d = lambda n: (t - dt.timedelta(days=n)).isoformat()   # noqa: E731
    bundled = [f"DEMO20{i}" for i in range(1, 4)]
    claims = [{"id": c, "payer": "AETNA", "ind": "CI", "dos": d(30 + i), "lines": [("99214", [], 210.0, 1), ("12002", [], 160.0, 1)]}
              for i, c in enumerate(bundled)]
    claims += [{"id": f"DEMO21{i}", "payer": "AETNA", "ind": "CI", "dos": d(31 + i), "lines": [("99214", ["25"], 210.0, 1), ("10060", [], 180.0, 1)]}
               for i in range(1, 4)]
    claims += [{"id": f"DEMO30{i}", "payer": "CIGNA", "ind": "CI", "dos": d(45 + i), "lines": [("99213", [], 145.0, 1)]} for i in range(1, 3)]
    paid = [{"id": c, "charge": 370.0, "paid": 160.0, "dos": d(30 + i),
             "lines": [("99214", [], 210.0, 0.0, 131.0, [("CO", "97", 210.0)], 1), ("12002", [], 160.0, 160.0, 160.0, [], 1)]} for i, c in enumerate(bundled)]
    paid += [{"id": f"DEMO21{i}", "charge": 390.0, "paid": 301.0, "dos": d(31 + i),
              "lines": [("99214", ["25"], 210.0, 131.0, 131.0, [("CO", "45", 79.0)], 1), ("10060", [], 180.0, 170.0, 170.0, [("CO", "45", 10.0)], 1)]}
             for i in range(1, 4)]
    return al.demo_files() + [("demo-teammates.837", lm.build_837(claims).encode()),
                              ("demo-teammates.835", lm.build_835("AETNA", d(12), paid, "CI").encode())]


def reset_demo(db: Session, org: str, who: str) -> dict:
    """Test-mode clinics only: clear the agents' and the ops engine's work, load the demo files, connect them, let the
    engine run in supervised mode, and say what each teammate now has. Labelled TEST MODE everywhere it shows."""
    from opsintel import autonomy, engine, jobs
    from opsintel import models as m
    from opsintel.adapters import healthcare_althais as src
    if not al.is_sandbox(org):
        raise PermissionError("Only a clinic in test mode can load the teammates demo.")
    al.scope(db, org)
    for model in (m.OpsAction, m.OpsCase, m.OpsAgent, m.OpsLifecycleEvent, m.OpsChatMessage, m.OpsChatRead, m.OpsJob, m.OpsModel,
                  m.OpsFinding, m.OpsEvent, m.OpsRelation, m.OpsEntity, m.OpsSyncRun, m.OpsConnector):
        db.execute(model.__table__.delete().where(model.org_key == org))
    db.commit()
    al.reset_demo(db, org, who)                               # agent_loop's own reset: its rows, Recovery cases, kept files
    al.scope(db, org)
    al.on_upload(db, org, who, demo_files()[len(al.demo_files()):])
    al.scope(db, org)
    autonomy.set_policy(db, org, who, mode="supervised")      # a person (the admin who pressed the button) sets it
    src.connect(db, org, who)
    engine.tick(db, org)
    al.audit(db, org, who, "teammates_demo", detail="test-mode clinic loaded with the teammates demo")
    db.commit()
    jobs.run_until_idle(200)
    al.scope(db, org)
    return {"team": roster(db, org), "needs_yes": len(needs_yes(db, org))}


# ── HTTP ──────────────────────────────────────────────────────────────────────────────────────────────────────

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


@router.get("/api/team")
def api_team(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {"team": roster(db, org), "testMode": al.is_sandbox(org)}


@router.post("/api/team/demo")
def api_demo(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        return reset_demo(db, org, u.email)
    except PermissionError as e:
        return JSONResponse({"error": str(e)}, status_code=403)


@router.get("/api/team/needs-yes")
def api_needs_yes(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    items = needs_yes(db, org)
    return {"items": items, "count": len(items), "dollars": round(sum(x["dollars"] for x in items), 2)}


@router.get("/api/team/brief")
def api_brief(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {"brief": brief(db, org), "to": _settings(db, org).get("to") or []}


@router.put("/api/team/brief")
async def api_brief_set(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        body = await request.json()
        to = body.get("to") if isinstance(body, dict) else None
        if not isinstance(to, list):
            raise ValueError('Send {"to": ["name@clinic.com", ...]}.')
        return {"morningBrief": set_recipients(db, org, [str(x) for x in to][:20], u.email)}
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/api/team/brief/send")
async def api_brief_send(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        body = await request.json()
    except Exception:
        body = {}
    r = send_brief(db, org, force=bool((body or {}).get("force")))
    return {"sent": r["sent"], "already": r["already"], "brief": r["brief"]}
