"""Read models for the platform's pages: Command Center, Engineering, Workflows, Impact, Integrations, Governance.

Everything is computed from stored rows (connectors, the graph, findings, cases, lifecycle events, actions, jobs,
training runs, models, the audit chain). Nothing here invents a number: where something can't be measured from the
data (labour hours, realized savings without payment records), the view says so and why.

Workspaces: each industry is a workspace. Every function takes ws (an industry or "") and scopes to it.
"""
from __future__ import annotations

import datetime as dt
import inspect
import json
import statistics
from collections import Counter, defaultdict
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsintel import autonomy, discovery, engine, jobs, modeling, registry
from opsintel import models as m
from opsintel import views as vw
from opsintel import workforce as wf

LIFECYCLE = ["discovered", "investigating", "engineering", "validating", "deploying", "monitoring", "resolved"]
LIFE_LABEL = {"discovered": "Discovered", "investigating": "Investigating", "engineering": "Engineering", "validating": "Validating",
              "deploying": "Deploying", "monitoring": "Monitoring", "resolved": "Resolved", "requires_attention": "Requires attention",
              "paused": "Paused"}
_TO_LIFE = {"investigating": "investigating", "developing": "engineering", "training": "engineering", "validating": "validating",
            "deploying": "deploying", "active": "monitoring", "monitoring": "monitoring", "improving": "monitoring", "resolved": "resolved",
            "requires_attention": "requires_attention", "paused": "paused"}

FEED_TEXT = {
    "discovered": "New operational inefficiency discovered", "investigated": "Root-cause investigation completed",
    "developing_plan": "Solution architecture selected", "training_started": "Specialized model training initiated",
    "model_promoted": "Model promoted to production", "model_rejected": "Candidate model rejected by the gate",
    "model_skipped": "Training deferred: not enough data", "validated": "Candidate solution validated",
    "validation_failed": "Validation failed", "agent_activated": "Agent deployed under authorized policy",
    "deployed": "Solution deployed", "awaiting_approval": "Change waiting for approval", "action_executed": "Action executed",
    "action_blocked": "Action blocked by policy", "verified": "Outcome verified against the records", "resolved": "Problem resolved",
    "agent_suspended": "Agent suspended after failed outcomes", "requires_attention": "Requires attention",
    "action_rolled_back": "Change rolled back", "user_correction": "Human correction recorded",
    "monitoring": "Monitoring outcomes", "active": "Solution active", "action_planned": "Action planned", "action_approved": "Change approved",
    "action_declined": "Change declined", "developing": "Engineering started", "training": "Model training", "validating": "Validating solution",
    "deploying": "Deploying", "model_opportunity": "Model opportunity",
}
FEED_TONE = {"discovered": "warn", "model_promoted": "model", "training_started": "model", "model_rejected": "model", "model_skipped": "muted",
             "agent_activated": "ok", "deployed": "ok", "verified": "ok", "resolved": "ok", "action_executed": "ok",
             "agent_suspended": "bad", "requires_attention": "bad", "validation_failed": "bad", "action_blocked": "warn",
             "awaiting_approval": "warn", "action_rolled_back": "warn"}


def _iso(t) -> Optional[str]:
    return (t.isoformat() + "Z") if t else None


def industries(db: Session, org: str, ws: str = "") -> List[str]:
    have = [i for i in discovery.industries(db, org) if i in registry.names()]
    return [ws] if ws in have else ([] if ws else have)


def life_stage(shown: str, case: Optional[m.OpsCase]) -> str:
    if case is None:
        return "discovered"
    return _TO_LIFE.get(shown, "investigating")


def _findings(db: Session, org: str, inds: List[str], states=("open", "accepted", "resolved")) -> List[m.OpsFinding]:
    if not inds:
        return []
    return db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.industry.in_(inds), m.OpsFinding.state.in_(states))
                      .order_by(m.OpsFinding.score.desc())).all()


def roi_rank(f: m.OpsFinding, has_action: bool) -> dict:
    """Expected ROI, feasibility, confidence and risk -> one priority score. Each factor is shown, not hidden."""
    feas = 1.0 if has_action else 0.4
    conf = f.confidence or (0.9 if f.status == "verified" else 0.5)
    risk = 0.8 if f.industry == "healthcare" else 1.0          # claim changes always need a person: slower to realize
    value = f.impact_dollars or 0.0
    return {"expected_value": round(value * conf, 2), "feasibility": feas, "confidence": round(conf, 2), "risk_factor": risk,
            "priority": round(value * conf * feas * risk, 2)}


# ── feed ───────────────────────────────────────────────────────────────────────────────────────────────────

def feed_events(db: Session, org: str, inds: List[str], limit: int = 40) -> List[dict]:
    agents = {a.id: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    cases = {c.id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
    fin = {f.id: f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    out = []
    for e in db.scalars(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org).order_by(m.OpsLifecycleEvent.id.desc()).limit(limit * 4)):
        c = cases.get(e.case_id)
        f = fin.get(c.finding_id) if c else None
        a = agents.get(e.agent_id)
        ind = f.industry if f else (a.industry if a else _industry_from_detail(e.detail))
        if inds and ind and ind not in inds:
            continue
        key = (e.event, e.detail, e.agent_id)
        if out and (out[-1]["event"], out[-1]["detail"], out[-1]["agent_id"]) == key:
            out[-1]["repeat"] = out[-1].get("repeat", 1) + 1
            continue
        if sum(1 for o in out if (o["event"], o["detail"]) == (e.event, e.detail)) >= 1 and e.event in ("monitoring", "active"):
            continue                                              # the same status note on many cases: shown once
        out.append({"id": e.id, "event": e.event, "title": FEED_TEXT.get(e.event, e.event.replace("_", " ").capitalize()), "tone": FEED_TONE.get(e.event, ""),
                    "detail": e.detail, "at": _iso(e.created_at), "actor": e.actor, "simulated": bool(e.simulated), "case": e.case_id or None,
                    "finding": c.finding_id if c else None, "agent": wf.agent_name(a) if a else "", "agent_id": e.agent_id or None, "industry": ind or ""})
        if len(out) >= limit:
            break
    return out


def _industry_from_detail(detail: str) -> str:
    for n in registry.names():
        for d in registry.get(n).datasets():
            if (detail or "").startswith(d):
                return n
    return ""


# ── command center ─────────────────────────────────────────────────────────────────────────────────────────

def command_center(db: Session, org: str, ws: str = "") -> dict:
    inds = industries(db, org, ws)
    cons = [c for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)) if not inds or c.industry in inds]
    finds = _findings(db, org, inds, ("open", "accepted"))
    resolved = _findings(db, org, inds, ("resolved",))
    agents = [a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org)) if a.industry in inds]
    cases = {c.finding_id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
    models = [r for r in db.scalars(select(m.OpsModel).where(m.OpsModel.org_key == org)) if r.industry in inds]
    runs = [r for r in db.scalars(select(m.OpsTrainingRun).where(m.OpsTrainingRun.org_key == org).order_by(m.OpsTrainingRun.id.desc())) if r.industry in inds]
    acts = [a for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org)) if a.agent_id in {x.id for x in agents}]
    pol = {i: autonomy.get(db, org, i) for i in inds}
    stages = Counter()
    for f in finds:
        c = cases.get(f.id)
        ag = next((a for a in agents if c and a.id == c.agent_id), None)
        stages[life_stage(engine.stage_shown(c, ag, pol[f.industry]) if c else "", c)] += 1
    engineering = sum(stages[s] for s in ("investigating", "engineering", "validating", "deploying"))
    attention = []
    for a in acts:
        if a.status == "awaiting_approval":
            attention.append({"kind": "approval", "text": f"{registry.all_actions().get(a.action_key).label if a.action_key in registry.all_actions() else a.action_key}: waiting for approval",
                              "case": a.case_id, "action": a.id})
    for a in agents:
        if a.status in ("suspended", "paused"):
            attention.append({"kind": "agent", "text": f"{wf.agent_name(a)} is {a.status}" + (f": {a.status_reason}" if a.status_reason else ""), "agent": a.id})
    for c in cons:
        if c.health in ("degraded", "failing"):
            attention.append({"kind": "system", "text": f"{c.name}: sync {c.health}", "connector": c.id})
    failed = jobs.depth(db, org)["failed"]
    if failed:
        attention.append({"kind": "jobs", "text": f"{failed} background job{'s' if failed != 1 else ''} failed after retries"})
    latest = {}
    for r in runs:
        latest.setdefault(r.task, r)
    for r in latest.values():
        if r.status == "insufficient_data":
            attention.append({"kind": "data", "text": f"{r.task}: {r.why}"})
    est = sum(f.impact_dollars or 0 for f in finds)
    observed = sum(f.impact_dollars or 0 for f in finds if f.impact_basis == "observed")
    outcomes = [engine.data(c).get("outcome") for c in cases.values() if engine.data(c).get("outcome")]
    synth = bool(cons) and all(c.synthetic for c in cons)
    return {
        "workspace": ws, "industries": inds, "synthetic": synth,
        "health": {"systems": len(cons), "healthy": sum(1 for c in cons if c.health == "ok"), "records": sum(_records(db, org, c.id) for c in cons),
                   "last_sync": max((_iso(c.last_sync_at) for c in cons if getattr(c, "last_sync_at", None)), default=None),
                   "engine": wf.engine_status(db, org), "modes": {i: {"mode": p.mode, "paused": bool(p.paused)} for i, p in pol.items()}},
        "opportunities": {"count": len(finds), "estimated": round(est, 2), "observed": round(observed, 2),
                          "verified_findings": sum(1 for f in finds if f.status == "verified")},
        "impact": {"verified_savings": 0.0, "outcomes_verified": len(outcomes), "records_fixed": sum(o.get("fixed", 0) for o in outcomes),
                   "resolved": len(resolved), "note": "Savings count only when payment or cost records show them; none do yet."},
        "engineering": {"active": engineering, "stages": {s: stages.get(s, 0) for s in LIFECYCLE + ["requires_attention", "paused"]}},
        "models": {"production": sum(1 for r in models if r.status == "production"), "versions": len(models),
                   "training": sum(1 for r in runs if r.status == "running"), "last_run": modeling.run_view(runs[0]) if runs else None},
        "agents": {"active": sum(1 for a in agents if a.status == "active"), "total": len(agents)},
        "attention": attention[:12], "feed": feed_events(db, org, inds, 30), "map": relationship_map(db, org, inds),
    }


def _records(db: Session, org: str, cid: int) -> int:
    return db.query(m.OpsEntity).filter(m.OpsEntity.org_key == org, m.OpsEntity.connector_id == cid).count()


def relationship_map(db: Session, org: str, inds: List[str]) -> dict:
    """Systems -> processes -> discoveries -> solutions (models, rules) -> agents, from the stored rows."""
    cols = {"system": [], "process": [], "discovery": [], "solution": [], "agent": []}
    edges = []
    cons = [c for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)) if c.industry in inds]
    finds = _findings(db, org, inds, ("open", "accepted", "resolved"))
    agents = {a.template_key: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org)) if a.industry in inds}
    prod = {r.task: r for r in db.scalars(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.status == "production"))}
    for c in cons:
        cols["system"].append({"id": f"sys:{c.id}", "label": c.name, "sub": f"{c.kind} · {c.health}", "industry": c.industry})
    for ind in inds:
        ad = registry.get(ind)
        for s in ad.process_stages():
            cols["process"].append({"id": f"stage:{ind}:{s.key}", "label": s.label, "sub": getattr(ad, "departments", {}).get(s.key, ""), "industry": ind})
            for c in cons:
                if c.industry == ind and s.after is None:
                    edges.append({"s": f"sys:{c.id}", "t": f"stage:{ind}:{s.key}", "kind": "verified"})
        for ds in ad.datasets().values():
            p = prod.get(ds.task)
            cols["solution"].append({"id": f"model:{ds.task}", "label": ds.label, "sub": (f"{modeling.ARCH.get(p.kind, p.kind)} v{p.version}" if p else "no model in production"),
                                     "kind": "model", "live": bool(p), "industry": ind})
            if ds.stage:
                edges.append({"s": f"stage:{ind}:{ds.stage}", "t": f"model:{ds.task}", "kind": "verified" if p else "recommended"})
            for t in ds.templates:
                if t in agents:
                    edges.append({"s": f"model:{ds.task}", "t": f"agent:{t}", "kind": "verified" if p else "recommended"})
    for f in finds[:14]:
        ad = registry.get(f.industry)
        cols["discovery"].append({"id": f"find:{f.id}", "label": f.title, "sub": f"${f.impact_dollars:,.0f} {f.impact_basis}" if f.impact_dollars else f.status,
                                  "status": f.status, "state": f.state, "industry": f.industry, "finding": f.id})
        st = ad.finding_stage.get(f.rule)
        if st:
            edges.append({"s": f"stage:{f.industry}:{st}", "t": f"find:{f.id}", "kind": "verified" if f.status == "verified" else "inferred"})
        if f.agent_template:
            edges.append({"s": f"find:{f.id}", "t": f"agent:{f.agent_template}", "kind": "verified" if f.agent_template in agents else "recommended"})
            if not any(x["id"] == f"rule:{f.rule}" for x in cols["solution"]):
                cols["solution"].append({"id": f"rule:{f.rule}", "label": f.rule.replace("_", " "), "sub": "deterministic rule", "kind": "rule", "live": True, "industry": f.industry})
            edges.append({"s": f"rule:{f.rule}", "t": f"find:{f.id}", "kind": "verified"})
    for key in sorted({e["t"][6:] for e in edges if e["t"].startswith("agent:")}):
        a = agents.get(key)
        t = registry.all_templates().get(key)
        cols["agent"].append({"id": f"agent:{key}", "label": t.name if t else key, "sub": (f"{a.status} · v{a.version}" if a else "recommended"),
                              "live": bool(a and a.status == "active"), "agent": a.id if a else None})
    return {"columns": [{"key": k, "label": {"system": "Connected systems", "process": "Operational processes", "discovery": "Discoveries",
                                             "solution": "Models and rules", "agent": "Agents"}[k], "nodes": v} for k, v in cols.items()], "edges": edges}


# ── discovery ──────────────────────────────────────────────────────────────────────────────────────────────

def discovery_ranked(db: Session, org: str, ws: str = "", state: str = "live") -> dict:
    inds = industries(db, org, ws)
    base = wf.feed(db, org, state)
    rules_with_action = {r for n in inds for a in registry.get(n).actions() for r in a.rules}
    out = []
    for c in base["cases"]:
        f = c["finding"]
        if f.get("industry") not in inds:
            continue
        row = db.get(m.OpsFinding, f["id"])
        ad = registry.get(row.industry)
        st = ad.finding_stage.get(row.rule, "")
        c["life"] = life_stage(c["stage"], True)
        c["life_label"] = LIFE_LABEL.get(c["life"], c["life"])
        c["process"] = next((s.label for s in ad.process_stages() if s.key == st), "")
        c["department"] = getattr(ad, "departments", {}).get(st, "")
        c["rank"] = roi_rank(row, row.rule in rules_with_action)
        out.append(c)
    out.sort(key=lambda c: -c["rank"]["priority"])
    counts = Counter(c["life"] for c in out)
    return {"engine": base["engine"], "cases": out, "counts": dict(counts), "lifecycle": LIFECYCLE, "labels": LIFE_LABEL}


def investigation(db: Session, org: str, cid: int) -> Optional[dict]:
    d = wf.case_detail(db, org, cid)
    if d is None:
        return None
    f = db.get(m.OpsFinding, d["finding"]["id"])
    b = m.unseal(f.body)
    c = vw.Ctx(db, org, f.industry)
    ev = b.get("evidence", [])
    # historical trend: affected records per week, by the date the records carry
    weekly = Counter()
    for key in ev:
        et, _, ext = key.partition(":")
        attrs = c.g.get(et, ext) or {}
        when = next((str(v)[:10] for k, v in attrs.items() if isinstance(v, str) and k in ("dos", "submitted_at", "opened_at", "closed_at", "paid_at", "at") and v), "")
        if when:
            try:
                d0 = dt.date.fromisoformat(when)
                weekly[(d0 - dt.timedelta(days=d0.weekday())).isoformat()] += 1
            except ValueError:
                pass
    conc = vw._concentration(c, ev)
    d["trend"] = [{"week": k, "records": v} for k, v in sorted(weekly.items())]
    d["entities"] = [{"type": t, "value": v, "count": n, "of": tot} for t, v, n, tot in conc][:10]
    d["hypotheses"] = [{"text": b.get("cause", ""), "basis": "verified" if f.status == "verified" else "hypothesis"}] + \
                      [{"text": f"{n} of {tot} affected records share {t} = {v}", "basis": "correlation"} for t, v, n, tot in conc[:4] if tot and n / tot >= 0.5]
    d["intervention"] = b.get("intervention", "")
    d["rank"] = roi_rank(f, bool([a for a in registry.get(f.industry).actions() if f.rule in a.rules]))
    return d


# ── engineering ────────────────────────────────────────────────────────────────────────────────────────────

def engineering_sessions(db: Session, org: str, ws: str = "") -> dict:
    inds = industries(db, org, ws)
    cases = db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org).order_by(m.OpsCase.updated_at.desc())).all()
    fin = {f.id: f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    agents = {a.id: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    out = []
    for c in cases:
        f = fin.get(c.finding_id)
        if f is None or f.industry not in inds or f.state == "superseded":
            continue
        ag = agents.get(c.agent_id)
        plan = (engine.spec(ag).get("plan") or {}) if ag else {}
        pol = autonomy.get(db, org, f.industry)
        shown = engine.stage_shown(c, ag, pol)
        n_events = db.query(m.OpsLifecycleEvent).filter(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.case_id == c.id).count()
        out.append({"id": c.id, "type": "solution", "title": f.title, "industry": f.industry, "stage": shown, "life": life_stage(shown, c),
                    "life_label": LIFE_LABEL.get(life_stage(shown, c)), "waiting": c.waiting, "approach": plan.get("approach") or (ag.approach if ag else ""),
                    "agent": wf.agent_name(ag) if ag else "", "events": n_events, "simulated": bool(c.simulated),
                    "updated_at": _iso(c.updated_at), "created_at": _iso(c.created_at), "impact": f.impact_dollars, "finding": f.id})
    for r in db.scalars(select(m.OpsTrainingRun).where(m.OpsTrainingRun.org_key == org).order_by(m.OpsTrainingRun.id.desc()).limit(40)):
        if r.industry not in inds:
            continue
        ds = registry.get(r.industry).datasets().get(r.task)
        out.append({"id": f"run{r.id}", "type": "model", "title": ds.label if ds else r.task, "industry": r.industry, "stage": r.status,
                    "life": "resolved" if r.status == "done" else "engineering" if r.status == "running" else "requires_attention",
                    "life_label": {"done": "Promoted" if r.promoted else "Not promoted", "running": "Training", "insufficient_data": "Insufficient data",
                                   "failed": "Failed"}.get(r.status, r.status),
                    "approach": "ml", "agent": "", "events": len(json.loads(r.candidates or "[]")), "simulated": bool(r.synthetic),
                    "updated_at": _iso(r.finished_at or r.started_at), "created_at": _iso(r.started_at), "run": r.id, "task": r.task})
    active = [s for s in out if s["life"] in ("investigating", "engineering", "validating", "deploying")]
    return {"sessions": out, "active": len(active), "completed": sum(1 for s in out if s["life"] in ("monitoring", "resolved"))}


def _source(fn) -> str:
    try:
        return inspect.getsource(fn)
    except (OSError, TypeError):
        return ""


def engineering_session(db: Session, org: str, cid: int) -> Optional[dict]:
    d = wf.case_detail(db, org, cid)
    if d is None:
        return None
    c = db.get(m.OpsCase, cid)
    f = db.get(m.OpsFinding, c.finding_id)
    ad = registry.get(f.industry)
    ag = db.get(m.OpsAgent, c.agent_id) if c.agent_id else None
    sp = engine.spec(ag) if ag else {}
    plan = sp.get("plan") or {}
    rule_fn = next((fn for name, fn in ad.rules() if name == f.rule), None)
    acts = [a for a in ad.actions() if f.rule in a.rules]
    val = engine.data(c).get("validation") or {}
    impl = []
    if rule_fn is not None:
        impl.append({"kind": "detection rule", "name": f.rule, "language": "python", "code": _source(rule_fn)[:6000],
                     "note": "Finds the problem in the records; re-run on every sync and on a copy during validation."})
    for a in acts:
        steps = (val.get("plans") or {}).get(a.key) or []
        impl.append({"kind": "action", "name": a.label, "language": "python", "code": _source(a.plan)[:4000] if a.plan else "",
                     "note": f"{'Changes ' + a.table + ' in a connected system' if a.external else 'Runs inside Althais'}; {a.risk} risk; "
                             f"{'reversible' if a.reversible else 'not reversible'}; ceiling {a.ceiling}.",
                     "generated": [{"summary": s.get("summary", ""), "table": s.get("table", ""), "set": s.get("set", {})} for s in steps[:40]],
                     "generated_total": len(steps)})
    ds = modeling.dataset_for(f.industry, f.agent_template)
    runs = []
    if ds is not None:
        runs = [modeling.run_view(r) for r in db.scalars(select(m.OpsTrainingRun).where(m.OpsTrainingRun.org_key == org, m.OpsTrainingRun.task == ds.task)
                                                       .order_by(m.OpsTrainingRun.id.desc()).limit(10))]
    pol = autonomy.get(db, org, f.industry)
    jobs_ = db.scalars(select(m.OpsJob).where(m.OpsJob.org_key == org).order_by(m.OpsJob.id)).all()
    case_jobs = [{"kind": j.kind, "status": j.status, "attempts": j.attempts, "error": j.last_error, "created_at": _iso(j.created_at),
                  "finished_at": _iso(j.finished_at)} for j in jobs_ if (json.loads(j.payload or "{}") if isinstance(j.payload, str) else {}).get("case") == cid]
    return {**d, "title": f.title, "industry": f.industry, "objective": f"Resolve “{f.title}”" + (f": {m.unseal(f.body).get('intervention', '')}" if f.body else ""),
            "architecture": {"approach": plan.get("approach") or (ag.approach if ag else ""), "why": plan.get("approach_why", ""), "llm": plan.get("llm", ""),
                             "capabilities": plan.get("capabilities", []), "systems": plan.get("systems", {}), "criteria": plan.get("criteria", []),
                             "alternatives": _alternatives(plan, ds)},
            "implementation": impl, "dataset": ds and {"task": ds.task, "label": ds.label, "baseline": ds.baseline_label, "min_rows": ds.min_rows},
            "training": runs, "tests": val.get("results", []), "tested": val.get("tested", {}),
            "policy": {"mode": pol.mode, "paused": bool(pol.paused), "version": pol.version,
                       "decisions": [{"action": a["label"], "status": a["status"], "reason": a["reason"]} for a in d["actions"]]},
            "agent": {"id": ag.id, "name": wf.agent_name(ag), "version": ag.version, "status": ag.status, "artifacts": list(reversed(sp.get("artifacts", [])))[:20],
                      "validations": list(reversed(sp.get("validations", [])))[:10]} if ag else None,
            "jobs": case_jobs[-30:]}


def _alternatives(plan: dict, ds) -> List[dict]:
    ap = plan.get("approach", "")
    out = [{"option": "Deterministic rules", "chosen": ap == "rules", "why": "Exact, explainable, free to run; enough when the problem is defined by a rule."},
           {"option": "Specialized model", "chosen": ap == "ml",
            "why": (plan.get("approach_why") if ap == "ml" else ("No labelled dataset for this task." if ds is None else plan.get("approach_why", "")))},
           {"option": "Language model", "chosen": False, "why": plan.get("llm") or "No step needs free text."}]
    return out


# ── workflows ──────────────────────────────────────────────────────────────────────────────────────────────

def workflows(db: Session, org: str, ws: str = "") -> dict:
    inds = industries(db, org, ws)
    out = []
    agents = {a.template_key: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    acts_done = defaultdict(list)
    for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.status == "done")):
        acts_done[a.agent_id].append(a)
    prod = {r.task: r for r in db.scalars(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.status == "production"))}
    for ind in inds:
        c = vw.Ctx(db, org, ind)
        ad = c.ad
        stages = ad.process_stages()
        per_case = []
        for aid, attrs in c.g.entities(ad.process_anchor):
            per_case.append({s.key: s.resolve(c.g, aid, attrs) for s in stages})
        n0 = sum(1 for x in per_case if x.get(stages[0].key)) if stages else 0
        issues = Counter(ad.finding_stage.get(r.rule) for r, _ in c.findings)
        steps = []
        for s in stages:
            reached = sum(1 for x in per_case if x.get(s.key))
            w = []
            for x in per_case:
                if s.after and x.get(s.after) and x.get(s.key):
                    a, b = vw._ts(x[s.after]), vw._ts(x[s.key])
                    if a and b and b >= a:
                        w.append((b - a).total_seconds() / 3600)
            interventions = []
            for t in ad.agent_templates():
                if s.key in t.acts_at:
                    ag = agents.get(t.key)
                    done = acts_done.get(ag.id, []) if ag else []
                    interventions.append({"kind": "agent", "name": t.name, "status": ag.status if ag else "recommended", "actions_done": len(done),
                                          "first_action": _iso(min((a.executed_at for a in done if a.executed_at), default=None)), "agent_id": ag.id if ag else None,
                                          "human_approval": any(a.ceiling == "supervised" for a in ad.actions() if t.key in [f.agent_template for f, _ in c.findings if f.rule in a.rules])})
            for ds in ad.datasets().values():
                if ds.stage == s.key:
                    p = prod.get(ds.task)
                    interventions.append({"kind": "model", "name": ds.label, "status": "production" if p else "not in production",
                                          "detail": (f"{modeling.ARCH.get(p.kind, p.kind)} v{p.version}" if p else ""), "model_id": p.id if p else None})
            denied = s.key in ("denied", "nonconformance")
            steps.append({"key": s.key, "label": s.label, "after": s.after, "description": s.description, "department": getattr(ad, "departments", {}).get(s.key, ""),
                          "reached": reached, "share": round(reached / n0, 4) if n0 else 0.0, "exception": denied,
                          "median_h": round(statistics.median(w), 2) if w else None, "p90_h": round(sorted(w)[int(len(w) * 0.9) - 1], 2) if len(w) >= 10 else None,
                          "issues": issues.get(s.key, 0), "interventions": interventions,
                          "decision": sum(1 for x in stages if x.after == s.key) > 1})
        slow = max((x for x in steps if x["median_h"]), key=lambda x: x["median_h"], default=None)
        for x in steps:
            x["bottleneck"] = slow is not None and x["key"] == slow["key"]
        measured = []
        for x in steps:
            for iv in x["interventions"]:
                if iv["kind"] == "agent" and iv.get("first_action"):
                    since = sum(1 for cse in per_case if (cse.get(x["key"]) or "") >= iv["first_action"][:19])
                    measured.append({"step": x["label"], "intervention": iv["name"], "since": iv["first_action"], "cases_since": since,
                                     "result": "Not measurable yet: no new cases have reached this step since the agent started." if not since
                                     else f"{since} cases since the agent started; compare cycle time and exception rate as more arrive."})
        out.append({"industry": ind, "label": ad.label, "anchor": ad.process_anchor, "cases": len(per_case), "steps": steps, "measured": measured,
                    "synthetic": any(cn.synthetic for cn in c.connectors.values())})
    return {"workflows": out}


# ── impact ─────────────────────────────────────────────────────────────────────────────────────────────────

def impact(db: Session, org: str, ws: str = "") -> dict:
    inds = industries(db, org, ws)
    finds = _findings(db, org, inds, ("open", "accepted", "resolved", "dismissed"))
    fin = {f.id: f for f in finds}
    cases = {c.id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org)) if c.finding_id in fin}
    labels = {k: a.label for k, a in registry.all_actions().items()}
    rows, ms_actions = [], 0.0
    for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org).order_by(m.OpsAction.id)):
        c = cases.get(a.case_id)
        if c is None:
            continue
        f = fin[c.finding_id]
        res = m.unseal(a.result, {}) if a.result else {}
        ms_actions += float(res.get("ms") or 0)
        o = res.get("outcome") or (engine.data(c).get("outcome") if a.status == "done" else None)
        ad = registry.get(f.industry)
        rows.append({"action": a.id, "label": labels.get(a.action_key, a.action_key), "status": a.status, "finding": f.id, "problem": f.title,
                     "department": getattr(ad, "departments", {}).get(ad.finding_stage.get(f.rule, ""), ""), "industry": f.industry,
                     "estimated": f.impact_dollars, "basis": f.impact_basis, "simulated": bool(a.simulated),
                     "records_fixed": (o or {}).get("fixed"), "records_targeted": (o or {}).get("targeted"),
                     "verified_savings": 0.0, "attribution": _attribution(a, o), "executed_at": _iso(a.executed_at)})
    models = [r for r in db.scalars(select(m.OpsModel).where(m.OpsModel.org_key == org)) if r.industry in inds]
    train_ms = sum(float(json.loads(r.metrics or "{}").get("train_ms") or 0) for r in models)
    model_cost = train_ms / 1000 * modeling.CPU_USD_PER_SECOND
    action_cost = ms_actions / 1000 * modeling.CPU_USD_PER_SECOND
    est_open = sum(f.impact_dollars or 0 for f in finds if f.state in ("open", "accepted"))
    by_dept = defaultdict(lambda: {"estimated": 0.0, "problems": 0, "verified_savings": 0.0})
    weekly = defaultdict(float)
    for f in finds:
        if f.state == "dismissed":
            continue
        ad = registry.get(f.industry)
        dep = getattr(ad, "departments", {}).get(ad.finding_stage.get(f.rule, ""), "Other")
        by_dept[dep]["estimated"] += f.impact_dollars or 0
        by_dept[dep]["problems"] += 1
        if f.created_at:
            weekly[(f.created_at.date() - dt.timedelta(days=f.created_at.weekday())).isoformat()] += f.impact_dollars or 0
    outcomes = [engine.data(c).get("outcome") for c in cases.values() if engine.data(c).get("outcome")]
    fixed, targeted = sum(o.get("fixed", 0) for o in outcomes), sum(o.get("targeted", 0) for o in outcomes)
    cost = round(model_cost + action_cost, 6)
    return {
        "summary": {"verified_savings": 0.0, "verified_revenue_recovered": 0.0, "estimated_open": round(est_open, 2),
                    "labor_hours_saved": None, "labor_note": "Not measured: no time-tracking data is connected.",
                    "error_reduction": {"fixed": fixed, "targeted": targeted, "share": round(fixed / targeted, 4) if targeted else None,
                                        "simulated": all(r["simulated"] for r in rows) if rows else False},
                    "costs": {"model_training_usd": round(model_cost, 6), "agent_compute_usd": round(action_cost, 6), "total_usd": cost,
                              "basis": "in-process CPU time at the Cloud Run vCPU-second price; language-model calls aren't billed here"},
                    "net_roi_usd": round(0.0 - cost, 6)},
        "interventions": rows, "departments": [{"department": k, **v} for k, v in sorted(by_dept.items(), key=lambda kv: -kv[1]["estimated"])],
        "history": [{"week": k, "estimated_found": round(v, 2), "verified": 0.0} for k, v in sorted(weekly.items())],
        "rules": ["Verified savings count only when payment or cost records show money that would otherwise have been lost.",
                  "Estimated opportunities, simulated systems and corrected records are never counted as realized.",
                  "Observed: a change visible in the records. Attributed: observed, and the timing and records tie it to one intervention."],
    }


def _attribution(a: m.OpsAction, o: Optional[dict]) -> str:
    if a.status != "done":
        return "none: not executed"
    if a.simulated:
        return "observed in a SIMULATED system: not counted"
    if o and o.get("fixed"):
        return "attributed: the records the action changed no longer show the problem"
    return "pending: waiting for new records"


# ── integrations ───────────────────────────────────────────────────────────────────────────────────────────

CATALOG = [
    {"key": "csv", "name": "CSV upload", "group": "Files", "status": "available", "kind": "csv", "auth": "none", "sync": "full and incremental (cursor column)"},
    {"key": "excel", "name": "Excel workbook", "group": "Files", "status": "available", "kind": "excel", "auth": "none", "sync": "each sheet becomes a table"},
    {"key": "rest", "name": "REST API", "group": "APIs", "status": "available", "kind": "rest", "auth": "bearer token or API key (from an environment variable)",
     "sync": "incremental by cursor field, paginated"},
    {"key": "webhook", "name": "Webhook", "group": "APIs", "status": "available", "kind": "webhook", "auth": "HMAC-SHA256 signature", "sync": "push, as events happen"},
    {"key": "postgres", "name": "PostgreSQL", "group": "Databases", "status": "available", "kind": "database", "auth": "connection string in an environment variable",
     "sync": "read-only session, incremental by cursor column"},
    {"key": "mysql", "name": "MySQL", "group": "Databases", "status": "planned", "why": "needs the pymysql driver and a read-only session test"},
    {"key": "mssql", "name": "Microsoft SQL Server", "group": "Databases", "status": "planned", "why": "needs an ODBC driver (pyodbc) in the image"},
    {"key": "fhir", "name": "FHIR R4", "group": "Healthcare", "status": "planned", "why": "Encounter/Claim/ExplanationOfBenefit mapping to the healthcare adapter"},
    {"key": "emr", "name": "EMR (Epic, athenahealth, eCW)", "group": "Healthcare", "status": "planned", "why": "vendor API credentials and certification"},
    {"key": "erp", "name": "ERP (SAP, NetSuite, Oracle)", "group": "Enterprise", "status": "planned", "why": "vendor API connector"},
    {"key": "mes", "name": "Manufacturing execution system", "group": "Manufacturing", "status": "planned", "why": "vendor API connector"},
    {"key": "qms", "name": "Quality management system", "group": "Manufacturing", "status": "planned", "why": "vendor API connector; webhook works today"},
]


def integrations(db: Session, org: str, ws: str = "") -> dict:
    inds = industries(db, org, ws)
    rows = [c for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org).order_by(m.OpsConnector.id)) if not ws or c.industry in inds]
    runs = defaultdict(list)
    for r in db.scalars(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == org).order_by(m.OpsSyncRun.id.desc()).limit(200)):
        runs[r.connector_id].append(r)
    conns = []
    for c in rows:
        cfg = m.unseal(c.config) or {}
        tables = cfg.get("tables") or {}
        schema = []
        for t, body in tables.items():
            cols = []
            if isinstance(body, str):
                cols = (body.lstrip("﻿").splitlines() or [""])[0].split(",")
            elif isinstance(body, list):
                cols = body
            mapped = registry.get(c.industry).tables.get(t, []) if c.industry in registry.names() else []
            schema.append({"table": t, "columns": cols, "mapped": [x for x in cols if x in mapped], "unmapped": [x for x in cols if x not in mapped and x != "synthetic"],
                           "rows": max(0, len(body.splitlines()) - 1) if isinstance(body, str) else None})
        conns.append({"id": c.id, "name": c.name, "kind": c.kind, "industry": c.industry, "access": c.access, "health": c.health,
                      "synthetic": bool(c.synthetic), "simulated": bool(c.simulated), "schema": schema, "cursor_fields": cfg.get("cursor_fields") or {},
                      "permissions": ["read"] + (["write (sandbox)"] if c.simulated else []),
                      "history": [{"id": r.id, "status": r.status, "created": getattr(r, "created", 0), "updated": getattr(r, "updated", 0),
                                   "rejected": getattr(r, "rejected", 0), "error": getattr(r, "error", ""), "started_at": _iso(getattr(r, "started_at", None)),
                                   "finished_at": _iso(getattr(r, "finished_at", None))} for r in runs.get(c.id, [])[:10]]})
    return {"connectors": conns, "catalog": CATALOG, "industries": {n: registry.get(n).label for n in registry.names()}}


# ── governance ─────────────────────────────────────────────────────────────────────────────────────────────

ROLES = [{"role": "viewer", "can": "Home and what each agent is doing. No findings, dollars or approvals. Front desk and providers also get the clinic tools."},
         {"role": "biller", "can": "Read every page, Ask Althais, approve or decline changes, pause agents, report incorrect findings."},
         {"role": "admin", "can": "Everything, plus connect systems, set execution policy, pause/resume, roll back changes."}]


def governance(db: Session, org: str, ws: str = "") -> dict:
    import agent_loop as al
    pol = autonomy.view(db, org, ws or None)
    here = industries(db, org, ws) or ["healthcare"]          # a clinic isn't shown factory actions
    known = {a.key for i in here if i in registry.names() for a in registry.get(i).actions()}
    pol["actions"] = [a for a in pol["actions"] if a["key"] in known or a["grant"].get("allowed")]
    rows = db.scalars(select(al.AgentAudit).where(al.AgentAudit.org_key == org).order_by(al.AgentAudit.id.desc()).limit(80)).all()
    audit = [{"id": r.id, "at": _iso(r.at), "actor": r.actor, "action": r.action, "detail": r.detail, "model": getattr(r, "model", ""),
              "hash": (getattr(r, "hash", "") or "")[:12]} for r in rows if r.action.startswith(("ops_", "agent_"))]
    risk = Counter((a["risk"], a["external"]) for a in pol["actions"])
    return {"policy": pol, "audit": audit, "roles": ROLES,
            "risk_classes": [{"risk": r, "external": e, "actions": n} for (r, e), n in sorted(risk.items())],
            "model_requirements": {"min_precision": modeling.MIN_PRECISION, "min_f1": modeling.MIN_F1, "margin": modeling.PROMOTE_MARGIN,
                                   "regression_tolerance": modeling.REGRESSION_TOLERANCE, "min_test": modeling.MIN_TEST, "forecast_gain": modeling.FORECAST_GAIN},
            "boundaries": ["Agents can never change these settings: only a signed-in admin can, and every change is logged.",
                           "Claim changes always need a person (the healthcare ceiling), whatever the mode.",
                           "An action validation couldn't test offline always waits for a person.",
                           "Two failed outcomes in an agent's last five suspend it until a person looks.",
                           "The emergency stop halts all execution in the organization or one workspace."]}
