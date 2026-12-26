"""HTTP side of the operations team: the Command Center's data, onboarding, the Discovery Agent, its questions,
opportunities, AI employees, approvals, organizational knowledge and the evidence behind each graph node.

Who can do what (auth.ROLE_LEVELS, the same checks as opsintel/api.py):
    biller and up   read all of it for their own organization; answer the Discovery Agent's questions
    admin           onboarding, activating or pausing the agent, putting AI employees to work, dismissing questions
Knowledge is filtered by the reader's role (KNOWLEDGE_SCOPES): an admin reads everything; others read their
departments' statements and the organization-wide ones.
"""
from __future__ import annotations

import inspect as pyinspect
from typing import List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

import agent_loop as al
from opsintel import discovery, discovery_agent as da, engine, modeling, registry
from opsintel import models as m
from opsintel import platform as pf
from opsintel import workforce as wf
from opsintel.api import _body, _db, _who, _ws

router = APIRouter()

KNOWLEDGE_SCOPES = {"biller": ["Billing", "Revenue cycle", "Coding", "Front desk"], "provider": ["Clinical", "Coding"]}


def _scopes(u) -> Optional[List[str]]:
    return None if u.role == "admin" else KNOWLEDGE_SCOPES.get(u.role, [])


def _err(e: Exception, code: int = 400):
    return JSONResponse({"error": str(e)}, status_code=code)


# ── the Command Center ────────────────────────────────────────────────────────────────────────────────────────

def team_map(db, org: str, inds: List[str]) -> dict:
    """Systems → processes → problems → solutions → agents (tools) → AI employees → measured outcomes. Every edge is
    verified (in the records), inferred (a pattern or the industry model) or recommended (not built yet)."""
    base = pf.relationship_map(db, org, inds)
    cols = {c["key"]: c for c in base["columns"]}
    cols["discovery"]["label"], cols["solution"]["label"], cols["agent"]["label"] = "Discovered problems", "Engineered solutions", "Models and tools"
    edges = list(base["edges"])
    emp_nodes, out_nodes, seen = [], [], {}
    label = {"active": "working", "paused": "paused", "recommended": "recommended", "available": "available"}
    for n in cols["agent"]["nodes"]:
        r = da.role_of_template(db, org, n["id"][6:])
        if r is None:
            continue
        nid = f"emp:{r.key}"
        if nid not in seen:
            seen[nid] = da.employee(db, org, r)["status"]
            emp_nodes.append({"id": nid, "label": r.name, "sub": label.get(seen[nid], seen[nid]), "live": seen[nid] == "active", "employee": r.key})
        edges.append({"s": n["id"], "t": nid, "kind": "verified" if seen[nid] in ("active", "paused") else "recommended"})
    agents = {a.id: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org)):
        o = engine.data(c).get("outcome")
        a = agents.get(c.agent_id)
        if not o or a is None or a.industry not in inds:
            continue
        r = da.role_of_template(db, org, a.template_key)
        out_nodes.append({"id": f"out:{c.id}", "label": f"{o.get('fixed', 0)} of {o.get('targeted', 0)} records fixed",
                          "sub": ("SIMULATED · " if o.get("simulated") else "") + (f"est. ${o['value']:,.0f}" if o.get("value") else "verified in the records"),
                          "live": True, "case": c.id})
        edges.append({"s": f"emp:{r.key}" if r else f"agent:{a.template_key}", "t": f"out:{c.id}", "kind": "verified"})
        edges.append({"s": f"find:{c.finding_id}", "t": f"out:{c.id}", "kind": "verified"})
    columns = [cols[k] for k in ("system", "process", "discovery", "solution", "agent")]
    columns.append({"key": "employee", "label": "AI employees", "nodes": emp_nodes})
    columns.append({"key": "outcome", "label": "Measured outcomes", "nodes": out_nodes})
    return {"columns": columns, "edges": edges}


@router.get("/api/ops/home")
def home(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    ws = _ws(request)
    inds = pf.industries(db, org, ws)
    p = da.profile(db, org)
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    finds = [f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org)) if not inds or f.industry in inds]
    live = [f for f in finds if f.state in da.LIVE]
    cases = {c.finding_id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
    resolving = [f for f in live if f.id in cases and cases[f.id].stage in ("developing", "training", "validating", "deploying", "active", "monitoring", "requires_attention")]
    resolved = [f for f in finds if f.state == "resolved"]
    paid = wf.paid_outcomes(db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.status == "done")).all())
    hours_done = sum(float(((m.unseal(f.body).get("impact") or {}).get("hours")) or 0) for f in resolved)
    hours_open = sum(float(((m.unseal(f.body).get("impact") or {}).get("hours")) or 0) for f in live)
    emps = da.employees(db, org, ws)["employees"]
    active_emps = [e for e in emps if e["status"] == "active"]
    working_agents = sum(1 for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.status == "active")) if not inds or a.industry in inds)
    page = da.agent_page(db, org, inds)
    ap = da.approvals(db, org, ws)
    from opsintel import sensor_api                # Ops Agents: what the sensor sent, and its proposed actions
    sensor = sensor_api.summary(db, org)
    sensor_pending = sensor_api.pending(db, org)
    needs = (p is None and not cons) or (p is not None and not p.completed_at)
    feed = pf.feed_events(db, org, inds, 25)
    for r in page["runs"][:8]:
        s = r["summary"]
        bits = [f"{s[k]} {lbl}" for k, lbl in (("findings_reviewed", "findings reviewed"), ("investigations_new", "new investigations"),
                                                ("questions_asked", "questions asked"), ("outcomes_monitored", "outcomes checked"),
                                                ("knowledge_changed", "facts updated")) if s.get(k)]
        feed.append({"id": f"run{r['id']}", "event": "agent_run", "title": "Discovery Agent cycle" + (" failed" if r["status"] == "failed" else ""),
                     "tone": "bad" if r["status"] == "failed" else "", "detail": (", ".join(bits) or "nothing new") + f" · trigger: {r['trigger']}",
                     "at": r["finished_at"] or r["started_at"], "agent": "Discovery Agent", "simulated": False})
    for q in page["questions"]:
        if q["status"] == "answered":
            feed.append({"id": f"q{q['id']}", "event": "answered", "title": "Question answered", "tone": "ok", "detail": q["text"][:140],
                         "at": q["answered_at"], "agent": q["answered_by"].split("@")[0], "simulated": False})
    feed.sort(key=lambda x: x.get("at") or "", reverse=True)
    synth = bool(cons) and all(c.synthetic for c in cons)
    return {
        "organization": (p.name if p and p.name else org), "workspace": ws, "synthetic": synth, "role": u.role,
        "onboarding": {**da.profile_view(p), "needed": needs, "connected": len(cons)},
        "metrics": {
            "potential": {"value": round(sum(f.impact_dollars or 0 for f in live), 2), "problems": len(live),
                          "note": "Estimated from this organization's records; each estimate shows its method."},
            "realized": {"value": paid["verified"], "simulated": paid["simulated"],
                         "note": "Only money payers actually paid after an approved change. Test-mode payments are shown apart, never counted."},
            "hours": {"value": round(hours_done, 1) if hours_done else None, "potential": round(hours_open, 1) if hours_open else None,
                      "note": "Not measured yet: no time records are connected, and no finding estimates hours." if not (hours_done or hours_open)
                      else "From resolved findings' hour estimates."},
            "resolving": {"value": len(resolving), "resolved": len(resolved)},
            "employees": {"value": len(active_emps), "agents": working_agents, "recommended": sum(1 for e in emps if e["status"] == "recommended")},
        },
        "briefing": da.briefing(db, org, ws=ws),
        "agent": {"status": page["status"], "active": page["active"], "current": page["current"], "last_run": page["last_run"],
                  "recent": page["recent"][:4], "questions": [q for q in page["questions"] if q["status"] == "open"][:4],
                  "open_questions": sum(1 for q in page["questions"] if q["status"] == "open"), "upcoming": page["upcoming"][:3],
                  "investigating": sum(1 for i in page["investigations"] if i["status"] in ("open", "needs_input"))},
        "workforce": [e for e in emps if e["status"] in ("active", "paused", "recommended")][:8],
        "opportunities": da.opportunities(db, org, ws, 6),
        "sensor": sensor,
        "approvals": {"count": ap["count"] + len(sensor_pending), "sensor": sensor_pending[:5], "actions": ap["actions"][:5], "hires": ap["hires"][:3], "claim_reviews": ap["claim_reviews"], "permissions": ap["permissions"][:3]},
        "map": team_map(db, org, inds), "activity": feed[:30],
    }


# ── onboarding ────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("/api/ops/onboarding")
def onboarding(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    p = da.profile(db, org)
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    from opsintel import autonomy
    pol = autonomy.get(db, org)
    db.commit()
    return {"profile": da.profile_view(p), "steps": da.ONBOARDING_STEPS, "industries": [{"key": n, "label": registry.get(n).label} for n in registry.names()],
            "access_levels": da.ACCESS_LEVELS, "mode": pol.mode, "can_edit": u.role == "admin", "test_mode": al.is_sandbox(org),
            "connectors": [{"id": c.id, "name": c.name, "kind": c.kind, "health": c.health, "synthetic": bool(c.synthetic), "simulated": bool(c.simulated),
                            "industry": c.industry, "last_sync": da._iso(c.last_sync_at)} for c in cons],
            "assessment": da.understanding(db, org) if p and p.agent_active else None,
            "opportunities": da.opportunities(db, org, "", 8) if p and p.agent_active else []}


@router.put("/api/ops/onboarding")
async def onboarding_save(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        p = da.save_profile(db, org, u.email, await _body(request))
    except (ValueError, PermissionError) as e:
        db.rollback()
        return _err(e)
    db.commit()
    return {"profile": da.profile_view(p)}


@router.post("/api/ops/onboarding/{step}")
def onboarding_step(step: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if step == "activate":
        p = da.activate(db, org, u.email)
    elif step == "complete":
        p = da.complete(db, org, u.email)
    else:
        return _err(ValueError("Unknown step."), 404)
    db.commit()
    return {"profile": da.profile_view(p)}


# ── the Discovery Agent ───────────────────────────────────────────────────────────────────────────────────────

@router.get("/api/ops/agent")
def agent(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {**da.agent_page(db, org, pf.industries(db, org, _ws(request))), "can_edit": u.role == "admin"}


@router.post("/api/ops/agent/{action}")
def agent_control(action: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if action == "run":
        if not da.active(db, org):
            return _err(ValueError("Activate the Discovery Agent first (onboarding step 4)."))
        out = da.run(db, org, f"requested by {u.email}")
    elif action in ("pause", "resume"):
        da.set_agent(db, org, u.email, action == "resume")
        out = {"active": action == "resume"}
    else:
        return _err(ValueError("Unknown action."), 404)
    db.commit()
    return out


@router.get("/api/ops/agent/investigations/{iid}")
def agent_investigation(iid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    i = db.scalar(select(m.OpsInvestigation).where(m.OpsInvestigation.org_key == org, m.OpsInvestigation.id == iid))
    if i is None:
        return _err(LookupError("No such investigation."), 404)
    qs = db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.investigation_id == iid)).all()
    return {**da.investigation_view(i, full=True), "questions": [da.question_view(q) for q in qs]}


@router.post("/api/ops/questions/{qid}/{action}")
async def question_act(qid: int, action: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin" if action == "dismiss" else "biller")
    if bad:
        return bad
    try:
        if action == "answer":
            q = da.answer(db, org, qid, u.email, str((await _body(request)).get("text", "")))
        elif action == "dismiss":
            q = da.dismiss_question(db, org, qid, u.email)
        else:
            return _err(ValueError("Unknown action."), 404)
    except LookupError as e:
        return _err(e, 404)
    except ValueError as e:
        return _err(e)
    db.commit()
    return {"question": da.question_view(q)}


# ── opportunities, employees, approvals ───────────────────────────────────────────────────────────────────────

@router.get("/api/ops/opportunities")
def opportunities(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {"opportunities": da.opportunities(db, org, _ws(request))}


@router.get("/api/ops/opportunities/{fid}")
def opportunity(fid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == fid))
    if f is None:
        return _err(LookupError("No such opportunity."), 404)
    return da.opportunity(db, org, f)


@router.get("/api/ops/employees")
def employees(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {**da.employees(db, org, _ws(request)), "can_edit": u.role == "admin"}


@router.get("/api/ops/employees/{role}")
def employee(role: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    r = next((x for x in da.all_roles(db, org) if x.key == role), None)
    if r is None:
        return _err(LookupError("No such role."), 404)
    out = da.employee(db, org, r, full=True)
    if u.role != "admin":
        out["memory"] = [x for x in out["memory"] if x["scope"] in [""] + (_scopes(u) or [])]
    db.commit()
    return {**out, "can_edit": u.role == "admin"}


@router.post("/api/ops/employees/{role}/{action}")
def employee_act(role: str, action: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if action not in ("hire", "pause", "resume"):
        return _err(ValueError("Unknown action."), 404)
    try:
        e = da.hire(db, org, role, u.email, on=action != "pause")
    except LookupError as x:
        return _err(x, 404)
    except (ValueError, PermissionError) as x:
        return _err(x)
    db.commit()
    return {"role": e.role, "status": e.status}


@router.get("/api/ops/approvals")
def approvals(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    from opsintel import sensor_api
    ap, sensor = da.approvals(db, org, _ws(request)), sensor_api.pending(db, org)
    return {**ap, "count": ap["count"] + len(sensor), "sensor": sensor, "sensor_decided": sensor_api.decided(db, org),
            "can_edit": u.role == "admin", "can_approve": u.role in ("admin", "biller")}


# ── organization: knowledge, understanding, graph evidence ────────────────────────────────────────────────────

@router.get("/api/ops/organization")
def organization(request: Request, q: str = "", type: str = "", db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    inds = pf.industries(db, org, _ws(request))
    items = da.recall(db, org, q, scopes=_scopes(u), k=200, types=[type] if type else None, industries=inds or None)
    counts = dict(db.execute(select(m.OpsKnowledge.subject_type, func.count()).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.current == 1,
                                                                                    (m.OpsKnowledge.industry == "") | m.OpsKnowledge.industry.in_(inds or registry.names()))
                             .group_by(m.OpsKnowledge.subject_type)).all())
    return {"profile": da.profile_view(da.profile(db, org)), "understanding": da.understanding(db, org), "knowledge": items, "types": counts,
            "map": team_map(db, org, inds), "scoped": u.role != "admin", "retrieval": "keyword relevance (BM25); no outside model sees this text",
            "skills": [s for s in da.skills() if s["industry"] in (inds or registry.names())]}


@router.get("/api/ops/organization/history")
def knowledge_history(request: Request, key: str, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    rows = db.scalars(select(m.OpsKnowledge).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.key == key).order_by(m.OpsKnowledge.version.desc())).all()
    sc = _scopes(u)
    if sc is not None:
        rows = [r for r in rows if r.scope in [""] + sc]
    return {"versions": [da.knowledge_view(r) for r in rows]}


@router.get("/api/ops/team/node")
def node(request: Request, id: str, db=Depends(_db)):
    """The evidence behind one node of the organization graph."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    kind, _, rest = id.partition(":")
    facts, ev, basis, title, link = [], [], "verified", id, ""
    if kind == "sys":
        c = db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.id == int(rest or 0)))
        if c is None:
            return _err(LookupError("Not found."), 404)
        n = db.scalar(select(func.count()).select_from(m.OpsEntity).where(m.OpsEntity.org_key == org, m.OpsEntity.connector_id == c.id)) or 0
        runs = db.scalars(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == org, m.OpsSyncRun.connector_id == c.id).order_by(m.OpsSyncRun.id.desc()).limit(5)).all()
        title, link = c.name, "#integrations"
        facts = [["Kind", c.kind], ["Access", c.access + "-only"], ["Health", c.health], ["Records", f"{n:,}"],
                 ["Data", "SYNTHETIC" if c.synthetic else "the organization's own"], ["System", "SIMULATED stand-in" if c.simulated else "real"]]
        ev = [f"Sync {r.id}: {r.status}, {r.created} new, {r.updated} changed, {r.rejected} rejected" for r in runs]
    elif kind == "stage":
        ind, _, key = rest.partition(":")
        ad = registry.get(ind)
        s = next((x for x in ad.process_stages() if x.key == key), None)
        title, basis, link = (s.label if s else key), "inferred", "#workflows"
        facts = [["Department", getattr(ad, "departments", {}).get(key, "—") + " (from the industry model)"], ["Measured from", s.description if s else ""]]
        ev = [f"Problem found here: {f.title}" for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.industry == ind,
                                                                                              m.OpsFinding.state.in_(da.LIVE))) if ad.finding_stage.get(f.rule) == key]
    elif kind == "find":
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == int(rest or 0)))
        if f is None:
            return _err(LookupError("Not found."), 404)
        o = da.opportunity(db, org, f)
        title, basis, link = f.title, ("verified" if f.status == "verified" else "inferred"), f"#opportunity/{f.id}"
        facts = [["Root cause", o["root_cause"]], ["Cause basis", o["root_cause_basis"]], ["Impact", (f"${f.impact_dollars:,.0f} ({f.impact_basis})" if f.impact_dollars else "no dollar estimate")],
                 ["Method", o["impact"]["method"]], ["Confidence", f"{f.confidence:.0%}"], ["Records", str(o["evidence_count"])]]
        ev = o["evidence"][:20]
    elif kind == "model":
        mdl = db.scalar(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.task == rest, m.OpsModel.status == "production"))
        title, link = rest.replace("_", " "), "#models"
        basis = "verified" if mdl else "inferred"
        facts = [["In production", f"{modeling.ARCH.get(mdl.kind, mdl.kind)} v{mdl.version}" if mdl else "no"], ["Why", mdl.reason if mdl else "No model has passed the promotion gate."]]
        if mdl:
            facts += [[k, str(v)] for k, v in list(modeling.model_view(mdl)["metrics"].items())[:6]]
    elif kind == "rule":
        fn = None
        for n in registry.names():
            fn = dict(registry.get(n).rules()).get(rest) or fn
        title, link = rest.replace("_", " "), "#advanced"
        facts = [["Kind", "deterministic rule (no model)"], ["What it checks", (pyinspect.getdoc(fn) or "").split("\n\n")[0] if fn else ""]]
    elif kind == "agent":
        a = db.scalar(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.template_key == rest))
        t = registry.all_templates().get(rest)
        title, basis, link = (t.name if t else rest), ("verified" if a else "inferred"), "#employees"
        facts = [["Status", f"{a.status} v{a.version}" if a else "recommended, not built"], ["Built with", a.approach if a else "—"], ["Purpose", t.purpose if t else ""]]
    elif kind == "emp":
        r = next((x for x in da.all_roles(db, org) if x.key == rest), None)
        if r is None:
            return _err(LookupError("Not found."), 404)
        e = da.employee(db, org, r)
        title, basis, link = r.name, ("verified" if e["status"] == "active" else "inferred"), f"#employees/{r.key}"
        facts = [["Status", e["status"]], ["Department", r.department], ["Done", str(e["done"])], ["In queue", str(e["queue"])], ["Exceptions", str(e["exceptions"])]]
    elif kind == "out":
        c = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.id == int(rest or 0)))
        if c is None:
            return _err(LookupError("Not found."), 404)
        o = engine.data(c).get("outcome") or {}
        title, link = f"Outcome of case {c.id}", f"#discovery/{c.id}"
        facts = [["Fixed", f"{o.get('fixed', 0)} of {o.get('targeted', 0)} targeted records"], ["Verified in", o.get("verified_in", "")],
                 ["Value", (f"${o['value']:,.0f} estimated; savings only once paid" if o.get("value") else "—")], ["System", "SIMULATED" if o.get("simulated") else "real"]]
    else:
        return _err(LookupError("Unknown node."), 404)
    return {"id": id, "kind": kind, "title": title, "basis": basis, "facts": facts, "evidence": ev, "link": link}


@router.get("/api/ops/skills")
def skill_list(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {"skills": da.skills(), "note": "Shared across organizations. Holds no records, dollars or organization names."}
