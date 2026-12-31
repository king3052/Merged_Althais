"""Chat: one conversation per agent, grounded in the discovery engine and the agent registry.

Who is in the list
    discovery        the discovery engine itself: every problem it found, in every connected industry of the org
    <template key>   each agent the registry offers for the org's industries; an agent is "proposed" while an open finding
                     recommends it. (Agents are never "active" yet: running one needs the approval flow, docs/OPS_PLATFORM.md.)

What agents say without being asked (sync_proactive, idempotent, timestamped when the thing happened)
    finding          an agent was recommended for a problem: what it is, how sure, what it's worth, what it would do,
                     and that it needs a person's decision before anything happens
    handoff          discovery found a problem and names the agent it handed it to
    exception        a sync failed or only partly loaded
    decision         someone accepted or dismissed one of the agent's problems
An agent never says it has done anything, because nothing runs yet: asked what it has done, it says so.

How answers are made
    With the agents' model on (agent_model.enabled: Vertex under the BAA, AGENT_MODEL=on or the org listed): any question.
    The model gets a summary of what Althais knows about the org (policy, systems, agents, findings with their arithmetic,
    actions and outcomes; no record ids, no dates, no evidence rows, no notes), scrubbed by deid and checked again by
    agent_model.check_payload, plus the recent conversation. It must use only those facts about the org and say when
    an answer is general knowledge. Every answer records the model and prompt version.
    Without it (or if the call fails or is refused): each question is matched to what it asks (problems, evidence,
    money, actions, what's needed, who the agent is) and answered from the stored records directly, never a guess.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import agent_loop as al
from opsintel import discovery, registry
from opsintel import graph as gr
from opsintel import models as m

DISCOVERY = "discovery"
LIVE = ("open", "accepted")
MAX_QUESTION = 2000
LIST_LIMIT = 8
CONV = re.compile(r"([a-z0-9_]{1,50})~([a-z0-9]{6,12})")         # "discovery~k3x9f2ab": one person's own conversation with that agent


def agent_of(thread: str) -> str:
    """The agent a conversation is with. Each agent has one main thread (its key), and people can start more."""
    return thread.split("~", 1)[0]


def _known(agents: dict, thread: str) -> bool:
    return thread in agents or bool(CONV.fullmatch(thread)) and agent_of(thread) in agents


SUGGESTIONS = ["What problems have you discovered?", "What evidence supports this finding?", "How much money could this save?",
               "What actions have you taken?", "What do you need from me?"]


def _money(v: float) -> str:
    return f"${v:,.0f}" if v >= 100 or v == int(v) else f"${v:,.2f}"


def _title(s: str) -> str:
    return s.replace("_", " ").strip().capitalize()


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    return (t.isoformat() + "Z") if t else None


# ── who is in the list ─────────────────────────────────────────────────────────────────────────────────────

def roster(db: Session, org: str) -> Dict[str, dict]:
    inds = discovery.industries(db, org)
    live = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(LIVE))).all()
    by: Dict[str, List[m.OpsFinding]] = {}
    for f in live:
        by.setdefault(f.agent_template, []).append(f)
    out = {DISCOVERY: {"key": DISCOVERY, "name": "Althais", "industry": "", "state": "engine",
                       "purpose": "The organization's intelligence layer: reads every connected system, finds where time and money are lost, "
                                  "engineers models and agents to fix it, and measures what changed.",
                       "findings": len(live), "dollars": round(sum(f.impact_dollars for f in live), 2)}}
    developed = {a.template_key: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    for key, t in registry.all_templates().items():
        rec = by.get(key, [])
        if t.industry not in inds and not rec and key not in developed:
            continue
        ag = developed.get(key)
        out[key] = {"key": key, "name": t.name, "industry": t.industry, "industry_label": t.industry.title(),
                    "state": ag.status if ag else ("proposed" if rec else "available"), "agent_id": ag.id if ag else 0,
                    "version": ag.version if ag else 0, "purpose": t.purpose,
                    "findings": len(rec), "dollars": round(sum(f.impact_dollars for f in rec), 2)}
    return out


def _scope(db: Session, org: str, thread: str, states=LIVE) -> List[m.OpsFinding]:
    q = select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(states))
    thread = agent_of(thread)
    if thread != DISCOVERY:
        q = q.where(m.OpsFinding.agent_template == thread)
    return list(db.scalars(q.order_by(m.OpsFinding.score.desc())))


# ── messages ───────────────────────────────────────────────────────────────────────────────────────────────

def _post(db: Session, org: str, thread: str, role: str, kind: str, text: str, *, user: str = "", finding_id: int = 0,
          refs: Optional[List[dict]] = None, dedupe: Optional[str] = None, at: Optional[dt.datetime] = None, extra: Optional[dict] = None) -> m.OpsChatMessage:
    row = m.OpsChatMessage(org_key=org, thread=thread, role=role, kind=kind, user_email=user, finding_id=finding_id, dedupe=dedupe,
                           body=m.seal({"text": text, "refs": refs or [], **(extra or {})}), created_at=at or m.now())
    db.add(row)
    db.flush()
    return row


def _impact_line(f: m.OpsFinding, b: dict) -> str:
    im = b.get("impact", {})
    if f.impact_dollars:
        how = "summed from the records" if f.impact_basis == "observed" else "an estimate"
        return f"Worth about **{_money(f.impact_dollars)}** {im.get('period', 'in the records analyzed')} ({how})."
    if im.get("hours"):
        return f"About **{im['hours']:.0f} staff hours** {im.get('period', '')}; no dollar figure."
    why = (im.get("assumptions") or [im.get("method", "")])[0]
    return "No dollar figure" + (f": {why[0].lower() + why[1:]}" if why else ".")


def _status_line(f: m.OpsFinding) -> str:
    n = f"{f.frequency} record{'s' if f.frequency != 1 else ''}"
    if f.status == "verified":
        return f"{n} show it; verified against the records."
    return f"{n} show it. This is a statistical pattern, not a confirmed cause."


MODE_LINE = {
    "observe": "Your organization is in Observe mode, so I'll investigate but won't change anything.",
    "supervised": "I'll develop and validate a fix by myself; any change to your systems waits for approval.",
    "autonomous": "I'll develop, validate and apply a fix within the permissions your admin set, and tell you each step here.",
}


def _finding_text(f: m.OpsFinding, b: dict, mode: str = "observe") -> str:
    return (f"I found a problem I can help with: **{f.title}** (#{f.id})\n\n{_status_line(f)} {_impact_line(f, b)}\n\n"
            f"What I'd do: {b.get('intervention', '')}\n\n{MODE_LINE.get(mode, MODE_LINE['observe'])}")


# lifecycle events (engine.py) that agents tell people about, and how
LIFE_MESSAGES = {
    "developing_plan": ("progress", "I've started developing a solution for #{fid}. {after}"),
    "model_promoted": ("progress", "Model training finished and the new model passed the promotion gate. {detail}"),
    "model_rejected": ("progress", "I trained a candidate model, but it didn't beat what I already use, so I'm not switching. {detail}"),
    "validated": ("progress", "Validation passed for #{fid}. {after}"),
    "validation_failed": ("exception", "Validation failed for #{fid}, so I won't deploy for it. {after}"),
    "agent_activated": ("progress", "I'm deployed and active ({detail})."),
    "awaiting_approval": ("approval", "I need your approval for #{fid}: {detail}"),
    "action_executed": ("done", "Done for #{fid}: {detail}."),
    "action_blocked": ("exception", "I can't do this myself for #{fid}: {detail}"),
    "resolved": ("done", "Resolved: {detail}."),
    "requires_attention": ("exception", "#{fid} needs a person: {detail}"),
    "agent_suspended": ("exception", "I've been suspended automatically: {detail}. An admin can review and resume me."),
    "job_failed": ("exception", "Something failed and I stopped retrying: {detail}"),
    "outcome_update": ("progress", "Update on #{fid}: {detail}."),
    "outcome_verified": ("done", "Checked the result for #{fid}: {detail}."),
}


def sync_proactive(db: Session, org: str) -> int:
    """Post what agents would say on their own about what has happened since. Safe to call on every read."""
    have = set(db.scalars(select(m.OpsChatMessage.dedupe).where(m.OpsChatMessage.org_key == org, m.OpsChatMessage.dedupe.is_not(None))))
    templates = registry.all_templates()
    posted = 0
    for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org).order_by(m.OpsFinding.id)):
        if f.state not in LIVE and f.state != "dismissed":
            continue
        b = None
        if f.agent_template in templates and f"find:{f.fingerprint}" not in have and f.state in LIVE:
            b = m.unseal(f.body)
            from opsintel import autonomy
            _post(db, org, f.agent_template, "agent", "finding", _finding_text(f, b, autonomy.get(db, org).mode), finding_id=f.id,
                  refs=[{"finding": f.id}], dedupe=f"find:{f.fingerprint}", at=f.created_at)
            posted += 1
        if f"hand:{f.fingerprint}" not in have and f.state in LIVE:
            t = templates.get(f.agent_template)
            to = f"I've handed it to the **{t.name}**." if t else "No agent covers it yet."
            _post(db, org, DISCOVERY, "agent", "handoff",
                  f"New {'problem' if f.status == 'verified' else 'pattern worth checking'} in {f.industry.title()}: **{f.title}** (#{f.id})\n\n"
                  f"{_status_line(f)} {_impact_line(f, b or m.unseal(f.body))} {to}",
                  finding_id=f.id, refs=[{"finding": f.id}], dedupe=f"hand:{f.fingerprint}", at=f.created_at)
            posted += 1
    # decisions: post when a finding's decided state differs from the last decision message about it
    last = {}
    for r in db.scalars(select(m.OpsChatMessage).where(m.OpsChatMessage.org_key == org, m.OpsChatMessage.kind == "decision").order_by(m.OpsChatMessage.id)):
        last[(r.thread, r.finding_id)] = m.unseal(r.body).get("state")
    for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(("accepted", "dismissed")),
                                                   m.OpsFinding.decided_by != "")):
        if f.agent_template not in templates or last.get((f.agent_template, f.id)) == f.state:
            continue
        who = f.decided_by.split("@")[0]
        text = (f"{who} accepted **{f.title}** (#{f.id}). It's now on my list, but I still won't act until an admin approves me to run."
                if f.state == "accepted" else f"{who} dismissed **{f.title}** (#{f.id}). I'll leave it alone; discovery will raise it again only if the records change.")
        _post(db, org, f.agent_template, "agent", "decision", text, finding_id=f.id, refs=[{"finding": f.id}], at=f.updated_at, extra={"state": f.state})
        posted += 1
    posted += _sync_lifecycle(db, org, have, templates)
    names = {c.id: c.name for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org))}
    for r in db.scalars(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == org, m.OpsSyncRun.status.in_(("failed", "partial")))):
        if f"sync:{r.id}" in have:
            continue
        src = names.get(r.connector_id, "a connected system")
        text = (f"Sync failed for **{src}**: {r.error[:300] or 'no error recorded'}\n\nNothing from that run was loaded, so my findings for it may be out of date."
                if r.status == "failed" else f"Sync from **{src}** only partly loaded: {r.rejected} record{'s' if r.rejected != 1 else ''} rejected. Findings that need those records may be missing.")
        _post(db, org, DISCOVERY, "agent", "exception", text, dedupe=f"sync:{r.id}", at=r.finished_at or r.started_at)
        posted += 1
    if posted:
        db.commit()
    return posted


def _sync_lifecycle(db: Session, org: str, have: set, templates: dict) -> int:
    agents = {a.id: a.template_key for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    cases = {c.id: c.finding_id for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
    n = 0
    for e in db.scalars(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.event.in_(tuple(LIFE_MESSAGES)))
                        .order_by(m.OpsLifecycleEvent.id)):
        if f"life:{e.id}" in have:
            continue
        thread = agents.get(e.agent_id)
        if thread not in templates:
            continue
        if e.event == "requires_attention" and "waiting for approval" in e.detail:
            continue                                   # the approval request itself already says so, with its buttons
        kind, tpl = LIFE_MESSAGES[e.event]
        fid = cases.get(e.case_id, 0)
        after = e.detail.split(": ", 1)[1] if ": " in e.detail else e.detail
        text = tpl.format(fid=fid, detail=e.detail, after=after)
        if e.simulated and e.event in ("action_executed", "resolved"):
            text += "\n\nThis ran against a SIMULATED demo system, not a real one."
        refs = ([{"action": e.action_id}] if e.event == "awaiting_approval" and e.action_id
                else [{"finding": fid}] if fid and e.event in ("developing_plan", "resolved") else [])
        _post(db, org, thread, "agent", kind, text, finding_id=fid, refs=refs, dedupe=f"life:{e.id}", at=e.created_at)
        n += 1
    return n


def _visible(org: str, thread: str, user: str):
    return select(m.OpsChatMessage).where(m.OpsChatMessage.org_key == org, m.OpsChatMessage.thread == thread,
                                          m.OpsChatMessage.user_email.in_(("", user)))


def message_view(r: m.OpsChatMessage) -> dict:
    b = m.unseal(r.body)
    return {"id": r.id, "role": r.role, "kind": r.kind, "text": b.get("text", ""), "refs": b.get("refs", []), "finding": r.finding_id or None,
            "at": _iso(r.created_at), "source": b.get("source"), "model": b.get("model"), "general": b.get("general", False),
            "blocks": b.get("blocks"), "used": b.get("used") or [], "sources": b.get("sources") or [], "mark": b.get("mark", "")}


def _preview(text: str) -> str:
    t = re.sub(r"[*_`>]|\[([^\]]*)\]\([^)]*\)", lambda mo: mo.group(1) or "", text)
    return " ".join(t.split())[:140]


def threads(db: Session, org: str, user: str) -> dict:
    sync_proactive(db, org)
    agents = roster(db, org)
    reads = dict(db.execute(select(m.OpsChatRead.thread, m.OpsChatRead.last_id).where(m.OpsChatRead.org_key == org, m.OpsChatRead.user_email == user)).all())
    out = []
    for key, a in agents.items():
        last = db.scalar(_visible(org, key, user).order_by(m.OpsChatMessage.created_at.desc(), m.OpsChatMessage.id.desc()).limit(1))
        unread = db.scalar(select(func.count()).select_from(m.OpsChatMessage).where(
            m.OpsChatMessage.org_key == org, m.OpsChatMessage.thread == key, m.OpsChatMessage.user_email.in_(("", user)),
            m.OpsChatMessage.role == "agent", m.OpsChatMessage.id > reads.get(key, 0))) or 0
        out.append({**a, "unread": unread, "last": {"text": _preview(m.unseal(last.body).get("text", "")), "at": _iso(last.created_at), "role": last.role} if last else None})
    out.sort(key=lambda t: (t["key"] != DISCOVERY, t["last"] is None, -(t["dollars"] or 0), t["name"]))
    ranked = sorted([t for t in out if t["key"] != DISCOVERY and t["state"] not in ("available",)], key=lambda t: (-t["dollars"], -t["findings"], -t["unread"]))
    return {"threads": out, "pinned": [DISCOVERY] + [t["key"] for t in ranked[:2]], "suggestions": SUGGESTIONS, "model_on": model_on(db, org),
            "model_missing": "" if model_on(db, org) else model_missing(db, org)}


def history(db: Session, org: str, user: str, thread: str) -> Optional[dict]:
    if not _known(roster(db, org), thread):
        return None
    sync_proactive(db, org)
    rows = db.scalars(_visible(org, thread, user).order_by(m.OpsChatMessage.created_at, m.OpsChatMessage.id)).all()
    msgs = [message_view(r) for r in rows]
    from opsintel import autonomy, engine, registry as reg
    ids = {ref["finding"] for x in msgs for ref in x["refs"] if "finding" in ref}
    pol = autonomy.get(db, org)
    agents = {a.id: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    cases = {c.finding_id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.finding_id.in_(ids)))} if ids else {}
    fs = {}
    for f in (db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id.in_(ids))) if ids else []):
        c = cases.get(f.id)
        st = engine.stage_shown(c, agents.get(c.agent_id), pol) if c else ""
        fs[f.id] = {"id": f.id, "state": f.state, "status": f.status, "title": f.title, "stage": st, "case": c.id if c else 0}
    aids = {ref["action"] for x in msgs for ref in x["refs"] if "action" in ref}
    labels = {k: a.label for k, a in reg.all_actions().items()}
    acts = {a.id: {"id": a.id, "status": a.status, "label": labels.get(a.action_key, a.action_key), "reason": a.reason, "simulated": bool(a.simulated),
                   "decided_by": a.decided_by}
            for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.id.in_(aids)))} if aids else {}
    if rows:
        _mark_read(db, org, user, thread, max(r.id for r in rows))
        db.commit()
    return {"agent": roster(db, org)[agent_of(thread)], "thread": thread, "messages": msgs, "findings": {str(k): v for k, v in fs.items()},
            "actions": {str(k): v for k, v in acts.items()}, "suggestions": SUGGESTIONS, "model_on": model_on(db, org)}


def _mark_read(db: Session, org: str, user: str, thread: str, top: int) -> None:
    rd = db.scalar(select(m.OpsChatRead).where(m.OpsChatRead.org_key == org, m.OpsChatRead.user_email == user, m.OpsChatRead.thread == thread))
    if rd is None:
        db.add(m.OpsChatRead(org_key=org, user_email=user, thread=thread, last_id=top))
    elif rd.last_id < top:
        rd.last_id = top


# ── answers ────────────────────────────────────────────────────────────────────────────────────────────────

INTENTS: List[Tuple[str, re.Pattern]] = [
    ("evidence", re.compile(r"\b(evidence|support|prove|proof|show me|why|which (records|claims|encounters|orders|work)|affected|examples?|records?)\b", re.I)),
    ("money", re.compile(r"(\$|\b(money|save|saving|savings|worth|dollars?|cost|costs|impact|roi|revenue|value)\b)", re.I)),
    ("actions", re.compile(r"\b(actions?|taken|done|did you|have you (done|changed|fixed)|changed|completed)\b", re.I)),
    ("needs", re.compile(r"\b(need|needs|approv\w*|decide|decision|from me|waiting|blocked|sign off)\b", re.I)),
    ("problems", re.compile(r"\b(problems?|discover\w*|found|find|issues?|findings?|wrong|inefficienc\w*|what.*see)\b", re.I)),
    ("about", re.compile(r"\b(who are you|what (do|can) you|help|hello|hi|hey|capabilit\w*|permissions?|purpose)\b", re.I)),
]


def intent(q: str) -> str:
    for name, rx in INTENTS:
        if rx.search(q):
            return name
    return "unknown"


def _focus(db: Session, org: str, thread: str, user: str, q: str, scope: List[m.OpsFinding]) -> Optional[m.OpsFinding]:
    ids = {f.id: f for f in scope}
    mo = re.search(r"#\s*(\d+)|\bfinding\s+(\d+)\b", q, re.I)
    if mo:
        fid = int(mo.group(1) or mo.group(2))
        if fid in ids:
            return ids[fid]
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == fid))
        if f is not None and agent_of(thread) in (DISCOVERY, f.agent_template):
            return f
        return None
    last = db.scalar(_visible(org, thread, user).where(m.OpsChatMessage.finding_id > 0).order_by(m.OpsChatMessage.created_at.desc(), m.OpsChatMessage.id.desc()).limit(1))
    if last is not None and last.finding_id in ids:
        return ids[last.finding_id]
    return scope[0] if scope else None


def _line(f: m.OpsFinding) -> str:
    worth = _money(f.impact_dollars) + (" observed" if f.impact_basis == "observed" else " est.") if f.impact_dollars else "no $ figure"
    kind = "verified" if f.status == "verified" else "pattern to check"
    st = "" if f.state == "open" else f", {f.state}"
    return f"- **#{f.id}** {f.title} ({kind}, {f.frequency} records, {worth}{st})"


def _a_problems(scope: List[m.OpsFinding], a: dict) -> Tuple[str, List[dict], int]:
    if not scope:
        if a["key"] == DISCOVERY:
            return "I haven't found any open problems yet. I learn from watching how the office works, or from a connected system.", [], 0
        return "No open finding recommends me right now, so I have nothing to work on. Discovery will hand me problems when the records show them.", [], 0
    v = sum(1 for f in scope if f.status == "verified")
    head = f"I'm tracking **{len(scope)}** open problem{'s' if len(scope) != 1 else ''}: {v} verified against the records, {len(scope) - v} statistical pattern{'s' if len(scope) - v != 1 else ''} to check."
    more = f"\n\n…and {len(scope) - LIST_LIMIT} more on the Discovery page." if len(scope) > LIST_LIMIT else ""
    return head + "\n\n" + "\n".join(_line(f) for f in scope[:LIST_LIMIT]) + more + "\n\nAsk about one by number, e.g. “evidence for #" + str(scope[0].id) + "”.", [], scope[0].id


def _a_evidence(db: Session, org: str, f: Optional[m.OpsFinding]) -> Tuple[str, List[dict], int]:
    if f is None:
        return "Which finding? I don't have one open. Ask “what problems have you discovered?” to see them.", [], 0
    b = m.unseal(f.body)
    ad = registry.get(f.industry)
    g = gr.load(db, org, f.industry)
    ev = b.get("evidence", [])
    rows = []
    for key in ev[:LIST_LIMIT]:
        et, _, ext = key.partition(":")
        title, sub = ad.record_label(et, ext, g.get(et, ext) or {})
        name = title if title.lower().startswith(et.replace("_", " ").lower()) else f"{_title(et)} {title}"
        rows.append(f"- **{name}**" + (f" · {sub}" if sub else ""))
    more = f"\n- …and {len(ev) - LIST_LIMIT} more" if len(ev) > LIST_LIMIT else ""
    det = ""
    if b.get("details"):
        d = b["details"][0]
        det = "\n\nFirst record in detail: " + ", ".join(f"{_title(k)}: {v}" for k, v in list(d.items())[:6] if isinstance(v, (str, int, float)))
    status = ("**Verified**: each record below shows the problem directly." if f.status == "verified"
              else "**Hypothesis**: the records show a pattern; they don't prove its cause.")
    text = (f"Evidence for **#{f.id} {f.title}**\n\n{status}\n\nLikely cause: {b.get('cause', '')}\n\n"
            f"{len(ev)} record{'s' if len(ev) != 1 else ''} cited:\n" + "\n".join(rows) + more + det +
            "\n\n[See them on the graph](#intelligence)")
    return text, [{"finding": f.id}], f.id


def _a_money(db: Session, org: str, scope: List[m.OpsFinding], f: Optional[m.OpsFinding], specific: bool) -> Tuple[str, List[dict], int]:
    tail = "\n\nVerified savings so far: **$0**. Savings count only after an approved agent has run and the records afterwards show the change."
    if specific and f is not None:
        b = m.unseal(f.body)
        im = b.get("impact", {})
        inputs = ", ".join(f"{_title(k)} {v}" for k, v in (im.get("inputs") or {}).items())
        asm = "\n".join(f"- {x}" for x in im.get("assumptions") or [])
        text = (f"**#{f.id} {f.title}**\n\n{_impact_line(f, b)}\n\nHow: {im.get('method') or 'not stated'}" +
                (f"\n\nInputs: {inputs}" if inputs else "") + (f"\n\nAssumptions:\n{asm}" if asm else ""))
        return text + tail, [{"finding": f.id}], f.id
    if not scope:
        return "I have no open problems, so there's nothing to put a figure on." + tail, [], 0
    obs = sum(x.impact_dollars for x in scope if x.impact_basis == "observed")
    est = sum(x.impact_dollars for x in scope if x.impact_basis != "observed")
    lines = [f"- **#{x.id}** {x.title}: " + (f"{_money(x.impact_dollars)} ({x.impact_basis})" if x.impact_dollars else "no dollar figure")
             for x in scope[:LIST_LIMIT]]
    head = f"Across {len(scope)} open problem{'s' if len(scope) != 1 else ''}: **{_money(obs)}** summed from the records" + (f", plus **{_money(est)}** estimated" if est else "") + ", in the records analyzed."
    return head + "\n\n" + "\n".join(lines) + "\n\nAsk “how was #" + str(scope[0].id) + " calculated?” for the arithmetic." + tail, [], scope[0].id


def _my_actions(db: Session, org: str, thread: str, statuses) -> List[m.OpsAction]:
    thread = agent_of(thread)
    if thread == DISCOVERY:
        return []
    ag = db.scalar(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.template_key == thread))
    if ag is None:
        return []
    return list(db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.agent_id == ag.id, m.OpsAction.status.in_(statuses))
                           .order_by(m.OpsAction.id.desc())))


def _a_actions(db: Session, org: str, thread: str, a: dict) -> Tuple[str, List[dict], int]:
    labels = {k: x.label for k, x in registry.all_actions().items()}
    if agent_of(thread) == DISCOVERY:
        runs = db.scalar(select(func.count(func.distinct(m.OpsFinding.discovery_run))).where(m.OpsFinding.org_key == org)) or 0
        return (f"I only read: I analyze the connected systems and record findings ({runs} discovery run{'s' if runs != 1 else ''} stored). "
                "Each problem goes to the agent that fixes it; ask that agent what it has done."), [], 0
    done = _my_actions(db, org, thread, ("done", "rolled_back"))
    if not done:
        return (f"I haven't changed anything yet. I'm {a['state']}. Everything I do is logged here, and nothing outside my "
                "permissions runs without a person's approval."), [], 0
    lines = []
    for x in done[:LIST_LIMIT]:
        res = m.unseal(x.result, {}) if x.result else {}
        o = res.get("outcome")
        tail = (f"; verified: {o['fixed']} of {o['targeted']} fixed" if o else "") + (" (SIMULATED system)" if x.simulated else "")
        state = "rolled back" if x.status == "rolled_back" else f"{res.get('applied', '?')} of {res.get('steps', '?')} applied"
        lines.append(f"- **{labels.get(x.action_key, x.action_key)}** for case {x.case_id}: {state}{tail}")
    return f"What I've done ({len(done)} action{'s' if len(done) != 1 else ''}):\n\n" + "\n".join(lines), [], 0


def _a_needs(db: Session, org: str, thread: str, scope: List[m.OpsFinding]) -> Tuple[str, List[dict], int]:
    from opsintel import autonomy
    pol = autonomy.get(db, org)
    if agent_of(thread) == DISCOVERY:
        if pol.mode == "observe":
            return ("Nothing from me. The organization is in Observe mode, so problems are investigated but no agent is developed. "
                    "An admin can change that in Permissions."), [], 0
        return "Nothing: I keep looking. Each agent tells you when it needs you.", [], 0
    waiting = _my_actions(db, org, thread, ("awaiting_approval",))
    blocked = _my_actions(db, org, thread, ("blocked",))
    labels = {k: x.label for k, x in registry.all_actions().items()}
    if not waiting and not blocked:
        extra = " The organization is in Observe mode, so I won't develop or change anything until an admin allows it." if pol.mode == "observe" else ""
        return "Nothing right now." + extra, [], 0
    parts = []
    if waiting:
        parts.append(f"{len(waiting)} change{'s' if len(waiting) != 1 else ''} waiting for your approval:\n" +
                     "\n".join(f"- **{labels.get(x.action_key, x.action_key)}** (case {x.case_id}): {x.reason}" for x in waiting[:LIST_LIMIT]))
    if blocked:
        parts.append("Changes I can't make myself:\n" + "\n".join(f"- **{labels.get(x.action_key, x.action_key)}** (case {x.case_id}): {x.reason}" for x in blocked[:LIST_LIMIT]))
    return "\n\n".join(parts), [{"action": x.id} for x in waiting[:LIST_LIMIT]], 0


def _a_about(a: dict) -> Tuple[str, List[dict], int]:
    t = registry.all_templates().get(a["key"])
    body = f"I'm the **{a['name']}**. {a['purpose']}"
    if t:
        body += f"\n\nI'd act at: {', '.join(_title(s) for s in t.acts_at) or 'n/a'}. I'd use: {', '.join(t.tools)}. I'd start when: {'; '.join(t.triggers)}."
        body += (f"\n\nPermissions I work with: {', '.join(t.permissions)}. What I may do on my own is set by your admin's "
                 "policy (Observe, Supervised or Autonomous); I can't change it.")
    return body + "\n\nYou can ask me:\n" + "\n".join(f"- {s}" for s in SUGGESTIONS), [], 0


def _watched(db: Session, org: str) -> list:
    """What Althais found by watching the office work (clinic_program), biggest first. Titles name tasks, never people."""
    from clinic_program.models import ProgramFinding as F
    return list(db.scalars(select(F).where(F.org_key == org, F.status.in_(("proposed", "confirmed", "dispatched"))).order_by(F.estimated_hours_per_month.desc(), F.id)))


def _a_watched(kind: str, q: str, rows: list) -> str:
    size = lambda f: f"{f.estimated_hours_per_month:g} hours a month" if f.estimated_hours_per_month else f"{_money(f.estimated_dollars)} a month" if f.estimated_dollars else "a delay, not staff time"   # noqa: E731
    link = "\n\n[Open Findings](#findings)"
    if kind == "needs":
        new = [f for f in rows if f.status == "proposed"]
        return (f"{len(new)} finding{'s' if len(new) != 1 else ''} need a yes or no from you:\n\n" + "\n".join(f"- {f.title}" for f in new[:LIST_LIMIT]) + link) if new else ""
    if kind == "evidence":
        words = {w for w in re.findall(r"[a-z]{4,}", q.lower())} - {"evidence", "support", "supports", "this", "that", "finding", "what", "show"}
        f = max(rows, key=lambda f: (len(words & set(re.findall(r"[a-z]{4,}", f.title.lower()))), f.estimated_hours_per_month or 0))
        text = (json.loads(f.evidence or "{}").get("text") or [])[:6]
        return f"**{f.title}**: {size(f)}.\n\nFrom watching the work:\n" + "\n".join(f"- {t}" for t in text) + f"\n\nSuggested fix: {f.suggested_fix}" + link
    if kind == "money":
        h, d = sum(f.estimated_hours_per_month or 0 for f in rows), sum(f.estimated_dollars or 0 for f in rows if f.estimated_hours_per_month)
        return (f"The tasks I found add up to about **{h:,.0f} staff hours a month**" + (f", roughly {_money(d)} at your staff rate" if d else "") +
                ". That's an estimate of time, not money saved: nothing is saved until a fix is running, and some findings overlap.\n\n" + "\n".join(f"- {f.title}: {size(f)}" for f in rows[:LIST_LIMIT]) + link)
    return f"From watching how the office works, I found **{len(rows)}** thing{'s' if len(rows) != 1 else ''} worth fixing, biggest first:\n\n" + "\n".join(f"- **{f.title}**: {size(f)}" for f in rows[:LIST_LIMIT]) + link


def answer_records(db: Session, org: str, thread: str, user: str, q: str) -> Tuple[str, List[dict], int]:
    a = roster(db, org)[agent_of(thread)]
    scope = _scope(db, org, thread)
    kind = intent(q)
    if a["key"] == DISCOVERY and kind in ("problems", "evidence", "money", "needs") and not re.search(r"#\s*\d+", q):
        rows = _watched(db, org)
        mine = _a_watched(kind, q, rows) if rows else ""
        if mine and (not scope or kind == "needs"):
            return mine, [], 0
        if mine and kind in ("problems", "money"):
            text, refs, fid = _a_problems(scope, a) if kind == "problems" else _a_money(db, org, scope, None, False)
            return mine + "\n\nFrom your connected systems:\n\n" + text, refs, fid
    specific = bool(re.search(r"#\s*\d+|\bfinding\s+\d+|\b(this|that|it)\b|calculat|arithmetic|how was", q, re.I))
    f = _focus(db, org, thread, user, q, scope) if kind in ("evidence", "money") or specific else None
    if re.search(r"#\s*\d+|\bfinding\s+\d+", q, re.I) and f is None:
        return "I don't have that finding. It may belong to another agent, or the number may be wrong. Ask “what problems have you discovered?”", [], 0
    if kind == "problems":
        return _a_problems(scope, a)
    if kind == "evidence":
        return _a_evidence(db, org, f)
    if kind == "money":
        return _a_money(db, org, scope, f, specific)
    if kind == "actions":
        return _a_actions(db, org, thread, a)
    if kind == "needs":
        return _a_needs(db, org, thread, scope)
    if kind == "about":
        return _a_about(a)
    return ("I can answer that kind of question only with a language model, and " + model_missing(db, org) + " From the records alone, you can ask me:\n" +
            "\n".join(f"- {s}" for s in SUGGESTIONS)), [], 0


answer = answer_records          # the records-only path, kept under its old name


# ── any question: the agents' model, through agent_model's gateway ─────────────────────────────────────────

MODEL_CLIENT = None              # tests put a fake client here; in the app, agent_model makes the real one
HISTORY_TURNS = 8
_DATES = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}(?:[T ][\d:.]+Z?)?|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
_LONG_IDS = re.compile(r"\b[A-Z]{1,4}-?\d{6,}\b|\b\d{9,}\b")


_NAME = r"[A-Z][a-z'’-]+(?:\s+[A-Z](?:\.|\b))?(?:\s+[A-Z][a-z'’-]+){0,2}"
_TITLED = re.compile(r"\b(Dr|Mr|Mrs|Ms|Mx|Miss|Prof)(\.?\s+)" + _NAME)
_CUED = re.compile(r"\b((?i:patient|member|pt|client|customer|mother|father|son|daughter|husband|wife|named|called)[:,]?\s+)"
                   r"(?!(?:Dr|Mr|Mrs|Ms|Mx|Miss|Prof|\[)\b)" + _NAME)


GROQ_CHAT_MODEL = os.environ.get("OPS_CHAT_GROQ_MODEL") or "openai/gpt-oss-120b"


class _Named:
    """A provider client plus the model name agent_model.call should ask it for."""
    def __init__(self, client, name: str):
        self.chat, self.model_name = client.chat, name


def synthetic_only(db: Session, org: str) -> bool:
    """Every connected system is demo data made up by opsintel/synthetic.py: nothing real can be in the facts."""
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    return bool(cons) and all(c.synthetic for c in cons)


def model_route(db: Session, org: str) -> Tuple[Optional[object], str]:
    """(client, why). Chat's model is on by default; OPS_CHAT_MODEL=off turns it off.
        Vertex (BAA-covered)            any org
        Groq (no BAA)                   only an org whose every connected system is SYNTHETIC demo data
        neither                         off: answers come from the records"""
    if MODEL_CLIENT is not None:
        return MODEL_CLIENT, "test"
    if os.environ.get("OPS_CHAT_MODEL", "on").lower() == "off":
        return None, "OPS_CHAT_MODEL=off"
    import agent_model
    import ai_client
    if ai_client.PROVIDER == "vertex":
        return _Named(ai_client.make_client(timeout=40), agent_model.model_name()), "vertex"
    if ai_client.PROVIDER == "groq" and os.environ.get("GROQ_API_KEY") and synthetic_only(db, org):
        return _Named(ai_client.make_client(timeout=40), GROQ_CHAT_MODEL), "groq-synthetic"
    return None, "no BAA-covered model for real data (AI_PROVIDER=vertex)"


def model_missing(db: Session, org: str) -> str:
    """Why chat has no model for this org, in a sentence an admin can act on."""
    import ai_client
    if os.environ.get("OPS_CHAT_MODEL", "on").lower() == "off":
        return "an admin has switched it off (OPS_CHAT_MODEL=off)."
    if ai_client.PROVIDER == "groq" and synthetic_only(db, org):
        return "none is configured. Your systems are demo data, so adding a Groq key (GROQ_API_KEY) to the server's .env turns it on."
    return "this organization's records can only go to the BAA-covered service, which isn't set up (AI_PROVIDER=vertex)."


def model_on(db: Session, org: str) -> bool:
    if MODEL_CLIENT is not None:
        return True
    if os.environ.get("OPS_CHAT_MODEL", "on").lower() == "off":
        return False
    import ai_client
    return ai_client.PROVIDER == "vertex" or (ai_client.PROVIDER == "groq" and bool(os.environ.get("GROQ_API_KEY")) and synthetic_only(db, org))


def _clean(text: str, sc) -> str:
    """deid finds labelled identifiers ("Patient: …"); free chat also has "my patient Alan Smith" or "Dr. Lee". A name
    with no cue at all can still get past this, which is why the composer asks people not to type them."""
    t = _LONG_IDS.sub("[ID]", _DATES.sub("[DATE]", text or ""))
    t = _TITLED.sub(r"\1\2[NAME]", t)
    t = _CUED.sub(r"\1[NAME]", t)
    return sc.scrub(t)


def facts(db: Session, org: str, thread: str) -> str:
    """What the model may know about the org: summaries only. No record ids, dates, evidence rows or notes."""
    from opsintel import autonomy, engine, modeling
    thread = agent_of(thread)
    a = roster(db, org)[thread]
    pol = autonomy.get(db, org)
    out = [f"Autonomy mode: {pol.mode} ({ {'observe': 'investigate only, change nothing', 'supervised': 'develop and deploy agents; changes to connected systems need approval', 'autonomous': 'validated agents act inside the admin-set permissions'}[pol.mode] })."
           + (" Emergency stop is ON: nothing executes." if pol.paused else "")]
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    out.append("Connected systems: " + ("; ".join(f"{c.name} ({c.industry}, {c.kind}, read-only" + (", SIMULATED demo data" if c.simulated or c.synthetic else "") + f", health {c.health})" for c in cons) or "none") + ".")
    agents = {x.template_key: x for x in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    t = registry.all_templates().get(thread)
    labels = {k: x.label for k, x in registry.all_actions().items()}
    if t:
        ag = agents.get(thread)
        out.append(f"You: {t.name}, status {a['state']}" + (f", version {ag.version}" if ag else "") + f". Purpose: {t.purpose}")
        out.append("Your permissions: " + ", ".join(t.permissions) + ". Actions you can take: " + "; ".join(
            f"{x.label} ({'changes a connected system' if x.external else 'inside Althais'}, {x.risk} risk" + (", always needs a person" if x.ceiling == "supervised" else "") + ")"
            for x in registry.get(t.industry).actions()) + ".")
        if ag:
            task = (engine.spec(ag).get("plan") or {}).get("train_task")
            if task:
                name, met = modeling.incumbent_metrics(db, org, ag.industry, task)
                out.append(f"Decision method for {task}: {name}, held-out precision {met.get('precision', 0):.2f}, recall {met.get('recall', 0):.2f}.")
            else:
                out.append("Decision method: deterministic rules.")
    else:
        out.append("You: Discovery, the engine that reads every connected system and hands each problem to an agent.")
        out.append("Agents: " + ("; ".join(f"{(registry.all_templates().get(k).name if k in registry.all_templates() else k)} ({x.status}, v{x.version})" for k, x in agents.items()) or "none developed yet") + ".")
    scope = _scope(db, org, thread, ("open", "accepted", "resolved"))
    cases = {c.finding_id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
    out.append(f"Problems ({len(scope)}):" if scope else "Problems: none found.")
    for f in scope[:20]:
        b = m.unseal(f.body)
        im = b.get("impact", {})
        c = cases.get(f.id)
        worth = (f"${f.impact_dollars:,.0f} {'observed in the records' if f.impact_basis == 'observed' else 'estimated'} ({im.get('method', '')})"
                 if f.impact_dollars else ("no dollar figure: " + "; ".join(im.get("assumptions") or [im.get("method", "")])))
        out.append(f"- #{f.id} {f.title}. {f.status}, {f.frequency} records, confidence {f.confidence:.0%}, industry {f.industry}. Worth: {worth}. "
                   f"Cause: {b.get('cause', '')} Intervention: {b.get('intervention', '')} "
                   + (f"Lifecycle stage: {c.stage}" + (f" ({c.waiting})" if c.waiting else "") + "." if c else "No lifecycle case yet."))
    if t and thread in agents:
        acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.agent_id == agents[thread].id).order_by(m.OpsAction.id.desc()).limit(15)).all()
        case_finding = {c.id: c.finding_id for c in cases.values()}
        out.append(f"Your actions ({len(acts)}):" if acts else "Your actions: none yet.")
        for x in acts:
            res = m.unseal(x.result, {}) if x.result else {}
            o = res.get("outcome")
            out.append(f"- {labels.get(x.action_key, x.action_key)} for problem #{case_finding.get(x.case_id, '?')}: {x.status.replace('_', ' ')}"
                       + (f", {res.get('applied')} of {res.get('steps')} applied" if res.get("applied") is not None else "")
                       + (f", verified {o['fixed']} of {o['targeted']} records fixed" if o else "") + (" (SIMULATED system)" if x.simulated else "")
                       + (f". Reason: {x.reason}" if x.reason and x.status in ("awaiting_approval", "blocked", "declined") else "") + ".")
    if not t:                                               # what watching the office found; titles and counts only
        for f in _watched(db, org)[:12]:
            out.append(f"- Found by watching the work: {f.title}. About {f.estimated_hours_per_month:g} staff hours a month, {f.confidence} confidence, status {f.status}. Suggested fix: {f.suggested_fix}")
    if not t:                                               # the Althais thread also knows models, engineering and workflows
        out += _platform_facts(db, org)
    out.append("Verified savings: $0 (savings count only once real payments or cost records show them; fixes in simulated systems and estimates never count).")
    return "\n".join(out)


def _platform_facts(db: Session, org: str) -> List[str]:
    from opsintel import modeling, platform as pf
    out = ["Models (task: what is in production; last training run):"]
    reg = modeling.registry_view(db, org)
    for t in reg["tasks"]:
        p, lr = t["production"], t["last_run"]
        pm = (p or {}).get("metrics", {})
        prod = (f"{p['architecture']} v{p['version']}, held-out " + (f"F1 {pm.get('f1', 0):.2f} vs rule {pm.get('baseline', {}).get('f1', 0):.2f}"
                if pm.get("f1") is not None else f"MAE {pm.get('mae', 0):.2f} h vs baseline {pm.get('baseline', {}).get('mae', 0):.2f} h")) if p else "none (the deterministic baseline is used)"
        out.append(f"- {t['label']}: {prod}; last run: " + (f"{lr['status']}: {lr['why']}" if lr else "never trained"))
    eng = pf.engineering_sessions(db, org)
    out.append(f"Engineering sessions: {eng['active']} active, {eng['completed']} deployed or resolved. " + "; ".join(
        f"{s['title'][:80]} ({s['life_label']}, {s['approach'] or 'rules'})" for s in eng["sessions"][:8] if s["type"] == "solution"))
    for w in pf.workflows(db, org)["workflows"]:
        slow = next((x for x in w["steps"] if x.get("bottleneck")), None)
        out.append(f"Workflow {w['label']}: {w['cases']} cases; steps " + " -> ".join(
            f"{x['label']} ({x['reached']} cases" + (f", median {x['median_h']:.1f} h" if x["median_h"] is not None else "") + ")" for x in w["steps"])
                   + (f"; slowest step: {slow['label']}" if slow else ""))
    imp = pf.impact(db, org)["summary"]
    out.append(f"Impact: verified savings $0, estimated open opportunity ${imp['estimated_open']:,.0f}, records fixed {imp['error_reduction']['fixed']} of "
               f"{imp['error_reduction']['targeted']}, operating compute cost ${imp['costs']['total_usd']:.4f}. Labour hours: not measured.")
    return out


def _history(db: Session, org: str, thread: str, user: str, before_id: int) -> str:
    rows = db.scalars(_visible(org, thread, user).where(m.OpsChatMessage.id < before_id)
                      .order_by(m.OpsChatMessage.created_at.desc(), m.OpsChatMessage.id.desc()).limit(HISTORY_TURNS)).all()
    return "\n".join(f"{'Person' if r.role == 'user' else 'You'}: {m.unseal(r.body).get('text', '')[:500]}" for r in reversed(rows)) or "(nothing yet)"


def answer_model(db: Session, org: str, thread: str, user: str, q: str, before_id: int) -> dict:
    """Raises agent_model.ModelOff / UnsafePayload / BadAnswer or a network error; the caller falls back."""
    import agent_model
    import deid
    a = roster(db, org)[agent_of(thread)]
    fx, hist = facts(db, org, thread), _history(db, org, thread, user, before_id)
    sc = deid.scrubber(q, hist)
    fields = {"agent_name": a["name"], "agent_about": a["purpose"], "facts": _clean(fx, sc), "history": _clean(hist, sc), "question": _clean(q, sc)}
    client, _ = model_route(db, org)
    if client is None:
        raise agent_model.ModelOff("Chat's model is off.")
    out, meta = agent_model.call("ops_chat", fields, agent_model.OpsChatAnswer, client=client, org=org)
    allowed = {f.id for f in _scope(db, org, thread, ("open", "accepted", "resolved", "dismissed", "superseded"))}
    used = [i for i in out.findings_used if i in allowed][:4]
    refs = [{"finding": i} for i in used]
    if intent(q) == "needs":
        refs += [{"action": x.id} for x in _my_actions(db, org, thread, ("awaiting_approval",))[:LIST_LIMIT]]
    return {"text": out.answer.strip()[:6000], "refs": refs, "finding": used[0] if used else 0, "source": "model", "model": meta.model,
            "prompt_version": meta.prompt_version, "general": not out.about_records, "scrubbed": bool(sc.found)}


# ── what the page shows beside an answer: its figures as cards and a table, and what it was read from ───────────────

def _shown(db: Session, org: str, thread: str, q: str, refs: List[dict], extra: dict) -> dict:
    """{"blocks", "used", "sources"}. Everything here is read from the same rows as the answer's text."""
    from clinic_program.models import WorkflowEvent
    kind, disc = intent(q), agent_of(thread) == DISCOVERY
    watched = _watched(db, org) if disc else []
    scope = _scope(db, org, thread)
    used, by_model = [], extra.get("source") == "model"
    if by_model:
        used.append({"name": extra.get("model") or "model", "kind": "model"})
    if by_model and extra.get("general"):
        return {"used": used}
    if kind == "unknown" and not by_model:
        return {}
    if watched:
        n = db.scalar(select(func.count(WorkflowEvent.id)).where(WorkflowEvent.org_key == org)) or 0
        used.append({"name": f"Office work, {n:,} steps watched", "kind": "recording"})
    for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org).limit(6)):
        used.append({"name": c.name, "kind": "made-up data" if c.synthetic else "connection"})
    named = {r["finding"] for r in refs if "finding" in r}
    about = bool(re.search(r"#\s*\d+|\bfinding\s+\d+", q, re.I))
    ops = [f for f in scope if f.id in named] if named or about else scope if kind in ("problems", "money") else []
    seen = [] if named or about or kind not in ("problems", "money", "needs") else [f for f in watched if kind != "needs" or f.status == "proposed"]
    size = lambda f: f"{f.estimated_hours_per_month:g} hours a month" if f.estimated_hours_per_month else f"{_money(f.estimated_dollars)} a month" if f.estimated_dollars else "a delay"      # noqa: E731
    sources = [{"title": f.title, "href": "#findings"} for f in seen] + [{"title": f"#{f.id} {f.title}", "href": "#discovery"} for f in ops]
    if kind == "evidence" and watched and not sources:
        words = set(re.findall(r"[a-z]{4,}", q.lower()))
        top = max(watched, key=lambda f: (len(words & set(re.findall(r"[a-z]{4,}", f.title.lower()))), f.estimated_hours_per_month or 0))
        sources = [{"title": top.title, "href": "#findings"}]
    out = {"used": used, "sources": sources[:20]}
    if by_model or named or about or kind not in ("problems", "money", "needs") or not (seen or ops):
        return out
    hours, dollars = sum(f.estimated_hours_per_month or 0 for f in seen), sum(f.impact_dollars or 0 for f in ops)
    new = sum(f.status == "proposed" for f in seen)
    stats = [{"v": str(len(seen) + len(ops)), "l": "Findings"}]
    if hours:
        stats.append({"v": f"{hours:,.0f}", "l": "Hours a month"})
    if dollars:
        stats.append({"v": _money(dollars), "l": "In the records analyzed"})
    if seen:
        stats += [{"v": str(new), "l": "To decide", "tone": "warn" if new else ""}, {"v": str(len(seen) - new), "l": "Confirmed", "tone": "ok"}]
    word = {"proposed": "To decide", "confirmed": "Confirmed", "dispatched": "Being worked on"}
    rows = [[f.title, size(f), word.get(f.status, f.status)] for f in seen] + [
        [f"#{f.id} {f.title}", _money(f.impact_dollars) if f.impact_dollars else "no dollar figure", "Verified" if f.status == "verified" else "Pattern to check"] for f in ops]
    out["blocks"] = {"stats": stats[:4], "table": {"name": "findings", "head": ["Finding", "Size", "Status"], "rows": rows[:50]},
                     "next": [f.suggested_fix for f in seen if f.suggested_fix][:4],
                     "note": "Hours are estimates from the work that was watched, and some findings overlap." if hours else ""}
    return out


# ── a person's conversations ──────────────────────────────────────────────────────────────────────────────

def conversations(db: Session, org: str, user: str) -> List[dict]:
    """Every conversation this person can open, newest first: the ones they started, and each agent's main thread once it has messages."""
    C, agents = m.OpsChatMessage, roster(db, org)
    out = []
    for thread, first, last, n in db.execute(select(C.thread, func.min(C.id), func.max(C.created_at), func.count(C.id)).where(
            C.org_key == org, C.user_email.in_(("", user))).group_by(C.thread)):
        if not _known(agents, thread):
            continue
        a, title = agents[agent_of(thread)], ""
        if "~" in thread:
            b = m.unseal(db.scalar(select(C.body).where(C.org_key == org, C.id == first)))
            title = b.get("title") or _preview(b.get("text", ""))[:80]
        out.append({"id": thread, "agent": a["key"], "agent_name": a["name"], "title": title or a["name"], "main": "~" not in thread, "at": _iso(last), "messages": n})
    return sorted(out, key=lambda x: x["at"], reverse=True)[:200]


def _mine(db: Session, org: str, thread: str, user: str) -> List[m.OpsChatMessage]:
    if not CONV.fullmatch(thread):
        return []
    return list(db.scalars(select(m.OpsChatMessage).where(m.OpsChatMessage.org_key == org, m.OpsChatMessage.thread == thread, m.OpsChatMessage.user_email == user)
                           .order_by(m.OpsChatMessage.id)))


def rename(db: Session, org: str, thread: str, user: str, title: str) -> bool:
    rows = _mine(db, org, thread, user)
    if not rows or not title.strip():
        return False
    rows[0].body = m.seal({**m.unseal(rows[0].body), "title": " ".join(title.split())[:80]})
    db.commit()
    return True


def delete(db: Session, org: str, thread: str, user: str) -> bool:
    rows = _mine(db, org, thread, user)
    for r in rows:
        db.delete(r)
    if rows:
        al.audit(db, org, user, "ops_chat_deleted", detail=f"their own conversation with {agent_of(thread)}: {len(rows)} messages")
        db.commit()
    return bool(rows)


def mark(db: Session, org: str, thread: str, user: str, mid: int, value: str) -> bool:
    """A person says an answer was good or bad ("" takes it back)."""
    r = db.scalar(select(m.OpsChatMessage).where(m.OpsChatMessage.org_key == org, m.OpsChatMessage.thread == thread, m.OpsChatMessage.id == mid,
                                                 m.OpsChatMessage.user_email == user, m.OpsChatMessage.role == "agent"))
    if r is None or value not in ("up", "down", ""):
        return False
    r.body = m.seal({**m.unseal(r.body), "mark": value})
    al.audit(db, org, user, "ops_chat_mark", detail=f"message {mid}: {value or 'cleared'}")
    db.commit()
    return True


def ask(db: Session, org: str, thread: str, user: str, q: str) -> Optional[Tuple[dict, dict]]:
    """Store the question and the answer; return both as views. The question text is sealed, never audited."""
    if not _known(roster(db, org), thread):
        return None
    q = q.strip()[:MAX_QUESTION]
    qm = _post(db, org, thread, "user", "question", q, user=user)
    extra = {"source": "records"}
    if model_on(db, org):
        import agent_model
        try:
            r = answer_model(db, org, thread, user, q, qm.id)
            text, refs, fid = r["text"], r["refs"], r["finding"]
            extra = {"source": "model", "model": r["model"], "prompt_version": r["prompt_version"], "general": r["general"]}
        except agent_model.UnsafePayload:
            text, refs, fid = answer_records(db, org, thread, user, q)
            text = ("I didn't send that to the language model because it looked like it contained a patient identifier. "
                    "Ask without names, member or claim numbers, or dates. From the records:\n\n" + text)
        except Exception as e:                      # noqa: BLE001 (model off, bad answer, network): answer from the records
            text, refs, fid = answer_records(db, org, thread, user, q)
            extra = {"source": "records", "model_error": type(e).__name__}
    else:
        text, refs, fid = answer_records(db, org, thread, user, q)
    extra.update(_shown(db, org, thread, q, refs, extra))
    am = _post(db, org, thread, "agent", "reply", text, user=user, finding_id=fid, refs=refs, extra=extra)
    al.audit(db, org, user, "ops_chat_ask", detail=f"thread {thread}: intent {intent(q)}; answered by {extra.get('model') or 'records'}"
             + (f" ({extra['prompt_version']})" if extra.get("prompt_version") else "") + (f"; model failed: {extra['model_error']}" if extra.get("model_error") else ""),
             model=extra.get("model", ""), version=extra.get("prompt_version", ""))
    _mark_read(db, org, user, thread, am.id)
    db.commit()
    return message_view(qm), message_view(am)
