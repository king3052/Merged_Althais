"""Agent development: from a finding to an agent specification, generically (no industry is named here).

plan() answers, from the registry, the adapter and the org's own data:
    capabilities   what resolving the problem takes: the template's tools and the adapter's actions for the rule
    systems        which connected systems the agent reads (where the evidence came from) and would write (the action's table)
    reuse          an agent already developed for this template is reused (a new problem of the same kind)
    approach       rules, ml or llm, and why:
                     rules  the problem is found by an exact rule over the records, so a model adds nothing measurable
                     ml     the adapter supplies a labelled dataset for one of the agent's tasks with enough rows: train a
                            candidate and keep it only if it beats the rule (modeling.py's gate)
                     llm    only for work that needs unstructured text and only through agent_model (the BAA/de-id gateway);
                            no adapter asks for it yet, so it is never chosen
    criteria       what validation must show before deployment (validate() in engine.py checks each one)
"""
from __future__ import annotations

from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsintel import execution, modeling, registry
from opsintel import models as m

COVERAGE_MIN = 0.8          # share of the finding's records an action must be able to address
RESOLVE_MIN = 0.9           # share the dry run must show fixed
PRECISION_MIN = 0.8         # held-out precision of whatever the agent uses to decide


def actions_for(industry: str, rule: str) -> List[registry.ActionType]:
    return [a for a in registry.get(industry).actions() if rule in a.rules]


def plan(db: Session, org: str, finding: m.OpsFinding, body: dict, agent: Optional[m.OpsAgent]) -> Dict:
    ad = registry.get(finding.industry)
    t = registry.all_templates().get(finding.agent_template)
    acts = actions_for(finding.industry, finding.rule)
    cons = {c.id: c for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.industry == finding.industry))}
    reads = sorted({c.name for c in cons.values()})
    writes = []
    for a in acts:
        if a.external:
            conn, why = execution.channel_for(db, org, finding.industry, a.table)
            writes.append({"action": a.key, "table": a.table, "system": conn.name if conn else "", "channel": "sandbox" if conn and not why else "",
                           "simulated": bool(conn and conn.simulated), "note": why})
    ds = modeling.dataset_for(finding.industry, finding.agent_template)
    approach, why = "rules", "The problem is found by an exact rule over the records, so a model would add nothing measurable."
    train_task = ""
    if ds is not None:
        n = modeling.labelled_rows(db, org, finding.industry, ds.task)
        if n >= ds.min_rows:
            approach, train_task = "ml", ds.task
            why = (f"{n} labelled records exist for “{ds.label}”. Train a candidate and benchmark it against the rule "
                   f"({ds.baseline_label}); keep it only if it does measurably better.")
        else:
            why = f"Only {n} labelled records for “{ds.label}” ({ds.min_rows} needed), so the deterministic rule is used."
    criteria = []
    if acts:
        criteria.append({"key": "coverage", "label": f"An action can address at least {COVERAGE_MIN:.0%} of the affected records"})
        if any(a.external and a.outcome == "immediate" for a in acts):
            criteria.append({"key": "dry_run", "label": f"Applied to a copy of the records, the fix clears at least {RESOLVE_MIN:.0%} of the problem and creates no new ones"})
        if any(a.external for a in acts):
            criteria.append({"key": "reversible", "label": "Every change to a connected system can be rolled back"})
    if ds is not None:
        criteria.append({"key": "precision", "label": f"What the agent uses to decide is at least {PRECISION_MIN:.0%} precise on held-out records"})
    return {
        "template": finding.agent_template, "name": t.name if t else finding.agent_template, "industry": finding.industry,
        "reuse": bool(agent), "reused_version": agent.version if agent else 0,
        "capabilities": (t.tools if t else []) + [a.label for a in acts],
        "actions": [{"key": a.key, "label": a.label, "external": a.external, "risk": a.risk, "ceiling": a.ceiling,
                     "permission": a.permission, "outcome": a.outcome} for a in acts],
        "systems": {"reads": reads, "writes": writes},
        "approach": approach, "approach_why": why, "train_task": train_task,
        "llm": "Not needed: no step needs free text, and any model call would go only through Althais's model gateway (BAA-covered, logged).",
        "criteria": criteria, "declared_validation": t.validation if t else [],
        "permissions_needed": sorted({a.permission for a in acts} | set(t.permissions if t else [])),
        "adapter_label": ad.label,
    }
