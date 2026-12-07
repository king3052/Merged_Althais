"""Understanding engine (Phase 1): one org's operational graph, read into memory for the discovery rules.

Entities are nodes, relations are edges (each with how it was established and its evidence), events are timestamped
facts on entities. Rules get a GraphView and never touch the database or another org: the view is built from rows
filtered on org_key (and, on Postgres, row-level security).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsintel import models as m

Key = Tuple[str, str]      # (etype, ext_id)


class GraphView:
    def __init__(self, org: str, industry: str = ""):
        self.org = org
        self.industry = industry
        self.nodes: Dict[Key, dict] = {}
        self.provenance: Dict[Key, dict] = {}
        self.out: Dict[Key, List[Tuple[str, Key, dict]]] = defaultdict(list)
        self.inn: Dict[Key, List[Tuple[str, Key, dict]]] = defaultdict(list)
        self.events_by: Dict[str, List[dict]] = defaultdict(list)
        self.events_of: Dict[Key, List[dict]] = defaultdict(list)

    # building (also used by tests with in-memory records)
    def add_entity(self, etype: str, ext_id: str, attrs: dict, prov: Optional[dict] = None) -> None:
        self.nodes[(etype, ext_id)] = attrs
        self.provenance[(etype, ext_id)] = prov or {}

    def add_relation(self, rtype: str, src: Key, dst: Key, meta: Optional[dict] = None) -> None:
        meta = meta or {}
        self.out[src].append((rtype, dst, meta))
        self.inn[dst].append((rtype, src, meta))

    def add_event(self, etype: str, entity: Key, at: str, attrs: dict) -> None:
        ev = {"etype": etype, "entity": entity, "at": at, **attrs}
        self.events_by[etype].append(ev)
        self.events_of[entity].append(ev)

    # reading
    def entities(self, etype: str) -> Iterable[Tuple[str, dict]]:
        return ((k[1], v) for k, v in self.nodes.items() if k[0] == etype)

    def get(self, etype: str, ext_id: str) -> Optional[dict]:
        return self.nodes.get((etype, ext_id))

    def related(self, etype: str, ext_id: str, rtype: str, direction: str = "out") -> List[Tuple[str, dict]]:
        edges = (self.out if direction == "out" else self.inn).get((etype, ext_id), [])
        return [(k[1], self.nodes.get(k, {})) for r, k, _ in edges if r == rtype]

    def events(self, etype: str) -> List[dict]:
        return self.events_by.get(etype, [])

    def counts(self) -> dict:
        ent: Dict[str, int] = defaultdict(int)
        for (t, _) in self.nodes:
            ent[t] += 1
        rel: Dict[Tuple[str, str, str], int] = defaultdict(int)
        for src, edges in self.out.items():
            for r, dst, _ in edges:
                rel[(src[0], r, dst[0])] += 1
        return {"entities": dict(ent), "relations": [{"src": s, "rtype": r, "dst": d, "count": n} for (s, r, d), n in sorted(rel.items())],
                "events": {k: len(v) for k, v in self.events_by.items()}}


def load(db: Session, org: str, industry: str) -> GraphView:
    """The org's graph for one industry. Entities are filtered by industry; edges and events follow their entities."""
    g = GraphView(org, industry)
    for e in db.scalars(select(m.OpsEntity).where(m.OpsEntity.org_key == org, m.OpsEntity.industry == industry)):
        g.add_entity(e.etype, e.ext_id, m.unseal(e.attrs), {"connector_id": e.connector_id, "run_id": e.source_run_id,
                                                              "hash": e.record_hash, "synthetic": bool(e.synthetic)})
    types = {k[0] for k in g.nodes}
    for r in db.scalars(select(m.OpsRelation).where(m.OpsRelation.org_key == org)):
        if r.src_type in types or r.dst_type in types:
            g.add_relation(r.rtype, (r.src_type, r.src_ext_id), (r.dst_type, r.dst_ext_id),
                           {"method": r.method, "confidence": r.confidence, "evidence": r.evidence})
    for ev in db.scalars(select(m.OpsEvent).where(m.OpsEvent.org_key == org)):
        if ev.entity_type in types:
            g.add_event(ev.etype, (ev.entity_type, ev.entity_ext_id), ev.at, m.unseal(ev.attrs))
    return g


def from_records(org: str, industry: str, records) -> GraphView:
    """A view built from normalized records in memory, never stored: validation applies a planned change to a copy of the
    source rows and re-runs the rules on this, so a fix is tested before it touches anything."""
    g = GraphView(org, industry)
    for r in records:
        if r.kind == "entity":
            if r.attrs or (r.etype, r.ext_id) not in g.nodes:
                g.add_entity(r.etype, r.ext_id, dict(r.attrs), {"simulated": True})
    for r in records:
        if r.kind == "relation":
            g.add_relation(r.etype, (r.src_type, r.src_ext_id), (r.dst_type, r.dst_ext_id), {"method": r.method, "evidence": r.evidence})
        elif r.kind == "event":
            g.add_event(r.etype, (r.entity_type, r.entity_ext_id), r.at, dict(r.attrs))
    return g
