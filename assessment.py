"""
assessment.py: the Clinic Revenue Assessment. A free, shareable report built from 90 days of a clinic's claim files (837P)
and payment files (835), on top of the Lost Money Report's findings engine (lost_money.py).

It keeps two kinds of number apart, on purpose, and never adds one to the other:

  Section A  Verified revenue opportunities. Every dollar comes from the payer's own payment files: a denial the payer
             sent, a claim the payer never answered, a line the payer pays this clinic elsewhere but that is missing, or a
             line paid below what the same payer paid the clinic for the same code. Each kind carries its claim count,
             dollars, the soonest deadline and how we know. Two totals: what is recoverable now, and what the same leaks
             cost per year if nothing changes. Those two are never added.
  Chart review  The visit-level pattern (level 3 share against the urgent care benchmark). Undercoding can't be verified
             from claim files, only from the notes, so it carries no dollars here: it's a pattern worth a coder's review.
  Section B  Estimated staff time: checking insurance before visits, reworking denials, chasing authorizations. Counts come
             from the files (visits, denials, authorization denials); minutes per task and the hourly cost are assumptions
             the clinic can edit. Labelled as an estimate everywhere it appears.

No AI is used anywhere in the assessment, so it never sends a byte to a model endpoint. Each assessment is kept as a
snapshot (encrypted, row-level security per clinic) so it can be shared, printed and later compared with what Althais
actually recovered.

Pages:
  /assessment               billers and admins: past assessments, upload files, or try the made-up sample
  /assessment/{id}          the full assessment, with example claims (CPT codes on screen: behind the CPT notice)
  /a/{token}                a share link: the summary only (no claims, no patients, no codes), expires, revocable
  /sample-assessment        the made-up sample clinic's summary, for anyone (pitches, the website)
The PDF is the same page printed ("Save as PDF" in the browser's print dialog): print styles lay it out on Letter pages.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import secrets
from collections import Counter
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import DateTime, Integer, String, Text, select, text
from sqlalchemy.orm import Mapped, mapped_column

import crypto_box
import lost_money as lm
import tenancy
from auth import Base, SessionLocal, current_user, engine, get_db

router = APIRouter()

METHOD_VERSION = "assessment-v1"
BASES = {"synthetic": "Made-up data", "de_identified": "De-identified data", "real": "Clinic data (BAA signed)"}

# What each kind of finding is, in Section A. Only counted findings of high or medium confidence are in Section A.
KINDS = [
    ("denial", "preventable_denial", "Denials you can still fix or appeal",
     "Each is a denial on the payer's own payment file (835), with the reason code and a fix that reason allows. "
     "Dollars: what this payer usually pays you for the same service."),
    ("no_response", "unanswered_claim", "Claims the payer never answered",
     "Sent, with no payment or denial back after 45 days or more, and no answer under another claim number for the same "
     "patient and date. Dollars: what this payer usually pays you for those services."),
    ("missed", "missed_charge", "Charges that were never billed",
     "The claim shows the service was done, or this payer pays you this add-on on other visits, but the line is missing. "
     "Dollars: what this payer pays you for that line."),
    ("underpaid", "underpayment", "Lines paid below the payer's own rate",
     "Paid below what the same payer paid you for the same service on other claims, which are cited as evidence."),
]
ACTIONS = {
    "denial": "Correct and resend, or appeal, each claim before its deadline",
    "no_response": "Check claim status with the payer and resend before the filing limit",
    "missed": "Send corrected claims with the missing lines, then fix the charge template",
    "underpaid": "Ask the payer to reprocess each line at its usual rate",
}

# Section B. Coverage and authorization denials, by the payer's reason code (CARC).
COVERAGE_CARC = {"22", "26", "27", "31", "109", "140", "177", "200", "204"}
AUTH_CARC = {"15", "197", "198"}
DEFAULTS = {"eligibility_minutes": 5, "denial_minutes": 15, "auth_minutes": 20, "hourly_cost": 25}
LIMITS = {"eligibility_minutes": (0, 60), "denial_minutes": (0, 120), "auth_minutes": (0, 240), "hourly_cost": (0, 200)}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Building an assessment from the Lost Money Report's analysis
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

# Denial root causes: the payer's reason code (CARC) decides the cause. The fix comes from the Lost Money Report's playbook.
CAUSES = {
    "auth": ("Prior authorization", "Get the authorization number before the visit, and on the claim; ask for a retro-authorization for these"),
    "eligibility": ("Eligibility and coverage", "Check coverage electronically on the day of the visit and confirm the member ID and the primary payer"),
    "cob": ("Coordination of benefits", "Ask the patient about other insurance at check-in, and bill the primary payer first"),
    "bundle": ("Modifiers and bundling", "Fix the charge template: modifier 25 on a visit billed with a procedure, 59/XU on a separate procedure"),
    "records": ("Documentation and medical necessity", "Send the note with the appeal; make sure the diagnosis on the claim supports the service"),
    "fix": ("Claim data errors", "Catch these before the claim goes out: Althais checks every claim against the payer's rules"),
    "noncovered": ("Not covered by the plan", "Check benefits before the service, and have the patient sign a waiver when it isn't covered"),
    "duplicate": ("Duplicates", "Check status before resending; use modifier 76/77/59 when it was a separate service"),
    "timely": ("Filed too late", "Send claims within days of the visit and keep the clearinghouse acceptance reports"),
    "other": ("Other reasons", "Read the payer's remark on each one"),
}


def _cause_of(carc: str) -> str:
    if carc in ("4", "182"):
        return "bundle"
    if carc in ("22", "23"):
        return "cob"
    kind = lm.CARC_KIND.get(carc, "")
    return {"coverage": "eligibility"}.get(kind, kind) if kind in CAUSES or kind == "coverage" else "other"


def denial_causes(a: lm.Analysis, top: int = 5) -> dict:
    """Why this clinic's claims get denied, grouped by cause, ranked by dollars at stake. A diagnosis, not money found:
    the denials still worth fixing are already in Section A."""
    groups: Dict[str, dict] = {}
    seen_claims: Dict[str, set] = {}
    for r in a.remits:
        for l in r.lines:
            if not lm._denied(l):
                continue
            carc = lm._denial_carc(l.adjustments) or ""
            cause = _cause_of(carc)
            value = a.expected(r.payer, l)[0] or l.charge
            g = groups.setdefault(cause, {"cause": cause, "title": CAUSES[cause][0], "fix": CAUSES[cause][1], "lines": 0,
                                          "dollars": 0.0, "payers": Counter(), "clusters": {}})
            seen_claims.setdefault(cause, set()).add((r.claim_id, (r.payer or "").upper()))
            g["lines"] += 1
            g["dollars"] += value
            g["payers"][r.payer or "unknown"] += 1
            mods = ",".join(l.mods)
            k = (r.payer or "", l.code, carc, mods)
            c = g["clusters"].setdefault(k, {"payer": r.payer or "", "code": l.code, "carc": carc, "mods": mods, "count": 0, "dollars": 0.0})
            c["count"] += 1
            c["dollars"] += value
    total = sum(g["dollars"] for g in groups.values()) or 1
    out = []
    for cause, g in groups.items():
        clusters = sorted(g["clusters"].values(), key=lambda c: (-c["dollars"], -c["count"]))[:3]
        for c in clusters:
            c["dollars"] = round(c["dollars"], 2)
            c["prevent"] = lm._rule_text(c["payer"], c["code"], c["carc"], c["mods"])
            c["reason"] = lm.CARC.get(c["carc"], "")
        out.append({"cause": cause, "title": g["title"], "fix": g["fix"], "claims": len(seen_claims[cause]), "lines": g["lines"],
                    "dollars": round(g["dollars"], 2), "share": round(g["dollars"] / total, 3),
                    "payers": [{"payer": p, "count": n} for p, n in g["payers"].most_common(3)], "clusters": clusters})
    out.sort(key=lambda x: (-x["dollars"], -x["claims"]))
    return {"total_dollars": round(sum(x["dollars"] for x in out), 2), "denied_claims": sum(x["claims"] for x in out),
            "causes": out[:top], "more": max(0, len(out) - top)}


def _counts(a: lm.Analysis) -> dict:
    """What Section B is driven by: visits, and claims the payers denied (by reason group)."""
    denied: Dict[Tuple[str, str], str] = {}
    for r in a.remits:
        for l in r.lines:
            if lm._denied(l):
                denied.setdefault((r.claim_id, (r.payer or "").upper()), lm._denial_carc(l.adjustments) or "")
    carcs = Counter(denied.values())
    return {
        "visits": len({cid for cid, *_ in a._visits()}),
        "denied_claims": len(denied),
        "coverage_denials": sum(n for c, n in carcs.items() if c in COVERAGE_CARC),
        "auth_denials": sum(n for c, n in carcs.items() if c in AUTH_CARC),
        "days": a.span_days,
    }


def assumptions_from(raw: Optional[dict]) -> dict:
    out = dict(DEFAULTS)
    for k, (lo, hi) in LIMITS.items():
        try:
            v = float((raw or {}).get(k, out[k]))
        except (TypeError, ValueError):
            continue
        out[k] = min(max(v, lo), hi)
    return out


def section_b(counts: dict, assumptions: dict) -> dict:
    """Estimated staff time. Every line shows its arithmetic; nothing here is added to Section A."""
    weeks = max(counts.get("days") or 0, 1) / 7
    a = assumptions_from(assumptions)
    rows = [
        ("eligibility", "Checking insurance before visits", counts["visits"], "visits", a["eligibility_minutes"],
         "Every visit needs coverage checked. Althais checks it electronically before the visit."),
        ("denial_rework", "Reworking denied claims", counts["denied_claims"], "denied claims", a["denial_minutes"],
         f"Includes {counts['coverage_denials']} coverage and {counts['auth_denials']} authorization denials. "
         "Althais drafts the fix for each one; a person approves it."),
        ("prior_auth", "Chasing missing authorizations", counts["auth_denials"], "authorization denials", a["auth_minutes"],
         "Extra time on top of the rework above (calling the payer for a retro-authorization). Not counted twice."),
    ]
    items, total_h = [], 0.0
    for kind, title, n, unit, mins, note in rows:
        hours = n * mins / 60
        per_week = hours / weeks
        total_h += per_week
        items.append({"kind": kind, "title": title, "count": n, "unit": unit, "minutes_each": mins,
                      "hours_per_week": round(per_week, 1), "cost_per_year": round(per_week * 52 * a["hourly_cost"]),
                      "arithmetic": f"{n} {unit} × {mins:g} min = {hours:,.1f} hours in {counts.get('days')} days",
                      "note": note})
    return {"label": "Estimate", "assumptions": a, "items": items, "hours_per_week": round(total_h, 1),
            "cost_per_year": round(total_h * 52 * a["hourly_cost"])}


def build(a: lm.Analysis, clinic: str = "", data_basis: str = "synthetic", assumptions: Optional[dict] = None,
          digests: Optional[List[str]] = None) -> dict:
    s = a.summary()
    factor = 365 / a.span_days if a.span_days else 0
    verified = [f for f in a.findings if f.counted and f.confidence in ("high", "medium")]
    opps = []
    for cat, kind, title, how in KINDS:
        fs = [f for f in verified if f.category == cat]
        if not fs:
            continue
        dollars = round(sum(f.dollars for f in fs), 2)
        soon = [f for f in fs if f.days_left is not None and f.days_left >= 0]
        first = min(soon, key=lambda f: f.days_left) if soon else None
        opps.append({
            "kind": kind, "category": cat, "title": title, "how_we_know": how, "action": ACTIONS[cat],
            "claims": len({f.claim_id or f.payer_claim_id or i for i, f in enumerate(fs)}), "items": len(fs),
            "dollars_now": dollars, "dollars_per_year": round(dollars * factor),
            "confidence": {"high": sum(1 for f in fs if f.confidence == "high"), "medium": sum(1 for f in fs if f.confidence == "medium")},
            "soonest": {"deadline": first.deadline, "days_left": first.days_left, "estimated": not first.deadline_set} if first else None,
            "payers": sorted({f.payer for f in fs if f.payer})[:6],
            "examples": [{"claim_id": f.claim_id, "payer_claim_id": f.payer_claim_id, "payer": f.payer, "dos": f.dos,
                          "code": f.code, "carc": f.carc, "dollars": f.dollars, "deadline": f.deadline, "days_left": f.days_left,
                          "title": f.title, "why": f.why, "evidence": f.evidence[:3]}
                         for f in sorted(fs, key=lambda f: (f.days_left if f.days_left is not None else 9999, -f.dollars))[:8]],
        })
    opps.sort(key=lambda o: -o["dollars_now"])
    now = round(sum(o["dollars_now"] for o in opps), 2)
    soon_all = [o["soonest"] for o in opps if o["soonest"]]
    lv = a.levels or {}
    counts = _counts(a)
    payers = {c.payer for c in a.claims.values() if c.payer} | {r.payer for r in a.remits if r.payer}
    return {
        "version": METHOD_VERSION, "rules": lm.__name__, "built_at": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "clinic": (clinic or "").strip()[:80], "data_basis": data_basis if data_basis in BASES else "synthetic",
        "period": {"start": a.start, "end": a.end, "days": a.span_days},
        "files": [{"name": f["name"], "kind": f.get("kind", ""), "error": f.get("error", "")} for f in a.ds.files],
        "digests": digests or [],
        "volume": {"claims": s["claims"], "payments": s["payments"], "visits": s["visits"], "charges": s["charges"],
                   "paid": s["paid"], "denial_rate": s["denial_rate"], "payers": len(payers)},
        "section_a": {
            "recoverable_now": now, "per_year": round(now * factor),
            "claims": len({f.claim_id or f.payer_claim_id for f in verified if f.category in {k[0] for k in KINDS}}),
            "soonest": min(soon_all, key=lambda x: x["days_left"]) if soon_all else None,
            "opportunities": opps,
        },
        "denial_causes": denial_causes(a),
        "chart_review": {
            "share_level3": round(lv.get("share3"), 3) if lv.get("share3") is not None else None,
            "benchmark_level3": lm.LEVEL3_BENCHMARK, "visits_coded": lv.get("total", 0),
            "clinic_wide": [f.title for f in a.findings if f.category == "levels" and not f.title.startswith("Provider ")],
            "providers": [f.title for f in a.findings if f.category == "levels" and f.title.startswith("Provider ")],
            "action": "A certified coder reviews a sample of notes against the 2021 office visit rules. Only notes that "
                      "support a higher level are ever recoded.",
        },
        "section_b": {"counts": counts, **section_b(counts, assumptions or {})},
        "context": {
            "lost_for_good": s["lost"], "takebacks": s["takebacks"], "patient_owed": s["patient_owed"],
            "coding_fixes": s["categories"].get("coding", {}).get("count", 0),
            "low_prices": s["categories"].get("low_price", {}).get("count", 0),
            "deadlines_estimated": s["deadlines_estimated"],
        },
    }


def with_assumptions(doc: dict, raw: dict) -> dict:
    doc = dict(doc)
    doc["section_b"] = {"counts": doc["section_b"]["counts"], **section_b(doc["section_b"]["counts"], raw)}
    return doc


def from_files(pairs: List[Tuple[str, bytes]], clinic: str = "", data_basis: str = "synthetic", today: Optional[dt.date] = None,
               terms=None, assumptions: Optional[dict] = None) -> dict:
    a = lm.analyze(pairs, today=today, terms=terms)
    if not a.ds.claims and not a.ds.remits:
        errs = "; ".join(f"{f['name']}: {f['error']}" for f in a.ds.files if f.get("error")) or "no 835, 837 or CSV data found"
        raise ValueError(f"Nothing to assess ({errs}).")
    return build(a, clinic, data_basis, assumptions, sorted(_sha(b) for _, b in pairs))


def sample(today: Optional[dt.date] = None) -> dict:
    """The same made-up clinic every day, with its dates moved along (in whole weeks, so weekend visits stay weekend visits): no
    deadline on it has already passed."""
    today = today or dt.date.today()
    start = dt.date(2026, 7, 1) + dt.timedelta(weeks=(today - dt.date(2026, 11, 1)).days // 7)
    return from_files(lm.sample_files(start=start), clinic="Sample Urgent Care", data_basis="synthetic", today=today)


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Kept snapshots (row-level security per clinic) and share links
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _now():
    return dt.datetime.utcnow()


class RevenueAssessment(Base):
    __tablename__ = "revenue_assessments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    clinic: Mapped[str] = mapped_column(String(80), default="")
    data_basis: Mapped[str] = mapped_column(String(16), default="synthetic")
    period_start: Mapped[str] = mapped_column(String(10), default="")
    period_end: Mapped[str] = mapped_column(String(10), default="")
    recoverable_now: Mapped[float] = mapped_column(default=0.0)     # copies, for the list page; the sealed doc is the record
    per_year: Mapped[float] = mapped_column(default=0.0)
    digests: Mapped[str] = mapped_column(Text, default="[]")       # sha256 of each file it was built from
    sealed: Mapped[str] = mapped_column(Text, default="")          # encrypted JSON: the whole assessment
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class AssessmentShare(Base):
    """A share link. Holds no clinic data, only which assessment a token opens, so it sits outside row-level security
    (a share link is opened by someone who isn't signed in to the clinic)."""
    __tablename__ = "assessment_shares"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    assessment_id: Mapped[int] = mapped_column(Integer, index=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    revoked: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


Base.metadata.create_all(engine, tables=[RevenueAssessment.__table__, AssessmentShare.__table__])
RLS_TABLES = ("revenue_assessments",)


def enable_rls(conn) -> bool:
    """The same tenant policy as the agent tables (agent_loop.enable_rls). Postgres only; idempotent."""
    if conn.dialect.name != "postgresql":
        return False
    import agent_loop as al
    for t in RLS_TABLES:
        conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
        conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
        conn.execute(text(f"DROP POLICY IF EXISTS {t}_tenant ON {t}"))
        conn.execute(text(f"CREATE POLICY {t}_tenant ON {t} USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                          f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
    return True


try:
    with engine.begin() as _c:
        enable_rls(_c)
except Exception as _e:
    print(f"[ASSESSMENT] row-level security not enabled: {type(_e).__name__}", flush=True)


def _seal(doc: dict) -> str:
    return crypto_box.seal_text(json.dumps(doc), "assessment", "PHI_ENC_KEY")


def _open(row: RevenueAssessment) -> dict:
    return json.loads(crypto_box.open_text(row.sealed, "assessment", "PHI_ENC_KEY"))


def save(db, org: str, who: str, doc: dict) -> RevenueAssessment:
    import agent_loop as al
    al.scope(db, org)
    row = RevenueAssessment(org_key=org, clinic=doc["clinic"], data_basis=doc["data_basis"], period_start=doc["period"]["start"],
                            period_end=doc["period"]["end"], recoverable_now=doc["section_a"]["recoverable_now"],
                            per_year=doc["section_a"]["per_year"], digests=json.dumps(doc.get("digests", [])),
                            sealed=_seal(doc), created_by=who)
    db.add(row)
    db.flush()
    return row


def load(db, org: str, aid: int) -> Tuple[RevenueAssessment, dict]:
    import agent_loop as al
    al.scope(db, org)
    row = db.get(RevenueAssessment, aid)
    if not row or row.org_key != org:
        raise HTTPException(status_code=404, detail="No such assessment.")
    return row, _open(row)


def share(db, org: str, aid: int, who: str, days: int = 30) -> str:
    load(db, org, aid)
    token = secrets.token_urlsafe(24)
    db.add(AssessmentShare(token_hash=_sha(token.encode()), org_key=org, assessment_id=aid,
                           expires_at=_now() + dt.timedelta(days=max(1, min(days, 90))), created_by=who))
    db.flush()
    return token


def revoke(db, org: str, aid: int) -> int:
    n = 0
    for s in db.scalars(select(AssessmentShare).where(AssessmentShare.org_key == org, AssessmentShare.assessment_id == aid,
                                                       AssessmentShare.revoked == 0)):
        s.revoked = 1
        n += 1
    return n


def open_share(token: str) -> Optional[dict]:
    with SessionLocal() as db:
        s = tenancy.owned(db, select(AssessmentShare).where(AssessmentShare.token_hash == _sha((token or "").encode())))
        if not s or s.revoked or s.expires_at < _now():
            return None
        try:
            _, doc = load(db, s.org_key, s.assessment_id)
        except HTTPException:
            return None
        return doc


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  The page (web view, and the PDF via the print dialog)
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

STYLE = """
:root{--ink:#17202b;--ink2:#465363;--muted:#6b7785;--line:#dfe4ea;--soft:#f4f6f9;--card:#fff;--bg:#eef1f4;--good:#17784a;
--good-bar:#2f9e68;--est:#9aa5b1;--warn:#8a5a00;--warn-soft:#fbf3e2;--accent:#1d5bb8}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
main{max-width:880px;margin:0 auto;padding:24px 16px 64px}a{color:var(--accent)}
.sheet{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:28px 32px;margin-bottom:16px}
.top{display:flex;align-items:flex-start;gap:12px}.top h1{font-size:22px;font-weight:600;margin:0}.top .sub{color:var(--muted);font-size:13px;margin-top:2px}
.badge{margin-left:auto;font-size:12px;padding:3px 10px;border-radius:999px;white-space:nowrap;background:var(--soft);color:var(--ink2);border:1px solid var(--line)}
.badge.synthetic{background:var(--warn-soft);color:var(--warn);border-color:transparent}
.tools{display:flex;gap:8px;margin:14px 0 0;flex-wrap:wrap}
button,.btn{font:inherit;font-size:13px;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:8px;height:32px;padding:0 12px;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center}
button.primary{background:var(--ink);color:#fff;border-color:var(--ink)}
.hero{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:22px 0 6px}
.m{background:var(--soft);border-radius:10px;padding:14px 16px}.m .k{font-size:13px;color:var(--ink2)}.m .v{font-size:30px;font-weight:600;line-height:1.2;margin-top:2px}
.m .s{font-size:12px;color:var(--muted)}.m.a .v{color:var(--good)}.m.b{background:none;border:1px dashed var(--est)}.m.b .v{color:var(--ink2);font-size:24px}
.fine{font-size:12px;color:var(--muted)}
h2{font-size:15px;font-weight:600;margin:28px 0 4px;display:flex;align-items:center;gap:8px}h2 .tag{font-size:11px;font-weight:500;padding:2px 8px;border-radius:999px;border:1px dashed var(--est);color:var(--ink2)}
h2 .tag.v{border:0;background:#e7f4ec;color:var(--good)}p.lede{margin:0 0 10px;color:var(--ink2);font-size:13px}
.row{padding:12px 0;border-top:1px solid var(--line)}.row:first-of-type{border-top:0}
.row .h{display:flex;gap:12px;align-items:baseline}.row .t{font-weight:500}.row .d{margin-left:auto;font-weight:600;white-space:nowrap}
.row .meta{font-size:12px;color:var(--muted)}.bar{height:7px;border-radius:4px;background:var(--soft);margin:6px 0 4px}.bar i{display:block;height:7px;border-radius:4px;background:var(--good-bar)}
.bar.e i{background:var(--est)}.how{font-size:12.5px;color:var(--ink2);margin-top:4px}.act{font-size:12.5px;margin-top:2px}.act b{font-weight:600}
ol.next{margin:8px 0 0;padding-left:20px}ol.next li{margin:4px 0}
.box{border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-top:10px;font-size:13px}.box.review{background:var(--soft);border:0}
table{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:8px}th,td{text-align:left;padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--ink2);font-size:12px}td.n,th.n{text-align:right;white-space:nowrap}
details{margin-top:6px}summary{cursor:pointer;font-size:12.5px;color:var(--accent)}
form.asm{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:10px}form.asm label{font-size:12px;color:var(--ink2)}
form.asm input{width:100%;font:inherit;padding:5px 8px;border:1px solid var(--line);border-radius:6px}
.ctx{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-top:8px}.ctx div{font-size:12.5px;color:var(--ink2)}.ctx b{display:block;font-size:16px;color:var(--ink)}
.cta{background:var(--ink);color:#fff;border-radius:10px;padding:16px 18px;margin-top:26px}.cta b{font-size:15px}.cta p{margin:4px 0 0;color:#c9d1db;font-size:13px}
ul.method{margin:6px 0 0;padding-left:18px;font-size:12.5px;color:var(--ink2)}ul.method li{margin:3px 0}
@media print{@page{size:letter;margin:14mm}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}body{background:#fff;font-size:12px}main{max-width:none;padding:0}.sheet{border:0;padding:0;margin:0}
.tools,form.asm,.noprint,details summary{display:none!important}details{display:block}details>*{display:block}.row,.box,.m,.cta,table{break-inside:avoid}
.pb{break-before:page}.cta{background:#fff;color:var(--ink);border:1px solid var(--ink)}.cta p{color:var(--ink2)}}
"""

e = html.escape


def _m(v: float) -> str:
    return f"${v:,.0f}" if abs(v or 0) >= 100 or not v else f"${v:,.2f}"


def _date(d: str) -> str:
    try:
        return dt.date.fromisoformat(d).strftime("%b %-d, %Y")
    except Exception:
        return d or ""


def _soon(s: Optional[dict]) -> str:
    if not s:
        return ""
    est = " (estimated)" if s.get("estimated") else ""
    return f"first deadline {_date(s['deadline'])}, in {s['days_left']} days{est}"


def render(doc: dict, view: str = "full", aid: Optional[int] = None) -> str:
    """view: full (signed-in clinic users: example claims, editable assumptions) or shared (the summary only: no claims,
    no codes, no provider names; safe to send to an owner or an investor)."""
    full = view == "full"
    A, B, R, C, V = doc["section_a"], doc["section_b"], doc["chart_review"], doc["context"], doc["volume"]
    basis = doc.get("data_basis", "synthetic")
    p = doc["period"]
    out = [f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<meta name=robots content=noindex><title>Clinic Revenue Assessment{(' — ' + e(doc['clinic'])) if doc['clinic'] else ''}</title>"
           f"<style>{STYLE}</style></head><body><main><div class=sheet>"]
    out.append(f"<div class=top><div><h1>Clinic Revenue Assessment</h1><div class=sub>{e(doc['clinic'] or 'Your clinic')} · "
               f"{_date(p['start'])} – {_date(p['end'])} ({p['days']} days) · {V['claims']:,} claims, {V['payments']:,} payments, "
               f"{V['payers']} payers</div></div><span class='badge {basis}'>{e(BASES.get(basis, basis))}</span></div>")
    out.append("<div class=tools><button class=primary onclick='window.print()'>Save as PDF</button>"
               + (f"<button id=share onclick='shareLink()'>Copy share link</button><span id=sharemsg class=fine style='align-self:center'></span>" if full and aid else "")
               + "</div>")

    # the two headline numbers, and the estimate beside them, never added
    out.append("<div class=hero>"
               f"<div class='m a'><div class=k>Verified, recoverable now</div><div class=v>{_m(A['recoverable_now'])}</div>"
               f"<div class=s>{A['claims']} claims{(' · ' + _soon(A['soonest'])) if A['soonest'] else ''}</div></div>"
               f"<div class=m><div class=k>The same leaks, per year</div><div class=v>{_m(A['per_year'])}</div>"
               f"<div class=s>if nothing changes · a separate number, not added to the left</div></div>"
               f"<div class='m b'><div class=k>Estimated staff time</div><div class=v>{B['hours_per_week']:g} hrs / week</div>"
               f"<div class=s>about {_m(B['cost_per_year'])} a year at ${B['assumptions']['hourly_cost']:g}/hr · estimate</div></div></div>")
    out.append("<p class=fine>Every verified dollar comes from your payers' own payment files. The staff-time figure is an "
               "estimate from counts in your files and the assumptions shown in Section B.</p>")

    # top actions: the soonest deadlines first
    acts = sorted([o for o in A["opportunities"]], key=lambda o: (o["soonest"]["days_left"] if o["soonest"] else 9999, -o["dollars_now"]))[:3]
    if acts:
        out.append("<h2>Do these first</h2><ol class=next>" + "".join(
            f"<li>{e(o['action'])}: <b>{o['claims']} claims, {_m(o['dollars_now'])}</b>{(' · ' + e(_soon(o['soonest']))) if o['soonest'] else ''}</li>"
            for o in acts) + "</ol>")

    # Section A
    out.append("<h2>A · Verified revenue opportunities <span class='tag v'>Verified from your files</span></h2>"
               "<p class=lede>Money your payers owe or would pay you, claim by claim. Dollars are what each payer usually pays you for the same service.</p>")
    top = max([o["dollars_now"] for o in A["opportunities"]] or [1]) or 1
    for o in A["opportunities"]:
        out.append(f"<div class=row><div class=h><span class=t>{e(o['title'])}</span><span class=d>{_m(o['dollars_now'])}</span></div>"
                   f"<div class=bar><i style='width:{max(2, round(o['dollars_now'] / top * 100))}%'></i></div>"
                   f"<div class=meta>{o['claims']} claims · {_m(o['dollars_per_year'])} a year at this rate"
                   f"{(' · ' + e(_soon(o['soonest']))) if o['soonest'] else ''}"
                   f"{(' · payers: ' + e(', '.join(o['payers']))) if o['payers'] else ''}</div>"
                   f"<div class=how>How we know: {e(o['how_we_know'])}</div><div class=act><b>What gets it paid:</b> {e(o['action'])}</div>")
        if full and o["examples"]:
            out.append(f"<details><summary>Example claims ({min(len(o['examples']), 8)} of {o['items']})</summary><table><tr><th>Claim</th><th>Payer</th>"
                       "<th>Date</th><th>Code</th><th>Why</th><th class=n>Deadline</th><th class=n>$</th></tr>" + "".join(
                           f"<tr><td>{e(x['claim_id'] or x['payer_claim_id'])}</td><td>{e(x['payer'])}</td><td>{e(x['dos'])}</td>"
                           f"<td>{e(x['code'])}{(' · CARC ' + e(x['carc'])) if x['carc'] else ''}</td><td>{e(x['title'])}</td>"
                           f"<td class=n>{e(x['deadline'] or '')}</td><td class=n>{_m(x['dollars'])}</td></tr>" for x in o["examples"])
                       + "</table></details>")
        out.append("</div>")
    if not A["opportunities"]:
        out.append("<div class=box>No verified opportunities in these files.</div>")

    # why claims get denied: a diagnosis, never added to Section A
    D = doc.get("denial_causes") or {}
    if D.get("causes"):
        out.append("<h2>Why your claims get denied <span class=tag>Diagnosis · not counted</span></h2>"
                   f"<p class=lede>{D['denied_claims']} denied claims, {_m(D['total_dollars'])} at your payers' usual rates, grouped by the "
                   "payer's reason code. The ones still worth fixing are already in Section A; this is what stops the next ones.</p>")
        topd = max(c["dollars"] for c in D["causes"]) or 1
        for i, c in enumerate(D["causes"], 1):
            payers = ", ".join(f"{p['payer']} ({p['count']})" for p in c["payers"])
            out.append(f"<div class=row><div class=h><span class=t>{i}. {e(c['title'])}</span><span class=d>{_m(c['dollars'])}</span></div>"
                       f"<div class='bar e'><i style='width:{max(2, round(c['dollars'] / topd * 100))}%'></i></div>"
                       f"<div class=meta>{c['claims']} claims · {c['share']:.0%} of denied dollars · {e(payers)}</div>"
                       f"<div class=act><b>Fix:</b> {e(c['fix'])}</div>")
            if full and c["clusters"]:
                out.append("<details><summary>Biggest patterns</summary><table><tr><th>Payer</th><th>Code</th><th>Reason</th>"
                           "<th class=n>Lines</th><th class=n>$</th><th>Check before the next claim</th></tr>" + "".join(
                               f"<tr><td>{e(x['payer'])}</td><td>{e(x['code'])}{(' -' + e(x['mods'])) if x['mods'] else ''}</td>"
                               f"<td>CARC {e(x['carc'])}: {e(x['reason'])}</td><td class=n>{x['count']}</td><td class=n>{_m(x['dollars'])}</td>"
                               f"<td>{e(x['prevent'])}</td></tr>" for x in c["clusters"]) + "</table></details>")
            out.append("</div>")

    # chart review: undercoding is a pattern, not a verified number
    if R["clinic_wide"] or (full and R["providers"]):
        share = f"{R['share_level3']:.0%} of {R['visits_coded']} visits were coded level 3; the urgent care benchmark is under {R['benchmark_level3']:.0%}. " if R["share_level3"] is not None else ""
        provs = ("<br>" + "<br>".join(e(t) for t in R["providers"])) if full and R["providers"] else ""
        out.append("<h2>Worth a chart review <span class=tag>Not counted</span></h2>"
                   f"<div class='box review'>{e(share)}That can mean undercoding, but claim files can't prove it: only the notes can. "
                   f"{e(R['action'])}{provs}</div>")

    # Section B
    a = B["assumptions"]
    out.append("<h2 class=pb>B · Estimated staff-time opportunities <span class=tag>Estimate</span></h2>"
               "<p class=lede>Time your team spends on work Althais can take over. Counts come from your files; minutes per task and "
               "the hourly cost are assumptions you can change. Kept separate from Section A.</p>")
    topb = max([i["hours_per_week"] for i in B["items"]] or [1]) or 1
    for i in B["items"]:
        out.append(f"<div class=row><div class=h><span class=t>{e(i['title'])}</span><span class=d>{i['hours_per_week']:g} hrs / week</span></div>"
                   f"<div class='bar e'><i style='width:{max(2, round(i['hours_per_week'] / topb * 100))}%'></i></div>"
                   f"<div class=meta>{e(i['arithmetic'])} · about {_m(i['cost_per_year'])} a year</div><div class=how>{e(i['note'])}</div></div>")
    if full and aid:
        out.append(f"<form class=asm id=asm><div><label>Minutes to check insurance, per visit</label><input name=eligibility_minutes type=number min=0 max=60 step=1 value='{a['eligibility_minutes']:g}'></div>"
                   f"<div><label>Minutes to rework a denial</label><input name=denial_minutes type=number min=0 max=120 step=1 value='{a['denial_minutes']:g}'></div>"
                   f"<div><label>Extra minutes per missing authorization</label><input name=auth_minutes type=number min=0 max=240 step=1 value='{a['auth_minutes']:g}'></div>"
                   f"<div><label>Staff cost per hour ($)</label><input name=hourly_cost type=number min=0 max=200 step=1 value='{a['hourly_cost']:g}'></div>"
                   "<div style='align-self:end'><button type=submit>Recalculate</button></div></form>")
    else:
        out.append(f"<p class=fine>Assumptions: {a['eligibility_minutes']:g} min per insurance check, {a['denial_minutes']:g} min per denial, "
                   f"{a['auth_minutes']:g} extra min per missing authorization, ${a['hourly_cost']:g} per staff hour.</p>")

    # not counted
    out.append("<h2>Also in your files <span class=tag>Not counted</span></h2><div class=ctx>"
               f"<div><b>{_m(C['lost_for_good'])}</b>lost for good: past the deadline. What prevention is worth.</div>"
               f"<div><b>{_m(C['takebacks'])}</b>taken back by payers from whole payments. Worth checking each one.</div>"
               f"<div><b>{_m(C['patient_owed'])}</b>assigned to patients (copays, deductibles) to collect.</div>"
               f"<div><b>{C['coding_fixes']}</b>coding fixes that prevent future denials (template changes).</div></div>")

    out.append("<h2>How this was calculated</h2><ul class=method>"
               "<li>Read from your 837 claim files and 835 payment files only. No contracts or fee schedules needed: expected amounts "
               "come from what each payer has actually paid you.</li>"
               "<li>Section A counts only findings backed by a payer's own file. Recoverable-now and per-year are two views of the same "
               "money and are never added together.</li>"
               "<li>Visit-level (undercoding) patterns are shown for review and never counted: proving undercoding takes the notes.</li>"
               f"<li>Deadlines use your own appeal and filing windows when you've set them; otherwise the usual window for each kind of payer "
               f"({C['deadlines_estimated']} here are estimates).</li>"
               "<li>Section B is an estimate: counts from your files × the minutes shown.</li>"
               "<li>No AI model reads your files to build this report.</li></ul>")
    out.append("<div class=cta><b>Althais's billing employee works this list for you.</b><p>It drafts every fix and appeal; your team "
               "approves each one before anything goes to a payer. You pay a share of what payers actually pay, verified on your next payment files.</p></div>")
    out.append(f"<p class=fine style='margin-top:14px'>{e(BASES.get(basis, basis))} · {e(doc.get('version', ''))} · built {e(doc.get('built_at', '')[:10])}"
               + (" · Made-up clinic: no real patients or payers' data." if basis == "synthetic" else "") + "</p>")
    out.append("</div></main>")
    if full and aid:
        out.append("<script>async function shareLink(){const m=document.getElementById('sharemsg');m.textContent='…';"
                   f"const r=await fetch('/api/assessment/{aid}/share',{{method:'POST'}});const j=await r.json();"
                   "if(!r.ok){m.textContent=j.detail||'Could not make a link';return}"
                   "try{await navigator.clipboard.writeText(j.url);m.textContent='Copied: summary only, expires '+j.expires}catch(_){m.textContent=j.url}}"
                   "document.getElementById('asm')?.addEventListener('submit',async ev=>{ev.preventDefault();"
                   "const f=Object.fromEntries(new FormData(ev.target));"
                   f"const r=await fetch('/api/assessment/{aid}/assumptions',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(f)}});"
                   "if(r.ok)location.reload()})</script>")
    out.append("</body></html>")
    return "".join(out)


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Routes
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}


def _biller(request: Request, db=Depends(get_db)):
    from auth import ROLE_LEVELS
    user = current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in first.")
    if ROLE_LEVELS.get(user.role or "viewer", 0) < ROLE_LEVELS["biller"]:
        raise HTTPException(status_code=403, detail="Billers and admins only.")
    return user


def _org(user) -> str:
    import billing_activation as ba
    org = ba.org_of(user)
    if org.startswith("user:"):
        raise HTTPException(status_code=400, detail="Add your clinic's name in Settings first.")
    return org


def _page_user(request: Request, db):
    from auth import ROLE_LEVELS
    user = current_user(request, db)
    if not user:
        return None, RedirectResponse(f"/login?next={request.url.path}", status_code=303)
    if ROLE_LEVELS.get(user.role or "viewer", 0) < ROLE_LEVELS["biller"]:
        return None, HTMLResponse("Billers and admins only.", status_code=403)
    return user, None


async def _read(files: List[UploadFile]) -> List[Tuple[str, bytes]]:
    out, total = [], 0
    for f in files:
        data = await f.read(lm.MAX_FILE + 1)
        if len(data) > lm.MAX_FILE:
            raise ValueError(f"{f.filename}: over 25 MB.")
        total += len(data)
        if total > lm.MAX_TOTAL:
            raise ValueError("More than 200 MB in one go: split the upload.")
        out.append(((f.filename or "file").replace("\\", "/").rsplit("/", 1)[-1], data))
    return out


@router.get("/assessment", response_class=HTMLResponse)
def assessment_home(request: Request, db=Depends(get_db)):
    user, bounce = _page_user(request, db)
    if bounce:
        return bounce
    import billing_activation as ba
    import agent_loop as al
    org = ba.org_of(user)
    rows = []
    if not org.startswith("user:"):
        al.scope(db, org)
        rows = list(db.scalars(select(RevenueAssessment).where(RevenueAssessment.org_key == org).order_by(RevenueAssessment.id.desc()).limit(50)))
    lst = "".join(f"<div class=row><div class=h><a class=t href='/assessment/{r.id}'>{e(r.clinic or 'Assessment')} · {e(r.period_start)} – {e(r.period_end)}</a>"
                  f"<span class=d>{_m(r.recoverable_now)}</span></div><div class=meta>{e(BASES.get(r.data_basis, r.data_basis))} · "
                  f"built {r.created_at:%b %-d, %Y} by {e(r.created_by)}</div></div>" for r in rows) or "<p class=fine>None yet.</p>"
    body = f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>
<title>Clinic Revenue Assessment</title><style>{STYLE}</style></head><body><main><div class=sheet>
<div class=top><div><h1>Clinic Revenue Assessment</h1><div class=sub>90 days of claim files (837) and payment files (835) in; verified dollars and estimated staff time out.</div></div></div>
<h2>Build one</h2><form id=up><p class=lede>Drop the files (a zip works). The report is kept, encrypted, so it can be shared and compared later.</p>
<input type=text name=clinic placeholder='Clinic name' style='font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;width:260px'>
<p><input type=file name=files multiple required></p>
<p class=fine><label><input type=radio name=data_basis value=synthetic checked> Made-up data</label> &nbsp;
<label><input type=radio name=data_basis value=de_identified> De-identified data</label> &nbsp;
<label><input type=radio name=data_basis value=real> Real clinic files: our BAA with this clinic is signed</label></p>
<div class=tools><button class=primary type=submit>Build assessment</button><button type=button onclick='sample()'>Try the made-up sample clinic</button>
<span id=msg class=fine style='align-self:center'></span></div></form>
<h2>Past assessments</h2>{lst}</div></main>
<script>
const msg=document.getElementById('msg');
async function go(r){{const j=await r.json();if(!r.ok){{msg.textContent=j.detail||j.error||'Something went wrong';return}}location.href='/assessment/'+j.id}}
document.getElementById('up').addEventListener('submit',async ev=>{{ev.preventDefault();msg.textContent='Reading files…';
const fd=new FormData(ev.target);go(await fetch('/api/assessment',{{method:'POST',body:fd}}))}});
async function sample(){{msg.textContent='Building…';go(await fetch('/api/assessment/sample',{{method:'POST'}}))}}
</script></body></html>"""
    return HTMLResponse(body, headers=HEADERS)


@router.post("/api/assessment")
async def assessment_build(files: List[UploadFile] = File(...), clinic: str = Form(""), data_basis: str = Form("synthetic"),
                           user=Depends(_biller), db=Depends(get_db)):
    org = _org(user)
    if data_basis not in BASES:
        raise HTTPException(status_code=400, detail="Pick what kind of data these files are.")
    try:
        pairs = await _read(files)
    except ValueError as x:
        raise HTTPException(status_code=413, detail=str(x))
    terms = None
    try:
        import clinic_setup
        terms = clinic_setup.terms(db, org)
    except Exception:
        terms = None
    try:
        doc = from_files(pairs, clinic, data_basis, terms=terms)
    except ValueError as x:
        raise HTTPException(status_code=400, detail=str(x))
    row = save(db, org, user.email, doc)
    _audit(db, org, user.email, "assessment.built", row.id, data_basis)
    db.commit()
    return {"id": row.id, "recoverable_now": doc["section_a"]["recoverable_now"], "per_year": doc["section_a"]["per_year"]}


@router.post("/api/assessment/sample")
def assessment_sample_build(user=Depends(_biller), db=Depends(get_db)):
    org = _org(user)
    row = save(db, org, user.email, sample())
    db.commit()
    return {"id": row.id}


@router.get("/assessment/{aid}", response_class=HTMLResponse)
def assessment_view(aid: int, request: Request, db=Depends(get_db)):
    user, bounce = _page_user(request, db)
    if bounce:
        return bounce
    _, doc = load(db, _org(user), aid)
    return HTMLResponse(render(doc, "full", aid), headers=HEADERS)


@router.get("/api/assessment/{aid}")
def assessment_json(aid: int, user=Depends(_biller), db=Depends(get_db)):
    _, doc = load(db, _org(user), aid)
    return JSONResponse(doc, headers=HEADERS)


@router.post("/api/assessment/{aid}/assumptions")
async def assessment_assumptions(aid: int, request: Request, user=Depends(_biller), db=Depends(get_db)):
    org = _org(user)
    row, doc = load(db, org, aid)
    try:
        raw = await request.json()
    except Exception:
        raw = {}
    doc = with_assumptions(doc, raw if isinstance(raw, dict) else {})
    row.sealed = _seal(doc)
    db.commit()
    return {"section_b": doc["section_b"]}


@router.post("/api/assessment/{aid}/share")
def assessment_share(aid: int, request: Request, user=Depends(_biller), db=Depends(get_db)):
    org = _org(user)
    token = share(db, org, aid, user.email)
    _audit(db, org, user.email, "assessment.shared", aid, "")
    db.commit()
    base = str(request.base_url).rstrip("/")
    return {"url": f"{base}/a/{token}", "expires": (_now() + dt.timedelta(days=30)).date().isoformat(), "scope": "summary"}


@router.delete("/api/assessment/{aid}/share")
def assessment_unshare(aid: int, user=Depends(_biller), db=Depends(get_db)):
    org = _org(user)
    load(db, org, aid)
    n = revoke(db, org, aid)
    _audit(db, org, user.email, "assessment.unshared", aid, str(n))
    db.commit()
    return {"revoked": n}


@router.get("/a/{token}", response_class=HTMLResponse)
def assessment_shared(token: str):
    doc = open_share(token)
    if not doc:
        return HTMLResponse("<p style='font-family:system-ui;padding:40px'>This link has expired or was turned off. Ask the clinic for a new one.</p>",
                            status_code=404, headers=HEADERS)
    return HTMLResponse(render(doc, "shared"), headers=HEADERS)


@router.get("/sample-assessment", response_class=HTMLResponse)
def assessment_public_sample():
    return HTMLResponse(render(sample(), "shared"), headers={"Cache-Control": "public, max-age=3600"})


def _audit(db, org: str, who: str, what: str, aid, detail: str):
    try:
        import agent_loop as al
        al.audit(db, org, who, what, detail=f"assessment {aid}" + (f" {detail}" if detail else ""))
    except Exception:
        pass
