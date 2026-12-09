"""The autonomous lifecycle: Discover -> Investigate -> Develop -> Validate -> Deploy -> Execute -> Learn.

Each step is a persistent job (jobs.py) run by the background worker (main.py's _ops_engine loop, or run_until_idle in
tests and the demo). Every stage change and action is written to ops_lifecycle_events and the hash-chained audit log; the
Discovery feed, the agents' chat messages and the activity timeline are read from those rows and nothing else.

    discover     discovery.run over every connected industry, then a case for each new finding
    investigate  systems and workflow affected, evidence, impact. In observe mode the case rests here.
    develop      reuse or create the template's agent; development.plan picks capabilities, systems, approach, criteria
    train        when the approach is ml: modeling.train (benchmark + promotion gate). Never promotes past the gate.
    validate     coverage, a dry run on a copy of the records, reversibility, held-out precision
    deploy       the agent goes active; each planned action is authorized by autonomy.decide: run, ask, or block
    execute      re-authorized at run time (pause, limits), applied once (idempotency key), before-image kept
    verify       re-sync the system, re-run discovery: is the problem gone for the records the action touched?
    learn        outcomes and corrections per agent; suspend an agent whose changes keep failing; retrain when due

Display stages (Discovery cards) come from the case's stage plus the agent's and org's state (paused, suspended,
improving), so a card never shows a stage the backend isn't in.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al
from opsintel import autonomy, development, discovery, execution, ingest, jobs, modeling, registry
from opsintel import graph as gr
from opsintel import models as m

STAGES = ("investigating", "developing", "training", "validating", "deploying", "active", "monitoring", "improving",
          "resolved", "requires_attention", "paused")
TRANSITIONS: Dict[str, tuple] = {
    "investigating": ("developing", "requires_attention", "resolved"),
    "developing": ("training", "validating", "investigating", "requires_attention", "resolved"),
    "training": ("validating", "requires_attention", "resolved"),
    "validating": ("deploying", "requires_attention", "investigating", "resolved"),
    "deploying": ("active", "requires_attention", "monitoring", "resolved"),
    "active": ("monitoring", "resolved", "requires_attention"),
    "monitoring": ("resolved", "active", "requires_attention", "investigating"),
    "requires_attention": ("investigating", "developing", "validating", "deploying", "active", "monitoring", "resolved"),
    "resolved": ("investigating",),
}
LIVE = ("open", "accepted")
OBSERVE_WAIT = "Observe mode: Althais investigates but doesn't develop agents or change anything. An admin can change this in Permissions."
DISCOVER_EVERY_H = 6
SUSPEND_WINDOW, SUSPEND_FAILURES = 5, 2
MIN_HELDOUT = 20                     # fewer held-out records than this and validation doesn't judge precision


class IllegalStage(ValueError):
    pass


# ── records ────────────────────────────────────────────────────────────────────────────────────────────────

def event(db: Session, org: str, name: str, *, case: Optional[m.OpsCase] = None, agent_id: int = 0, action_id: int = 0,
          detail: str = "", actor: str = "engine", simulated: Optional[int] = None) -> m.OpsLifecycleEvent:
    sim = simulated if simulated is not None else (case.simulated if case else 0)
    e = m.OpsLifecycleEvent(org_key=org, case_id=case.id if case else 0, agent_id=agent_id or (case.agent_id if case else 0),
                            action_id=action_id, event=name, actor=actor[:255], detail=detail[:500], simulated=int(bool(sim)))
    db.add(e)
    al.audit(db, org, actor, f"ops_{name}"[:48], detail=(f"case {case.id}: " if case else "") + detail[:200])
    db.flush()
    return e


def data(case: m.OpsCase) -> dict:
    return m.unseal(case.data, {}) if case.data else {}


def put(case: m.OpsCase, **kw) -> dict:
    d = data(case)
    d.update(kw)
    case.data = m.seal(d)
    return d


def move(db: Session, case: m.OpsCase, stage: str, *, waiting: str = "", detail: str = "", actor: str = "engine") -> m.OpsCase:
    if stage not in STAGES:
        raise IllegalStage(stage)
    if stage != case.stage and stage not in TRANSITIONS.get(case.stage, ()):
        raise IllegalStage(f"A case can't go from {case.stage} to {stage}.")
    old = case.stage
    case.stage, case.waiting = stage, waiting[:255]
    if stage != old:
        event(db, case.org_key, stage, case=case, actor=actor, detail=detail or waiting)
    return case


def _round(case: m.OpsCase) -> int:
    return int(data(case).get("round", 0))


def _finding(db: Session, org: str, fid: int) -> Optional[m.OpsFinding]:
    return db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == fid))


def _case(db: Session, org: str, cid: int) -> Optional[m.OpsCase]:
    return db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.id == cid))


def _agent(db: Session, org: str, aid: int) -> Optional[m.OpsAgent]:
    return db.scalar(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.id == aid)) if aid else None


def _simulated(db: Session, org: str, industry: str) -> int:
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.industry == industry)).all()
    return int(bool(cons) and all(c.simulated or c.synthetic for c in cons))


def spec(agent: m.OpsAgent) -> dict:
    return m.unseal(agent.spec, {}) if agent.spec else {}


def put_spec(agent: m.OpsAgent, **kw) -> dict:
    s = spec(agent)
    s.update(kw)
    agent.spec = m.seal(s)
    return s


# ── discover ───────────────────────────────────────────────────────────────────────────────────────────────

def on_findings(db: Session, org: str) -> int:
    """A case for every live finding without one; a case whose problem came back starts over."""
    cases = {c.finding_id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
    n = 0
    for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org)):
        c = cases.get(f.id)
        if f.state in LIVE and c is None:
            c = m.OpsCase(org_key=org, finding_id=f.id, stage="investigating", simulated=_simulated(db, org, f.industry), data=m.seal({"round": 0}))
            db.add(c)
            db.flush()
            event(db, org, "discovered", case=c, detail=f"#{f.id} {f.rule}: {f.frequency} records, {f.status}")
            jobs.enqueue(db, org, "investigate", {"case": c.id}, key=f"investigate:{c.id}:0")
            n += 1
        elif f.state in LIVE and c is not None and c.stage == "resolved":
            r = _round(c) + 1
            put(c, round=r)
            move(db, c, "investigating", detail=f"#{f.id} appears in the records again")
            jobs.enqueue(db, org, "investigate", {"case": c.id}, key=f"investigate:{c.id}:{r}")
        elif f.state == "superseded" and c is not None and c.stage in ("investigating", "developing", "training", "validating", "deploying"):
            move(db, c, "resolved", detail=f"#{f.id} no longer appears in the records (not through an Althais action)")
    db.flush()
    return n


@jobs.handler("discover")
def h_discover(db: Session, org: str, p: dict) -> None:
    discovery.run(db, org, "engine")
    on_findings(db, org)
    jobs.enqueue(db, org, "discovery_agent", {"trigger": "new data"}, key=f"agent:discover:{m.now():%Y%m%d%H%M%S%f}")


# ── investigate ────────────────────────────────────────────────────────────────────────────────────────────

@jobs.handler("investigate")
def h_investigate(db: Session, org: str, p: dict) -> None:
    case = _case(db, org, p["case"])
    f = _finding(db, org, case.finding_id) if case else None
    if f is None or f.state not in LIVE or case.stage != "investigating":
        return
    b = m.unseal(f.body)
    ad = registry.get(f.industry)
    g = gr.load(db, org, f.industry)
    names = {c.id: c.name for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org))}
    systems = sorted({names.get(g.provenance.get(tuple(k.split(":", 1)), {}).get("connector_id"), "") for k in b.get("evidence", [])} - {""})
    stage_key = ad.finding_stage.get(f.rule, "")
    workflow = next((s.label for s in ad.process_stages() if s.key == stage_key), "")
    put(case, investigation={"systems": systems, "workflow": workflow, "evidence": len(b.get("evidence", [])), "cause": b.get("cause", ""),
                             "impact": f.impact_dollars, "basis": f.impact_basis, "status": f.status})
    event(db, org, "investigated", case=case, detail=f"#{f.id}: {len(b.get('evidence', []))} records from {', '.join(systems) or 'connected systems'}"
                                                     + (f"; workflow step: {workflow}" if workflow else ""))
    if autonomy.get(db, org, f.industry).mode == "observe":
        case.waiting = OBSERVE_WAIT
        return
    if f.agent_template not in registry.all_templates():
        move(db, case, "requires_attention", waiting=f"No agent covers “{f.rule}” yet; the evidence is ready for a person.")
        return
    move(db, case, "developing")
    jobs.enqueue(db, org, "develop", {"case": case.id}, key=f"develop:{case.id}:{_round(case)}")


# ── develop ────────────────────────────────────────────────────────────────────────────────────────────────

@jobs.handler("develop")
def h_develop(db: Session, org: str, p: dict) -> None:
    case = _case(db, org, p["case"])
    f = _finding(db, org, case.finding_id) if case else None
    if f is None or f.state not in LIVE or case.stage != "developing":
        return
    if autonomy.get(db, org, f.industry).mode == "observe":
        move(db, case, "investigating", waiting=OBSERVE_WAIT)
        return
    b = m.unseal(f.body)
    agent = db.scalar(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.template_key == f.agent_template))
    s = development.plan(db, org, f, b, agent)
    if agent is None:
        agent = m.OpsAgent(org_key=org, template_key=f.agent_template, industry=f.industry, status="developing", approach=s["approach"])
        db.add(agent)
        db.flush()
        event(db, org, "agent_created", case=case, agent_id=agent.id, detail=f"{s['name']} v1 for #{f.id}")
    else:
        event(db, org, "agent_reused", case=case, agent_id=agent.id, detail=f"{s['name']} v{agent.version} reused for #{f.id}")
    put_spec(agent, plan=s)
    agent.approach = s["approach"]
    case.agent_id = agent.id
    how = "train a specialized model and keep it only if it beats the rule" if s["approach"] == "ml" else "deterministic rules"
    event(db, org, "developing_plan", case=case, agent_id=agent.id, detail=f"#{f.id}: Approach: {how}. {s['approach_why']}")
    task = s.get("train_task")
    if task and not db.scalar(select(m.OpsModel.id).where(m.OpsModel.org_key == org, m.OpsModel.task == task).limit(1)):
        if agent.status not in ("active", "paused", "suspended"):
            agent.status = "training"
        move(db, case, "training", detail=f"Training a candidate model for {task}")
        jobs.enqueue(db, org, "train", {"case": case.id, "agent": agent.id, "task": task}, key=f"train:{agent.id}:{task}:first")
        return
    if agent.status not in ("active", "paused", "suspended"):
        agent.status = "validating"
    move(db, case, "validating")
    jobs.enqueue(db, org, "validate", {"case": case.id}, key=f"validate:{case.id}:{_round(case)}")


@jobs.handler("train")
def h_train(db: Session, org: str, p: dict) -> None:
    agent = _agent(db, org, p["agent"])
    if agent is None:
        return
    res = modeling.train(db, org, agent.industry, p["task"], reason=p.get("reason", ""))
    name = "model_promoted" if res["promoted"] else ("model_rejected" if res["trained"] else "model_skipped")
    if res["promoted"]:
        agent.model_id = res["model"]["id"]
        agent.version += 1
    if res["trained"]:
        put_spec(agent, last_training={"model": res["model"]["id"], "version": res["model"]["version"], "promoted": res["promoted"], "why": res["why"]})
    event(db, org, name, agent_id=agent.id, detail=(f"{p['task']} v{res['model']['version']}: " if res["model"] else f"{p['task']}: ") + res["why"],
          simulated=_simulated(db, org, agent.industry))
    if agent.status in ("improving", "training"):
        agent.status = "active" if agent.status == "improving" else "validating"
    case = _case(db, org, p["case"]) if p.get("case") else None
    if case is not None and case.stage == "training":
        move(db, case, "validating")
        jobs.enqueue(db, org, "validate", {"case": case.id}, key=f"validate:{case.id}:{_round(case)}")


@jobs.handler("model_opportunity")
def h_model_opportunity(db: Session, org: str, p: dict) -> None:
    """A dataset the industry offers that no agent uses yet (a forecast, a prediction): train it when the data has
    grown since the last run. The result is recorded either way, including 'insufficient data'."""
    ind, task = p["industry"], p["task"]
    if autonomy.get(db, org, ind).mode == "observe":
        return
    n = modeling.labelled_rows(db, org, ind, task)
    last = db.scalar(select(m.OpsTrainingRun).where(m.OpsTrainingRun.org_key == org, m.OpsTrainingRun.task == task)
                     .order_by(m.OpsTrainingRun.id.desc()).limit(1))
    if last is not None and json.loads(last.dataset or "{}").get("rows") == n and last.status != "failed":
        return                                                    # nothing new to learn from
    res = modeling.train(db, org, ind, task, reason="model opportunity: new records" if last else "model opportunity")
    name = "model_promoted" if res["promoted"] else ("model_rejected" if res["trained"] else "model_skipped")
    event(db, org, name, detail=f"{task}" + (f" v{res['model']['version']}" if res["model"] else "") + f": {res['why']}",
          simulated=_simulated(db, org, ind))


# ── validate ───────────────────────────────────────────────────────────────────────────────────────────────

def _covered(steps: List[dict], evidence: set) -> set:
    out = set()
    for s in steps:
        ev = s.get("evidence") or []
        out |= set(ev if isinstance(ev, list) else [ev]) & evidence
    return out


def _dry_run(db: Session, org: str, f: m.OpsFinding, steps: List[dict]) -> dict:
    rows = execution.source_rows(db, org, f.industry)
    if rows is None:
        return {"tested": False, "why": "These systems' source rows aren't available offline, so the change can't be tried on a copy."}
    ad = registry.get(f.industry)
    before = gr.from_records(org, f.industry, ad.normalize(rows)[0])
    after = gr.from_records(org, f.industry, ad.normalize(execution.apply_rows(rows, steps))[0])
    b0, b1 = discovery.find(before), discovery.find(after)
    targeted = _covered(steps, set(m.unseal(f.body).get("evidence", [])))
    still = {k for x in b1 if x.rule == f.rule for k in x.evidence}
    fixed = len(targeted - still) / len(targeted) if targeted else 0.0
    prior = {}
    for x in b0:
        prior.setdefault(x.rule, set()).update(x.evidence)
    new = [x.title for x in b1 if not set(x.evidence) <= prior.get(x.rule, set())]
    return {"tested": True, "fixed_share": round(fixed, 3), "targeted": len(targeted), "new_problems": new[:5]}


@jobs.handler("validate")
def h_validate(db: Session, org: str, p: dict) -> None:
    case = _case(db, org, p["case"])
    f = _finding(db, org, case.finding_id) if case else None
    if f is None or f.state not in LIVE or case.stage != "validating":
        return
    agent = _agent(db, org, case.agent_id)
    b = m.unseal(f.body)
    g = gr.load(db, org, f.industry)
    acts = development.actions_for(f.industry, f.rule)
    evidence = set(b.get("evidence", []))
    plans = {a.key: a.plan(b, g) for a in acts}
    plans = {k: v for k, v in plans.items() if v}
    results, tested = [], {}
    if plans:
        cov = len(set().union(*[_covered(s, evidence) for s in plans.values()])) / max(1, len(evidence))
        results.append({"key": "coverage", "ok": cov >= development.COVERAGE_MIN, "value": round(cov, 3),
                        "label": f"Actions address {cov:.0%} of the {len(evidence)} affected records"})
    for a in acts:
        if a.key not in plans:
            continue
        if a.external and a.outcome == "immediate":
            r = _dry_run(db, org, f, plans[a.key])
            tested[a.key] = r["tested"]
            if r["tested"]:
                ok = r["fixed_share"] >= development.RESOLVE_MIN and not r["new_problems"]
                results.append({"key": "dry_run", "ok": ok, "value": r["fixed_share"],
                                "label": f"Dry run on a copy: {r['fixed_share']:.0%} of the targeted records fixed" + (f"; new problems: {', '.join(r['new_problems'])}" if r["new_problems"] else "; no new problems")})
            else:
                results.append({"key": "dry_run", "ok": None, "value": None, "label": r["why"] + " A person approves it."})
        else:
            tested[a.key] = not a.external      # internal actions change nothing outside Althais; delayed external ones can't be dry-run
        if a.external:
            results.append({"key": "reversible", "ok": a.reversible, "value": a.reversible, "label": f"{a.label}: " + ("can be rolled back" if a.reversible else "can't be rolled back")})
    ds = modeling.dataset_for(f.industry, f.agent_template)
    if ds is not None:
        name, met = modeling.incumbent_metrics(db, org, f.industry, ds.task)
        if met.get("n", 0) < MIN_HELDOUT:            # a precision measured on a handful of records says nothing either way
            results.append({"key": "precision", "ok": None, "value": met.get("precision"),
                            "label": f"{name}: only {met.get('n', 0)} held-out records, too few to measure precision (needs {MIN_HELDOUT}); a person approves"})
        else:
            results.append({"key": "precision", "ok": met.get("precision", 0) >= development.PRECISION_MIN, "value": met.get("precision"),
                            "label": f"{name}: precision {met.get('precision', 0):.2f}, recall {met.get('recall', 0):.2f} on {met.get('n', 0)} held-out records"})
    passed = all(r["ok"] is not False for r in results)
    put(case, validation={"results": results, "tested": tested, "plans": plans, "at": m.now().isoformat()})
    if agent is not None:
        hist = spec(agent).get("validations", [])[-19:]
        put_spec(agent, validations=hist + [{"case": case.id, "passed": passed and bool(plans), "at": m.now().isoformat()}])
    if not plans:
        event(db, org, "validation_failed", case=case, detail=f"#{f.id}: no action applies to these records")
        move(db, case, "requires_attention", waiting="No intervention is defined for this problem's records yet; the evidence is ready for a person.")
        return
    if not passed:
        bad = "; ".join(r["label"] for r in results if r["ok"] is False)
        event(db, org, "validation_failed", case=case, detail=f"#{f.id}: {bad}")
        move(db, case, "requires_attention", waiting=f"Validation failed: {bad}")
        return
    event(db, org, "validated", case=case, detail=f"#{f.id}: " + "; ".join(r["label"] for r in results))
    if agent is not None and agent.status in ("developing", "validating", "training"):
        agent.status = "ready"
    move(db, case, "deploying")
    jobs.enqueue(db, org, "deploy", {"case": case.id}, key=f"deploy:{case.id}:{_round(case)}")


# ── deploy ─────────────────────────────────────────────────────────────────────────────────────────────────

def _idem(case: m.OpsCase, key: str, steps: List[dict]) -> str:
    return f"{case.id}:{key}:" + hashlib.sha256(json.dumps(steps, sort_keys=True, default=str).encode()).hexdigest()[:20]


def _settle(db: Session, case: m.OpsCase) -> None:
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == case.org_key, m.OpsAction.case_id == case.id)).all()
    waiting = [a for a in acts if a.status == "awaiting_approval"]
    blocked = [a for a in acts if a.status == "blocked"]
    moving = [a for a in acts if a.status in ("planned", "approved", "executing")]
    if moving:
        if case.stage != "active":
            move(db, case, "active")
    elif waiting:
        move(db, case, "requires_attention", waiting=f"{len(waiting)} change{'s' if len(waiting) != 1 else ''} waiting for approval: {waiting[0].reason}")
    elif blocked:
        move(db, case, "requires_attention", waiting=blocked[0].reason)


@jobs.handler("deploy")
def h_deploy(db: Session, org: str, p: dict) -> None:
    case = _case(db, org, p["case"])
    f = _finding(db, org, case.finding_id) if case else None
    if f is None or f.state not in LIVE or case.stage != "deploying":
        return
    agent = _agent(db, org, case.agent_id)
    pol = autonomy.get(db, org, agent.industry)
    if agent.status in ("paused", "suspended"):
        raise jobs.Defer(900, f"agent {agent.status}")
    if agent.status != "active":
        agent.status = "active"
        event(db, org, "agent_activated", case=case, agent_id=agent.id, detail=f"v{agent.version}, under policy v{pol.version} ({pol.mode})")
    val = data(case).get("validation", {})
    known = registry.all_actions()
    for key, steps in (val.get("plans") or {}).items():
        a = known.get(key)
        idem = _idem(case, key, steps)
        if a is None or db.scalar(select(m.OpsAction.id).where(m.OpsAction.org_key == org, m.OpsAction.idempotency_key == idem)):
            continue
        dollars = round(sum(float(s.get("dollars") or 0) for s in steps), 2)
        conn, why = (execution.channel_for(db, org, f.industry, a.table) if a.external else (None, ""))
        verdict, reason = _authorize(db, org, a, conn, dollars, tested=bool((val.get("tested") or {}).get(key)))
        if why:
            status, reason = "blocked", why
        else:
            status = {"execute": "planned", "approval": "awaiting_approval", "block": "blocked"}[verdict]
        row = m.OpsAction(org_key=org, case_id=case.id, agent_id=agent.id, action_key=key, risk=a.risk, external=int(a.external),
                          connector_id=conn.id if conn else 0, status=status, reason=reason[:500], dollars=dollars, idempotency_key=idem,
                          steps=m.seal(steps), simulated=int(bool(conn and conn.simulated)))
        db.add(row)
        db.flush()
        event(db, org, {"planned": "action_planned", "awaiting_approval": "awaiting_approval", "blocked": "action_blocked"}[status],
              case=case, agent_id=agent.id, action_id=row.id, detail=f"{a.label}: {len(steps)} step{'s' if len(steps) != 1 else ''}. {reason}")
        if status == "planned":
            jobs.enqueue(db, org, "execute", {"action": row.id}, key=f"execute:{row.id}")
        elif status == "awaiting_approval":
            from opsintel import pwa
            if pwa.wants_push(a.risk):
                pwa.queue(db, org, "approval", f"a{row.id}")               # push after commit; no details in it
    _settle(db, case)


def _authorize(db: Session, org: str, a, conn: Optional[m.OpsConnector], dollars: float, *, tested: bool):
    """autonomy.decide, unless the action goes through an adapter's write channel, which says itself what needs a person."""
    ch = execution.channel_of(conn, a.table) if (a.external and conn is not None) else None
    if ch is not None:
        return ch.authorize(db, org, a, autonomy.get(db, org))
    return autonomy.decide(db, org, a, dollars, tested=tested)


# ── execute ────────────────────────────────────────────────────────────────────────────────────────────────

def _action(db: Session, org: str, aid: int) -> Optional[m.OpsAction]:
    return db.scalar(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.id == aid))


@jobs.handler("execute")
def h_execute(db: Session, org: str, p: dict) -> None:
    act = _action(db, org, p["action"])
    if act is None or act.status not in ("planned", "approved"):
        return                                                    # already done, declined or rolled back: never twice
    agent = _agent(db, org, act.agent_id)
    pol = autonomy.get(db, org, agent.industry if agent else None)
    if pol.paused:
        raise jobs.Defer(300, "organization or workspace paused")
    if agent is None or agent.status in ("paused", "suspended"):
        raise jobs.Defer(600, "agent paused")
    case = _case(db, org, act.case_id)
    a = registry.all_actions().get(act.action_key)
    steps = m.unseal(act.steps, [])
    if pol.mode == "observe":
        act.status, act.reason = "blocked", "Observe mode: Althais doesn't change anything."
        event(db, org, "action_blocked", case=case, action_id=act.id, detail=act.reason)
        _settle(db, case)
        return
    conn = db.get(m.OpsConnector, act.connector_id) if act.connector_id else None
    if act.status == "planned":                                   # authorized again now: the policy may have changed
        tested = bool((data(case).get("validation", {}).get("tested") or {}).get(act.action_key))
        verdict, reason = _authorize(db, org, a, conn, act.dollars, tested=tested)
        if verdict != "execute":
            act.status, act.reason = ("awaiting_approval" if verdict == "approval" else "blocked"), reason
            event(db, org, "awaiting_approval" if verdict == "approval" else "action_blocked", case=case, action_id=act.id, detail=f"{a.label}: {reason}")
            _settle(db, case)
            return
    t0 = time.perf_counter()
    ch = execution.channel_of(conn, a.table) if (a.external and conn is not None and conn.org_key == org) else None
    if ch is not None:                                            # an adapter's own write channel (execution.CHANNELS)
        res = ch.execute(db, org, act, case, steps)
        act.status, act.executed_at = "done", m.now()
        act.result = m.seal({"applied": res["applied"], "steps": len(steps), "ms": round((time.perf_counter() - t0) * 1000, 2),
                             "summaries": [s.get("summary", "") for s in steps][:50], "channel": ch.name, **(res.get("result") or {})})
        event(db, org, "action_executed", case=case, agent_id=act.agent_id, action_id=act.id, actor=f"agent:{agent.template_key}",
              detail=f"{a.label}: {res['applied']} of {len(steps)} {res.get('where') or 'handed to ' + ch.label}", simulated=act.simulated)
        if case.stage == "active":
            move(db, case, "monitoring", waiting=res.get("waiting") or "")
        return
    if a.external:
        if conn is None or conn.org_key != org or not conn.simulated:
            act.status, act.reason = "blocked", "No write channel for this system."
            event(db, org, "action_blocked", case=case, action_id=act.id, detail=act.reason)
            _settle(db, case)
            return
        befores = execution.apply_sandbox(conn, steps)
        act.before = m.seal(befores)
        applied = sum(1 for x in befores if x is not None)
        where = f" in {conn.name} (SIMULATED system)"
    else:
        arts = spec(agent).get("artifacts", [])
        for s in steps:
            arts.append({"action": act.id, "case": act.case_id, **s.get("artifact", {}), "at": m.now().isoformat()})
        put_spec(agent, artifacts=arts[-200:])
        applied, where = len(steps), " in the agent's own rule set (inside Althais)"
    ms = round((time.perf_counter() - t0) * 1000, 2)
    act.status, act.executed_at = "done", m.now()
    act.result = m.seal({"applied": applied, "steps": len(steps), "ms": ms, "summaries": [s.get("summary", "") for s in steps][:50]})
    event(db, org, "action_executed", case=case, agent_id=act.agent_id, action_id=act.id, actor=f"agent:{agent.template_key}",
          detail=f"{a.label}: {applied} of {len(steps)} applied{where}", simulated=act.simulated)
    if a.external and a.outcome == "immediate":
        jobs.enqueue(db, org, "verify", {"action": act.id}, key=f"verify:{act.id}")
    elif case.stage == "active":
        move(db, case, "monitoring", waiting=("The changes are in place. Whether they worked shows when new records arrive (for claims, the payer's response)."
                                               if a.external else "In place inside Althais. Its effect shows as new records arrive."))


# ── verify and learn ───────────────────────────────────────────────────────────────────────────────────────

def _resync(db: Session, org: str, conn: m.OpsConnector) -> m.OpsSyncRun:
    run = ingest.sync(db, org, conn, "engine")
    discovery.run(db, org, "engine")
    return run


@jobs.handler("verify")
def h_verify(db: Session, org: str, p: dict) -> None:
    act = _action(db, org, p["action"])
    if act is None or act.status != "done":
        return
    conn = db.get(m.OpsConnector, act.connector_id)
    case = _case(db, org, act.case_id)
    f = _finding(db, org, case.finding_id)
    run = _resync(db, org, conn)
    steps = m.unseal(act.steps, [])
    targeted = _covered(steps, set(m.unseal(f.body).get("evidence", [])))
    rule = dict(registry.get(f.industry).rules())[f.rule]
    still = {k for x in rule(gr.load(db, org, f.industry)) for k in x.evidence}
    fixed = targeted - still
    res = m.unseal(act.result, {})
    res["outcome"] = {"targeted": len(targeted), "fixed": len(fixed), "sync_run": run.id, "at": m.now().isoformat()}
    act.result = m.seal(res)
    share = len(fixed) / len(targeted) if targeted else 0.0
    value = round(f.impact_dollars * share, 2)
    event(db, org, "outcome_verified", case=case, agent_id=act.agent_id, action_id=act.id, simulated=act.simulated,
          detail=f"Re-read {conn.name}: {len(fixed)} of {len(targeted)} targeted records no longer show the problem")
    if targeted and fixed == targeted:
        f.state = "resolved"
        put(case, outcome={"fixed": len(fixed), "targeted": len(targeted), "value": value, "basis": f.impact_basis, "verified_in": conn.name,
                           "simulated": bool(act.simulated)})
        move(db, case, "resolved", detail=f"#{f.id} verified gone from {conn.name}" + (" (SIMULATED system)" if act.simulated else "")
                                           + (f"; estimated value of the fixed records ${value:,.0f}, counted as savings only once paid" if value else ""))
    elif fixed:
        move(db, case, "monitoring", waiting=f"{len(fixed)} of {len(targeted)} fixed; the rest are tracked as a new finding.")
    else:
        move(db, case, "requires_attention", waiting="The change was applied but the problem still shows in the records.")
    on_findings(db, org)
    check_suspension(db, org, act.agent_id)
    maybe_retrain(db, org, act.agent_id)


def agent_outcomes(db: Session, org: str, agent_id: int) -> List[dict]:
    rows = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.agent_id == agent_id, m.OpsAction.external == 1,
                                                 m.OpsAction.status.in_(("done", "rolled_back"))).order_by(m.OpsAction.id.desc())).all()
    out = []
    for r in rows:
        o = m.unseal(r.result, {}).get("outcome")
        if r.status == "rolled_back":
            out.append({"id": r.id, "ok": False, "why": "rolled back"})
        elif o:
            out.append({"id": r.id, "ok": o["fixed"] > 0, "why": f"{o['fixed']} of {o['targeted']} fixed"})
    return out


def check_suspension(db: Session, org: str, agent_id: int) -> bool:
    agent = _agent(db, org, agent_id)
    if agent is None or agent.status in ("suspended", "paused"):
        return False
    recent = agent_outcomes(db, org, agent_id)[:SUSPEND_WINDOW]
    bad = sum(1 for o in recent if not o["ok"])
    if bad >= SUSPEND_FAILURES:
        agent.status, agent.status_reason = "suspended", f"{bad} of its last {len(recent)} changes failed or were rolled back"
        event(db, org, "agent_suspended", agent_id=agent.id, detail=agent.status_reason, simulated=_simulated(db, org, agent.industry))
        return True
    return False


def maybe_retrain(db: Session, org: str, agent_id: int) -> bool:
    agent = _agent(db, org, agent_id)
    task = (spec(agent).get("plan") or {}).get("train_task") if agent else ""
    if not task:
        return False
    last = db.scalar(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.task == task).order_by(m.OpsModel.id.desc()).limit(1))
    since = last.created_at if last else dt.datetime.min
    n = db.query(m.OpsLifecycleEvent).filter(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.agent_id == agent_id,
                                             m.OpsLifecycleEvent.event.in_(("outcome_verified", "user_correction", "action_declined", "action_rolled_back")),
                                             m.OpsLifecycleEvent.created_at > since).count()
    if n < modeling.RETRAIN_AFTER:
        return False
    if agent.status == "active":
        agent.status = "improving"
    jobs.enqueue(db, org, "train", {"agent": agent.id, "task": task, "reason": f"retrain after {n} new outcomes and corrections"},
                 key=f"train:{agent.id}:{task}:{last.id if last else 0}:{n // modeling.RETRAIN_AFTER}")
    event(db, org, "improving", agent_id=agent.id, detail=f"Retraining {task} on {n} new outcomes and corrections", simulated=_simulated(db, org, agent.industry))
    return True


def _on_failed(db: Session, org: str, kind: str, payload: dict, err: str) -> None:
    case = None
    if payload.get("case"):
        case = _case(db, org, payload["case"])
    elif payload.get("action"):
        act = _action(db, org, payload["action"])
        if act is not None:
            if act.status in ("planned", "approved"):
                act.status, act.reason = "failed", f"{kind} failed after retries"
            case = _case(db, org, act.case_id)
    if case is not None and "requires_attention" in TRANSITIONS.get(case.stage, ()):
        move(db, case, "requires_attention", waiting=f"The {kind} step failed after {jobs.MAX_ATTEMPTS} tries: {err[:180]}")
    event(db, org, "job_failed", case=case, detail=f"{kind}: {err[:300]}")


jobs.ON_FAILED.append(_on_failed)


# ── people: approvals, rollback, pause, corrections (called by the API with the person's identity) ────────────

def approve(db: Session, org: str, aid: int, who: str) -> m.OpsAction:
    act = _action(db, org, aid)
    if act is None or act.status != "awaiting_approval":
        raise LookupError("No change waiting for approval with that id.")
    act.status, act.decided_by, act.reason = "approved", who, f"Approved by {who}"
    case = _case(db, org, act.case_id)
    event(db, org, "action_approved", case=case, action_id=act.id, actor=who, detail=f"{act.action_key} approved")
    if case.stage == "requires_attention":
        move(db, case, "active", actor=who)
    jobs.enqueue(db, org, "execute", {"action": act.id}, key=f"execute:{act.id}:approved")
    return act


def decline(db: Session, org: str, aid: int, who: str) -> m.OpsAction:
    act = _action(db, org, aid)
    if act is None or act.status != "awaiting_approval":
        raise LookupError("No change waiting for approval with that id.")
    act.status, act.decided_by, act.reason = "declined", who, f"Declined by {who}"
    case = _case(db, org, act.case_id)
    event(db, org, "action_declined", case=case, action_id=act.id, actor=who, detail=f"{act.action_key} declined")
    left = db.scalar(select(m.OpsAction.id).where(m.OpsAction.org_key == org, m.OpsAction.case_id == case.id,
                                                   m.OpsAction.status.in_(("awaiting_approval", "planned", "approved"))).limit(1))
    if not left and case.stage in ("requires_attention", "active"):
        move(db, case, "monitoring", actor=who, waiting=f"{who.split('@')[0]} declined the change; Althais keeps watching this problem but won't apply it.")
    return act


def rollback(db: Session, org: str, aid: int, who: str) -> m.OpsAction:
    act = _action(db, org, aid)
    if act is None or act.status != "done" or not act.external:
        raise LookupError("Only a completed change to a connected system can be rolled back.")
    conn = db.get(m.OpsConnector, act.connector_id)
    if conn is None or conn.org_key != org or not conn.simulated:
        raise PermissionError("No write channel for this system, so Althais can't undo it there.")
    n = execution.rollback_sandbox(conn, m.unseal(act.steps, []), m.unseal(act.before, []))
    act.status, act.decided_by = "rolled_back", who
    case = _case(db, org, act.case_id)
    event(db, org, "action_rolled_back", case=case, action_id=act.id, actor=who, simulated=act.simulated, detail=f"{n} records restored in {conn.name}")
    _resync(db, org, conn)
    if case.stage in TRANSITIONS and "requires_attention" in TRANSITIONS[case.stage]:
        move(db, case, "requires_attention", actor=who, waiting=f"Rolled back by {who.split('@')[0]}.")
    elif case.stage == "resolved":
        put(case, round=_round(case) + 1)
        move(db, case, "investigating", actor=who, detail="Rolled back; the problem is back in the records")
        case.waiting = "Rolled back by a person. Althais won't re-apply this change automatically."
    on_findings(db, org)
    check_suspension(db, org, act.agent_id)
    return act


def set_agent_paused(db: Session, org: str, agent_id: int, paused: bool, who: str, admin: bool) -> m.OpsAgent:
    agent = _agent(db, org, agent_id)
    if agent is None:
        raise LookupError("No such agent.")
    if not paused and agent.status == "suspended" and not admin:
        raise PermissionError("Only an admin can resume a suspended agent.")
    if paused and agent.status not in ("paused",):
        agent.status, agent.status_reason = "paused", f"Paused by {who}"
        event(db, org, "agent_paused", agent_id=agent.id, actor=who, detail=agent.status_reason, simulated=_simulated(db, org, agent.industry))
    elif not paused and agent.status in ("paused", "suspended"):
        agent.status, agent.status_reason = "active", f"Resumed by {who}"
        event(db, org, "agent_resumed", agent_id=agent.id, actor=who, detail=agent.status_reason, simulated=_simulated(db, org, agent.industry))
    return agent


def report_incorrect(db: Session, org: str, fid: int, who: str) -> m.OpsFinding:
    f = discovery.decide(db, org, fid, "dismissed", who)
    case = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.finding_id == fid))
    if case is not None:
        case.waiting = f"Marked not a problem by {who.split('@')[0]}."
        event(db, org, "user_correction", case=case, actor=who, detail=f"#{fid} marked not a problem")
        for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.case_id == case.id,
                                                       m.OpsAction.status.in_(("planned", "approved", "awaiting_approval")))):
            a.status, a.reason = "declined", f"Finding marked not a problem by {who}"
    return f


# ── the worker's tick ──────────────────────────────────────────────────────────────────────────────────────

def tick(db: Session, org: str) -> None:
    """Schedule what's due for one org: periodic discovery, and cases that can move on now that the policy allows."""
    if not db.scalar(select(m.OpsConnector.id).where(m.OpsConnector.org_key == org).limit(1)):
        return
    now = m.now()
    jobs.enqueue(db, org, "discover", {}, key=f"discover:{now:%Y%m%d}:{now.hour // DISCOVER_EVERY_H}")
    jobs.enqueue(db, org, "discovery_agent", {"trigger": "hourly"}, key=f"agent:hourly:{now:%Y%m%d%H}")
    for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.stage == "investigating", m.OpsCase.waiting == OBSERVE_WAIT)):
        f = _finding(db, org, c.finding_id)
        pol = autonomy.get(db, org, f.industry) if f is not None else None
        if pol is not None and pol.mode != "observe":
            if f.state in LIVE and f.agent_template in registry.all_templates():
                c.waiting = ""
                move(db, c, "developing", detail=f"Policy now {pol.mode}")
                jobs.enqueue(db, org, "develop", {"case": c.id}, key=f"develop:{c.id}:{_round(c)}")
    for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.stage == "deploying")):
        jobs.enqueue(db, org, "deploy", {"case": c.id}, key=f"deploy:{c.id}:{_round(c)}")
    inds = sorted({r for r in db.scalars(select(m.OpsConnector.industry).where(m.OpsConnector.org_key == org)) if r in registry.names()})
    used = {t for a in db.scalars(select(m.OpsAgent.template_key).where(m.OpsAgent.org_key == org)) for t in [a]}
    for ds in modeling.all_datasets(inds):
        if not (set(ds.templates) & used):                        # an agent's own task is trained by its development step
            ind = next(n for n in inds if ds.task in registry.get(n).datasets())
            jobs.enqueue(db, org, "model_opportunity", {"industry": ind, "task": ds.task}, key=f"opportunity:{ds.task}:{now:%Y%m%d}:{now.hour // DISCOVER_EVERY_H}")


def tick_all() -> int:
    from auth import SessionLocal
    with SessionLocal() as db:
        orgs = sorted(set(db.scalars(select(m.OpsConnector.org_key))))
    for org in orgs:
        with SessionLocal() as db:
            al.scope(db, org)
            tick(db, org)
            db.commit()
    return jobs.run_due()


def stage_shown(case: m.OpsCase, agent: Optional[m.OpsAgent], pol: m.OpsPolicy) -> str:
    if case.stage == "resolved":
        return "resolved"
    if pol.paused or (agent is not None and agent.status == "paused"):
        return "paused"
    if agent is not None and agent.status == "suspended":
        return "requires_attention"
    if agent is not None and agent.status == "improving" and case.stage in ("active", "monitoring"):
        return "improving"
    return case.stage


from opsintel import discovery_agent as _discovery_agent   # noqa: E402,F401  (registers the "discovery_agent" job handler)
