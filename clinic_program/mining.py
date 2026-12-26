"""Process mining over workflow events. Pure functions: no database, no model, every number is arithmetic on the events.

Vocabulary:
    task        one person's run of steps: a session split where they stopped for IDLE_MS, or by task_start/task_end
    path        the task's screens in order with consecutive repeats collapsed
    task_key    the path with revisits removed (first-visit order): "the same task" however many loops it took
    rework      a screen revisited after leaving it, inside one task (A -> B -> A)
    handoff     a task ending on a screen and the next task on that same screen by someone in another role: the wait
                between them is how long work sat in that queue
    double entry  a task that edits in two or more applications: the same facts typed twice is the usual reason

Hours per month = runs per observed working day x 21.7 working days x minutes per run / 60.
"""
from __future__ import annotations

import statistics as st
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

IDLE_MS = 5 * 60_000
WORKDAYS_PER_MONTH = 21.7
MIN_STAFF, MIN_RUNS_EACH = 3, 5            # variance needs at least 3 people with 5 runs each of the same task
SLOW_RATIO, MIN_EXCESS_HOURS = 1.5, 2.0     # flagged: a person's median >= 1.5x the benchmark and >= 2 hours/month extra
LOOP_MIN_RATE, LOOP_MIN_RUNS = 0.2, 10
HANDOFF_MIN, HANDOFF_SLOW_MS = 5, 2 * 3600_000
DOUBLE_MIN_RUNS = 10


def median(xs: List[float]) -> float:
    return float(st.median(xs)) if xs else 0.0


def mad(xs: List[float]) -> float:
    """Median absolute deviation (raw; multiply by 1.4826 for a normal-consistent scale)."""
    if not xs:
        return 0.0
    m = median(xs)
    return median([abs(x - m) for x in xs])


def quantile(xs: List[float], q: float) -> float:
    if not xs:
        return 0.0
    ys = sorted(xs)
    pos = (len(ys) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(ys) - 1)
    return ys[lo] + (ys[hi] - ys[lo]) * (pos - lo)


def tasks(events: List[dict]) -> List[dict]:
    """Events (any order) -> tasks: {staff_ref, role, start, end, ms, steps, path, task_key, apps, edit_apps, loops}."""
    by_session: Dict[Tuple[str, str], List[dict]] = defaultdict(list)
    for e in events:
        by_session[(e["staff_ref"], e["session_id"])].append(e)
    out = []
    for (staff, _), evs in by_session.items():
        evs.sort(key=lambda e: e["ts"])
        cur: List[dict] = []

        def close():
            if cur:
                t = _task(staff, cur)
                if t:
                    out.append(t)
        for e in evs:
            if cur and (e["ts"] - cur[-1]["ts"] > IDLE_MS or e["action_type"] == "task_start" or cur[-1]["action_type"] == "task_end"):
                close()
                cur = []
            if e["action_type"] in ("idle_start", "idle_end"):
                continue
            cur.append(e)
        close()
    return out


def _task(staff: str, evs: List[dict]) -> Optional[dict]:
    screens = [e["screen_template"] for e in evs]
    path: List[str] = []
    for s in screens:
        if not path or path[-1] != s:
            path.append(s)
    if len(path) < 2 and len(evs) < 3:
        return None                                       # a glance, not a task
    key, loops, seen = [], 0, set()
    for s in path:
        if s in seen:
            loops += 1
        else:
            seen.add(s)
            key.append(s)
    start, end = evs[0]["ts"], evs[-1]["ts"] + int(evs[-1].get("duration_ms") or 0)
    apps = {s.split(":", 1)[0] for s in screens}
    edit_apps = {e["screen_template"].split(":", 1)[0] for e in evs if e["action_type"] in ("edit", "paste")}
    roles = [e.get("role") or "unknown" for e in evs]
    return {"staff_ref": staff, "role": max(set(roles), key=roles.count), "start": start, "end": end, "ms": max(end - start, 0),
            "steps": len(evs), "path": path, "task_key": " > ".join(key), "first": path[0], "last": path[-1],
            "apps": sorted(apps), "edit_apps": sorted(edit_apps), "loops": loops}


def _night(events: List[dict]) -> int:
    """The hour (UTC) in the middle of the clinic's longest quiet stretch: where one working day ends and the next begins.
    Events are in UTC, so without this an evening shift in Texas would count as two days."""
    busy = [0] * 24
    for e in events:
        busy[int(e["ts"] // 3_600_000) % 24] += 1
    if not any(busy):
        return 0
    best, at = -1, 0
    for h in range(24):
        n = 0
        while n < 24 and busy[(h + n) % 24] == 0:
            n += 1
        if n > best:
            best, at = n, (h + n // 2) % 24
    return at if best > 0 else min(range(24), key=lambda h: busy[h])


def _day(ts: int, shift: int):
    import datetime as dt
    return dt.datetime.utcfromtimestamp(ts / 1000 - shift * 3600).date()


def days_per_month(events: List[dict]) -> float:
    """Working days in a month for this clinic: 21.7 on weekdays only; more if it was seen working on Saturdays or Sundays."""
    per: Dict[object, int] = defaultdict(int)
    shift = _night(events)
    for e in events:
        per[_day(e["ts"], shift)] += 1
    usual = median(list(per.values())) if per else 0
    weekend = {d.weekday() for d, n in per.items() if n >= usual * 0.1 and d.weekday() > 4}
    return WORKDAYS_PER_MONTH + len(weekend) * 30.4 / 7


class Days(int):
    """A number of observed days that also knows how many working days a month this clinic has."""
    month: float = WORKDAYS_PER_MONTH


def observed_days(events: List[dict]) -> int:
    """Working days observed. A day with only a handful of steps (under a tenth of the usual) isn't one: counting it would
    shrink every monthly number."""
    per: Dict[object, int] = defaultdict(int)
    shift = _night(events)
    for e in events:
        per[_day(e["ts"], shift)] += 1
    usual = median(list(per.values())) if per else 0
    out = Days(max(1, sum(1 for n in per.values() if n >= usual * 0.1)))
    out.month = days_per_month(events)
    return out


def per_month(runs: int, days: int) -> float:
    return runs / max(days, 1) * getattr(days, "month", WORKDAYS_PER_MONTH)


def variance(ts: List[dict], days: int) -> List[dict]:
    """The same task done by different people: each person's median against the clinic's best performers
    (the 25th percentile of the per-person medians). Returns one result per task with at least one slow person.
    Only clean runs (no loop back) are compared: looping is reported once, by rework(), not again as a slow person."""
    out = []
    by_key: Dict[str, List[dict]] = defaultdict(list)
    for t in ts:
        if t["loops"] == 0:
            by_key[t["task_key"]].append(t)
    for key, runs in by_key.items():
        per_staff: Dict[str, List[dict]] = defaultdict(list)
        for t in runs:
            per_staff[t["staff_ref"]].append(t)
        eligible = {s: rs for s, rs in per_staff.items() if len(rs) >= MIN_RUNS_EACH}
        if len(eligible) < MIN_STAFF:
            continue
        meds = {s: median([r["ms"] for r in rs]) for s, rs in eligible.items()}
        bench = quantile(list(meds.values()), 0.25)
        if bench <= 0:
            continue
        slow = []
        for s, m in meds.items():
            if m >= bench * SLOW_RATIO:
                n_month = per_month(len(eligible[s]), days)
                excess_h = (m - bench) / 3_600_000 * n_month
                if excess_h >= MIN_EXCESS_HOURS:
                    slow.append({"staff_ref": s, "role": eligible[s][0]["role"], "runs": len(eligible[s]), "median_min": round(m / 60000, 1),
                                 "ratio": round(m / bench, 1), "excess_hours_month": round(excess_h, 1)})
        if slow:
            slow.sort(key=lambda x: -x["excess_hours_month"])
            people = defaultdict(int)
            for rs in eligible.values():
                people[rs[0]["role"]] += 1
            out.append({"task_key": key, "staff": len(eligible), "runs": sum(len(r) for r in eligible.values()), "people_by_role": dict(people),
                        "benchmark_min": round(bench / 60000, 1), "slow": slow,
                        "excess_hours_month": round(sum(x["excess_hours_month"] for x in slow), 1),
                        "medians_min": sorted(round(v / 60000, 1) for v in meds.values())})
    return sorted(out, key=lambda x: -x["excess_hours_month"])


def rework(ts: List[dict], days: int) -> List[dict]:
    """Tasks where screens are revisited often: the loop rate, and the extra time looping runs take over clean ones.
    The benchmark is the clinic's own clean runs of the same task."""
    out = []
    by_key: Dict[str, List[dict]] = defaultdict(list)
    for t in ts:
        by_key[t["task_key"]].append(t)
    for key, runs in by_key.items():
        if len(runs) < LOOP_MIN_RUNS:
            continue
        looped = [r for r in runs if r["loops"] > 0]
        clean = [r for r in runs if r["loops"] == 0]
        rate = len(looped) / len(runs)
        if rate < LOOP_MIN_RATE or not clean:
            continue
        extra = max(median([r["ms"] for r in looped]) - median([r["ms"] for r in clean]), 0)
        hours = extra / 3_600_000 * per_month(len(looped), days)
        out.append({"task_key": key, "runs": len(runs), "looped": len(looped), "rate": round(rate, 2),
                    "extra_min_per_loop": round(extra / 60000, 1), "hours_month": round(hours, 1),
                    "loop_screens": _loop_screens(looped)})
    return sorted(out, key=lambda x: -x["hours_month"])


def _loop_screens(runs: List[dict]) -> List[str]:
    c: Dict[str, int] = defaultdict(int)
    for r in runs:
        seen = set()
        for s in r["path"]:
            if s in seen:
                c[s] += 1
            seen.add(s)
    return [s for s, _ in sorted(c.items(), key=lambda kv: -kv[1])[:3]]


def handoffs(ts: List[dict]) -> List[dict]:
    """Where work waits between roles: a task by role A ends on screen S; the next task that starts on S by someone in
    role B (within 24 hours) picks it up. Median wait per (A, B, S); the clinic's fastest quarter of the same handoff is
    the benchmark. Delay, not labor: reported in hours of waiting, not staff hours."""
    import bisect
    known = [t for t in ts if t["role"] != "unknown"]
    by_first: Dict[str, List[dict]] = defaultdict(list)
    for t in known:
        by_first[t["first"]].append(t)
    for v in by_first.values():
        v.sort(key=lambda t: t["start"])
    keys = {s: [t["start"] for t in v] for s, v in by_first.items()}
    waits: Dict[Tuple[str, str, str], List[int]] = defaultdict(list)
    for a in known:
        cand, starts = by_first.get(a["last"], []), keys.get(a["last"], [])
        i = bisect.bisect_left(starts, a["end"])
        while i < len(cand) and cand[i]["start"] - a["end"] <= 24 * 3600_000:
            b = cand[i]
            if b["role"] != a["role"]:
                waits[(a["role"], b["role"], a["last"])].append(b["start"] - a["end"])
                break
            i += 1
    out = []
    for (ra, rb, screen), ws in waits.items():
        if len(ws) < HANDOFF_MIN:
            continue
        m = median(ws)
        if m < HANDOFF_SLOW_MS:
            continue
        out.append({"from_role": ra, "to_role": rb, "screen": screen, "handoffs": len(ws), "median_wait_hours": round(m / 3_600_000, 1),
                    "fastest_quarter_hours": round(quantile(ws, 0.25) / 3_600_000, 1)})
    return sorted(out, key=lambda x: -x["median_wait_hours"])


def double_entry(ts: List[dict], days: int) -> List[dict]:
    """Tasks that type into two or more applications: likely the same facts entered twice (Autofill's job)."""
    by_key: Dict[str, List[dict]] = defaultdict(list)
    for t in ts:
        if len(t["edit_apps"]) >= 2:
            by_key[t["task_key"]].append(t)
    out = []
    for key, runs in by_key.items():
        if len(runs) < DOUBLE_MIN_RUNS:
            continue
        m = median([r["ms"] for r in runs])
        # the time spent re-typing is unknown without values; count half the task as the second entry (stated as such)
        hours = (m / 2) / 3_600_000 * per_month(len(runs), days)
        out.append({"task_key": key, "runs": len(runs), "apps": sorted({a for r in runs for a in r["edit_apps"]}),
                    "median_min": round(m / 60000, 1), "hours_month": round(hours, 1)})
    return sorted(out, key=lambda x: -x["hours_month"])


def variants(ts: List[dict]) -> List[dict]:
    """The process's variants: how many distinct paths each task takes, and the most common one."""
    by_key: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for t in ts:
        by_key[t["task_key"]][" > ".join(t["path"])] += 1
    out = []
    for key, paths in by_key.items():
        total = sum(paths.values())
        top = max(paths.items(), key=lambda kv: kv[1])
        out.append({"task_key": key, "runs": total, "variants": len(paths), "top_path_share": round(top[1] / total, 2)})
    return sorted(out, key=lambda x: -x["runs"])


# ── automation candidates: frequent, time-consuming tasks done the same way most of the time ─────────────────────

AUTO_MIN_RUNS, AUTO_MIN_HOURS, AUTO_MIN_SAME = 15, 4.0, 0.6


def automation(ts: List[dict], days: int) -> List[dict]:
    """Tasks worth recording once and handing to an agent: done often (AUTO_MIN_RUNS+ runs), adding up to AUTO_MIN_HOURS+
    a month, and routine: most runs follow the same path of screens (AUTO_MIN_SAME+) with a similar number of steps.
    'Routine' is the share of runs on the most common path x how steady the step count is; the hours an agent could take
    over are estimated as total hours x that routine share (a run that strays from the path stays with a person)."""
    out = []
    by_key: Dict[str, List[dict]] = defaultdict(list)
    for t in ts:
        by_key[t["task_key"]].append(t)
    for key, runs in by_key.items():
        if len(runs) < AUTO_MIN_RUNS:
            continue
        paths: Dict[str, int] = defaultdict(int)
        for r in runs:
            paths[" > ".join(r["path"])] += 1
        top_path, top_n = max(paths.items(), key=lambda kv: kv[1])
        same = top_n / len(runs)
        steps = [r["steps"] for r in runs]
        mean = sum(steps) / len(steps)
        cv = (sum((s - mean) ** 2 for s in steps) / len(steps)) ** 0.5 / mean if mean else 1.0
        routine = same * (0.5 + 0.5 * max(0.0, 1 - cv))
        med = median([r["ms"] for r in runs])
        n_month = per_month(len(runs), days)
        hours = med / 3_600_000 * n_month
        if same < AUTO_MIN_SAME or hours < AUTO_MIN_HOURS:
            continue
        roles: Dict[str, int] = defaultdict(int)
        for r in runs:
            roles[r["role"]] += 1
        out.append({"task_key": key, "path": top_path.split(" > "), "runs": len(runs), "runs_month": round(n_month),
                    "median_min": round(med / 60000, 1), "hours_month": round(hours, 1), "same_path": round(same, 2),
                    "routine": round(routine, 2), "agent_hours_month": round(hours * routine, 1),
                    "role": max(roles.items(), key=lambda kv: kv[1])[0], "people": len({r["staff_ref"] for r in runs})})
    return sorted(out, key=lambda x: -x["agent_hours_month"])


def about(ts: List[dict], staff_ref: str) -> List[dict]:
    """One person's own tasks against the clinic's fastest quarter (only where 3+ people did the task, so the benchmark
    says nothing about any one colleague). For the staff member themselves; never shown to a manager."""
    out = []
    by_key: Dict[str, List[dict]] = defaultdict(list)
    for t in ts:
        by_key[t["task_key"]].append(t)
    for key, runs in by_key.items():
        mine = [r for r in runs if r["staff_ref"] == staff_ref]
        if not mine:
            continue
        per: Dict[str, List[float]] = defaultdict(list)
        for r in runs:
            if r["loops"] == 0:
                per[r["staff_ref"]].append(r["ms"])
        meds = [median(v) for v in per.values() if len(v) >= 3]
        out.append({"task_key": key, "runs": len(mine), "my_median_min": round(median([r["ms"] for r in mine]) / 60000, 1),
                    "loops": sum(1 for r in mine if r["loops"]),
                    "fastest_quarter_min": round(quantile(meds, 0.25) / 60000, 1) if len(meds) >= MIN_STAFF else None})
    return sorted(out, key=lambda x: -x["runs"])
