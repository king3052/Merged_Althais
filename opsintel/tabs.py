"""What the Operations, Library and Agents pages show, read from the rows the work itself writes. Nothing here is made up:
a number that wasn't recorded is None and the page says so.

    GET    /api/ops/operations?hours=24     what is running, what ran, what waits, what went wrong, and whether the parts are up
    GET    /api/ops/pulse?hours=720         Home: actions, success, typical time and cost over a period, the agents, and what happened lately
    GET    /api/ops/library                 workflows, agent templates, documents and prompts in one list
    POST   /api/ops/library                 {name, category, text}: save a prompt
    PUT    /api/ops/library/{id}            the same fields: change it (its author or an admin)
    DELETE /api/ops/library/{id}
    GET    /api/ops/agent-view/{key}        one agent: how it works, its runs, approvals, versions and what it is connected to
    GET    /api/ops/network                 what is connected to what: systems and files, data, models and agents, and who gets the result

Billers and admins, their own organization only (opsintel.api._who).
"""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter, defaultdict
from statistics import median
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

import agent_loop as al
from opsintel import models as m
from opsintel.api import _body, _db, _who

router = APIRouter()
HOURS = (1, 6, 24, 168, 720)
MOST = 400                       # rows read per kind of work


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    return t.isoformat() + "Z" if t else None


def _secs(a: Optional[dt.datetime], b: Optional[dt.datetime]) -> Optional[float]:
    return round(max(0.0, (b - a).total_seconds()), 2) if a and b else None


# ── every piece of work, in one shape ──────────────────────────────────────────────────────────────────────

def _row(rid: str, kind: str, name: str, status: str, **k) -> dict:
    """status: running | queued | approval | done | failed | handed (an agent stopped and gave it to a person) | cancelled"""
    from clinic_program.agent_status import _safe
    k["error"] = _safe(k.get("error") or "")
    return {"id": rid, "kind": kind, "name": name, "status": status, "sub": "", "by": "", "progress": None, "seconds": None, "cost": None, "started": None, "ended": None,
            "href": "", "queue": "", "at": None, **k}


JOB = {"discovery_agent": "Discovery Agent"}
TASK = {"analyze_upload": "Read claim and payment files", "nightly_sweep": "Nightly check of open claims", "fix_claim": "Draft a claim fix"}


def _title(s: str) -> str:
    return s.replace("_", " ").strip().capitalize()


def work(db: Session, org: str, since: dt.datetime) -> List[dict]:
    """What ran since then, and everything still going or waiting however old. Calls to a model are listed by _calls."""
    from clinic_program import openemr, recorder
    from modelengine import models as me
    out: List[dict] = []

    def rows(q, limit=MOST):
        return db.scalars(q.limit(limit))
    J = openemr.EhrJob
    for x in rows(select(J).where(J.org_key == org, or_(J.updated_at >= since, J.status.in_(("waiting", "approved", "running")))).order_by(J.id.desc())):
        v = openemr.view(x)
        wf = openemr.WORKFLOWS.get(x.workflow, openemr.WORKFLOW)
        look = x.workflow == "openemr_records"
        st = {"waiting": "approval", "approved": "queued", "running": "running", "done": "done", "stopped": "handed"}.get(x.status, x.status)
        first = v["log"][0].get("at", "").rstrip("Z") if v["log"] else ""
        out.append(_row(f"job_{x.id:05d}", "Agent", wf["name"], st, agent="discovery" if look else "insurance_check" if x.workflow == openemr.INSURANCE["id"] else "visit_fix",
                        by="Discovery Agent" if look else "Insurance check" if x.workflow == openemr.INSURANCE["id"] else "OpenEMR visit fix",
                        sub=x.visit, progress=round(x.step / v["steps"], 3) if st == "running" and v["steps"] else None, seconds=v["seconds"] or None,
                        started=first + "Z" if first else None, ended=_iso(x.updated_at) if st in ("done", "handed") else None, error=x.escalation, href="#findings",
                        queue="Agent work in the EHR", at=x.updated_at if st in ("done", "handed", "running") else x.created_at))
    R, W = recorder.Recording, recorder.WorkflowRun
    names = {r.id: r.name for r in db.scalars(select(R).where(R.org_key == org))}
    for x in rows(select(W).where(W.org_key == org, W.created_at >= since).order_by(W.id.desc())):
        st = {"done": "done", "stopped": "handed", "refused": "failed", "pending": "approval", "approved": "queued"}.get(x.status, x.status)
        out.append(_row(f"flow_{x.id:05d}", "Agent", names.get(x.recording_id, "A recorded task"), st, agent="record_repeat", by="Record and repeat", sub="practice run" if x.mode == "dry_run" else "live run",
                        ended=_iso(x.created_at) if st in ("done", "handed", "failed") else None, error=x.escalation, href="#program", queue="Recorded tasks", at=x.created_at))
    T = al.AgentTask
    for x in rows(select(T).where(T.org_key == org, or_(func.coalesce(T.finished_at, T.created_at) >= since, T.status.in_(("queued", "running")))).order_by(T.id.desc())):
        st = x.status if x.status in ("queued", "running", "done", "failed") else "done"
        out.append(_row(f"task_{x.id:05d}", "Agent", TASK.get(x.type, _title(x.type)), st, agent="denials", by="Denials", seconds=_secs(x.started_at, x.finished_at), started=_iso(x.started_at),
                        ended=_iso(x.finished_at), error=x.error if st == "failed" else "", href="/agent-review", queue="Claim work", at=x.finished_at or x.started_at or x.created_at))
    A = m.OpsAction
    from opsintel import registry
    labels, tpl = {k: a.label for k, a in registry.all_actions().items()}, registry.all_templates()
    agents = {a.id: a.template_key for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    for x in rows(select(A).where(A.org_key == org, or_(func.coalesce(A.executed_at, A.created_at) >= since, A.status.in_(("awaiting_approval", "approved", "executing")))).order_by(A.id.desc())):
        st = {"planned": "queued", "approved": "queued", "awaiting_approval": "approval", "executing": "running", "done": "done", "failed": "failed", "blocked": "failed", "rolled_back": "failed",
              "declined": "cancelled"}.get(x.status, x.status)
        key = agents.get(x.agent_id, "")
        out.append(_row(f"act_{x.id:05d}", "Agent", labels.get(x.action_key, _title(x.action_key)), st, template=key, by=tpl[key].name if key in tpl else "", sub="made-up system" if x.simulated else "",
                        ended=_iso(x.executed_at), error=x.reason if st == "failed" else "", href="#approvals", queue="Changes to connected systems", at=x.executed_at or x.created_at))
    talk = {s.workload_id: (me.unseal(s.sealed) or {}).get("title") for s in db.scalars(select(me.Studio).where(me.Studio.org_key == org).order_by(me.Studio.id))}
    load = {w.id: talk.get(w.id) or (me.unseal(w.sealed) or {}).get("name") or "A model" for w in db.scalars(select(me.Workload).where(me.Workload.org_key == org))}
    for x in rows(select(me.Run).where(me.Run.org_key == org, or_(func.coalesce(me.Run.finished_at, me.Run.created_at) >= since, me.Run.status.in_(("queued", "running")))).order_by(me.Run.id.desc())):
        out.append(_row(f"run_{x.id:04d}", "Training", load.get(x.workload_id, "Deleted"), x.status, sub=x.stage if x.status in ("queued", "running") else "", by=f"run_{x.id:04d}",
                        seconds=_secs(x.started_at, x.finished_at), cost=json.loads(x.config or "{}").get("spent"), started=_iso(x.started_at), ended=_iso(x.finished_at), error=x.error, href=f"#run/{x.id}", queue="Model training",
                        at=x.finished_at or x.started_at or x.created_at))
    S, cons = m.OpsSyncRun, {c.id: c.name for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org))}
    for x in rows(select(S).where(S.org_key == org, or_(S.started_at >= since, S.status == "running")).order_by(S.id.desc())):
        out.append(_row(f"sync_{x.id:05d}", "Sync", cons.get(x.connector_id, "A connected system"), {"ok": "done", "partial": "done"}.get(x.status, x.status), sub=f"{x.received:,} records" + (f", {x.rejected:,} refused" if x.rejected else ""),
                        seconds=_secs(x.started_at, x.finished_at), started=_iso(x.started_at), ended=_iso(x.finished_at), error=x.error, href="#connections", queue="System syncs", at=x.finished_at or x.started_at))
    B = m.OpsJob
    for x in rows(select(B).where(B.org_key == org, or_(func.coalesce(B.finished_at, B.created_at) >= since, B.status.in_(("queued", "running")))).order_by(B.id.desc())):
        out.append(_row(f"bg_{x.id:05d}", "System", JOB.get(x.kind, _title(x.kind)), x.status, agent="discovery" if x.kind == "discovery_agent" else "", sub=f"try {x.attempts}" if x.attempts > 1 else "",
                        ended=_iso(x.finished_at), error="" if x.last_error.startswith("deferred:") else x.last_error, href="", queue="Background jobs", at=x.finished_at or x.created_at,
                        due=_iso(x.next_run_at)))
    return out


def _calls(db: Session, org: str, since: dt.datetime, until: Optional[dt.datetime] = None) -> dict:
    """Questions answered by the company's models, counted in the database."""
    from modelengine import models as me
    C = me.Call
    q = select(func.count(C.id), func.sum(case((C.route == "error", 1), else_=0)), func.sum(C.ms), func.sum(C.cost)).where(C.org_key == org, C.created_at >= since)
    n, bad, ms, cost = db.execute(q if until is None else q.where(C.created_at < until)).one()
    return {"n": n or 0, "failed": int(bad or 0), "seconds": float(ms or 0) / 1000, "cost": cost}


def _call_rows(db: Session, org: str, since: dt.datetime, limit: int = 200) -> List[dict]:
    from modelengine import models as me
    C, names = me.Call, {x.id: x.public_id for x in db.scalars(select(me.Model).where(me.Model.org_key == org))}
    out = []
    for i, mid, route, ms, cost, at, ai, why in db.execute(select(C.id, C.model_id, C.route, C.ms, C.cost, C.created_at, C.ai_model, C.reason).where(
            C.org_key == org, C.created_at >= since).order_by(C.id.desc()).limit(limit)):
        out.append(_row(f"call_{i:06d}", "Model call", names.get(mid) or ai or "No model", "failed" if route == "error" else "done", sub={"review": "sent to a person", "fallback": "answered by an outside model",
                        "frontier": "answered by an outside model"}.get(route, ""), seconds=round((ms or 0) / 1000, 4), cost=cost, ended=_iso(at), error=why if route == "error" else "", href="#inference", at=at))
    return out


def _health(db: Session, org: str, now: dt.datetime) -> List[dict]:
    """Each part Althais needs, checked now. ok: True, False, or None when it is switched off or not set up."""
    from modelengine import runner
    from opsintel import chat
    out = [{"name": "Database", "ok": True, "detail": "Answering"}]
    late = db.scalar(select(func.count(m.OpsJob.id)).where(m.OpsJob.org_key == org, m.OpsJob.status == "queued", m.OpsJob.next_run_at < now - dt.timedelta(minutes=10))) or 0
    out.append({"name": "Background jobs", "ok": not late, "detail": f"{late} more than ten minutes late" if late else "On time"})
    why = runner.ready()
    out.append({"name": "Model training", "ok": not why, "detail": why or "Ready on this server"})
    from modelengine import models as me
    live = db.scalar(select(func.count(me.Workload.id)).where(me.Workload.org_key == org, me.Workload.active_model_id > 0)) or 0
    out.append({"name": "Live models", "ok": True if live else None, "detail": f"{live} answering requests" if live else "None are live yet"})
    on = chat.model_on(db, org)
    out.append({"name": "Language model for Ask Althais", "ok": True if on else None, "detail": "On" if on else "Off: " + chat.model_missing(db, org)})
    for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)):
        out.append({"name": c.name, "ok": True if c.health == "ok" else None if c.health == "new" else False, "detail": {"ok": "Connected", "new": "Not read yet"}.get(c.health, "Needs attention")})
    return out


def operations(db: Session, org: str, hours: int) -> dict:
    now = m.now()
    since, before = now - dt.timedelta(hours=hours), now - dt.timedelta(hours=2 * hours)
    every = work(db, org, before)
    mine, prev = [r for r in every if r["at"] >= since], [r for r in every if before <= r["at"] < since]
    calls, old = _calls(db, org, since), _calls(db, org, before, since)

    def tally(rows, c):
        t = [r["seconds"] for r in rows if r["status"] in ("done", "failed", "handed") and r["seconds"] is not None]
        n = len(t) + c["n"]
        return {"done": sum(r["status"] == "done" for r in rows) + c["n"] - c["failed"], "failed": sum(r["status"] == "failed" for r in rows) + c["failed"],
                "avg": (sum(t) + c["seconds"]) / n if n else None}
    a, b = tally(mine, calls), tally(prev, old)
    change = lambda k: None if not b[k] or a[k] is None else round((a[k] - b[k]) / b[k] * 100, 1)       # noqa: E731
    running = [r for r in every if r["status"] == "running"]
    queues: Dict[str, Counter] = defaultdict(Counter)
    oldest: Dict[str, dt.datetime] = {}
    for r in every:
        if r["queue"]:
            queues[r["queue"]][r["status"]] += 1
            if r["status"] == "queued" and not (r.get("due") and r["due"] > _iso(now)):
                oldest[r["queue"]] = min(oldest.get(r["queue"], r["at"]), r["at"])
    alerts = []
    groups: Dict[tuple, List[dict]] = defaultdict(list)
    for r in mine:
        if r["status"] in ("failed", "handed"):
            groups[(r["name"], r["status"])].append(r)
    for (name, st), rs in groups.items():
        last = max(rs, key=lambda r: r["at"])
        alerts.append({"title": (f"{len(rs)} failed" if len(rs) > 1 else "Failed") if st == "failed" else (f"{len(rs)} handed to a person" if len(rs) > 1 else "Handed to a person"),
                       "detail": name + (f": {last['error']}" if last["error"] else ""), "at": _iso(last["at"]), "href": last["href"], "bad": st == "failed"})
    if calls["failed"]:
        alerts.append({"title": f"{calls['failed']} model call{'s' if calls['failed'] != 1 else ''} failed", "detail": f"of {calls['n']:,} in this period", "at": None, "href": "#inference", "bad": True})
    for q, t in oldest.items():
        if now - t > dt.timedelta(minutes=10):
            alerts.append({"title": "Waiting a long time", "detail": f"{q}: {queues[q]['queued']} waiting", "at": _iso(t), "href": "", "bad": False})
    for g in _agents(db, org):
        if g["rank"] == "failed" and not g["hidden"] and not any(x["detail"].startswith(g["name"]) for x in alerts):
            alerts.append({"title": g["name"], "detail": g["text"] + (f": {g['error']}" if g["error"] else ""), "at": g["at"], "href": f"#employees/{g['key']}", "bad": True})
    health = _health(db, org, now)
    alerts += [{"title": h["name"], "detail": h["detail"], "at": None, "href": "", "bad": True} for h in health if h["ok"] is False]
    alerts.sort(key=lambda x: (x["at"] is not None, x["at"] or ""), reverse=True)
    ended = sorted([r for r in mine if r["status"] in ("done", "failed", "handed", "cancelled")] + _call_rows(db, org, since), key=lambda r: r["at"], reverse=True)[:300]
    clean = lambda rs: [{**r, "at": _iso(r["at"])} for r in rs]                                         # noqa: E731
    return {"hours": hours, "tiles": {"running": len(running), "done": a["done"], "failed": a["failed"], "avg": a["avg"], "change": {k: change(k) for k in ("done", "failed", "avg")}},
            "running": clean(running), "waiting": clean(r for r in every if r["status"] in ("queued", "approval")), "executions": clean(ended), "calls": calls["n"],
            "queues": [{"name": q, "pending": c["queued"], "approval": c["approval"], "running": c["running"]} for q, c in sorted(queues.items())],
            "alerts": alerts[:40], "health": health}


@router.get("/api/ops/operations")
def get_operations(request: Request, hours: int = 24, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return operations(db, org, hours if hours in HOURS else 24)


def _agents(db: Session, org: str) -> List[dict]:
    """Every built agent and what it is doing; billing agents stay out of the way until the clinic has given claim files."""
    from clinic_program import agent_status
    from clinic_program.api import _has_claims
    has = _has_claims(db, org)
    return [{**a, "hidden": a["tone"] == "revenue" and not has and a["rank"] == "watching"} for a in agent_status.view(db, org)["agents"]]


# ── Home ────────────────────────────────────────────────────────────────────────────────────────────────────

BUCKETS = {1: 12, 6: 12, 24: 24, 168: 7, 720: 30}
DONE = ("done", "failed", "handed")


def _numbers(rows: List[tuple]) -> dict:
    """rows: (worked, seconds, cost). A number nothing was recorded for is None."""
    t = [s for _, s, _ in rows if s is not None]
    c = [x for _, _, x in rows if x is not None]
    return {"actions": len(rows), "success": round(sum(ok for ok, _, _ in rows) / len(rows) * 100, 1) if rows else None, "p50": round(median(t), 4) if t else None, "cost": sum(c) if c else None}


def pulse(db: Session, org: str, hours: int) -> dict:
    """An action is one finished piece of work: an agent's run, a training, a sync, or a question a model answered. Althais's own
    background jobs aren't counted. Work an agent stopped and handed to a person counts as not done."""
    from clinic_program import agent_status
    from modelengine import models as me
    now, n = m.now(), BUCKETS[hours]
    width = dt.timedelta(hours=hours) / n
    since, before = now - dt.timedelta(hours=hours), now - dt.timedelta(hours=2 * hours)
    month = now - dt.timedelta(days=30)
    every = [r for r in work(db, org, min(before, month)) if r["kind"] != "System"]
    C = me.Call
    calls = db.execute(select(C.created_at, C.route, C.ms, C.cost).where(C.org_key == org, C.created_at >= before).order_by(C.id.desc()).limit(50000)).all()
    acts = [(r["at"], (r["status"] == "done", r["seconds"], r["cost"])) for r in every if r["status"] in DONE] + [(t, (route != "error", (ms or 0) / 1000, cost)) for t, route, ms, cost in calls]
    mine, prev = _numbers([a for t, a in acts if t >= since]), _numbers([a for t, a in acts if before <= t < since])
    slots: List[List[tuple]] = [[] for _ in range(n)]
    for t, a in acts:
        if t >= since:
            slots[min(n - 1, int((t - since) / width))].append(a)
    pct = lambda k: None if not prev[k] or mine[k] is None else round((mine[k] - prev[k]) / prev[k] * 100, 1)       # noqa: E731
    change = {"actions": pct("actions"), "p50": pct("p50"), "cost": pct("cost"), "success": round(mine["success"] - prev["success"], 1) if mine["success"] is not None and prev["success"] is not None else None}
    agents = []
    for g in _agents(db, org):
        if g["hidden"]:
            continue
        templates = next(a[5] for a in agent_status.AGENTS if a[0] == g["key"])
        rs = [r for r in every if r["at"] >= month and r["status"] in DONE and (r.get("agent") == g["key"] or r.get("template") in templates)]
        t = [r["seconds"] for r in rs if r["seconds"] is not None]
        agents.append({**{k: g[k] for k in ("key", "name", "about", "on", "rank", "text")}, "runs": None if g["tracked"] == "none" else len(rs), "p50": median(t) if t else None})
    verb = {"Agent": "Agent run", "Training": "Model training", "Sync": "Sync"}
    end = {"done": "finished", "failed": "failed", "handed": "handed to a person", "running": "under way", "approval": "waiting for a yes", "queued": "queued", "cancelled": "stopped"}
    lately = [{"at": r["at"], "icon": r["kind"], "event": f"{verb[r['kind']]} {end.get(r['status'], r['status'])}", "detail": " · ".join(x for x in (r["name"], r["sub"]) if x), "status": r["status"], "href": r["href"]} for r in every]
    load = {w.id: (me.unseal(w.sealed) or {}).get("name", "") for w in db.scalars(select(me.Workload).where(me.Workload.org_key == org))}
    pub = dict(db.execute(select(me.Model.id, me.Model.public_id).where(me.Model.org_key == org)).all())
    for d in db.scalars(select(me.Deployment).where(me.Deployment.org_key == org).order_by(me.Deployment.id.desc()).limit(20)):
        lately.append({"at": d.created_at, "icon": "Model", "event": {"deploy": "Model went live", "rollback": "Model rolled back", "stop": "Model stopped"}.get(d.action, d.action), "detail": pub.get(d.model_id) or load.get(d.workload_id, ""),
                       "status": "done", "href": "#inference"})
    for s in db.scalars(select(me.Source).where(me.Source.org_key == org).order_by(me.Source.id.desc()).limit(20)):
        lately.append({"at": s.created_at, "icon": "Data", "event": "Examples added", "detail": f"{me.unseal(s.sealed).get('name', '')} · {json.loads(s.counts or '{}').get('kept', 0):,} rows", "status": "done", "href": "#datasets"})
    lately.sort(key=lambda x: x["at"], reverse=True)
    return {"hours": hours, **mine, "change": change, "points": [{"at": _iso(since + width * i), **_numbers(s)} for i, s in enumerate(slots)], "agents": agents,
            "activity": [{**x, "at": _iso(x["at"])} for x in lately[:12]]}


@router.get("/api/ops/pulse")
def get_pulse(request: Request, hours: int = 720, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return pulse(db, org, hours if hours in HOURS else 720)


# ── the library ────────────────────────────────────────────────────────────────────────────────────────────

ALTHAIS = "Althais"


def library(db: Session, org: str, user) -> List[dict]:
    from clinic_program import openemr, recorder
    from modelengine import models as me, samples
    from opsintel import chat, discovery, registry
    out = []

    def add(rid, name, about, kind, category, owner=ALTHAIS, at=None, **k):
        out.append({"id": rid, "name": name, "about": about, "type": kind, "category": category, "owner": owner, "updated": _iso(at), "yours": owner != ALTHAIS, **k})
    P = m.OpsLibraryItem
    for x in db.scalars(select(P).where(P.org_key == org).order_by(P.updated_at.desc())):
        b = m.unseal(x.sealed)
        add(f"prompt-{x.id}", b.get("name", ""), b.get("text", "")[:140], "Prompt", b.get("category") or "General", x.created_by, x.updated_at, text=b.get("text", ""), item=x.id,
            edit=user.role == "admin" or user.email == x.created_by, use="#ask")
    for i, s in enumerate(chat.SUGGESTIONS):
        add(f"ask-{i}", s, "A question for Ask Althais.", "Prompt", "Operations", text=s, use="#ask")
    for s in samples.table():
        add(f"build-{s['key']}", s["name"], s["say"] + ".", "Prompt", "Model building", text=s["ask"], use="#modelengine")
    R = recorder.Recording
    word = {"recorded": "Recorded, not set up yet", "compiled": "Set up, no practice run yet", "dry_run_ok": "Passed its practice run"}
    for x in db.scalars(select(R).where(R.org_key == org, R.status != "retired").order_by(R.updated_at.desc())):
        steps = json.loads(x.steps or "[]")
        add(f"recording-{x.id}", x.name, f"{word.get(x.status, x.status)}. {len(steps)} steps.", "Workflow", "Recorded by your team", "Your team", x.updated_at,
            steps=[" ".join(x for x in (_title(str(s.get("action") or "")), (s.get("control") or {}).get("label") or s.get("screen") or "") if x) for s in steps], open="#program")
    for w in (openemr.INSURANCE, openemr.WORKFLOW):
        add(w["id"], w["name"], f"{len(w['steps'])} steps in OpenEMR. A person approves each run; test systems only.", "Workflow", "Front desk" if w is openemr.INSURANCE else "Billing",
            steps=[s["say"].replace("{$", "{") for s in w["steps"]], open="#employees/" + ("insurance_check" if w is openemr.INSURANCE else "visit_fix"))
    inds = set(discovery.industries(db, org)) or {"healthcare"}
    for k, t in registry.all_templates().items():
        if t.industry in inds:
            add(f"template-{k}", t.name, t.purpose, "Agent template", t.industry.title(), steps=list(t.instructions), needs=list(t.permissions), open="")
    for x in db.scalars(select(me.Doc).where(me.Doc.org_key == org).order_by(me.Doc.id.desc())):
        add(f"doc-{x.id}", me.unseal(x.sealed).get("name", "Document"), {"viewer": "Everyone", "provider": "Providers, billing and admins", "biller": "Billing and admins", "admin": "Admins"}.get(x.who, x.who) + " can get answers from it.",
            "Document", "Assistant documents", x.created_by, x.created_at, doc=x.id, edit=user.role == "admin", open="/models/assistant")
    return out


def _fields(b: dict) -> dict:
    d = {"name": " ".join(str(b.get("name", "")).split())[:120], "category": " ".join(str(b.get("category", "")).split())[:40] or "General", "text": str(b.get("text", "")).strip()[:8000]}
    if not d["name"] or not d["text"]:
        raise ValueError("Give it a name and some text.")
    return d


@router.get("/api/ops/library")
def get_library(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {"items": library(db, org, u), "admin": u.role == "admin"}


@router.post("/api/ops/library")
async def add_item(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    try:
        d = _fields(await _body(request))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    x = m.OpsLibraryItem(org_key=org, sealed=m.seal(d), created_by=u.email)
    db.add(x)
    db.flush()
    al.audit(db, org, u.email, "library_saved", detail=f"prompt {x.id}")
    db.commit()
    return {"id": x.id}


def _item(db, org, u, iid):
    x = db.scalar(select(m.OpsLibraryItem).where(m.OpsLibraryItem.org_key == org, m.OpsLibraryItem.id == iid))
    if x is None:
        return None, JSONResponse({"error": "Not found."}, status_code=404)
    if u.role != "admin" and x.created_by != u.email:
        return None, JSONResponse({"error": "Only the person who saved it or an admin can change it."}, status_code=403)
    return x, None


@router.put("/api/ops/library/{iid}")
async def change_item(iid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    x, bad = _item(db, org, u, iid)
    if bad:
        return bad
    try:
        x.sealed = m.seal(_fields(await _body(request)))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    al.audit(db, org, u.email, "library_changed", detail=f"prompt {iid}")
    db.commit()
    return {"id": iid}


@router.delete("/api/ops/library/{iid}")
def drop_item(iid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    x, bad = _item(db, org, u, iid)
    if bad:
        return bad
    db.delete(x)
    al.audit(db, org, u.email, "library_deleted", detail=f"prompt {iid}")
    db.commit()
    return {"ok": True}


# ── one agent ──────────────────────────────────────────────────────────────────────────────────────────────

def _brief(wf: dict, a: int, b: int) -> str:
    return ", ".join(x if i == 0 else x[0].lower() + x[1:] for i, x in enumerate(s["brief"] for s in wf["steps"] if a <= s["n"] <= b))


def flow(key: str) -> dict:
    """How the agent works, top to bottom: {trigger, steps, ask, yes, no, end}. Each step is [title, what happens, the system it uses].
    The two EHR agents are read from the workflow they run; the rest say what their module does."""
    from clinic_program import openemr
    I, V = openemr.INSURANCE, openemr.WORKFLOW
    approve = "Does a person approve?"
    F = {
        "discovery": (["Your office works", "In the screens your staff agreed to have watched"],
                      [["Record the steps", "Which kind of screen and how long, never names or typing", "Browser extension"], ["Compare the work", "Slow steps, rework, retyping and denials, against your own best", ""],
                       ["Write a finding", "With the counts behind it and a suggested fix", ""]],
                      "Is it a real problem?", [["Hand it over", "To an agent that can do it, or to be built", ""]], [["Dismiss it", "It stays quiet unless the records change", ""]], "Decision recorded"),
        "insurance_check": (["A person approves the run", "One run for each appointment"],
                            [["Read the chart", _brief(I, 1, 3), "OpenEMR"], ["Ask the payer", _brief(I, 4, 7), "Payer portal"]],
                            "Is coverage active?", [["Write the result", _brief(I, 9, 11), "OpenEMR"], ["Save and check it", _brief(I, 12, 14), "OpenEMR"]],
                            [["Hand it to a person", "With what the payer said", ""]], "Appointment finished"),
        "record_repeat": (["Someone shows the task once", "With Record this task in the add-on"],
                          [["Save the steps", "Buttons and fields only, never what was typed", "Browser extension"], ["Build the workflow", "The steps become a repeatable task", ""], ["Practice run", "Every step is tried without saving", ""]],
                          "Did every step match?", [["Ready to run", "A person still approves each live run", ""]], [["Stop and explain", "It names the step that didn’t match", ""]], "Run recorded"),
        "autofill": (["Someone captures a page", "From the first system"], [["Keep the details", "Encrypted, for your organization only", "Browser extension"], ["Fill the second system", "It never presses submit", "Browser extension"]],
                     "Does it look right?", [["The person submits", "In the second system", ""]], [["The person corrects it", "Before anything is sent", ""]], "Form filled"),
        "trials": (["Someone picks a program", "A trial or a medicine program"], [["Read the criteria", "Age, diagnoses, medicines, lab values", "ClinicalTrials.gov"], ["Check each patient", "Every criterion: met, not met or unknown", ""]],
                   "Are all criteria met?", [["List as eligible", "A clinician confirms against the chart", ""]], [["Not eligible, or needs review", "With the reason for each criterion", ""]], "Screening list ready"),
        "vbc": (["A visit note is added", "By your team"], [["Find conditions", "Documented and addressed, but not coded", ""], ["Check the quote", "Dropped unless its exact words are in the note", ""]],
                "Does the coder accept?", [["Accepted", "Nothing is added to a claim by itself", ""]], [["Rejected", "With a reason, so patterns show", ""]], "Decision recorded"),
        "denials": (["A denial arrives", "In your payment files"], [["Read the claim", "What was billed and why it was refused", "Claim files"], ["Draft the fix", "Checked against coding rules first", ""]],
                    approve, [["Send it once", "Then match the payment", "Clearinghouse"]], [["Leave it", "With the reason it was turned down", ""]], "Claim settled"),
        "appeals": (["A denial needs a letter", "An appeal or a reconsideration"], [["Read the denial", "The payer’s reason and its policy", "Claim files"], ["Draft the letter", "Chart evidence is quoted exactly", "Language model"]],
                    approve, [["Letter ready to send", "", ""]], [["Leave it", "With the reason it was turned down", ""]], "Decision recorded"),
        "pre_send": (["Claims are ready to go", "A claim file or export"], [["Check every claim", "Codes, pairs, payer rules, filing limits", ""]],
                     "Is anything wrong?", [["Show the fix", "Most money first, before it is sent", ""]], [["Clear to send", "", ""]], "Batch checked"),
        "coding_feedback": (["Denials build up", "For the same kind of visit"], [["Group by provider", "Denied claims and the notes behind them", "Claim files"], ["Compare", "Against the clinic’s own overall rate", ""]],
                            "Is there a pattern?", [["Show the habit", "With the claims that show it", ""]], [["Say nothing", "", ""]], "Feedback ready"),
        "claim_follow_up": (["Time passes", "After a claim is sent"], [["Match claims to payments", "Which have no answer yet", "Claim files"]],
                            "Did the payer answer?", [["Nothing to do", "", ""]], [["List it for a person", "Oldest and largest first", ""]], "Follow-up list ready"),
        "visit_fix": (["A person approves the run", "One run for each visit"], [["Open the fee sheet", _brief(V, 1, 2), "OpenEMR"]],
                      "Is the screen as expected?", [["Fix the line", _brief(V, 4, 5), "OpenEMR"], ["Check it stayed", _brief(V, 6, 7), "OpenEMR"]], [["Hand it to a person", "Nothing is changed", ""]], "Visit finished"),
    }
    if key not in F:
        return {}
    t, steps, ask, yes, no, end = F[key]
    return {"trigger": t, "steps": steps, "ask": ask, "yes": yes, "no": no, "end": end}


BILLING = ("denials", "appeals", "pre_send", "coding_feedback", "claim_follow_up")


def _systems(db: Session, org: str, key: str) -> List[dict]:
    from clinic_program import registry
    from clinic_program.api import _has_claims
    from opsintel import chat
    test = al.is_sandbox(org)
    n = db.scalar(select(func.count(m.OpsObsEnrollment.id)).where(m.OpsObsEnrollment.org_key == org, m.OpsObsEnrollment.status == "active")) or 0
    ext = ["Browser extension", f"On {n} computer{'s' if n != 1 else ''}" if n else "Nobody has joined yet", "Connected" if n else "Not connected"]
    emr = ["OpenEMR", "Test system" if test else "Needs your EHR vendor’s permission", "Test" if test else "Not connected"]
    if key == "insurance_check":
        out = [emr, ["Payer portal", "A made-up portal for testing" if test else "Not set up", "Test" if test else "Not connected"], ext]
    elif key == "visit_fix":
        out = [emr, ext]
    elif key == "discovery":
        out = [ext] + [[c.name, c.kind + (", made-up data" if c.synthetic else ""), "Connected" if c.health == "ok" else "Needs attention" if c.health != "new" else "Not read yet"]
                       for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org))]
    elif key in ("record_repeat", "autofill"):
        out = [ext]
    elif key == "trials":
        out = [["ClinicalTrials.gov", "Public study records, read when asked", "Public"]]
    elif key in BILLING:
        has = _has_claims(db, org)
        out = [["Claim and payment files", "Added by your team", "Connected" if has else "Not connected"]]
        if key == "denials":
            c = registry._clearinghouse(org)
            out.append(["Clearinghouse", c["why"], "Test" if c["available"] else "Not connected"])
        if key == "appeals":
            on = chat.model_on(db, org)
            out.append(["Language model", "Drafts the letters", "Connected" if on else "Not connected"])
    else:
        out = []
    return [{"name": a, "sub": b, "status": s} for a, b, s in out]


def agent_view(db: Session, org: str, key: str) -> Optional[dict]:
    from clinic_program import agent_status, openemr, registry
    spec = next((a for a in agent_status.AGENTS if a[0] == key), None)
    if spec is None:
        return None
    templates, rid = spec[5], spec[6]
    now = next(a for a in _agents(db, org) if a["key"] == key)
    reg = next((r for r in registry.entries(db, org) if r.agent_id == rid), None) if rid else None
    runs = sorted([r for r in work(db, org, m.now() - dt.timedelta(days=90)) if r.get("agent") == key or (r.get("template") and r["template"] in templates)], key=lambda r: r["at"], reverse=True)
    wf = {"insurance_check": openemr.INSURANCE, "visit_fix": openemr.WORKFLOW}.get(key)
    traces = []
    if wf:
        J = openemr.EhrJob
        for j in db.scalars(select(J).where(J.org_key == org, J.workflow == wf["id"], J.log != "[]").order_by(J.id.desc()).limit(10)):
            traces.append({"id": f"job_{j.id:05d}", "sub": j.visit, "status": j.status, "at": _iso(j.updated_at), "note": agent_status._safe(j.escalation),
                           "steps": [{"n": s.get("n"), "say": next((x["brief"] for x in wf["steps"] if x["n"] == s.get("n")), ""), "ok": not str(s.get("outcome", "")).startswith(("stop", "fail")), "outcome": s.get("outcome", ""),
                                      "at": s.get("at")} for s in json.loads(j.log)]})
    A = al.AgentAudit
    versions = [{"what": {"approval_required": "Turned on: works, and a person approves", "shadow": "Set to suggestions only", "disabled": "Turned off"}.get(x.detail.split(": ")[-1], x.detail), "by": x.actor, "at": _iso(x.at)}
                for x in db.scalars(select(A).where(A.org_key == org, A.action == "program_registry_status", A.detail.like(f"{rid}: %")).order_by(A.id.desc()).limit(30))] if rid else []
    built = list(db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.template_key.in_(templates)))) if templates else []
    versions = [{"what": f"Version {x.version}, {x.approach}, {x.status}", "by": ALTHAIS, "at": _iso(x.updated_at)} for x in built] + versions
    a = registry.BY_ID.get(rid, {})
    can_on = bool(a.get("ehr_jobs") or a.get("case_kinds"))
    return {**now, "flow": flow(key), "systems": _systems(db, org, key), "runs": [{**r, "at": _iso(r["at"])} for r in runs if r["status"] not in ("approval", "queued")][:100],
            "waiting": [{**r, "at": _iso(r["at"])} for r in runs if r["status"] in ("approval", "queued")][:100], "traces": traces, "versions": versions, "steps": [s["say"].replace("{$", "{") for s in wf["steps"]] if wf else [],
            "stops": list(wf.get("stop_on") or []) if wf else [],
            "registry": {"id": rid, "status": reg.status, "can_turn_on": can_on, "eval_score": reg.eval_score if reg.eval_set else None, "min_eval": reg.min_eval, "eval_set": reg.eval_set, "runs_on": reg.runs_on, "tools": json.loads(reg.tools or "[]"),
                         "updated": _iso(reg.updated_at), "by": reg.updated_by} if reg else None}


@router.get("/api/ops/agent-view/{key}")
def get_agent(key: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    v = agent_view(db, org, key)
    db.commit()                       # the registry's rows are made the first time they are read
    return v if v is not None else JSONResponse({"error": "No such agent."}, status_code=404)


# ── the network ────────────────────────────────────────────────────────────────────────────────────────────

def network(db: Session, org: str) -> dict:
    """The parts and the links between them, as recorded. A link's "n" is what went over it (examples, runs, calls in the last 30 days), or
    None when that isn't counted. "live" means it works now; the others are links an agent is built to use but that aren't connected."""
    from modelengine import models as me
    month, nodes, links = m.now() - dt.timedelta(days=30), {}, []

    def node(key, col, kind, name, sub="", status="", live=True, href="", facts=()):
        nodes.setdefault(key, {"id": key, "col": col, "kind": kind, "name": name, "sub": sub, "status": status, "live": live, "href": href, "facts": [list(f) for f in facts if f[1] not in (None, "")]})
        return key

    def link(a, b, live=True, n=None, unit=""):
        links.append({"a": a, "b": b, "live": live, "n": n, "unit": unit})
    done = [r for r in work(db, org, month) if r["status"] in DONE]
    team = node("team", 3, "People", "Your team", "Decides what agents propose", "In charge", href="#approvals")
    for g in _agents(db, org):
        if g["hidden"]:
            continue
        runs = None if g["tracked"] == "none" else sum(r.get("agent") == g["key"] for r in done)
        a = node(f"agent-{g['key']}", 2, "Agent", g["name"], g["text"], "On" if g["on"] else "Off", g["on"], f"#employees/{g['key']}", [("What it does", g["about"]), ("Runs in 30 days", runs)])
        for x in _systems(db, org, g["key"]):
            on = x["status"] in ("Connected", "Test", "Public")
            k = node("sys-" + x["name"].lower().replace(" ", "-"), 0, "System", x["name"], x["sub"], x["status"], on, "#connections")
            link(k, a, on and g["on"], None)
        link(a, team, g["on"], runs, "runs")
    for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)):
        node("sys-" + c.name.lower().replace(" ", "-"), 0, "System", c.name, c.kind + (", made-up data" if c.synthetic else ""), "Connected" if c.health == "ok" else "Not read yet" if c.health == "new" else "Needs attention", c.health == "ok", "#connections")
    E, C = me.Example, me.Call
    files = {x.id: me.unseal(x.sealed).get("name", "File") for x in db.scalars(select(me.Source).where(me.Source.org_key == org).order_by(me.Source.id.desc()).limit(12))}
    talk = {x.workload_id: (me.unseal(x.sealed) or {}).get("title") for x in db.scalars(select(me.Studio).where(me.Studio.org_key == org).order_by(me.Studio.id))}
    calls = dict(db.execute(select(C.model_id, func.count(C.id)).where(C.org_key == org, C.created_at >= month).group_by(C.model_id)).all())
    models = list(db.scalars(select(me.Model).where(me.Model.org_key == org).order_by(me.Model.id.desc())))
    live = []
    for w in db.scalars(select(me.Workload).where(me.Workload.org_key == org).order_by(me.Workload.id.desc()).limit(12)):
        n = db.scalar(select(func.count(E.id)).where(E.org_key == org, E.workload_id == w.id, E.status == "ok")) or 0
        name = talk.get(w.id) or (me.unseal(w.sealed) or {}).get("name") or "Examples"
        d = node(f"data-{w.id}", 1, "Dataset", name, f"{n:,} examples", "In use" if any(x.workload_id == w.id for x in models) else "Not used yet", True, "#datasets", [("Examples", f"{n:,}")])
        for sid, k in db.execute(select(E.source_id, func.count(E.id)).where(E.org_key == org, E.workload_id == w.id, E.status == "ok").group_by(E.source_id)):
            if sid in files:
                link(node(f"file-{sid}", 0, "File", files[sid], "Added by your team", "Added", True, "#datasets"), d, True, k, "examples")
        mine = [x for x in models if x.workload_id == w.id]
        pick = next((x for x in mine if x.id == w.active_model_id), None) or next((x for x in mine if x.chosen), None) or (mine[0] if mine else None)
        if pick:
            on, acc = pick.id == w.active_model_id, json.loads(pick.metrics or "{}").get("accuracy")
            x = node(f"model-{pick.id}", 2, "Model", pick.public_id, name, "Live" if on else "Trained, not live", on, "#inference" if on else "#modelengine",
                     [("Accuracy", f"{acc * 100:.1f}%" if acc is not None else None), ("Calls in 30 days", f"{calls.get(pick.id, 0):,}" if on else None)])
            link(d, x, True, n, "examples")
            if on:
                live.append((x, calls.get(pick.id, 0)))
    keys = list(db.scalars(select(me.Key).where(me.Key.org_key == org, me.Key.revoked_at.is_(None))))
    if live:
        prog = node("programs", 3, "Programs", "Your programs", f"{len(keys)} API key{'s' if len(keys) != 1 else ''}", "Can call it" if keys else "No API key yet", bool(keys), "#inference",
                    [("Keys", ", ".join(k.name for k in keys[:6])), ("Last used", max((_iso(k.last_used_at) for k in keys if k.last_used_at), default=None))])
        for x, n in live:
            link(x, prog, bool(keys), n, "calls")
    return {"nodes": list(nodes.values()), "links": links, "actions": _actions(db, org, month)}


def _actions(db: Session, org: str, since: dt.datetime) -> List[dict]:
    """What agents can do in this organization's line of work, and how often each finished since then."""
    from clinic_program import openemr
    from opsintel import discovery, registry
    J, A, out = openemr.EhrJob, m.OpsAction, []
    ran = dict(db.execute(select(J.workflow, func.count(J.id)).where(J.org_key == org, J.status == "done", J.updated_at >= since).group_by(J.workflow)).all())
    did = dict(db.execute(select(A.action_key, func.count(A.id)).where(A.org_key == org, A.status == "done", A.executed_at >= since).group_by(A.action_key)).all())
    test, inds = al.is_sandbox(org), set(discovery.industries(db, org)) or {"healthcare"}
    if "healthcare" in inds:
        for w, about in ((openemr.INSURANCE, "Checks coverage on the payer's site and writes the answer on the appointment."), (openemr.WORKFLOW, "Corrects the visit behind a denied claim.")):
            out.append({"name": w["name"], "about": about, "system": "OpenEMR", "external": True, "always": True, "ready": test, "runs": ran.get(w["id"], 0), "undo": None})
    for i in sorted(inds & set(registry.names())):
        for a in registry.get(i).actions():
            out.append({"name": a.label, "about": a.description, "system": _title(a.table) if a.external and getattr(a, "table", "") else "Althais", "external": a.external, "always": a.ceiling == "supervised",
                        "ready": True, "runs": did.get(a.key, 0), "undo": a.reversible})
    return out


@router.get("/api/ops/network")
def get_network(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    out = network(db, org)
    db.commit()
    return out
