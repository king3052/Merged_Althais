"""Setting a clinic up to be watched, as one list an office manager can follow: what's done, what's next, who has joined.

Nothing here collects anything. It puts together what observation.py (the period, consent, BAA, roles) and
opsintel/observe.py (approved sites, enrollment keys, enrollments) already hold, for the page that walks through it."""
from __future__ import annotations

import datetime as dt
import re
from typing import Dict, List

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import agent_loop as al
from clinic_program import mining, observation, phi
from clinic_program.models import WorkflowEvent
from opsintel import models as om
from opsintel import observe as ob

ROLES = ("front_desk", "clinician", "biller", "coder", "manager", "other")
MAX_PEOPLE = 40


class GuideError(ValueError):
    pass


def _label(token: str) -> dict:
    d = om.unseal(token, {})
    return d if isinstance(d, dict) else {"label": str(d or "")}


def invite_text(name: str, clinic: str, link: str, days: int) -> str:
    first = (name or "").split(" ")[0]
    return (f"Hi {first},\n\n{clinic or 'We'} {'is' if clinic else 'are'} using Althais to find out which office tasks take the most time, so we can make them easier. "
            f"It's a small add-on for Chrome or Edge. It notes which screens you use and how long steps take. It never records patient names, "
            f"what you type, or your screen, and you can pause it whenever you like.\n\n"
            f"It takes about two minutes to set up:\n{link}\n\nThe link is only for you and works for {days} days.")


def add_people(db: Session, org: str, who: str, people: List[dict], server: str, clinic: str) -> List[dict]:
    """One single-use link per person, with their role, ready to send. Links are shown once and never stored readable."""
    clean = []
    for p in people or []:
        name = re.sub(r"\s+", " ", str((p or {}).get("name") or "")).strip()[:80]
        role = str((p or {}).get("role") or "")
        if not name:
            continue
        if role not in ROLES:
            raise GuideError(f"Pick a role for {name}.")
        clean.append((name, role))
    if not clean:
        raise GuideError("Add at least one person.")
    if len(clean) > MAX_PEOPLE:
        raise GuideError(f"Add up to {MAX_PEOPLE} people at a time.")
    out = []
    for name, role in clean:
        for i in db.scalars(select(om.OpsObsInvite).where(om.OpsObsInvite.org_key == org, om.OpsObsInvite.used_at.is_(None), om.OpsObsInvite.expires_at > om.now())):
            if _label(i.label).get("label") == name:
                i.expires_at = om.now()                          # a new link replaces the old one
        inv, key = ob.create_invite(db, org, name, who, server, role=role)
        link = f"{server.rstrip('/')}/observer#{key}"
        out.append({"name": name, "role": role, "link": link, "message": invite_text(name, clinic, link, ob.INVITE_DAYS), "expires_at": ob._iso(inv.expires_at)})
    al.audit(db, org, who, "program_people_invited", detail=f"{len(out)} link(s)")
    db.commit()
    return out


def on_enroll(db: Session, org: str, e, label_token: str) -> None:
    """The role chosen when the person was invited applies as soon as they join."""
    role = _label(label_token).get("role")
    if role in phi.ROLES and role != "unknown":
        observation.set_role(db, org, "Althais (invitation)", observation._ref(org, "ops", e.pid), role, commit=False)


def recognised(template: str) -> bool:
    """Whether a stored screen says which screen it was: a name, or a path word that isn't a placeholder."""
    path, _, name = template.split(":", 1)[-1].partition(" | ")
    return bool(name) or any(s and not s.startswith(":") for s in path.split("/"))


def state(db: Session, org: str) -> dict:
    p = observation.current(db, org) or observation.latest(db, org)
    pol = ob.policy(db, org)
    roles = observation.roles(db, org)
    now = om.now()
    counts: Dict[str, int] = dict(db.execute(select(WorkflowEvent.staff_ref, func.count()).where(WorkflowEvent.org_key == org).group_by(WorkflowEvent.staff_ref)).all())
    people = []
    for e in db.scalars(select(om.OpsObsEnrollment).where(om.OpsObsEnrollment.org_key == org).order_by(om.OpsObsEnrollment.id)):
        if e.status == "revoked":
            continue
        ref = observation._ref(org, "ops", e.pid)
        quiet = e.last_seen_at is None or now - e.last_seen_at > dt.timedelta(days=2)
        steps = counts.get(ref, 0)
        st = "paused" if e.status == "paused" else "quiet" if quiet else "on" if steps else "joined"
        people.append({"id": e.id, "name": _label(e.label).get("label") or e.pid, "role": roles.get(ref, "unknown"), "staff_ref": ref, "state": st,
                       "paused_by": e.paused_by, "last_seen_at": ob._iso(e.last_seen_at), "steps": steps, "old": _older(e.client_version)})
    invited = [{"id": i.id, "name": _label(i.label).get("label", ""), "role": _label(i.label).get("role", ""), "state": "invited", "expires_at": ob._iso(i.expires_at)}
               for i in db.scalars(select(om.OpsObsInvite).where(om.OpsObsInvite.org_key == org, om.OpsObsInvite.used_at.is_(None), om.OpsObsInvite.expires_at > now)
                                   .order_by(om.OpsObsInvite.id))]
    apps: Dict[str, List[int]] = {}
    for tpl, n in db.execute(select(WorkflowEvent.screen_template, func.count()).where(WorkflowEvent.org_key == org).group_by(WorkflowEvent.screen_template)):
        a = apps.setdefault(tpl.split(":", 1)[0], [0, 0])
        a[0] += n
        a[1] += n if recognised(tpl) else 0
    sites = [dict(s, steps=apps.get(observation._app(s["app"]), [0, 0])[0],
                  recognised=(round(apps[observation._app(s["app"])][1] / apps[observation._app(s["app"])][0], 2) if apps.get(observation._app(s["app"]), [0])[0] >= 50 else None))
             for s in ob.sites_of(pol)]
    v = observation.view(p) if p is not None and p.status != "complete" else None
    done = {"start": v is not None, "consent": bool(v and v["consent"]["recorded"]), "baa": bool(v and (v["baa_confirmed"] or v["test_mode"])),
            "sites": bool(sites), "people": bool(people or invited), "watching": bool(v and v["status"] == "active")}
    evs = observation.events(db, org) if sum(counts.values()) and sum(counts.values()) < 400_000 else []
    prog = None
    if v:
        total = (dt.date.fromisoformat(v["end_date"]) - dt.date.fromisoformat(v["start_date"])).days + 1
        day = (dt.datetime.utcnow().date() - dt.date.fromisoformat(v["start_date"])).days + 1
        prog = {"day": max(0, min(day, total)), "of": total, "days_with_work": mining.observed_days(evs) if evs else 0}
    order = ("start", "consent", "baa", "sites", "people", "watching")
    return {"done": done, "next": next((k for k in order if not done[k]), ""), "sites": sites, "people": people, "invited": invited, "progress": prog,
            "steps": sum(counts.values()), "roles": [r for r in ROLES], "store_url": store_url()}


def _older(version: str) -> bool:
    """Whether someone's add-on is behind the one Althais hands out now (installed by hand, it doesn't update itself)."""
    import json
    import os
    try:
        with open(os.path.join(ob_ext(), "manifest.json")) as f:
            now = json.load(f)["version"]
        return tuple(int(x) for x in version.split(".")) < tuple(int(x) for x in now.split("."))
    except (OSError, ValueError, KeyError):
        return False


def ob_ext() -> str:
    from opsintel import observe_api
    return observe_api.EXT_DIR


def store_url() -> str:
    import os
    u = os.environ.get("OBSERVER_STORE_URL", "").strip()
    return u if u.startswith("https://") else ""


def set_sites(db: Session, org: str, who: str, sites: List[dict]) -> List[dict]:
    """Approve the web addresses to watch. Whatever someone pastes (a full link with a patient in it) is cut to the site."""
    pol = ob.policy(db, org)
    keep = ob.sites_of(pol)
    have = {s["match"] for s in keep}
    for s in sites or []:
        raw, app = str((s or {}).get("match") or "").strip(), str((s or {}).get("app") or "").strip()
        m = ob._norm_match(raw)
        if not m or "." not in m.split("/")[0].split(":")[0] and not m.startswith("localhost"):
            raise GuideError(f"“{raw[:60]}” doesn't look like a web address. Copy it from the browser's address bar.")
        m = m.split("/")[0]                                       # the whole site: a pasted deep link would approve one page
        if m not in have:
            keep.append({"match": m, "app": app or m})
            have.add(m)
    ob.update_policy(db, org, {"sites": keep}, who)
    db.commit()
    return ob.sites_of(ob.policy(db, org))

