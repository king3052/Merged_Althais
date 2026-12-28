"""The agent registry: which agent handles which problem type, what it needs, how well it scored, and how far it may go.

    status  shadow             proposes only: its would-be work is recorded, nothing reaches the review queue
            approval_required  works through agent_loop: every proposal waits for a person, then one idempotent send
            disabled           never dispatched (a finding for it becomes an engineering case)

An agent graduates from shadow to approval_required only when its eval score is at least min_eval (graduate()).
Registry rows are per clinic (seeded from CATALOGUE), so one clinic can disable an agent without touching another.

Execution hierarchy (addendum, Change 1): every step lists the paths it can take, in order of preference:
    1 clearinghouse   X12 (test-mode clinics today: the sandbox or Claim.MD's test account)
    2 ehr_api         the EHR's own API (athena, Oracle Health, Open Dental...)
    3 screen          screen automation, only when 1 and 2 can't do the step (recorder.py; never on Epic without
                      written permission)
    4 clinic          Althais prepares it, the clinic sends it from its own system and confirms (agent_rollout.py)
paths_for(org) says which are available for this clinic right now and why; choose() picks the first available, and the
path every step used is written to the audit log.
"""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al
from clinic_program.models import AgentRegistryEntry

PATHS = ("clearinghouse", "ehr_api", "screen", "clinic")

# step -> the paths that can do it, in order. "kind" is what the step does in the EHR or with the payer.
STEP_PATHS = {
    "read_remits": ("clearinghouse", "ehr_api"),
    "read_claims": ("clearinghouse", "ehr_api", "screen"),
    "check_status": ("clearinghouse", "ehr_api", "screen"),
    "build_correction": (),                                    # internal: no outside system
    "submit_correction": ("clearinghouse", "ehr_api", "screen", "clinic"),
    "draft_letter": (),
    "reconcile": ("clearinghouse",),
    "install_check": (),
    "fill_form": ("ehr_api", "screen"),
    "read_schedule": ("ehr_api", "screen"),
    "check_coverage": ("clearinghouse", "screen"),              # an eligibility check (X12 270/271), or the payer's portal
    "write_note": ("ehr_api", "screen"),
}

CATALOGUE: List[dict] = [
    {"agent_id": "insurance_check", "name": "Insurance check before visits", "runs_on": "the extension, in the EHR (openemr.py); test systems only",
     "problem_types": ["automation_candidate"], "case_kinds": [], "ehr_jobs": True,
     "tools": ["read the chart's insurance", "payer portal lookup", "appointment note (read back)"],
     "steps": ["read_schedule", "check_coverage", "write_note"],
     "eval_set": "tests/test_insurance_agent_e2e.py: 8 made-up appointments", "min_eval": 0.0, "default": "approval_required"},
    {"agent_id": "denials", "name": "Denials (corrected claims and resends)", "runs_on": "agent_loop fix_claim",
     "problem_types": ["fixable_denials", "denial_pattern", "missed_charges", "no_response"],
     "case_kinds": ["corrected", "resend"],
     "tools": ["read remittance", "get claim", "check rules (precheck, NCCI)", "propose fix", "submit (after approval)", "reconcile"],
     "steps": ["read_remits", "read_claims", "build_correction", "submit_correction", "reconcile"],
     "eval_set": "agent_eval.py: 50 synthetic claims", "min_eval": 0.95, "default": "approval_required"},
    {"agent_id": "appeals", "name": "Appeal and reconsideration letters", "runs_on": "agent_loop fix_claim (letter kinds)",
     "problem_types": ["denial_pattern", "underpayment"],
     "case_kinds": ["appeal", "reconsideration"],
     "tools": ["read remittance", "chart evidence (exact quotes)", "payer policy retrieval", "draft letter (model, BAA)"],
     "steps": ["read_remits", "draft_letter"],
     "eval_set": "agent_eval.py --appeals: 10 synthetic denials", "min_eval": 0.9, "default": "approval_required", "needs_model": True},
    {"agent_id": "pre_send", "name": "Pre-send claim check", "runs_on": "opsintel claim_precheck + precheck.py",
     "problem_types": ["coding_risk", "payer_shift", "denial_pattern"], "case_kinds": [],
     "tools": ["learned payer rules", "pre-send check in the extension"], "steps": ["install_check"],
     "eval_set": "", "min_eval": 0.95, "default": "shadow"},
    {"agent_id": "coding_feedback", "name": "Provider coding feedback", "runs_on": "opsintel provider_coding_feedback",
     "problem_types": ["provider_denial_rate"], "case_kinds": [], "tools": ["denied claims by provider", "coding notes"], "steps": [],
     "eval_set": "", "min_eval": 0.95, "default": "shadow"},
    {"agent_id": "autofill", "name": "Autofill (capture once, fill the second system)", "runs_on": "the extension; a person runs each fill",
     "problem_types": ["double_entry", "copy_paste"], "case_kinds": [], "tools": ["capture", "fill (no submit)"], "steps": ["fill_form"],
     "eval_set": "tests/test_autofill*.py", "min_eval": 0.95, "default": "shadow"},
]
BY_ID = {a["agent_id"]: a for a in CATALOGUE}


def eval_score(agent_id: str) -> float:
    """The agent's score on its eval set, run now (deterministic; the denials eval takes about a second)."""
    if agent_id == "denials":
        import agent_eval
        s = agent_eval.score()
        return round(s["casesCorrect"] / s["cases"], 3) if s["cases"] else 0.0
    if agent_id == "appeals":
        # The letter rubric needs the BAA model (it judges written arguments); with the model off the score is 0 and the
        # agent stays in shadow. Runs on the eval's synthetic denials only.
        import agent_eval
        import agent_model
        import ai_client
        if not (agent_model.enabled() or ai_client.PROVIDER == "vertex"):
            return 0.0
        try:
            s = agent_eval.score_appeals(synthetic=True)
        except Exception:                        # noqa: BLE001
            return 0.0
        return round(s["passed"] / s["total"], 3) if s.get("total") else 0.0
    return 0.0                                   # no runnable eval wired here yet: stays in shadow until one exists


def seed(db: Session, org: str, who: str = "system") -> List[AgentRegistryEntry]:
    """Create this clinic's registry rows from the catalogue (once); existing rows keep their status."""
    have = {r.agent_id: r for r in db.scalars(select(AgentRegistryEntry).where(AgentRegistryEntry.org_key == org))}
    for a in CATALOGUE:
        if a["agent_id"] in have:
            continue
        score = eval_score(a["agent_id"])
        status = a["default"] if (a["default"] != "approval_required" or score >= a["min_eval"]) else "shadow"
        row = AgentRegistryEntry(org_key=org, agent_id=a["agent_id"], name=a["name"], problem_types=json.dumps(a["problem_types"]),
                                 tools=json.dumps(a["tools"]), steps=json.dumps([{"step": s, "paths": list(STEP_PATHS.get(s, ()))} for s in a["steps"]]),
                                 eval_score=score, eval_set=a["eval_set"], min_eval=a["min_eval"], status=status, runs_on=a["runs_on"],
                                 updated_by=who[:255])
        db.add(row)
        have[a["agent_id"]] = row
    db.flush()
    return list(have.values())


def entries(db: Session, org: str) -> List[AgentRegistryEntry]:
    seed(db, org)
    return list(db.scalars(select(AgentRegistryEntry).where(AgentRegistryEntry.org_key == org).order_by(AgentRegistryEntry.id)))


def set_status(db: Session, org: str, agent_id: str, status: str, who: str) -> AgentRegistryEntry:
    """An admin moves an agent. shadow -> approval_required needs the eval score; anything -> disabled is always allowed."""
    if status not in ("shadow", "approval_required", "disabled"):
        raise ValueError("Status is shadow, approval_required or disabled.")
    row = next((r for r in entries(db, org) if r.agent_id == agent_id), None)
    if row is None:
        raise ValueError("No such agent.")
    if status == "approval_required" and not BY_ID.get(agent_id, {}).get("ehr_jobs"):   # EHR jobs: a person approves every run
        a = BY_ID.get(agent_id, {})
        if not a.get("case_kinds"):
            raise ValueError("This agent doesn't run through the review queue yet, so it stays in shadow.")
        row.eval_score = eval_score(agent_id)
        if row.eval_score < row.min_eval:
            raise ValueError(f"Its eval score is {row.eval_score:.0%}; it needs {row.min_eval:.0%} to leave shadow mode.")
    row.status, row.updated_by = status, who[:255]
    al.audit(db, org, who, "program_registry_status", detail=f"{agent_id}: {status}")
    db.flush()
    return row


INSURANCE_SCREENS = ("eligibility", "coverage")


def is_insurance_check(counts: dict) -> bool:
    """A routine task that looks up coverage in a payer's system and comes back to the EHR."""
    path = " ".join(counts.get("path") or [])
    return any(w in path for w in INSURANCE_SCREENS) and len({s.split(":", 1)[0] for s in counts.get("path") or []}) >= 2


def match(db: Session, org: str, finding_type: str, counts: Optional[dict] = None) -> Optional[AgentRegistryEntry]:
    """The agent for a finding type: the first enabled one that lists it, preferring approval_required over shadow.
    A routine task (automation_candidate) has an agent only when one exists for that very task."""
    if finding_type == "automation_candidate" and not is_insurance_check(counts or {}):
        return None
    cands = [r for r in entries(db, org) if r.status != "disabled" and finding_type in json.loads(r.problem_types or "[]")]
    cands.sort(key=lambda r: (0 if r.status == "approval_required" else 1, [a["agent_id"] for a in CATALOGUE].index(r.agent_id)
                              if r.agent_id in BY_ID else 99))
    return cands[0] if cands else None


# ── execution hierarchy ─────────────────────────────────────────────────────────────────────────────────────────

def _clearinghouse(org: str) -> dict:
    if al.is_sandbox(org):
        return {"available": True, "why": "Test mode: the sandbox clearinghouse (no payer receives anything)."}
    return {"available": False, "why": "Althais has no live clearinghouse connection for this clinic yet."}


def _ehr_api(db: Session, org: str, write: bool) -> dict:
    """An EHR API this clinic has connected. Every connection Althais has is read-only, so writes are never available."""
    from opsintel import models as m
    kinds = {r.kind for r in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org))}
    ehr = sorted(k for k in kinds if k in ("athenahealth", "oraclehealth"))
    if not ehr:
        return {"available": False, "why": "No EHR API connected for this clinic."}
    if write:
        return {"available": False, "why": f"{', '.join(ehr)} connected read-only; writing needs a separate, approved scope."}
    return {"available": True, "why": f"{', '.join(ehr)} (read-only)."}


def _screen(db: Session, org: str) -> dict:
    try:
        from clinic_program import recorder
        return recorder.availability(db, org)
    except ImportError:
        return {"available": False, "why": "Screen automation isn't set up."}


WRITES = {"submit_correction", "fill_form"}


def paths_for(db: Session, org: str, step: str) -> List[dict]:
    out = []
    for path in STEP_PATHS.get(step, ()):
        if path == "clearinghouse":
            st = _clearinghouse(org)
        elif path == "ehr_api":
            st = _ehr_api(db, org, step in WRITES)
        elif path == "clinic":
            st = {"available": True, "why": "Althais prepares it; the clinic sends it from its own system and confirms."}
        else:
            st = _screen(db, org)
        out.append({"path": path, **st})
    return out


def choose(db: Session, org: str, step: str) -> dict:
    """The path a step takes: the first available in order, or none (the step can't run here yet)."""
    options = paths_for(db, org, step)
    if not STEP_PATHS.get(step):
        return {"step": step, "path": "internal", "why": "Done inside Althais; no outside system."}
    first = next((o for o in options if o["available"]), None)
    return {"step": step, "path": first["path"] if first else "none", "why": first["why"] if first else "No path is available for this step yet.",
            "options": options}


def view(db: Session, org: str, r: AgentRegistryEntry) -> dict:
    ehr = BY_ID.get(r.agent_id, {}).get("ehr_jobs")            # runs in the EHR's own screens, on test systems only (openemr.py)
    steps = [dict(s, chosen={"step": s["step"], "path": "screen (test EHR)", "why": "Approved jobs run in the browser where the test EHR is signed in."}
                  if ehr else choose(db, org, s["step"])) for s in json.loads(r.steps or "[]")]
    return {"agent_id": r.agent_id, "name": r.name, "status": r.status, "problem_types": json.loads(r.problem_types or "[]"),
            "tools": json.loads(r.tools or "[]"), "eval_score": r.eval_score, "eval_set": r.eval_set, "min_eval": r.min_eval,
            "runs_on": r.runs_on, "steps": steps,
            "api_available": {s["step"]: any(o["available"] for o in s["chosen"].get("options", []) if o["path"] in ("clearinghouse", "ehr_api"))
                              for s in steps}}
