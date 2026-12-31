"""When a model falls short: look at what it got wrong, decide why, and plan the next experiment.

The evidence comes from the training and validation rows only. The test rows are never looked at here, so improving a model
can't turn into fitting the test. Four causes are told apart:
    data      too few examples: accuracy still rises as rows are added, or it is right on rows it has seen and wrong on new ones
    examples  poor training answers: some rows disagree with every similar row
    settings  the training itself: cut short, or its loss was still falling
    model     the model is too weak: it can't even get the rows it was trained on right, or another family does clearly better
"""
from __future__ import annotations

from collections import Counter
from typing import Dict, List, Optional

from modelengine import catalog, scoring

NAMES = {"data": "Too few examples", "examples": "Poor training examples", "settings": "Training settings", "model": "The wrong kind of model"}


def errors(kind: str, best: dict, val: List[dict]) -> Dict:
    """What the leading candidate got wrong on the validation rows, grouped."""
    bad = [(p, r) for p, r in zip(best["val"], val) if scoring.right(kind, p["o"], r["o"]) < 1]
    if kind == "classification":
        n = Counter((r["o"], p["o"]) for p, r in bad)
        groups = [{"what": f"\"{a}\" answered as \"{b}\"", "n": c} for (a, b), c in n.most_common(5)]
    elif kind == "extraction":
        miss = Counter()
        for p, r in bad:
            a, b = scoring.obj(p["o"]), scoring.obj(r["o"]) or {}
            miss.update(["not valid JSON"] if a is None else [f"\"{k}\" wrong" for k in b if k not in a or not scoring.same(a[k], b[k])])
        groups = [{"what": k, "n": c} for k, c in miss.most_common(5)]
    else:
        groups = []
    return {"wrong": len(bad), "of": len(val), "groups": groups}


def causes(kind: str, best: dict, done: List[dict], train: List[dict], analysis: Optional[dict], target: float) -> List[dict]:
    """[{cause, name, weight, why}], likeliest first. `analysis` is mlcore analyze's result (classification)."""
    out, acc = [], best["score"]["accuracy"]

    def add(cause, weight, why):
        out.append({"cause": cause, "name": NAMES[cause], "weight": round(min(1.0, weight), 2), "why": why})
    fit = [scoring.right(kind, f["o"], f["want"]) for f in best.get("fit") or []]
    fit = sum(fit) / len(fit) if fit else None
    loss = [x["loss"] for x in best.get("loss") or []]
    falling = len(loss) > 5 and sum(loss[-3:]) < 0.8 * sum(loss[len(loss) // 2 - 1:len(loss) // 2 + 2]) and loss[-1] > 0.02
    if best.get("stopped_at_time_limit"):
        add("settings", 1, "Training was cut off at its time limit")
    elif falling:
        add("settings", .8, f"The loss was still falling when training ended ({loss[len(loss) // 2]} halfway, {loss[-1]} at the end)")
    if analysis:
        c, bad = analysis["curve"], analysis["suspect"]
        gain = c[-1]["accuracy"] - c[-2]["accuracy"]
        if gain >= .01:
            add("data", .4 + 8 * gain, f"Accuracy still rises with more rows: {c[-2]['accuracy']:.1%} with {c[-2]['rows']}, {c[-1]['accuracy']:.1%} with {c[-1]['rows']}")
        share = len(bad) / max(1, len(train))
        if share >= .02:
            add("examples", .4 + 5 * share, f"{len(bad)} of {len(train)} training answers disagree with every similar example")
    if kind == "classification":
        n = Counter(scoring.norm(r["o"]) for r in train)
        thin = [lab for lab, v in best["score"]["per_class"].items() if v["recall"] < target and n[lab] < 15]
        if thin:
            add("data", .7, "Weak answers with fewer than 15 examples: " + ", ".join(f"\"{t}\" ({n[t]})" for t in thin[:5]))
    if fit is not None:
        if fit < target and not out:
            add("model", .8, f"It gets only {fit:.0%} of the rows it was trained on right")
        elif fit - acc >= .1 and not any(o["cause"] == "data" for o in out):
            add("data", .6, f"It gets {fit:.0%} of its training rows right but {acc:.0%} of new ones")
    by = {}
    for d in done:
        if d["kind"] != "base":
            by[d["kind"]] = max(by.get(d["kind"], 0), d["score"]["accuracy"])
    if len(by) > 1 and max(by.values()) - min(by.values()) >= .03:
        a, b = max(by, key=by.get), min(by, key=by.get)
        add("model", .5, f"The kind of model matters here: {NAME.get(a, a)} got {by[a]:.1%}, {NAME.get(b, b)} {by[b]:.1%}")
    merged = {}
    for o in sorted(out, key=lambda o: -o["weight"]):
        if o["cause"] in merged:
            merged[o["cause"]]["why"] += ". " + o["why"]
        else:
            merged[o["cause"]] = o
    if "model" not in merged:                                # there is always the question of whether another model would do better
        merged["model"] = {"cause": "model", "name": NAMES["model"], "weight": .3, "why": "Other models haven't been tried yet"}
    return list(merged.values())


NAME = {"linear": "word patterns", "embed": "embeddings", "lora": "LoRA", "qlora": "QLoRA", "sft": "full fine-tuning", "distill": "distillation", "quant": "4-bit"}


def plan(kind: str, why: List[dict], best: dict, tried: set, data: List[str], seconds: float, gb: Optional[float], round_no: int, most: int = 3) -> List[dict]:
    """Up to `most` new experiments: one for each cause in turn, so a wrong first guess doesn't use up the round."""
    lists = [[c for c in catalog.options(kind, w["cause"], best, data, gb) if catalog.signature(c) not in tried and catalog.runnable(c, gb)] for w in why]
    out = []
    while len(out) < most and any(lists):
        for w, ls in zip(why, lists):
            if ls and len(out) < most:
                c = ls.pop(0)
                if catalog.signature(c) not in {catalog.signature(x) for x in out}:
                    out.append({**c, "for": w["cause"]})
    # one language model a round on this machine: they take most of the time
    heavy = [c for c in out if c["kind"] in catalog.LMS or c.get("student") == "lm"]
    if not gb and len(heavy) > 1:
        out = [c for c in out if c not in heavy[1:]]
    for n, c in enumerate(out):
        c["key"] = f"r{round_no + 1}c{n + 1}"
        if c in heavy or c["kind"] in catalog.LMS or c.get("student") == "lm":
            c["seconds"] = max(30, int(seconds * .6 / max(1, min(len(heavy), 1 if not gb else len(heavy)))))
    return out
