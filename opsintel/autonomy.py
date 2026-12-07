"""What an organization lets its agents do, and the one function that decides whether an action may run.

Modes (org level, set by an admin):
    observe      Althais discovers and investigates. It develops nothing and changes nothing.
    supervised   Althais develops, validates and deploys agents by itself. Internal low-risk actions (a rule in the
                 agent's own rule set, a report) run; anything that changes a connected system waits for a person.
    autonomous   Validated actions run by themselves inside the grants below. Anything outside them waits for a person.

Grants (per action type, set by an admin): allowed, max_per_day, max_dollars (per action). No grant = not preauthorized.

The boundaries the engine can't cross:
  * set_policy refuses the engine's own actors: an agent can never grant itself a permission or loosen a limit.
  * An action type's ceiling (from the industry adapter) caps the mode: "supervised" means a person approves every one.
  * An action that validation couldn't test offline always waits for a person.
  * paused = the emergency stop: nothing executes until an admin resumes.
"""
from __future__ import annotations

import json
from typing import Dict, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import agent_loop as al
from opsintel import models as m
from opsintel import registry

MODES = ("observe", "supervised", "autonomous")
SYSTEM_ACTORS = {"", "engine", "system", "webhook", "agent"}
DEFAULT_GRANT = {"allowed": False, "max_per_day": 0, "max_dollars": 0.0}


def get(db: Session, org: str) -> m.OpsPolicy:
    p = db.scalar(select(m.OpsPolicy).where(m.OpsPolicy.org_key == org))
    if p is None:                                  # the default is the most restrictive: observe, nothing granted
        p = m.OpsPolicy(org_key=org, mode="observe", paused=0, grants=m.seal({}), updated_by="default")
        db.add(p)
        db.flush()
    return p


def grants(p: m.OpsPolicy) -> Dict[str, dict]:
    return m.unseal(p.grants, {}) if p.grants else {}


def view(db: Session, org: str) -> dict:
    p = get(db, org)
    g = grants(p)
    acts = []
    for key, a in registry.all_actions().items():
        acts.append({"key": key, "label": a.label, "description": a.description, "permission": a.permission, "external": a.external,
                     "risk": a.risk, "reversible": a.reversible, "ceiling": a.ceiling, "industry": next((n for n in registry.names() if a in registry.get(n).actions()), ""),
                     "grant": {**DEFAULT_GRANT, **g.get(key, {})}})
    return {"mode": p.mode, "paused": bool(p.paused), "version": p.version, "updated_by": p.updated_by,
            "updated_at": (p.updated_at.isoformat() + "Z") if p.updated_at else None, "actions": acts, "modes": list(MODES)}


def set_policy(db: Session, org: str, actor: str, *, mode: Optional[str] = None, paused: Optional[bool] = None,
               grants_in: Optional[Dict[str, dict]] = None) -> m.OpsPolicy:
    """The only writer. actor must be a signed-in person (the API passes the admin's email)."""
    if (actor or "").strip().lower() in SYSTEM_ACTORS:
        raise PermissionError("Only a person can change what agents are allowed to do.")
    p = get(db, org)
    changes = []
    if mode is not None:
        if mode not in MODES:
            raise ValueError("mode must be observe, supervised or autonomous")
        if mode != p.mode:
            changes.append(f"mode {p.mode}->{mode}")
            p.mode = mode
    if paused is not None and bool(paused) != bool(p.paused):
        p.paused = int(bool(paused))
        changes.append("paused" if paused else "resumed")
    if grants_in is not None:
        known = registry.all_actions()
        cur = grants(p)
        for key, g in grants_in.items():
            if key not in known or not isinstance(g, dict):
                raise ValueError(f"Unknown action {key!r}")
            new = {"allowed": bool(g.get("allowed", False)), "max_per_day": max(0, min(10000, int(g.get("max_per_day", 0) or 0))),
                   "max_dollars": max(0.0, min(1e7, float(g.get("max_dollars", 0) or 0)))}
            if cur.get(key) != new:
                cur[key] = new
                changes.append(f"{key}:{'on' if new['allowed'] else 'off'}/{new['max_per_day']}/day/${new['max_dollars']:.0f}")
        p.grants = m.seal(cur)
    if changes:
        p.version += 1
        p.updated_by = actor
        al.audit(db, org, actor, "ops_policy", detail=("v%d: " % p.version + "; ".join(changes))[:255])
    return p


def done_today(db: Session, org: str, action_key: str) -> int:
    start = m.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.count()).select_from(m.OpsAction).where(
        m.OpsAction.org_key == org, m.OpsAction.action_key == action_key, m.OpsAction.status == "done",
        m.OpsAction.executed_at >= start)) or 0


def decide(db: Session, org: str, action: "registry.ActionType", dollars: float, *, tested: bool) -> Tuple[str, str]:
    """("execute" | "approval" | "block", why). Called when an action is planned and again just before it runs."""
    p = get(db, org)
    if p.mode == "observe":
        return "block", "Observe mode: Althais doesn't change anything."
    if action.ceiling == "supervised":
        return "approval", f"{action.label}: the industry rules say a person approves every one."
    if action.external and not tested:
        return "approval", "Validation couldn't test this change offline, so a person approves it."
    if p.mode == "supervised" and (action.external or action.risk != "low"):
        return "approval", "Supervised mode: changes to connected systems wait for approval."
    if p.mode == "supervised":
        return "execute", "Supervised mode allows internal low-risk actions."
    g = {**DEFAULT_GRANT, **grants(p).get(action.key, {})}
    if not g["allowed"]:
        return "approval", f"Not preauthorized: {action.permission} isn't granted."
    if done_today(db, org, action.key) >= g["max_per_day"]:
        return "approval", f"Over today's limit of {g['max_per_day']} for this action."
    if dollars > g["max_dollars"]:
        return "approval", f"${dollars:,.0f} is over the ${g['max_dollars']:,.0f} per-action limit."
    return "execute", f"Autonomous mode, inside the grant for {action.permission}."


def snapshot(p: m.OpsPolicy) -> str:
    return json.dumps({"mode": p.mode, "paused": bool(p.paused), "version": p.version})
