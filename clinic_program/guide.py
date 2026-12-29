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
import vendor_blocks
from clinic_program import observation, phi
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


FROM_ACCOUNT = {"front_desk": "front_desk", "provider": "clinician", "biller": "biller", "admin": "manager"}      # a sign-in role -> the job role


def staff(db: Session, org: str, already: List[str]) -> List[dict]:
    """Who can be picked: everyone at the clinic with an Althais sign-in or on its Staff page, who hasn't got a link and isn't taking
    part. Anyone else is typed in."""
    import auth
    import staff_onboarding
    had = {n.strip().lower() for n in already}
    out, seen = [], {}
    rows = [u for u in db.scalars(select(auth.User).where(func.trim(auth.User.organization) == org, auth.User.active == 1).order_by(func.lower(auth.User.full_name)))]
    for u in rows:
        n = re.sub(r"\s+", " ", u.full_name or "").strip()[:80] or u.email
        seen[n.lower()] = seen.get(n.lower(), 0) + 1
        out.append((n, u))
    names = [(n if seen[n.lower()] == 1 else f"{n} ({u.email})"[:80], u) for n, u in out]                    # two people with one name
    got = [{"name": n, "role": FROM_ACCOUNT.get(u.role or "admin", "other")} for n, u in names]
    emails = {(u.email or "").lower() for _, u in out}
    for p in staff_onboarding.load_staff(db, org)[1]["people"]:
        n = re.sub(r"\s+", " ", str(p.get("name") or "")).strip()[:80]
        if n and n.lower() not in seen and str(p.get("email") or "").lower() not in emails and not p.get("archived"):
            seen[n.lower()] = 1
            got.append({"name": n, "role": _job(str(p.get("role") or ""))})
    return sorted((x for x in got if x["name"].lower() not in had), key=lambda x: x["name"].lower())


def _job(title: str) -> str:
    """The job role for a title on the Staff page."""
    t = title.lower()
    for words, role in ((("front", "reception", "scheduler"), "front_desk"), (("biller", "billing"), "biller"), (("coder", "coding"), "coder"),
                        (("manager", "administrator"), "manager"), (("physician", "nurse", "np", "pa", "medical assistant", "provider", "doctor"), "clinician")):
        if any(re.search(rf"\b{w}", t) if len(w) > 2 else re.search(rf"\b{w}\b", t) for w in words):
            return role
    return "other"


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
        seen = e.last_seen_at or e.consent_at
        quiet = seen is None or now - seen > dt.timedelta(days=2)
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
    prog = None
    if v:
        total = (dt.date.fromisoformat(v["end_date"]) - dt.date.fromisoformat(v["start_date"])).days + 1
        day = (dt.datetime.utcnow().date() - dt.date.fromisoformat(v["start_date"])).days + 1
        prog = {"day": max(0, min(day, total)), "of": total}
    order = ("start", "consent", "baa", "sites", "people", "watching")
    return {"done": done, "next": next((k for k in order if not done[k]), ""), "sites": sites, "people": people, "invited": invited, "progress": prog,
            "steps": sum(counts.values()), "roles": [r for r in ROLES], "store_url": store_url(),
            "staff": staff(db, org, [p["name"] for p in people + invited])}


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
        if vendor_blocks.blocked(m):
            raise GuideError(vendor_blocks.why(vendor_blocks.blocked(m)))
        m = m.split("/")[0]                                       # the whole site: a pasted deep link would approve one page
        if m not in have:
            keep.append({"match": m, "app": app or m})
            have.add(m)
    ob.update_policy(db, org, {"sites": keep}, who)
    db.commit()
    return ob.sites_of(ob.policy(db, org))

