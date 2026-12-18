"""Discovery: find and price a clinic's problems against REFERENCE POINTS, never against current behaviour alone.

    outcomes   (highest weight) which claim attributes precede paid vs denied: denial rate by payer x CPT x modifiers
               and by provider, against the clinic's own overall rate (two-proportion z test, lift), with the CARC
               category that explains it (lift); a payer whose weekly denial rate jumps above its own control limits
    variance   the same task done by different staff: the clinic's best performers (25th percentile of per-person
               medians) are the benchmark; rework loops against the same task's clean runs; double entry; slow
               handoffs against the fastest quarter of the same handoff
    rules      the Lost Money rules (missed paired codes, coding risks, claims with no answer, fixable denials) and
               robust per payer x CPT baselines (median / MAD) for underpayments
    peers      peers.py: an interface only, minimum group of 11 clinics; nothing is compared yet

Every finding is computed evidence: counts, rates, medians and dollars from the clinic's own files and events. An
optional model step (hypotheses.py) may add a one-sentence hypothesis to a finding; it never adds a finding or a number.

Dollars are per month at the observed rate (what the problem costs a month if nothing changes); one-time recoverable
amounts are kept in the evidence as "recoverable_now" and never added to the monthly figure.
"""
from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

import lost_money as lm
from clinic_program import mining, peers

DAYS_PER_MONTH = 30.44
DENIAL_MIN_N, DENIAL_MIN_Z, DENIAL_MIN_RATE = 8, 3.0, 0.25
PROVIDER_MIN_N, PROVIDER_RATIO = 20, 1.5
UNDERPAY_MIN_N, UNDERPAY_K = 5, 3.0
CHART_BASE_WEEKS, CHART_MIN_N = 4, 10
DEFAULT_HOURLY = 25.0
REF_WEIGHT = {"outcomes": 1.0, "rules": 0.9, "variance": 0.8, "peers": 0.6}


def fingerprint(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:32]


def _payer(p: str) -> str:
    return " ".join(str(p or "").upper().split())[:80] or "UNKNOWN PAYER"


def _z(x1: int, n1: int, x2: int, n2: int) -> float:
    """Two-proportion z statistic (group vs the rest)."""
    if n1 == 0 or n2 == 0:
        return 0.0
    p = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    return (x1 / n1 - x2 / n2) / se if se > 0 else 0.0


def _months(a) -> float:
    return max((a.span_days or 30) / DAYS_PER_MONTH, 1.0)


def _finding(ftype: str, key, title: str, ref: str, *, dollars: float = 0.0, hours: float = 0.0, confidence: str = "medium",
             text: List[str], counts: dict, fix: str, claims: Optional[List[str]] = None) -> dict:
    return {"finding_type": ftype, "fingerprint": fingerprint(ftype, key), "title": title, "reference_point_used": ref,
            "estimated_dollars": round(max(dollars, 0.0), 2), "estimated_hours_per_month": round(max(hours, 0.0), 1),
            "confidence": confidence, "suggested_fix": fix,
            "evidence": {"text": text, "counts": counts, "claims": sorted(set(claims or []))[:500]}}


# ── outcomes ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _lines(a) -> List[Tuple[object, object]]:
    return [(r, l) for r in a.remits for l in r.lines if l.charge > 0]


def _paid_reference(a) -> Dict[Tuple[str, str], float]:
    """What a payer usually pays this clinic for a code (median of paid lines), and per code across payers."""
    by: Dict[Tuple[str, str], List[float]] = defaultdict(list)
    for r, l in _lines(a):
        if l.paid > 0:
            by[(_payer(r.payer), l.code)].append(l.paid)
            by[("*", l.code)].append(l.paid)
    return {k: mining.median(v) for k, v in by.items()}


def denial_patterns(a) -> List[dict]:
    lines = _lines(a)
    if not lines:
        return []
    total = len(lines)
    denied_all = [(r, l) for r, l in lines if lm._denied(l)]
    kinds_all = Counter(lm.CARC_KIND.get(lm._denial_carc(l.adjustments), "review") for _, l in denied_all)
    ref = _paid_reference(a)
    months = _months(a)
    groups: Dict[Tuple[str, str, str], List[Tuple[object, object]]] = defaultdict(list)
    for r, l in lines:
        mods = "+".join(sorted(m for m in l.mods if m)) or "none"
        groups[(_payer(r.payer), l.code, mods)].append((r, l))
    out = []
    for (payer, code, mods), g in groups.items():
        n = len(g)
        den = [(r, l) for r, l in g if lm._denied(l)]
        x = len(den)
        if n < DENIAL_MIN_N or x == 0:
            continue
        rate, base = x / n, (len(denied_all) - x) / max(total - n, 1)
        z = _z(x, n, len(denied_all) - x, total - n)
        if rate < max(DENIAL_MIN_RATE, 2 * base) or z < DENIAL_MIN_Z:
            continue
        carcs = Counter(lm._denial_carc(l.adjustments) for _, l in den)
        top_carc, top_n = carcs.most_common(1)[0]
        kind = lm.CARC_KIND.get(top_carc, "review")
        share_here = sum(1 for _, l in den if lm.CARC_KIND.get(lm._denial_carc(l.adjustments), "review") == kind) / x
        share_all = kinds_all[kind] / max(len(denied_all), 1)
        lift = share_here / share_all if share_all else 0.0
        each = ref.get((payer, code)) or ref.get(("*", code)) or 0.0
        dollars = x * each / months
        fix = lm.PLAYBOOK.get(kind, lm.PLAYBOOK["review"])[0]
        if kind == "bundle" and mods == "none" and code in lm.EM_ALL:
            fix = "Add modifier 25 to the visit when a separate procedure was done (and the note supports it), then resubmit"
        billed = "with no modifier" if mods == "none" else f"with modifier {mods}"
        text = [f"{payer} denied {x} of {n} {code} lines billed {billed} ({rate:.0%}); the clinic's other lines are denied {base:.0%} of the time (z = {z:.1f}).",
                f"Most common reason: CARC {top_carc} ({lm.CARC.get(top_carc, 'see the payer remark')}), {top_n} of {x}; that reason group is {lift:.1f}x as common here as in the clinic's other denials.",
                f"{payer} pays this clinic a median ${each:,.2f} for {code} when it pays." if each else "No paid line to price these from; dollars are not estimated."]
        out.append(_finding("denial_pattern", (payer, code, mods), f"{payer} denies {code} ({'no modifier' if mods == 'none' else 'with ' + mods}) {rate:.0%} of the time",
                            "outcomes", dollars=dollars, confidence="high" if n >= 30 and z >= 5 else "medium", text=text,
                            counts={"lines": n, "denied": x, "rate": round(rate, 3), "baseline_rate": round(base, 3), "z": round(z, 2),
                                    "carc": top_carc, "carc_kind": kind, "lift": round(lift, 2), "usual_paid": round(each, 2)},
                            fix=fix, claims=[r.claim_id for r, _ in den]))
    return out


def provider_denials(a) -> List[dict]:
    lines = _lines(a)
    by: Dict[str, List[object]] = defaultdict(list)
    for r, l in lines:
        if r.provider:
            by[r.provider].append(l)
    total, den_total = len(lines), sum(1 for _, l in lines if lm._denied(l))
    out = []
    for prov, ls in by.items():
        n, x = len(ls), sum(1 for l in ls if lm._denied(l))
        if n < PROVIDER_MIN_N or x == 0 or total - n <= 0:
            continue
        rate, base = x / n, (den_total - x) / (total - n)
        z = _z(x, n, den_total - x, total - n)
        if rate < base * PROVIDER_RATIO or z < DENIAL_MIN_Z:
            continue
        out.append(_finding("provider_denial_rate", prov, f"One provider's lines are denied {rate:.0%} of the time, vs {base:.0%} for the others",
                            "outcomes", confidence="medium",
                            text=[f"{x} of {n} lines from this provider were denied ({rate:.0%}); the clinic's other providers: {base:.0%} (z = {z:.1f})."],
                            counts={"lines": n, "denied": x, "rate": round(rate, 3), "baseline_rate": round(base, 3), "z": round(z, 2)},
                            fix="Review this provider's denied claims with the coder; share the coding feedback"))
    return out


def payer_shifts(a) -> List[dict]:
    """A p-chart per payer: weekly denial rate against the payer's own baseline weeks (all but the last two)."""
    import datetime as dt
    weeks: Dict[str, Dict[str, List[bool]]] = defaultdict(lambda: defaultdict(list))
    for r, l in _lines(a):
        d = r.date or l.dos or r.dos
        try:
            day = dt.date.fromisoformat(d)
        except (TypeError, ValueError):
            continue
        wk = (day - dt.timedelta(days=day.weekday())).isoformat()
        weeks[_payer(r.payer)][wk].append(lm._denied(l))
    out = []
    for payer, ws in weeks.items():
        order = sorted(ws)
        if len(order) < CHART_BASE_WEEKS + 1:
            continue
        base_weeks, recent = order[:-2] if len(order) > CHART_BASE_WEEKS + 1 else order[:-1], order[-2:] if len(order) > CHART_BASE_WEEKS + 1 else order[-1:]
        if len(base_weeks) < CHART_BASE_WEEKS:
            continue
        bx = sum(sum(ws[w]) for w in base_weeks)
        bn = sum(len(ws[w]) for w in base_weeks)
        p = bx / bn if bn else 0.0
        for w in recent:
            n, x = len(ws[w]), sum(ws[w])
            if n < CHART_MIN_N:
                continue
            ucl = p + 3 * math.sqrt(max(p * (1 - p), 1e-9) / n)
            if x / n > ucl and x / n >= p + 0.1:
                out.append(_finding("payer_shift", (payer, w), f"{payer}'s denial rate jumped to {x / n:.0%} in the week of {w} (normally {p:.0%})",
                                    "outcomes", confidence="medium",
                                    text=[f"Week of {w}: {x} of {n} lines denied ({x / n:.0%}). Over the {len(base_weeks)} weeks before, {p:.0%}; the upper control limit for this week's volume is {ucl:.0%}.",
                                          "A payer changing its edits or policy usually shows up like this before anyone notices."],
                                    counts={"week": w, "lines": n, "denied": x, "rate": round(x / n, 3), "baseline_rate": round(p, 3), "ucl": round(ucl, 3)},
                                    fix=f"Check {payer}'s recent policy bulletins and the remark codes on this week's denials; hold similar claims until the cause is known"))
                break
    return out


# ── rules (Lost Money) and robust baselines ─────────────────────────────────────────────────────────────────────

RULE_TYPES = {"missed": ("missed_charges", "Charges the clinic's payers pay, missing from other visits",
                         "Add the missing paired or add-on codes where the visit supports them"),
              "coding": ("coding_risk", "Coding that payers deny or audit (deleted codes, missing 25/QW)",
                         "Fix the coding before these claims go out; the pre-send check can catch them"),
              "no_response": ("no_response", "Claims sent with no answer from the payer",
                              "Check claim status with the payer or clearinghouse; resend where it never arrived")}


def rule_findings(a) -> List[dict]:
    months = _months(a)
    out = []
    by_cat: Dict[str, List[object]] = defaultdict(list)
    for f in a.findings:
        by_cat[f.category].append(f)
    for cat, (ftype, title, fix) in RULE_TYPES.items():
        fs = by_cat.get(cat) or []
        if not fs:
            continue
        dollars = sum(f.dollars for f in fs if f.counted)
        out.append(_finding(ftype, cat, f"{title}: {len(fs)} found", "rules", dollars=dollars / months,
                            confidence="high" if cat in ("missed", "no_response") else "medium",
                            text=[f"{len(fs)} items, ${dollars:,.2f} recoverable now (the Lost Money rules).",
                                  *[f"{f.code or '—'} · {f.payer or '—'}: {f.title}" for f in sorted(fs, key=lambda f: -f.dollars)[:3]]],
                            counts={"items": len(fs), "recoverable_now": round(dollars, 2)}, fix=fix, claims=[f.claim_id for f in fs if f.claim_id]))
    fixable = [f for f in by_cat.get("denial") or [] if f.counted and f.fix]
    if fixable:
        dollars = sum(f.dollars for f in fixable)
        kinds = Counter(lm.CARC_KIND.get(f.carc, "review") for f in fixable)
        soon = sum(1 for f in fixable if f.days_left is not None and 0 <= f.days_left <= 30)
        out.append(_finding("fixable_denials", "denial", f"{len(fixable)} denied claims a corrected claim can fix", "rules",
                            dollars=dollars / months, confidence="high",
                            text=[f"{len(fixable)} denials whose reason a corrected claim fixes; ${dollars:,.2f} recoverable now; {soon} with a deadline in the next 30 days.",
                                  "By reason: " + ", ".join(f"{k} {v}" for k, v in kinds.most_common())],
                            counts={"claims": len(fixable), "recoverable_now": round(dollars, 2), "deadline_30d": soon},
                            fix="Prepare corrected claims for a person to approve (the Denials agent)", claims=[f.claim_id for f in fixable]))
    return out


def underpayments(a) -> List[dict]:
    """Per payer x CPT (x price modifiers): allowed amounts against a robust baseline. A line is short when it's below
    median - 3 x MAD x 1.4826 and below 90% of the median. Needs 5 paid lines to form a baseline."""
    months = _months(a)
    by: Dict[Tuple[str, str, Tuple[str, ...]], List[Tuple[object, object, float]]] = defaultdict(list)
    for r, l in _lines(a):
        al_ = lm._allowed(l)
        if al_ is not None and al_ > 0:
            code, mods = lm._price_key(l)
            by[(_payer(r.payer), code, mods)].append((r, l, al_))
    out = []
    for (payer, code, mods), rows in by.items():
        if len(rows) < UNDERPAY_MIN_N:
            continue
        vals = [v for *_, v in rows]
        m, s = mining.median(vals), mining.mad(vals) * 1.4826
        floor = m - UNDERPAY_K * s if s > 0 else m * 0.9
        short = [(r, l, v) for r, l, v in rows if v < floor and v < 0.9 * m]
        if not short:
            continue
        gap = sum(m - v for *_, v in short)
        out.append(_finding("underpayment", (payer, code, mods), f"{payer} paid {len(short)} {code} lines below its usual rate", "rules",
                            dollars=gap / months, confidence="high" if len(rows) >= 15 else "medium",
                            text=[f"{payer}'s usual allowed amount for {code}{' ' + '+'.join(mods) if mods else ''}: median ${m:,.2f} (MAD-based spread ${s:,.2f}, {len(rows)} paid lines).",
                                  f"{len(short)} lines were allowed below ${max(floor, 0):,.2f}; ${gap:,.2f} short in total."],
                            counts={"paid_lines": len(rows), "short_lines": len(short), "median": round(m, 2), "mad_scaled": round(s, 2),
                                    "shortfall": round(gap, 2)},
                            fix="Send a reconsideration with the payer's own usual rate as evidence; check the contract",
                            claims=[r.claim_id for r, *_ in short]))
    return out


# ── workflow (variance) ─────────────────────────────────────────────────────────────────────────────────────────

def _short(task_key: str, n: int = 4) -> str:
    parts = task_key.split(" > ")
    names = [p.split(" | ")[-1] if " | " in p else p for p in parts]
    return " → ".join(names[:n]) + (" → …" if len(names) > n else "")


def workflow_findings(events: List[dict], hourly: float = DEFAULT_HOURLY) -> List[dict]:
    if not events:
        return []
    ts = mining.tasks(events)
    days = mining.observed_days(events)
    out = []
    for v in mining.variance(ts, days):
        worst = v["slow"][0]
        out.append(_finding("slow_task", v["task_key"], f"Some staff take {worst['ratio']}x as long as the clinic's fastest on: {_short(v['task_key'])}",
                            "variance", dollars=v["excess_hours_month"] * hourly, hours=v["excess_hours_month"],
                            confidence="high" if v["runs"] >= 60 else "medium",
                            text=[f"{v['staff']} people did this task {v['runs']} times. The clinic's best performers take {v['benchmark_min']} min (25th percentile of each person's median).",
                                  *[f"Staff {s['staff_ref'][:6]} ({s['role'].replace('_', ' ')}): {s['median_min']} min median over {s['runs']} runs, {s['ratio']}x; {s['excess_hours_month']} extra hours a month." for s in v["slow"][:3]]],
                            counts={"staff": v["staff"], "runs": v["runs"], "benchmark_min": v["benchmark_min"], "medians_min": v["medians_min"],
                                    "slow": [{k: s[k] for k in ("staff_ref", "role", "runs", "median_min", "ratio", "excess_hours_month")} for s in v["slow"]]},
                            fix="Have a fast performer show the slower ones their path (screen recording or side-by-side), and check for a missing shortcut or permission"))
    for r in mining.rework(ts, days):
        out.append(_finding("rework_loop", r["task_key"], f"{r['rate']:.0%} of runs loop back on: {_short(r['task_key'])}", "variance",
                            dollars=r["hours_month"] * hourly, hours=r["hours_month"], confidence="medium",
                            text=[f"{r['looped']} of {r['runs']} runs went back to a screen they had left; looping runs take {r['extra_min_per_loop']} min longer than the clinic's clean runs of the same task.",
                                  "Screens revisited most: " + ", ".join(r["loop_screens"])],
                            counts={k: r[k] for k in ("runs", "looped", "rate", "extra_min_per_loop", "hours_month")},
                            fix="Find what sends people back (usually a missing field caught late, or an edit the system rejects) and add the check up front"))
    for h in mining.handoffs(ts):
        out.append(_finding("slow_handoff", (h["from_role"], h["to_role"], h["screen"]),
                            f"Work waits {h['median_wait_hours']} h between {h['from_role'].replace('_', ' ')} and {h['to_role'].replace('_', ' ')}",
                            "variance", confidence="medium",
                            text=[f"{h['handoffs']} handoffs on {h['screen']}: median wait {h['median_wait_hours']} h; the fastest quarter of the same handoff waits {h['fastest_quarter_hours']} h or less.",
                                  "This is delay (days added to the revenue cycle), not extra staff hours."],
                            counts=dict(h), fix="Set a same-day pickup for this queue, or notify the next person when work lands"))
    for d in mining.double_entry(ts, days):
        out.append(_finding("double_entry", d["task_key"], f"The same task types into {len(d['apps'])} systems: {', '.join(d['apps'])}", "variance",
                            dollars=d["hours_month"] * hourly, hours=d["hours_month"], confidence="low",
                            text=[f"{d['runs']} runs edit fields in {', '.join(d['apps'])}; median {d['median_min']} min a run.",
                                  "Half of each run is counted as the second entry (values aren't observed, so this is an estimate)."],
                            counts={k: d[k] for k in ("runs", "median_min", "hours_month")} | {"apps": d["apps"]},
                            fix="Capture once and fill the second system (Autofill), after a person checks each fill"))
    return out


# ── putting it together ─────────────────────────────────────────────────────────────────────────────────────────

def run(a=None, events: Optional[List[dict]] = None, hourly: float = DEFAULT_HOURLY, peer_provider: Optional[peers.Provider] = None) -> List[dict]:
    """All findings for one clinic, ranked: weighted by reference point, then by monthly dollars and hours."""
    out: List[dict] = []
    if a is not None and (a.claims or a.remits):
        out += denial_patterns(a) + provider_denials(a) + payer_shifts(a) + rule_findings(a) + underpayments(a)
    out += workflow_findings(events or [], hourly)
    for f in out:
        f["peer"] = peers.compare(peer_provider, f)          # None until a real provider exists (minimum group 11)
    return rank(out)


def score(f: dict, hourly: float = DEFAULT_HOURLY) -> float:
    value = f["estimated_dollars"] + (f["estimated_hours_per_month"] * hourly if f["finding_type"] not in ("slow_task", "rework_loop", "double_entry") else 0)
    conf = {"high": 1.0, "medium": 0.8, "low": 0.5}.get(f["confidence"], 0.5)
    return round(value * REF_WEIGHT.get(f["reference_point_used"], 0.5) * conf + (5 if f["finding_type"] in ("payer_shift", "slow_handoff") else 0), 2)


def rank(fs: List[dict]) -> List[dict]:
    for f in fs:
        f["score"] = score(f)
    return sorted(fs, key=lambda f: (-f["score"], f["fingerprint"]))
