"""Process mining over workflow events. Pure functions: no database, no model, every number is arithmetic on the events.

Vocabulary:
    task        one person's run of steps: a session split where they stopped for IDLE_MS, or finished one thing and began another.
                (The observers' task_start/task_end are about one form on one page, not about the job, and are left out.)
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
LOOP_MIN_RATE, LOOP_MIN_RUNS, LOOP_SURE = 0.2, 10, 0.15
HANDOFF_MIN, HANDOFF_SLOW_MS = 5, 2 * 3600_000
DOUBLE_MIN_RUNS, DOUBLE_MIN_HOURS = 10, 2.0


def median(xs: List[float]) -> float:
    return float(st.median(xs)) if xs else 0.0


def mad(xs: List[float]) -> float:
    """Median absolute deviation (raw; multiply by 1.4826 for a normal-consistent scale)."""
    if not xs:
        return 0.0
    m = median(xs)
    return median([abs(x - m) for x in xs])


def at_least(x: int, n: int, z: float = 1.645) -> float:
    """The rate this could really be at the low end (Wilson's 95% one-sided bound): 10 of 48 looks like 21%, but chance alone
    gets there from 13%. A share is only reported when even this low end is a problem."""
    if n <= 0:
        return 0.0
    p = x / n
    return max(0.0, (p + z * z / (2 * n) - z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5) / (1 + z * z / n))


def quantile(xs: List[float], q: float) -> float:
    if not xs:
        return 0.0
    ys = sorted(xs)
    pos = (len(ys) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(ys) - 1)
    return ys[lo] + (ys[hi] - ys[lo]) * (pos - lo)


SHELLS = ("/main/tabs/main.php", "/encounter/encounter_top.php")      # OpenEMR's page around its tabs: not a screen of its own


def tasks(events: List[dict]) -> List[dict]:
    """Events (any order) -> tasks: {staff_ref, role, start, end, ms, steps, path, task_key, apps, edit_apps, loops, ...}.

    Several passes over the same events. The first splits where people stopped, and where something was submitted and something new begun.
    That shows which screens begin a task at this clinic; the next also split when one of those comes up, which separates the
    quick looks and the work given up, since nothing is submitted at the end of those."""
    by_session: Dict[Tuple[str, str], List[dict]] = defaultdict(list)
    for e in events:
        if e["action_type"] not in ("task_start", "task_end") and not e["screen_template"].split(" | ")[0].endswith(SHELLS):
            by_session[(e["staff_ref"], e["session_id"])].append(e)
    for evs in by_session.values():
        evs.sort(key=lambda e: e["ts"])
    inside = _inside_steps(by_session.values())
    starts, runs = frozenset(), _split(by_session, inside, frozenset())
    for _ in range(3):                                    # each pass splits better, so the next knows better what begins a task
        now = _starts([t for run in runs for t in run])
        if now == starts:
            break
        starts = now
        runs = _split(by_session, inside, starts)
    return untangle([t for t in rejoin(runs) if not t.get("glance")])


def _split(by_session: Dict[Tuple[str, str], List[dict]], inside: set, starts: frozenset) -> List[List[dict]]:
    out = []
    for (staff, _), evs in by_session.items():
        mine: List[dict] = []
        cur: List[dict] = []
        waits: List[dict] = []                            # hands off the keyboard for a minute or more, inside this run

        def close():
            _settle(cur)
            for part in _looks(cur) if cur else ():
                t = _task(staff, part, [w for w in waits if part[0]["ts"] <= w["ts"] <= part[-1]["ts"]] if len(part) < len(cur) else waits)
                if t:
                    mine.append(t)
            waits.clear()
        for e in evs:
            if e["action_type"] in ("idle_start", "idle_end"):
                if cur:
                    waits.append(e)
                continue
            if cur and (e["ts"] - cur[-1]["ts"] > IDLE_MS or _new_task(cur, e, inside, starts)):
                close()
                cur = []
            cur.append(e)
        close()
        out.append(mine)
    return out


def _looks(cur: List[dict]) -> List[List[dict]]:
    """Going back to the first screen again and again can be one job being corrected, or the same thing being looked up over and over.
    What tells them apart is how it ends: a job is submitted or typed into; a look never is, so each look is its own run."""
    if any(e["action_type"] in ("submit", "edit", "paste") for e in cur):
        return [cur]
    out: List[List[dict]] = [[]]
    for e in cur:
        if out[-1] and e["screen_template"] == cur[0]["screen_template"] != out[-1][-1]["screen_template"]:
            out.append([])
        out[-1].append(e)
    return out


START_MIN, START_SHARE = 8, 0.7


def _starts(ts: List[dict]) -> frozenset:
    """Screens that begin a task here: first in at least START_MIN runs, and first most times they come up. A call can come at any
    moment, so a screen that begins an interruption is often in the middle of something else: it counts too when it always leads to the
    same next screen but comes after all sorts of things."""
    first: Dict[str, int] = defaultdict(int)
    seen: Dict[str, int] = defaultdict(int)
    ends: Dict[str, int] = defaultdict(int)
    prev: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    nxt: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for t in ts:
        if t.get("glance"):
            continue
        p = t["path"]
        first[p[0]] += 1
        ends[p[-1]] += len(p) > 1
        for s in set(p):
            seen[s] += 1
        for a, b in zip(p, p[1:]):
            prev[b][a] += 1
            nxt[a][b] += 1

    def begins(s: str, n: int) -> bool:
        if n < START_MIN:
            return False
        if n / seen[s] >= START_SHARE:
            return True
        if ends[s] / seen[s] > 0.1:
            return False                                  # where one person's work ends and another's begins (a queue): not a cut
        after, before = nxt[s], prev[s]
        return bool(n / seen[s] >= 0.3 and after and before and max(after.values()) / sum(after.values()) >= 0.8 and max(before.values()) / sum(before.values()) <= 0.7)
    return frozenset(s for s, n in first.items() if begins(s, n))


def _cut(t: dict, parts: List[Tuple[str, ...]]) -> List[dict]:
    """One run as several, back to back, when they share no screens. Time and typing go to the part whose screen they were on."""
    out, at = [], t["start"]
    for k, part in enumerate(parts):
        last = k == len(parts) - 1
        ms = max(t["end"] - at, 0) if last else min(sum(t["spent"].get(s, 0) for s in set(part)), max(t["end"] - at, 0))
        apps = {s.split(":", 1)[0] for s in part}
        typed = [s for s in t["typed_on"] if s in part]
        out.append(dict(t, path=list(part), task_key=" > ".join(dict.fromkeys(part)), first=part[0], last=part[-1], loops=len(part) - len(set(part)), start=at, end=at + ms, ms=ms,
                        typed_on=typed, edits=len(typed), edit_apps=sorted({s.split(":", 1)[0] for s in typed}), apps=sorted(apps), spent={s: v for s, v in t["spent"].items() if s in part},
                        waiting={w: v for w, v in t["waiting"].items() if w in apps}, submits=t["submits"] if last else 0, resubmits=t["resubmits"] if last else 0,
                        copy_apps=[x for x in t["copy_apps"] if x in apps], paste_apps=[x for x in t["paste_apps"] if x in apps]))
        at += ms
    return out


def _unglue(run: List[dict], own: set, whole: dict) -> List[dict]:
    """The first half of a cut task glued to what cut it: "recalls, schedule, patient, payment" then "schedule, appointment". Only when
    the second half of the glued run is a task here, and the first half plus the next run is one too."""
    out = []
    for i, t in enumerate(run):
        p, nxt = tuple(t["path"]), run[i + 1] if i + 1 < len(run) else None
        parts = [t]
        if nxt and t["submits"] and nxt["submits"] and len(p) >= 3 and nxt["start"] - t["end"] <= IDLE_MS:
            c = tuple(nxt["path"])
            for k in range(1, len(p) - 1):
                a, b = p[:k], p[k:]
                full = a + (c[1:] if c[0] == a[-1] else c)
                if b in own and full in own and full != c and not set(b) & set(full) and min(whole[b], whole[full]) >= COMMON_RUNS:
                    parts = _cut(t, [a, b])
                    break
        out += parts
    return out


def rejoin(sessions: List[List[dict]]) -> List[dict]:
    """A task cut in two by something else (they took a call, then carried on): the first half was never submitted, and what follows
    the call picks up at the same screen and completes a path this clinic is seen doing whole."""
    whole: Dict[Tuple[str, ...], int] = defaultdict(int)
    for run in sessions:
        for t in run:
            if t["submits"]:
                whole[tuple(t["path"])] += 1
    own = {p for p, n in whole.items() if n >= COMMON_RUNS and len(p) >= 2}
    out = []
    for run in sessions:
        run = _unglue(run, own, whole)
        i = 0
        while i < len(run):
            a = run[i]
            if i + 2 < len(run) and not a["submits"]:
                b, c = run[i + 1], run[i + 2]
                pa, pc = tuple(a["path"]), tuple(c["path"])
                full = pa + (pc[1:] if pc[0] == pa[-1] else pc)
                if c["submits"] and b["submits"] and c["start"] - a["end"] <= IDLE_MS + b["ms"] and whole.get(full, 0) >= COMMON_RUNS and not set(b["path"]) & set(full):
                    a.pop("glance", None)
                    m = dict(a, path=list(full), task_key=" > ".join(dict.fromkeys(full)), last=full[-1], loops=len(full) - len(set(full)), end=c["end"], ms=a["ms"] + c["ms"],
                             steps=a["steps"] + c["steps"], submits=c["submits"], resubmits=c["resubmits"], edits=a["edits"] + c["edits"], apps=sorted(set(a["apps"]) | set(c["apps"])),
                             edit_apps=sorted(set(a["edit_apps"]) | set(c["edit_apps"])), copy_apps=sorted(set(a["copy_apps"]) | set(c["copy_apps"])),
                             paste_apps=sorted(set(a["paste_apps"]) | set(c["paste_apps"])), typed_on=sorted(set(a["typed_on"]) | set(c["typed_on"])),
                             spent={s: a["spent"].get(s, 0) + c["spent"].get(s, 0) for s in full}, waiting={**a["waiting"], **c["waiting"]}, interrupted_by=b["task_key"])
                    out += [m, dict(b, interrupting=True)]
                    i += 3
                    continue
            out.append(a)
            i += 1
    return out


STEP_MIN, STEP_SHARE, NEXT_SHARE = 6, 0.6, 0.85


def _inside_steps(sessions) -> set:
    """Pairs (submit on X, then Y) that are a step inside a task here, not the end of one (search, then the record): Y is what
    follows a submit on X most of the time, and Y hardly ever comes up any other way (or X is hardly ever left for anything but Y, not even a break). A screen people also open first thing, after a
    break or after something else is the start of new work, however often it happens to follow X."""
    after: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    came: Dict[str, int] = defaultdict(int)
    sent: Dict[str, int] = defaultdict(int)               # every time a stretch of submitting on X was left, for anything or for a break
    for evs in sessions:
        prev = None
        for e in evs:
            if e["action_type"] in ("idle_start", "idle_end", "click", "focus"):
                continue
            if prev is not None and prev["action_type"] == "submit" and e["action_type"] == "view" and (e["screen_template"] == prev["screen_template"] or e["ts"] - prev["ts"] <= LAND_MS):
                continue                                  # the page reloading, or going somewhere by itself, after the submit
            if prev is not None and prev["action_type"] == "submit" and (e["screen_template"] != prev["screen_template"] or e["ts"] - prev["ts"] > IDLE_MS):
                sent[prev["screen_template"]] += 1
            if prev is None or e["screen_template"] != prev["screen_template"]:
                came[e["screen_template"]] += 1
                if prev is not None and prev["action_type"] == "submit" and e["ts"] - prev["ts"] <= IDLE_MS:
                    after[prev["screen_template"]][e["screen_template"]] += 1
            prev = e
    return {(x, y) for x, ys in after.items() for y, n in ys.items() if n >= STEP_MIN and n / sum(ys.values()) >= STEP_SHARE and (n / came[y] >= STEP_SHARE or n / max(sent[x], 1) >= NEXT_SHARE)}


LAND_MS = 2_500                            # a page that changes this soon after a submit went there by itself


def _sent(cur: List[dict]) -> Optional[int]:
    """Where the run was submitted, if nothing has been done since: clicks, a field clicked into, the page reloading and the page it
    went to by itself don't count as doing something."""
    for i in range(len(cur) - 1, -1, -1):
        a = cur[i]["action_type"]
        if a == "submit":
            return i if all(x["action_type"] != "view" or x["screen_template"] == cur[i]["screen_template"] or x["ts"] - cur[i]["ts"] <= LAND_MS for x in cur[i + 1:]) else None
        if a not in ("click", "focus", "view"):
            return None
    return None


def _settle(cur: List[dict]) -> None:
    """A page that a save moved on to by itself, and that nobody did anything on, isn't a step of the task."""
    i = 0
    while i < len(cur):
        if cur[i]["action_type"] == "submit":
            s, k = cur[i]["screen_template"], i + 1
            while k < len(cur) and cur[k]["screen_template"] == s and cur[k]["action_type"] in ("click", "focus", "view"):
                k += 1
            if k < len(cur) and cur[k]["action_type"] == "view" and cur[k]["ts"] - cur[i]["ts"] <= LAND_MS and cur[k]["screen_template"].split(":", 1)[0] == s.split(":", 1)[0]:
                y, m = cur[k]["screen_template"], k
                while m < len(cur) and cur[m]["screen_template"] == y and cur[m]["action_type"] in ("click", "focus", "view"):
                    m += 1
                if m == len(cur) or cur[m]["screen_template"] != y:
                    del cur[k:m]
        i += 1


def _new_task(cur: List[dict], e: dict, inside: set, starts: frozenset) -> bool:
    """People at a busy desk go straight from one thing to the next, with no pause to split on. A task ends when it was submitted
    and the next step is somewhere new, or back where this run began. Going back to a screen in the middle of the run is a correction."""
    last, here = cur[-1], e["screen_template"]
    if here == last["screen_template"] or e["action_type"] == "submit":
        return False
    at = _sent(cur)
    if at is not None and e["ts"] - cur[at]["ts"] <= LAND_MS and e["action_type"] == "view" and here.split(":", 1)[0] == cur[at]["screen_template"].split(":", 1)[0]:
        return False                                      # the page moved on by itself
    if at is None:
        been = {x["screen_template"] for x in cur}
        if here in starts and here not in been:
            return True                                   # something that always begins a task: what came before was left as it was
        return False
    if here == cur[0]["screen_template"]:
        return True
    return here not in {x["screen_template"] for x in cur[:at + 1]} and (cur[at]["screen_template"], here) not in inside


def _task(staff: str, evs: List[dict], waits: Optional[List[dict]] = None) -> Optional[dict]:
    screens = [e["screen_template"] for e in evs]
    path: List[str] = []
    for s in screens:
        if not path or path[-1] != s:
            path.append(s)
    glance = len(path) < 2 and sum(1 for e in evs if e["action_type"] != "focus") < 3               # not a task, unless something cut in and it goes on afterwards (rejoin)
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
            "steps": sum(1 for e in evs if e["action_type"] not in ("click", "focus")), "path": path, "task_key": " > ".join(key), "first": path[0], "last": path[-1],
            "apps": sorted(apps), "edit_apps": sorted(edit_apps), "loops": loops, **_inside(evs, waits or []), **({"glance": True} if glance else {})}


IDLE_NOTICE_MS = 60_000                    # the observers call it idle after a minute without a key or a click


def _inside(evs: List[dict], waits: List[dict]) -> dict:
    """What happened inside a run, beyond its path: time per screen, submits, copying across systems, and waiting."""
    spent: Dict[str, int] = defaultdict(int)
    for a, b in zip(evs, evs[1:]):
        spent[a["screen_template"]] += max(b["ts"] - a["ts"], 0)
    spent[evs[-1]["screen_template"]] += int(evs[-1].get("duration_ms") or 0)
    acts = [e["action_type"] for e in evs]
    app = lambda e: e["screen_template"].split(":", 1)[0]   # noqa: E731
    waiting: Dict[str, int] = defaultdict(int)
    open_at = None
    for w in waits:
        if w["action_type"] == "idle_start":
            open_at = w
        elif open_at is not None:
            waiting[app(open_at)] += max(w["ts"] - open_at["ts"], 0) + IDLE_NOTICE_MS
            open_at = None
    # a submit that had to be done again: submitted, then changed something, then submitted on that same screen once more
    again, last = 0, {}
    for i, e in enumerate(evs):
        if e["action_type"] == "submit":
            s = e["screen_template"]
            if s in last and any(x["action_type"] in ("edit", "paste") or x["screen_template"] != s for x in evs[last[s] + 1:i]):
                again += 1
            last[s] = i
    return {"spent": dict(spent), "submits": acts.count("submit"), "resubmits": again, "edits": acts.count("edit") + acts.count("paste"),
            "copy_apps": sorted({app(e) for e in evs if e["action_type"] == "copy"}), "paste_apps": sorted({app(e) for e in evs if e["action_type"] == "paste"}),
            "typed_on": sorted({e["screen_template"] for e in evs if e["action_type"] in ("edit", "paste")}),
            "waiting": dict(waiting)}


COMMON_RUNS = 8          # a path seen this often is "a task here", when working out what interrupted what


def untangle(ts: List[dict]) -> List[dict]:
    """A run of one task with another whole task in the middle of it (a phone call during a booking) is two runs, not a third
    kind of task. Splits those, using only paths this clinic is seen doing on their own, and marks the interrupted one."""
    by_path: Dict[Tuple[str, ...], int] = defaultdict(int)
    for t in ts:
        by_path[tuple(t["path"])] += 1
    common = {p for p, n in by_path.items() if n >= COMMON_RUNS and len(p) >= 2}
    if len(common) < 2:
        return ts
    heads: Dict[str, List[Tuple[str, ...]]] = defaultdict(list)
    for p in common:
        heads[p[0]].append(p)
    out = []
    for t in ts:
        path = tuple(t["path"])
        hit = None
        if len(path) >= 4:
            for i in range(1, len(path) - 1):
                for inner in heads.get(path[i], ()):
                    k = i + len(inner)
                    if k >= len(path) or path[i:k] != inner:
                        continue
                    rest = path[:i] + (path[k + 1:] if path[k] == path[i - 1] else path[k:])
                    # both parts must be things done here on their own, and the interrupted one more often than this mix of the two
                    if rest in common and not set(rest) & set(inner) and by_path[rest] > by_path[path]:
                        hit = (rest, inner, i, k)
                        break
                if hit:
                    break
        if hit is None:
            out += _two_in_a_row(t, path, common, by_path) or [t]
            continue
        rest, inner, _, _ = hit
        took = sum(t["spent"].get(s, 0) for s in set(inner) - set(rest))
        mine = dict(t, path=list(rest), task_key=" > ".join(dict.fromkeys(rest)), first=rest[0], last=rest[-1], loops=len(rest) - len(set(rest)),
                    ms=max(t["ms"] - took, 0), interrupted_by=" > ".join(dict.fromkeys(inner)), spent={s: v for s, v in t["spent"].items() if s in rest},
                    apps=sorted({s.split(":", 1)[0] for s in rest}))
        other = dict(t, path=list(inner), task_key=" > ".join(dict.fromkeys(inner)), first=inner[0], last=inner[-1], loops=len(inner) - len(set(inner)),
                     ms=took, spent={s: v for s, v in t["spent"].items() if s in inner}, apps=sorted({s.split(":", 1)[0] for s in inner}), interrupting=True)
        for part, own in ((mine, set(rest)), (other, set(inner))):              # what was typed belongs to the task whose screen it was typed on
            part["typed_on"] = [s for s in t["typed_on"] if s in own]
            part["edit_apps"] = sorted({s.split(":", 1)[0] for s in part["typed_on"]})
            part["edits"] = len(part["typed_on"])
        out += [mine, other]
    return out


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
    shift: int = 0                       # the clinic's quietest hour (UTC): where its day begins


def _d(ts: int, days) -> int:
    """Which of the clinic's own days a time falls in."""
    return int((ts / 3_600_000 - getattr(days, "shift", 0)) // 24)


def observed_days(events: List[dict]) -> int:
    """Working days observed. A day with only a handful of steps (under a tenth of the usual) isn't one: counting it would
    shrink every monthly number."""
    per: Dict[object, int] = defaultdict(int)
    shift = _night(events)
    for e in events:
        per[_day(e["ts"], shift)] += 1
    usual = median(list(per.values())) if per else 0
    out = Days(max(1, sum(1 for n in per.values() if n >= usual * 0.1)))
    out.month, out.shift = days_per_month(events), shift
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
        looped = [r for r in runs if r["loops"] > 0 and not r.get("resubmits")]       # a sent-back submit is its own finding
        clean = [r for r in runs if r["loops"] == 0]
        rate = len(looped) / len(runs)
        if rate < LOOP_MIN_RATE or len(clean) < max(3, 0.1 * len(runs)) or at_least(len(looped), len(runs)) < LOOP_SURE:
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
        if len(t["edit_apps"]) >= 2 and not set(t["paste_apps"]) - set(t["copy_apps"] or t["paste_apps"]):       # copied across: copy_paste says it better
            by_key[t["task_key"]].append(t)
    out = []
    for key, runs in by_key.items():
        if len(runs) < DOUBLE_MIN_RUNS:
            continue
        m = median([r["ms"] for r in runs])
        # the time spent re-typing is unknown without values; count half the task as the second entry (stated as such)
        hours = (m / 2) / 3_600_000 * per_month(len(runs), days)
        if hours < DOUBLE_MIN_HOURS:
            continue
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


def _two_in_a_row(t: dict, path: Tuple[str, ...], common: set, by_path: dict) -> List[dict]:
    """One run that is really two known tasks back to back, with nothing submitted in between (a look, then the next job)."""
    if path in common and by_path[path] >= 2 * COMMON_RUNS:
        return []
    for i in range(2, len(path) - 1):
        a, b = path[:i], path[i:]
        if a in common and b in common and not set(a) & set(b) and min(by_path[a], by_path[b]) > by_path[path]:
            return _cut(t, [a, b])
    return []


# ── the rest of what goes wrong in an office ────────────────────────────────────────────────────────────────────
# Each compares a task with the same clinic's own other runs of it, and says nothing under its minimum number of runs.

def _groups(ts: List[dict]) -> Dict[str, List[dict]]:
    by: Dict[str, List[dict]] = defaultdict(list)
    for t in ts:
        by[t["task_key"]].append(t)
    return by


def _name(tpl: str) -> str:
    return tpl.split(" | ")[-1] if " | " in tpl else ""


CHASE_MIN_RUNS, CHASE_LOOK_SHARE, CHASE_PER_DAY, CHASE_MIN_HOURS = 15, 0.7, 2.5, 1.5


def status_chasing(ts: List[dict], days: int) -> List[dict]:
    """Looking something up again and again without doing anything: runs with no typing and no submit, several a person a day."""
    out = []
    for key, runs in _groups(ts).items():
        look = [r for r in runs if not r["edits"] and not r["submits"] and not r["paste_apps"]]
        if len(look) < CHASE_MIN_RUNS or len(look) / len(runs) < CHASE_LOOK_SHARE:
            continue
        per: Dict[Tuple[str, int], int] = defaultdict(int)
        for r in look:
            per[(r["staff_ref"], _d(r["start"], days))] += 1
        each = median(list(per.values()))
        med = median([r["ms"] for r in look])
        hours = med / 3_600_000 * per_month(len(look), days)
        if each < CHASE_PER_DAY or hours < CHASE_MIN_HOURS:
            continue
        out.append({"task_key": key, "runs": len(look), "looks_month": round(per_month(len(look), days)), "per_person_day": round(each, 1),
                    "median_min": round(med / 60000, 1), "hours_month": round(hours, 1), "screen": max(look[0]["path"], key=lambda s: sum(r["spent"].get(s, 0) for r in look))})
    return sorted(out, key=lambda x: -x["hours_month"])


GIVEUP_MIN, GIVEUP_RATE, GIVEUP_SURE = 8, 0.15, 0.1


def abandoned(ts: List[dict], days: int) -> List[dict]:
    """Started, typed into, then left: runs that stop part way down a path other runs finish with a submit."""
    done: Dict[Tuple[str, ...], List[dict]] = defaultdict(list)
    for t in ts:
        if t["submits"] and t["loops"] == 0:
            done[tuple(t["path"])].append(t)
    whole = {p: rs for p, rs in done.items() if len(rs) >= GIVEUP_MIN and len(p) >= 2}
    stops: Dict[Tuple[str, ...], List[dict]] = defaultdict(list)
    for t in ts:
        p = tuple(t["path"])
        if t["submits"] or not t["edits"] or t["resubmits"]:
            continue
        # left on the last screen without sending it, or part way down (not where that shorter path is a task of its own)
        fits = [p] if p in whole else [w for w in whole if len(p) < len(w) and w[:len(p)] == p and len(p) >= 2]
        if len(fits) == 1:                                # only when it can be just one task
            stops[fits[0]].append(t)
    out = []
    for w, rs in stops.items():
        rate = len(rs) / (len(rs) + len(whole[w]))
        if len(rs) < GIVEUP_MIN or rate < GIVEUP_RATE or at_least(len(rs), len(rs) + len(whole[w])) < GIVEUP_SURE:
            continue
        med = median([r["ms"] for r in rs])
        at: Dict[str, int] = defaultdict(int)
        for r in rs:
            at[r["last"]] += 1
        out.append({"task_key": " > ".join(dict.fromkeys(w)), "runs": len(rs) + len(whole[w]), "stopped": len(rs), "rate": round(rate, 2), "stops_at": max(at, key=at.get),
                    "median_min": round(med / 60000, 1), "hours_month": round(med / 3_600_000 * per_month(len(rs), days), 1)})
    return sorted(out, key=lambda x: -x["hours_month"])


LATE_MIN_RUNS, LATE_SHARE, LATE_MIN_HOURS, LATE_MARGIN_H = 10, 0.2, 2.0, 1.0


def working_hours(events: List[dict]) -> Tuple[float, float, int]:
    """(start, end, shift): the clinic's day as this data shows it, in hours after its quietest hour. An hour counts when at least
    a third as many people are working in it as in the busiest hour."""
    shift = _night(events)
    there: Dict[int, set] = defaultdict(set)
    for e in events:
        h = (e["ts"] / 3_600_000 - shift) % 24
        there[int(h)].add((e["staff_ref"], int((e["ts"] / 3_600_000 - shift) // 24)))
    if not there:
        return 0.0, 24.0, shift
    top = max(len(v) for v in there.values())
    # the block around the busiest hour: evening work with a quiet gap before it is not part of the day
    peak = max(there, key=lambda h: len(there[h]))
    lo = hi = peak
    while lo > 0 and len(there.get(lo - 1, ())) >= top / 3:
        lo -= 1
    while hi < 23 and len(there.get(hi + 1, ())) >= top / 3:
        hi += 1
    return float(lo), float(max(hi + 1, min(lo + 9, 24))), shift           # nobody's day is shorter than nine hours: a quiet afternoon isn't "after hours"


FULL_DAY_MS = 8 * 3_600_000


class _Shift:
    def __init__(self, shift: int):
        self.shift = shift


def after_hours(ts: List[dict], events: List[dict], days: int) -> List[dict]:
    """A task much of whose work happens well outside the clinic's own day (notes finished at night)."""
    lo, hi, shift = working_hours(events)
    if hi - lo >= 16:
        return []                                         # open round the clock: there's no "after hours"
    began: Dict[Tuple[str, int], float] = {}              # when each person started that day: a shift that begins at four isn't overtime at seven
    for e in events:
        who = (e["staff_ref"], _d(e["ts"], _Shift(shift)))
        began[who] = min(began.get(who, e["ts"]), e["ts"])

    def long_day(r: dict) -> bool:
        return r["start"] - began[(r["staff_ref"], _d(r["start"], _Shift(shift)))] >= FULL_DAY_MS
    out = []
    for key, runs in _groups(ts).items():
        late = [r for r in runs if (long_day(r) or (r["start"] / 3_600_000 - shift) % 24 < lo) and not lo - LATE_MARGIN_H <= (r["start"] / 3_600_000 - shift) % 24 < hi + LATE_MARGIN_H]
        if len(late) < LATE_MIN_RUNS or len(late) / len(runs) < LATE_SHARE:
            continue
        hours = sum(r["ms"] for r in late) / len(late) / 3_600_000 * per_month(len(late), days)
        if hours < LATE_MIN_HOURS:
            continue
        role: Dict[str, int] = defaultdict(int)
        for r in late:
            role[r["role"]] += 1
        out.append({"task_key": key, "runs": len(runs), "late": len(late), "share": round(len(late) / len(runs), 2), "hours_month": round(hours, 1),
                    "people": len({r["staff_ref"] for r in late}), "role": max(role, key=role.get)})
    return sorted(out, key=lambda x: -x["hours_month"])


ONE_MIN_RUNS, ONE_MIN_DAYS, ONE_MIN_HOURS, ONE_ROLE_SIZE = 12, 4, 2.0, 3


def one_person(ts: List[dict], days: int) -> List[dict]:
    """A regular task only one person ever does, in a role that has others: when they're away it stops. The person is never named."""
    size: Dict[str, set] = defaultdict(set)
    for t in ts:
        size[t["role"]].add(t["staff_ref"])
    out = []
    for key, runs in _groups(ts).items():
        who = {r["staff_ref"] for r in runs}
        role = runs[0]["role"]
        if len(runs) < ONE_MIN_RUNS or len(who) != 1 or role == "unknown" or len(size[role]) < ONE_ROLE_SIZE:
            continue
        on = {_d(r["start"], days) for r in runs}
        hours = median([r["ms"] for r in runs]) / 3_600_000 * per_month(len(runs), days)
        if len(on) < min(ONE_MIN_DAYS, int(days)) or hours < ONE_MIN_HOURS:
            continue
        out.append({"task_key": key, "runs": len(runs), "role": role, "role_size": len(size[role]), "days_seen": len(on), "hours_month": round(hours, 1)})
    return sorted(out, key=lambda x: -x["hours_month"])


SKIP_MIN, SKIP_LO, SKIP_HI = 8, 0.12, 0.5


def skipped_step(ts: List[dict], days: int) -> List[dict]:
    """The same task with one screen left out: most runs stop at it, a share go straight past."""
    by: Dict[Tuple[str, ...], List[dict]] = defaultdict(list)
    for t in ts:
        by[tuple(dict.fromkeys(t["path"]))].append(t)
    out = []
    for full, runs in by.items():
        if len(full) < 3 or len(runs) < 2 * SKIP_MIN:
            continue
        for i in range(1, len(full)):
            short = full[:i] + full[i + 1:]
            miss = by.get(short, [])
            if i == len(full) - 1:                        # stopping before the last screen is only a skip if they finished
                miss = [m for m in miss if m["submits"]]
            if len(miss) < SKIP_MIN or len(short) < 2:
                continue
            roles = {r["role"] for r in runs}
            miss = [m for m in miss if m["role"] in roles]
            rate = len(miss) / (len(miss) + len(runs))
            both = {r["staff_ref"] for r in runs} & {m["staff_ref"] for m in miss}
            if len(miss) < SKIP_MIN or not SKIP_LO <= rate <= SKIP_HI or not both:
                continue                                  # done by different people: two tasks, not one with a step missing
            out.append({"task_key": " > ".join(full), "screen": full[i], "runs": len(miss) + len(runs), "skipped": len(miss), "rate": round(rate, 2),
                        "skipped_month": round(per_month(len(miss), days))})
    return sorted(out, key=lambda x: -x["skipped_month"])


COPY_MIN_RUNS, COPY_SHARE = 10, 0.5


def copy_paste(ts: List[dict], days: int) -> List[dict]:
    """Carried by hand: copied in one system and pasted into another, in most runs. (Typing into both is double_entry.)"""
    out = []
    for key, runs in _groups(ts).items():
        hand = [r for r in runs if set(r["paste_apps"]) - set(r["copy_apps"]) and r["copy_apps"]]
        if len(hand) < COPY_MIN_RUNS or len(hand) / len(runs) < COPY_SHARE:
            continue
        med = median([r["ms"] for r in hand])
        frm = max((a for r in hand for a in r["copy_apps"]), key=[a for r in hand for a in r["copy_apps"]].count)
        to = [a for r in hand for a in r["paste_apps"] if a != frm]
        if not to:
            continue
        out.append({"task_key": key, "runs": len(runs), "copied": len(hand), "from": frm, "to": max(to, key=to.count), "median_min": round(med / 60000, 1),
                    "hours_month": round(med / 2 / 3_600_000 * per_month(len(hand), days), 1)})
    return sorted(out, key=lambda x: -x["hours_month"])


SEARCH_NAMES = {"patient search", "search", "search results", "code search", "finder"}
SEARCH_MIN_RUNS, SEARCH_SHARE, SEARCH_MIN_HOURS = 12, 0.3, 2.0


def searching(ts: List[dict], days: int) -> List[dict]:
    """Time spent finding the record instead of working on it: two or more searches in the typical run, and a third of its time."""
    out = []
    for key, runs in _groups(ts).items():
        if len(runs) < SEARCH_MIN_RUNS:
            continue
        times = median([sum(1 for s in r["path"] if _name(s) in SEARCH_NAMES) for r in runs])
        ms = [sum(v for s, v in r["spent"].items() if _name(s) in SEARCH_NAMES) for r in runs]
        share = median([m / r["ms"] if r["ms"] else 0 for m, r in zip(ms, runs)])
        hours = median(ms) / 3_600_000 * per_month(len(runs), days)
        if times < 2 or share < SEARCH_SHARE or hours < SEARCH_MIN_HOURS:
            continue
        out.append({"task_key": key, "runs": len(runs), "searches": round(times, 1), "share": round(share, 2), "median_min": round(median(ms) / 60000, 1), "hours_month": round(hours, 1)})
    return sorted(out, key=lambda x: -x["hours_month"])


AGAIN_MIN_RUNS, AGAIN_RATE, AGAIN_SURE = 10, 0.15, 0.1


def rejected_submit(ts: List[dict], days: int) -> List[dict]:
    """Submitted, sent back, fixed and submitted again."""
    out = []
    for key, runs in _groups(ts).items():
        sent = [r for r in runs if r["submits"]]
        back = [r for r in sent if r["resubmits"]]
        first = [r for r in sent if not r["resubmits"]]
        if len(sent) < AGAIN_MIN_RUNS or not first or len(back) < 4 or len(back) / len(sent) < AGAIN_RATE or at_least(len(back), len(sent)) < AGAIN_SURE:
            continue
        extra = max(median([r["ms"] for r in back]) - median([r["ms"] for r in first]), 0)
        out.append({"task_key": key, "runs": len(sent), "sent_back": len(back), "rate": round(len(back) / len(sent), 2), "extra_min": round(extra / 60000, 1),
                    "hours_month": round(extra / 3_600_000 * per_month(len(back), days), 1)})
    return sorted(out, key=lambda x: -x["hours_month"])


PILE_MIN_DAYS, PILE_MIN_IN, PILE_DONE, PILE_DAYS_SHARE = 4, 5.0, 0.8, 0.75


def backlog(ts: List[dict], days: int) -> List[dict]:
    """A queue that grows: more work lands on a screen each day than anyone picks up from it, most days."""
    inn: Dict[str, Dict[int, int]] = defaultdict(lambda: defaultdict(int))
    got: Dict[str, Dict[int, int]] = defaultdict(lambda: defaultdict(int))
    giver: Dict[str, set] = defaultdict(set)
    taker: Dict[str, set] = defaultdict(set)
    key: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for t in ts:
        d = _d(t["start"], days)
        if t["submits"] or t["edits"]:
            inn[t["last"]][d] += 1
            giver[t["last"]].add(t["role"])
        got[t["first"]][d] += 1
        taker[t["first"]].add(t["role"])
        key[t["first"]][t["task_key"]] += 1
    all_days = sorted({_d(t["start"], days) for t in ts})
    out = []
    for s, by_day in inn.items():
        if s not in got or len(all_days) < PILE_MIN_DAYS or not (taker[s] - giver[s]):
            continue                                      # the people who put work there also start there: not a queue
        a, b = sum(by_day.values()), sum(got[s].values())
        if a / len(all_days) < PILE_MIN_IN or b < 5 or b > a * PILE_DONE:
            continue
        if sum(1 for d in all_days if by_day.get(d, 0) > got[s].get(d, 0)) / len(all_days) < PILE_DAYS_SHARE:
            continue
        out.append({"screen": s, "in_day": round(a / len(all_days), 1), "done_day": round(b / len(all_days), 1), "grows_month": round(per_month(a - b, days)),
                    "from_role": sorted(giver[s])[0], "to_role": sorted(taker[s] - giver[s])[0], "task_key": max(key[s], key=key[s].get)})
    return sorted(out, key=lambda x: -x["grows_month"])


INT_MIN, INT_RATE = 8, 0.15


def interrupted(ts: List[dict], days: int) -> List[dict]:
    """A task that often has another whole task in the middle of it. The cost is the extra time the interrupted runs take."""
    out = []
    for key, runs in _groups([t for t in ts if not t.get("interrupting")]).items():
        cut = [r for r in runs if r.get("interrupted_by")]
        whole = [r for r in runs if not r.get("interrupted_by")]
        if len(cut) < INT_MIN or not whole or len(cut) / len(runs) < INT_RATE:
            continue
        by: Dict[str, int] = defaultdict(int)
        for r in cut:
            by[r["interrupted_by"]] += 1
        extra = max(median([r["ms"] for r in cut]) - median([r["ms"] for r in whole]), 0)
        out.append({"task_key": key, "runs": len(runs), "interrupted": len(cut), "rate": round(len(cut) / len(runs), 2), "by": max(by, key=by.get), "extra_min": round(extra / 60000, 1),
                    "hours_month": round(extra / 3_600_000 * per_month(len(cut), days), 1)})
    return sorted(out, key=lambda x: -x["interrupted"])


WAIT_MIN_RUNS, WAIT_SHARE, WAIT_MIN_HOURS = 10, 0.4, 1.5


def waiting_on(ts: List[dict], days: int) -> List[dict]:
    """Minutes with a system open and nothing to do in it, in the typical run of a task (a slow portal, a phone queue)."""
    out = []
    for key, runs in _groups(ts).items():
        apps = {a for r in runs for a in r["waiting"]}
        for a in apps:
            ws = [r["waiting"][a] for r in runs if r["waiting"].get(a)]
            if len(ws) < WAIT_MIN_RUNS or len(ws) / len(runs) < WAIT_SHARE:
                continue
            hours = median(ws) / 3_600_000 * per_month(len(ws), days)
            if hours >= WAIT_MIN_HOURS:
                out.append({"task_key": key, "app": a, "runs": len(runs), "waited": len(ws), "median_min": round(median(ws) / 60000, 1), "hours_month": round(hours, 1)})
    return sorted(out, key=lambda x: -x["hours_month"])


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
