"""What the AI suggested, what the biller actually sent, and what the payer did with it: the data that tells Althais
how good its coding really is, and the training set for tuning a model later.

  1. suggested   main._claim_auto_work records the codes the AI built, with the note de-identified (deid.py) and
                 sealed (crypto_box, purpose "training"). The note itself is matched later only by its SHA-256 hash.
  2. final       when the claim is saved as Submitted or sent (main.api_save_claim, billing_activation.claims_transmit),
                 the codes that went out are attached, and the difference (codes added, removed, modifiers changed)
                 is recorded: each difference is a correction by a person who knows the clinic.
  3. outcome     when a payment file answers that claim (lost_money / monitor -> record_outcomes), whether it was paid,
                 denied or partly paid, with the reason codes.

An example with a correction and a paid outcome is the strongest training signal there is: a coder's fix that the payer
accepted. No scribe or coding tool that never sees the 835 has it. Admins see the numbers at
GET /api/admin/coding-feedback, and can export the finished examples (de-identified) at
GET /api/admin/coding-feedback/export when there are enough to measure or tune with.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Iterable, List, Optional

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy import DateTime, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from auth import Base, SessionLocal, engine, require_admin

router = APIRouter()
PURPOSE, ENV = "training", "PHI_ENC_KEY"
MATCH_DAYS = 45


class CodingExample(Base):
    __tablename__ = "coding_examples"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    note_hash: Mapped[str] = mapped_column(String(64), index=True)
    claim_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    payer: Mapped[str] = mapped_column(String(128), default="")
    suggested: Mapped[str] = mapped_column(Text, default="[]")       # codes only: code, type, modifier, units
    final: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    edits: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # {"added": [...], "removed": [...], "modifiers": [...]}
    sealed_note: Mapped[str] = mapped_column(Text, default="")        # de-identified note, encrypted
    rules: Mapped[str] = mapped_column(Text, default="[]")            # which deterministic rules fired (claim_rules audit)
    outcome: Mapped[str] = mapped_column(String(16), default="")      # "" | paid | partial | denied
    outcome_detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime)
    finalized_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    outcome_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


Base.metadata.create_all(engine, tables=[CodingExample.__table__])


def _now() -> dt.datetime:
    return dt.datetime.utcnow().replace(microsecond=0)


def note_hash(note: str) -> str:
    return hashlib.sha256(" ".join((note or "").split()).encode()).hexdigest()


def _slim(codes) -> List[dict]:
    out = []
    for c in codes or []:
        if not isinstance(c, dict) or not c.get("code"):
            continue
        out.append({"code": str(c.get("code")).strip().upper(), "type": str(c.get("type") or "").upper()[:8],
                    "modifier": " ".join(sorted(str(c.get("modifier") or c.get("modifiers") or "").replace(",", " ").upper().split())),
                    "units": c.get("units") or 1})
    return out


def diff(suggested: List[dict], final: List[dict]) -> dict:
    s = {c["code"]: c for c in _slim(suggested)}
    f = {c["code"]: c for c in _slim(final)}
    return {"added": sorted(set(f) - set(s)), "removed": sorted(set(s) - set(f)),
            "modifiers": sorted(f"{k}: {s[k]['modifier'] or '-'} -> {f[k]['modifier'] or '-'}" for k in set(s) & set(f)
                                if s[k]["modifier"] != f[k]["modifier"])}


def record_suggestion(db, org: Optional[str], note: str, deid_note: str, codes, payer: str = "", rules=None) -> Optional[int]:
    """Called when the AI builds a claim. Never raises: logging must not break coding."""
    if not org or not (note or "").strip():
        return None
    try:
        import crypto_box
        row = CodingExample(org_key=org, note_hash=note_hash(note), payer=(payer or "")[:128], suggested=json.dumps(_slim(codes)),
                            sealed_note=crypto_box.seal_text(deid_note or "", PURPOSE, ENV),
                            rules=json.dumps([r.get("rule") for r in (rules or []) if isinstance(r, dict)]), created_at=_now())
        db.add(row)
        db.commit()
        return row.id
    except Exception as e:
        db.rollback()
        print(f"[feedback] suggestion not recorded: {type(e).__name__}", flush=True)
        return None


def record_final(db, orgs: Iterable[str], claim_id: str, note: str, codes) -> Optional[int]:
    """Called when a claim is submitted: attach the codes that went out to the AI's suggestion for the same note."""
    if not (note or "").strip() or not codes:
        return None
    try:
        since = _now() - dt.timedelta(days=MATCH_DAYS)
        row = db.scalars(select(CodingExample).where(CodingExample.org_key.in_([o for o in orgs if o]), CodingExample.note_hash == note_hash(note),
                                                     CodingExample.created_at >= since).order_by(CodingExample.created_at.desc())).first()
        if row is None:
            return None
        row.final = json.dumps(_slim(codes))
        row.edits = json.dumps(diff(json.loads(row.suggested or "[]"), codes))
        row.claim_id = (claim_id or "")[:64]
        row.finalized_at = _now()
        return row.id
    except Exception as e:
        print(f"[feedback] final codes not recorded: {type(e).__name__}", flush=True)
        return None


def record_outcomes(db, org: str, analysis) -> int:
    """Called after a payment file is read: mark each submitted example the payer answered."""
    remits = getattr(analysis, "remits", None) or []
    by_claim = {}
    for r in remits:
        if r.claim_id:
            by_claim.setdefault(r.claim_id, []).append(r)
    if not by_claim:
        return 0
    n = 0
    try:
        rows = db.scalars(select(CodingExample).where(CodingExample.claim_id.in_(list(by_claim)), CodingExample.finalized_at.is_not(None))).all()
        for row in rows:
            rs = by_claim[row.claim_id]
            paid = sum(r.paid for r in rs)
            charge = sum(r.charge for r in rs) or 0.0
            denied = all(r.status == "4" or r.paid <= 0 for r in rs)
            reasons = sorted({f"{a.group}-{a.carc}" for r in rs for ln in r.lines for a in ln.adjustments
                              if a.group in ("CO", "OA", "PI") and a.carc not in ("45", "253")})
            denied_lines = sorted({ln.code for r in rs for ln in r.lines if ln.paid <= 0 and ln.charge > 0})
            row.outcome = "denied" if denied else ("partial" if denied_lines or reasons else "paid")
            row.outcome_detail = json.dumps({"paid": round(paid, 2), "charge": round(charge, 2), "reasons": reasons, "deniedLines": denied_lines})
            row.outcome_at = _now()
            n += 1
    except Exception as e:
        print(f"[feedback] outcomes not recorded: {type(e).__name__}", flush=True)
    return n


def stats(db) -> dict:
    rows = db.scalars(select(CodingExample)).all()
    final = [r for r in rows if r.final is not None]
    edited = [r for r in final if any(json.loads(r.edits or "{}").get(k) for k in ("added", "removed", "modifiers"))]
    added, removed = {}, {}
    for r in edited:
        e = json.loads(r.edits)
        for c in e.get("added", []):
            added[c] = added.get(c, 0) + 1
        for c in e.get("removed", []):
            removed[c] = removed.get(c, 0) + 1
    out = {k: sum(1 for r in final if r.outcome == k) for k in ("paid", "partial", "denied")}
    return {"suggestions": len(rows), "submitted": len(final), "corrected": len(edited),
            "acceptedAsIs": len(final) - len(edited), "withOutcome": sum(out.values()), "outcomes": out,
            "correctedAndPaid": sum(1 for r in edited if r.outcome == "paid"),
            "mostAdded": sorted(added.items(), key=lambda x: -x[1])[:10], "mostRemoved": sorted(removed.items(), key=lambda x: -x[1])[:10],
            "readyToTrain": sum(1 for r in final if r.outcome)}


@router.get("/api/admin/coding-feedback")
def admin_stats(_: bool = Depends(require_admin)):
    with SessionLocal() as db:
        return stats(db)


@router.get("/api/admin/coding-feedback/export")
def admin_export(_: bool = Depends(require_admin)):
    """Finished examples as JSON lines: de-identified note, AI codes, final codes, corrections, payer outcome.
    No names, dates of birth, member IDs or claim numbers. Still treat the file as confidential."""
    import crypto_box
    lines = []
    with SessionLocal() as db:
        for r in db.scalars(select(CodingExample).where(CodingExample.final.is_not(None))).all():
            try:
                note = crypto_box.open_text(r.sealed_note, PURPOSE, ENV) if r.sealed_note else ""
            except Exception:
                continue
            lines.append(json.dumps({"note": note, "payer": r.payer, "suggested": json.loads(r.suggested or "[]"),
                                     "final": json.loads(r.final or "[]"), "edits": json.loads(r.edits or "{}"),
                                     "rules": json.loads(r.rules or "[]"), "outcome": r.outcome,
                                     "outcomeDetail": json.loads(r.outcome_detail or "{}") if r.outcome_detail else None}))
    return Response("\n".join(lines) + ("\n" if lines else ""), media_type="application/x-ndjson",
                    headers={"Content-Disposition": "attachment; filename=althais-coding-examples.jsonl"})
