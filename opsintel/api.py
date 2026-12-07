"""HTTP side of the operational intelligence platform: /api/ops/... and the /ops app (its own product, with its own
shell; /v4/intelligence in the EMR just opens it).

Who can do what (auth.ROLE_LEVELS):
    biller and up   read everything for their own organization, run discovery, accept or dismiss findings
    admin           add connectors, sync them, load the synthetic demos
Every query is scoped to the person's organization (billing_activation.org_of) and the session is pinned to it
(agent_loop.scope), which on Postgres also turns on row-level security. Every /api call is in the access log (audit.py);
connector changes, syncs, discovery runs and decisions are also in the hash-chained agent audit log.
"""
from __future__ import annotations

import html
import json
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func, select

import agent_loop as al
from opsintel import connectors as cx
from opsintel import discovery, ingest, migrations, registry, roi, synthetic
from opsintel import graph as gr
from opsintel import models as m
from opsintel import views as vw

router = APIRouter()

try:
    migrations.migrate()
except Exception as _e:                      # a startup problem here mustn't take the app down
    print(f"[OPS] migrations not applied: {type(_e).__name__}: {_e}", flush=True)


def _db():
    from auth import get_db
    yield from get_db()


def _who(request: Request, db, level: str = "biller"):
    """(user, org, error response): the same checks as agent_review._who."""
    from auth import ROLE_LEVELS, current_user
    import billing_activation as ba
    u = current_user(request, db)
    if not u:
        return None, None, JSONResponse({"error": "Not signed in."}, status_code=401)
    if ROLE_LEVELS.get(u.role or "viewer", 0) < ROLE_LEVELS[level]:
        return u, None, JSONResponse({"error": "Admins only." if level == "admin" else "Billers and admins only."}, status_code=403)
    org = ba.org_of(u)
    if org.startswith("user:"):
        return u, None, JSONResponse({"error": "Add your organization's name in Settings first."}, status_code=400)
    al.scope(db, org)
    return u, org, None


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}


def _connector_view(c: m.OpsConnector, last: Optional[m.OpsSyncRun] = None) -> dict:
    return {"id": c.id, "name": c.name, "kind": c.kind, "industry": c.industry, "access": c.access, "health": c.health,
            "synthetic": bool(c.synthetic), "simulated": bool(c.simulated), "last_sync_at": c.last_sync_at.isoformat() if c.last_sync_at else None,
            "last_error": c.last_error, "push": cx.KINDS[c.kind].push,
            "last_run": None if not last else {"id": last.id, "status": last.status, "received": last.received, "created": last.created,
                                               "updated": last.updated, "unchanged": last.unchanged, "rejected": last.rejected, "error": last.error}}


def _connector(db, org: str, cid: int) -> Optional[m.OpsConnector]:
    return db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.id == cid))


def _last_run(db, org: str, cid: int) -> Optional[m.OpsSyncRun]:
    return db.scalar(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == org, m.OpsSyncRun.connector_id == cid).order_by(m.OpsSyncRun.id.desc()).limit(1))


def _run_view(r: m.OpsSyncRun) -> dict:
    return {"id": r.id, "status": r.status, "received": r.received, "created": r.created, "updated": r.updated,
            "unchanged": r.unchanged, "rejected": r.rejected, "error": r.error}


# ── Systems ────────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("/api/ops/connectors")
def list_connectors(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    rows = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org).order_by(m.OpsConnector.id)).all()
    return {"connectors": [_connector_view(c, _last_run(db, org, c.id)) for c in rows],
            "kinds": {k: {"push": v.push} for k, v in cx.KINDS.items()},
            "industries": {n: registry.get(n).label for n in registry.names()}}


@router.post("/api/ops/connectors")
async def add_connector(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    kind, industry, config = str(b.get("kind", "")), str(b.get("industry", "")), b.get("config") or {}
    if not isinstance(config, dict):
        return JSONResponse({"error": "config must be an object."}, status_code=400)
    once = {}
    if kind == "webhook":
        config["secret"] = secrets.token_hex(32)       # made here, shown once, sealed at rest
        once["secret"] = config["secret"]
    if kind == "database" and config.get("url"):
        return JSONResponse({"error": "Put the connection string in an environment variable and give its name as url_env."}, status_code=400)
    try:
        row = ingest.create_connector(db, org, name=str(b.get("name", ""))[:128], kind=kind, industry=industry, config=config, actor=u.email)
    except (cx.ConnectorError, KeyError) as e:
        return JSONResponse({"error": str(e).strip("'\"")}, status_code=400)
    except PermissionError as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    out = {"connector": _connector_view(row)}
    if once:
        out["webhook"] = {"url": f"/api/ops/webhook/{row.id}?org={org}", "secret": once["secret"],
                          "header": "X-Althais-Signature: sha256=<HMAC-SHA256 of the raw body, hex>",
                          "note": "Copy the secret now: it isn't shown again."}
    return out


@router.post("/api/ops/connectors/{cid}/sync")
def sync_connector(cid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    row = _connector(db, org, cid)
    if row is None:
        return JSONResponse({"error": "No such connector."}, status_code=404)
    try:
        run = ingest.sync(db, org, row, u.email)
    except cx.ConnectorError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"run": _run_view(run), "connector": _connector_view(row, run)}


@router.post("/api/ops/connectors/{cid}/push")
async def push_records(cid: int, request: Request, db=Depends(_db)):
    """The browser extension (or any signed-in client) sends records it read, with the person's own session."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    row = _connector(db, org, cid)
    if row is None or row.kind != "extension":
        return JSONResponse({"error": "No such extension connector."}, status_code=404)
    b = await _body(request)
    try:
        run = ingest.receive(db, org, row, b.get("records"), u.email)
    except cx.ConnectorError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"run": _run_view(run)}


@router.post("/api/ops/webhook/{cid}")
async def webhook(cid: int, request: Request, org: str = "", db=Depends(_db)):
    """A source system posts records here, signed with the connector's secret. No session: the signature is the proof."""
    raw = await request.body()
    if len(raw) > 10 * 1024 * 1024:
        return JSONResponse({"error": "Too large."}, status_code=413)
    al.scope(db, org)
    row = _connector(db, org, cid) if org else None
    conn = ingest.connector_of(row) if row is not None and row.kind == "webhook" else None
    if conn is None or not conn.verify(raw, request.headers.get("x-althais-signature", "")):
        return JSONResponse({"error": "Unknown webhook or bad signature."}, status_code=401)   # same answer either way
    try:
        body = json.loads(raw.decode() or "{}")
        run = ingest.receive(db, org, row, body.get("records") if isinstance(body, dict) else body, "webhook")
    except (ValueError, cx.ConnectorError) as e:
        return JSONResponse({"error": str(e)[:300]}, status_code=400)
    return {"run": _run_view(run)}


@router.post("/api/ops/demo/{industry}")
def load_demo(industry: str, request: Request, db=Depends(_db)):
    """A CSV connector holding SYNTHETIC data with known problems planted (synthetic.PLANTED), synced at once."""
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if industry not in synthetic.GENERATORS:
        return JSONResponse({"error": "No demo for that industry."}, status_code=404)
    name = f"SYNTHETIC {industry} demo"
    row = db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.name == name))
    if row is None:
        row = ingest.create_connector(db, org, name=name, kind="csv", industry=industry, actor=u.email, synthetic=True, simulated=True,
                                      config={"tables": synthetic.GENERATORS[industry](), "cursor_fields": synthetic.CURSORS[industry]})
    run = ingest.sync(db, org, row, u.email)
    return {"connector": _connector_view(row, run), "run": _run_view(run), "planted": synthetic.PLANTED[industry]}


# ── Discover ───────────────────────────────────────────────────────────────────────────────────────────────────

@router.post("/api/ops/discover")
def discover(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return discovery.run(db, org, u.email)


@router.get("/api/ops/findings")
def findings(request: Request, state: str = "open", db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    q = select(m.OpsFinding).where(m.OpsFinding.org_key == org)
    if state != "all":
        q = q.where(m.OpsFinding.state.in_(state.split(",")))
    rows = db.scalars(q.order_by(m.OpsFinding.score.desc())).all()
    return {"findings": [discovery.view_row(r, full=True) for r in rows]}


@router.post("/api/ops/findings/{fid}/{action}")
def decide(fid: int, action: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    state = {"accept": "accepted", "dismiss": "dismissed", "reopen": "open"}.get(action)
    if not state:
        return JSONResponse({"error": "accept, dismiss or reopen"}, status_code=400)
    try:
        r = discovery.decide(db, org, fid, state, u.email)
    except LookupError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    return {"finding": discovery.view_row(r)}


# ── Knowledge, Agents, Overview, Impact ────────────────────────────────────────────────────────────────────────

@router.get("/api/ops/graph")
def graph(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    out = {}
    for ind in discovery.industries(db, org):
        ad = registry.get(ind)
        g = gr.load(db, org, ind)
        methods = dict(db.execute(select(m.OpsRelation.method, func.count()).where(m.OpsRelation.org_key == org).group_by(m.OpsRelation.method)).all())
        out[ind] = {"label": ad.label, "entity_types": ad.entity_types, "relation_types": ad.relation_types, **g.counts(),
                    "relation_methods": methods, "synthetic_only": ad.synthetic_only}
    return {"industries": out}


def _ctx(db, org: str, industry: str):
    if industry not in discovery.industries(db, org):          # strict industry separation, within this org only
        return None
    return vw.Ctx(db, org, industry)


@router.get("/api/ops/views/{view}")
def intel_view(view: str, request: Request, industry: str = "", db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if view not in vw.VIEWS:
        return JSONResponse({"error": "knowledge, process, inefficiency or agents"}, status_code=404)
    inds = discovery.industries(db, org)
    if not industry and inds:                                  # start where the most open problems are
        counts = dict(db.execute(select(m.OpsFinding.industry, func.count()).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(("open", "accepted")))
                                 .group_by(m.OpsFinding.industry)).all())
        industry = sorted(inds, key=lambda i: (-counts.get(i, 0), i))[0]
    c = _ctx(db, org, industry)
    if c is None:
        return {"industries": {n: registry.get(n).label for n in inds}, "industry": "", "nodes": [], "edges": []}
    return {"industries": {n: registry.get(n).label for n in inds}, "industry": c.industry, **vw.VIEWS[view](c),
            "synthetic_only": c.ad.synthetic_only, "synthetic": any(x.synthetic for x in c.connectors.values())}


@router.get("/api/ops/expand")
def intel_expand(request: Request, industry: str, node: str, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    c = _ctx(db, org, industry)
    return vw.expand(c, node) if c else JSONResponse({"error": "Not connected."}, status_code=404)


@router.get("/api/ops/node")
def intel_node(request: Request, industry: str, id: str, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    c = _ctx(db, org, industry)
    return vw.detail(c, id) if c else JSONResponse({"error": "Not connected."}, status_code=404)


@router.get("/api/ops/card")
def intel_card(request: Request, industry: str, id: str, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    c = _ctx(db, org, industry)
    n = vw.card(c, id) if c else None
    return n if n else JSONResponse({"error": "Not found."}, status_code=404)


@router.get("/api/ops/search")
def intel_search(request: Request, industry: str, q: str = "", db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    c = _ctx(db, org, industry)
    return {"results": vw.search(c, q) if c else []}


def _agents(db, org: str) -> list:
    rows = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(("open", "accepted")))).all()
    by: dict = {}
    for r in rows:
        if r.agent_template:
            d = by.setdefault(r.agent_template, {"findings": 0, "dollars": 0.0})
            d["findings"] += 1
            d["dollars"] += r.impact_dollars
    present = set(discovery.industries(db, org))
    out = []
    for key, t in registry.all_templates().items():
        if t.industry not in present and key not in by:
            continue
        rec = by.get(key)
        out.append({**t.model_dump(), "state": "proposed" if rec else "available", "recommended_by": rec or {"findings": 0, "dollars": 0.0}})
    return sorted(out, key=lambda a: (a["state"] != "proposed", -a["recommended_by"]["dollars"]))


@router.get("/api/ops/agents")
def agents(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {"agents": _agents(db, org), "states": ["proposed", "testing", "approved", "active", "paused"],
            "note": "Phase 1 recommends agents. Testing, approval and activation arrive with the Agent engine (docs/OPS_PLATFORM.md, Phase 2)."}


@router.get("/api/ops/overview")
def overview(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    rows = [discovery.view_row(r) for r in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))]
    live = [r for r in rows if r["state"] in ("open", "accepted")]
    ents = db.scalar(select(func.count()).select_from(m.OpsEntity).where(m.OpsEntity.org_key == org)) or 0
    health = {}
    for c in cons:
        health[c.health] = health.get(c.health, 0) + 1
    return {"systems": {"connected": len(cons), "health": health, "synthetic": sum(1 for c in cons if c.synthetic),
                        "simulated": sum(1 for c in cons if c.simulated)},
            "records": ents, "findings": {"open": len(live), "verified": sum(1 for r in live if r["status"] == "verified"),
                                          "hypothesis": sum(1 for r in live if r["status"] == "hypothesis")},
            "impact": roi.totals(rows), "agents": {"proposed": sum(1 for a in _agents(db, org) if a["state"] == "proposed"), "active": 0},
            "top": sorted(live, key=lambda r: -r["score"])[:5], "role": u.role}


@router.get("/api/ops/activity")
def activity(request: Request, limit: int = 20, db=Depends(_db)):
    """What happened, newest first: syncs, discoveries, agents recommended, decisions. Built from the org's own rows."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    iso = lambda t: (t.isoformat() + "Z") if t else None   # noqa: E731 (stored as naive UTC)
    names = {c.id: c.name for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org))}
    items = []
    for r in db.scalars(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == org).order_by(m.OpsSyncRun.id.desc()).limit(limit)):
        ok = r.status in ("ok", "partial")
        items.append({"kind": "sync", "at": iso(r.finished_at or r.started_at), "pill": "Synced" if ok else "Failed", "tone": "green" if ok else "red",
                      "title": f"Data synced from {names.get(r.connector_id, 'a system')}" if ok else f"Sync failed: {names.get(r.connector_id, 'a system')}",
                      "sub": f"{r.created} new, {r.updated} changed, {r.unchanged} unchanged" + (f", {r.rejected} rejected" if r.rejected else "") if ok else r.error[:120]})
    rows = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org).order_by(m.OpsFinding.id.desc()).limit(200)).all()
    templates, first_by_agent = registry.all_templates(), {}
    for f in rows:
        items.append({"kind": "finding", "at": iso(f.created_at), "pill": "Discovered" if f.status == "verified" else "Hypothesis",
                      "tone": "orange" if f.status == "verified" else "blue", "title": "Inefficiency discovered" if f.status == "verified" else "Pattern worth checking",
                      "sub": f.title, "finding": f.id})
        if f.decided_by and f.state in ("accepted", "dismissed"):
            items.append({"kind": "decision", "at": iso(f.updated_at), "pill": f.state.title(), "tone": "green" if f.state == "accepted" else "gray",
                          "title": f"Finding {f.state} by {f.decided_by.split('@')[0]}", "sub": f.title, "finding": f.id})
        if f.agent_template and f.state in ("open", "accepted"):
            if f.agent_template not in first_by_agent or f.created_at < first_by_agent[f.agent_template]:
                first_by_agent[f.agent_template] = f.created_at
    for key, at in first_by_agent.items():
        t = templates.get(key)
        if t:
            items.append({"kind": "agent", "at": iso(at), "pill": "Proposed", "tone": "purple", "title": f"Agent recommended: {t.name}", "sub": t.purpose})
    items.sort(key=lambda x: x["at"] or "", reverse=True)
    return {"items": items[:limit]}


# ── the page ───────────────────────────────────────────────────────────────────────────────────────────────────

@router.get("/ops", response_class=HTMLResponse)
def page(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad is not None and u is None:
        return RedirectResponse("/login?next=/ops", status_code=303)
    if bad is not None:
        return HTMLResponse(html.escape(json.loads(bad.body).get("error", "Not allowed.")), status_code=bad.status_code)
    from opsintel.page import PAGE
    me = {"name": u.full_name or u.email.split("@")[0], "email": u.email, "role": u.role, "org": u.organization}
    me_json = json.dumps(me).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")   # safe inside <script>
    return HTMLResponse(PAGE.replace("__ME__", me_json), headers={"Cache-Control": "no-store"})
