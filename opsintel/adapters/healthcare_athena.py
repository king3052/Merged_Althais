"""athenahealth as a source for the AI employees: the clinic's claims in athenaOne, read through the athenahealth API
(athenahealth.py) into the healthcare adapter's tables, so the Discovery Agent and the AI employees work on the EMR the
clinic already uses instead of files uploaded into Althais.

    kind "athenahealth", industry "healthcare", config {"org": <ops org key>, "practice_id": "<digits>", "days": 90}

Read-only, matching what the athenahealth app was registered for ("read access to claim, charge and remittance data").
Patient identity is never read: fetch_claims(identity=False) skips the patient lookups, and the rows carry claim numbers,
codes, payers, providers, dates and dollars only, which is all the healthcare adapter whitelists anyway. Anything an
employee wants to change goes to a person in the review queue; nothing is written back to athenaOne.

Not yet: remittances (ERA/835). The claims are here; denial patterns need the remits, which come next.
"""
from __future__ import annotations

import datetime as dt
from typing import Dict, List

from opsintel import connectors as cx

KIND = "athenahealth"


def _ah():
    """athenahealth.py, imported the way the app does (emr_connect first: the two import each other)."""
    import emr_connect  # noqa: F401
    import athenahealth
    return athenahealth
DEFAULT_DAYS = 90                     # athenahealth.fetch_claims caps a pull at 90 days


def _codes(lines) -> str:
    return "|".join(l["code"] + ("-" + "-".join(m for m in l["mods"] if m) if any(l["mods"]) else "") for l in lines if l.get("code"))


STATUS = {"": "sent", "closed": "paid", "paid": "paid", "denied": "denied", "hold": "draft", "draft": "draft"}


def rows_from(claims: List[dict], stamp: str) -> List[dict]:
    """athenahealth canonical claims -> the healthcare adapter's encounters / claims rows. No patient identity."""
    out: List[dict] = []
    seen = set()
    for c in claims:
        cid = str(c.get("claim_id") or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        lines = c.get("proc_lines") or [{"code": x, "mods": [], "charge": 0.0} for x in c.get("cpt") or []]
        raw = str(c.get("status") or "").lower()
        status = next((v for k, v in STATUS.items() if k and k in raw), STATUS[""] if not raw else "sent")
        out.append({"_table": "encounters", "encounter_id": cid, "dos": c.get("dos") or "", "provider": c.get("provider") or "",
                    "payer": c.get("payer") or "", "visit_type": "", "note": "", "updated_at": stamp})
        out.append({"_table": "claims", "claim_id": cid, "encounter_id": cid, "payer": c.get("payer") or "", "codes": _codes(lines),
                    "charge": f"{float(c.get('amount') or 0):.2f}", "status": status,
                    # left empty until remittances are read: with no payer answers in the graph, a send date would make every
                    # claim look unanswered to the follow-up rule (healthcare.py, FOLLOW_UP_DAYS)
                    "submitted_at": "",
                    "updated_at": stamp})
    return out


class AthenaConnector(cx.Connector):
    """The clinic's claims in athenaOne, through the athenahealth API (read-only)."""
    kind = KIND

    def describe(self) -> dict:
        ah = _ah()
        return {"kind": self.kind, "access": "read", "simulated": False, "env": ah.env_name(),
                "practice": bool(self.config.get("practice_id")),
                "what": f"Claims in athenaOne for practice {self.config.get('practice_id') or '?'} ({ah.env_name()} environment), last {self._days()} days."}

    def _days(self) -> int:
        try:
            return max(1, min(int(self.config.get("days") or DEFAULT_DAYS), 90))
        except (TypeError, ValueError):
            return DEFAULT_DAYS

    def fetch(self, cursor: str) -> cx.Batch:
        ah = _ah()
        pid = str(self.config.get("practice_id") or "")
        if not pid.isdigit():
            raise cx.ConnectorError("This connector doesn't have an athenahealth practice ID.")
        if not ah.configured():
            raise cx.ConnectorError("athenahealth isn't switched on for this server yet (ATHENA_CLIENT_ID / ATHENA_CLIENT_SECRET).")
        try:
            claims, _notes = ah.fetch_claims(ah.Client(pid), self._days(), identity=False)
        except ah.AthenaError as e:
            raise cx.ConnectorError(str(e))
        stamp = dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
        return cx.Batch(rows=rows_from(claims, stamp), cursor="")      # ingest skips rows whose content hasn't changed

    def check(self) -> dict:
        ah = _ah()
        if not ah.configured():
            return {"ok": False, "text": "athenahealth isn't switched on for this server yet."}
        try:
            ah.get_token(force=True)
        except ah.AthenaError as e:
            return {"ok": False, "text": str(e)}
        except Exception:
            return {"ok": False, "text": "Couldn't reach athenahealth. Try again in a minute."}
        return {"ok": True, "text": f"Signed in to athenahealth ({ah.env_name()}). Reads claims for practice {self.config.get('practice_id')} (read-only)."}


cx.KINDS.setdefault(KIND, AthenaConnector)


def practice_for(db, user) -> str:
    """The practice ID this clinic connected on the Connect EMR page (athenahealth.py keeps it), or ""."""
    ah = _ah()
    from auth import _org_namespace
    _, doc = ah._load(db, _org_namespace(user))
    return str(doc.get("practice_id") or "")


def connect(db, org: str, user, practice_id: str = ""):
    """The clinic's athenaOne claims as a healthcare connector: one per clinic, created on first use, then synced and
    handed to the engine. practice_id: given here (connecting from the Ops console) or the one already saved."""
    from sqlalchemy import select
    from opsintel import engine, ingest
    from opsintel import models as m
    row = db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.kind == KIND))
    saved = str((m.unseal(row.config, {}) if row is not None else {}).get("practice_id") or "")
    pid = str(practice_id or saved or practice_for(db, user) or "").strip()
    if not pid.isdigit() or len(pid) > 12:
        raise ValueError("Enter the athenahealth practice ID as digits only.")
    if row is not None and pid != saved:          # the clinic gave a different practice: point the connector at it
        row.config = m.seal({"org": org, "practice_id": pid, "days": DEFAULT_DAYS})
        db.commit()
    if row is None:
        row = ingest.create_connector(db, org, name="athenahealth claims", kind=KIND, industry="healthcare",
                                      config={"org": org, "practice_id": pid, "days": DEFAULT_DAYS}, actor=user.email, simulated=False)
    run = ingest.sync(db, org, row, user.email)
    engine.tick(db, org)
    return row, run
