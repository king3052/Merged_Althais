"""Aerospace manufacturing adapter: work orders, inspections, nonconformance reports (NCRs) and suppliers.

Built to show the core is industry-agnostic: this file and a synthetic data generator are the whole change. It has only
been run on synthetic data (synthetic_only = True), and its rules are generic quality-system checks, not any standard's
certified requirements.

Source tables:
    work_orders      wo_id, part_number, supplier, station, opened_at, closed_at, status, requires_inspection, updated_at
    inspections      inspection_id, wo_id, result, inspected_at, updated_at
    nonconformances  ncr_id, wo_id, part_number, supplier, defect_code, disposition, cost, opened_at, updated_at

Graph: work_order -for_part-> part; part -supplied_by-> supplier; work_order -at_station-> station;
inspection -inspects-> work_order; ncr -raised_on-> work_order; ncr -against-> supplier.
"""
from __future__ import annotations

import datetime as dt
import statistics
from collections import defaultdict
from typing import Dict, List, Tuple

from opsintel.graph import GraphView
from opsintel.registry import ActionType, Adapter, DatasetSpec, Stage
from opsintel.types import AgentTemplate, Finding, ImpactEstimate, Record

MIN_RECURRING = 3
BOTTLENECK_MIN_ORDERS = 10
BOTTLENECK_RATIO = 2.0


def _f(v) -> float:
    try:
        return float(str(v).replace("$", "").replace(",", "") or 0)
    except ValueError:
        return 0.0


def _t(s: str):
    s = (s or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


class Aerospace(Adapter):
    name = "aerospace"
    label = "Aerospace manufacturing (work orders, inspections, NCRs)"
    synthetic_only = True
    entity_types = {"work_order": "A shop work order", "part": "A part number", "supplier": "A supplier of material or parts",
                    "station": "A work center", "inspection": "A quality inspection", "ncr": "A nonconformance report"}
    relation_types = {"for_part": "work order → part", "supplied_by": "part → supplier", "at_station": "work order → station",
                      "inspects": "inspection → work order", "raised_on": "NCR → work order", "against": "NCR → supplier"}
    tables = {"work_orders": ["wo_id", "part_number", "supplier", "station", "opened_at", "closed_at", "status", "requires_inspection", "updated_at"],
              "inspections": ["inspection_id", "wo_id", "result", "inspected_at", "updated_at"],
              "nonconformances": ["ncr_id", "wo_id", "part_number", "supplier", "defect_code", "disposition", "cost", "opened_at", "updated_at"]}

    def normalize(self, rows: List[dict]) -> Tuple[List[Record], List[Tuple[int, str]]]:
        recs: List[Record] = []
        bad: List[Tuple[int, str]] = []
        seen = set()

        seen_edges = set()

        def node(t, i, attrs=None):
            if (t, i) in seen and not attrs:
                return
            seen.add((t, i))
            recs.append(Record(kind="entity", etype=t, ext_id=i, attrs=attrs or {}))

        def edge(r, st, si, dt_, di, ev):
            k = (r, st, si, dt_, di)
            if k in seen_edges:
                return
            seen_edges.add(k)
            recs.append(Record(kind="relation", etype=r, src_type=st, src_ext_id=si, dst_type=dt_, dst_ext_id=di, evidence=ev))

        for i, r in enumerate(rows):
            t = r.get("_table")
            if t == "work_orders":
                wo = str(r.get("wo_id") or "").strip()
                if not wo:
                    bad.append((i, "work order without wo_id"))
                    continue
                req = str(r.get("requires_inspection", "")).strip().lower() in ("y", "yes", "true", "1")
                node("work_order", wo, {"part": r.get("part_number", ""), "station": r.get("station", ""), "opened_at": r.get("opened_at", ""),
                                        "closed_at": r.get("closed_at", ""), "status": (r.get("status") or "").lower(), "requires_inspection": req})
                if r.get("part_number"):
                    node("part", r["part_number"])
                    edge("for_part", "work_order", wo, "part", r["part_number"], "work_orders.part_number")
                    if r.get("supplier"):
                        node("supplier", r["supplier"])
                        edge("supplied_by", "part", r["part_number"], "supplier", r["supplier"], "work_orders.supplier")
                if r.get("station"):
                    node("station", r["station"])
                    edge("at_station", "work_order", wo, "station", r["station"], "work_orders.station")
            elif t == "inspections":
                iid, wo = str(r.get("inspection_id") or "").strip(), str(r.get("wo_id") or "").strip()
                if not iid or not wo:
                    bad.append((i, "inspection without inspection_id or wo_id"))
                    continue
                node("inspection", iid, {"result": (r.get("result") or "").lower(), "at": r.get("inspected_at", "")})
                edge("inspects", "inspection", iid, "work_order", wo, "inspections.wo_id")
            elif t == "nonconformances":
                nid = str(r.get("ncr_id") or "").strip()
                if not nid:
                    bad.append((i, "NCR without ncr_id"))
                    continue
                node("ncr", nid, {"part": r.get("part_number", ""), "supplier": r.get("supplier", ""), "defect": (r.get("defect_code") or "").upper(),
                                  "disposition": (r.get("disposition") or "").lower(), "cost": _f(r.get("cost")), "opened_at": r.get("opened_at", "")})
                if r.get("wo_id"):
                    edge("raised_on", "ncr", nid, "work_order", r["wo_id"], "nonconformances.wo_id")
                if r.get("supplier"):
                    node("supplier", r["supplier"])
                    edge("against", "ncr", nid, "supplier", r["supplier"], "nonconformances.supplier")
            else:
                bad.append((i, f"unknown table {t!r}"))
        return recs, bad

    process_anchor = "work_order"
    finding_stage = {"recurring_supplier_defect": "nonconformance", "closed_without_inspection": "inspected",
                     "station_cycle_time_outlier": "completed"}

    departments = {"opened": "Production planning", "completed": "Manufacturing", "inspected": "Quality", "nonconformance": "Quality"}

    def process_stages(self) -> List[Stage]:
        return [Stage("opened", "Work order opened", None, lambda g, wo, w: w.get("opened_at", ""), "The order was released to the shop"),
                Stage("completed", "Work completed", "opened", lambda g, wo, w: w.get("closed_at", ""), "The order was closed"),
                Stage("inspected", "Inspected", "completed", _inspected_at, "A linked inspection was recorded"),
                Stage("nonconformance", "Nonconformance raised", "completed", _ncr_at, "An NCR was raised against the order")]

    def record_label(self, etype, ext_id, attrs):
        if etype == "work_order":
            return ext_id, " · ".join(x for x in (attrs.get("part", ""), attrs.get("station", "")) if x)
        if etype == "ncr":
            return ext_id, " · ".join(x for x in (attrs.get("part", ""), attrs.get("defect", ""), attrs.get("disposition", "")) if x)
        if etype == "inspection":
            return ext_id, attrs.get("result", "")
        if etype in ("part", "supplier", "station"):
            return ext_id, self.entity_types.get(etype, "")
        return super().record_label(etype, ext_id, attrs)

    def rules(self):
        return [("recurring_supplier_defect", recurring_supplier_defect),
                ("closed_without_inspection", closed_without_inspection),
                ("station_cycle_time_outlier", station_cycle_time_outlier)]

    def agent_templates(self) -> List[AgentTemplate]:
        return TEMPLATES

    def actions(self) -> List[ActionType]:
        return ACTIONS

    def datasets(self) -> Dict[str, DatasetSpec]:
        return {d.task: d for d in DATASETS}


def _inspected_at(g, wo, w):
    ats = [(a or {}).get("at", "") for _, a in g.related("work_order", wo, "inspects", direction="in")]
    ats = [a for a in ats if a]
    return min(ats) if ats else ""


def _ncr_at(g, wo, w):
    ats = [(a or {}).get("opened_at", "") for _, a in g.related("work_order", wo, "raised_on", direction="in")]
    ats = [a for a in ats if a]
    return min(ats) if ats else ""


def recurring_supplier_defect(g: GraphView) -> List[Finding]:
    groups: Dict[Tuple[str, str, str], List[Tuple[str, dict]]] = defaultdict(list)
    for nid, n in g.entities("ncr"):
        if n.get("part") and n.get("supplier") and n.get("defect"):
            groups[(n["part"], n["supplier"], n["defect"])].append((nid, n))
    out = []
    for (part, sup, defect), items in sorted(groups.items()):
        if len(items) < MIN_RECURRING:
            continue
        cost = round(sum(n.get("cost", 0) for _, n in items), 2)
        disp = defaultdict(int)
        for _, n in items:
            disp[n.get("disposition") or "unknown"] += 1
        out.append(Finding(
            rule="recurring_supplier_defect", status="verified",
            title=f"{part} from {sup}: defect {defect} on {len(items)} NCRs",
            cause=f"The same defect on the same part from the same supplier, {len(items)} times. Likely cause: the supplier's "
                  "process, or incoming inspection that doesn't check for it. Root cause needs the supplier's investigation.",
            frequency=len(items), confidence=0.9, evidence=[f"ncr:{nid}" for nid, _ in items],
            impact=ImpactEstimate(dollars=cost, basis="observed", method="sum of the cost recorded on each NCR",
                                  inputs={"ncrs": len(items), "recorded_cost": cost, "dispositions": dict(disp)},
                                  assumptions=["Uses the cost entered on each NCR; downstream costs (delays, expedites) aren't included."]),
            intervention=f"Issue a supplier corrective action request to {sup} for {defect} on {part}, and add a check for "
                         f"{defect} to incoming inspection of {part} until the supplier's fix is verified.",
            agent_template="supplier_quality_agent", difficulty="medium", risk="low",
            details=[{"ncr": nid, "disposition": n.get("disposition"), "cost": n.get("cost")} for nid, n in items]))
    return out


def closed_without_inspection(g: GraphView) -> List[Finding]:
    missing = []
    for wo, w in g.entities("work_order"):
        if w.get("status") == "closed" and w.get("requires_inspection"):
            if not g.related("work_order", wo, "inspects", direction="in"):
                missing.append(wo)
    if not missing:
        return []
    return [Finding(
        rule="closed_without_inspection", status="verified",
        title=f"{len(missing)} work order{'s' if len(missing) != 1 else ''} closed without the required inspection",
        cause="These orders are marked as requiring inspection and are closed, with no inspection record linked. Likely cause: "
              "closing an order doesn't check for its inspection, or inspections are recorded somewhere this connector doesn't read.",
        frequency=len(missing), confidence=0.8, evidence=[f"work_order:{w}" for w in sorted(missing)],
        impact=ImpactEstimate(dollars=0.0, method="no dollar estimate", inputs={"orders": len(missing)},
                              assumptions=["Nothing in these records ties a missed inspection to a cost, so no dollars are claimed. It is a quality-system gap."]),
        intervention="Block closing a work order that requires inspection until a passing inspection is linked; review these orders' parts.",
        agent_template="inspection_gate_agent", difficulty="low", risk="medium",
        details=[{"work_order": w, "part": (g.get("work_order", w) or {}).get("part")} for w in sorted(missing)][:200])]


def station_cycle_time_outlier(g: GraphView) -> List[Finding]:
    hours: Dict[str, List[Tuple[str, float]]] = defaultdict(list)
    for wo, w in g.entities("work_order"):
        a, b = _t(w.get("opened_at")), _t(w.get("closed_at"))
        if a and b and b > a and w.get("station"):
            hours[w["station"]].append((wo, (b - a).total_seconds() / 3600))
    allh = [h for v in hours.values() for _, h in v]
    if len(allh) < BOTTLENECK_MIN_ORDERS * 2:
        return []
    overall = statistics.median(allh)
    out = []
    for st, items in sorted(hours.items()):
        if len(items) < BOTTLENECK_MIN_ORDERS:
            continue
        others = [h for s, v in hours.items() if s != st for _, h in v]
        med, base = statistics.median(h for _, h in items), statistics.median(others)
        if base <= 0 or med / base < BOTTLENECK_RATIO:
            continue
        excess = round(sum(max(0.0, h - base) for _, h in items), 1)
        out.append(Finding(
            rule="station_cycle_time_outlier", status="hypothesis",
            title=f"{st}: median {med:.0f} h per order vs {base:.0f} h at other stations",
            cause="Hypothesis: a bottleneck at this station (capacity, queueing or rework). Orders differ in content, so the "
                  "gap alone doesn't prove it; check the station's queue and rework loops.",
            frequency=len(items), confidence=0.6, evidence=[f"work_order:{wo}" for wo, _ in items],
            impact=ImpactEstimate(hours=excess, basis="observed", method="sum over this station's orders of hours above the other stations' median",
                                  inputs={"orders": len(items), "station_median_h": round(med, 1), "others_median_h": round(base, 1), "overall_median_h": round(overall, 1)},
                                  assumptions=["Elapsed time, not labor time. No labor rate is assumed, so no dollars are claimed."]),
            intervention="Study the station's queue and rework: where orders wait, and why. If confirmed, rebalance capacity or fix the rework source.",
            agent_template="flow_monitor_agent", difficulty="high", risk="low"))
    return out


# ── interventions ───────────────────────────────────────────────────────────────────────────────────────────────

def plan_reopen_for_inspection(b: dict, g: GraphView) -> List[dict]:
    steps = []
    for key in b.get("evidence", []):
        et, _, wo = key.partition(":")
        w = g.get("work_order", wo) if et == "work_order" else None
        if w and w.get("status") == "closed":
            steps.append({"table": "work_orders", "key_field": "wo_id", "key": wo, "set": {"status": "reopened"}, "evidence": [key], "dollars": 0.0,
                          "summary": f"reopen work order {wo} until its required inspection is recorded"})
    return steps


def plan_incoming_inspection_rule(b: dict, g: GraphView) -> List[dict]:
    title = b.get("title", "")
    part, _, rest = title.partition(" from ")
    sup, _, tail = rest.partition(": defect ")
    defect = tail.split(" on ")[0] if tail else ""
    if not (part and sup and defect):
        return []
    return [{"artifact": {"kind": "inspection_rule", "part": part, "supplier": sup, "defect": defect,
                          "description": f"Check incoming {part} from {sup} for defect {defect} until the supplier's fix is verified; draft a corrective action request with the NCRs as evidence."},
             "evidence": list(b.get("evidence", [])), "summary": f"add an incoming inspection check for {defect} on {part} and draft a corrective action request"}]


def plan_flow_watch(b: dict, g: GraphView) -> List[dict]:
    station = b.get("title", "").split(":")[0].strip()
    if not station:
        return []
    return [{"artifact": {"kind": "flow_watch", "station": station, "inputs": (b.get("impact") or {}).get("inputs", {}),
                          "description": f"Track {station}'s median cycle time daily against the other stations and report the orders that wait longest."},
             "evidence": list(b.get("evidence", [])), "summary": f"start a daily cycle-time watch on {station}"}]


ACTIONS = [
    ActionType("reopen_for_inspection", "Reopen work orders closed without inspection", ("closed_without_inspection",),
               "Sets each order back to reopened in the shop system until its required inspection is linked.",
               "write:work_orders", external=True, risk="medium", reversible=True, ceiling="autonomous", outcome="immediate",
               plan=plan_reopen_for_inspection, table="work_orders"),
    ActionType("incoming_inspection_rule", "Add an incoming inspection check and draft a corrective action request", ("recurring_supplier_defect",),
               "A check and a draft inside Althais. Nothing is sent to the supplier.",
               "configure:agent_rules", external=False, risk="low", reversible=True, ceiling="autonomous", outcome="delayed",
               plan=plan_incoming_inspection_rule),
    ActionType("flow_watch", "Start a daily cycle-time watch on the station", ("station_cycle_time_outlier",),
               "A daily report inside Althais. Changes no connected system.",
               "create:reports", external=False, risk="low", reversible=True, ceiling="autonomous", outcome="delayed",
               plan=plan_flow_watch),
]


TEMPLATES = [
    AgentTemplate(
        key="supplier_quality_agent", acts_at=["nonconformance"], name="Supplier quality agent", industry="aerospace",
        purpose="Turn recurring supplier defects into corrective action requests and tighter incoming inspection.",
        instructions=["Group NCRs by part, supplier and defect; when a group recurs, draft a corrective action request with the NCRs as evidence.",
                      "Propose an incoming inspection check for the defect until the supplier's fix is verified."],
        tools=["read:ncrs", "read:work_orders", "draft:scar"],
        permissions=["read:quality_records", "propose:scar", "propose:inspection_plan_change"],
        triggers=["NCR created", "weekly"], validation=["Quality engineer approves every request before it's sent"],
        success_metrics=["repeat NCR rate for the part and supplier", "NCR cost per month"]),
    AgentTemplate(
        key="inspection_gate_agent", acts_at=["inspected"], name="Inspection gate agent", industry="aerospace",
        purpose="Stop work orders closing without their required inspection.",
        instructions=["Before a work order requiring inspection closes, check a passing inspection is linked; if not, hold it and notify quality."],
        tools=["read:work_orders", "read:inspections"], permissions=["read:work_orders", "read:inspections", "propose:close_hold"],
        triggers=["work order close requested"], validation=["Replay over closed orders: holds it would have placed"],
        success_metrics=["orders closed without inspection (target 0)"]),
    AgentTemplate(
        key="flow_monitor_agent", acts_at=["completed"], name="Flow monitor agent", industry="aerospace",
        purpose="Watch station cycle times and flag queues and rework loops as they form.",
        instructions=["Track elapsed time per station daily; flag a station whose median doubles against the others, with the orders."],
        tools=["read:work_orders"], permissions=["read:work_orders"], triggers=["daily"],
        validation=["Production control confirms or dismisses each flag"], success_metrics=["median cycle time at flagged stations"]),
]

ADAPTER = Aerospace()


# ── datasets for the model engine ───────────────────────────────────────────────────────────────────────────

def _shift(ts: str) -> str:
    t = _t(ts)
    return "" if not t else ("day" if 6 <= t.hour < 14 else "swing" if 14 <= t.hour < 22 else "night")


def defect_rows(g: GraphView):
    """One row per work order: will it raise a nonconformance? Features known when the order opens."""
    ids, X, y = [], [], []
    for wo, w in sorted(g.entities("work_order")):
        ids.append(wo)
        part = w.get("part", "")
        sup = g.related("part", part, "supplied_by") if part else []
        st, sh = w.get("station", ""), _shift(w.get("opened_at", ""))
        X.append({"part": part, "supplier": sup[0][0] if sup else "", "station": st, "requires_inspection": w.get("requires_inspection", ""),
                  "shift": sh, "part_station": f"{part}|{st}", "part_shift": f"{part}|{sh}"})     # crosses: defects depend on both
        y.append(int(bool(g.related("work_order", wo, "raised_on", direction="in"))))
    return ids, X, y


def _prior_ncr(x: dict) -> bool:
    return x.get("part") == "BRK-2207"


def cycle_series(g: GraphView):
    """Hours per closed work order, per station, in the order the work was opened."""
    out: Dict[str, List[Tuple[str, float]]] = defaultdict(list)
    for wo, w in g.entities("work_order"):
        a, b = _t(w.get("opened_at")), _t(w.get("closed_at"))
        if a and b and b > a and w.get("station"):
            out[w["station"]].append((w["opened_at"], round((b - a).total_seconds() / 3600, 3)))
    return {k: sorted(v) for k, v in out.items()}


DATASETS = [
    DatasetSpec("wo_defect", "Will this work order raise a nonconformance?", (), defect_rows, baseline=_prior_ncr,
                baseline_label="Rule: orders for the part with recurring defects (BRK-2207) are flagged", min_rows=150, min_positive=20,
                objective="Predict which work orders will raise a nonconformance, so inspection is focused where defects happen.", stage="inspected"),
    DatasetSpec("station_cycle_time", "How long will the next order take at each station?", (), cycle_series, baseline=None,
                baseline_label="Baseline: each station's average cycle time so far", min_rows=60, kind="forecast",
                objective="Forecast cycle time per station so bottlenecks show before orders back up.", stage="completed"),
]