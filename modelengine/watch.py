"""What happens without anyone asking: grouping captured requests, noticing that a deployed model is getting worse, and starting builds.
Runs in the worker thread about twice a minute. Building by itself is an admin's choice, off to begin with, and stays under a monthly limit.
Putting a new model into use is a separate choice (runner.after)."""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from typing import List, Optional

from sqlalchemy import func, select

import agent_loop as al
import tenancy
from auth import SessionLocal
from modelengine import models as m
from modelengine import runner, scoring

NEW_ROWS = 40            # captured requests not yet in a workload, before grouping runs again
WINDOW = 200


def month_spent(db, org: str) -> float:
    first = m.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return sum(json.loads(c).get("spent") or 0 for c in db.scalars(select(m.Run.config).where(m.Run.org_key == org, m.Run.created_at >= first)))


def drift(db, org: str, w: m.Workload, x: m.Model) -> List[str]:
    """Signs that the model in use is doing worse than when it was tested, from its latest requests."""
    C = m.Call
    since = db.scalar(select(func.max(m.Deployment.created_at)).where(m.Deployment.org_key == org, m.Deployment.workload_id == w.id, m.Deployment.model_id == x.id)) or x.created_at
    rows = db.execute(select(C.confidence, C.route, C.review).where(C.org_key == org, C.workload_id == w.id, C.model_id == x.id, C.created_at >= since).order_by(C.id.desc()).limit(WINDOW)).all()
    out, s = [], json.loads(x.metrics)
    conf = [r.confidence for r in rows if r.confidence is not None]
    if len(conf) >= 50 and s.get("coverage") is not None:
        unsure = sum(c < x.threshold for c in conf) / len(conf)
        if unsure > 1 - s["coverage"] + .15:
            out.append(f"It is unsure of {unsure:.0%} of its last {len(conf)} requests; it was {1 - s['coverage']:.0%} when tested")
    marks = Counter(r.review for r in rows if r.route == "specialized" and r.review in ("right", "corrected"))
    n, wrong = sum(marks.values()), marks["corrected"]
    expect = 1 - (s.get("covered_accuracy") or s["accuracy"])
    if wrong >= 5 and scoring.wilson(wrong / n, n)[0] > expect:      # more than chance would give
        out.append(f"People corrected {wrong} of {n} checked answers; {expect:.0%} were wrong when tested")
    return out


def fresh(db, org: str, w: m.Workload, x: Optional[m.Model]) -> int:
    """Checked examples that arrived since this workload's last finished build began."""
    q = select(func.count(m.Example.id)).where(m.Example.org_key == org, m.Example.workload_id == w.id, m.Example.status == "ok")
    r = db.scalar(select(func.max(m.Run.created_at)).where(m.Run.org_key == org, m.Run.workload_id == w.id, m.Run.status == "done"))
    return db.scalar(q.where(m.Example.created_at > r) if r else q)


def next_step(db, org: str, w: m.Workload, cfg: dict) -> dict:
    """What this workload needs next, in words, and whether a build would start by itself."""
    E = m.Example
    n = dict(db.execute(select(E.status, func.count(E.id)).where(E.org_key == org, E.workload_id == w.id).group_by(E.status)).all())
    ok, waiting = n.get("ok", 0), n.get("not cleared", 0)
    test = db.scalar(select(func.count(E.id)).where(E.org_key == org, E.workload_id == w.id, E.status == "ok", E.split == "test"))
    x = db.scalar(select(m.Model).where(m.Model.org_key == org, m.Model.id == w.active_model_id)) if w.active_model_id else None
    runs = db.execute(select(m.Run.status, m.Run.created_at).where(m.Run.org_key == org, m.Run.workload_id == w.id).order_by(m.Run.id.desc()).limit(1)).first()
    signs, new = drift(db, org, w, x) if x else [], fresh(db, org, w, x)
    d = {"signs": signs, "new": new, "waiting": waiting, "build": ""}
    if runs and runs.status in ("queued", "running"):
        return {**d, "say": "Building"}
    if ok < runner.MIN_EXAMPLES or test < min(cfg["min_test"], 30):
        need = max(runner.MIN_EXAMPLES - ok, int((cfg["min_test"] - test) / .15), 1)
        return {**d, "say": f"About {need} more answered examples are needed" + (f"; {waiting} captured requests are waiting for a person's answer" if waiting else "")}
    recent = runs and runs.created_at > m.now() - dt.timedelta(hours=12)
    if x is None and (runs is None or (new >= cfg["retrain_rows"] and not recent)):
        return {**d, "say": "Ready to build", "build": "a new workload with enough examples" if runs is None else f"{new} new examples"}
    if x is not None and not recent and ((signs and new >= 20) or new >= cfg["retrain_rows"]):
        return {**d, "say": "Worth building again", "build": "; ".join(signs + [f"{new} new examples"])}
    return {**d, "say": ("Doing worse than when tested, and waiting for new examples" if signs else "In use") if x else "Built; waiting for new examples"}


def look_at(db, org: str) -> int:
    """One pass over one company. Returns how many builds it queued."""
    cfg, E, queued = runner.settings(db, org), m.Example, 0
    if runner.ready():
        return 0
    if cfg["capture"]:
        new = db.scalar(select(func.count(E.id)).where(E.org_key == org, E.origin == "capture", E.workload_id == 0, E.status.in_(("ok", "not cleared")), E.id > (cfg.get("seen") or 0)))
        if new >= NEW_ROWS:
            runner.discover(db, org)
            db.commit()
            al.audit(db, org, "model-engine", "me_grouped", detail=f"{new} new captured requests")
            db.commit()
    if not (cfg["auto_build"] or cfg["auto_retrain"]):
        return 0
    if month_spent(db, org) + cfg["budget_usd"] > cfg["monthly_usd"]:
        return 0
    for w in db.scalars(select(m.Workload).where(m.Workload.org_key == org, m.Workload.kind != "generation")).all():
        s = next_step(db, org, w, cfg)
        if s["build"] and cfg["auto_retrain" if w.active_model_id else "auto_build"]:
            db.add(m.Run(org_key=org, workload_id=w.id, config=json.dumps({"why": "Started by itself: " + s["build"]}), created_by="model-engine"))
            db.flush()
            al.audit(db, org, "model-engine", "me_build", detail=f"workload {w.id}")
            db.commit()
            queued += 1
            break                                            # one at a time, so the monthly limit is checked against what each really cost
    return queued


def look() -> int:
    with tenancy.system_session() as db:                     # across companies only to see who uses the engine
        orgs = list(db.scalars(select(m.Settings.org_key)))
    n = 0
    for org in orgs:
        with SessionLocal() as db:
            al.scope(db, org)
            try:
                n += look_at(db, org)
            except Exception as e:                           # noqa: BLE001  one company's trouble doesn't stop the others
                db.rollback()
                print(f"[MODEL ENGINE] watch: {type(e).__name__}", flush=True)
    return n
