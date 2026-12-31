"""How answers are scored. The same functions score every candidate, the current AI and the live comparison model."""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Dict, List, Optional


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().strip(".").lower()


def obj(text: str) -> Optional[dict]:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    try:
        d = json.loads(t)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def same(a, b) -> bool:
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-6)
    except (TypeError, ValueError):
        return norm(json.dumps(a, sort_keys=True) if isinstance(a, (dict, list)) else a) == norm(json.dumps(b, sort_keys=True) if isinstance(b, (dict, list)) else b)


def token_f1(a: str, b: str) -> float:
    x, y = Counter(norm(a).split()), Counter(norm(b).split())
    hit = sum((x & y).values())
    return 0.0 if not hit else 2 * hit / (sum(x.values()) + sum(y.values()))


def right(kind: str, out: str, ref: str) -> float:
    """1 for a right answer, 0 for a wrong one; for free text, the word overlap with the reference."""
    if kind == "classification":
        return float(norm(out) == norm(ref))
    if kind == "extraction":
        a, b = obj(out), obj(ref)
        return float(a is not None and b is not None and set(a) == set(b) and all(same(a[k], b[k]) for k in b))
    return token_f1(out, ref)


def wilson(p: float, n: int, z: float = 1.96) -> List[float]:
    if not n:
        return [0.0, 1.0]
    c, d = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [round((c - d) / (1 + z * z / n), 4), round((c + d) / (1 + z * z / n), 4)]


def pct(xs: List[float], q: float) -> Optional[float]:
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)], 2) if s else None


def score(kind: str, inputs: List[str], outs: List[str], refs: List[str], known: List[str], ms: Optional[List[float]] = None) -> Dict:
    """known: the label set (classification) or the keys (extraction)."""
    n = len(refs)
    hits = [right(kind, o, r) for o, r in zip(outs, refs)]
    acc = sum(hits) / n if n else 0.0
    m: Dict = {"n": n, "accuracy": round(acc, 4), "p50_ms": pct(ms or [], .5), "p95_ms": pct(ms or [], .95)}
    if kind != "generation":
        m["ci95"] = wilson(acc, n)
    if kind == "classification":
        labels, per = {norm(k) for k in known}, {}
        for lab in sorted({norm(r) for r in refs}):
            tp = sum(norm(o) == lab == norm(r) for o, r in zip(outs, refs))
            fp = sum(norm(o) == lab != norm(r) for o, r in zip(outs, refs))
            fn = sum(norm(o) != lab == norm(r) for o, r in zip(outs, refs))
            p, r_ = tp / (tp + fp) if tp + fp else 0.0, tp / (tp + fn) if tp + fn else 0.0
            per[lab] = {"precision": round(p, 4), "recall": round(r_, 4), "f1": round(2 * p * r_ / (p + r_), 4) if p + r_ else 0.0, "n": tp + fn}
        k = max(1, len(per))
        m.update(precision=round(sum(v["precision"] for v in per.values()) / k, 4), recall=round(sum(v["recall"] for v in per.values()) / k, 4),
                 f1=round(sum(v["f1"] for v in per.values()) / k, 4), valid=round(sum(norm(o) in labels for o in outs) / max(1, n), 4), per_class=per)
        m["hallucination"] = round(1 - m["valid"], 4)            # an answer that isn't one of the task's labels
    elif kind == "extraction":
        ds, rs = [obj(o) for o in outs], [obj(r) or {} for r in refs]
        m["valid"] = round(sum(d is not None and set(d) == set(r) for d, r in zip(ds, rs)) / max(1, n), 4)
        fields = [(d or {}).get(k) is not None and same((d or {})[k], r[k]) for d, r in zip(ds, rs) for k in r]
        m["field_accuracy"] = round(sum(fields) / max(1, len(fields)), 4)
        # invented values: in neither the request nor the reference answer
        made = tot = 0
        for d, r, i in zip(ds, rs, inputs):
            for k, v in (d or {}).items():
                if v in (None, "", [], {}) or isinstance(v, (bool, dict, list)):
                    continue
                tot += 1
                made += not (norm(v) in norm(i) or same(v, r.get(k)))
        m["hallucination"] = round(made / tot, 4) if tot else None
    return m


def threshold(kind: str, val: List[dict], refs: List[str], target: float) -> Dict:
    """The lowest confidence at which validation answers meet the target; below it a request goes to the fallback or a person."""
    rows = sorted(((p["conf"], right(kind, p["o"], r)) for p, r in zip(val, refs)), reverse=True)
    best, hit = None, 0.0
    for n, (c, ok) in enumerate(rows, 1):
        hit += ok
        if hit / n >= target and (n == len(rows) or rows[n][0] < c):
            best = (c, n)
    if best is None:
        return {"threshold": 1.01, "coverage": 0.0}                 # never confident enough: everything goes to a person
    return {"threshold": round(best[0], 5), "coverage": round(best[1] / len(rows), 4)}
