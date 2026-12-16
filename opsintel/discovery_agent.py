"""The Discovery Agent: Althais's first AI teammate in an organization, and the memory the rest of the team shares.

It runs as a background job (jobs kind "discovery_agent"): every hour from engine.tick, after each discovery run (new
data), when someone answers one of its questions or decides on a finding, and when onboarding activates it. Each cycle:

    1. refresh shared memory (ops_knowledge) from what the records, the onboarding answers and people's decisions say;
       every statement is versioned, keeps its sources, and says whether it is verified or inferred
    2. investigate every live finding: deterministic checks over the finding's own evidence (where it concentrates,
       whether it is growing), the case's progress, and what is still unknown
    3. ask people what the records can't answer (ops_questions): the adapter's questions for the rule, confirmation of
       statistical hypotheses, and workflow demonstrations where a process has no data
    4. remember decisions: a dismissed recommendation is not raised again; accepted ones are tracked
    5. after deployment, monitor outcomes: is the problem still in the records, what was fixed, what it was worth
    6. record validated solutions as reusable skills (ops_skills), which hold no customer data

Nothing here calls a language model and nothing invents a number: every count, share and dollar comes from stored rows,
and where something can't be measured the views say so. Questions, answers and knowledge are scoped to the organization
(org_key + row-level security); knowledge carries a department scope so AI employees read only what their role covers.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import agent_loop as al
from opsintel import autonomy, discovery, engine, jobs, registry
from opsintel import models as m

AGENT = "discovery_agent"
LIVE = ("open", "accepted")
ONBOARDING_STEPS = ["Organization", "Connect systems", "Permissions", "Discovery Agent", "Assessment", "Deploy"]
ACCESS_LEVELS = {"read_only": "Read-only discovery: Althais reads authorized data and changes nothing",
                 "propose": "Propose: Althais prepares changes inside Althais; people apply them",
                 "act_with_approval": "Act with approval: approved changes may be sent to connected systems"}
ACCESS_TO_MODE = {"read_only": "observe", "propose": "supervised", "act_with_approval": "supervised"}


def _iso(t) -> Optional[str]:
    return (t.isoformat() + "Z") if t else None


def _j(s: str, default):
    try:
        v = json.loads(s or "")
        return v if isinstance(v, type(default)) else default
    except ValueError:
        return default


# ── AI employee roles ─────────────────────────────────────────────────────────────────────────────────────────
# A role is a persistent worker built from agent templates (the skills it can be developed with). A role whose
# templates don't exist in this codebase is listed as not available, with why: it is never shown as operational.

@dataclass
class Role:
    key: str
    name: str
    department: str
    templates: Tuple[str, ...]
    objectives: List[str]
    escalate_to: str
    why_unavailable: str = ""
    industry: str = "healthcare"

    def available(self) -> bool:
        have = registry.all_templates()
        return bool(self.templates) and all(t in have for t in self.templates) and not self.why_unavailable


ROLES: Dict[str, List[Role]] = {
    "healthcare": [
        Role("insurance_verification", "Insurance Verification Employee", "Front desk", ("insurance_verification",),
             ["Every scheduled visit has coverage verified before the patient arrives", "Coverage denials fall for each payer"], "Front desk lead"),
        Role("claims", "Claims Employee", "Billing", ("claim_precheck", "claim_follow_up"),
             ["Claims are checked before they are sent", "No claim goes unanswered past 30 days"], "Billing lead"),
        Role("medical_coding", "Medical Coding Employee", "Coding", ("documented_services_check", "provider_coding_feedback"),
             ["Every documented service is billed, and nothing undocumented is", "Coding follows the documentation and CPT rules"], "Coding lead"),
        Role("denial_management", "Denial Management Employee", "Revenue cycle", ("corrected_claim_agent",),
             ["Recoverable denials are corrected or appealed before the payer's deadline"], "Billing lead"),
        Role("revenue_cycle", "Revenue Cycle Employee", "Revenue cycle", (), ["Coordinate the revenue cycle end to end"], "Practice manager",
             why_unavailable="Coordination across the other roles isn't built yet; each role works on its own today."),
        Role("prior_authorization", "Prior Authorization Employee", "Front desk", (), ["Request and track prior authorizations"], "Front desk lead",
             why_unavailable="No payer prior-authorization connection or rules exist in Althais yet."),
        Role("scheduling", "Scheduling Employee", "Front desk", (), ["Keep the schedule full and balanced"], "Practice manager",
             why_unavailable="No scheduling system connector exists yet."),
    ],
}


def roles(industry: str) -> List[Role]:
    """The roles for an industry; an industry without a curated list gets one role per agent template."""
    if industry in ROLES:
        return ROLES[industry]
    if industry not in registry.names():
        return []
    ad = registry.get(industry)
    return [Role(t.key, t.name, getattr(ad, "departments", {}).get((t.acts_at or [""])[0], ""), (t.key,), list(t.success_metrics),
                 "Operations lead", industry=industry) for t in ad.agent_templates()]


def all_roles(db: Session, org: str, ws: str = "") -> List[Role]:
    out = []
    for ind in sorted(set(discovery.industries(db, org)) | {profile_industry(db, org)} - {""}):
        if not ws or ind == ws:
            out.extend(roles(ind))
    return out


def role_of_template(db: Session, org: str, template: str) -> Optional[Role]:
    return next((r for r in all_roles(db, org) if template in r.templates), None)


# ── onboarding profile ────────────────────────────────────────────────────────────────────────────────────────

def profile(db: Session, org: str) -> Optional[m.OpsOrgProfile]:
    return db.scalar(select(m.OpsOrgProfile).where(m.OpsOrgProfile.org_key == org))


def profile_industry(db: Session, org: str) -> str:
    p = profile(db, org)
    return p.industry if p and p.industry in registry.names() else ""


def active(db: Session, org: str) -> bool:
    """An organization onboarded before onboarding existed (connectors, no profile) keeps its agent running."""
    p = profile(db, org)
    if p is None:
        return bool(db.scalar(select(m.OpsConnector.id).where(m.OpsConnector.org_key == org).limit(1)))
    return bool(p.agent_active)


def profile_view(p: Optional[m.OpsOrgProfile]) -> dict:
    if p is None:
        return {"exists": False, "step": 1, "completed": False, "agent_active": False}
    return {"exists": True, "name": p.name, "industry": p.industry, "size": p.size, "departments": _j(p.departments, []),
            "objectives": _j(p.objectives, []), "systems": _j(p.systems, []), "access": _j(p.access, {}), "step": p.step,
            "completed": bool(p.completed_at), "agent_active": bool(p.agent_active), "activated_at": _iso(p.activated_at),
            "completed_at": _iso(p.completed_at), "updated_by": p.updated_by}


def _clean_list(v, n: int = 30, size: int = 120) -> List[str]:
    if isinstance(v, str):
        v = [x for x in re.split(r"[\n,]", v)]
    return [str(x).strip()[:size] for x in (v or []) if str(x).strip()][:n]


def save_profile(db: Session, org: str, who: str, data: dict) -> m.OpsOrgProfile:
    """Steps 1 and 3 write here; step 2 is the Integrations page; step 4 is activate(); step 6 is complete()."""
    p = profile(db, org)
    if p is None:
        p = m.OpsOrgProfile(org_key=org)
        db.add(p)
    if "name" in data:
        p.name = str(data.get("name") or "")[:255]
    if "industry" in data:
        ind = str(data.get("industry") or "")
        if ind and ind not in registry.names():
            raise ValueError(f"Althais has no {ind!r} adapter yet. Supported: {', '.join(registry.names())}.")
        p.industry = ind
    if "size" in data:
        p.size = str(data.get("size") or "")[:32]
    for k in ("departments", "objectives"):
        if k in data:
            setattr(p, k, json.dumps(_clean_list(data.get(k))))
    if "systems" in data:
        p.systems = json.dumps([{"name": str(s.get("name", ""))[:120], "category": str(s.get("category", ""))[:48]}
                                for s in (data.get("systems") or []) if isinstance(s, dict) and s.get("name")][:30])
    if "access" in data:
        a = data.get("access") or {}
        level = a.get("actions") if a.get("actions") in ACCESS_LEVELS else "read_only"
        p.access = json.dumps({"departments": _clean_list(a.get("departments")), "systems": _clean_list(a.get("systems")),
                               "records": _clean_list(a.get("records")), "actions": level})
        autonomy.set_policy(db, org, who, mode=ACCESS_TO_MODE[level])   # what the engine obeys: read-only discovery is observe mode
    if "step" in data:
        p.step = max(p.step or 1, min(6, int(data.get("step") or 1)))
    p.updated_by = who[:255]
    db.flush()
    al.audit(db, org, who, "ops_onboarding", detail=f"step {p.step}: " + ",".join(sorted(k for k in data))[:200])
    return p


def activate(db: Session, org: str, who: str) -> m.OpsOrgProfile:
    p = profile(db, org) or save_profile(db, org, who, {})
    if not p.agent_active:
        p.agent_active, p.activated_at = 1, m.now()
        al.audit(db, org, who, "ops_agent_activated", detail="Discovery Agent activated")
    p.step = max(p.step, 5)
    db.flush()
    run(db, org, "activated")
    return p


def complete(db: Session, org: str, who: str) -> m.OpsOrgProfile:
    p = profile(db, org) or save_profile(db, org, who, {})
    p.completed_at, p.step = p.completed_at or m.now(), 6
    al.audit(db, org, who, "ops_onboarding_done", detail="onboarding completed")
    db.flush()
    return p


def set_agent(db: Session, org: str, who: str, on: bool) -> None:
    p = profile(db, org) or save_profile(db, org, who, {})
    p.agent_active = int(on)
    al.audit(db, org, who, "ops_agent_" + ("resumed" if on else "paused"), detail="Discovery Agent " + ("resumed" if on else "paused"))


# ── shared organizational memory ──────────────────────────────────────────────────────────────────────────────

def remember(db: Session, org: str, key: str, subject_type: str, subject: str, text: str, *, basis: str = "verified",
             scope: str = "", sources: Optional[List[dict]] = None, by: str = AGENT, industry: str = "") -> Tuple[m.OpsKnowledge, bool]:
    """Write a statement. Unchanged: nothing written. Changed: a new version; the old one is kept, not current."""
    cur = db.scalar(select(m.OpsKnowledge).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.key == key[:160], m.OpsKnowledge.current == 1))
    src = json.dumps(sources or [], sort_keys=True)
    if (cur is not None and m.unseal(cur.text, "") == text and cur.basis == basis and cur.scope == scope[:64] and cur.sources == src
            and (cur.industry or "") == industry):
        return cur, False
    if cur is not None:
        cur.current, v = 0, cur.version + 1
    else:                         # a statement retired earlier (its subject went away) and now back: keep numbering
        v = (db.scalar(select(func.max(m.OpsKnowledge.version)).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.key == key[:160])) or 0) + 1
    row = m.OpsKnowledge(org_key=org, key=key[:160], version=v, current=1, subject_type=subject_type[:24], subject=subject[:255],
                         basis=basis if basis in ("verified", "inferred") else "inferred", scope=scope[:64], industry=industry[:32], text=m.seal(text),
                         sources=src, created_by=by[:255])
    db.add(row)
    db.flush()
    return row, True


def forget(db: Session, org: str, keep: set, prefix: str) -> int:
    """A statement whose subject is gone (a connector removed, a finding superseded) stops being current."""
    n = 0
    for r in db.scalars(select(m.OpsKnowledge).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.current == 1,
                                                     m.OpsKnowledge.key.like(prefix + "%"))):
        if r.key not in keep:
            r.current = 0
            n += 1
    return n


def knowledge_view(r: m.OpsKnowledge) -> dict:
    return {"id": r.id, "key": r.key, "version": r.version, "current": bool(r.current), "type": r.subject_type, "subject": r.subject,
            "basis": r.basis, "scope": r.scope, "industry": r.industry or "", "text": m.unseal(r.text, ""), "sources": _j(r.sources, []), "by": r.created_by,
            "at": _iso(r.created_at)}


_WORD = re.compile(r"[a-z0-9]+")


def _terms(s: str) -> List[str]:
    return [w for w in _WORD.findall(s.lower()) if len(w) > 1]


def recall(db: Session, org: str, query: str = "", scopes: Optional[List[str]] = None, k: int = 20, types: Optional[List[str]] = None,
           industries: Optional[List[str]] = None) -> List[dict]:
    """Permission-aware retrieval from shared memory. scopes limits to those departments plus organization-wide
    statements (None = everything, for an admin). Ranked by keyword relevance (BM25 over subject and text); an empty
    query returns the newest. Embedding search isn't used: it would send this text to an outside model."""
    rows = db.scalars(select(m.OpsKnowledge).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.current == 1)
                      .order_by(m.OpsKnowledge.created_at.desc())).all()
    if scopes is not None:
        allowed = {s.lower() for s in scopes} | {""}
        rows = [r for r in rows if (r.scope or "").lower() in allowed]
    if types:
        rows = [r for r in rows if r.subject_type in types]
    if industries:
        rows = [r for r in rows if not r.industry or r.industry in industries]
    items = [knowledge_view(r) for r in rows]
    q = _terms(query)
    if not q:
        return items[:k]
    docs = [_terms(i["subject"] + " " + i["text"]) for i in items]
    N, avg = len(docs), (sum(len(d) for d in docs) / len(docs)) if docs else 1.0
    df = Counter(t for d in docs for t in set(d))
    scored = []
    for i, d in zip(items, docs):
        tf = Counter(d)
        s = sum(math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5)) * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * len(d) / max(avg, 1)))
                for t in q if tf[t])
        if s > 0:
            scored.append((s, i))
    scored.sort(key=lambda x: -x[0])
    return [dict(i, score=round(s, 3)) for s, i in scored[:k]]


def refresh_knowledge(db: Session, org: str) -> Dict[str, int]:
    """What Althais knows about the organization, rebuilt from its rows. Returns how many statements changed."""
    changed = Counter()
    keep: set = set()

    def put(key, *a, **kw):
        keep.add(key)
        _, new = remember(db, org, key, *a, **kw)
        changed["new" if new else "same"] += 1

    p = profile(db, org)
    if p is not None and p.name:
        objs = _j(p.objectives, [])
        put("org:profile", "organization", p.name,
            f"{p.name}: {registry.get(p.industry).label if p.industry in registry.names() else p.industry or 'industry not set'}"
            + (f", {p.size}" if p.size else "") + (f". Objectives: {'; '.join(objs)}." if objs else "."),
            sources=[{"type": "onboarding", "id": p.id, "label": f"onboarding by {p.updated_by}"}])
        for d in _j(p.departments, []):
            put(f"dept:{d.lower()}", "department", d, f"{d} is a department of {p.name}.", scope=d,
                sources=[{"type": "onboarding", "id": p.id, "label": "stated at onboarding"}])
        for s in _j(p.systems, []):
            put(f"uses:{s['name'].lower()}", "system", s["name"], f"{p.name} uses {s['name']}" + (f" ({s['category']})" if s.get("category") else "")
                + ". Stated at onboarding; whether Althais is connected to it is recorded separately.",
                sources=[{"type": "onboarding", "id": p.id, "label": "stated at onboarding"}])
    counts = dict(db.execute(select(m.OpsEntity.connector_id, func.count()).where(m.OpsEntity.org_key == org).group_by(m.OpsEntity.connector_id)).all())
    for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)):
        flags = [x for x, on in (("SYNTHETIC data", c.synthetic), ("simulated system", c.simulated)) if on]
        put(f"sys:{c.id}", "system", c.name, industry=c.industry, text=
            (f"{c.name} is connected ({c.kind}, {c.access}-only access, health {c.health}) with {counts.get(c.id, 0):,} records"
             + (f", last synced {c.last_sync_at:%Y-%m-%d %H:%M} UTC" if c.last_sync_at else ", never synced") + (f". {', '.join(flags)}." if flags else ".")),
            sources=[{"type": "connector", "id": c.id, "label": c.name}])
    for ind in discovery.industries(db, org):
        if ind not in registry.names():
            continue
        ad = registry.get(ind)
        types = dict(db.execute(select(m.OpsEntity.etype, func.count()).where(m.OpsEntity.org_key == org, m.OpsEntity.industry == ind)
                                .group_by(m.OpsEntity.etype)).all())
        for et, n in sorted(types.items()):
            put(f"records:{ind}:{et}", "process", ad.entity_types.get(et, et), f"{n:,} {et} records ({ad.entity_types.get(et, et)}).",
                industry=ind, sources=[{"type": "records", "id": et, "label": f"{n:,} {et} records"}])
        deps = getattr(ad, "departments", {})
        for s in ad.process_stages():
            put(f"stage:{ind}:{s.key}", "process", s.label, f"Process step “{s.label}”: {s.description}. "
                f"Althais maps it to the {deps.get(s.key, 'unassigned')} department from the industry model, not from this organization.",
                basis="inferred", scope=deps.get(s.key, ""), industry=ind, sources=[{"type": "adapter", "id": f"{ind}:{s.key}", "label": ad.label}])
    names = {t: x.name for t, x in registry.all_templates().items()}
    for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org)):
        ad = registry.get(f.industry) if f.industry in registry.names() else None
        dept = getattr(ad, "departments", {}).get(ad.finding_stage.get(f.rule, ""), "") if ad else ""
        if f.state in LIVE:
            b = m.unseal(f.body)
            put(f"problem:{f.id}", "problem", f.title, f"{f.title}. {b.get('cause', '')}"
                + (f" Estimated impact ${f.impact_dollars:,.0f} ({f.impact_basis})." if f.impact_dollars else " No dollar estimate."),
                basis="verified" if f.status == "verified" else "inferred", scope=dept, industry=f.industry,
                sources=[{"type": "finding", "id": f.id, "label": f"{f.frequency} records"}])
        if f.decided_by and f.state in ("accepted", "dismissed"):
            put(f"decision:{f.id}", "decision", f.title, f"{f.decided_by} {f.state} the recommendation “{f.title}”"
                + (f" ({names.get(f.agent_template, f.agent_template)})." if f.agent_template else ".")
                + (" Althais will not raise it again unless the records change." if f.state == "dismissed" else ""),
                scope=dept, industry=f.industry, sources=[{"type": "finding", "id": f.id, "label": f"decided by {f.decided_by}"}])
    for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org)):
        put(f"solution:{a.id}", "solution", names.get(a.template_key, a.template_key),
            f"{names.get(a.template_key, a.template_key)} v{a.version} is {a.status}, built with {a.approach}"
            + (f" (model #{a.model_id})" if a.model_id else "") + ".", industry=a.industry, sources=[{"type": "agent", "id": a.id, "label": f"v{a.version}"}])
    for e in db.scalars(select(m.OpsEmployee).where(m.OpsEmployee.org_key == org)):
        r = next((x for x in all_roles(db, org) if x.key == e.role), None)
        if r:
            put(f"employee:{e.role}", "employee", r.name, f"{r.name} is {e.status}, working for the {r.department} department; escalates to {e.escalate_to or r.escalate_to}.",
                scope=r.department, industry=r.industry, sources=[{"type": "employee", "id": e.id, "label": f"hired by {e.hired_by}"}])
    ind_of = {f.id: f.industry for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org)):
        o = engine.data(c).get("outcome")
        if o:
            put(f"outcome:{c.id}", "outcome", f"Case {c.id}", industry=ind_of.get(c.finding_id, ""), text=
                (f"Case {c.id}: {o.get('fixed', 0)} of {o.get('targeted', 0)} targeted records no longer show the problem (verified in {o.get('verified_in', 'the records')})"
                 + (f"; estimated value ${o['value']:,.0f}, counted as savings only once paid" if o.get("value") else "") + (". SIMULATED system." if o.get("simulated") else ".")),
                sources=[{"type": "case", "id": c.id, "label": "outcome verification"}])
    for q in db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.status == "answered")):
        keep.add(f"answer:{q.id}")
    changed["retired"] = sum(forget(db, org, keep, p_) for p_ in ("sys:", "problem:", "decision:", "solution:", "employee:", "stage:", "records:", "dept:", "uses:"))
    return dict(changed)


# ── investigations ────────────────────────────────────────────────────────────────────────────────────────────

CHECK_NAMES = {"carc": "denial reason (CARC)", "code": "code", "payer": "payer", "provider": "provider"}


def _checks(f: m.OpsFinding, b: dict) -> List[dict]:
    """Deterministic checks over the finding's own evidence. Each says what was computed and from how many rows."""
    out = [{"check": "Evidence", "result": f"{len(b.get('evidence', []))} records support this finding ({f.status}).", "basis": "verified" if f.status == "verified" else "inferred"}]
    det = [d for d in b.get("details", []) if isinstance(d, dict)]
    total = len(b.get("evidence", []))
    if det:
        for k in ("payer", "provider", "code", "carc", "station", "supplier", "part"):
            vals = [str(d[k]) for d in det if d.get(k) not in (None, "")]
            if len(vals) >= 3:
                top, n = Counter(vals).most_common(1)[0]
                share = n / len(vals)
                # a finding keeps the details of at most 200 of its records: say so, so "All 200" never reads against "202 records"
                of = f" (of the {len(vals)} records with details kept)" if total > len(vals) else ""
                if share >= 0.6 and len(set(vals)) > 1:
                    out.append({"check": f"Concentration by {CHECK_NAMES.get(k, k)}", "result": f"{n} of {len(vals)} ({share:.0%}) are {top}{of}.", "basis": "verified"})
                elif len(set(vals)) == 1:
                    out.append({"check": f"Concentration by {CHECK_NAMES.get(k, k)}", "result": (f"Every one is {top}{of}." if of else f"All {len(vals)} are {top}."), "basis": "verified"})
                else:
                    out.append({"check": f"Concentration by {CHECK_NAMES.get(k, k)}", "result": f"Spread across {len(set(vals))} values; the largest is {top} ({share:.0%}){of}.", "basis": "verified"})
        dates = sorted(str(d.get("at") or d.get("dos") or "")[:10] for d in det if (d.get("at") or d.get("dos")))
        if len(dates) >= 6:
            mid = dates[len(dates) // 2]
            first = sum(1 for x in dates if x < mid)
            second = len(dates) - first
            trend = "rising" if second > first * 1.25 else "falling" if first > second * 1.25 else "steady"
            out.append({"check": "Trend", "result": f"{first} before {mid}, {second} from {mid} on ({trend}); range {dates[0]} to {dates[-1]}.", "basis": "verified"})
    imp = b.get("impact") or {}
    out.append({"check": "Financial impact", "result": (f"${imp.get('dollars', 0):,.0f} ({imp.get('basis', 'estimated')}): {imp.get('method', '')}"
                                                         if imp.get("dollars") else f"No dollar estimate: {'; '.join(imp.get('assumptions') or []) or imp.get('method', '')}"),
                "basis": "inferred" if imp.get("basis") == "estimated" else "verified"})
    return out


def qkey(q: dict) -> str:
    """Questions are keyed by who is asked what: the same question raised by two findings is asked once."""
    return "q:" + hashlib.sha256(f"{q.get('audience', '')}|{q.get('kind', '')}|{q.get('text', '')}".encode()).hexdigest()[:32]


def _question(db: Session, org: str, key: str, inv: m.OpsInvestigation, f: Optional[m.OpsFinding], q: dict) -> Tuple[m.OpsQuestion, bool]:
    row = db.scalar(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.key == key[:160]))
    if row is not None:
        return row, False
    row = m.OpsQuestion(org_key=org, key=key[:160], investigation_id=inv.id, finding_id=f.id if f else 0, audience=str(q.get("audience", ""))[:64],
                        kind=q.get("kind", "question") if q.get("kind") in ("question", "demonstration") else "question",
                        text=str(q.get("text", "")), why=str(q.get("why", "")))
    db.add(row)
    db.flush()
    return row, True


def _investigation(db: Session, org: str, key: str, **kw) -> Tuple[m.OpsInvestigation, bool]:
    row = db.scalar(select(m.OpsInvestigation).where(m.OpsInvestigation.org_key == org, m.OpsInvestigation.key == key))
    new = row is None
    if new:
        row = m.OpsInvestigation(org_key=org, key=key, **{k: v for k, v in kw.items() if k != "body"})
        db.add(row)
        db.flush()
    else:
        for k, v in kw.items():
            if k != "body":
                setattr(row, k, v)
    if "body" in kw:
        row.body = m.seal(kw["body"])
    return row, new


def investigate(db: Session, org: str, f: m.OpsFinding, case: Optional[m.OpsCase]) -> Dict[str, int]:
    b = m.unseal(f.body)
    ad = registry.get(f.industry) if f.industry in registry.names() else None
    stage = ad.finding_stage.get(f.rule, "") if ad else ""
    stage_label = next((s.label for s in ad.process_stages() if s.key == stage), "") if ad else ""
    dept = getattr(ad, "departments", {}).get(stage, "") if ad else ""
    checks = _checks(f, b)
    inv, new = _investigation(db, org, f"finding:{f.id}", kind="finding", finding_id=f.id, title=f.title[:255], confidence=f.confidence)
    asked = 0
    qs = list(ad.questions(f.rule, b) if ad else [])
    if f.status == "hypothesis":
        qs.append({"audience": dept or "Operations", "kind": "question",
                   "text": f"Does this match what you see: “{f.title}”? If you know a reason, say what it is.",
                   "why": "This is a statistical pattern, not a confirmed cause. People who do the work can confirm or rule it out."})
    keys = []
    for i, q in enumerate(qs):
        k = qkey(q)
        legacy = db.scalar(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.key == f"finding:{f.id}:{i}"))
        if legacy is not None:                  # keyed per finding before: re-key, or retire it as a duplicate
            if db.scalar(select(m.OpsQuestion.id).where(m.OpsQuestion.org_key == org, m.OpsQuestion.key == k)) is None:
                legacy.key = k
            elif legacy.status == "open":
                legacy.status, legacy.key = "dismissed", f"dup:{legacy.id}"
            else:
                legacy.key = f"dup:{legacy.id}"
            db.flush()
        _, made = _question(db, org, k, inv, f, q)
        keys.append(k)
        asked += int(made)
    open_q = db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.key.in_(keys))).all() if keys else []
    answers = [{"question": q.text, "answer": m.unseal(q.answer, ""), "by": q.answered_by, "at": _iso(q.answered_at)} for q in open_q if q.status == "answered"]
    waiting = [q for q in open_q if q.status == "open"]
    stage_now = case.stage if case else ""
    if stage_now == "resolved":
        status = "closed"
    elif stage_now in ("active", "monitoring"):
        status = "monitoring"
    elif waiting:
        status = "needs_input"
    elif f.status == "verified" or answers:
        status = "concluded"
    else:
        status = "open"
    root = b.get("cause", "")
    conclusion = (f"Verified from the records: {f.title}." if f.status == "verified" else f"Pattern, not yet confirmed: {f.title}.")
    if answers:
        conclusion += f" {len(answers)} answer{'s' if len(answers) != 1 else ''} from people added to the evidence."
    if waiting:
        conclusion += f" Waiting on {len(waiting)} question{'s' if len(waiting) != 1 else ''} to {', '.join(sorted({q.audience for q in waiting if q.audience})) or 'the team'}."
    inv.status = status
    inv.body = m.seal({"hypothesis": root, "checks": checks, "answers": answers, "conclusion": conclusion, "process": stage_label,
                       "department": dept, "recommendation": b.get("intervention", ""), "case_stage": stage_now, "at": m.now().isoformat()})
    return {"new": int(new), "asked": asked}


def monitor(db: Session, org: str) -> int:
    """After deployment: is the problem still in the records, and what did it cost to fix? One investigation per case."""
    n = 0
    findings = {f.id: f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.stage.in_(("active", "monitoring", "resolved")))):
        f = findings.get(c.finding_id)
        if f is None:
            continue
        acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.case_id == c.id)).all()
        done = [a for a in acts if a.status == "done"]
        o = engine.data(c).get("outcome") or {}
        res = [m.unseal(a.result, {}) if a.result else {} for a in done]
        ms = sum(float(r.get("ms") or 0) for r in res)
        checks = [{"check": "Actions", "result": f"{len(done)} done, {sum(1 for a in acts if a.status == 'awaiting_approval')} waiting for approval, "
                                                  f"{sum(1 for a in acts if a.status in ('failed', 'rolled_back'))} failed or rolled back.", "basis": "verified"},
                  {"check": "Problem in the records now", "result": ("No longer found by the rule." if f.state in ("resolved", "superseded") else
                                                                     f"Still found: {f.frequency} records."), "basis": "verified"}]
        if o:
            checks.append({"check": "Outcome", "result": f"{o.get('fixed', 0)} of {o.get('targeted', 0)} targeted records fixed"
                           + (f"; worth an estimated ${o['value']:,.0f}, counted as savings only once paid" if o.get("value") else "")
                           + (" (SIMULATED system)" if o.get("simulated") else "") + ".", "basis": "verified"})
        checks.append({"check": "Execution cost", "result": (f"{ms:,.0f} ms of compute across the actions; deterministic rules, no model calls."
                                                             if ms else "Not measured for these actions (they ran inside Althais as rules)."), "basis": "verified"})
        status = "closed" if c.stage == "resolved" else "monitoring"
        _investigation(db, org, f"outcome:{c.id}", kind="outcome", finding_id=f.id, title=f"Outcome: {f.title}"[:255], status=status,
                       confidence=1.0 if o else 0.0, body={"hypothesis": "The deployed solution removes the problem from the records.", "checks": checks,
                                                           "conclusion": ("Resolved: verified in the records." if c.stage == "resolved" else
                                                                          "Monitoring: waiting for new records (a payer's answer, the next sync)."),
                                                           "at": m.now().isoformat()})
        n += 1
    return n


def coverage(db: Session, org: str) -> Dict[str, int]:
    """What Althais can't see: process steps with no records and departments with no connected system. For each, a
    request for a workflow demonstration (observation is opt-in, per employee, on approved sites only)."""
    out = Counter()
    p = profile(db, org)
    for ind in discovery.industries(db, org):
        if ind not in registry.names():
            continue
        ad = registry.get(ind)
        if not ad.process_anchor:
            continue
        have = db.scalar(select(func.count()).select_from(m.OpsEntity).where(m.OpsEntity.org_key == org, m.OpsEntity.etype == ad.process_anchor)) or 0
        if not have:
            inv, _ = _investigation(db, org, f"coverage:{ind}", kind="coverage", title=f"No {ad.process_anchor} records yet", status="needs_input", confidence=0.0,
                                    body={"hypothesis": f"The {ad.label} process can't be mapped without {ad.process_anchor} records.", "checks": [], "conclusion": "Needs data."})
            out["asked"] += int(_question(db, org, f"coverage:{ind}", inv, None, {"audience": "Administrator", "kind": "question",
                                         "text": f"Which system holds your {ad.process_anchor} records? Connect it on Integrations, or export a sample.",
                                         "why": f"Without them Althais can't follow the {ad.label} process."})[1])
    if p is not None:
        known = {(getattr(registry.get(i), "departments", {}) or {}).get(s.key, "").lower() for i in discovery.industries(db, org) if i in registry.names()
                 for s in registry.get(i).process_stages()}
        for d in _j(p.departments, []):
            if d.lower() in known:
                continue
            inv, _ = _investigation(db, org, f"coverage:dept:{d.lower()}", kind="coverage", title=f"{d}: no data yet", status="needs_input", confidence=0.0,
                                    body={"hypothesis": f"{d}'s work isn't in any connected system Althais reads.", "checks": [],
                                          "conclusion": f"Althais knows {d} exists (onboarding) but nothing about how it works."})
            out["asked"] += int(_question(db, org, f"coverage:dept:{d.lower()}", inv, None, {"audience": d, "kind": "demonstration",
                                         "text": f"Show Althais a typical piece of {d} work, or name the system it happens in.",
                                         "why": f"No connected system covers {d}. A short, opt-in browser observation on approved sites, or a connector, lets Althais learn it."})[1])
            out["gaps"] += 1
    return dict(out)


def record_skills(db: Session, org: str) -> int:
    """A case resolved with a verified outcome becomes a reusable skill: rule + template + actions + criteria, with
    no records, no dollars and no organization name. Only a salted hash of the org is kept, to count distinct orgs."""
    salt = os.environ.get("SKILL_SALT", "althais-skills")
    oh = hashlib.sha256((salt + org).encode()).hexdigest()[:20]
    n = 0
    for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.stage == "resolved")):
        d = engine.data(c)
        if not d.get("outcome") or d["outcome"].get("fixed", 0) <= 0:
            continue
        f = db.get(m.OpsFinding, c.finding_id)
        a = db.get(m.OpsAgent, c.agent_id) if c.agent_id else None
        if f is None or a is None:
            continue
        key = f"{f.industry}:{f.rule}:{a.template_key}"
        plans = sorted((d.get("validation") or {}).get("plans", {}) or {})
        crit = [r.get("label", "") for r in (d.get("validation") or {}).get("results", []) if r.get("key") in ("coverage", "dry_run", "reversible", "precision")]
        crit = [re.sub(r"\d[\d,]*(\.\d+)?", "#", x) for x in crit]          # no counts from this organization
        s = db.scalar(select(m.OpsSkill).where(m.OpsSkill.key == key))
        if s is None:
            s = m.OpsSkill(key=key, industry=f.industry, rule=f.rule, template=a.template_key, actions=json.dumps(plans), approach=a.approach,
                           criteria=json.dumps(crit), org_hashes="[]")
            db.add(s)
        hs = _j(s.org_hashes, [])
        if oh not in hs:
            hs.append(oh)
            s.org_hashes, s.validated_orgs = json.dumps(hs), len(hs)
            n += 1
    db.flush()
    return n


def skills() -> List[dict]:
    from auth import SessionLocal
    with SessionLocal() as db:
        return [{"key": s.key, "industry": s.industry, "rule": s.rule, "template": s.template, "actions": _j(s.actions, []), "approach": s.approach,
                 "criteria": _j(s.criteria, []), "validated_orgs": s.validated_orgs, "since": _iso(s.first_validated_at)}
                for s in db.scalars(select(m.OpsSkill).order_by(m.OpsSkill.validated_orgs.desc()))]


def recheck_pending(db: Session, org: str) -> int:
    """A change prepared under older rules is planned again under today's. If a step is no longer supported (a
    modifier the note doesn't document, say), the whole change is withdrawn before anyone can send it, and the case
    goes back through validation so what the current rules do support is prepared instead. Not a human correction:
    it doesn't count against the agent."""
    from opsintel import graph as gr
    graphs: Dict[str, object] = {}
    n = 0
    known = registry.all_actions()
    for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.status.in_(("awaiting_approval", "planned")))):
        at = known.get(a.action_key)
        c = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.id == a.case_id))
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.id == c.finding_id)) if c else None
        if at is None or not at.external or f is None or f.industry not in registry.names():
            continue
        g = graphs.get(f.industry) or graphs.setdefault(f.industry, gr.load(db, org, f.industry))
        fresh = {(s_.get("table"), s_.get("key")) for s_ in at.plan(m.unseal(f.body), g)}
        old = m.unseal(a.steps, [])
        stale = [s_ for s_ in old if (s_.get("table"), s_.get("key")) not in fresh]
        if not stale:
            continue
        a.status, a.decided_by = "declined", AGENT
        a.reason = (f"Withdrawn by the Discovery Agent before anything was sent: {len(stale)} of {len(old)} steps aren't supported by the "
                    "current rules and documentation.")[:500]
        engine.event(db, org, "action_withdrawn", case=c, action_id=a.id, actor=AGENT, detail=f"{at.label}: {len(stale)} unsupported steps withdrawn")
        left = db.scalar(select(m.OpsAction.id).where(m.OpsAction.org_key == org, m.OpsAction.case_id == c.id,
                                                       m.OpsAction.status.in_(("awaiting_approval", "planned", "approved"))).limit(1))
        if not left and f.state in LIVE and c.stage in ("active", "monitoring", "requires_attention", "deploying"):
            if c.stage != "requires_attention":
                engine.move(db, c, "requires_attention", actor=AGENT, waiting="A prepared change was withdrawn under current rules.")
            engine.move(db, c, "validating", actor=AGENT, detail="Re-validating under the current rules")
            jobs.enqueue(db, org, "validate", {"case": c.id}, key=f"validate:{c.id}:recheck:{a.id}")
        n += 1
    return n


# ── the cycle ─────────────────────────────────────────────────────────────────────────────────────────────────

def run(db: Session, org: str, trigger: str = "scheduled") -> dict:
    if not active(db, org):
        return {"skipped": "The Discovery Agent isn't activated for this organization."}
    r = m.OpsAgentRun(org_key=org, trigger=trigger[:64])
    db.add(r)
    db.flush()
    s: Dict[str, int] = Counter()
    try:
        k = refresh_knowledge(db, org)
        s["knowledge_changed"] = k.get("new", 0)
        cases = {c.finding_id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
        for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org)):
            if f.state in LIVE or (f.state == "resolved" and f.id in cases):
                x = investigate(db, org, f, cases.get(f.id))
                s["investigations_new"] += x["new"]
                s["questions_asked"] += x["asked"]
                s["findings_reviewed"] += 1
            else:                    # dismissed or superseded: close what is open, and stop asking about it
                inv = db.scalar(select(m.OpsInvestigation).where(m.OpsInvestigation.org_key == org, m.OpsInvestigation.key == f"finding:{f.id}"))
                if inv is not None and inv.status != "closed":
                    inv.status = "closed"
                    s["closed"] += 1
                ad = registry.get(f.industry) if f.industry in registry.names() else None
                shared = {qkey(x) for g in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(LIVE), m.OpsFinding.rule == f.rule))
                          for x in (ad.questions(g.rule, m.unseal(g.body)) if ad else [])}
                for q in db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.finding_id == f.id, m.OpsQuestion.status == "open")):
                    if q.key not in shared:
                        q.status = "dismissed"
        s["outcomes_monitored"] = monitor(db, org)
        cov = coverage(db, org)
        s["questions_asked"] += cov.get("asked", 0)
        s["coverage_gaps"] = cov.get("gaps", 0)
        s["skills_recorded"] = record_skills(db, org)
        s["changes_withdrawn"] = recheck_pending(db, org)
        r.status = "done"
    except Exception as e:                       # noqa: BLE001 (recorded on the run; the job queue retries)
        r.status = "failed"
        s["error"] = 1
        r.summary = json.dumps({**s, "error_text": f"{type(e).__name__}: {str(e)[:300]}"})
        r.finished_at = m.now()
        raise
    r.summary, r.finished_at = json.dumps(dict(s)), m.now()
    db.flush()
    return dict(s)


@jobs.handler("discovery_agent")
def h_agent(db: Session, org: str, p: dict) -> None:
    run(db, org, p.get("trigger", "scheduled"))


def trigger(db: Session, org: str, why: str) -> None:
    now = m.now()
    jobs.enqueue(db, org, "discovery_agent", {"trigger": why}, key=f"agent:{why}:{now:%Y%m%d%H%M%S%f}")


# ── people answer ─────────────────────────────────────────────────────────────────────────────────────────────

def answer(db: Session, org: str, qid: int, who: str, text: str) -> m.OpsQuestion:
    q = db.scalar(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.id == qid))
    if q is None:
        raise LookupError("No such question.")
    text = (text or "").strip()
    if not text:
        raise ValueError("Write an answer first.")
    q.status, q.answer, q.answered_by, q.answered_at = "answered", m.seal(text[:4000]), who[:255], m.now()
    fi = db.scalar(select(m.OpsFinding.industry).where(m.OpsFinding.org_key == org, m.OpsFinding.id == q.finding_id)) if q.finding_id else ""
    remember(db, org, f"answer:{q.id}", "answer", q.text[:255], f"Asked: {q.text}\nAnswered by {who}: {text[:4000]}", basis="verified", industry=fi or "",
             scope=q.audience if q.audience not in ("Administrator", "Operations") else "", by=who,
             sources=[{"type": "person", "id": who, "label": f"{who}, {m.now():%Y-%m-%d}"}, {"type": "question", "id": q.id, "label": q.audience}])
    al.audit(db, org, who, "ops_question_answered", detail=f"question {q.id}")
    trigger(db, org, "answer")
    return q


def dismiss_question(db: Session, org: str, qid: int, who: str) -> m.OpsQuestion:
    q = db.scalar(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.id == qid))
    if q is None:
        raise LookupError("No such question.")
    q.status, q.answered_by, q.answered_at = "dismissed", who[:255], m.now()
    al.audit(db, org, who, "ops_question_dismissed", detail=f"question {q.id}")
    return q


# ── read models ───────────────────────────────────────────────────────────────────────────────────────────────

def question_view(q: m.OpsQuestion) -> dict:
    return {"id": q.id, "audience": q.audience, "kind": q.kind, "text": q.text, "why": q.why, "status": q.status, "finding": q.finding_id,
            "investigation": q.investigation_id, "answer": m.unseal(q.answer, "") if q.answer else "", "answered_by": q.answered_by,
            "at": _iso(q.created_at), "answered_at": _iso(q.answered_at)}


def investigation_view(i: m.OpsInvestigation, full: bool = False) -> dict:
    b = m.unseal(i.body, {}) if i.body else {}
    d = {"id": i.id, "kind": i.kind, "finding": i.finding_id, "title": i.title, "status": i.status, "confidence": i.confidence,
         "conclusion": b.get("conclusion", ""), "department": b.get("department", ""), "process": b.get("process", ""),
         "updated_at": _iso(i.updated_at), "created_at": _iso(i.created_at)}
    if full:
        d.update({"hypothesis": b.get("hypothesis", ""), "checks": b.get("checks", []), "answers": b.get("answers", []),
                  "recommendation": b.get("recommendation", "")})
    return d


def run_view(r: m.OpsAgentRun) -> dict:
    return {"id": r.id, "trigger": r.trigger, "status": r.status, "summary": _j(r.summary, {}), "started_at": _iso(r.started_at), "finished_at": _iso(r.finished_at)}


def understanding(db: Session, org: str) -> dict:
    """What Althais knows and doesn't, as counts of real things. No percentage of 'understanding' is computed: there
    is no honest denominator for an organization."""
    p = profile(db, org)
    cons = db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)).all()
    recs = db.scalar(select(func.count()).select_from(m.OpsEntity).where(m.OpsEntity.org_key == org)) or 0
    # a sync also stores each record's events (a denial, a payment) and links (claim -> patient); the briefing's "read"
    # count includes them, so show them here too and the two numbers add up
    evs = (db.scalar(select(func.count()).select_from(m.OpsEvent).where(m.OpsEvent.org_key == org)) or 0) + \
          (db.scalar(select(func.count()).select_from(m.OpsRelation).where(m.OpsRelation.org_key == org)) or 0)
    stages, with_data = [], 0
    for ind in discovery.industries(db, org):
        if ind not in registry.names():
            continue
        ad = registry.get(ind)
        anchors = db.scalar(select(func.count()).select_from(m.OpsEntity).where(m.OpsEntity.org_key == org, m.OpsEntity.etype == ad.process_anchor)) or 0
        for s in ad.process_stages():
            stages.append({"industry": ind, "key": s.key, "label": s.label, "department": getattr(ad, "departments", {}).get(s.key, ""), "has_data": bool(anchors)})
            with_data += int(bool(anchors))
    depts = _j(p.departments, []) if p else []
    covered = {s["department"].lower() for s in stages if s["has_data"]}
    obs = db.scalar(select(func.count(func.distinct(m.OpsObsEvent.session_id))).where(m.OpsObsEvent.org_key == org)) or 0
    q = Counter(s for (s,) in db.execute(select(m.OpsQuestion.status).where(m.OpsQuestion.org_key == org)).all())
    finds = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(LIVE))).all()
    know = Counter(b for (b,) in db.execute(select(m.OpsKnowledge.basis).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.current == 1)).all())
    unknown = []
    for d in depts:
        if d.lower() not in covered:
            unknown.append(f"How {d} works: no connected system covers it.")
    for c in cons:
        if c.health in ("degraded", "failing") or not c.last_sync_at:
            unknown.append(f"{c.name}: {'never synced' if not c.last_sync_at else 'sync ' + c.health}, so its newest records may be missing.")
    hyp = [f for f in finds if f.status == "hypothesis"]
    if hyp:
        unknown.append(f"{len(hyp)} pattern{'s' if len(hyp) != 1 else ''} not yet confirmed as a cause.")
    if q.get("open"):
        unknown.append(f"{q['open']} question{'s' if q['open'] != 1 else ''} waiting for answers from people.")
    if not obs:
        unknown.append("How the work is actually done on screen: no workflow has been demonstrated (observation is optional).")
    if not cons:
        unknown.append("Everything in the organization's systems: none is connected yet.")
    return {"systems": {"connected": len(cons), "synthetic": sum(1 for c in cons if c.synthetic), "simulated": sum(1 for c in cons if c.simulated),
                        "stated": len(_j(p.systems, [])) if p else 0},
            "records": recs, "events": evs, "process_steps": {"total": len(stages), "with_data": with_data, "steps": stages},
            "departments": {"stated": len(depts), "with_data": sum(1 for d in depts if d.lower() in covered), "names": depts},
            "workflows_observed": obs, "questions": dict(q), "findings": {"verified": sum(1 for f in finds if f.status == "verified"), "hypothesis": len(hyp)},
            "knowledge": {"verified": know.get("verified", 0), "inferred": know.get("inferred", 0)}, "unknown": unknown}


def agent_page(db: Session, org: str, inds: Optional[List[str]] = None) -> dict:
    """inds: the workspace's industries (None or [] = all). Organization-level items (coverage, runs) always show."""
    ind_of = {f.id: f.industry for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    ok = lambda fid: not inds or not fid or ind_of.get(fid) in inds      # noqa: E731
    runs = db.scalars(select(m.OpsAgentRun).where(m.OpsAgentRun.org_key == org).order_by(m.OpsAgentRun.id.desc()).limit(25)).all()
    invs = [i for i in db.scalars(select(m.OpsInvestigation).where(m.OpsInvestigation.org_key == org).order_by(m.OpsInvestigation.updated_at.desc())) if ok(i.finding_id)]
    qs = [q for q in db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org).order_by(m.OpsQuestion.id.desc())) if ok(q.finding_id)]
    finds = [f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(LIVE)).order_by(m.OpsFinding.created_at.desc())) if ok(f.id)]
    cons = [c for c in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org)) if not inds or c.industry in inds]
    q = jobs.depth(db, org)
    pending = db.scalar(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.kind == "discovery_agent", m.OpsJob.status.in_(("queued", "running")))
                        .order_by(m.OpsJob.next_run_at).limit(1))
    running = next((r for r in runs if r.status == "running"), None)
    current = next((i for i in invs if i.status in ("open", "needs_input")), None)
    upcoming = []
    if pending is not None:
        upcoming.append({"what": "Next cycle", "when": _iso(pending.next_run_at), "why": json.loads(pending.payload or "{}").get("trigger", "")})
    else:
        upcoming.append({"what": "Next cycle", "when": None, "why": "hourly, from the background worker" if cons else "after a system is connected"})
    for i in invs:
        if i.status == "monitoring":
            upcoming.append({"what": f"Check the outcome: {i.title}", "when": None, "why": "when new records arrive"})
    rec = []
    for f in finds[:8]:
        rec.append({"finding": f.id, "title": f.title, "status": f.status, "dollars": f.impact_dollars, "basis": f.impact_basis, "confidence": f.confidence,
                    "template": f.agent_template, "role": (role_of_template(db, org, f.agent_template).name if role_of_template(db, org, f.agent_template) else ""),
                    "at": _iso(f.created_at)})
    p = profile(db, org)
    return {"active": active(db, org), "profile": profile_view(p),
            "status": ("paused" if not active(db, org) else "working" if running or (pending and pending.status == "running") else "idle"),
            "last_run": run_view(runs[0]) if runs else None, "runs": [run_view(r) for r in runs],
            "current": investigation_view(current, full=True) if current else None,
            "investigations": [investigation_view(i) for i in invs], "questions": [question_view(x) for x in qs],
            "sources": [{"id": c.id, "name": c.name, "kind": c.kind, "health": c.health, "synthetic": bool(c.synthetic), "simulated": bool(c.simulated),
                         "last_sync": _iso(c.last_sync_at)} for c in cons],
            "recent": rec, "understanding": understanding(db, org), "upcoming": upcoming[:6], "queue": q}


# ── opportunities: a finding, structured for a decision ───────────────────────────────────────────────────────

SOLUTION_KIND = {"rules": "Deterministic software (rule-based validation and automation)", "ml": "Specialized machine-learning model, kept only if it beats the rule",
                 "llm": "Language-model agent (only through the de-identified gateway)"}


def opportunity(db: Session, org: str, f: m.OpsFinding, full: bool = True) -> dict:
    from opsintel import development, roi
    b = m.unseal(f.body)
    ad = registry.get(f.industry) if f.industry in registry.names() else None
    stage = ad.finding_stage.get(f.rule, "") if ad else ""
    case = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.finding_id == f.id))
    agent = db.get(m.OpsAgent, case.agent_id) if case and case.agent_id else None
    t = registry.all_templates().get(f.agent_template)
    role = role_of_template(db, org, f.agent_template)
    acts = development.actions_for(f.industry, f.rule)
    imp = b.get("impact") or {}
    hours = float(imp.get("hours") or 0)
    feasibility = {"low": "high", "medium": "medium", "high": "low"}.get(f.difficulty, "medium")
    d = {"id": f.id, "title": f.title, "industry": f.industry, "state": f.state, "status": f.status, "confidence": f.confidence,
         "dollars": f.impact_dollars, "basis": f.impact_basis, "hours": hours or None, "risk": f.risk, "feasibility": feasibility,
         "score": f.score, "evidence_count": len(b.get("evidence", [])), "case": case.id if case else None, "stage": case.stage if case else "not started",
         "process": next((s.label for s in ad.process_stages() if s.key == stage), "") if ad else "",
         "department": getattr(ad, "departments", {}).get(stage, "") if ad else "", "role": role.name if role else "", "role_key": role.key if role else "",
         "solution": b.get("intervention", "")}
    if not full:
        return d
    plan = development.plan(db, org, f, b, agent)
    skill = db.scalar(select(m.OpsSkill).where(m.OpsSkill.key == f"{f.industry}:{f.rule}:{f.agent_template}"))
    ms = 0.0
    if case:
        for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.case_id == case.id)):
            ms += float((m.unseal(a.result, {}) if a.result else {}).get("ms") or 0)
    qs = db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.finding_id == f.id)).all()
    d.update({
        "problem": f.title, "root_cause": b.get("cause", ""), "root_cause_basis": "verified" if f.status == "verified" and "Hypothesis" not in b.get("cause", "") else "hypothesis",
        "evidence": b.get("evidence", [])[:30], "impact": {"dollars": f.impact_dollars, "basis": f.impact_basis, "method": imp.get("method", ""),
                                                          "inputs": imp.get("inputs", {}), "assumptions": imp.get("assumptions", [])},
        "affected_workflows": [x for x in [d["process"]] if x],
        "proposed_solution": {"summary": b.get("intervention", ""), "kind": SOLUTION_KIND.get(plan["approach"], plan["approach"]),
                              "why": plan["approach_why"], "llm": plan["llm"], "agent": plan["name"], "employee": role.name if role else "",
                              "actions": [dict(a, description=registry.all_actions()[a["key"]].description) for a in plan["actions"]]},
        "requirements": {"reads": plan["systems"]["reads"], "writes": plan["systems"]["writes"], "permissions": plan["permissions_needed"]},
        "execution_cost": (f"Measured: {ms:,.0f} ms of compute so far." if ms else "")
                          + (" Deterministic rules running inside Althais: no model calls, no per-use model cost." if plan["approach"] == "rules" else
                             " A small model trained on this organization's records, scored inside Althais: no external model calls."),
        "risk_assessment": [f"Finding risk: {f.risk}."] + [f"{a['label']}: {'changes ' + ('a connected system' if a['external'] else 'nothing outside Althais')}; "
                                                           f"risk {a['risk']}; {'a person approves every one' if a['ceiling'] == 'supervised' else 'may run inside granted limits'}."
                                                           for a in plan["actions"]],
        "success_criteria": [c["label"] for c in plan["criteria"]] + (list(t.success_metrics) if t else []),
        "questions": [question_view(q) for q in qs],
        "skill": {"validated_orgs": skill.validated_orgs, "approach": skill.approach} if skill else None,
        "rank_inputs": {"confidence": f.confidence, "difficulty": f.difficulty, "risk": f.risk, "status": f.status,
                        "formula": "impact × confidence × difficulty × risk × verified-or-hypothesis (roi.rank_score)",
                        "weights": {"difficulty": roi.DIFFICULTY, "risk": roi.RISK, "status": roi.STATUS}},
    })
    return d


def opportunities(db: Session, org: str, ws: str = "", limit: int = 50) -> List[dict]:
    rows = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(LIVE)).order_by(m.OpsFinding.score.desc())).all()
    if ws:
        rows = [r for r in rows if r.industry == ws]
    return [opportunity(db, org, f, full=False) for f in rows[:limit]]


# ── AI employees ──────────────────────────────────────────────────────────────────────────────────────────────

def _employee_row(db: Session, org: str, key: str) -> Optional[m.OpsEmployee]:
    return db.scalar(select(m.OpsEmployee).where(m.OpsEmployee.org_key == org, m.OpsEmployee.role == key))


def employee(db: Session, org: str, r: Role, full: bool = False) -> dict:
    from opsintel import workforce as wf
    e = _employee_row(db, org, r.key)
    agents = [a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org)) if a.template_key in r.templates]
    aids = {a.id for a in agents}
    acts = [a for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org).order_by(m.OpsAction.id.desc())) if a.agent_id in aids]
    finds = [f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.state.in_(LIVE))) if f.agent_template in r.templates]
    tpl = [registry.all_templates()[t] for t in r.templates if t in registry.all_templates()]
    if not r.available():
        status = "not_available"
    elif e is not None:
        status = e.status
    elif any(a.status == "active" for a in agents):
        status = "active"                      # deployed by the engine under the organization's policy
    elif finds or agents:
        status = "recommended"
    else:
        status = "available"
    labels = {k: a.label for k, a in registry.all_actions().items()}
    done = [a for a in acts if a.status == "done"]
    queue = [a for a in acts if a.status in ("planned", "approved", "executing", "awaiting_approval")]
    exc = [a for a in acts if a.status in ("failed", "blocked", "rolled_back")]
    stats = [wf._stats(db, org, a) for a in agents]
    agg = {k: sum(s[k] for s in stats) for k in ("actions_done", "awaiting", "blocked", "failed", "verified_ok", "corrections", "cases", "resolved")} if stats else {}
    n = sum(agg.get(k, 0) for k in ("actions_done", "failed", "awaiting", "blocked"))
    if agg:
        agg["error_rate"] = round(agg["failed"] / n, 4) if n else None
        agg["verified_savings"] = round(sum(s["verified_savings"] for s in stats), 2)
        agg["simulated_paid"] = round(sum(s["simulated_paid"] for s in stats), 2)
    d = {"role": r.key, "name": r.name, "department": r.department, "status": status, "why_unavailable": r.why_unavailable,
         "responsibilities": [t.purpose for t in tpl], "skills": [{"template": t.key, "name": t.name} for t in tpl],
         "agents": [{"id": a.id, "template": a.template_key, "status": a.status, "version": a.version, "approach": a.approach} for a in agents],
         "objectives": _j(e.objectives, []) if e and e.objectives != "[]" else r.objectives, "escalate_to": (e.escalate_to if e and e.escalate_to else r.escalate_to),
         "open_problems": len(finds), "queue": len(queue), "done": len(done), "exceptions": len(exc), "performance": agg,
         "current": ("Working on: " + labels.get(queue[0].action_key, queue[0].action_key)) if queue else ("Waiting for work" if status == "active" else ""),
         "hired_by": e.hired_by if e else ("the engine, under your autonomy policy" if status == "active" else ""),
         "since": _iso(e.created_at) if e else (_iso(min(a.created_at for a in agents)) if status == "active" and agents else None), "industry": r.industry}
    if full:
        pol = autonomy.get(db, org, r.industry if r.industry in registry.names() else None)
        grants = autonomy.grants(autonomy.get(db, org))
        perms = sorted({p for t in tpl for p in t.permissions})
        approvals = []
        seen = set()
        for f in finds:
            for a in registry.get(f.industry).actions():
                if f.rule in a.rules and a.key not in seen:
                    seen.add(a.key)
                    verdict, why = autonomy.decide(db, org, a, 0.0, tested=True) if a.ceiling != "supervised" else ("approval", "A person approves every one (industry rule).")
                    approvals.append({"action": a.label, "external": a.external, "risk": a.risk, "rule": why,
                                      "needs_person": verdict != "execute", "granted": bool((grants.get(a.key) or {}).get("allowed"))})
        d.update({
            "instructions": [i for t in tpl for i in t.instructions], "permissions": perms, "mode": pol.mode, "paused": bool(pol.paused),
            "approval_rules": approvals,
            "triggers": sorted({x for t in tpl for x in t.triggers}),
            "memory": recall(db, org, "", scopes=[r.department], k=40, industries=[r.industry]),
            "tasks": [wf._action_view(a, labels) for a in queue][:40],
            "history": [wf._action_view(a, labels) for a in done][:40],
            "exceptions_list": [wf._action_view(a, labels) for a in exc][:20],
            "problems": [opportunity(db, org, f, full=False) for f in finds],
        })
    return d


def employees(db: Session, org: str, ws: str = "") -> dict:
    out = [employee(db, org, r) for r in all_roles(db, org, ws)]
    order = {"active": 0, "paused": 1, "recommended": 2, "available": 3, "not_available": 4, "retired": 5}
    out.sort(key=lambda x: order.get(x["status"], 9))
    return {"employees": out, "industries": sorted({r.industry for r in all_roles(db, org)})}


def hire(db: Session, org: str, key: str, who: str, on: bool = True) -> m.OpsEmployee:
    r = next((x for x in all_roles(db, org) if x.key == key), None)
    if r is None:
        raise LookupError("No such role.")
    if not r.available():
        raise ValueError(f"{r.name} isn't available: {r.why_unavailable or 'its skills aren’t built yet.'}")
    e = _employee_row(db, org, key)
    if e is None:
        e = m.OpsEmployee(org_key=org, role=key, status="active", objectives=json.dumps(r.objectives), escalate_to=r.escalate_to, hired_by=who[:255])
        db.add(e)
    e.status = "active" if on else "paused"
    db.flush()
    for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org)):
        if a.template_key in r.templates and ((not on and a.status != "paused") or (on and a.status == "paused")):
            engine.set_agent_paused(db, org, a.id, not on, who, admin=True)
    al.audit(db, org, who, "ops_employee_" + ("active" if on else "paused"), detail=f"{r.name}")
    trigger(db, org, "employee")
    return e


# ── approvals, briefing ───────────────────────────────────────────────────────────────────────────────────────

def approvals(db: Session, org: str, ws: str = "") -> dict:
    from opsintel import workforce as wf
    labels = {k: a.label for k, a in registry.all_actions().items()}
    acts = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.status == "awaiting_approval").order_by(m.OpsAction.id)).all()
    findings = {f.id: f for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
    cases = {c.id: c for c in db.scalars(select(m.OpsCase).where(m.OpsCase.org_key == org))}
    agents = {a.id: a for a in db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org))}
    items = []
    for a in acts:
        c = cases.get(a.case_id)
        f = findings.get(c.finding_id) if c else None
        ag = agents.get(a.agent_id)
        if ws and (f.industry if f else ag.industry if ag else "") != ws:
            continue
        role = role_of_template(db, org, ag.template_key) if ag else None
        v = wf._action_view(a, labels)
        v.update({"kind": "deployment" if a.external else "automation", "problem": f.title if f else "", "finding": f.id if f else 0, "case": a.case_id,
                  "employee": role.name if role else wf.agent_name(ag)})
        items.append(v)
    hires = [x for x in employees(db, org, ws)["employees"] if x["status"] == "recommended"]
    blocked = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.status == "blocked")).all()
    perms = []
    for a in blocked:
        ag = agents.get(a.agent_id)
        if ws and ag is not None and ag.industry != ws:
            continue
        ak = registry.all_actions().get(a.action_key)
        perms.append({"action": a.id, "label": labels.get(a.action_key, a.action_key), "reason": a.reason, "permission": ak.permission if ak else ""})
    team = 0
    try:
        team = db.scalar(select(func.count()).select_from(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.status == "open")) or 0
    except Exception:                            # noqa: BLE001 (the agents' review queue is optional here)
        team = 0
    return {"actions": items, "hires": hires, "permissions": perms, "claim_reviews": team,
            "count": len(items) + len(hires) + len(perms) + (1 if team else 0)}


def briefing(db: Session, org: str, hours: int = 24, ws: str = "") -> dict:
    """Today's briefing, written from the last day's rows. Each sentence is a count of something that happened."""
    since = m.now() - dt.timedelta(hours=hours)
    labels = {k: a.label for k, a in registry.all_actions().items()}
    done = db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.status == "done", m.OpsAction.executed_at >= since)).all()
    resolved = db.scalars(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.event == "resolved",
                                                            m.OpsLifecycleEvent.created_at >= since)).all()
    new = db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.created_at >= since, m.OpsFinding.state.in_(LIVE))
                     .order_by(m.OpsFinding.score.desc())).all()
    runs = db.scalars(select(m.OpsAgentRun).where(m.OpsAgentRun.org_key == org, m.OpsAgentRun.started_at >= since)).all()
    syncs = db.scalars(select(m.OpsSyncRun).where(m.OpsSyncRun.org_key == org, m.OpsSyncRun.started_at >= since)).all()
    invs = db.scalars(select(m.OpsInvestigation).where(m.OpsInvestigation.org_key == org, m.OpsInvestigation.status.in_(("open", "needs_input", "monitoring")))).all()
    qs = db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.status == "open")).all()
    ap = approvals(db, org, ws)
    sim = any(a.simulated for a in done)
    acc, disc, inv, att = [], [], [], []
    if syncs:
        acc.append(f"Read {sum(s.created + s.updated for s in syncs):,} new or changed records, events and links in {len(syncs)} sync{'s' if len(syncs) != 1 else ''}.")
    if runs:
        acc.append(f"The Discovery Agent ran {len(runs)} cycle{'s' if len(runs) != 1 else ''}.")
    if done:
        by = Counter(labels.get(a.action_key, a.action_key) for a in done)
        acc.append("Completed " + "; ".join(f"{n} × {k}" for k, n in by.most_common(4)) + (" (SIMULATED systems)" if sim else "") + ".")
    if resolved:
        acc.append(f"{len(resolved)} problem{'s' if len(resolved) != 1 else ''} verified resolved in the records.")
    for f in new[:4]:
        disc.append(f"{f.title}" + (f" (est. ${f.impact_dollars:,.0f})" if f.impact_dollars else ""))
    state = lambda i: 'waiting on answers' if i.status == 'needs_input' else 'monitoring the outcome' if i.status == 'monitoring' else 'open'
    shown = {f.title for f in new[:4]}
    recent = sorted(invs, key=lambda x: x.updated_at or m.now(), reverse=True)
    fresh = [i for i in recent if i.title in shown]           # just listed under Discovered: say where they stand, don't list them twice
    if fresh:
        st = Counter(state(i) for i in fresh)
        inv.append(("The problem above" if len(fresh) == 1 else f"The {len(fresh)} problems above") + ": "
                   + ((("all " if len(fresh) > 1 else "") + next(iter(st))) if len(st) == 1 else "; ".join(f"{n} {k}" for k, n in st.most_common())) + ".")
    for i in [i for i in recent if i.title not in shown][:4]:
        inv.append(f"{i.title}: {state(i)}.")
    if ap["actions"]:
        att.append(f"{len(ap['actions'])} change{'s' if len(ap['actions']) != 1 else ''} waiting for approval.")
    if ap["hires"]:
        att.append(f"{len(ap['hires'])} AI employee role{'s' if len(ap['hires']) != 1 else ''} recommended by the findings.")
    if ap["claim_reviews"]:
        att.append(f"{ap['claim_reviews']} prepared claim correction{'s' if ap['claim_reviews'] != 1 else ''} waiting in Agent review.")
    if qs:
        att.append(f"{len(qs)} question{'s' if len(qs) != 1 else ''} from the Discovery Agent for your team.")
    last = db.scalar(select(func.max(m.OpsLifecycleEvent.created_at)).where(m.OpsLifecycleEvent.org_key == org))
    quiet = not (acc or disc)
    return {"hours": hours, "accomplished": acc, "discovered": disc, "investigating": inv, "attention": att, "quiet": quiet,
            "last_activity": _iso(last), "simulated": sim}
