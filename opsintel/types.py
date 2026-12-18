"""Typed shapes shared by every engine and adapter. Nothing here touches the database."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Literal

from pydantic import BaseModel, Field, field_validator

if TYPE_CHECKING:
    from opsintel.graph import GraphView

ConnectorKind = Literal["csv", "rest", "webhook", "database", "extension", "althais", "athenahealth", "oraclehealth"]
Access = Literal["read"]          # Phase 1: there is no other value. Write access needs the Agent engine's approval flow.
FindingStatus = Literal["verified", "hypothesis"]
RelationMethod = Literal["key_match", "timestamp", "rule", "llm"]


class Record(BaseModel):
    """One normalized fact from a source. kind says which graph table it lands in.

    entity:   etype + ext_id identify it (unique per org); attrs are its fields
    event:    something that happened to an entity (entity_type + entity_ext_id) at a time
    relation: an edge from (src_type, src_ext_id) to (dst_type, dst_ext_id), with how it was established
    """
    kind: Literal["entity", "event", "relation"]
    etype: str = Field(min_length=1, max_length=48)
    ext_id: str = ""
    attrs: Dict[str, Any] = {}
    at: str = ""                      # events: ISO date or datetime
    entity_type: str = ""             # events
    entity_ext_id: str = ""
    src_type: str = ""                # relations
    src_ext_id: str = ""
    dst_type: str = ""
    dst_ext_id: str = ""
    method: RelationMethod = "key_match"
    confidence: float = 1.0
    evidence: str = ""                # relations: why the edge exists, e.g. "claim.encounter_id = encounter.id"

    @field_validator("confidence")
    @classmethod
    def _unit(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        return v


class ImpactEstimate(BaseModel):
    """Dollars (and hours) a finding is worth, always with the arithmetic shown. basis says how sure the inputs are."""
    dollars: float = 0.0
    hours: float = 0.0
    period: str = "in the records analyzed"
    basis: Literal["observed", "estimated"] = "estimated"   # observed: summed from the records; estimated: uses an assumption
    method: str = ""                                         # the formula, in words
    inputs: Dict[str, Any] = {}                              # every number the formula used
    assumptions: List[str] = []                              # every assumption, with where it comes from


class Finding(BaseModel):
    rule: str
    title: str
    status: FindingStatus
    cause: str                                   # the likely cause, phrased as such
    frequency: int = Field(ge=1)                 # how many records show it
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: List[str]                          # "etype:ext_id" of the records that show it (never empty)
    impact: ImpactEstimate
    intervention: str
    agent_template: str = ""                     # AgentTemplate.key the adapter recommends
    difficulty: Literal["low", "medium", "high"] = "medium"
    risk: Literal["low", "medium", "high"] = "low"
    details: List[Dict[str, Any]] = []           # per-record specifics shown with the evidence

    @field_validator("evidence")
    @classmethod
    def _has_evidence(cls, v: List[str]) -> List[str]:
        if not v:
            raise ValueError("a finding needs at least one evidence record")
        return v


class AgentTemplate(BaseModel):
    """A reusable specialized agent. Phase 1 only recommends them; Phase 2 configures, tests and (with approval) runs them."""
    key: str
    name: str
    industry: str
    purpose: str
    instructions: List[str]
    tools: List[str]
    permissions: List[str]                       # e.g. "read:claims"; anything "write:" needs explicit authorization
    triggers: List[str]
    validation: List[str]
    success_metrics: List[str]
    existing_module: str = ""                    # where it already runs in this codebase, if it does
    acts_at: List[str] = []                      # process stage keys (Adapter.process_stages) where the agent would act
    requires_approval: bool = True

    @field_validator("requires_approval")
    @classmethod
    def _always(cls, v: bool) -> bool:
        if not v:
            raise ValueError("every agent requires human approval")
        return v


Rule = Callable[["GraphView"], List[Finding]]
