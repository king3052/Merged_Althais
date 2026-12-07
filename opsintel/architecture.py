"""Intelligence Architecture: the whole Althais engine for one workspace, as one graph in seven layers.

    1 Connected systems           connectors and the kinds of system they stand for (and the kinds not connected yet)
    2 Organizational intelligence normalization, entity types, the knowledge graph, relationships, process mining
    3 Opportunity discovery       the discovery engine, the open findings it ranks, and the prioritized backlog
    4 Model intelligence          catalogs, registry, datasets, benchmarking, the promotion gate and its two paths
    5 Intelligent execution       the orchestrator, agents, authorization and the actions they plan
    6 Governance and oversight    execution policy, human approval, the PHI boundary and the audit chain
    7 Continuous optimization     outcome verification, impact, drift, corrections, retraining, re-discovery

Every number is read from stored rows (connectors, sync runs, the graph, findings, models, training runs, agents,
actions, lifecycle events, the audit log). A capability the platform doesn't have yet is drawn as such, with the reason
("Not connected", "Not built"), never as live. Nodes that already exist elsewhere keep their ids (sys:, type:, find:,
agent:) so the panel shows their full detail; the architecture's own nodes are "arch:" and carry their panel here.

Layout is explicit: each node has a band (layer) and a column inside it; the canvas stacks the bands as lanes, top to bottom.
"""
from __future__ import annotations

import json
import os
import statistics
from collections import Counter, defaultdict
from typing import Dict, List, Optional

from sqlalchemy import func, select

from opsintel import autonomy, development, modeling, roi
from opsintel import models as m

BANDS = [("systems", "Connected systems", "system"), ("org", "Organizational intelligence", "intel"),
         ("opportunity", "Opportunity discovery", "inefficiency"), ("models", "Model intelligence", "model"),
         ("execution", "Intelligent execution", "exec"), ("governance", "Governance & oversight", "guard"),
         ("learning", "Continuous optimization", "learn")]
TOP_FINDINGS = 8
TOP_AGENTS = 6

# kinds of source system, recognized by the entity types a connector supplies (or the connector's kind)
CATEGORIES = {
    "healthcare": [("emr", "EMRs and EHRs", {"encounter", "provider", "patient", "appointment", "visit"}, set()),
                   ("clearinghouse", "Clearinghouses", {"claim_status", "era", "submission"}, set()),
                   ("payer", "Insurance and payer systems", {"payer", "eligibility", "authorization", "coverage"}, set()),
                   ("claims", "Claims and remittance", {"claim", "remit", "code", "payment"}, set()),
                   ("admin", "Administrative software", {"staff", "schedule", "task", "referral"}, set()),
                   ("api", "External APIs", set(), {"rest", "webhook"}),
                   ("db", "Internal databases", set(), {"database"})],
    "aerospace": [("erp", "ERP and MES", {"work_order", "part", "station"}, set()),
                  ("qms", "Quality management", {"inspection", "ncr"}, set()),
                  ("supplier", "Supplier systems", {"supplier"}, set()),
                  ("api", "External APIs", set(), {"rest", "webhook"}),
                  ("db", "Internal databases", set(), {"database"})],
}


def _money(v: float) -> str:
    if not v:
        return "$0"
    return f"${v / 1000:.1f}K".replace(".0K", "K") if abs(v) >= 1000 else f"${v:,.0f}"


def _when(t) -> str:
    return t.strftime("%Y-%m-%d %H:%M") if t else "never"


def _pct(v) -> str:
    return f"{round(float(v) * 100)}%" if v is not None else "—"


class _B:
    """Collects nodes and edges."""

    def __init__(self):
        self.nodes: Dict[str, dict] = {}
        self.edges: List[dict] = []

    def node(self, nid: str, kind: str, band: int, col: int, label: str, sub: str = "", metric: str = "", mlabel: str = "",
             status: str = "", badges=None, info: Optional[dict] = None, base: Optional[dict] = None) -> dict:
        n = dict(base or {})
        n.update({"id": nid, "kind": n.get("kind", kind), "band": band, "col": col, "expandable": False})
        if not base:
            n.update({"label": label, "sub": sub, "metric": metric, "metricLabel": mlabel})
        if status:
            n["status"] = status
        if badges is not None:
            n["badges"] = badges
        if info is not None:
            n["_info"] = info
        self.nodes[nid] = n
        return n

    def edge(self, a: str, b: str, label: str = "", kind: str = "flow"):
        if a in self.nodes and b in self.nodes:
            self.edges.append({"id": f"{a}>{b}>{label}", "source": a, "target": b, "label": label, "kind": kind})


def _info(title: str, typ: str, summary: str, metrics=(), sections=(), status: str = "") -> dict:
    return {"title": title, "type": typ, "summary": summary, "metrics": [{"label": k, "value": str(v)} for k, v in metrics],
            "sections": [s for s in sections if s], "status": status}


def _rows(title: str, rows) -> Optional[dict]:
    rows = [[str(k), str(v)] for k, v in rows if v not in (None, "")]
    return {"title": title, "rows": rows} if rows else None


def _items(title: str, items) -> Optional[dict]:
    items = [str(x) for x in items if x]
    return {"title": title, "items": items} if items else None


def _links(title: str, links) -> Optional[dict]:
    links = list(links)
    return {"title": title, "links": links} if links else None


def priority(c, r: m.OpsFinding) -> dict:
    """Financial impact, feasibility, risk and implementation cost -> one priority. Every factor is shown."""
    feasible = bool(development.actions_for(c.industry, r.rule))
    conf = r.confidence or (0.9 if r.status == "verified" else 0.5)
    value = r.impact_dollars or 0.0
    f_feas, f_risk, f_cost = (1.0 if feasible else 0.4), roi.RISK.get(r.risk, 0.8), roi.DIFFICULTY.get(r.difficulty, 0.75)
    return {"expected_value": round(value * conf, 2), "confidence": conf, "feasibility": f_feas, "feasible": feasible,
            "risk_factor": f_risk, "cost_factor": f_cost, "priority": round(value * conf * f_feas * f_risk * f_cost, 2)}


def build(c) -> dict:
    db, org, ind = c.db, c.org, c.industry
    B = _B()
    counts = c.g.counts()

    # ── 1 connected systems ─────────────────────────────────────────────────────────────────────────────────
    per_conn: Dict[int, Counter] = defaultdict(Counter)
    for (et, _), p in c.g.provenance.items():
        per_conn[p.get("connector_id")][et] += 1
    last_run = {}
    for r in db.scalars(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == org, m.OpsSyncRun.connector_id.in_(list(c.connectors) or [0]))
                        .order_by(m.OpsSyncRun.id.desc())):
        last_run.setdefault(r.connector_id, r)
    cats = CATEGORIES.get(ind.split("_")[0], [("ops", "Operational systems", set(c.ad.entity_types), set()),
                                               ("api", "External APIs", set(), {"rest", "webhook"}),
                                               ("db", "Internal databases", set(), {"database"})])
    cat_of: Dict[str, List[int]] = defaultdict(list)
    for cid, conn in c.connectors.items():
        n = c.system_node(cid)
        types = set(per_conn.get(cid, {}))
        mine = [k for k, _, et, kinds in cats if (types & et) or conn.kind in kinds]
        for k in mine:
            cat_of[k].append(cid)
        n["sub"] = f"{conn.kind} · {'sandbox write' if conn.simulated else 'read-only'}"
        n["badges"] = n.get("badges", []) + ([{"text": "synthetic", "tone": "gray"}] if conn.synthetic else [])
        B.node(f"sys:{cid}", "system", 0, 0, "", base=n)
    for k, label, et, kinds in cats:
        cids = cat_of.get(k, [])
        recs = sum(sum(per_conn.get(cid, {}).values()) for cid in cids)
        if cids:
            B.node(f"arch:src:{k}", "system", 0, 1, label, "Connected · " + ", ".join(c.connectors[x].name for x in cids)[:60], f"{recs:,}", "records",
                   badges=[{"text": "connected", "tone": "green"}],
                   info=_info(label, "System category", f"Data from this kind of system reaches Althais through {len(cids)} connector{'s' if len(cids) != 1 else ''}.",
                              [("Connectors", len(cids)), ("Records", f"{recs:,}"), ("Access", "read-only")],
                              [_links("Connectors", [{"id": f"sys:{x}", "label": c.connectors[x].name, "sub": f"{sum(per_conn.get(x, {}).values()):,} records"} for x in cids]),
                               _items("Recognized by", sorted(et) or [f"connector kind: {', '.join(sorted(kinds))}"])]))
        else:
            B.node(f"arch:src:{k}", "system", 0, 1, label, "Not connected", status="available", badges=[{"text": "not connected", "tone": "gray"}],
                   info=_info(label, "System category", "No connected system supplies this kind of data yet. Add one under Integrations.",
                              [("Connectors", 0), ("Records", 0)], [_items("Would be recognized by", sorted(et) or [f"connector kind: {', '.join(sorted(kinds))}"])],
                              status="available"))
        for cid in cids:
            B.edge(f"sys:{cid}", f"arch:src:{k}", "", "verified")

    # ── 2 organizational intelligence ───────────────────────────────────────────────────────────────────────
    total_recs = sum(counts["entities"].values())
    rejected = sum((r.rejected or 0) for r in last_run.values())
    B.node("arch:norm", "intel", 1, 0, "Cross-system normalization", "Adapter schema · record hashes", f"{total_recs:,}", "records",
           info=_info("Cross-system normalization", "Organizational intelligence",
                      f"Each source table is mapped onto the {c.ad.label} schema; every record keeps its source system, sync run and hash.",
                      [("Records", f"{total_recs:,}"), ("Systems", len(c.connectors)), ("Rejected rows (last syncs)", rejected)],
                      [_rows("Tables read", [(t, ", ".join(cols[:6]) + ("…" if len(cols) > 6 else "")) for t, cols in c.ad.tables.items()])]))
    for k, *_ in cats:
        if cat_of.get(k):
            B.edge(f"arch:src:{k}", "arch:norm", "", "verified")
    for et in c.ad.entity_types:
        if counts["entities"].get(et):
            B.node(f"type:{et}", "entity", 1, 1, "", base=c.type_node(et))
            B.edge("arch:norm", f"type:{et}", "", "verified")
    n_rel = sum(r["count"] for r in counts["relations"])
    methods = dict(db.execute(select(m.OpsRelation.method, func.count()).where(m.OpsRelation.org_key == org).group_by(m.OpsRelation.method)).all())
    B.node("arch:kg", "intel", 1, 2, "Knowledge graph", f"{len(counts['entities'])} entity types", f"{n_rel:,}", "links",
           info=_info("Knowledge graph", "Organizational intelligence", "Every record as a node, every key match between records as an edge.",
                      [("Entities", f"{total_recs:,}"), ("Relationships", f"{n_rel:,}"), ("Entity types", len(counts["entities"]))],
                      [_rows("Entity types", [(k.replace('_', ' '), f"{v:,}") for k, v in counts["entities"].items()])]))
    for et in c.ad.entity_types:
        B.edge(f"type:{et}", "arch:kg", "", "verified")
    km = methods.get("key_match", 0)
    B.node("arch:rel", "intel", 1, 3, "Entity relationships", f"{len(counts['relations'])} relationship types", _pct(km / sum(methods.values())) if methods else "—", "verified",
           info=_info("Entity relationships", "Organizational intelligence", "How records refer to each other. Verified means a key match between records; inferred means a statistical link.",
                      [("Relationship types", len(counts["relations"])), ("Links", f"{n_rel:,}"), ("Key-match share", _pct(km / sum(methods.values())) if methods else "—")],
                      [_rows("Relationships", [(f"{r['src']} → {r['dst']}", f"{r['rtype'].replace('_', ' ')} · {r['count']:,}") for r in counts["relations"]]),
                       _rows("How they were established", [(k.replace('_', ' '), f"{v:,}") for k, v in methods.items()])]))
    stages, reached, waits = c.process_stats()
    anchor = counts["entities"].get(c.ad.process_anchor, 0)
    B.node("arch:pm", "intel", 1, 3, "Process mining", f"Anchored on {c.ad.process_anchor.replace('_', ' ')}", f"{anchor:,}", "cases",
           info=_info("Process mining", "Organizational intelligence", "Each case's path through the process, reconstructed from record timestamps.",
                      [("Cases", f"{anchor:,}"), ("Stages", len(stages)), ("Timed transitions", sum(len(v) for v in waits.values()))],
                      [_rows("Cases reaching each stage", [(s.label, f"{reached.get(s.key, 0):,}") for s in stages])]))
    wf_rows = []
    for s in stages:
        w = waits.get((s.after, s.key), []) if s.after else []
        wf_rows.append((s.label, (f"median {statistics.median(w):.0f}h wait" if w else "no timing") + f" · {reached.get(s.key, 0):,} cases"))
    B.node("arch:wf", "workflow", 1, 4, "Workflow discovery", " → ".join(s.label for s in stages)[:70], str(len(stages)), "stages",
           info=_info("Workflow discovery", "Organizational intelligence", "The workflow as the records show it, stage by stage.",
                      [("Stages", len(stages)), ("Cases", f"{anchor:,}")], [_rows("Stages", wf_rows),
                       _links("Open a stage", [{"id": f"stage:{s.key}", "label": s.label, "sub": f"{reached.get(s.key, 0):,} cases"} for s in stages])]))
    dep_rows = [(f"{r['src']} → {r['dst']}", r["rtype"].replace("_", " ")) for r in counts["relations"]]
    dep_rows += [(rule.replace("_", " "), f"surfaces at {next((s.label for s in stages if s.key == st), st)}") for rule, st in c.ad.finding_stage.items()]
    B.node("arch:dep", "intel", 1, 5, "Operational dependencies", "What depends on what", str(len(dep_rows)), "dependencies",
           info=_info("Operational dependencies", "Organizational intelligence", "Which records depend on which, and where in the workflow each kind of problem surfaces.",
                      [("Dependencies", len(dep_rows))], [_rows("Dependencies", dep_rows)]))
    B.edge("arch:kg", "arch:rel", "", "verified")
    B.edge("arch:kg", "arch:pm", "", "inferred")
    B.edge("arch:pm", "arch:wf", "", "inferred")
    B.edge("arch:rel", "arch:dep", "", "verified")
    B.edge("arch:wf", "arch:dep", "", "inferred")

    # ── 3 opportunity discovery ─────────────────────────────────────────────────────────────────────────────
    all_f = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.industry == ind)).all()
    last_disc = max((f.created_at for f in all_f if f.created_at), default=None)
    rules = Counter(r.rule for r, _ in c.findings)
    B.node("arch:disc", "inefficiency", 2, 0, "Discovery engine", f"{len(rules)} rules fired · last {_when(last_disc)}", str(len(c.findings)), "open",
           info=_info("Discovery engine", "Opportunity discovery", "Rules and statistical tests run over the graph; each finding cites the records that show it.",
                      [("Open findings", len(c.findings)), ("Ever found", len(all_f)), ("Last finding", _when(last_disc))],
                      [_rows("Findings by rule", [(k.replace('_', ' '), v) for k, v in rules.most_common()])]))
    B.edge("arch:dep", "arch:disc", "", "inferred")
    B.edge("arch:wf", "arch:disc", "", "inferred")
    ranked = sorted(((priority(c, r), r, b) for r, b in c.findings), key=lambda x: (-x[0]["priority"], -x[1].score))
    for i, (p, r, b) in enumerate(ranked[:TOP_FINDINGS]):
        n = c.finding_node(r.id)
        n["badges"] = [{"text": f"#{i + 1}", "tone": "orange" if i < 3 else "gray"}, {"text": _pct(p["confidence"]), "tone": "gray"}]
        B.node(f"find:{r.id}", "inefficiency", 2, 1, "", base=n)
        B.edge("arch:disc", f"find:{r.id}", "", "verified" if r.status == "verified" else "inferred")
    total_ev = sum(p["expected_value"] for p, _, _ in ranked)
    B.node("arch:prio", "inefficiency", 2, 2, "Prioritized backlog", "Impact × feasibility × risk × cost", _money(total_ev), "expected",
           info=_info("Prioritized backlog", "Opportunity discovery",
                      "Priority = estimated dollars × confidence × feasibility (an action exists to fix it) × risk factor × implementation-cost factor. Factors come from the finding; none is hidden.",
                      [("Findings ranked", len(ranked)), ("Expected value", _money(total_ev)), ("Fixable by an action", sum(1 for p, _, _ in ranked if p["feasible"]))],
                      [_links("Ranked", [{"id": f"find:{r.id}", "label": f"#{i + 1} {r.title}",
                                          "sub": f"{_money(p['priority'])} priority · {_money(r.impact_dollars)} · {_pct(p['confidence'])}"} for i, (p, r, _) in enumerate(ranked[:20])])]))
    for p, r, _ in ranked[:TOP_FINDINGS]:
        B.edge(f"find:{r.id}", "arch:prio", "", "inferred")

    # ── 4 model intelligence ────────────────────────────────────────────────────────────────────────────────
    import ai_client
    models = db.scalars(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.industry == ind).order_by(m.OpsModel.id.desc())).all()
    runs = db.scalars(select(m.OpsTrainingRun).where(m.OpsTrainingRun.org_key == org, m.OpsTrainingRun.industry == ind).order_by(m.OpsTrainingRun.id.desc())).all()
    prod = [x for x in models if x.status == "production"]
    datasets = modeling.all_datasets([ind]) if ind in __import__("opsintel.registry", fromlist=["names"]).names() else []
    try:
        import agent_model
        llm_on = agent_model.enabled(org)
    except Exception:
        llm_on = False
    provider = ai_client.PROVIDER
    sources = [("Hugging Face Hub", "Not connected", "catalog sync not built yet"), ("OpenRouter", "Not connected", "catalog sync not built yet"),
               (f"Direct provider: {provider}", "Connected" if provider else "Not configured",
                ("BAA-covered gateway, on for agents" if llm_on else "used by Ask Althais; agents' model gateway is off") if provider else "")]
    B.node("arch:m:ext", "model", 3, 0, "External model discovery", "Hugging Face · OpenRouter · providers", "1/3", "sources", status="available",
           badges=[{"text": "partial", "tone": "orange"}],
           info=_info("External model discovery", "Model intelligence",
                      "Where candidate models come from. Only the direct provider is wired up today; the Hugging Face and OpenRouter catalogs are not, so no external model is ever selected from them.",
                      [("Catalogs connected", "1 of 3"), ("Agents' LLM gateway", "on" if llm_on else "off")],
                      [_rows("Sources", [(a, f"{b} · {c_}" if c_ else b) for a, b, c_ in sources])], status="available"))
    B.node("arch:m:reg", "model", 3, 0, "Internal model registry", f"{len(models)} versions", str(len(prod)), "in production",
           info=_info("Internal model registry", "Model intelligence", "Every model version trained for this workspace: architecture, held-out metrics, latency, cost and why it was promoted or not.",
                      [("Versions", len(models)), ("In production", len(prod)), ("Rejected", sum(1 for x in models if x.status == "rejected"))],
                      [_rows("Latest versions", [(f"{x.task} v{x.version}", f"{modeling.ARCH.get(x.kind, x.kind)} · {x.status}") for x in models[:10]])]))
    ds_rows = []
    for ds in datasets:
        try:
            n = modeling.labelled_rows(db, org, ind, ds.task)
        except Exception:
            n = None
        ds_rows.append((ds.label, f"{n:,} labelled rows (min {ds.min_rows})" if n is not None else ds.kind))
    B.node("arch:m:data", "model", 3, 0, "Evaluation datasets", "Built from this organization's records", str(len(datasets)), "tasks",
           info=_info("Evaluation datasets", "Model intelligence", "Labelled datasets the industry adapter builds from the organization's own records. Test sets are split by id hash and used once.",
                      [("Tasks", len(datasets)), ("Test share", "20%"), ("Min test rows", modeling.MIN_TEST)], [_rows("Datasets", ds_rows)]))
    n_cand = sum(len(json.loads(r.candidates or "[]")) for r in runs)
    B.node("arch:m:bench", "model", 3, 1, "Automated benchmarking", "4-fold CV · held-out test", str(len(runs)), "runs",
           info=_info("Automated benchmarking", "Model intelligence", "Each training run fits every available learner, scores it by cross-validation and reports it once on held-out records.",
                      [("Runs", len(runs)), ("Candidates evaluated", n_cand), ("Insufficient data", sum(1 for r in runs if r.status == "insufficient_data"))],
                      [_rows("Recent runs", [(f"#{r.id} {r.task}", f"{r.status}{' · promoted' if r.promoted else ''}") for r in runs[:8]])]))
    def _met(x, k):
        try:
            return json.loads(x.metrics or "{}").get(k)
        except Exception:
            return None
    cmp_rows = []
    for x in (prod or models)[:6]:
        f1, lat, cost, ece = _met(x, "f1"), _met(x, "latency_ms"), _met(x, "cost_per_1k"), _met(x, "ece")
        cmp_rows.append((f"{x.task} v{x.version}", " · ".join(s for s in [f"F1 {f1:.2f}" if isinstance(f1, (int, float)) else "",
                                                                         f"{lat:.1f} ms" if isinstance(lat, (int, float)) else "",
                                                                         f"${cost:.4f}/1k" if isinstance(cost, (int, float)) else "",
                                                                         f"ECE {ece:.3f}" if isinstance(ece, (int, float)) else ""] if s) or x.status))
    B.node("arch:m:cmp", "model", 3, 2, "Model comparison", "Accuracy · cost · latency · reliability · privacy", str(len(models)), "compared",
           info=_info("Model comparison", "Model intelligence",
                      "Candidates are compared on held-out accuracy (F1, precision), inference cost, latency, reliability (calibration), specialization (trained on this organization's records) and privacy (runs in-process; no record leaves Althais). The cheapest model that clears the bar wins, not the largest.",
                      [("Compared", len(models)), ("Selection", "cheapest that passes")], [_rows("Models", cmp_rows)]))
    B.node("arch:m:gate", "model", 3, 3, "Meets requirements?", f"precision ≥ {modeling.MIN_PRECISION:.0%} · beat incumbent by {modeling.PROMOTE_MARGIN:.0%}",
           f"{sum(1 for r in runs if r.promoted)}/{len(runs)}", "passed",
           info=_info("Promotion gate", "Model intelligence", "A candidate reaches production only if it beats what is there (or the deterministic rule) on held-out records.",
                      [("Passed", sum(1 for r in runs if r.promoted)), ("Failed", sum(1 for r in runs if not r.promoted and r.status == "done"))],
                      [_rows("Requirements", [("Min precision", f"{modeling.MIN_PRECISION:.0%}"), ("Min F1", f"{modeling.MIN_F1:.0%}"),
                                              ("Margin over incumbent", f"{modeling.PROMOTE_MARGIN:.0%} F1"), ("Max precision regression", f"{modeling.REGRESSION_TOLERANCE:.0%}"),
                                              ("Min test records", modeling.MIN_TEST), ("Forecast MAE gain", f"{modeling.FORECAST_GAIN:.0%}")])]))
    B.node("arch:m:select", "model", 3, 4, "Select optimal model", "Existing model meets requirements", str(len(prod)), "selected",
           info=_info("Model selection", "Model intelligence", "Path A: an existing candidate clears the gate, so the cheapest one that does is selected and deployed.",
                      [("Selected", len(prod))], [_rows("In production", [(f"{x.task} v{x.version}", modeling.ARCH.get(x.kind, x.kind)) for x in prod])]))
    ft_on = bool(os.environ.get("OPS_FINETUNE_BACKEND"))
    trained = [x for x in models if x.kind not in ("rules",)]
    B.node("arch:m:ft", "model", 3, 4, "Fine-tuning", "Open-weight LLM on a GPU backend", "", "", status="" if ft_on else "available",
           badges=[{"text": "configured" if ft_on else "not configured", "tone": "green" if ft_on else "gray"}],
           info=_info("Fine-tuning", "Model intelligence", "Path B: fine-tune an open-weight model when no candidate passes. Needs a GPU training backend (OPS_FINETUNE_BACKEND); without one it is listed and never selected.",
                      [("Backend", "configured" if ft_on else "not configured")], status="" if ft_on else "available"))
    B.node("arch:m:distill", "model", 3, 4, "Knowledge distillation", "Compress a large model into a small one", "", "", status="available",
           badges=[{"text": "not built", "tone": "gray"}],
           info=_info("Knowledge distillation", "Model intelligence", "Path B: train a small, cheap student model on a larger model's outputs. Not built yet, so never selected.", status="available"))
    B.node("arch:m:prop", "model", 3, 4, "Proprietary model development", "Logistic regression · boosted trees · neural net", str(len(trained)), "trained",
           info=_info("Proprietary model development", "Model intelligence", "Path B: task-specific models trained in-process on the organization's authorized records.",
                      [("Trained", len(trained))], [_rows("Learners", [(t["label"], "available" if t["available"] else "not configured") for t in modeling.trainers()])]))
    agents = db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org, m.OpsAgent.industry == ind)).all()
    appr = Counter(a.approach for a in agents)
    B.node("arch:m:route", "model", 3, 5, "Intelligent model routing", "Rules · ML · LLM per task", str(len(agents)), "routed",
           info=_info("Intelligent model routing", "Model intelligence",
                      "Each agent's task goes to the cheapest thing that is good enough: an exact rule when one finds the problem, a trained model when it beats the rule, an LLM only for free text through the BAA gateway.",
                      [("Rules", appr.get("rules", 0)), ("ML", appr.get("ml", 0)), ("LLM", appr.get("llm", 0))]))
    rebench = [r for r in runs if "retrain" in (r.trigger or "").lower()]
    B.node("arch:m:rebench", "model", 3, 5, "Re-benchmark", "Same held-out test, same gate", str(len(rebench)), "re-runs",
           info=_info("Re-benchmark", "Model intelligence", "A developed model is benchmarked again against the incumbent on the same held-out records.", [("Re-runs", len(rebench))]))
    case_ids = [x for x in db.scalars(select(m.OpsCase.id).where(m.OpsCase.org_key == org, m.OpsCase.finding_id.in_([f.id for f in all_f] or [0])))]
    life = Counter(e for e in db.scalars(select(m.OpsLifecycleEvent.event).where(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.case_id.in_(case_ids or [0]))))
    B.node("arch:m:val", "model", 3, 6, "Validate", "Coverage · dry run · reversibility", str(life.get("validating", 0)), "validations",
           info=_info("Validation", "Model intelligence", "Before deployment: the action covers the problem's records, a dry run on a copy fixes them, it can be undone, and held-out precision clears the bar.",
                      [("Validations", life.get("validating", 0))],
                      [_rows("Criteria", [("Coverage", f"≥ {development.COVERAGE_MIN:.0%}"), ("Dry run resolves", f"≥ {development.RESOLVE_MIN:.0%}"),
                                          ("Held-out precision", f"≥ {development.PRECISION_MIN:.0%}")])]))
    B.node("arch:m:deploy", "model", 3, 7, "Deploy", "Production model, versioned", str(len(prod)), "live",
           info=_info("Deployment", "Model intelligence", "The promoted version serves its task; the previous one is kept for rollback.",
                      [("Live", len(prod)), ("Agents active", sum(1 for a in agents if a.status == "active"))]))
    B.edge("arch:prio", "arch:m:data", "defines tasks", "inferred")
    for a in ("arch:m:ext", "arch:m:reg", "arch:m:data"):
        B.edge(a, "arch:m:bench")
    B.edge("arch:m:bench", "arch:m:cmp")
    B.edge("arch:m:cmp", "arch:m:gate")
    B.edge("arch:m:gate", "arch:m:select", "meets", "verified")
    for a in ("arch:m:ft", "arch:m:distill", "arch:m:prop"):
        B.edge("arch:m:gate", a, "fails", "inferred")
        B.edge(a, "arch:m:rebench")
    B.edge("arch:m:select", "arch:m:route")
    B.edge("arch:m:route", "arch:m:deploy")
    B.edge("arch:m:rebench", "arch:m:val")
    B.edge("arch:m:val", "arch:m:deploy")

    # ── 5 intelligent execution ─────────────────────────────────────────────────────────────────────────────
    jobs = Counter(s for s in db.scalars(select(m.OpsJob.status).where(m.OpsJob.org_key == org)))
    stages_c = Counter(s for s in db.scalars(select(m.OpsCase.stage).where(m.OpsCase.id.in_(case_ids or [0]))))
    B.node("arch:x:orch", "exec", 4, 0, "Orchestrator", "Discover → investigate → develop → validate → deploy", str(len(case_ids)), "cases",
           info=_info("Orchestrator", "Intelligent execution", "A persistent job queue moves each finding through its lifecycle; every stage change is logged.",
                      [("Cases", len(case_ids)), ("Jobs queued", jobs.get("queued", 0)), ("Jobs failed", jobs.get("failed", 0))],
                      [_rows("Cases by stage", [(k.replace('_', ' '), v) for k, v in stages_c.most_common()])]))
    B.edge("arch:m:deploy", "arch:x:orch", "serves", "verified")
    by_key = {a.template_key: a for a in agents}
    keys = list(dict.fromkeys(list(by_key) + sorted(c.recommended, key=lambda k: -len(c.recommended[k]))))
    keys = [k for k in keys if k in c.templates][:TOP_AGENTS]
    for k in keys:
        n = c.agent_node(k)
        a = by_key.get(k)
        if a:
            n["status"] = "" if a.status == "active" else n.get("status", "")
            n["badges"] = [{"text": a.status, "tone": {"active": "green", "suspended": "red", "paused": "orange"}.get(a.status, "gray")}]
        B.node(f"agent:{k}", "agent", 4, 1, "", base=n)
        B.edge("arch:x:orch", f"agent:{k}", "", "verified" if a else "recommendation")
    pol = autonomy.view(db, org, ind)
    eff = pol.get("effective") or {"mode": pol["mode"], "paused": pol["paused"]}
    B.node("arch:x:auth", "exec", 4, 2, "Authorization", "Every action checked at run time", eff["mode"], "mode",
           badges=[{"text": "stopped", "tone": "red"}] if eff.get("paused") else None,
           info=_info("Authorization", "Intelligent execution", "Each planned action is decided run, ask or block, from the mode, the action's grant and limits, and whether validation could test it.",
                      [("Mode", eff["mode"]), ("Emergency stop", "on" if eff.get("paused") else "off"), ("Action types", len(pol["actions"]))],
                      [_rows("Action types", [(x["label"], f"{x['risk']} risk · {'allowed' if x['grant']['allowed'] else 'needs a person'}") for x in pol["actions"]])]))
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.case_id.in_(case_ids or [0]))).all()
    st = Counter(x.status for x in acts)
    B.node("arch:x:act", "exec", 4, 3, "Actions", "Idempotent · before-image kept", str(st.get("done", 0)), "executed",
           info=_info("Actions", "Intelligent execution", "Changes agents plan. Each runs once, keeps what it replaced, and can be rolled back. Real systems have no write channel yet: their actions are listed for a person.",
                      [("Executed", st.get("done", 0)), ("Awaiting approval", st.get("awaiting_approval", 0)), ("Blocked", st.get("blocked", 0))],
                      [_rows("By status", [(k.replace('_', ' '), v) for k, v in st.most_common()])]))
    for k in keys:
        B.edge(f"agent:{k}", "arch:x:auth")
    B.edge("arch:x:auth", "arch:x:act", "run · ask · block", "verified")

    # ── 6 governance & oversight ────────────────────────────────────────────────────────────────────────────
    B.node("arch:g:policy", "guard", 5, 0, "Execution policy", f"v{pol['version']} · set by an admin only", eff["mode"], "mode",
           info=_info("Execution policy", "Governance & oversight", "Agents can never change these settings; only a signed-in admin can, and each change is logged.",
                      [("Mode", eff["mode"]), ("Version", pol["version"]), ("Granted action types", sum(1 for x in pol["actions"] if x["grant"]["allowed"]))]))
    B.node("arch:g:phi", "guard", 5, 0, "PHI boundary", "De-identified · BAA-covered models only", "on" if llm_on else "off", "LLM gateway",
           info=_info("PHI boundary", "Governance & oversight", "Records stay in Althais. Task models run in-process; an LLM is reached only through the de-identifying gateway on a BAA-covered service.",
                      [("Agents' LLM gateway", "on" if llm_on else "off"), ("AI provider", provider or "none")]))
    B.node("arch:g:approve", "guard", 5, 1, "Human approval", "Anything that changes a system", str(st.get("awaiting_approval", 0)), "waiting",
           info=_info("Human approval", "Governance & oversight", "A person approves or declines any change outside the grants. Claim changes always need a person in healthcare.",
                      [("Waiting", st.get("awaiting_approval", 0)), ("Approved", st.get("approved", 0) + st.get("done", 0)), ("Declined", st.get("declined", 0))]))
    try:
        import agent_loop as al
        n_audit = db.scalar(select(func.count()).select_from(al.AgentAudit).where(al.AgentAudit.org_key == org)) or 0
    except Exception:
        n_audit = 0
    B.node("arch:g:audit", "guard", 5, 2, "Audit chain", "Hash-chained · tamper-evident", f"{n_audit:,}", "entries",
           info=_info("Audit chain", "Governance & oversight", "Every stage change, decision and action is appended to a hash-chained log; a changed or deleted row breaks the chain.",
                      [("Entries", f"{n_audit:,}")]))
    B.edge("arch:x:auth", "arch:g:policy", "reads", "verified")
    B.edge("arch:x:act", "arch:g:approve", "ask", "verified")
    B.edge("arch:g:policy", "arch:g:audit")
    B.edge("arch:g:approve", "arch:g:audit")
    B.edge("arch:g:phi", "arch:g:audit")

    # ── 7 continuous optimization ───────────────────────────────────────────────────────────────────────────
    ok, bad = st.get("done", 0), st.get("failed", 0) + st.get("rolled_back", 0)
    B.node("arch:l:verify", "learn", 6, 0, "Outcome verification", "Re-sync, re-run discovery on touched records", f"{ok}/{ok + bad}" if ok + bad else "0", "verified",
           info=_info("Outcome verification", "Continuous optimization", "After an action, the system is synced again and discovery re-run: is the problem gone for the records it touched?",
                      [("Succeeded", ok), ("Failed or rolled back", bad)]))
    resolved = [f for f in all_f if f.state == "resolved"]
    B.node("arch:l:impact", "learn", 6, 1, "Impact measurement", "Resolved problems' value", _money(sum(f.impact_dollars for f in resolved)), "resolved",
           info=_info("Impact measurement", "Continuous optimization", "The estimated value of problems that are now resolved. Realized savings need payment records after the fix; see Impact.",
                      [("Resolved findings", len(resolved)), ("Their estimated value", _money(sum(f.impact_dollars for f in resolved)))]))
    B.node("arch:l:drift", "learn", 6, 1, "Drift monitoring", "Population stability index", str(len(prod)), "monitored",
           info=_info("Drift monitoring", "Continuous optimization", "Today's records are compared with each production model's training profile (PSI).", [("Models monitored", len(prod))]))
    corrections = life.get("user_correction", 0)
    dismissed = sum(1 for f in all_f if f.state == "dismissed")
    B.node("arch:l:feedback", "learn", 6, 1, "Human corrections", "Not-a-problem reports, declines", str(corrections + dismissed), "signals",
           info=_info("Human corrections", "Continuous optimization", "Findings marked not a problem and declined actions are outcomes too; they count toward retraining.",
                      [("Marked not a problem", corrections), ("Dismissed findings", dismissed), ("Declined actions", st.get("declined", 0))]))
    B.node("arch:l:retrain", "learn", 6, 2, "Retraining", f"After {modeling.RETRAIN_AFTER} new outcomes", str(len(rebench)), "retrains",
           info=_info("Retraining", "Continuous optimization", f"An agent's task is retrained after {modeling.RETRAIN_AFTER} new verified outcomes or corrections, and the new version must pass the same gate.",
                      [("Retrains", len(rebench)), ("Threshold", modeling.RETRAIN_AFTER)]))
    disc_runs = len({f.discovery_run for f in all_f if f.discovery_run})
    B.node("arch:l:rediscover", "learn", 6, 2, "Re-discovery", "Periodic, on every new sync", str(disc_runs), "runs",
           info=_info("Re-discovery", "Continuous optimization", "Discovery runs again on a schedule and after each sync, so new problems surface and fixed ones close.",
                      [("Discovery runs with findings", disc_runs), ("Last finding", _when(last_disc))]))
    B.edge("arch:g:audit", "arch:l:verify")
    B.edge("arch:l:verify", "arch:l:impact")
    B.edge("arch:l:verify", "arch:l:feedback")
    B.edge("arch:l:drift", "arch:l:retrain")
    B.edge("arch:l:feedback", "arch:l:retrain")
    B.edge("arch:l:impact", "arch:l:rediscover")
    B.edge("arch:l:retrain", "arch:m:data", "new labels", "loop")
    B.edge("arch:l:rediscover", "arch:disc", "re-runs", "loop")
    B.edge("arch:l:verify", "arch:norm", "re-syncs", "loop")

    infos = {k: v.pop("_info", None) for k, v in B.nodes.items()}
    return {"nodes": list(B.nodes.values()), "edges": B.edges, "bands": [{"key": k, "title": t, "kind": kd} for k, t, kd in BANDS], "_infos": infos}


def view(c) -> dict:
    d = build(c)
    d.pop("_infos", None)
    return d


def detail(c, node_id: str) -> Optional[dict]:
    """The panel for an architecture node (arch:...)."""
    d = build(c)
    n = next((x for x in d["nodes"] if x["id"] == node_id), None)
    info = d["_infos"].get(node_id)
    if not n or not info:
        return None
    return {"id": node_id, "kind": n["kind"], **info}


def card(c, node_id: str) -> Optional[dict]:
    d = build(c)
    return next((x for x in d["nodes"] if x["id"] == node_id), None)
