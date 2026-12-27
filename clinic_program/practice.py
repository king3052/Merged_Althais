"""Practice clinics: made-up offices with made-up problems hidden in them, to find out what the discovery agent misses or imagines.

    python -m clinic_program.practice                 200 clinics: how many hidden problems were found, how many findings were wrong
    python -m clinic_program.practice --from 5000     different clinics (numbers never used while tuning)

Every clinic is random: its tasks (which screens, in which systems, how long, how often), its people and their speed, its time zone and
hours, and which problems are hidden in which task, and how bad. Ordinary mess is always there too: a few loops, runs given up, interruptions,
late work and lost events, at rates too low to be a problem. A finding that isn't one of the hidden problems counts as wrong.

This measures the detectors on made-up data. It is NOT accuracy at a real clinic: nobody has checked that yet."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
from collections import defaultdict
from typing import Dict, List, Optional

from clinic_program import discover

NAMES = ["insurance", "eligibility", "coverage", "documents", "chart", "visit", "vitals", "visit note", "lab orders", "lab results", "prescriptions", "referral", "charges", "claims",
         "payments", "payment posting", "collections", "appointment", "prior authorization", "faxes", "problem list", "immunizations", "demographics", "statements", "recalls", "coding",
         "scrub", "submit", "claim status", "denials", "registration", "checkout", "encounter", "results", "orders", "refills"]
SHARED = ["schedule", "patient", "waiting room"]
OTHER = ["payer-portal", "clearinghouse", "lab-portal", "intake-forms", "fax", "referral-portal", "pharmacy"]
TYPES = ["slow_task", "rework_loop", "slow_handoff", "double_entry", "rejected_submit", "status_chasing", "abandoned", "after_hours", "one_person", "skipped_step", "copy_paste",
         "searching", "backlog", "interrupted", "waiting_on"]
# what a hidden problem may legitimately show up as besides itself
ALSO = {"backlog": {"slow_handoff"}, "slow_handoff": {"backlog"}}


def _sha(*a) -> str:
    return hashlib.sha256("|".join(str(x) for x in a).encode()).hexdigest()[:16]


class Sim:
    """Writes one clinic's events. Times are the clinic's own clock; they are stored in UTC like real ones."""

    def __init__(self, rng: random.Random, utc_offset: int = 6):
        self.rng, self.off, self.ev = rng, utc_offset, []

    def add(self, who, role, scr, act, t: dt.datetime, dur=0):
        ms = int((t + dt.timedelta(hours=self.off)).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        self.ev.append({"staff_ref": _sha("staff", who), "role": role, "screen_template": scr, "action_type": act, "ts": ms, "duration_ms": dur, "session_id": _sha("s", who, t.date())})

    def run(self, who: str, role: str, t: dt.datetime, path: List[str], minutes: float, *, look=False, loop=False, again=False, stop: Optional[int] = None, skip: Optional[str] = None,
            copy=False, wait: float = 0.0, cut: Optional[tuple] = None, weights: Optional[Dict[str, float]] = None, only_type_in: Optional[set] = None) -> dt.datetime:
        """One run of a task. Returns when it ended."""
        rng = self.rng
        path = [s for s in path if s != skip]
        walk = list(path)
        if loop and len(walk) >= 3:
            k = rng.randrange(1, len(walk) - 1)
            walk = walk[:k + 1] + [walk[k - 1], walk[k]] + walk[k + 1:]
        if stop is not None:
            walk = walk[:stop]
        w = [(weights or {}).get(s, 1.0) * rng.uniform(.7, 1.4) for s in walk]
        total = minutes * 60 * (len(walk) / len(path) if stop is not None else 1)
        cut_at = rng.randrange(1, len(walk)) if cut and len(walk) >= 2 else None
        for i, s in enumerate(walk):
            if cut_at == i:                                   # another whole task lands in the middle, then back to the screen they were on
                t = self.run(who, role, t + dt.timedelta(seconds=rng.uniform(1, 4)), cut[0], cut[1], only_type_in={cut[0][0].split(":", 1)[0]}) + dt.timedelta(seconds=rng.uniform(2, 8))
                self.add(who, role, walk[i - 1], "view", t)
                t += dt.timedelta(seconds=rng.uniform(8, 25))
            self.add(who, role, s, "view", t)
            left = total * w[i] / sum(w)
            typing = not look and (only_type_in is None or s.split(":", 1)[0] in only_type_in)
            first = True
            while left > 0:
                d = min(left, rng.uniform(12, 70))
                t += dt.timedelta(seconds=d)
                left -= d
                if left > 0 or first:
                    self.add(who, role, s, "edit" if typing and (first or rng.random() < .7) else "click", t - dt.timedelta(milliseconds=rng.randrange(50, 900)))
                first = False
            if copy and i == max(0, len(walk) - 2):
                self.add(who, role, s, "copy", t)
            if copy and i == len(walk) - 1:
                self.add(who, role, s, "paste", t)
            if wait and s.split(":", 1)[0] != walk[0].split(":", 1)[0]:
                self.add(who, role, s, "idle_start", t + dt.timedelta(seconds=60))
                t += dt.timedelta(minutes=wait)
                self.add(who, role, s, "idle_end", t)
                wait = 0.0
        if stop is None and not look:
            self.add(who, role, walk[-1], "submit", t)
            if again:
                t += dt.timedelta(seconds=rng.uniform(5, 25))
                back = walk[-2]
                self.add(who, role, back, "view", t)
                t += dt.timedelta(seconds=minutes * 60 * rng.uniform(.25, .45))
                self.add(who, role, back, "edit", t - dt.timedelta(seconds=2))
                self.add(who, role, walk[-1], "view", t)
                t += dt.timedelta(seconds=rng.uniform(8, 30))
                self.add(who, role, walk[-1], "submit", t)
        return t


def clinic(seed: int, days: int = 0) -> tuple:
    """(events, hidden problems) for one random clinic. Half of them are busy: people go from one thing straight to the next, with
    seconds between, so nothing but the work itself says where one task ends. In a third the problems are mild."""
    rng = random.Random(seed)
    days = days or rng.choice([5, 8, 10])
    busy, mild, mess = rng.random() < .5, rng.random() < .33, rng.uniform(.6, 1.6)
    sim = Sim(rng, rng.choice([5, 6, 7, 8]))
    roles = {"front_desk": rng.randint(3, 5), "biller": rng.randint(3, 4), "clinician": rng.randint(3, 5)}
    staff = [(f"{r}{i}", r) for r, n in roles.items() for i in range(n)]
    speed = {w: rng.uniform(.88, 1.15) for w, _ in staff}
    names = NAMES + [f"{n} {w}" for n in NAMES for w in ("list", "detail")]
    rng.shuffle(names)

    def screen(app=None, name=None):
        nm = name or names.pop()
        app = app or "ehr"
        return f"{app}:/{nm.replace(' ', '-')} | {nm}"
    tasks = []
    for r in roles:
        for _ in range(rng.randint(3, 4)):
            n = rng.randint(3, 4)
            path = ([screen(name=rng.choice(SHARED))] if rng.random() < .6 else []) + []
            ext = rng.random() < .35
            while len(path) < n:
                path.append(screen(rng.choice(OTHER) if ext and len(path) == n - 1 else None))
            tasks.append({"role": r, "path": path, "min": rng.uniform(2.5, 7), "n": rng.randint(3, 6), "p": {}})
    truth = []
    free = tasks[:]
    rng.shuffle(free)
    want = [t for t in TYPES if rng.random() < .35]
    for ty in want:
        if ty in ("slow_handoff", "backlog"):
            continue
        fits = [t for t in free if (ty != "waiting_on" and ty != "copy_paste" and ty != "double_entry") or len({s.split(":")[0] for s in t["path"]}) > 1]
        if ty in ("skipped_step", "rework_loop", "rejected_submit", "abandoned"):
            fits = [t for t in fits if len(t["path"]) >= 3]
        if not fits:
            continue
        t = fits[0]
        free.remove(t)
        t["p"][ty] = True
        key = " > ".join(t["path"])
        if ty == "slow_task":
            t["slow"], t["f"], t["n"] = rng.choice([w for w, r in staff if r == t["role"]]), rng.uniform(1.7, 2.2) if mild else rng.uniform(2, 3.5), max(t["n"], 4)
        elif ty in ("rework_loop", "rejected_submit", "abandoned", "interrupted", "after_hours", "skipped_step"):
            t["rate"] = (rng.uniform(.24, .32) if mild else rng.uniform(.3, .5)) if ty != "skipped_step" else rng.uniform(.2, .42)
            t["n"] = max(t["n"], 4)
            if ty == "skipped_step":
                t["skip"] = t["path"][rng.randrange(1, len(t["path"]) - 1)]
        elif ty == "status_chasing":
            t["n"], t["min"] = rng.randint(5, 8), rng.uniform(1.2, 2.5)
        elif ty == "one_person":
            t["only"], t["n"] = rng.choice([w for w, r in staff if r == t["role"]]), rng.randint(5, 8)
        elif ty == "searching":
            s = [f"ehr:/finder | {'patient search'}", t["path"][-1]]
            t["path"] = [s[0], f"ehr:/patients/:id | patient", s[0], s[1]]
            t["w"], t["n"] = {s[0]: rng.uniform(.8, 1.3)}, max(t["n"], 4)
            key = " > ".join(dict.fromkeys(t["path"]))
        elif ty == "waiting_on":
            t["wait"] = rng.uniform(1.3, 3.0)
        truth.append({"type": ty, "key": key})
    # queues: one role leaves work on a screen, another picks it up
    queues = []
    for ty in (["slow_handoff"] if "slow_handoff" in want else []) + (["backlog"] if "backlog" in want else []) + (["ok"] if rng.random() < .6 else []):
        if len(names) < 4:
            break
        a, b = rng.sample(list(roles), 2)
        q = screen()
        queues.append({"kind": ty, "a": a, "b": b, "q": q, "put": [screen(), q], "take": [q, screen(), screen()], "in": rng.randint(9, 15)})
        if ty != "ok":
            truth.append({"type": ty, "key": q})
    phone = [screen("phone"), screen()]
    end = dt.date(2026, 12, 18)
    dates, d = [], end
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d)
        d -= dt.timedelta(days=1)
    opens = rng.uniform(7, 9)
    for day in sorted(dates):
        clock = {w: dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=opens, minutes=rng.uniform(0, 20)) for w, _ in staff}
        gap = lambda: dt.timedelta(minutes=rng.uniform(5.5, 13) if not busy or rng.random() < .12 else rng.uniform(.1, 1.2))   # noqa: E731
        todo = {w: [] for w, _ in staff}
        for t in tasks:
            for w, r in staff:
                if r != t["role"] or t.get("only") not in (None, w):
                    continue
                todo[w] += [t] * max(1, t["n"] + rng.choice([-1, 0, 0, 1]))
        late = defaultdict(list)
        # queue work first in the day for the givers; takers come when their kind says
        for q in queues:
            givers = [w for w, r in staff if r == q["a"]]
            takers = [w for w, r in staff if r == q["b"]]
            landed = []
            for k in range(q["in"]):
                w = givers[k % len(givers)]
                e = sim.run(w, q["a"], clock[w], q["put"], 1.5 * speed[w])
                landed.append(e)
                clock[w] = e + gap()
            done = len(landed) if q["kind"] != "backlog" else int(len(landed) * rng.uniform(.4, .65))
            for k, e in enumerate(sorted(landed)[:done]):
                w = takers[k % len(takers)]
                at = e + (dt.timedelta(hours=rng.uniform(3.5, 5.5)) if q["kind"] == "slow_handoff" else dt.timedelta(minutes=rng.uniform(8, 40)))
                late[w].append((max(at, clock[w]) if q["kind"] != "slow_handoff" else at, q))
        for w, r in staff:
            rng.shuffle(todo[w])
            waiting = sorted(late[w], key=lambda x: x[0])
            t0 = clock[w]
            night = []
            while todo[w] or waiting:
                if waiting and (waiting[0][0] <= t0 or not todo[w]):
                    at, q = waiting.pop(0)
                    t0 = sim.run(w, r, max(at, t0), q["take"], 3.0 * speed[w]) + gap()
                    continue
                t = todo[w].pop()
                if (t0 - clock[w]).total_seconds() > 9 * 3600:
                    break                                     # they go home
                p, x = t["p"], rng.random()
                if p.get("after_hours") and x < t["rate"] or not p.get("after_hours") and rng.random() < .01 * mess:
                    night.append(t)
                    continue
                t0 = _one(sim, rng, w, r, t0, t, speed[w], phone, mess) + gap()
            if night:
                t1 = max(t0 + dt.timedelta(hours=1.5), dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=opens + 11.5 + rng.uniform(0, 1)))
                for t in night:
                    t1 = _one(sim, rng, w, r, t1, t, speed[w], None, mess) + gap()
    ev = [e for e in sim.ev if e["action_type"] in ("submit", "idle_start", "idle_end") or rng.random() > .02]            # some events never arrive
    ev = sorted(ev, key=lambda e: e["ts"])
    return (_as_the_extension_sends_it(ev, random.Random(seed * 7 + 1)) if seed % 5 < 3 else ev), truth


def _as_the_extension_sends_it(ev: List[dict], rng: random.Random) -> List[dict]:
    """The same work as a real browser reports it: a "task started" at every form clicked into and a "task ended" at every submit
    (those are about forms, not about the job), focus events, the page reloading or moving on by itself after a save."""
    on: dict = {}
    lands: dict = {}
    out = []
    for e in ev:
        who, s = e["staff_ref"], e["screen_template"]
        extra = lambda a, ms, scr=None: out.append(dict(e, action_type=a, ts=e["ts"] + ms, screen_template=scr or s))   # noqa: E731
        if e["action_type"] in ("edit", "paste") and on.get(who) != s:
            extra("task_start", -300)
            extra("focus", -290)
            on[who] = s
        out.append(e)
        if e["action_type"] == "view":
            on[who] = None
            if rng.random() < .05:
                extra("view", 40)
        if e["action_type"] == "submit":
            on[who] = None
            extra("task_end", 1)
            if s not in lands:                                # some screens go somewhere by themselves after saving, always the same place
                lands[s] = rng.choice([None, None, s, s, s.split(":", 1)[0] + ":/after-save | dashboard"])
            if lands[s]:
                extra("view", rng.randrange(200, 1500), lands[s])
    return sorted(out, key=lambda e: e["ts"])


def _one(sim: Sim, rng, w, r, at, t, speed, phone, mess=1.0):
    p, mins = t["p"], t["min"] * speed * max(.55, rng.gauss(1, .18))
    hit = lambda ty, base: rng.random() < (t["rate"] if p.get(ty) else base * mess)   # noqa: E731
    kw = {}
    if p.get("status_chasing"):
        kw["look"] = rng.random() < .93
        return sim.run(w, r, at, t["path"], mins, **kw)
    if p.get("slow_task") and w == t["slow"]:
        mins *= t["f"]
    apps = {s.split(":", 1)[0] for s in t["path"]}
    if p.get("double_entry"):
        kw["only_type_in"] = None
    elif len(apps) > 1:                                       # reads one system, types into the other
        kw["only_type_in"] = {t["path"][0].split(":", 1)[0]}
    if p.get("copy_paste"):
        kw["copy"] = rng.random() < .85
    if p.get("waiting_on") and rng.random() < .85 or len(apps) > 1 and rng.random() < .04:
        kw["wait"] = t.get("wait", 1.5) * rng.uniform(.8, 1.3)
    kw["weights"] = t.get("w")
    if not p.get("searching"):
        if hit("rejected_submit", .04):
            kw["again"] = True
        elif hit("rework_loop", .06):
            kw["loop"], mins = True, mins * 1.5
        elif hit("abandoned", .03):
            kw["stop"] = max(2, rng.randrange(2, max(3, len(t["path"]))))
            if kw["stop"] >= len(t["path"]):
                kw.pop("stop")
        elif t.get("skip") and rng.random() < t["rate"]:
            kw["skip"] = t["skip"]
        elif phone and hit("interrupted", .03):
            kw["cut"] = (phone, 1.3)
        elif phone and rng.random() < .05:
            at = sim.run(w, r, at, phone, 1.3, only_type_in={phone[0].split(":", 1)[0]}) + dt.timedelta(minutes=6)
    return sim.run(w, r, at, t["path"], mins, **kw)


def grade(seed: int) -> dict:
    ev, truth = clinic(seed)
    found = [f for f in discover.run(None, ev) if f["finding_type"] not in discover.OPPORTUNITIES]
    used, hits, missed = set(), [], []
    def key(f):
        c = f["evidence"]["counts"]
        return c.get("screen") if f["finding_type"] in ("slow_handoff", "backlog") else f["evidence"].get("task_key", "")
    for t in truth:
        i = next((i for i, f in enumerate(found) if i not in used and f["finding_type"] == t["type"] and key(f) == t["key"]), None)
        (missed if i is None else hits).append(t["type"])
        if i is not None:
            used.add(i)
    also = {(a, t["key"]) for t in truth for a in ALSO.get(t["type"], ())}
    wrong = [f for i, f in enumerate(found) if i not in used and (f["finding_type"], key(f)) not in also]
    return {"seed": seed, "hits": hits, "missed": missed, "wrong": [{"type": f["finding_type"], "title": f["title"], "counts": f["evidence"]["counts"]} for f in wrong], "truth": truth}


def run(first: int, n: int) -> dict:
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor() as ex:
        rs = list(ex.map(grade, range(first, first + n), chunksize=4))
    per = {t: {"hidden": 0, "found": 0, "wrong": 0} for t in TYPES}
    for r in rs:
        for t in r["hits"]:
            per[t]["hidden"] += 1
            per[t]["found"] += 1
        for t in r["missed"]:
            per[t]["hidden"] += 1
        for w in r["wrong"]:
            per.setdefault(w["type"], {"hidden": 0, "found": 0, "wrong": 0})["wrong"] += 1
    hid, ok, bad = (sum(v[k] for v in per.values()) for k in ("hidden", "found", "wrong"))
    return {"clinics": n, "first": first, "hidden": hid, "found": ok, "wrong": bad, "share_found": round(ok / max(hid, 1), 3), "share_right": round(ok / max(ok + bad, 1), 3), "by_type": per, "runs": rs}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="first", type=int, default=1)
    ap.add_argument("--clinics", type=int, default=200)
    ap.add_argument("--show", type=int, default=0, help="print this many misses and wrong findings")
    a = ap.parse_args(argv)
    r = run(a.first, a.clinics)
    print(f"{r['clinics']} made-up clinics: found {r['found']} of {r['hidden']} hidden problems ({r['share_found']:.0%}); {r['wrong']} wrong findings ({r['share_right']:.0%} of what it reported was right)")
    for t, v in r["by_type"].items():
        print(f"  {t:16} found {v['found']:3}/{v['hidden']:<3}  wrong {v['wrong']}")
    if a.show:
        n = 0
        for x in r["runs"]:
            for w in x["wrong"]:
                if n < a.show:
                    print("WRONG", x["seed"], w["type"], w["title"][:110], json.dumps(w["counts"])[:260])
                    n += 1
        print("MISSED", [(x["seed"], m) for x in r["runs"] for m in x["missed"]][:a.show * 2])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
