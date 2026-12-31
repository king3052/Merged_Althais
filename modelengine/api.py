"""HTTP side of the model engine: the Models page (/models, shown in the console at /ops#modelengine), /api/engine/..., and the OpenAI-compatible
gateway at /api/engine/v1. Billers and admins read, try models and correct answers; only admins add data, build, deploy,
make keys or change permissions. Every query is scoped to the person's organization, or to the API key's."""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import os
import secrets
import time
import zipfile
from collections import Counter, defaultdict
from typing import List

from fastapi import APIRouter, Body, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from sqlalchemy import func, select
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

import agent_loop as al
import tenancy
from modelengine import assistant, catalog, cloud, data, gateway, providers, runner, samples, store, studio, watch
from modelengine import models as m
from opsintel.api import _db, _who

router = APIRouter()
MAX_FILE = 20 * 1024 * 1024


def bad(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


def _get(db, cls, org: str, rid):
    return db.scalar(select(cls).where(cls.org_key == org, cls.id == rid))


def _iso(d):
    return d.isoformat() + "Z" if d else None


def _model(x: m.Model, active=()) -> dict:
    return {"id": x.id, "public_id": x.public_id, "workload_id": x.workload_id, "run_id": x.run_id, "version": x.version, "status": x.status, "chosen": x.chosen,
            "what": runner.label({"kind": x.kind, "base": x.base}), "license": x.license, "threshold": x.threshold, "metrics": json.loads(x.metrics),
            "gates": json.loads(x.gates), "active": x.id in active, "created_at": _iso(x.created_at)}


def _run(r: m.Run) -> dict:
    d = m.unseal(r.sealed)
    d["trace"] = {k: len(t["steps"]) + len(t["frames"]) for k, t in (d.get("trace") or {}).items()}      # its size: studio_trace has the rest
    return {"id": r.id, "workload_id": r.workload_id, "status": r.status, "stage": r.stage, "error": r.error, "outcome": r.outcome, "config": json.loads(r.config),
            "report": d, "created_at": _iso(r.created_at), "started_at": _iso(r.started_at), "finished_at": _iso(r.finished_at)}


@router.get("/api/engine/state")
def state(request: Request, db=Depends(_db)):
    """Everything the tab shows, in one read."""
    u, org, err = _who(request, db)
    if err:
        return err
    q = lambda c: db.scalars(select(c).where(c.org_key == org).order_by(c.id.desc()))      # noqa: E731
    cfg, wl, mods = runner.settings(db, org), q(m.Workload).all(), q(m.Model).all()
    live = {w.active_model_id for w in wl if w.active_model_id}
    E = m.Example
    agg = {wid: (n, c, ms, a, b) for wid, n, c, ms, a, b in db.execute(select(
        E.workload_id, func.count(E.id), func.avg(E.ai_cost), func.avg(E.ai_ms), func.min(E.created_at), func.max(E.created_at)).where(
        E.org_key == org, E.status == "ok").group_by(E.workload_id))}
    checked = dict(db.execute(select(E.workload_id, func.count(E.id)).where(E.org_key == org, E.status == "ok", E.verified.is_(True)).group_by(E.workload_id)).all())
    C = m.Call
    calls = defaultdict(list)
    for wid, route, n, cost, ms, total, base, ti, to in db.execute(select(C.workload_id, C.route, func.count(C.id), func.avg(C.cost), func.avg(C.ms), func.sum(C.cost), func.sum(C.base_cost),
                                                                           func.sum(C.tokens_in), func.sum(C.tokens_out)).where(C.org_key == org).group_by(C.workload_id, C.route)):
        calls[wid].append({"route": route, "n": n, "cost": cost, "ms": ms, "total": total, "base": base, "tokens_in": ti, "tokens_out": to})
    month = m.now() - m.dt.timedelta(days=30)
    lately = {wid: (n, spent, first) for wid, n, spent, first in db.execute(select(C.workload_id, func.count(C.id), func.sum(C.cost), func.min(C.created_at)).where(
        C.org_key == org, C.route.in_(("frontier", "fallback")), C.created_at >= month).group_by(C.workload_id))}
    outside = [{"provider": p, "model": md, "n": n, "tokens_in": ti, "tokens_out": to, "cost": c, "ms": ms} for p, md, n, ti, to, c, ms in db.execute(select(
        C.provider, C.ai_model, func.count(C.id), func.sum(C.tokens_in), func.sum(C.tokens_out), func.sum(C.cost), func.avg(C.ms)).where(
        C.org_key == org, C.route.in_(("frontier", "fallback"))).group_by(C.provider, C.ai_model))]
    marks = defaultdict(Counter)
    for wid, rv, n in db.execute(select(C.workload_id, C.review, func.count(C.id)).where(C.org_key == org, C.review != "").group_by(C.workload_id, C.review)):
        marks[wid][rv] = n
    out = []
    for w in wl:
        d, (n, cost, ms, _, _) = m.unseal(w.sealed), agg.get(w.id, (0, None, None, None, None))
        best = next((x for x in mods if x.id == w.active_model_id), None) or next((x for x in mods if x.workload_id == w.id and x.chosen), None)
        mine = json.loads(best.metrics)["cost"] if best else None
        mk, seen = marks[w.id], marks[w.id]["right"] + marks[w.id]["corrected"]
        newer = db.scalar(select(func.count(E.id)).where(E.org_key == org, E.workload_id == w.id, E.origin == "correction", E.created_at > best.created_at)) if best else 0
        watch_ = []
        if w.active_model_id and mk["corrected"] >= 5 and mk["corrected"] / seen > 0.1:
            watch_.append(f"People corrected {mk['corrected']} of {seen} checked answers")
        if newer >= 20:
            watch_.append(f"{newer} new corrections since this model was trained")
        step = watch.next_step(db, org, w, cfg)
        watch_ = step["signs"] + ([f"{step['new']} new checked examples since the last build"] if step["build"] and best else []) or watch_
        sent, spent, first = lately.get(w.id, (0, None, None))
        usual = gateway.usual_cost(db, org, w.id)
        days = max(1.0, (m.now() - first).total_seconds() / 86400) if first else None
        out.append({"id": w.id, "next": step["say"], "waiting": step["waiting"], "outside_30d": {"n": sent, "cost": spent, "month": spent / days * 30 if spent is not None and days >= 7 else None}, "usual_cost": usual,
                    "name": d["name"], "kind": w.kind, "known": d["known"][:80], "examples": n, "checked": checked.get(w.id, 0), "cost_now": cost, "ms_now": ms,
                    "cost_model": mine, "saving_per_1000": None if cost is None or mine is None else (cost - mine) * 1000, "active_model_id": w.active_model_id,
                    "calls": calls[w.id], "enough": n >= runner.MIN_EXAMPLES, "retrain": watch_})
    p = cfg["provider"]
    return {"admin": u.role == "admin", "ready": runner.ready(), "workloads": sorted(out, key=lambda x: -x["examples"]), "models": [_model(x, live) for x in mods],
            "sources": [{"id": s.id, **m.unseal(s.sealed), "counts": json.loads(s.counts), "by": s.created_by, "created_at": _iso(s.created_at)} for s in q(m.Source)],
            "runs": [_run(r) for r in db.scalars(select(m.Run).where(m.Run.org_key == org).order_by(m.Run.id.desc()).limit(30))],
            "deployments": [{"workload_id": d.workload_id, "model_id": d.model_id, "action": d.action, "by": d.by, "at": _iso(d.created_at)} for d in q(m.Deployment)],
            "keys": [{"id": k.id, "name": k.name, "prefix": k.prefix, "last_used_at": _iso(k.last_used_at), "revoked": bool(k.revoked_at), "by": k.created_by} for k in q(m.Key)],
            "unrouted": calls[0], "outside": outside, "datasets": [{"id": x.id, "workload_id": x.workload_id, "run_id": x.run_id, "version": x.version, "counts": json.loads(x.counts), "created_at": _iso(x.created_at)} for x in q(m.Dataset)],
            "benchmarks": [{"id": x.id, "workload_id": x.workload_id, "run_id": x.run_id, "provider": x.provider, "model": x.ai_model, "n": x.n, "complete": x.complete, "tokens_in": x.tokens_in, "tokens_out": x.tokens_out,
                            "cost": x.cost, "metrics": {k: v for k, v in json.loads(x.metrics).items() if k != "per_class"}, "error": x.error, "dataset": x.dataset, "rows_sha": x.rows_sha[:12], "created_at": _iso(x.created_at)} for x in q(m.Benchmark)],
            "docs": [{"id": x.id, "name": m.unseal(x.sealed)["name"], "who": x.who, "by": x.created_by, "created_at": _iso(x.created_at)} for x in q(m.Doc)],
            "controls": runner.controls(), "live": runner.live(), "month_spent": watch.month_spent(db, org), "tools": assistant.TOOLS, "prices": {k: list(v) for k, v in providers.PRICES.items()},
            "connected": {k: {"may_train": bool(v.get("may_train")), "blocked": providers.why_not(cfg, k)} for k, v in providers.connections(cfg).items()},
            "cloud": {"name": (cfg["cloud"] or {}).get("name"), "gpu": (cfg["cloud"] or {}).get("gpu"), "key_set": bool((cfg["cloud"] or {}).get("key")), "blocked": cloud.why_not(cfg),
                      "gpus": {k: {g: list(x) for g, x in v.items()} for k, v in cloud.GPUS.items()}}, "catalog": catalog.table(), "router": {k: (cfg.get("router") or {}).get(k) for k in ("accuracy", "held_out")},
            "settings": {**{k: cfg[k] for k in runner.DEFAULTS if k not in runner.SECRET}, "provider": {"name": p.get("name"), "model": p.get("model"), "key_set": bool(p.get("key"))}},
            "providers": list(providers.HOSTS)}


# ── data ────────────────────────────────────────────────────────────────────────────────────────────────────────────

@router.post("/api/engine/upload")
def upload(request: Request, files: List[UploadFile] = File(...), may_train: str = Form(""), db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    if may_train != "yes":
        return bad("Confirm that your company may use this data, including the AI answers in it, to train its own models.")
    done = []
    for f in files:
        blob = f.file.read(MAX_FILE + 1)
        if len(blob) > MAX_FILE:
            return bad(f"{f.filename} is over 20 MB.", 413)
        try:
            rows = data.parse(f.filename or "", blob)
        except ValueError as e:
            return bad(f"{f.filename}: {e}")
        src = m.Source(org_key=org, sealed=m.seal({"name": f.filename}), created_by=u.email)
        db.add(src)
        db.flush()
        c = runner.add_rows(db, org, rows, src.id)
        src.counts = json.dumps(c)
        al.audit(db, org, u.email, "me_upload", detail=f"source {src.id}: {c['kept']} of {c['rows']} rows kept")
        done.append({"name": f.filename, **c})
    db.commit()
    return {"files": done, **_discover(db, org)}


def _discover(db, org: str) -> dict:
    try:
        n = runner.discover(db, org)
        db.commit()
        return {"workloads": n}
    except (ValueError, RuntimeError, TimeoutError) as e:
        db.rollback()
        return {"workloads": None, "note": str(e) or "Grouping took too long. Try again."}


@router.post("/api/engine/discover")
def rediscover(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    return err or _discover(db, org)


@router.get("/api/engine/unanswered")
def unanswered(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    q = select(m.Example).where(m.Example.org_key == org, m.Example.status.in_(("not cleared", "needs an answer", "conflicting answers", "refusal", "cut-off answer")))
    rows = db.scalars(q.order_by(m.Example.status != "not cleared", m.Example.split != "test", m.Example.id).limit(25)).all()       # held-out rows first: they are what proves a model
    return {"total": db.scalar(select(func.count()).select_from(q.subquery())),
            "rows": [{"id": r.id, "why": r.status, "workload_id": r.workload_id, **{k: v for k, v in m.unseal(r.sealed).items() if k in ("i", "ai")}} for r in rows]}


@router.post("/api/engine/examples/{rid}")
def give_answer(rid: int, request: Request, b: dict = Body(...), db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    r, y = _get(db, m.Example, org, rid), str(b.get("answer") or "").strip()
    if r is None or not y:
        return bad("Write the right answer first." if r else "Not found.", 400 if r else 404)
    r.sealed, r.status, r.verified = m.seal({**m.unseal(r.sealed), "y": y}), "ok", True
    al.audit(db, org, u.email, "me_answer", detail=f"example {rid}")
    db.commit()
    return {"ok": True}


@router.delete("/api/engine/sources/{sid}")
def remove_source(sid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    s = _get(db, m.Source, org, sid)
    if s is None:
        return bad("Not found.", 404)
    n = db.query(m.Example).filter(m.Example.org_key == org, m.Example.source_id == sid).delete()
    db.delete(s)
    al.audit(db, org, u.email, "me_source_deleted", detail=f"source {sid}: {n} examples")
    db.commit()
    return {"deleted": n, **_discover(db, org)}


@router.post("/api/engine/workloads/{wid}/name")
def rename(wid: int, request: Request, b: dict = Body(...), db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    w, name = _get(db, m.Workload, org, wid), str(b.get("name") or "").strip()[:80]
    if w is None or not name:
        return bad("Not found." if w is None else "Type a name.", 404 if w is None else 400)
    w.sealed = m.seal({**m.unseal(w.sealed), "name": name})
    db.commit()
    return {"ok": True}


# ── build ───────────────────────────────────────────────────────────────────────────────────────────────────────────

LIMITS = {"target": (0.5, 1.0), "tolerance": (0.0, 0.2), "bench_rows": (10, 5000), "bench_usd": (0.01, 1000), "max_rounds": (1, 20), "patience": (1, 5), "retrain_rows": (20, 100000), "monthly_usd": (0, 100000), "min_test": (10, 5000), "min_valid": (0.5, 1.0), "max_p95_ms": (10, 60000), "minutes": (1, 240),
          "budget_usd": (0.01, 1000), "compute_per_hour": (0.001, 100), "price_in": (0, 1000), "price_out": (0, 1000)}


def _numbers(b: dict, allowed) -> dict:
    out = {}
    for k in allowed:
        if k in b and b[k] in (None, "") and k.startswith("price"):
            out[k] = None
        elif k in b and b[k] not in (None, ""):
            lo, hi = LIMITS[k]
            try:
                v = float(b[k])
            except (TypeError, ValueError):
                raise ValueError(f"{k.replace('_', ' ')} must be a number.")
            if not lo <= v <= hi:
                raise ValueError(f"{k.replace('_', ' ')} must be between {lo} and {hi}.")
            out[k] = int(v) if k in ("min_test", "max_p95_ms", "bench_rows", "max_rounds", "patience", "retrain_rows") else v
    return out


@router.post("/api/engine/workloads/{wid}/build")
def build(wid: int, request: Request, b: dict = Body(default={}), db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    if runner.ready():
        return bad(runner.ready(), 503)
    if _get(db, m.Workload, org, wid) is None:
        return bad("Not found.", 404)
    if db.scalar(select(m.Run.id).where(m.Run.org_key == org, m.Run.workload_id == wid, m.Run.status.in_(("queued", "running")))):
        return bad("A build for this workload is already under way.", 409)
    try:
        cfg = _numbers(b, ("target", "minutes", "budget_usd", "max_rounds"))
    except ValueError as e:
        return bad(str(e))
    r = m.Run(org_key=org, workload_id=wid, config=json.dumps(cfg), created_by=u.email)
    db.add(r)
    db.flush()
    al.audit(db, org, u.email, "me_build", detail=f"run {r.id}, workload {wid}")
    db.commit()
    runner.wake()
    return {"run_id": r.id}


@router.post("/api/engine/runs/{rid}/cancel")
def cancel(rid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    r = _get(db, m.Run, org, rid)
    if r is None or r.status not in ("queued", "running"):
        return bad("That build isn't running.", 409)
    r.status, r.finished_at = "cancelled", m.now()
    db.commit()
    return {"ok": True}


# ── registry and deployment ─────────────────────────────────────────────────────────────────────────────────────────

@router.get("/api/engine/models/{mid}")
def model_detail(mid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    x = _get(db, m.Model, org, mid)
    return {**_model(x), "sha": x.sha, "training": m.unseal(x.params)} if x else bad("Not found.", 404)


def _switch(db, org, u, w: m.Workload, mid: int, action: str):
    runner.switch(db, org, w, mid, action, u.email)
    return {"ok": True}


@router.post("/api/engine/models/{mid}/deploy")
def deploy(mid: int, request: Request, db=Depends(_db)):
    """The approval gate: a person puts a model into use, and only one that passed every check."""
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    x = _get(db, m.Model, org, mid)
    if x is None:
        return bad("Not found.", 404)
    try:
        runner.deploy(db, org, x, u.email)
    except ValueError as e:
        return bad(str(e), 409)
    return {"ok": True}


@router.post("/api/engine/models/{mid}/benchmark")
def run_benchmark(mid: int, request: Request, db=Depends(_db)):
    """Measure the chosen outside models against this one on the held-out rows, without training anything."""
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    x, cfg = _get(db, m.Model, org, mid), runner.settings(db, org)
    if x is None:
        return bad("Not found.", 404)
    if providers.why_not(cfg) and not any(not providers.why_not(cfg, n.split("/")[0]) for n in cfg["bench"]):
        return bad("Connect an outside provider and choose its models under Security and Permissions first.", 409)
    if db.scalar(select(m.Run.id).where(m.Run.org_key == org, m.Run.workload_id == x.workload_id, m.Run.status.in_(("queued", "running")))):
        return bad("A build for this workload is already under way.", 409)
    r = m.Run(org_key=org, workload_id=x.workload_id, config=json.dumps({"mode": "benchmark", "model_id": mid}), created_by=u.email)
    db.add(r)
    db.flush()
    al.audit(db, org, u.email, "me_benchmark", detail=f"run {r.id}, model {mid}")
    db.commit()
    runner.wake()
    return {"run_id": r.id}


@router.post("/api/engine/workloads/{wid}/{action}")
def rollback(wid: int, action: str, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    w = _get(db, m.Workload, org, wid)
    if w is None or action not in ("rollback", "stop"):
        return bad("Not found.", 404)
    if not w.active_model_id:
        return bad("Nothing is deployed for this workload.", 409)
    if action == "stop":
        return _switch(db, org, u, w, 0, "stop")
    # replay the history as a stack: each rollback steps back one more deployment
    stack = []
    for d in db.scalars(select(m.Deployment).where(m.Deployment.org_key == org, m.Deployment.workload_id == wid).order_by(m.Deployment.id)):
        if d.action == "deploy" and (not stack or stack[-1] != d.model_id):
            stack.append(d.model_id)
        elif d.action == "rollback" and stack:
            stack.pop()
    if len(stack) < 2:
        return bad("There is no earlier version to go back to.", 409)
    return _switch(db, org, u, w, stack[-2], "rollback")


@router.get("/api/engine/models/{mid}/download")
def download(mid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    x = _get(db, m.Model, org, mid)
    if x is None:
        return bad("Not found.", 404)
    try:
        return _zip(db, org, u, x.public_id, [x], None)
    except (RuntimeError, OSError):
        return bad("The model's files are missing.", 404)


def _zip(db, org: str, u, name: str, mods: List[m.Model], router_dir):
    """Models as a folder a company can run on its own machine: files, server, container recipe and instructions. Weights of a base model
    aren't included; they are downloaded from its publisher under its own license."""
    import tempfile
    card = lambda x, d: {"id": x.public_id, "dir": d, "threshold": x.threshold, "workload": x.workload_id, "base": x.base, "license": x.license, "sha": x.sha}      # noqa: E731
    dirs = [(x, store.ensure(db, org, x.folder), "" if router_dir is None else x.public_id) for x in mods]
    fd, path = tempfile.mkstemp(suffix=".zip")
    with os.fdopen(fd, "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        def put(folder, at):
            for base, _, names in os.walk(folder):
                for n in names:
                    p = os.path.join(base, n)
                    z.write(p, os.path.join(name, at, os.path.relpath(p, folder)))
        for x, folder, at in dirs:
            put(folder, at)
        if router_dir is None:
            z.writestr(name + "/card.json", json.dumps(card(mods[0], ".")))
        else:
            put(router_dir, "router")
            z.writestr(name + "/bundle.json", json.dumps({"router": "router", "models": {str(x.workload_id): card(x, at) for x, _, at in dirs}}, indent=1))
        z.write(os.path.join(runner.HERE, "mlcore.py"), name + "/mlcore.py")
        z.write(os.path.join(os.path.dirname(runner.HERE), "requirements-ml.txt"), name + "/requirements-ml.txt")
        z.writestr(name + "/Dockerfile", "FROM python:3.13-slim\nWORKDIR /app\nCOPY requirements-ml.txt .\nRUN pip install --no-cache-dir -r requirements-ml.txt\nCOPY . .\nRUN useradd -m app && chown -R app /app\n"
                   "USER app\nENV HOST=0.0.0.0 PORT=8080\nCMD [\"python\", \"mlcore.py\", \"http\", \".\"]\n")
        z.writestr(name + "/README.txt", name + "\n\n" + "".join(f"{x.public_id}\n  Base model: {x.base or 'none (trained from scratch)'}\n  License of the base: {x.license}\n" for x in mods) +
                   "\nRun it on your own machine:\n  python -m venv env && env/bin/pip install -r requirements-ml.txt\n" +
                   ("  echo \"your text\" | env/bin/python mlcore.py predict .\n" if router_dir is None else "") +
                   "\nAs a server that works with OpenAI-compatible programs (http://127.0.0.1:8080/v1):\n  ALTHAIS_KEY=choose-a-long-secret env/bin/python mlcore.py http .\n\n"
                   f"Or in a container:\n  docker build -t {name} . && docker run -p 127.0.0.1:8080:8080 -e ALTHAIS_KEY=choose-a-long-secret {name}\n\n"
                   "Always set ALTHAIS_KEY before letting other machines reach it. A request it isn't sure of gets error 422, never a guess.\n"
                   "The first run downloads the base model, if there is one. After that it works offline (set HF_HUB_OFFLINE=1).\n"
                   "The models were trained on redacted text, so redact names and numbers before you send them text.\n")
    al.audit(db, org, u.email, "me_download", detail=f"models {[x.id for x in mods]}")
    db.commit()
    return FileResponse(path, media_type="application/zip", filename=name + ".zip", background=BackgroundTask(os.unlink, path))


@router.get("/api/engine/bundle")
def bundle(request: Request, db=Depends(_db)):
    """Every model in use, with the router, to run on the company's own machine."""
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    ids = select(m.Workload.active_model_id).where(m.Workload.org_key == org, m.Workload.active_model_id != 0)
    mods, r = db.scalars(select(m.Model).where(m.Model.org_key == org, m.Model.id.in_(ids))).all(), runner.settings(db, org).get("router")
    if not mods or not r:
        return bad("Nothing is deployed yet.", 409)
    if any(x.base and catalog.MODELS.get(x.base, {}).get("license") not in catalog.OPEN for x in mods):
        return bad("A model in use has a base whose license doesn't allow this.", 409)
    try:
        return _zip(db, org, u, "company-models", mods, store.ensure(db, org, r["dir"]))
    except (RuntimeError, OSError):
        return bad("The model's files are missing.", 404)


# ── using models ────────────────────────────────────────────────────────────────────────────────────────────────────

@router.post("/api/engine/play")
def play(request: Request, b: dict = Body(...), db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    msgs = ([{"role": "system", "content": str(b["system"])}] if b.get("system") else []) + [{"role": "user", "content": str(b.get("text") or "")}]
    try:
        return gateway.answer(db, org, msgs, restricted=bool(b.get("restricted")))
    except ValueError as e:
        return bad(str(e))


@router.get("/api/engine/calls")
def recent(request: Request, only: str = "", db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    q = select(m.Call).where(m.Call.org_key == org)
    if only == "review":
        q = q.where(m.Call.review == "open")
    return {"calls": [{"id": c.id, "workload_id": c.workload_id, "route": c.route, "reason": c.reason, "confidence": c.confidence, "ms": round(c.ms, 1), "review": c.review,
                       "at": _iso(c.created_at), **{k: v for k, v in m.unseal(c.sealed).items() if k in ("i", "o")}} for c in db.scalars(q.order_by(m.Call.id.desc()).limit(50))]}


@router.post("/api/engine/calls/{cid}")
def judge(cid: int, request: Request, b: dict = Body(...), db=Depends(_db)):
    """A person says an answer was right, or gives the right one. Either way it becomes a checked example for the next build."""
    u, org, err = _who(request, db)
    if err:
        return err
    c = _get(db, m.Call, org, cid)
    if c is None:
        return bad("Not found.", 404)
    try:
        runner.judge(db, org, c, str(b.get("answer") or ""), bool(b.get("right")))
    except ValueError as e:
        return bad(str(e))
    al.audit(db, org, u.email, "me_" + c.review, detail=f"call {cid}")
    db.commit()
    return {"ok": True, "review": c.review}


@router.post("/api/engine/keys")
def new_key(request: Request, b: dict = Body(...), db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    name = str(b.get("name") or "").strip()[:80]
    if not name:
        return bad("Name the key after the program that will use it.")
    raw = "alt_" + secrets.token_urlsafe(32)
    db.add(m.Key(org_key=org, name=name, prefix=raw[:10], token_hash=hashlib.sha256(raw.encode()).hexdigest(), created_by=u.email))
    al.audit(db, org, u.email, "me_key_created", detail=raw[:10])
    db.commit()
    return {"key": raw}


@router.delete("/api/engine/keys/{kid}")
def revoke(kid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    k = _get(db, m.Key, org, kid)
    if k is None:
        return bad("Not found.", 404)
    k.revoked_at = k.revoked_at or m.now()
    al.audit(db, org, u.email, "me_key_revoked", detail=k.prefix)
    db.commit()
    return {"ok": True}


@router.post("/api/engine/settings")
def change_settings(request: Request, b: dict = Body(...), db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    try:
        ch = _numbers(b, LIMITS)
    except ValueError as e:
        return bad(str(e))
    ch.update({k: b[k] is True for k in ("external_ok", "cloud_ok", "capture", "offload", "auto_build", "auto_retrain", "assistant_external") if k in b})
    now = runner.settings(db, org)
    if "approval" in b:
        if b["approval"] not in ("person", "auto"):
            return bad("Approval is by a person, or automatic.")
        ch["approval"] = b["approval"]
    if isinstance(b.get("tools"), list):
        ch["tools"] = [t for t in assistant.TOOLS if t in b["tools"]]
    if isinstance(b.get("connections"), dict):               # {provider: {key, may_train}}: no key keeps the saved one, remove deletes it
        cons = dict(now["connections"])
        for k, v in b["connections"].items():
            if k not in providers.HOSTS or not isinstance(v, dict):
                return bad("Choose one of the listed providers.")
            if v.get("remove"):
                cons.pop(k, None)
                if now["provider"].get("name") == k:
                    ch["provider"] = {}
                continue
            key = str(v.get("key") or "").strip() or (providers.connections(now).get(k) or {}).get("key")
            if key:
                cons[k] = {"key": key, "may_train": v.get("may_train", (cons.get(k) or {}).get("may_train")) is True}
        ch["connections"] = cons
    if isinstance(b.get("bench"), list):
        names = [str(x).strip()[:120] for x in b["bench"] if str(x).strip()][:6]
        if any(providers.split(now, x) is None for x in names):
            return bad("Name benchmark models like openai/gpt-6.2-sol.")
        ch["bench"] = ["/".join(providers.split(now, x)) for x in names]
    if isinstance(b.get("prices"), dict):
        try:
            ch["prices"] = {str(k)[:120]: [float(v[0]), float(v[1])] for k, v in b["prices"].items()}
        except (TypeError, ValueError, IndexError, KeyError):
            return bad("A price is two numbers: dollars per million tokens in, and out.")
        if any(not 0 <= x <= 1000 for v in ch["prices"].values() for x in v):
            return bad("Prices must be between 0 and 1000.")
    if isinstance(b.get("cloud"), dict):
        c, old = b["cloud"], now["cloud"] or {}
        if c.get("name") and (c["name"] not in cloud.GPUS or c.get("gpu") not in cloud.GPUS[c["name"]]):
            return bad("Choose one of the listed GPUs.")
        same = c.get("name") == old.get("name")
        ch["cloud"] = {"name": c["name"], "gpu": c["gpu"], **{k: str(c.get(k) or "").strip() or (old.get(k) if same else None) for k in ("key", "key_id")}} if c.get("name") else {}
    if isinstance(b.get("provider"), dict):
        p, old = b["provider"], now["provider"]
        if p.get("name") and p["name"] not in providers.HOSTS:
            return bad("Choose one of the listed providers.")
        same = p.get("name") == old.get("name")              # a key is never carried over to a different company
        ch["provider"] = {"name": p.get("name"), "model": str(p.get("model") or "").strip()[:100], "key": str(p.get("key") or "").strip() or (old.get("key") if same else None) or (now["connections"].get(p.get("name")) or {}).get("key")}
    runner.save_settings(db, org, **ch)
    al.audit(db, org, u.email, "me_settings", detail="changed " + ", ".join(sorted(ch)) + (f"; external {'on' if ch['external_ok'] else 'off'}" if "external_ok" in ch else ""))
    db.commit()
    return {"ok": True}


# ── the OpenAI-compatible gateway ───────────────────────────────────────────────────────────────────────────────────

def _oai(msg: str, code: int, kind: str, **more) -> JSONResponse:
    return JSONResponse({"error": {"message": msg, "type": kind, **more}}, status_code=code)


def _keyed(request: Request, db):
    raw = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    k = tenancy.owned(db, select(m.Key).where(m.Key.token_hash == hashlib.sha256(raw.encode()).hexdigest(), m.Key.revoked_at.is_(None))) if raw.startswith("alt_") else None
    if k is not None:
        k.last_used_at = m.now()
        db.commit()
    return k


@router.get("/api/engine/v1/models")
def v1_models(request: Request, db=Depends(_db)):
    k = _keyed(request, db)
    if k is None:
        return _oai("Invalid API key.", 401, "invalid_request_error")
    ids = select(m.Workload.active_model_id).where(m.Workload.org_key == k.org_key, m.Workload.active_model_id != 0)
    return {"object": "list", "data": [{"id": "auto", "object": "model", "owned_by": "althais"}] + [
        {"id": x.public_id, "object": "model", "owned_by": "you", "created": int(x.created_at.timestamp())} for x in db.scalars(select(m.Model).where(m.Model.org_key == k.org_key, m.Model.id.in_(ids)))]}


@router.post("/api/engine/v1/chat/completions")
def v1_chat(request: Request, b: dict = Body(...), db=Depends(_db)):
    k = _keyed(request, db)
    if k is None:
        return _oai("Invalid API key.", 401, "invalid_request_error")
    if not isinstance(b.get("messages"), list):
        return _oai("\"messages\" must be a list.", 400, "invalid_request_error")
    if (b.get("n") or 1) != 1:
        return _oai("One answer at a time: leave out \"n\".", 400, "invalid_request_error")
    try:
        r = gateway.answer(db, k.org_key, b["messages"], model=str(b.get("model") or "auto"), key_id=k.id, extra=b,
                           restricted=request.headers.get("x-althais-restricted", "").lower() in ("1", "true", "yes"))
    except ValueError as e:
        return _oai(str(e), 400, "invalid_request_error")
    if r["route"] == "error":
        return _oai(r["reason"], 502, "upstream_error", call_id=r["call_id"])
    if not r["ok"]:                                          # never an empty answer that a program could mistake for a real one
        return _oai("No model could answer this reliably. It is waiting for a person under Models > Engine details > AI Playground.", 422, "needs_human_review", reason=r["reason"], call_id=r["call_id"])
    head = {"id": f"chatcmpl-{r['call_id']}", "created": int(time.time()), "model": r["model"]}
    usage = {"prompt_tokens": r["tokens_in"], "completion_tokens": r["tokens_out"], "total_tokens": r["tokens_in"] + r["tokens_out"]}
    more = {k_: r[k_] for k_ in ("route", "reason", "confidence", "workload", "ms", "call_id", "asked")}
    msg = {"role": "assistant", "content": r["text"] or (None if r["message"].get("tool_calls") else ""), **r["message"]}
    if not b.get("stream"):
        return {**head, "object": "chat.completion", "choices": [{"index": 0, "finish_reason": r["finish"], "message": msg}], "usage": usage, "althais": more}

    # the whole answer is made first (it has to be checked and its names put back), then sent in the form streaming programs expect
    def events():
        for n, t in enumerate(msg.get("tool_calls") or []):
            t["index"] = n
        chunk = {**head, "object": "chat.completion.chunk"}
        yield {**chunk, "choices": [{"index": 0, "delta": msg, "finish_reason": None}]}
        yield {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": r["finish"]}], "althais": more}
        if (b.get("stream_options") or {}).get("include_usage"):
            yield {**chunk, "choices": [], "usage": usage}
    return StreamingResponse((f"data: {x if isinstance(x, str) else json.dumps(x)}\n\n" for x in [*events(), "[DONE]"]), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@router.post("/api/engine/v1/feedback")
def v1_feedback(request: Request, b: dict = Body(...), db=Depends(_db)):
    """The company's program passes on what a person decided: {"id": "chatcmpl-12", "correct": "the right answer"} or {"id": ..., "right": true}."""
    k = _keyed(request, db)
    if k is None:
        return _oai("Invalid API key.", 401, "invalid_request_error")
    n = str(b.get("id") or "").removeprefix("chatcmpl-")
    c = _get(db, m.Call, k.org_key, int(n)) if n.isascii() and n.isdigit() and len(n) < 16 else None
    if c is None:
        return _oai("That request wasn't found.", 404, "invalid_request_error")
    y = b.get("correct")
    try:
        r = runner.judge(db, k.org_key, c, y if isinstance(y, str) else json.dumps(y) if y is not None else "", b.get("right") is True)
    except ValueError as e:
        return _oai(str(e), 400, "invalid_request_error")
    al.audit(db, k.org_key, "key " + k.prefix, "me_" + r, detail=f"call {c.id}")
    db.commit()
    return {"ok": True, "review": r}


# ── the Models chat ─────────────────────────────────────────────────────────────────────────────────────────────────

def _session(db, org: str, u, sid: int):
    """A person's own conversation: nobody else in the company sees it."""
    return db.scalar(select(m.Studio).where(m.Studio.org_key == org, m.Studio.id == sid, m.Studio.user == u.email, m.Studio.hidden.is_(False)))


def _studio(db, org: str, s: m.Studio, after: int = 0) -> dict:
    """A conversation with the real builds and models its messages point to."""
    d, w = m.unseal(s.sealed), _get(db, m.Workload, org, s.workload_id) if s.workload_id else None
    wid = w.id if w else -1
    runs = db.scalars(select(m.Run).where(m.Run.org_key == org, m.Run.workload_id == wid).order_by(m.Run.id)).all()
    mods = db.scalars(select(m.Model).where(m.Model.org_key == org, m.Model.workload_id == wid).order_by(m.Model.id)).all()
    return {"id": s.id, "title": d["title"], "opts": d["opts"], "sample": d.get("sample"), "try": samples.SAMPLES[d["sample"]]["try"] if d.get("sample") else "", "ended": d.get("ended", 0),
            "kind": w.kind if w else "", "known": m.unseal(w.sealed)["known"][:80] if w else [], "active": w.active_model_id if w else 0, "running": next((r.id for r in runs if r.status in ("queued", "running")), 0),
            "turns": studio.turns(db, org, s, after), "runs": {r.id: _run(r) for r in runs}, "models": {x.id: {**_model(x, {w.active_model_id}), "has_files": bool(x.chosen)} for x in mods}}


@router.get("/api/engine/studio")
def studio_list(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    cfg = runner.settings(db, org)
    rows = db.scalars(select(m.Studio).where(m.Studio.org_key == org, m.Studio.user == u.email, m.Studio.hidden.is_(False)).order_by(m.Studio.updated_at.desc()).limit(200)).all()
    busy = set(db.scalars(select(m.Run.workload_id).where(m.Run.org_key == org, m.Run.status.in_(("queued", "running")))))
    built = defaultdict(list)
    for r in db.scalars(select(m.Run).where(m.Run.org_key == org, m.Run.workload_id.in_([s.workload_id for s in rows if s.workload_id])).order_by(m.Run.id)):
        built[r.workload_id].append({"id": r.id, "status": r.status, "why": json.loads(r.config).get("why") or ""})
    return {"admin": u.role == "admin", "ready": runner.ready(), "cloud": cloud.why_not(cfg), "samples": samples.table(), "min": runner.MIN_EXAMPLES,
            "sessions": [{"id": s.id, "title": m.unseal(s.sealed)["title"], "at": _iso(s.updated_at), "busy": bool(s.workload_id) and s.workload_id in busy, "runs": built[s.workload_id] if s.workload_id else []} for s in rows]}


@router.get("/api/engine/studio/samples/{key}")
def studio_sample(key: str, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    if key not in samples.SAMPLES:
        return bad("Not found.", 404)
    f, rows = io.StringIO(), samples.rows(key)
    w = csv.DictWriter(f, list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return StreamingResponse(iter([f.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="sample-{key}.csv"'})


@router.post("/api/engine/studio")
def studio_message(request: Request, session: int = Form(0), text: str = Form(""), sample: str = Form(""), mode: str = Form(""), place: str = Form(""), deploy: str = Form(""),
                   may_train: str = Form(""), files: List[UploadFile] = File(default=[]), db=Depends(_db)):
    """One message: what it says, any files, and the reply with what was really done."""
    u, org, err = _who(request, db)
    if err:
        return err
    if not (text.strip() or files or sample):
        return bad("Type a message or attach a file.")
    if files and u.role != "admin":
        return bad("Only an admin can add training data.", 403)
    if files and may_train != "yes":
        return bad("Confirm that your company may use this data to train its own models.")
    if len(files) > 10:
        return bad("Attach up to 10 files at a time.")
    got = []
    for f in files:
        blob = f.file.read(MAX_FILE + 1)
        if len(blob) > MAX_FILE:
            return bad(f"{f.filename} is over 20 MB.", 413)
        got.append((f.filename or "data", blob))
    opts = {**({"place": place} if place in ("local", "cloud") else {}), **({"deploy": deploy == "yes"} if deploy in ("yes", "no") else {})}
    try:
        c = studio.message(db, org, u, session, text, got, sample, opts, "test" if mode == "test" else "")
    except LookupError:
        return bad("That conversation was deleted.", 404)
    except ValueError as e:
        db.rollback()
        return bad(str(e))
    return {**_studio(db, org, c.s), **({"live": c.live} if hasattr(c, "live") else {})}


@router.get("/api/engine/studio/{sid}")
def studio_open(sid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    s = _session(db, org, u, sid)
    return _studio(db, org, s) if s else bad("Not found.", 404)


@router.delete("/api/engine/studio/{sid}")
def studio_delete(sid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    s = _session(db, org, u, sid)
    if s is None:
        return bad("Not found.", 404)
    studio.remove(db, org, s, u.email)
    return {"ok": True}


@router.post("/api/engine/studio/{sid}/turns/{tid}")
def studio_correct(sid: int, tid: int, request: Request, b: dict = Body(...), db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    s = _session(db, org, u, sid)
    t = db.scalar(select(m.Turn).where(m.Turn.org_key == org, m.Turn.studio_id == sid, m.Turn.id == tid)) if s else None
    if t is None:
        return bad("Not found.", 404)
    try:
        studio.correct(db, org, s, u.email, t, str(b.get("answer") or "")[:20000])
    except ValueError as e:
        db.rollback()
        return bad(str(e))
    return _studio(db, org, s)


@router.get("/api/engine/studio/{sid}/runs/{rid}")
def studio_trace(sid: int, rid: int, request: Request, db=Depends(_db)):
    """One build's training, step by step, as the training process recorded it."""
    u, org, err = _who(request, db)
    if err:
        return err
    s = _session(db, org, u, sid)
    r = db.scalar(select(m.Run).where(m.Run.org_key == org, m.Run.id == rid, m.Run.workload_id == s.workload_id)) if s and s.workload_id else None
    if r is None:
        return bad("Not found.", 404)
    tr = m.unseal(r.sealed).get("trace") or {}
    if not tr:                                               # built before steps were recorded: the setups it tried were kept with each model
        for x in db.scalars(select(m.Model).where(m.Model.org_key == org, m.Model.run_id == rid).order_by(m.Model.id)):
            ts = m.unseal(x.params).get("trials") or []
            if ts:
                tr[f"m{x.id}"] = {"kind": "tries", "what": runner.label({"kind": x.kind, "base": x.base}), "steps": [], "val": 0, "of": len(ts),
                                  "frames": [{"step": n + 1, "params": t["params"], "score": t["cv_f1"], "read": []} for n, t in enumerate(ts)]}
    ids = {i for t in tr.values() for i in [t["val"], *(k for f in t["frames"] for k in f["read"])] if i}
    text = {x.id: m.unseal(x.sealed) for x in db.scalars(select(m.Example).where(m.Example.org_key == org, m.Example.id.in_(ids)))}
    return {"id": rid, "status": r.status, "traces": tr, "texts": {i: {"i": d["i"][:1500], "y": d["y"][:1500]} for i, d in text.items()}}


@router.get("/api/engine/studio/{sid}/events")
async def studio_events(sid: int, request: Request, after: int = 0):
    """Server-sent events while a build runs: the run as the engine records it, each second it changes, then the messages the build ended with.
    Every read opens its own short session and checks the person again, so a long build never holds a database connection."""
    def look():
        from auth import SessionLocal
        with SessionLocal() as db:
            u, org, err = _who(request, db)
            s = None if err else _session(db, org, u, sid)
            if s is None:
                return None
            r = db.scalar(select(m.Run).where(m.Run.org_key == org, m.Run.workload_id == (s.workload_id or -1)).order_by(m.Run.id.desc()).limit(1))
            if r is None:
                return {"run": None, "over": True}
            return {"run": _run(r), "over": r.status == "cancelled" or (r.status in ("done", "failed") and (m.unseal(s.sealed).get("ended", 0) >= r.id or r.finished_at < m.now() - m.dt.timedelta(minutes=2)))}
    if await run_in_threadpool(look) is None:
        return bad("Not found.", 404)

    async def events():
        was, quiet = "", 0
        while not await request.is_disconnected():
            x = await run_in_threadpool(look)
            if x is None:
                break
            now = json.dumps(x["run"])
            if now != was:
                yield f"event: run\ndata: {now}\n\n"
                was, quiet = now, 0
            if x["over"]:
                yield "event: end\ndata: {}\n\n"
                break
            quiet += 1
            if quiet % 15 == 0:
                yield ": still here\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ── the assistant and its documents ─────────────────────────────────────────────────────────────────────────────────

@router.post("/api/engine/docs")
def add_docs(request: Request, files: List[UploadFile] = File(...), who: str = Form("biller"), db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    if who not in ("viewer", "provider", "biller", "admin"):
        return bad("Choose who may use it.")
    n = 0
    for f in files:
        blob = f.file.read(MAX_FILE + 1)
        if len(blob) > MAX_FILE:
            return bad(f"{f.filename} is over 20 MB.", 413)
        try:
            n += assistant.add_doc(db, org, f.filename or "document", blob, who, u.email)
        except ValueError as e:
            db.rollback()
            return bad(f"{f.filename}: {e}")
    al.audit(db, org, u.email, "me_docs", detail=f"{len(files)} documents, {n} passages")
    db.commit()
    return {"passages": n}


@router.delete("/api/engine/docs/{did}")
def drop_doc(did: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    d = _get(db, m.Doc, org, did)
    if d is None:
        return bad("Not found.", 404)
    db.query(m.Passage).filter(m.Passage.org_key == org, m.Passage.doc_id == did).delete()
    db.delete(d)
    al.audit(db, org, u.email, "me_doc_deleted", detail=f"document {did}")
    db.commit()
    return {"ok": True}


@router.get("/api/engine/assistant")
def chat_history(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "viewer")
    if err:
        return err
    rows = db.scalars(select(m.Chat).where(m.Chat.org_key == org, m.Chat.user == u.email).order_by(m.Chat.id.desc()).limit(30)).all()
    return {"turns": [{"id": r.id, "at": _iso(r.created_at), **m.unseal(r.sealed)} for r in reversed(rows)]}


@router.post("/api/engine/assistant")
def chat_ask(request: Request, b: dict = Body(...), db=Depends(_db)):
    u, org, err = _who(request, db, "viewer")
    if err:
        return err
    q = str(b.get("question") or "").strip()
    if not q or len(q) > assistant.MAX_QUESTION:
        return bad("Ask a question of up to 4,000 characters.")
    try:
        r = assistant.ask(db, org, u, q)
    except ValueError as e:
        return bad(str(e))
    db.commit()
    return r


@router.delete("/api/engine/assistant")
def chat_clear(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "viewer")
    if err:
        return err
    db.query(m.Chat).filter(m.Chat.org_key == org, m.Chat.user == u.email).delete()
    db.commit()
    return {"ok": True}


# ── the page ────────────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("/models/assistant", response_class=HTMLResponse)
def assistant_page(request: Request, db=Depends(_db)):
    """The assistant by itself, for employees who don't use the rest of the console."""
    return page(request, db, "viewer")


@router.get("/models", response_class=HTMLResponse)
def models_page(request: Request, db=Depends(_db)):
    """The chat where people build models."""
    return page(request, db, "biller", "studio.html")


@router.get("/models/engine", response_class=HTMLResponse)
def engine_page(request: Request, db=Depends(_db)):
    """Everything behind it: data, training runs, benchmarks, permissions."""
    return page(request, db, "biller")


def page(request: Request, db, level: str, file: str = "page.html"):
    u, org, err = _who(request, db, level)
    if u is None:
        return RedirectResponse("/login?next=/ops%23modelengine" if level == "biller" else "/login?next=/models/assistant", status_code=302)
    if err:
        return HTMLResponse("<p style=\"font:14px system-ui;padding:24px\">" + json.loads(err.body)["error"] + "</p>", status_code=err.status_code)
    import lost_money as lm
    with open(os.path.join(runner.HERE, file), encoding="utf-8") as f:
        return HTMLResponse(f.read().replace("/*STYLE*/", lm.STYLE).replace("/*ONLY*/", "1" if level == "viewer" else "0"), headers={"Cache-Control": "no-store"})
