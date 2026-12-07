"""ROI engine (Phase 1): the arithmetic behind every dollar figure, and the order findings are shown in.

Rules for every number:
  * it comes with its formula (ImpactEstimate.method), every input (inputs) and every assumption (assumptions)
  * basis "observed" means summed straight from the records (e.g. the cost on each nonconformance report);
    "estimated" means it projects (e.g. what a missing line would have been paid, from this org's own paid amounts)
  * nothing in Phase 1 is "verified" savings: that needs an outcome after an intervention (Phase 4)
  * no data, no number: a helper returns None instead of inventing a rate, and the finding says why there are no dollars
"""
from __future__ import annotations

import statistics
from typing import Dict, Iterable, List, Optional

from opsintel.types import Finding

DIFFICULTY = {"low": 1.0, "medium": 0.75, "high": 0.5}
RISK = {"low": 1.0, "medium": 0.8, "high": 0.6}
STATUS = {"verified": 1.0, "hypothesis": 0.5}
MIN_SAMPLES = 3            # fewer paid examples than this and a typical rate isn't claimed


def typical(values: Iterable[float], min_samples: int = MIN_SAMPLES) -> Optional[float]:
    """The median of the positive values, or None when there are too few to call it typical."""
    v = [float(x) for x in values if x is not None and float(x) > 0]
    if len(v) < min_samples:
        return None
    return round(statistics.median(v), 2)


def rank_score(f: Finding) -> float:
    """Expected value adjusted for confidence, how hard the fix is, its risk, and whether it's verified.
    Findings without dollars still rank by frequency (hours or compliance gaps matter), just below any with dollars."""
    base = f.impact.dollars if f.impact.dollars > 0 else min(0.99, f.frequency * 0.01 + f.impact.hours * 0.001)
    return round(base * f.confidence * DIFFICULTY[f.difficulty] * RISK[f.risk] * STATUS[f.status], 4)


def rank(findings: List[Finding]) -> List[Finding]:
    return sorted(findings, key=rank_score, reverse=True)


def totals(rows: List[dict]) -> Dict[str, float]:
    """Summary for the Overview, from stored finding rows (dicts with impact_dollars, impact_basis, status, state)."""
    live = [r for r in rows if r.get("state") in ("open", "accepted")]
    return {
        "estimated": round(sum(r["impact_dollars"] for r in live if r.get("impact_basis") == "estimated"), 2),
        "observed": round(sum(r["impact_dollars"] for r in live if r.get("impact_basis") == "observed"), 2),
        "verified_findings_dollars": round(sum(r["impact_dollars"] for r in live if r.get("status") == "verified"), 2),
        "hypothesis_dollars": round(sum(r["impact_dollars"] for r in live if r.get("status") == "hypothesis"), 2),
        "verified_savings": 0.0,          # Phase 4: outcomes after an authorized intervention. Never estimated.
    }
