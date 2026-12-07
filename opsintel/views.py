"""Intelligence views: the graphs the /ops Intelligence workspace draws, built from the org's own records.

    knowledge    systems -> entity types -> entity types, with record counts (expand a type into its records)
    process      the adapter's process stages, with how many cases reached each and how long each step took
    inefficiency discovered problems -> the entity types they affect, where they concentrate, the agent that fixes them
    agents       agents -> the problems they'd resolve -> the process stages they act at

Nothing here is drawn by hand. Counts come from the graph tables, durations from record timestamps (adapter Stage
resolvers), problems from stored findings and their evidence, agents from the registry. Every edge says how it is known:
    verified        a key match between records, or a record's own provenance (which system it came from)
    inferred        computed from timestamps or a statistical pattern, or backed by a hypothesis-level finding
    recommendation  an agent the discovery engine proposes; nothing has acted
    instance        a type and one of its records
    flow            the order of process stages

The core imports no industry module: adapters supply stages, labels and the stage each finding belongs to.
"""
from __future__ import annotations

import datetime as dt
import statistics
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsintel import graph as gr
from opsintel import models as m
from opsintel import registry

RECORDS_PER_EXPAND = 24
NEIGHBORS_PER_EXPAND = 30
CONCENTRATION_SHARE = 0.6          # a neighbor shared by at least this share of a finding's evidence "concentrates" it
CONCENTRATION_MIN = 2


def _title(s: str) -> str:
    return s.replace("_", " ").strip().capitalize()


def _money(v: float) -> str:
    if not v:
        return "$0"
    return f"${v / 1000:.1f}K".replace(".0K", "K") if abs(v) >= 1000 else f"${v:,.0f}"


def _ts(s: str) -> Optional[dt.datetime]:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _dur(hours: float) -> str:
    if hours < 1:
        return "same day" if hours == 0 else "<1h"
    return f"{hours:.0f}h" if hours < 48 else f"{hours / 24:.0f}d"


class Ctx:
    """Everything one request needs, loaded once and only for this org and industry."""

    def __init__(self, db: Session, org: str, industry: str):
        self.db, self.org, self.industry = db, org, industry
        self.ad = registry.get(industry)
        self.g = gr.load(db, org, industry)
        self.connectors = {c.id: c for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.industry == industry))}
        rows = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.industry == industry,
                                                     m.OpsFinding.state.in_(("open", "accepted"))).order_by(m.OpsFinding.score.desc())).all()
        self.findings = [(r, m.unseal(r.body)) for r in rows]
        self.cited: Dict[str, List[int]] = defaultdict(list)
        for r, b in self.findings:
            for ev in b.get("evidence", []):
                self.cited[ev].append(r.id)
        self.by_id = {r.id: (r, b) for r, b in self.findings}
        self.templates = {t.key: t for t in self.ad.agent_templates()}
        self.recommended: Dict[str, List[int]] = defaultdict(list)
        for r, _ in self.findings:
            if r.agent_template:
                self.recommended[r.agent_template].append(r.id)

    # ── nodes ────────────────────────────────────────────────────────────────────────────────────────────────
    def type_node(self, etype: str) -> dict:
        n = self.g.counts()["entities"].get(etype, 0)
        issues = {fid for k, fids in self.cited.items() if k.split(":", 1)[0] == etype for fid in fids}
        return {"id": f"type:{etype}", "kind": "entity", "label": _title(etype), "sub": self.ad.entity_types.get(etype, ""),
                "metric": f"{n:,}", "metricLabel": "records", "expandable": n > 0,
                "badges": [{"text": f"{len(issues)} issue{'s' if len(issues) != 1 else ''}", "tone": "orange"}] if issues else []}

    def record_node(self, etype: str, ext_id: str) -> dict:
        attrs = self.g.get(etype, ext_id) or {}
        title, sub = self.ad.record_label(etype, ext_id, attrs)
        n_issues = len(self.cited.get(f"{etype}:{ext_id}", []))
        prov = self.g.provenance.get((etype, ext_id), {})
        return {"id": f"rec:{etype}:{ext_id}", "kind": "record", "label": title, "sub": sub, "type": _title(etype), "expandable": True,
                "synthetic": bool(prov.get("synthetic")), "missing": not attrs and (etype, ext_id) not in self.g.nodes,
                "badges": [{"text": f"{n_issues} issue{'s' if n_issues != 1 else ''}", "tone": "orange"}] if n_issues else []}

    def finding_node(self, fid: int) -> dict:
        r, b = self.by_id[fid]
        im = b.get("impact", {})
        metric = _money(r.impact_dollars) if r.impact_dollars else (f"{im.get('hours', 0):.0f}h" if im.get("hours") else f"{r.frequency}×")
        return {"id": f"find:{fid}", "kind": "inefficiency", "label": r.title, "sub": _title(r.rule), "metric": metric,
                "metricLabel": ("observed" if r.impact_basis == "observed" else "estimated") if r.impact_dollars else ("hours" if im.get("hours") else "records"),
                "status": r.status, "expandable": True}

    def agent_node(self, key: str) -> dict:
        t = self.templates[key]
        rec = self.recommended.get(key, [])
        dollars = sum(self.by_id[f][0].impact_dollars for f in rec)
        return {"id": f"agent:{key}", "kind": "agent", "label": t.name, "sub": t.purpose, "status": "proposed" if rec else "available",
                "metric": _money(dollars) if dollars else (f"{len(rec)}" if rec else ""), "metricLabel": "addressable" if dollars else ("findings" if rec else ""),
                "expandable": True}

    def system_node(self, cid: int) -> dict:
        c = self.connectors[cid]
        n = sum(1 for p in self.g.provenance.values() if p.get("connector_id") == cid)
        badges = [{"text": c.health, "tone": {"ok": "green", "degraded": "orange", "failing": "red"}.get(c.health, "gray")}]
        return {"id": f"sys:{cid}", "kind": "system", "label": c.name, "sub": f"{c.kind} · read-only", "metric": f"{n:,}", "metricLabel": "records",
                "synthetic": bool(c.synthetic), "badges": badges, "expandable": True}

    # ── process ──────────────────────────────────────────────────────────────────────────────────────────────
    def process_stats(self):
        stages = self.ad.process_stages()
        reached: Dict[str, int] = Counter()
        waits: Dict[Tuple[str, str], List[float]] = defaultdict(list)
        for aid, attrs in self.g.entities(self.ad.process_anchor):
            at = {s.key: s.resolve(self.g, aid, attrs) for s in stages}
            for s in stages:
                if at[s.key]:
                    reached[s.key] += 1
                    if s.after and at.get(s.after):
                        a, b = _ts(at[s.after]), _ts(at[s.key])
                        if a and b and b >= a:
                            waits[(s.after, s.key)].append((b - a).total_seconds() / 3600)
        return stages, reached, waits


def _edge(src: str, dst: str, label: str, kind: str, count: int = 0) -> dict:
    return {"id": f"{src}>{dst}>{label}", "source": src, "target": dst, "label": label, "kind": kind, "count": count}


# ══ views ══════════════════════════════════════════════════════════════════════════════════════════════════════

def knowledge(c: Ctx) -> dict:
    counts = c.g.counts()
    types = [t for t in c.ad.entity_types if counts["entities"].get(t)]
    nodes = [c.system_node(cid) for cid in c.connectors] + [c.type_node(t) for t in types]
    edges = []
    for cid in c.connectors:
        per = Counter(k[0] for k, p in c.g.provenance.items() if p.get("connector_id") == cid)
        for t, n in per.items():
            edges.append(_edge(f"sys:{cid}", f"type:{t}", "", "provenance", n))   # counts are in the panel; no label clutter
    agg: Dict[Tuple[str, str, str], List] = defaultdict(lambda: [0, set()])
    for src, outs in c.g.out.items():
        for rtype, dst, meta in outs:
            if src[0] in types and dst[0] in types:
                a = agg[(src[0], rtype, dst[0])]
                a[0] += 1
                a[1].add(meta.get("method", "key_match"))
    for (s, r, d), (n, methods) in agg.items():
        edges.append(_edge(f"type:{s}", f"type:{d}", f"{r.replace('_', ' ')} · {n:,}", "verified" if methods <= {"key_match"} else "inferred", n))
    return {"nodes": nodes, "edges": edges}


def process(c: Ctx) -> dict:
    stages, reached, waits = c.process_stats()
    nodes, edges = [], []
    for s in stages:
        issues = [r.id for r, _ in c.findings if c.ad.finding_stage.get(r.rule) == s.key]
        nodes.append({"id": f"stage:{s.key}", "kind": "workflow", "label": s.label, "sub": s.description, "metric": f"{reached.get(s.key, 0):,}",
                      "metricLabel": "cases", "expandable": bool(issues),
                      "badges": [{"text": f"{len(issues)} issue{'s' if len(issues) != 1 else ''}", "tone": "orange"}] if issues else []})
        if s.after:
            w = waits.get((s.after, s.key), [])
            label = f"{reached.get(s.key, 0):,} cases" + (f" · median {_dur(statistics.median(w))}" if w else "")
            edges.append(_edge(f"stage:{s.after}", f"stage:{s.key}", label, "inferred", reached.get(s.key, 0)))
    for r, _ in c.findings:
        st = c.ad.finding_stage.get(r.rule)
        if st:
            nodes.append(c.finding_node(r.id))
            edges.append(_edge(f"find:{r.id}", f"stage:{st}", "occurs at", "verified" if r.status == "verified" else "inferred"))
    return {"nodes": nodes, "edges": edges}


def _concentration(c: Ctx, evidence: List[str]) -> List[Tuple[str, str, int, int]]:
    """(etype, ext_id, k, n): records one or two hops from the evidence that most of it shares (computed, so inferred)."""
    keys = [tuple(e.split(":", 1)) for e in evidence]
    ev_types = {k[0] for k in keys}
    n = len(keys)
    hits: Dict[Tuple[str, str], set] = defaultdict(set)
    for k in keys:
        hop1 = [dst for _, dst, _ in c.g.out.get(k, [])] + [src for _, src, _ in c.g.inn.get(k, [])]
        hop2 = [x for h in hop1 if h[0] not in ev_types for x in ([d for _, d, _ in c.g.out.get(h, [])] + [s for _, s, _ in c.g.inn.get(h, [])])]
        for nb in set(hop1) | set(hop2):
            if nb[0] not in ev_types:
                hits[nb].add(k)
    out = []
    for nb, ks in hits.items():
        if len(ks) >= CONCENTRATION_MIN and len(ks) / n >= CONCENTRATION_SHARE:
            out.append((nb[0], nb[1], len(ks), n))
    per_type: Dict[str, List] = defaultdict(list)
    for x in sorted(out, key=lambda x: -x[2]):
        per_type[x[0]].append(x)
    return [v[0] for v in per_type.values() if len(v) == 1 or v[0][2] > v[1][2]][:4]   # one clear leader per type


def inefficiency(c: Ctx) -> dict:
    nodes: Dict[str, dict] = {}
    edges = []
    for r, b in c.findings:
        fid = f"find:{r.id}"
        nodes[fid] = c.finding_node(r.id)
        kind = "verified" if r.status == "verified" else "inferred"
        ev = b.get("evidence", [])
        for t, n in Counter(e.split(":", 1)[0] for e in ev).items():
            nodes.setdefault(f"type:{t}", c.type_node(t))
            edges.append(_edge(fid, f"type:{t}", f"affects · {n}", kind, n))
        for et, xid, k, n in _concentration(c, ev):
            rid = f"rec:{et}:{xid}"
            nodes.setdefault(rid, c.record_node(et, xid))
            edges.append(_edge(fid, rid, f"concentrated · {k} of {n}", "inferred", k))
        srcs = Counter(c.g.provenance.get(tuple(e.split(":", 1)), {}).get("connector_id") for e in ev)
        for cid, n in srcs.items():
            if cid in c.connectors:
                nodes.setdefault(f"sys:{cid}", c.system_node(cid))
                edges.append(_edge(f"sys:{cid}", fid, f"evidence · {n}", "verified", n))
        if r.agent_template in c.templates:
            aid = f"agent:{r.agent_template}"
            nodes.setdefault(aid, c.agent_node(r.agent_template))
            edges.append(_edge(fid, aid, "resolved by", "recommendation"))
    return {"nodes": list(nodes.values()), "edges": edges}


def agents(c: Ctx) -> dict:
    stages, reached, _ = c.process_stats()
    nodes = [{"id": f"stage:{s.key}", "kind": "workflow", "label": s.label, "sub": s.description, "metric": f"{reached.get(s.key, 0):,}",
              "metricLabel": "cases"} for s in stages]
    edges = [_edge(f"stage:{s.after}", f"stage:{s.key}", "", "flow") for s in stages if s.after]
    for key, t in c.templates.items():
        an = c.agent_node(key)
        nodes.append(an)
        for st in t.acts_at:
            edges.append(_edge(an["id"], f"stage:{st}", "acts at", "recommendation" if an["status"] == "proposed" else "flow"))
        for fid in c.recommended.get(key, []):
            nodes.append(c.finding_node(fid))
            edges.append(_edge(an["id"], f"find:{fid}", "resolves", "recommendation"))
    return {"nodes": nodes, "edges": edges}


def architecture(c: Ctx) -> dict:
    from opsintel import architecture as arch
    return arch.view(c)


VIEWS = {"architecture": architecture, "knowledge": knowledge, "process": process, "inefficiency": inefficiency, "agents": agents}


# ══ expanding a node ═══════════════════════════════════════════════════════════════════════════════════════════

def _neighbors(c: Ctx, key: Tuple[str, str], limit: int):
    out = [(rtype, key, dst, meta) for rtype, dst, meta in c.g.out.get(key, [])]
    inn = [(rtype, src, key, meta) for rtype, src, meta in c.g.inn.get(key, [])]
    return (out + inn)[:limit], len(out) + len(inn)


def expand(c: Ctx, node_id: str) -> dict:
    kind, _, rest = node_id.partition(":")
    nodes: Dict[str, dict] = {}
    edges: List[dict] = []
    total = shown = 0
    if kind == "type":
        cited = [k for k in c.cited if k.split(":", 1)[0] == rest]
        ids = [k.split(":", 1)[1] for k in cited]
        ids += [x for x, _ in c.g.entities(rest) if x not in ids]
        total = sum(1 for _ in c.g.entities(rest))
        for x in ids[:RECORDS_PER_EXPAND]:
            n = c.record_node(rest, x)
            nodes[n["id"]] = n
            edges.append(_edge(node_id, n["id"], "", "instance"))
        shown = len(nodes)
    elif kind == "rec":
        et, _, xid = rest.partition(":")
        nb, total = _neighbors(c, (et, xid), NEIGHBORS_PER_EXPAND)
        for rtype, src, dst, meta in nb:
            other = dst if src == (et, xid) else src
            n = c.record_node(*other)
            nodes[n["id"]] = n
            edges.append(_edge(f"rec:{src[0]}:{src[1]}", f"rec:{dst[0]}:{dst[1]}", rtype.replace("_", " "),
                               "verified" if meta.get("method", "key_match") == "key_match" else "inferred"))
        for fid in c.cited.get(rest, []):
            nodes[f"find:{fid}"] = c.finding_node(fid)
            r, _ = c.by_id[fid]
            edges.append(_edge(f"find:{fid}", node_id, "evidence", "verified" if r.status == "verified" else "inferred"))
        shown = len(nb)
    elif kind == "find":
        fid = int(rest)
        if fid in c.by_id:
            r, b = c.by_id[fid]
            ev = b.get("evidence", [])
            total = len(ev)
            for e in ev[:RECORDS_PER_EXPAND]:
                et, _, xid = e.partition(":")
                n = c.record_node(et, xid)
                nodes[n["id"]] = n
                edges.append(_edge(node_id, n["id"], "evidence", "verified" if r.status == "verified" else "inferred"))
            shown = min(len(ev), RECORDS_PER_EXPAND)
            if r.agent_template in c.templates:
                nodes[f"agent:{r.agent_template}"] = c.agent_node(r.agent_template)
                edges.append(_edge(node_id, f"agent:{r.agent_template}", "resolved by", "recommendation"))
    elif kind == "agent" and rest in c.templates:
        for fid in c.recommended.get(rest, []):
            nodes[f"find:{fid}"] = c.finding_node(fid)
            edges.append(_edge(node_id, f"find:{fid}", "resolves", "recommendation"))
    elif kind == "sys":
        cid = int(rest)
        per = Counter(k[0] for k, p in c.g.provenance.items() if p.get("connector_id") == cid)
        for t, n in per.items():
            nodes[f"type:{t}"] = c.type_node(t)
            edges.append(_edge(node_id, f"type:{t}", f"syncs · {n:,}", "verified", n))
    elif kind == "stage":
        for r, _ in c.findings:
            if c.ad.finding_stage.get(r.rule) == rest:
                nodes[f"find:{r.id}"] = c.finding_node(r.id)
                edges.append(_edge(f"find:{r.id}", node_id, "occurs at", "verified" if r.status == "verified" else "inferred"))
        for key, t in c.templates.items():
            if rest in t.acts_at:
                nodes[f"agent:{key}"] = c.agent_node(key)
                edges.append(_edge(f"agent:{key}", node_id, "acts at", "recommendation"))
    return {"nodes": list(nodes.values()), "edges": edges, "parent": node_id, "total": total, "shown": shown}


# ══ the intelligence panel ═════════════════════════════════════════════════════════════════════════════════════

def _short(v) -> str:
    if isinstance(v, list):
        if v and isinstance(v[0], dict) and "code" in v[0]:
            return ", ".join(x["code"] + ("-" + "-".join(x.get("mods", [])) if x.get("mods") else "") for x in v)
        return ", ".join(str(x) for x in v)
    if isinstance(v, bool):
        return "yes" if v else "no"
    s = str(v)
    return s if len(s) <= 160 else s[:157] + "…"


def _findings_list(c: Ctx, fids) -> List[dict]:
    out = []
    for fid in dict.fromkeys(fids):
        r, b = c.by_id[fid]
        out.append({"id": f"find:{fid}", "label": r.title, "status": r.status, "dollars": r.impact_dollars, "basis": r.impact_basis,
                    "frequency": r.frequency})
    return out


def _impact(c: Ctx, fids) -> Optional[dict]:
    rows = [c.by_id[f] for f in dict.fromkeys(fids)]
    with_d = [(r, b) for r, b in rows if r.impact_dollars]
    if not with_d:
        return None
    basis = {r.impact_basis for r, _ in with_d}
    return {"dollars": round(sum(r.impact_dollars for r, _ in with_d), 2), "basis": "observed" if basis == {"observed"} else "estimated",
            "method": "Sum of the findings below that carry dollars; each finding shows its own arithmetic.",
            "from": [f"find:{r.id}" for r, _ in with_d]}


def _agents_for(c: Ctx, fids) -> List[dict]:
    keys = dict.fromkeys(c.by_id[f][0].agent_template for f in fids if c.by_id[f][0].agent_template in c.templates)
    return [{"id": f"agent:{k}", "label": c.templates[k].name, "state": "proposed"} for k in keys]


def _system_sections(c: Ctx, conn, per) -> List[dict]:
    run = c.db.scalar(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == c.org, m.OpsSyncRun.connector_id == conn.id).order_by(m.OpsSyncRun.id.desc()).limit(1))
    cfg = m.unseal(conn.config) or {}
    tables = list((cfg.get("tables") or {}).keys()) if isinstance(cfg, dict) else []
    sync = [["Status", run.status if run else "never synced"], ["Last sync", conn.last_sync_at.strftime("%Y-%m-%d %H:%M") if conn.last_sync_at else "never"]]
    if run:
        sync += [["Received", f"{run.received:,}"], ["Created / updated", f"{run.created:,} / {run.updated:,}"], ["Rejected", f"{run.rejected:,}"]]
    if conn.last_error:
        sync.append(["Last error", conn.last_error[:160]])
    caps = [f"Reads {t}" for t in (tables or list(c.ad.tables))] + [f"Supplies {_title(t).lower()} records ({n:,})" for t, n in per.items()]
    caps.append("Incremental sync by cursor" if conn.kind in ("csv", "rest", "database") else "Push (signed)" if conn.kind in ("webhook", "extension") else "")
    if conn.simulated:
        caps.append("Sandbox write channel for agents (demo stand-in)")
    return [{"title": "Synchronization", "rows": sync},
            {"title": "Permissions", "rows": [["Access", "read-only" + (" · sandbox write" if conn.simulated else "")], ["Writes to the real system", "none (no write channel)"]]},
            {"title": "Capabilities", "items": [x for x in caps if x]}]


def _finding_sections(c: Ctx, r, stage_label: str) -> List[dict]:
    from opsintel import architecture as arch
    p = arch.priority(c, r)
    ranked = sorted((arch.priority(c, x)["priority"] for x, _ in c.findings), reverse=True)
    pos = ranked.index(p["priority"]) + 1 if p["priority"] in ranked else None
    return [{"title": "Priority", "rows": [["Rank", f"#{pos} of {len(ranked)}" if pos else "—"], ["Priority score", _money(p["priority"])],
                                           ["Estimated impact", _money(r.impact_dollars) + f" ({r.impact_basis})"],
                                           ["Potential ROI (expected value)", _money(p["expected_value"]) + " = impact × confidence"],
                                           ["Confidence", f"{round(p['confidence'] * 100)}%"],
                                           ["Feasibility", "an action can fix it" if p["feasible"] else "no automated action yet (×0.4)"],
                                           ["Risk", f"{r.risk} (×{p['risk_factor']})"], ["Implementation cost", f"{r.difficulty} (×{p['cost_factor']})"]]},
            {"title": "Context", "rows": [["Root cause", c.by_id[r.id][1].get("cause", "")], ["Affected workflow", stage_label or "—"],
                                          ["Discovered", r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "—"]]}]


def detail(c: Ctx, node_id: str) -> dict:
    kind, _, rest = node_id.partition(":")
    if kind == "arch":
        from opsintel import architecture as arch
        return arch.detail(c, node_id) or {"id": node_id, "kind": "unknown", "title": "Not found"}
    if kind == "type":
        n = c.g.counts()
        fids = [f for k, fs in c.cited.items() if k.split(":", 1)[0] == rest for f in fs]
        per_sys = Counter(p.get("connector_id") for k, p in c.g.provenance.items() if k[0] == rest)
        rel = [r for r in n["relations"] if rest in (r["src"], r["dst"])]
        ev = [k for k in c.cited if k.split(":", 1)[0] == rest][:12]
        return {"id": node_id, "kind": "entity", "title": _title(rest), "type": "Entity type", "summary": c.ad.entity_types.get(rest, ""),
                "metrics": [{"label": "Records", "value": f"{n['entities'].get(rest, 0):,}"},
                            {"label": "Cited as evidence", "value": f"{sum(1 for k in c.cited if k.split(':', 1)[0] == rest):,}"},
                            {"label": "Open findings", "value": str(len(set(fids)))}],
                "systems": [{"id": f"sys:{cid}", "label": c.connectors[cid].name, "sub": f"{k:,} records"} for cid, k in per_sys.items() if cid in c.connectors],
                "related": [{"id": f"type:{r['dst'] if r['src'] == rest else r['src']}", "label": _title(r["dst"] if r["src"] == rest else r["src"]),
                             "rel": r["rtype"].replace("_", " "), "dir": "out" if r["src"] == rest else "in", "count": r["count"], "verified": True} for r in rel],
                "findings": _findings_list(c, fids), "impact": _impact(c, fids),
                "interventions": list(dict.fromkeys(c.by_id[f][1].get("intervention", "") for f in fids)),
                "agents": _agents_for(c, fids),
                "evidence": [{"id": f"rec:{k}", "label": c.record_node(*k.split(":", 1))["label"], "sub": c.record_node(*k.split(":", 1))["sub"]} for k in ev]}
    if kind == "rec":
        et, _, xid = rest.partition(":")
        attrs = c.g.get(et, xid)
        if attrs is None:
            return {"id": node_id, "kind": "record", "title": xid, "type": _title(et), "summary": "Referenced by another record but not in any connected system yet."}
        prov = c.g.provenance.get((et, xid), {})
        conn = c.connectors.get(prov.get("connector_id"))
        nb, total = _neighbors(c, (et, xid), 60)
        fids = c.cited.get(rest, [])
        details = []
        for f in fids:
            for d in c.by_id[f][1].get("details", []):
                if xid in [str(v) for v in d.values()]:
                    details.append({"finding": f"find:{f}", "row": {k: _short(v) for k, v in d.items()}})
        events = c.g.events_of.get((et, xid), [])
        title, sub = c.ad.record_label(et, xid, attrs)
        return {"id": node_id, "kind": "record", "title": title, "type": _title(et), "summary": sub,
                "attributes": [{"k": _title(k), "v": _short(v)} for k, v in attrs.items() if v not in ("", None, [])],
                "provenance": {"system": conn.name if conn else "", "system_id": f"sys:{conn.id}" if conn else "", "sync_run": prov.get("run_id"),
                               "hash": (prov.get("hash") or "")[:12], "synthetic": bool(prov.get("synthetic"))},
                "metrics": [{"label": "Connections", "value": str(total)}, {"label": "Events", "value": str(len(events))},
                            {"label": "Open findings", "value": str(len(set(fids)))}],
                "events": [{k: _short(v) for k, v in ev.items() if k not in ("entity", "etype", "remit_id")} for ev in events[:8]],
                "related": [{"id": f"rec:{(dst if src == (et, xid) else src)[0]}:{(dst if src == (et, xid) else src)[1]}",
                             "label": c.record_node(*(dst if src == (et, xid) else src))["label"],
                             "sub": _title((dst if src == (et, xid) else src)[0]), "rel": rtype.replace("_", " "),
                             "dir": "out" if src == (et, xid) else "in", "verified": meta.get("method", "key_match") == "key_match",
                             "how": meta.get("evidence", "")} for rtype, src, dst, meta in nb],
                "findings": _findings_list(c, fids), "finding_rows": details, "impact": _impact(c, fids),
                "interventions": list(dict.fromkeys(c.by_id[f][1].get("intervention", "") for f in fids)), "agents": _agents_for(c, fids),
                "systems": [{"id": f"sys:{conn.id}", "label": conn.name, "sub": f"sync run {prov.get('run_id')}"}] if conn else []}
    if kind == "find":
        fid = int(rest)
        if fid not in c.by_id:
            return {"id": node_id, "kind": "inefficiency", "title": "Finding not open", "summary": "It was dismissed, superseded or belongs elsewhere."}
        r, b = c.by_id[fid]
        im = b.get("impact", {})
        ev = b.get("evidence", [])
        srcs = Counter(c.g.provenance.get(tuple(e.split(":", 1)), {}).get("connector_id") for e in ev)
        stage = c.ad.finding_stage.get(r.rule)
        stage_label = next((s.label for s in c.ad.process_stages() if s.key == stage), "")
        return {"id": node_id, "kind": "inefficiency", "title": r.title, "type": "Verified finding" if r.status == "verified" else "Hypothesis",
                "status": r.status, "summary": b.get("cause", ""),
                "metrics": [{"label": "Records", "value": str(r.frequency)}, {"label": "Confidence", "value": f"{round(r.confidence * 100)}%"},
                            {"label": "Difficulty", "value": r.difficulty}, {"label": "Risk", "value": r.risk}],
                "impact": {"dollars": im.get("dollars", 0), "hours": im.get("hours", 0), "basis": im.get("basis"), "method": im.get("method", ""),
                           "inputs": im.get("inputs", {}), "assumptions": im.get("assumptions", [])},
                "interventions": [b.get("intervention", "")],
                "agents": [{"id": f"agent:{r.agent_template}", "label": c.templates[r.agent_template].name, "state": "proposed"}] if r.agent_template in c.templates else [],
                "systems": [{"id": f"sys:{cid}", "label": c.connectors[cid].name, "sub": f"{n} evidence records"} for cid, n in srcs.items() if cid in c.connectors],
                "related": [{"id": f"stage:{stage}", "label": stage_label, "rel": "occurs at", "dir": "out", "verified": r.status == "verified"}] if stage else [],
                "evidence": [{"id": f"rec:{e}", "label": c.record_node(*e.split(":", 1))["label"], "sub": c.record_node(*e.split(":", 1))["sub"]} for e in ev[:40]],
                "evidence_total": len(ev), "state": r.state, "finding_id": r.id, "sections": _finding_sections(c, r, stage_label)}
    if kind == "agent" and rest in c.templates:
        t = c.templates[rest]
        fids = c.recommended.get(rest, [])
        stages = {s.key: s.label for s in c.ad.process_stages()}
        return {"id": node_id, "kind": "agent", "title": t.name, "type": "Proposed agent" if fids else "Available agent",
                "status": "proposed" if fids else "available", "summary": t.purpose,
                "metrics": [{"label": "State", "value": "Proposed" if fids else "Available"}, {"label": "Findings", "value": str(len(fids))},
                            {"label": "Approval", "value": "Required"}],
                "findings": _findings_list(c, fids), "impact": _impact(c, fids),
                "related": [{"id": f"stage:{s}", "label": stages.get(s, s), "rel": "acts at", "dir": "out", "verified": False} for s in t.acts_at],
                "agent": t.model_dump()}
    if kind == "sys":
        cid = int(rest)
        conn = c.connectors.get(cid)
        if not conn:
            return {"id": node_id, "kind": "system", "title": "Unknown system"}
        per = Counter(k[0] for k, p in c.g.provenance.items() if p.get("connector_id") == cid)
        fids = [f for k, fs in c.cited.items() if c.g.provenance.get(tuple(k.split(":", 1)), {}).get("connector_id") == cid for f in fs]
        return {"id": node_id, "kind": "system", "title": conn.name, "type": "Connected system", "summary": f"{conn.kind} connector · read-only",
                "synthetic": bool(conn.synthetic),
                "metrics": [{"label": "Records", "value": f"{sum(per.values()):,}"}, {"label": "Health", "value": conn.health},
                            {"label": "Last sync", "value": conn.last_sync_at.strftime("%Y-%m-%d %H:%M") if conn.last_sync_at else "never"}],
                "related": [{"id": f"type:{t}", "label": _title(t), "rel": "syncs", "dir": "out", "count": n, "verified": True} for t, n in per.items()],
                "sections": _system_sections(c, conn, per),
                "findings": _findings_list(c, fids), "impact": _impact(c, fids)}
    if kind == "stage":
        stages, reached, waits = c.process_stats()
        s = next((x for x in stages if x.key == rest), None)
        if not s:
            return {"id": node_id, "kind": "workflow", "title": "Unknown stage"}
        w = waits.get((s.after, s.key), []) if s.after else []
        prev = reached.get(s.after, 0) if s.after else None
        fids = [r.id for r, _ in c.findings if c.ad.finding_stage.get(r.rule) == rest]
        nxt = [x for x in stages if x.after == rest]
        metrics = [{"label": "Cases reached", "value": f"{reached.get(rest, 0):,}"}]
        if s.after:
            metrics.append({"label": "From previous step", "value": f"{reached.get(rest, 0) / prev:.0%}" if prev else "—"})
        if w:
            metrics += [{"label": "Median wait", "value": _dur(statistics.median(w))}, {"label": "Slowest 10%", "value": _dur(sorted(w)[int(len(w) * 0.9)])}]
        return {"id": node_id, "kind": "workflow", "title": s.label, "type": "Process stage", "summary": s.description + ". Computed from record timestamps.",
                "metrics": metrics, "findings": _findings_list(c, fids), "impact": _impact(c, fids),
                "interventions": list(dict.fromkeys(c.by_id[f][1].get("intervention", "") for f in fids)), "agents": _agents_for(c, fids),
                "related": ([{"id": f"stage:{s.after}", "label": next(x.label for x in stages if x.key == s.after), "rel": "follows", "dir": "in", "verified": False}] if s.after else [])
                + [{"id": f"stage:{x.key}", "label": x.label, "rel": "leads to", "dir": "out", "verified": False} for x in nxt]}
    return {"id": node_id, "kind": "unknown", "title": "Not found"}


def card(c: Ctx, node_id: str) -> Optional[dict]:
    """One node's card, for adding it to the canvas when someone navigates to it from the panel."""
    kind, _, rest = node_id.partition(":")
    if kind == "arch":
        from opsintel import architecture as arch
        return arch.card(c, node_id)
    try:
        if kind == "type" and rest in c.ad.entity_types:
            return c.type_node(rest)
        if kind == "rec":
            return c.record_node(*rest.split(":", 1))
        if kind == "find" and int(rest) in c.by_id:
            return c.finding_node(int(rest))
        if kind == "agent" and rest in c.templates:
            return c.agent_node(rest)
        if kind == "sys" and int(rest) in c.connectors:
            return c.system_node(int(rest))
        if kind == "stage":
            stages, reached, _ = c.process_stats()
            s = next((x for x in stages if x.key == rest), None)
            if s:
                return {"id": node_id, "kind": "workflow", "label": s.label, "sub": s.description, "metric": f"{reached.get(rest, 0):,}", "metricLabel": "cases",
                        "expandable": True}
    except (ValueError, TypeError):
        return None
    return None


def search(c: Ctx, q: str, limit: int = 20) -> List[dict]:
    """Records whose id or label matches, for the workspace's search box (beyond what's on the canvas)."""
    q = q.strip().lower()
    if len(q) < 2:
        return []
    out = []
    for (et, xid), attrs in c.g.nodes.items():
        title, sub = c.ad.record_label(et, xid, attrs)
        if q in xid.lower() or q in title.lower() or q in sub.lower():
            out.append({"id": f"rec:{et}:{xid}", "label": title, "sub": f"{_title(et)} · {sub}"})
            if len(out) >= limit:
                break
    return out
