"""Peer benchmarks across clinics: the interface only (spec: design it, don't build sharing yet).

A provider answers one question: for this finding's metric, what do comparable clinics look like? It may only answer
from de-identified aggregates over at least MIN_GROUP clinics, and it never returns anything about one clinic. The
only implementation here returns nothing, so no finding is ever compared with other clinics today.

When it's built: aggregates are computed by a separate job from opted-in clinics (contract + BAA terms permitting),
stored without clinic identifiers, and each metric carries its group size; compare() refuses anything below MIN_GROUP.
"""
from __future__ import annotations

from typing import Optional, Protocol

MIN_GROUP = 11
METRICS = {"denial_pattern": "rate", "provider_denial_rate": "rate", "underpayment": "median", "slow_task": "benchmark_min",
           "rework_loop": "rate"}


class Provider(Protocol):
    def aggregate(self, finding_type: str, key: dict) -> Optional[dict]:
        """{"value": float, "group_size": int, "p25": float, "p75": float} for comparable clinics, or None."""


class NoPeers:
    """Today's provider: no cross-clinic data exists, so there is nothing to compare."""

    def aggregate(self, finding_type: str, key: dict) -> Optional[dict]:
        return None


def compare(provider: Optional[Provider], finding: dict) -> Optional[dict]:
    """A peer comparison for a finding, or None. Refuses any aggregate over fewer than MIN_GROUP clinics."""
    metric = METRICS.get(finding.get("finding_type", ""))
    if provider is None or metric is None:
        return None
    counts = (finding.get("evidence") or {}).get("counts") or {}
    agg = provider.aggregate(finding["finding_type"], {k: counts.get(k) for k in ("carc", "carc_kind") if k in counts})
    if not agg or int(agg.get("group_size") or 0) < MIN_GROUP:
        return None
    return {"metric": metric, "clinic": counts.get(metric), "peers": agg.get("value"), "p25": agg.get("p25"), "p75": agg.get("p75"),
            "group_size": int(agg["group_size"])}
