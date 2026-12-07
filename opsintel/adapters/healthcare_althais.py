"""The clinic's own files in Althais, as a connector: the 837 claims and 835 payments it uploaded (or Althais pulled for
it), read into the healthcare adapter's tables so discovery runs on the clinic's real billing instead of a demo export.

    kind "althais", industry "healthcare", config {"org": <org_key>}

Read-only, like every connector: it opens the clinic's kept files (monitor.PaymentFile, encrypted) inside that clinic's
own row-level-security scope and parses them with lost_money. It saves nothing, opens no Recovery cases, sends nothing.
Patient names and member IDs never leave this module: the rows carry claim numbers, codes, payers, providers, dates and
dollars, which is all the healthcare adapter whitelists anyway.

It is also the one connector with a write path, and that path doesn't write here: a corrected claim for one of these
claims goes to the agents' review queue (opsintel/adapters/healthcare_claims.py), where a biller approves it and agent_loop sends it.
"""
from __future__ import annotations

import datetime as dt
from typing import Dict, List

from opsintel import connectors as cx

KIND = "althais"
WINDOW_DAYS = 200                     # the same window the Lost Money analysis reads (monitor.WINDOW_DAYS)


def _codes(lines) -> str:
    return "|".join(l.code + ("-" + "-".join(m for m in l.mods if m) if any(l.mods) else "") for l in lines if l.code)


def rows_from(claims, remits, sent_at: Dict[str, str], stamp: str) -> List[dict]:
    """lost_money claims and remits -> the healthcare adapter's encounters / claims / remits rows. No patient identity."""
    import lost_money as lm
    out: List[dict] = []
    seen = set()
    for c in claims:
        cid = (c.claim_id or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        out.append({"_table": "encounters", "encounter_id": cid, "dos": c.dos or "", "provider": c.provider or "", "payer": c.payer or "",
                    "visit_type": "", "note": "", "updated_at": stamp})
        out.append({"_table": "claims", "claim_id": cid, "encounter_id": cid, "payer": c.payer or "", "codes": _codes(c.lines),
                    "charge": f"{c.charge or sum(l.charge for l in c.lines):.2f}", "status": "sent", "submitted_at": sent_at.get(cid, ""),
                    "updated_at": stamp})
    for r in remits:
        if r.reversed or not r.claim_id:
            continue
        for i, l in enumerate(r.lines):
            carc = lm._denial_carc(l.adjustments) if (l.paid or 0) <= 0 else ""
            group = next((a.group for a in l.adjustments if a.carc == carc), "") if carc else ""
            out.append({"_table": "remits", "remit_id": f"{r.payer_claim_id or r.claim_id}:{r.date or ''}:{i}", "claim_id": r.claim_id,
                        "code": l.code, "modifiers": "-".join(m for m in l.mods if m), "billed": f"{l.charge:.2f}", "paid": f"{l.paid:.2f}",
                        "carc": carc or "", "group": group, "paid_at": r.date or "", "updated_at": stamp})
    return out


def _file_date(text: str) -> str:
    """The date an 837 file was made (its GS04 functional group date), as YYYY-MM-DD, or ""."""
    import re
    m = re.search(r"GS.HC.[^~\n]*?.[^~\n]*?.(\d{8}).", text[:3000])
    if not m:
        return ""
    d = m.group(1)
    try:
        return dt.date(int(d[:4]), int(d[4:6]), int(d[6:])).isoformat()
    except ValueError:
        return ""


def clinic_rows(org: str, now: dt.datetime = None) -> List[dict]:
    """Read the clinic's kept files (last WINDOW_DAYS) inside its own scope and turn them into rows."""
    import agent_loop as al
    import crypto_box
    import lost_money as lm
    import monitor
    from sqlalchemy import select
    now = now or dt.datetime.utcnow()
    since = now - dt.timedelta(days=WINDOW_DAYS)
    ds = lm.Dataset()
    sent_at: Dict[str, str] = {}
    with al.tenant(org) as db:
        files = db.scalars(select(monitor.PaymentFile).where(monitor.PaymentFile.org_key == org, monitor.PaymentFile.received_at >= since)
                           .order_by(monitor.PaymentFile.id)).all()
        for f in files:
            try:
                text = crypto_box.open_text(f.sealed, "payfile", "PHI_ENC_KEY")
            except Exception:
                continue
            before = {c.claim_id for c in ds.claims}
            ds.add(f.name or f"file-{f.id}", text.encode())
            if f.kind in ("837", "csv"):            # when the claim went out: the 837's own date (GS04), else when Althais got it
                made = _file_date(text) if f.kind == "837" else ""
                for c in ds.claims:
                    if c.claim_id not in before:
                        sent_at.setdefault(c.claim_id, made or f.received_at.date().isoformat())
    return rows_from(ds.claims, ds.remits, sent_at, now.strftime("%Y-%m-%dT%H:%M:%S"))


class AlthaisConnector(cx.Connector):
    """The clinic's own claim and payment files in Althais."""
    kind = KIND

    def describe(self) -> dict:
        return {"kind": self.kind, "org": bool(self.config.get("org")), "simulated": False,
                "what": "The 837 claim and 835 payment files this clinic keeps in Althais (last 200 days)."}

    def fetch(self, cursor: str) -> cx.Batch:
        org = str(self.config.get("org") or "")
        if not org:
            raise cx.ConnectorError("This connector doesn't say which clinic's files it reads.")
        return cx.Batch(rows=clinic_rows(org), cursor="")      # ingest skips rows whose content hasn't changed

    def check(self) -> dict:
        return {"ok": bool(self.config.get("org")), "text": "Reads this clinic's claim and payment files in Althais (read-only)."}


cx.KINDS.setdefault(KIND, AlthaisConnector)


def connect(db, org: str, actor: str):
    """The clinic's Althais files as a healthcare connector: one per clinic, created on first use, then synced."""
    from sqlalchemy import select
    from opsintel import ingest
    from opsintel import models as m
    row = db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org, m.OpsConnector.kind == KIND))
    if row is None:
        row = ingest.create_connector(db, org, name="Claims and payments in Althais", kind=KIND, industry="healthcare",
                                      config={"org": org}, actor=actor, simulated=False)
    run = ingest.sync(db, org, row, actor)
    return row, run
