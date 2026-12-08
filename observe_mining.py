"""Workflow observation, step 3: from recorded steps to process maps and repeated workflows. Pure functions, no database.

Input: events as the Observer extension sends them (screen, click, field_edited, form_submit), already free of patient
data. Output, all explainable arithmetic, no models:

    sessions(events)        a person's steps, split where they stopped for IDLE_MIN minutes
    screen_map(sessions)    which screen follows which: how often, and the median seconds between them
    workflows(sessions)     sequences of screens repeated at least MIN_RUNS times, longest first, each with how many
                            times it ran, its median length, hours per week, fields typed into two systems (re-keying)
                            and screens where people waited

Hours per week = runs / days observed (days with any step) x 5 working days x median minutes per run / 60.
"""
from __future__ import annotations

import hashlib
import statistics
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Tuple

IDLE_MIN = 10              # a gap this long starts a new session
MIN_RUNS = 3               # a sequence seen this often is a workflow
MIN_LEN, MAX_LEN = 3, 12   # screens in a workflow
WAIT_SEC = 60              # a screen held this long with nothing done on it is a wait
SIMILAR = 0.6              # runs that share this much of their screens (Jaccard) are one workflow
# Field types too generic to call re-keying when they're filled in two systems
NOT_REKEYING = {"free_text", "text", "choice", "search", "number", "password", "status"}

KINDS = [  # (kind, label, words in a screen that suggest it): the first that matches names the workflow
    ("denial_follow_up", "Denial follow-up", ("denial", "claim-status", "claim status", "resubmit", "corrected", "appeal", "rejection")),
    ("eligibility", "Eligibility check", ("eligibility", "benefits", "coverage")),
    ("payment_posting", "Payment posting", ("era", "remit", "payment posting", "posting")),
    ("prior_auth", "Prior authorization", ("prior-auth", "authorization")),
    ("claim_entry", "Claim entry", ("superbill", "charge", "claim edit", "edit claim")),
]


def sessions(events: Iterable[dict]) -> List[List[dict]]:
    by: Dict[Tuple[str, str], List[dict]] = defaultdict(list)
    for e in events:
        by[(e["user_hash"], e["session_id"])].append(e)
    out = []
    for evs in by.values():
        evs.sort(key=lambda e: e["ts"])
        cur = [evs[0]]
        for e in evs[1:]:
            if e["ts"] - cur[-1]["ts"] > IDLE_MIN * 60_000:
                out.append(cur)
                cur = []
            cur.append(e)
        out.append(cur)
    out.sort(key=lambda s: s[0]["ts"])
    return out


def visits(session: List[dict]) -> List[dict]:
    """The screens a session went through, in order, each with what was done on it and how long it was open."""
    vs: List[dict] = []
    for e in session:
        if e["type"] == "screen":
            if vs and vs[-1]["sig"] == e["screen_sig"]:
                continue
            vs.append({"sig": e["screen_sig"], "app": e["app"], "start": e["ts"], "end": e["ts"], "actions": []})
        elif vs:
            vs[-1]["actions"].append(e)
            vs[-1]["end"] = max(vs[-1]["end"], e["ts"])
        else:                     # steps before any screen event: their own screen, unnamed by a heading
            vs.append({"sig": e["screen_sig"], "app": e["app"], "start": e["ts"], "end": e["ts"], "actions": [e]})
    for i, v in enumerate(vs[:-1]):
        v["end"] = max(v["end"], vs[i + 1]["start"])
    return vs


def screen_map(sess: List[List[dict]]) -> dict:
    nodes: Counter = Counter()
    apps: Dict[str, str] = {}
    gaps: Dict[Tuple[str, str], List[float]] = defaultdict(list)
    for s in sess:
        vs = visits(s)
        for v in vs:
            nodes[v["sig"]] += 1
            apps[v["sig"]] = v["app"]
        for a, b in zip(vs, vs[1:]):
            gaps[(a["sig"], b["sig"])].append((b["start"] - a["start"]) / 1000)
    return {"nodes": [{"id": k, "app": apps[k], "visits": n} for k, n in nodes.most_common()],
            "edges": [{"from": a, "to": b, "count": len(g), "medianSec": round(statistics.median(g), 1)}
                      for (a, b), g in sorted(gaps.items(), key=lambda kv: -len(kv[1]))]}


def _kind(sigs: List[str]) -> Tuple[str, str]:
    text = " ".join(sigs).lower()
    for k, label, words in KINDS:
        if any(w in text for w in words):
            return k, label
    return "other", "Repeated workflow"


def _key(seq: Tuple[str, ...]) -> str:
    return hashlib.sha256("\n".join(seq).encode()).hexdigest()[:16]


def _rotations(seq: Tuple[str, ...]):
    return {seq[i:] + seq[:i] for i in range(len(seq))}


def workflows(sess: List[List[dict]], min_runs: int = MIN_RUNS) -> List[dict]:
    seqs = [visits(s) for s in sess]
    sig_lists = [tuple(v["sig"] for v in vs) for vs in seqs]
    # where people start: a session's first screen, or the first after a gap of 2+ minutes
    starts: Counter = Counter()
    for vs in seqs:
        if vs:
            starts[vs[0]["sig"]] += 1
        for a, b in zip(vs, vs[1:]):
            if b["start"] - a["end"] > 120_000:
                starts[b["sig"]] += 1
    count: Dict[Tuple[str, ...], List[Tuple[int, int]]] = defaultdict(list)
    for si, sigs in enumerate(sig_lists):
        for n in range(MIN_LEN, MAX_LEN + 1):
            for i in range(0, len(sigs) - n + 1):
                g = sigs[i:i + n]
                if len(set(g)) >= 2:
                    count[g].append((si, i))
    found = {g: occ for g, occ in count.items() if len(occ) >= min_runs and not _periodic(g)}
    # keep the longest: drop a sequence inside a longer one that runs nearly as often
    keep = []
    for g in sorted(found, key=lambda g: (-len(g), -len(found[g]))):
        inside = any(len(h) > len(g) and len(found[h]) >= 0.8 * len(found[g]) and _contains(h, g) for h in keep)
        if not inside:
            keep.append(g)
    # a loop found at every rotation is one workflow: keep the rotation that starts where people start
    best: Dict[frozenset, Tuple[str, ...]] = {}
    for g in keep:
        r = frozenset(_rotations(g))
        cur = best.get(r)
        score = lambda x: (starts[x[0]] + (2 if any(w in x[0] for w in ("worklist", "denial", "queue", "inbox", "list")) else 0), len(found[x]))  # noqa: E731
        if cur is None or score(g) > score(cur):
            best[r] = g
    # Runs vary (a screen skipped, a step repeated), so a workflow is every stretch that starts at the pattern's first
    # screen and visits mostly the same screens (Jaccard >= SIMILAR), up to the next time that screen comes round.
    groups: List[dict] = []
    for g in sorted(best.values(), key=lambda g: (-len(found[g]), -len(g))):
        for gr in groups:
            if _jaccard(set(g), gr["set"]) >= SIMILAR:
                gr["set"] |= set(g)
                break
        else:
            groups.append({"set": set(g), "first": g[0]})
    # each workflow starts where people start: a session start or after a pause, or a worklist-like screen
    entry = lambda x: starts[x] + (2 if any(w in x for w in ("worklist", "denial", "queue", "inbox", "list")) else 0)  # noqa: E731
    merged: Dict[str, dict] = {}
    for gr in groups:
        gr["start"] = max(sorted(gr["set"]), key=lambda x: (entry(x), x == gr["first"]))
        if gr["start"] in merged:
            merged[gr["start"]]["set"] |= gr["set"]
        else:
            merged[gr["start"]] = gr
    groups = list(merged.values())
    days = {_day(e["ts"]) for s in sess for e in s} or {0}
    out = []
    for gr in groups:
        runs, owners = [], []
        for si, vs in enumerate(seqs):
            at = [i for i, v in enumerate(vs) if v["sig"] == gr["start"]]
            for i, j in zip(at, at[1:] + [len(vs)]):
                seg = vs[i:j][:MAX_LEN * 2]
                if len(seg) >= MIN_LEN and _jaccard({v["sig"] for v in seg}, gr["set"]) >= SIMILAR:
                    runs.append({"vs": seg, "sec": max(1.0, (seg[-1]["end"] - seg[0]["start"]) / 1000)})
                    owners.append(seqs_user(sess, si))
        if len(runs) < min_runs:
            continue
        shapes = Counter(tuple(v["sig"] for v in r["vs"]) for r in runs)
        g = shapes.most_common(1)[0][0]
        med = statistics.median(r["sec"] for r in runs)
        per_week = len(runs) / len(days) * 5
        rekey: Counter = Counter()
        waits: Counter = Counter()
        for r in runs:
            apps_by_type = defaultdict(set)
            for v in r["vs"]:
                for a in v["actions"]:
                    if a["type"] == "field_edited" and a["element"].get("fieldType") and a["element"]["fieldType"] not in NOT_REKEYING:
                        apps_by_type[a["element"]["fieldType"]].add(a["app"])
                copied = [a for a in v["actions"] if a["type"] == "click" and (a["element"].get("label") or "").startswith("copy ")]
                for a in copied:                     # "Copy member ID" in one system, then typed into another
                    t = (a["element"]["label"] or "")[5:].replace(" ", "_")
                    apps_by_type[t].add(a["app"])
                if not v["actions"] and (v["end"] - v["start"]) / 1000 >= WAIT_SEC:
                    waits[v["sig"]] += 1
            for t, apps in apps_by_type.items():
                if len(apps) >= 2:
                    rekey[t] += 1
        kind, label = _kind(list(g))
        apps = []
        for v in runs[0]["vs"]:
            if v["app"] not in apps:
                apps.append(v["app"])
        out.append({
            "key": _key(tuple(sorted(gr["set"])) + (gr["start"],)), "kind": kind, "name": label, "screens": list(g), "apps": apps,
            "runs": len(runs), "variants": len(shapes), "people": len(set(owners)), "medianMinutes": round(med / 60, 2),
            "daysObserved": len(days), "runsPerWeek": round(per_week, 1), "hoursPerWeek": round(per_week * med / 3600, 2),
            "rekeyed": [{"fieldType": t, "share": round(n / len(runs), 2)} for t, n in rekey.most_common()],
            "waits": [{"screen": s, "share": round(n / len(runs), 2)} for s, n in waits.most_common()],
            "steps": round(statistics.median(sum(len(v["actions"]) for v in r["vs"]) + len(r["vs"]) for r in runs), 1),
            "arithmetic": f"{len(runs)} runs over {len(days)} day{'s' if len(days) != 1 else ''} observed = {per_week:.1f} a week (5 working days); "
                          f"x {med / 60:.1f} min median = {per_week * med / 3600:.2f} h/week",
        })
    out.sort(key=lambda w: -w["hoursPerWeek"])
    return out


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / max(1, len(a | b))


def seqs_user(sess, si) -> str:
    return sess[si][0]["user_hash"] if sess[si] else ""


def _periodic(g) -> bool:
    """A loop plus part of its next turn (A B C D A B): the loop is the workflow, not this."""
    n = len(g)
    return any(all(g[i] == g[i + p] for i in range(n - p)) for p in range(1, n))


def _contains(h, g) -> bool:
    n = len(g)
    return any(h[i:i + n] == g for i in range(len(h) - n + 1))


def _non_overlapping(occ: List[Tuple[int, int]], n: int) -> List[Tuple[int, int]]:
    out, last = [], {}
    for si, i in sorted(occ):
        if si in last and i < last[si] + n:
            continue
        out.append((si, i))
        last[si] = i
    return out


def _day(ts_ms: int) -> int:
    return int(ts_ms // 86_400_000)


def hours_since(events: Iterable[dict], workflow: dict, since_ms: int) -> dict:
    """The same workflow measured again on steps after since_ms (after a handoff): runs and hours per week now."""
    later = [e for e in events if e["ts"] >= since_ms]
    if not later:
        return {"runs": 0, "hoursPerWeek": 0.0, "daysObserved": 0}
    found = [w for w in workflows(sessions(later), min_runs=1) if w["key"] == workflow["key"]]
    days = len({_day(e["ts"]) for e in later})
    if not found:
        return {"runs": 0, "hoursPerWeek": 0.0, "daysObserved": days}
    return {"runs": found[0]["runs"], "hoursPerWeek": found[0]["hoursPerWeek"], "daysObserved": days}
