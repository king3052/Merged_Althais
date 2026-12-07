"""Industry adapters, looked up by name. The core engines call get(name) and never import an adapter module themselves,
so adding an industry is: write opsintel/adapters/<name>.py with an Adapter subclass named ADAPTER, and list it here.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from opsintel.types import AgentTemplate, Record, Rule

MODULES: Dict[str, str] = {
    "healthcare": "opsintel.adapters.healthcare",
    "aerospace": "opsintel.adapters.aerospace",
}


@dataclass
class Stage:
    """One step of an industry's operational process. resolve(graph, anchor_id, anchor_attrs) returns when this case
    reached the step (an ISO date or datetime) or "" if it hasn't: it reads the records, so the Process Map is computed,
    never drawn by hand. after: the step this one follows (None for the first)."""
    key: str
    label: str
    after: Optional[str]
    resolve: Callable
    description: str = ""


class Adapter:
    """What an industry supplies. Subclasses fill in every attribute and normalize()."""
    name = ""
    label = ""
    entity_types: Dict[str, str] = {}        # etype -> plain description (also drives the Knowledge view's legend)
    relation_types: Dict[str, str] = {}      # rtype -> plain description
    tables: Dict[str, List[str]] = {}        # source table -> the columns it reads (anything else is dropped)
    synthetic_only = False                   # True while the adapter has only been run on made-up data
    process_anchor = ""                      # the entity type one "case" of the process follows (an encounter, a work order)
    finding_stage: Dict[str, str] = {}       # discovery rule -> the process stage where that problem shows up

    def process_stages(self) -> List[Stage]:
        return []

    def record_label(self, etype: str, ext_id: str, attrs: dict) -> Tuple[str, str]:
        """(title, subtitle) for one record's card. The default: its id, and its first two short fields."""
        bits = [str(v) for k, v in attrs.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool) and v != "" and len(str(v)) <= 40]
        return ext_id, " · ".join(bits[:2])

    def normalize(self, rows: List[dict]) -> Tuple[List[Record], List[Tuple[int, str]]]:
        """Source rows -> (records, [(row index, why it was rejected)]). Keep only the columns the rules need."""
        raise NotImplementedError

    def rules(self) -> List[Tuple[str, Rule]]:
        raise NotImplementedError

    def agent_templates(self) -> List[AgentTemplate]:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"name": self.name, "label": self.label, "entity_types": self.entity_types, "relation_types": self.relation_types,
                "tables": self.tables, "rules": [k for k, _ in self.rules()],
                "agents": [t.model_dump() for t in self.agent_templates()], "synthetic_only": self.synthetic_only}


_cache: Dict[str, Adapter] = {}


def get(name: str) -> Adapter:
    if name not in MODULES:
        raise KeyError(f"No adapter for industry {name!r}")
    if name not in _cache:
        ad = importlib.import_module(MODULES[name]).ADAPTER
        if not isinstance(ad, Adapter) or ad.name != name:
            raise TypeError(f"{MODULES[name]}.ADAPTER must be an Adapter named {name!r}")
        _cache[name] = ad
    return _cache[name]


def names() -> List[str]:
    return list(MODULES)


def all_templates() -> Dict[str, AgentTemplate]:
    out: Dict[str, AgentTemplate] = {}
    for n in names():
        for t in get(n).agent_templates():
            out[t.key] = t
    return out
