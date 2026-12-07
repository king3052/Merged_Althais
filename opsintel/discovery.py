"""Discovery engine: run every rule of each industry the org has connected, rank what they find, store it.

A rule is deterministic code over the org's graph (graph.GraphView): SQL-like grouping, fixed rules, statistics.
What a rule may call "verified": a fact the records show directly (a denial with its reason code, a work order closed
with no inspection). Anything inferred from a pattern (a provider or station that stands out statistically) is a
"hypothesis", and says so. Phase 3 adds model-written hypotheses through agent_model.call only; they will always be
"hypothesis" too.

Stored findings are keyed by a fingerprint of the rule and its evidence, so running discovery again doesn't duplicate
them, and a person's decision (accepted, dismissed) stays with the finding. A finding a new run no longer produces is
marked "superseded" (the data changed), never "resolved": resolution needs an outcome.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Dict, List

from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al                           # the hash-chained audit log
from opsintel import graph as gr
from opsintel import models as m
from opsintel import registry, roi
from opsintel.types import Finding


def industries(db: Session, org: str) -> List[str]:
    return sorted(set(db.scalars(select(m.OpsConnector.industry).where(m.OpsConnector.org_key == org))))


def fingerprint(f: Finding) -> str:
    return hashlib.sha256(json.dumps([f.rule, sorted(f.evidence)]).encode()).hexdigest()


def find(view: gr.GraphView) -> List[Finding]:
    """Every finding the industry's rules produce over this view, ranked. A rule that fails is reported, not skipped silently."""
    out: List[Finding] = []
    for key, rule in registry.get(view.industry).rules():
        for f in rule(view):
            if f.rule != key:
                f = f.model_copy(update={"rule": key})
            out.append(f)
    return roi.rank(out)


def run(db: Session, org: str, actor: str) -> Dict:
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    summary = {"run": run_id, "industries": {}, "new": 0, "updated": 0, "superseded": 0, "errors": []}
    existing = {f.fingerprint: f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    seen = set()
    grown: Dict[str, List[set]] = {}
    for ind in industries(db, org):
        view = gr.load(db, org, ind)
        try:
            found = find(view)
        except Exception as e:                       # one industry's broken rule doesn't hide another's findings
            summary["errors"].append(f"{ind}: {type(e).__name__}: {str(e)[:200]}")
            continue
        summary["industries"][ind] = len(found)
        for f in found:
            fp = fingerprint(f)
            seen.add(fp)
            grown.setdefault(f.rule, []).append(set(f.evidence))
            row = existing.get(fp)
            fields = dict(industry=ind, rule=f.rule, status=f.status, title=f.title[:255], frequency=f.frequency,
                          confidence=f.confidence, impact_dollars=round(f.impact.dollars, 2), impact_basis=f.impact.basis,
                          difficulty=f.difficulty, risk=f.risk, score=roi.rank_score(f), agent_template=f.agent_template,
                          body=m.seal(f.model_dump()), discovery_run=run_id)
            if row is None:
                db.add(m.OpsFinding(org_key=org, fingerprint=fp, state="open", **fields))
                summary["new"] += 1
            else:
                for k, v in fields.items():
                    setattr(row, k, v)
                if row.state in ("superseded", "resolved"):      # it's back in the records
                    row.state = "open"
                summary["updated"] += 1
    for fp, row in existing.items():
        if fp in seen:
            continue
        if row.state == "open":
            row.state = "superseded"
            summary["superseded"] += 1
        elif row.state == "accepted":
            # the same problem found again over more records (the data grew): the new finding replaces this one.
            # A finding that vanished because an agent fixed it is left for outcome verification to resolve.
            old = set(m.unseal(row.body).get("evidence", []))
            if old and any(len(old & new) >= 0.5 * len(old) for new in grown.get(row.rule, [])):
                row.state = "superseded"
                summary["superseded"] += 1
    al.audit(db, org, actor, "ops_discover", detail=f"run {run_id}: {summary['new']} new, {summary['updated']} updated, {summary['superseded']} superseded")
    db.commit()
    return summary


def view_row(r: m.OpsFinding, full: bool = False) -> dict:
    d = {"id": r.id, "industry": r.industry, "rule": r.rule, "status": r.status, "state": r.state, "title": r.title,
         "frequency": r.frequency, "confidence": r.confidence, "impact_dollars": r.impact_dollars, "impact_basis": r.impact_basis,
         "difficulty": r.difficulty, "risk": r.risk, "score": r.score, "agent_template": r.agent_template, "run": r.discovery_run,
         "decided_by": r.decided_by}
    if full:
        d["finding"] = m.unseal(r.body)
    return d


def decide(db: Session, org: str, fid: int, state: str, actor: str) -> m.OpsFinding:
    if state not in ("accepted", "dismissed", "open"):
        raise ValueError("state must be accepted, dismissed or open")
    r = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == fid))
    if r is None:
        raise LookupError("No such finding.")
    r.state, r.decided_by = state, actor[:255]
    al.audit(db, org, actor, "ops_finding_" + state, detail=f"finding {fid} ({r.rule})")
    db.commit()
    return r
