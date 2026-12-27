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
REF_WEIGHT = {"outcomes": 1.0, "rules": 0.9, "variance": 0.8, "volume": 0.7, "peers": 0.6}
# Findings that are opportunities, not problems: a clean clinic still has routine work worth handing to an agent.
OPPORTUNITIES = ("automation_candidate",)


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
            "evidence": {"text": text, "counts": counts, "claims": sorted(set(claims or []))[:500],
                         **({"task_key": key} if isinstance(key, str) and " > " in key else {})}}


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
                                    "carc": top_carc, "carc_kind": kind, "lift": round(lift, 2), "usual_paid": round(each, 2),
                                    "payer": payer, "code": code, "mods": mods},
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


SHIFT_P = 0.00135          # the one-sided tail of a 3-sigma limit


def _binom_tail(x: int, n: int, p: float) -> float:
    """P(X >= x) for X ~ Binomial(n, p)."""
    return max(0.0, 1.0 - sum(math.comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(x)))


def payer_shifts(a) -> List[dict]:
    """A p-chart per payer: weekly denial rate against the payer's own baseline weeks (all but the last two).
    Weeks are 7-day windows counted back from the newest date in the data, not calendar weeks: data that ends mid-week
    would otherwise leave a part-week of a few lines, where chance looks like a spike. A window is labelled with its
    last day; its fingerprint uses the calendar week of that day, so re-running a day later keeps the same finding."""
    import datetime as dt
    rows = []
    for r, l in _lines(a):
        d = r.date or l.dos or r.dos
        try:
            rows.append((dt.date.fromisoformat(d), _payer(r.payer), lm._denied(l)))
        except (TypeError, ValueError):
            continue
    if not rows:
        return []
    last = max(d for d, _, _ in rows)
    weeks: Dict[str, Dict[str, List[bool]]] = defaultdict(lambda: defaultdict(list))
    for day, payer, denied in rows:
        k = (last - day).days // 7
        weeks[payer][(last - dt.timedelta(days=7 * k)).isoformat()].append(denied)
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
        # Each recent window on its own, then the two together: a policy change that lasts two weeks shows on the
        # combined lines even where a single small week can't (same exact test, same bar).
        tries = [(w, ws[w], f"the 7 days to {w}") for w in recent]
        if len(recent) == 2:
            tries.append((recent[-1], ws[recent[0]] + ws[recent[1]], f"the 14 days to {recent[-1]}"))
        for w, lines, span in tries:
            n, x = len(lines), sum(lines)
            if n < CHART_MIN_N:
                continue
            ucl = p + 3 * math.sqrt(max(p * (1 - p), 1e-9) / n)
            # The decision uses the exact binomial tail, not the normal approximation behind the UCL: with a rare
            # outcome and a small week (3 denials in 20 lines at a 3% baseline) the approximation calls chance a spike.
            tail = _binom_tail(x, n, max(p, 1e-4))
            if x / n >= p + 0.1 and tail < SHIFT_P:
                wd = dt.date.fromisoformat(w)
                out.append(_finding("payer_shift", (payer, (wd - dt.timedelta(days=wd.weekday())).isoformat()),
                                    f"{payer}'s denial rate jumped to {x / n:.0%} in {span} (normally {p:.0%})",
                                    "outcomes", confidence="medium",
                                    text=[f"{span[0].upper() + span[1:]}: {x} of {n} lines denied ({x / n:.0%}). Over the {len(base_weeks)} weeks before, {p:.0%}. "
                                          f"The chance of this many denials at the usual rate is {tail:.1g}.",
                                          "A payer changing its edits or policy usually shows up like this before anyone notices."],
                                    counts={"week": w, "span_days": 14 if span.startswith("the 14") else 7, "lines": n, "denied": x, "rate": round(x / n, 3),
                                            "baseline_rate": round(p, 3), "ucl": round(ucl, 3), "p_value": float(f"{tail:.3g}")},
                                    fix=f"Check {payer}'s recent policy bulletins and the remark codes on these denials; hold similar claims until the cause is known"))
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

def task_name(task_key: str) -> str:
    """An everyday name from the screens only that task uses (screens.TASKS), else its path."""
    from clinic_program import screens
    return screens.known(task_key)[0] or _short(task_key)


def _short(task_key: str, n: int = 4) -> str:
    parts = task_key.split(" > ")
    names = [p.split(" | ")[-1] if " | " in p else p for p in parts]
    return " → ".join(names[:n]) + (" → …" if len(names) > n else "")


ROLE_MIN = 3          # a role is named in a finding only when at least this many people in it did the task


def _role_view(v: dict) -> List[dict]:
    """Slow staff grouped by role. Roles with fewer than ROLE_MIN people doing the task are pooled as "other staff", so a
    one-person role can't be read as that person. No staff reference leaves this function."""
    people: Dict[str, int] = v.get("people_by_role", {})
    groups: Dict[str, List[dict]] = defaultdict(list)
    for x in v["slow"]:
        r = x["role"] if people.get(x["role"], 0) >= ROLE_MIN and x["role"] != "unknown" else ""
        groups[r].append(x)
    out = []
    for r, xs in groups.items():
        out.append({"role_name": ("front desk staff" if r == "front_desk" else r.replace("_", " ") + "s") if r else "other staff", "named": bool(r),
                    "median_min": round(sorted(x["median_min"] for x in xs)[len(xs) // 2], 1),
                    "excess_hours_month": round(sum(x["excess_hours_month"] for x in xs), 1)})
    return sorted(out, key=lambda x: (not x["named"], -x["excess_hours_month"]))


# Work that ends in a clinician's judgement is never offered to an agent, however regular its screens look.
CLINICAL = {"visit note", "progress note", "progress notes", "vitals", "lab results", "results", "prescriptions", "medications", "problem list", "allergies", "immunizations", "lab orders"}


def workflow_findings(events: List[dict], hourly: float = DEFAULT_HOURLY) -> List[dict]:
    if not events:
        return []
    ts = mining.tasks(events)
    days = mining.observed_days(events)
    out = []
    from clinic_program.registry import is_insurance_check as has_agent
    for v in mining.variance(ts, days):
        # Reported by role, never by person: a manager reading "staff b4 is 4x slower" turns observation into
        # surveillance. A role is named only when at least ROLE_MIN people in it did the task; otherwise "some staff".
        roles = _role_view(v)
        worst = max(x["ratio"] for x in v["slow"])
        who = ", ".join(r["role_name"] for r in roles if r["named"]) or "some staff"
        out.append(_finding("slow_task", v["task_key"], f"This task takes {who} up to {worst}x as long as the clinic's fastest: {task_name(v['task_key'])}",
                            "variance", dollars=v["excess_hours_month"] * hourly, hours=v["excess_hours_month"],
                            confidence="high" if v["runs"] >= 60 else "medium",
                            text=[f"{v['staff']} people did this task {v['runs']} times. The clinic's fastest quarter take {v['benchmark_min']} min (25th percentile of each person's typical time).",
                                  *[(f"{r['role_name'].capitalize()}: typical {r['median_min']} min, {r['excess_hours_month']} extra hours a month across the role."
                                     if r["named"] else f"Other staff: {r['excess_hours_month']} extra hours a month.") for r in roles],
                                  "Shown by role, not by person. Each staff member can see their own numbers in the extension."],
                            counts={"staff": v["staff"], "runs": v["runs"], "benchmark_min": v["benchmark_min"],
                                    "by_role": [{k: r[k] for k in ("role_name", "named", "median_min", "excess_hours_month")} for r in roles]},
                            fix="Have someone in the fastest quarter walk the role through their path, and check for a missing shortcut or permission"))
    sent_back = mining.rejected_submit(ts, days)
    again = {r["task_key"] for r in sent_back}
    for r in mining.rework(ts, days):
        if r["task_key"] in again:
            continue                                      # the same loops, better explained: the system sent the work back
        out.append(_finding("rework_loop", r["task_key"], f"{r['rate']:.0%} of runs loop back on: {task_name(r['task_key'])}", "variance",
                            dollars=r["hours_month"] * hourly, hours=r["hours_month"], confidence="medium",
                            text=[f"{r['looped']} of {r['runs']} runs went back to a screen they had left; looping runs take {r['extra_min_per_loop']} min longer than the clinic's clean runs of the same task.",
                                  "Screens revisited most: " + ", ".join(s.split(" | ")[-1] for s in r["loop_screens"])],
                            counts={k: r[k] for k in ("runs", "looped", "rate", "extra_min_per_loop", "hours_month")},
                            fix="Find what sends people back (usually a missing field caught late, or an edit the system rejects) and add the check up front"))
    for h in mining.handoffs(ts):
        out.append(_finding("slow_handoff", (h["from_role"], h["to_role"], h["screen"]),
                            f"Work waits {h['median_wait_hours']} h between {h['from_role'].replace('_', ' ')} and {h['to_role'].replace('_', ' ')}",
                            "variance", confidence="medium",
                            text=[f"{h['handoffs']} handoffs on {h['screen'].split(' | ')[-1]}: median wait {h['median_wait_hours']} h; the fastest quarter of the same handoff waits {h['fastest_quarter_hours']} h or less.",
                                  "This is waiting time, not extra staff hours."],
                            counts=dict(h), fix="Set a same-day pickup for this queue, or notify the next person when work lands"))
    twice = [d for d in mining.double_entry(ts, days) if not ("payer-portal" in d["apps"] and has_agent({"path": d["task_key"].split(" > ")}))]      # looking someone up isn't entering them twice
    for d in twice:
        out.append(_finding("double_entry", d["task_key"], f"The same task types into {len(d['apps'])} systems: {', '.join('EHR' if a in ('ehr', 'openemr') else a.replace('-', ' ') for a in d['apps'])}" + ("" if "→" in task_name(d["task_key"]) else f" ({task_name(d['task_key']).lower()})"), "variance",
                            dollars=d["hours_month"] * hourly, hours=d["hours_month"], confidence="low",
                            text=[f"{d['runs']} runs edit fields in {', '.join(d['apps'])}; median {d['median_min']} min a run.",
                                  "Half of each run is counted as the second entry (values aren't observed, so this is an estimate)."],
                            counts={k: d[k] for k in ("runs", "median_min", "hours_month")} | {"apps": d["apps"]},
                            fix="Capture once and fill the second system (Autofill), after a person checks each fill"))
    out += _everyday(ts, events, days, hourly, sent_back, {d["task_key"] for d in twice})
    skipped = {x["evidence"]["counts"].get("short_key") for x in out}
    for c in mining.automation(ts, days):
        if c["task_key"] in skipped or _scr(c["path"][-1]) in CLINICAL:
            continue                                      # the same task with a step missing, already reported as that; or a clinician's decision
        out.append(_finding("automation_candidate", c["task_key"], f"Worth handing to an agent: {task_name(c['task_key'])} ({c['runs_month']} times a month)",
                            "volume", dollars=c["agent_hours_month"] * hourly, hours=c["agent_hours_month"], confidence="medium",
                            text=[f"Done about {c['runs_month']} times a month by {c['people']} people, typically {c['median_min']} min each: {c['hours_month']} hours a month.",
                                  f"{c['same_path']:.0%} of runs follow the same screens with a similar number of steps, so about {c['agent_hours_month']} of those hours are routine enough for an agent.",
                                  "Althais already has an agent for this task on test systems. Running it in your own EHR needs the EHR vendor's permission, and a person approves every run." if has_agent(c) else
                                  "Next step: someone who does it records it once with \"Record this task\" in the extension. Nothing runs until a person approves."],
                            counts={k: c[k] for k in ("runs", "runs_month", "median_min", "hours_month", "same_path", "routine", "agent_hours_month", "role", "people")}
                                   | {"path": c["path"]},
                            fix="Confirm, then let the insurance check agent do the routine ones and hand the rest to a person" if has_agent(c) else
                                "Confirm, then send a recording request: the extension asks the people in this role to record the task the next time they do it"))
    return out


def _scr(tpl: str) -> str:
    """A screen in words: its name, or the last part of its address."""
    nm = tpl.split(" | ")[-1] if " | " in tpl else tpl.rsplit("/", 1)[-1]
    return nm.replace(":id", "record").replace(":x", "screen") or "screen"


def _app_words(app: str) -> str:
    return "the EHR" if app in ("ehr", "openemr") else "the " + app.replace("-", " ")


def _lower(name: str) -> str:
    return name[:1].lower() + name[1:]


def _role(r: str) -> str:
    return "the front desk" if r == "front_desk" else r.replace("_", " ") + "s"


def _everyday(ts: List[dict], events: List[dict], days: int, hourly: float, sent_back: List[dict], typed_twice: set) -> List[dict]:
    """The rest of what goes wrong in an office. Same rule as above: counts and times from observed steps, by role, never by person."""
    out = []

    def add(ftype, key, title, text, counts, fix, hours=0.0, confidence="medium"):
        out.append(_finding(ftype, key, title, "variance", dollars=hours * hourly, hours=hours, confidence=confidence, text=text, counts=counts, fix=fix))
        if not isinstance(key, str) and counts.get("task_key"):
            out[-1]["evidence"]["task_key"] = counts["task_key"]
    for r in sent_back:
        n = task_name(r["task_key"])
        add("rejected_submit", r["task_key"], f"{r['rate']:.0%} get sent back and submitted again: {n}",
            [f"{r['sent_back']} of {r['runs']} submissions were changed and submitted a second time; those take {r['extra_min']} min longer."], dict(r),
            "Check for the usual reasons before the first submit, so it goes through once", r["hours_month"], "high" if r["runs"] >= 40 else "medium")
    for r in mining.status_chasing(ts, days):
        add("status_chasing", r["task_key"], f"Looked up {r['looks_month']} times a month with nothing to do yet: {task_name(r['task_key'])}",
            [f"{r['runs']} visits that only looked: nothing typed, nothing sent. About {r['per_person_day']:g} times a day for each person who does it, {r['median_min']} min each."], dict(r),
            "Have it checked automatically and tell someone only when the answer changes", r["hours_month"])
    for r in mining.abandoned(ts, days):
        add("abandoned", r["task_key"], f"{r['rate']:.0%} are started and not finished: {task_name(r['task_key'])}",
            [f"{r['stopped']} of {r['runs']} runs typed something in and then stopped, most often on the {_scr(r['stops_at'])} screen. Each had taken about {r['median_min']} min.",
             "Althais can't see whether someone finished it later by phone or on paper."], dict(r),
            f"Find out what's missing at the {_scr(r['stops_at'])} step and collect it before starting", r["hours_month"], "low")
    for r in mining.after_hours(ts, events, days):
        few = "" if r["people"] >= ROLE_MIN else " Too few people to name the role."
        add("after_hours", r["task_key"], f"{r['share']:.0%} is done after hours: {task_name(r['task_key'])}",
            [f"{r['late']} of {r['runs']} runs started well outside the hours the clinic is otherwise busy: about {r['hours_month']} hours a month." + few], dict(r, role=r["role"] if r["people"] >= ROLE_MIN else ""),
            "Find what keeps it from being done during the day (time between patients, typing) and shorten or move that", r["hours_month"])
    for r in mining.one_person(ts, days):
        add("one_person", r["task_key"], f"Only one person does this: {task_name(r['task_key'])}",
            [f"All {r['runs']} runs over {r['days_seen']} days were by the same one of {r['role_size']} people in that role. If they're out, it waits.", "Shown so it can be covered, not to judge anyone: Althais doesn't say who."],
            {k: v for k, v in r.items()}, "Show a second person how it's done (recording it once with the extension works)", 0.0)
    for r in mining.skipped_step(ts, days):
        short = " > ".join(s for s in r["task_key"].split(" > ") if s != r["screen"])
        add("skipped_step", r["task_key"], f"{r['rate']:.0%} skip the {_scr(r['screen'])} step: {task_name(r['task_key'])}",
            [f"{r['skipped']} of {r['runs']} runs went past the {_scr(r['screen'])} screen that the rest stop at: about {r['skipped_month']} a month.", "Some may be right to skip it. Althais sees the screens, not the reason."],
            dict(r, short_key=short), f"Add a reminder at the {_scr(r['screen'])} step, or agree when it can be skipped", 0.0)
    for r in mining.copy_paste(ts, days):
        if r["task_key"] in typed_twice:
            continue
        add("copy_paste", r["task_key"], f"Copied by hand from {_app_words(r['from'])} to {_app_words(r['to'])}: {task_name(r['task_key'])}",
            [f"{r['copied']} of {r['runs']} runs copy in one system and paste into another; {r['median_min']} min a run.", "Half of each run is counted as the copying (what was copied is never read, so this is an estimate)."], dict(r),
            "Capture it once and fill the second system (Autofill), after a person checks it", r["hours_month"], "low")
    for r in mining.searching(ts, days):
        add("searching", r["task_key"], f"{r['share']:.0%} of the time goes to finding the record: {task_name(r['task_key'])}",
            [f"The typical run searches {r['searches']:g} times and spends {r['median_min']} min searching."], dict(r),
            "Open the record straight from the list the work comes from, instead of searching for it", r["hours_month"])
    for r in mining.backlog(ts, days):
        add("backlog", ("queue", r["screen"]), f"{_scr(r['screen']).capitalize()} pile up: {r['in_day']:g} a day come in, {r['done_day']:g} get picked up",
            [f"Work landed on this screen from {_role(r['from_role'])} faster than {_role(r['to_role'])} picked it up, on most days: about {r['grows_month']} more waiting each month.", "Counted from screens opened, so work picked up another way isn't seen."], dict(r),
            "Give the queue a daily owner and time, or have the routine ones answered from a template")
    for r in mining.interrupted(ts, days):
        add("interrupted", r["task_key"], f"{r['rate']:.0%} are interrupted part way: {task_name(r['task_key'])}",
            [f"{r['interrupted']} of {r['runs']} runs had another whole task in the middle, usually: {_lower(task_name(r['by']))}." + (f" Those runs take {r['extra_min']} min longer, not counting the interruption itself." if r["extra_min"] >= .2 else "")], dict(r),
            "Give one person at a time the interruptions (phones, walk-ins) so the others can finish", r["hours_month"])
    for r in mining.waiting_on(ts, days):
        add("waiting_on", (r["task_key"], r["app"]), f"Staff wait {r['median_min']} min each time on {_app_words(r['app'])}: {task_name(r['task_key'])}",
            [f"In {r['waited']} of {r['runs']} runs nobody touched the keyboard for a minute or more with {_app_words(r['app'])} open: {r['hours_month']} hours a month."], dict(r),
            "Let the request run in the background and hand back the answer", r["hours_month"], "low")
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


# priced from their own hours already: the hours aren't counted a second time
TIMED = ("slow_task", "rework_loop", "double_entry", "automation_candidate", "rejected_submit", "status_chasing", "abandoned", "after_hours", "copy_paste", "searching", "interrupted", "waiting_on")


def score(f: dict, hourly: float = DEFAULT_HOURLY) -> float:
    value = f["estimated_dollars"] + (f["estimated_hours_per_month"] * hourly if f["finding_type"] not in TIMED else 0)
    conf = {"high": 1.0, "medium": 0.8, "low": 0.5}.get(f["confidence"], 0.5)
    return round(value * REF_WEIGHT.get(f["reference_point_used"], 0.5) * conf + (5 if f["finding_type"] in ("payer_shift", "slow_handoff", "one_person", "skipped_step", "backlog") else 0), 2)


def rank(fs: List[dict]) -> List[dict]:
    for f in fs:
        f["score"] = score(f)
    return sorted(fs, key=lambda f: (-f["score"], f["fingerprint"]))
