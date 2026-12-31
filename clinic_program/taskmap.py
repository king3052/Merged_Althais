"""What the discovery agent saw: the clinic's work as a map of tasks, from the same events the findings come from.

Every number is counted from observed steps, none is estimated by a model. People are counts only: a role is named when
at least three people in it did the task (discover.ROLE_MIN), and no staff reference leaves this module."""
from __future__ import annotations

import bisect
from collections import defaultdict
from typing import Dict, List

from clinic_program import discover, mining, screens

FLAG = {"automation_candidate": "Agent could do it", "rework_loop": "Loops back", "slow_task": "Uneven", "double_entry": "Typed twice",
        "rejected_submit": "Sent back", "status_chasing": "Checked over and over", "abandoned": "Not finished", "after_hours": "After hours", "one_person": "One person only",
        "skipped_step": "Step skipped", "copy_paste": "Copied by hand", "searching": "Searching", "backlog": "Piling up", "interrupted": "Interrupted", "waiting_on": "Waiting"}


def _screen(tpl: str) -> dict:
    app, rest = tpl.split(":", 1)
    path, _, name = rest.partition(" | ")
    return {"app": "EHR" if app in ("ehr", "openemr") else app.replace("-", " "), "screen": name or path}


def _where(runs: List[dict], by_session: Dict, path: List[str]) -> List[dict]:
    """Median seconds spent on each screen of the task's usual path, over the runs that follow it."""
    spent: Dict[int, List[int]] = defaultdict(list)
    runs = [r for r in runs if r["path"] == path][-400:]         # the latest few hundred settle a median
    for r in runs:
        mine, at = by_session[r["staff_ref"]]
        evs = mine[bisect.bisect_left(at, r["start"]):bisect.bisect_right(at, r["end"])]
        i, t0 = 0, evs[0]["ts"]
        for e in evs[1:]:
            if i + 1 < len(path) and e["screen_template"] == path[i + 1]:
                spent[i].append(e["ts"] - t0)
                i, t0 = i + 1, e["ts"]
        spent[i].append(r["end"] - t0)
    return [dict(_screen(s), seconds=round(mining.median(spent[i]) / 1000) if spent[i] else 0) for i, s in enumerate(path)]


def _by_day(events: List[dict], runs: List[dict], shift, keys: List[str]) -> List[dict]:
    """Each working day that was watched: steps, pieces of work, hours, and the hours of each task in `keys` (same order). Counts only."""
    per: Dict[object, dict] = defaultdict(lambda: {"steps": 0, "runs": 0, "ms": 0, "tasks": [0] * len(keys)})
    at = {k: i for i, k in enumerate(keys)}
    for e in events:
        per[mining._day(e["ts"], shift)]["steps"] += 1
    for r in runs:
        d = per[mining._day(r["start"], shift)]
        d["runs"] += 1
        d["ms"] += r["ms"]
        if r["task_key"] in at:
            d["tasks"][at[r["task_key"]]] += r["ms"]
    usual = mining.median([d["steps"] for d in per.values()]) if per else 0      # the same working days mining.observed_days counts
    return [{"day": str(k), "steps": d["steps"], "runs": d["runs"], "hours": round(d["ms"] / 3_600_000, 2), "tasks": [round(x / 3_600_000, 2) for x in d["tasks"]]}
            for k, d in sorted(per.items()) if d["steps"] >= usual * 0.1]


def build(events: List[dict], findings: List[dict]) -> dict:
    """events as observation.events() returns them; findings as findings.ranked() returns them."""
    if not events:
        return {"steps": 0, "days": 0, "people": 0, "apps": [], "runs": 0, "tasks": [], "stages": [], "by_day": [], "findings": 0}
    ts, days = mining.tasks(events), mining.observed_days(events)
    by_staff: Dict[str, List[dict]] = defaultdict(list)
    for e in sorted(events, key=lambda e: e["ts"]):
        by_staff[e["staff_ref"]].append(e)
    by_staff = {k: (v, [e["ts"] for e in v]) for k, v in by_staff.items()}
    flags: Dict[str, List[dict]] = defaultdict(list)
    for f in findings:
        key = f.get("task_key") or ((f.get("evidence") or {}).get("counts") or {}).get("task_key") or ""
        if key and f["finding_type"] in FLAG:
            flags[key].append({"finding": f["id"], "label": FLAG[f["finding_type"]]})
    by_key: Dict[str, List[dict]] = defaultdict(list)
    for t in ts:
        by_key[t["task_key"]].append(t)
    out = []
    for key, runs in by_key.items():
        if len(runs) < 5:
            continue                                      # too rare to say anything about
        paths: Dict[str, int] = defaultdict(int)
        role_people: Dict[str, set] = defaultdict(set)
        for r in runs:
            paths[" > ".join(r["path"])] += 1
            role_people[r["role"]].add(r["staff_ref"])
        top = max(paths.items(), key=lambda kv: kv[1])
        role, who = max(role_people.items(), key=lambda kv: len(kv[1]))
        n_month = mining.per_month(len(runs), days)
        med = mining.median([r["ms"] for r in runs])
        out.append({"key": key, "stage": screens.known(key)[1], "name": discover.task_name(key), "runs": len(runs), "runs_month": round(n_month), "median_min": round(med / 60000, 1),
                    "hours_month": round(med / 3_600_000 * n_month, 1), "people": len({r["staff_ref"] for r in runs}),
                    "role": role.replace("_", " ") if len(who) >= discover.ROLE_MIN and role != "unknown" else "staff",
                    "same_path": round(top[1] / len(runs), 2), "ways": len(paths), "apps": sorted({_screen(s)["app"] for r in runs for s in r["path"]}),
                    "path": _where(runs, by_staff, top[0].split(" > ")), "flags": flags.get(key, [])})
    out.sort(key=lambda t: -t["hours_month"])
    line = []                                             # the clinic's work from booking to paid, in the order it happens
    for sid, label in screens.STAGES:
        mine = [t for t in out if t["stage"] == sid]
        line.append({"id": sid, "label": label, "tasks": len(mine), "hours_month": round(sum(t["hours_month"] for t in mine)),
                     "problems": sum(1 for f in findings if f.get("stage") == sid and f["finding_type"] not in discover.OPPORTUNITIES)})
    return {"steps": len(events), "days": days, "stages": line, "people": len(by_staff), "apps": sorted({a for t in out for a in t["apps"]}), "runs": len(ts), "tasks": out,
            "by_day": _by_day(events, ts, getattr(days, "shift", 0), [t["key"] for t in out]), "findings": len(findings)}


_CACHE: Dict[str, tuple] = {}


def for_org(db, org: str) -> dict:
    """build() for a clinic, remembered until its steps or its findings change (two weeks of steps take seconds to read)."""
    from sqlalchemy import func, select

    from clinic_program import findings, observation
    from clinic_program.models import ProgramFinding, WorkflowEvent
    n, last = db.execute(select(func.count(), func.max(WorkflowEvent.id)).where(WorkflowEvent.org_key == org)).one()
    fs = db.execute(select(func.count(), func.max(ProgramFinding.id)).where(ProgramFinding.org_key == org, ProgramFinding.status.in_(("proposed", "confirmed", "dispatched")))).one()
    # while people are working the count moves all the time: the picture may lag by up to 2% of the steps
    have = _CACHE.get(org)
    if have and have[0] == tuple(fs) and n >= have[1] and n - have[1] <= have[1] * 0.02:
        return have[2]
    out = build(observation.events(db, org) if last else [], findings.ranked(db, org))
    if len(_CACHE) > 200:
        _CACHE.clear()
    _CACHE[org] = (tuple(fs), n, out)
    return out
