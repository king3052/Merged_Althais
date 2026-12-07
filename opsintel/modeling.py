"""Model development, kept apart from agent orchestration so any agent can reuse a task's model.

    dataset      the industry adapter's DatasetSpec builds (ids, features, labels) from the org's own graph
    split        deterministic by id hash (80/20): the same records always land on the same side
    trainers     "logreg": logistic regression on one-hot features, pure Python (no ML runtime is installed here)
                 "open_weight_finetune": registered, unavailable until a training backend is configured (OPS_FINETUNE_BACKEND)
    benchmark    every candidate is scored on the held-out records next to the deterministic baseline and the model in
                 production: precision, recall, F1, latency per prediction, compute cost
    promotion    a candidate replaces the incumbent only if it beats it by PROMOTE_MARGIN F1 on held-out records, loses no
                 more than REGRESSION_TOLERANCE precision, and was tested on at least MIN_TEST records. Otherwise it is kept
                 as "rejected" with the reason. Nothing is promoted without passing this gate.

Training is only worth doing when there is enough labelled data (DatasetSpec.min_rows) and something to beat; the
engine's development step decides that (development.py), and retrains only after enough new verified outcomes.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import time
from typing import Callable, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from opsintel import graph as gr
from opsintel import models as m
from opsintel import registry

PROMOTE_MARGIN = 0.02
REGRESSION_TOLERANCE = 0.02
MIN_TEST = 30
RETRAIN_AFTER = 20          # new verified outcomes or corrections for an agent before its task is retrained


# ── metrics ────────────────────────────────────────────────────────────────────────────────────────────────

def metrics(pred: List[int], y: List[int]) -> dict:
    tp = sum(1 for p, t in zip(pred, y) if p and t)
    fp = sum(1 for p, t in zip(pred, y) if p and not t)
    fn = sum(1 for p, t in zip(pred, y) if not p and t)
    tn = len(y) - tp - fp - fn
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4), "accuracy": round((tp + tn) / len(y), 4) if y else 0.0,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": len(y)}


def _side(i: str) -> str:
    return "test" if int(hashlib.sha256(i.encode()).hexdigest()[:8], 16) % 5 == 0 else "train"


# ── trainers ───────────────────────────────────────────────────────────────────────────────────────────────

def _feats(x: dict) -> List[str]:
    out = [f"{k}={v}" for k, v in sorted(x.items())]
    if "payer" in x and "code" in x:
        out.append(f"payer|code={x['payer']}|{x['code']}")
    return out


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def train_logreg(X: List[dict], y: List[int], epochs: int = 40, lr: float = 0.2, l2: float = 1e-4, seed: int = 13) -> dict:
    w: Dict[str, float] = {}
    b = 0.0
    idx = list(range(len(X)))
    rnd = random.Random(seed)
    F = [_feats(x) for x in X]
    for _ in range(epochs):
        rnd.shuffle(idx)
        for i in idx:
            z = b + sum(w.get(f, 0.0) for f in F[i])
            g = _sigmoid(z) - y[i]
            b -= lr * g
            for f in F[i]:
                w[f] = w.get(f, 0.0) - lr * (g + l2 * w.get(f, 0.0))
    return {"w": {k: round(v, 6) for k, v in w.items() if abs(v) > 1e-6}, "b": round(b, 6), "threshold": 0.5}


def predict(params: dict, x: dict) -> int:
    z = params["b"] + sum(params["w"].get(f, 0.0) for f in _feats(x))
    return int(_sigmoid(z) >= params.get("threshold", 0.5))


def _unavailable(*_a, **_k):
    raise RuntimeError("No fine-tuning backend is configured (set OPS_FINETUNE_BACKEND to a training service).")


TRAINERS: Dict[str, Tuple[Callable, Callable]] = {"logreg": (train_logreg, predict)}


def trainers() -> List[dict]:
    return [{"kind": "rules", "available": True, "note": "the adapter's deterministic baseline"},
            {"kind": "logreg", "available": True, "note": "logistic regression on one-hot features, trained in-process"},
            {"kind": "open_weight_finetune", "available": bool(os.environ.get("OPS_FINETUNE_BACKEND")),
             "note": "fine-tuning an open-weight model; needs a GPU training backend. Not configured here, so never selected."}]


# ── registry ───────────────────────────────────────────────────────────────────────────────────────────────

def production(db: Session, org: str, task: str) -> Optional[m.OpsModel]:
    return db.scalar(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.task == task, m.OpsModel.status == "production")
                     .order_by(m.OpsModel.version.desc()).limit(1))


def model_view(r: m.OpsModel) -> dict:
    return {"id": r.id, "task": r.task, "industry": r.industry, "version": r.version, "kind": r.kind, "status": r.status,
            "metrics": json.loads(r.metrics or "{}"), "n_train": r.n_train, "n_test": r.n_test, "reason": r.reason,
            "synthetic": bool(r.synthetic), "created_at": (r.created_at.isoformat() + "Z") if r.created_at else None}


def dataset_for(industry: str, template_key: str) -> Optional[registry.DatasetSpec]:
    for d in registry.get(industry).datasets().values():
        if template_key in d.templates:
            return d
    return None


def labelled_rows(db: Session, org: str, industry: str, task: str) -> int:
    ds = registry.get(industry).datasets().get(task)
    if ds is None:
        return 0
    _, _, y = ds.build(gr.load(db, org, industry))
    return len(y)


def train(db: Session, org: str, industry: str, task: str, reason: str = "") -> dict:
    """Build the dataset, train a candidate, benchmark it against the baseline and the incumbent, and run the gate.
    Returns {"trained": bool, "model": view or None, "promoted": bool, "why": str}."""
    ds = registry.get(industry).datasets().get(task)
    if ds is None:
        return {"trained": False, "model": None, "promoted": False, "why": f"{industry} supplies no dataset for {task}."}
    g = gr.load(db, org, industry)
    ids, X, y = ds.build(g)
    if len(y) < ds.min_rows:
        return {"trained": False, "model": None, "promoted": False,
                "why": f"Only {len(y)} labelled records; {ds.min_rows} are needed before a model is worth training."}
    tr = [i for i, k in enumerate(ids) if _side(k) == "train"]
    te = [i for i, k in enumerate(ids) if _side(k) == "test"]
    Xtr, ytr, Xte, yte = [X[i] for i in tr], [y[i] for i in tr], [X[i] for i in te], [y[i] for i in te]
    dhash = hashlib.sha256(json.dumps([ids, y], sort_keys=True).encode()).hexdigest()
    synthetic = any(p.get("synthetic") for p in g.provenance.values())

    base = metrics([int(ds.baseline(x)) for x in Xte], yte)
    fit, pred = TRAINERS["logreg"]
    t0 = time.perf_counter()
    params = fit(Xtr, ytr)
    train_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    cand = metrics([pred(params, x) for x in Xte], yte)
    infer_us = (time.perf_counter() - t0) * 1e6 / max(1, len(Xte))
    cand.update({"latency_us_per_prediction": round(infer_us, 1), "train_ms": round(train_ms, 1), "cost_per_1k_predictions_usd": 0.0,
                 "baseline": base, "baseline_label": ds.baseline_label})

    inc = production(db, org, task)
    inc_m = json.loads(inc.metrics) if inc else base
    inc_name = f"production v{inc.version} ({inc.kind})" if inc else "the deterministic rule"
    ver = (db.scalar(select(func.max(m.OpsModel.version)).where(m.OpsModel.org_key == org, m.OpsModel.task == task)) or 0) + 1
    ok = (len(yte) >= MIN_TEST and cand["f1"] >= inc_m.get("f1", 0) + PROMOTE_MARGIN
          and cand["precision"] >= inc_m.get("precision", 0) - REGRESSION_TOLERANCE)
    if len(yte) < MIN_TEST:
        why = f"Not promoted: tested on {len(yte)} held-out records, fewer than {MIN_TEST}."
    elif ok:
        why = f"Promoted: F1 {cand['f1']:.2f} vs {inc_m.get('f1', 0):.2f} for {inc_name}, precision {cand['precision']:.2f} (no regression)."
    else:
        why = (f"Not promoted: F1 {cand['f1']:.2f} vs {inc_m.get('f1', 0):.2f} for {inc_name}; it must beat it by {PROMOTE_MARGIN:.2f} "
               f"without losing more than {REGRESSION_TOLERANCE:.2f} precision. The agent keeps using {inc_name}.")
    row = m.OpsModel(org_key=org, task=task, industry=industry, version=ver, kind="logreg", status="production" if ok else "rejected",
                     metrics=json.dumps(cand), params=m.seal(params), dataset_hash=dhash, n_train=len(ytr), n_test=len(yte),
                     reason=(why + (f" ({reason})" if reason else ""))[:500], synthetic=int(synthetic))
    if ok and inc:
        inc.status = "retired"
    db.add(row)
    db.flush()
    return {"trained": True, "model": model_view(row), "promoted": ok, "why": why, "baseline": base}


def incumbent_metrics(db: Session, org: str, industry: str, task: str) -> Tuple[str, dict]:
    """What the agent actually uses for the task, and how it scores on held-out records."""
    inc = production(db, org, task)
    if inc:
        return f"model v{inc.version} ({inc.kind})", json.loads(inc.metrics)
    ds = registry.get(industry).datasets().get(task)
    ids, X, y = ds.build(gr.load(db, org, industry))
    te = [i for i, k in enumerate(ids) if _side(k) == "test"]
    return "deterministic rule", metrics([int(ds.baseline(X[i])) for i in te], [y[i] for i in te])
