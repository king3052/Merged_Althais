"""What the program does by itself, hourly (main.py's background loop calls run_due()):

    ends a period on time   the clinic agreed to certain dates. After the last one, discovery runs once more, the period is
                            completed, and the extension is told to stop. Nothing keeps collecting because nobody clicked.
    runs discovery nightly  while a period is recording and new steps arrived, so findings are there without anyone asking.
    deletes old steps       observed steps past the clinic's retention, in both tables (opsintel/observe.py, workflow_events).

Each clinic is worked on in its own session, pinned to it (row-level security on Postgres)."""
from __future__ import annotations

import datetime as dt
from typing import List, Optional

from sqlalchemy import delete, func, select

import agent_loop as al
from clinic_program import findings, observation
from clinic_program.models import WorkflowEvent
from opsintel import observe as ob

WHO = "Althais (scheduled)"
EVERY_H = 20                          # at most about once a day per clinic
LATE = dt.timedelta(days=3)           # how late a step may arrive and still set off a nightly run


def orgs() -> List[str]:
    """Every clinic with an account (the program's own tables can't be listed across clinics under row-level security)."""
    import auth
    import billing_activation as ba
    with auth.SessionLocal() as db:
        return sorted({o for o in (ba.org_of(u) for u in db.scalars(select(auth.User).where(auth.User.active == 1))) if o})


def _last_run(db, org: str) -> Optional[dt.datetime]:
    return db.scalar(select(func.max(al.AgentAudit.at)).where(al.AgentAudit.org_key == org, al.AgentAudit.action == "program_discovery_run"))


def one(db, org: str, now: Optional[dt.datetime] = None) -> List[str]:
    now = now or dt.datetime.utcnow()
    did: List[str] = []
    p = observation.current(db, org)
    if p is not None and p.status in ("active", "paused"):
        newest = db.scalar(select(func.max(WorkflowEvent.ts)).where(WorkflowEvent.org_key == org))
        last = _last_run(db, org)
        over = observation.is_over(p, now)
        # A laptop that was offline sends its steps late, so steps from just before the last run still count as new,
        # and the last run of a period always happens.
        since = None if last is None else int((last - LATE).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        fresh = newest is not None and (over or since is None or newest > since)
        if fresh and (over or last is None or now - last >= dt.timedelta(hours=EVERY_H)):
            findings.run_discovery(db, org, WHO)
            did.append("discovery")
        if over:
            observation.set_status(db, org, WHO, "complete")
            did.append("completed")
    pol = ob.policy(db, org, create=False)
    if pol is not None:
        n = ob.purge(db, org)
        cut = int((now - dt.timedelta(days=pol.retention_days)).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        n += db.execute(delete(WorkflowEvent).where(WorkflowEvent.org_key == org, WorkflowEvent.ts < cut)).rowcount or 0
        if n:
            al.audit(db, org, WHO, "program_retention", detail=f"{n} observed steps older than {pol.retention_days} days deleted")
            did.append("purged")
    db.commit()
    return did


def run_due(now: Optional[dt.datetime] = None) -> int:
    n = 0
    for o in orgs():
        try:
            with al.tenant(o) as db:
                n += bool(one(db, o, now))
        except Exception as e:                       # noqa: BLE001  one clinic's trouble never stops the others
            print(f"[program upkeep] {type(e).__name__}", flush=True)
    return n
