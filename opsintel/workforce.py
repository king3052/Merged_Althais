"""Read models for the Discovery feed and the agent workforce. Everything here is read from stored rows: cases, their
lifecycle events, actions with their outcomes, agents and models. Nothing is computed for show."""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsintel import autonomy, discovery, engine, jobs, modeling, registry
from opsintel import graph as gr
from opsintel import models as m

STAGE_LABEL = {"investigating": "Investigating", "developing": "Developing", "training": "Training", "validating": "Validating",
               "deploying": "Deploying", "active": "Active", "monitoring": "Monitoring", "improving": "Improving", "resolved": "Resolved",
               "requires_attention": "Requires Attention", "paused": "Paused"}
PIPELINE = ["investigating", "developing", "training", "validating", "deploying", "active", "monitoring", "resolved"]


def _iso(t) -> Optional[str]:
    return (t.isoformat() + "Z") if t else None


def _action_view(a: m.OpsAction, labels: Dict[str, str]) -> dict:
    res = m.unseal(a.result, {}) if a.result else {}
    return {"id": a.id, "key": a.action_key, "label": labels.get(a.action_key, a.action_key), "status": a.status, "reason": a.reason,
            "external": bool(a.external), "risk": a.risk, "simulated": bool(a.simulated), "dollars": a.dollars,
            "applied": res.get("applied"), "steps": res.get("steps") or len(m.unseal(a.steps, [])), "outcome": res.get("outcome"),
            "summaries": res.get("summaries") or [s.get("summary", "") for s in m.unseal(a.steps, [])][:50],
            "decided_by": a.decided_by, "executed_at": _iso(a.executed_at), "created_at": _iso(a.created_at)}


def agent_name(agent: Optional[m.OpsAgent]) -> str:
    if agent is None:
        return ""
    t = registry.all_templates().get(agent.template_key)
    return t.name if t else agent.template_key


def engine_status(db: Session, org: str) -> dict:
    p = autonomy.get(db, org)
    last = db.scalar(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org).order_by(m.OpsLifecycleEvent.id.desc()).limit(1))
    return {"mode": p.mode, "paused": bool(p.paused), "policy_version": p.version, "queue": jobs.depth(db, org),
            "last_event": {"event": last.event, "at": _iso(last.created_at), "detail": last.detail} if last else None}


def feed(db: Session, org: str, state: str = "live") -> dict:
    pol = autonomy.get(db, org)
    cases = db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org).order_by(m.OpsCase.updated_at.desc())).all()
    findings = {f.id: f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    agents = {a.id: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    labels = {k: a.label for k, a in registry.all_actions().items()}
    acts = defaultdict(list)
    for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org).order_by(m.OpsAction.id)):
        acts[a.case_id].append(a)
    seen = defaultdict(set)
    for cid, ev in db.execute(select(m.OpsLifecycleEvent.case_id, m.OpsLifecycleEvent.event).where(m.OpsLifecycleEvent.org_key == org)).all():
        if ev in STAGE_LABEL:
            seen[cid].add(ev)
    out = []
    for c in cases:
        f = findings.get(c.finding_id)
        if f is None:
            continue
        if f.state == "superseded":
            continue                                    # replaced by a newer finding for the same problem
        if state == "live" and (c.stage == "resolved" or f.state == "dismissed"):
            continue
        if state == "resolved" and c.stage != "resolved":
            continue
        if state == "dismissed" and f.state != "dismissed":
            continue
        agent = agents.get(c.agent_id)
        d = engine.data(c)
        a_views = [_action_view(a, labels) for a in acts.get(c.id, [])]
        shown = engine.stage_shown(c, agent, pol)
        out.append({
            "id": c.id, "stage": shown, "stage_label": STAGE_LABEL.get(shown, shown), "case_stage": c.stage, "waiting": c.waiting,
            "simulated": bool(c.simulated), "updated_at": _iso(c.updated_at), "created_at": _iso(c.created_at),
            "finding": discovery.view_row(f), "investigation": d.get("investigation"),
            "agent": {"id": agent.id, "name": agent_name(agent), "status": agent.status, "version": agent.version, "approach": agent.approach,
                      "model_id": agent.model_id} if agent else ({"id": 0, "name": (registry.all_templates().get(f.agent_template).name
                                                                                   if f.agent_template in registry.all_templates() else ""), "status": "not developed"}),
            "actions": a_views, "actions_done": sum(1 for a in a_views if a["status"] == "done"),
            "awaiting": [a for a in a_views if a["status"] == "awaiting_approval"],
            "outcome": d.get("outcome"),
            "stages_seen": [s for s in PIPELINE if s in seen[c.id] or s == c.stage or s == "investigating"],
        })
    counts = defaultdict(int)
    for c in cases:
        f = findings.get(c.finding_id)
        if f is not None and f.state not in ("dismissed", "superseded"):
            counts[engine.stage_shown(c, agents.get(c.agent_id), pol)] += 1
    return {"engine": engine_status(db, org), "cases": out, "counts": dict(counts), "labels": STAGE_LABEL}


def case_detail(db: Session, org: str, cid: int) -> Optional[dict]:
    c = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.id == cid))
    if c is None:
        return None
    f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == c.finding_id))
    b = m.unseal(f.body)
    ad = registry.get(f.industry)
    g = gr.load(db, org, f.industry)
    ev = []
    for key in b.get("evidence", [])[:60]:
        et, _, ext = key.partition(":")
        title, sub = ad.record_label(et, ext, g.get(et, ext) or {})
        ev.append({"key": key, "type": et, "title": title, "sub": sub})
    events = db.scalars(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.case_id == cid)
                        .order_by(m.OpsLifecycleEvent.id)).all()
    labels = {k: a.label for k, a in registry.all_actions().items()}
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.case_id == cid).order_by(m.OpsAction.id)).all()
    d = engine.data(c)
    return {"id": c.id, "stage": c.stage, "waiting": c.waiting, "simulated": bool(c.simulated), "finding": discovery.view_row(f, full=True),
            "evidence": ev, "evidence_total": len(b.get("evidence", [])), "investigation": d.get("investigation"),
            "validation": {k: v for k, v in (d.get("validation") or {}).items() if k != "plans"}, "outcome": d.get("outcome"),
            "events": [{"event": e.event, "at": _iso(e.created_at), "actor": e.actor, "detail": e.detail, "simulated": bool(e.simulated)} for e in events],
            "actions": [_action_view(a, labels) for a in acts], "agent_id": c.agent_id}


def paid_outcomes(acts) -> dict:
    """What payers actually paid after an agent's changes, from the outcomes a write channel recorded (basis "paid ...").
    A test-mode (simulated) payer answer is reported apart and never counted as savings."""
    real = sim = 0.0
    for a in acts:
        o = (m.unseal(a.result, {}) if a.result else {}).get("outcome") or {}
        if str(o.get("basis", "")).startswith("paid"):
            if o.get("simulated"):
                sim += float(o.get("paid") or 0)
            else:
                real += float(o.get("paid") or 0)
    return {"verified": round(real, 2), "simulated": round(sim, 2)}


def _stats(db: Session, org: str, agent: m.OpsAgent) -> dict:
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.agent_id == agent.id)).all()
    outs = engine.agent_outcomes(db, org, agent.id)
    corrections = db.query(m.OpsLifecycleEvent).filter(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.agent_id == agent.id,
                                                       m.OpsLifecycleEvent.event.in_(("user_correction", "action_declined", "action_rolled_back"))).count()
    cases = db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.agent_id == agent.id)).all()
    resolved = [c for c in cases if c.stage == "resolved"]
    value = sum(float((engine.data(c).get("outcome") or {}).get("value") or 0) for c in resolved)
    ms = sum(float((m.unseal(a.result, {}) if a.result else {}).get("ms") or 0) for a in acts)
    return {"actions_done": sum(1 for a in acts if a.status == "done"), "awaiting": sum(1 for a in acts if a.status == "awaiting_approval"),
            "blocked": sum(1 for a in acts if a.status == "blocked"), "failed": sum(1 for o in outs if not o["ok"]) + sum(1 for a in acts if a.status == "failed"),
            "verified_ok": sum(1 for o in outs if o["ok"]), "corrections": corrections, "cases": len(cases), "resolved": len(resolved),
            "resolved_value_estimated": round(value, 2), "verified_savings": paid_outcomes(acts)["verified"],
            "simulated_paid": paid_outcomes(acts)["simulated"], "compute_ms": round(ms, 1),
            "simulated": all(c.simulated for c in cases) if cases else False}


def workforce(db: Session, org: str, ws: str = "") -> dict:
    pol = autonomy.get(db, org, ws or None)
    out = []
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org).order_by(m.OpsAgent.id)):
        if ws and a.industry != ws:
            continue
        t = registry.all_templates().get(a.template_key)
        model = db.get(m.OpsModel, a.model_id) if a.model_id else None
        ad = registry.get(a.industry)
        st = _stats(db, org, a)
        n = st["actions_done"] + st["failed"] + st["awaiting"] + st["blocked"]
        st["error_rate"] = round(st["failed"] / n, 4) if n else None
        st["escalation_rate"] = round((st["awaiting"] + st["blocked"]) / n, 4) if n else None
        out.append({"id": a.id, "key": a.template_key, "name": agent_name(a), "industry": a.industry, "status": a.status, "status_reason": a.status_reason,
                    "version": a.version, "approach": a.approach, "purpose": t.purpose if t else "",
                    "process": [s.label for s in ad.process_stages() if t and s.key in t.acts_at],
                    "systems": [c.name for c in cons if c.industry == a.industry], "tools": t.tools if t else [], "permissions": t.permissions if t else [],
                    "model": modeling.model_view(model) if model else None, "stats": st, "updated_at": _iso(a.updated_at)})
    return {"agents": out, "engine": engine_status(db, org), "mode": pol.mode}


def agent_detail(db: Session, org: str, aid: int) -> Optional[dict]:
    a = db.scalar(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.id == aid))
    if a is None:
        return None
    s = engine.spec(a)
    plan = s.get("plan") or {}
    labels = {k: x.label for k, x in registry.all_actions().items()}
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.agent_id == aid).order_by(m.OpsAction.id.desc()).limit(50)).all()
    events = db.scalars(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.agent_id == aid)
                        .order_by(m.OpsLifecycleEvent.id.desc()).limit(80)).all()
    task = plan.get("train_task") or ""
    models = db.scalars(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.task == task).order_by(m.OpsModel.version.desc())).all() if task else []
    inc = modeling.incumbent_metrics(db, org, a.industry, task) if task else None
    t = registry.all_templates().get(a.template_key)
    return {"id": a.id, "key": a.template_key, "name": agent_name(a), "industry": a.industry, "status": a.status, "status_reason": a.status_reason,
            "version": a.version, "approach": a.approach, "purpose": t.purpose if t else "", "plan": plan,
            "artifacts": list(reversed(s.get("artifacts", [])))[:30], "validations": list(reversed(s.get("validations", [])))[:20],
            "last_training": s.get("last_training"), "models": [modeling.model_view(x) for x in models],
            "incumbent": {"name": inc[0], "metrics": inc[1]} if inc else None, "trainers": modeling.trainers(),
            "actions": [_action_view(x, labels) for x in acts], "outcomes": engine.agent_outcomes(db, org, aid)[:20],
            "events": [{"event": e.event, "at": _iso(e.created_at), "actor": e.actor, "detail": e.detail, "simulated": bool(e.simulated)} for e in events],
            "stats": _stats(db, org, a)}
