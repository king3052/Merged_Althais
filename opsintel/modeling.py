"""Model engineering: from an adapter's dataset to a versioned, executable, monitored model. Kept apart from agent
orchestration so any agent (or none) can use a task's model.

One training run (ops_training_runs) does, and records, each step:
    dataset      the industry adapter's DatasetSpec builds rows from the org's own graph. A quality report is kept (size,
                 class balance, missing values, duplicate ids, feature cardinality); too few rows or too few examples of
                 either class stops the run as "insufficient_data", with the numbers, instead of training anyway
    split        deterministic by id hash: test 20%, the rest (train + validation) for development. The same record always
                 lands on the same side
    candidates   classification: logistic regression, gradient-boosted trees, a small neural network (opsintel/ml.py).
                 Each is scored by 4-fold cross-validation over the development rows (its decision threshold tuned on the
                 out-of-fold scores), then refit on all of them. forecast: Holt's linear smoothing per
                 group, plus a robust-z anomaly detector on the same series
    selection    the candidate with the best cross-validated score (F1, or MAE for forecasts); the test set is used once, to
                 report it and to run the gate, never to choose
    gate         the selected candidate replaces what's in production (or the deterministic baseline) only if, on held-out
                 records, it beats it by PROMOTE_MARGIN F1 without losing more than REGRESSION_TOLERANCE precision (or cuts
                 MAE by FORECAST_GAIN), on at least MIN_TEST records. Otherwise every candidate is kept as "rejected"
    registry     every candidate is an ops_models row: version, architecture, sealed parameters (the artifact), test
                 metrics with calibration, latency and compute cost, feature importance, and a profile of the training
                 features so drift can be measured later
    inference    predict() loads the artifact and scores a record (the API exposes it at /api/ops/models/{id}/predict)
    drift        drift() compares today's records with the training profile (population stability index)

Unavailable: fine-tuning an open-weight language model needs a GPU training backend (OPS_FINETUNE_BACKEND). It is listed
with that status and never selected.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from collections import Counter
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from opsintel import graph as gr
from opsintel import ml
from opsintel import models as m
from opsintel import registry

PROMOTE_MARGIN = 0.02
REGRESSION_TOLERANCE = 0.02
FORECAST_GAIN = 0.05        # a forecaster must cut held-out MAE by 5% against the baseline or incumbent
MIN_TEST = 30
MIN_PRECISION = 0.5         # beating a useless baseline isn't enough: a promoted classifier is right at least half the time
MIN_F1 = 0.3
RETRAIN_AFTER = 20          # new verified outcomes or corrections for an agent before its task is retrained
CPU_USD_PER_SECOND = 0.000024   # Cloud Run vCPU-second list price: compute cost of in-process inference (an estimate)

metrics = ml.confusion      # kept for callers


def _bucket(i: str) -> int:
    return int(hashlib.sha256(i.encode()).hexdigest()[:8], 16) % 10


def _side(i: str) -> str:
    b = _bucket(i)
    return "test" if b in (0, 5) else "validation" if b == 1 else "train"


def trainers() -> List[dict]:
    out = [{"kind": "rules", "available": True, "label": "Deterministic rule", "note": "the adapter's baseline; every model must beat it"}]
    out += [{"kind": k, "available": True, "label": v[2], "note": "trained in-process on authorized records"} for k, v in ml.CLASSIFIERS.items()]
    out += [{"kind": "holt", "available": True, "label": "Holt exponential smoothing", "note": "time-series forecasting"},
            {"kind": "robust_z", "available": True, "label": "Robust z-score anomaly detection", "note": "unlabelled outlier detection"},
            {"kind": "open_weight_finetune", "available": bool(os.environ.get("OPS_FINETUNE_BACKEND")), "label": "Fine-tuned open-weight LLM",
             "note": "needs a GPU training backend (OPS_FINETUNE_BACKEND) and a task with free text. Not configured, so never selected."}]
    return out


ARCH = {**{k: v[2] for k, v in ml.CLASSIFIERS.items()}, "holt": "Holt exponential smoothing (per group)", "rules": "Deterministic rule"}


# ── registry ───────────────────────────────────────────────────────────────────────────────────────────────

def production(db: Session, org: str, task: str) -> Optional[m.OpsModel]:
    return db.scalar(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.task == task, m.OpsModel.status == "production")
                     .order_by(m.OpsModel.version.desc()).limit(1))


def model_view(r: m.OpsModel) -> dict:
    met = json.loads(r.metrics or "{}")
    return {"id": r.id, "task": r.task, "industry": r.industry, "version": r.version, "kind": r.kind, "architecture": ARCH.get(r.kind, r.kind),
            "status": r.status, "metrics": met, "n_train": r.n_train, "n_test": r.n_test, "reason": r.reason, "run_id": r.run_id or 0,
            "dataset_hash": r.dataset_hash[:12], "synthetic": bool(r.synthetic), "created_at": (r.created_at.isoformat() + "Z") if r.created_at else None}


def run_view(r: m.OpsTrainingRun) -> dict:
    return {"id": r.id, "task": r.task, "industry": r.industry, "status": r.status, "trigger": r.trigger, "dataset": json.loads(r.dataset or "{}"),
            "candidates": json.loads(r.candidates or "[]"), "selected_model_id": r.selected_model_id, "promoted": bool(r.promoted), "why": r.why,
            "seconds": r.seconds, "synthetic": bool(r.synthetic), "started_at": (r.started_at.isoformat() + "Z") if r.started_at else None,
            "finished_at": (r.finished_at.isoformat() + "Z") if r.finished_at else None}


def dataset_for(industry: str, template_key: str) -> Optional[registry.DatasetSpec]:
    for d in registry.get(industry).datasets().values():
        if template_key in d.templates:
            return d
    return None


def all_datasets(industries: List[str]) -> List[registry.DatasetSpec]:
    return [d for n in industries for d in registry.get(n).datasets().values()]


def labelled_rows(db: Session, org: str, industry: str, task: str) -> int:
    ds = registry.get(industry).datasets().get(task)
    if ds is None:
        return 0
    built = ds.build(gr.load(db, org, industry))
    return sum(len(v) for v in built.values()) if ds.kind == "forecast" else len(built[2])


# ── dataset construction ───────────────────────────────────────────────────────────────────────────────────

def _profile(X: List[dict]) -> Dict[str, Dict[str, float]]:
    out = {}
    for k in sorted({k for x in X for k in x}):
        c = Counter(str(x.get(k)) for x in X)
        out[k] = {v: round(n / len(X), 4) for v, n in c.most_common(25)}
    return out


def quality(ids: List[str], X: List[dict], y: List[int], ds: registry.DatasetSpec) -> dict:
    keys = sorted({k for x in X for k in x})
    missing = {k: sum(1 for x in X if x.get(k) in (None, "")) for k in keys}
    pos = sum(y)
    checks = []
    checks.append({"check": "rows", "ok": len(y) >= ds.min_rows, "detail": f"{len(y)} labelled rows ({ds.min_rows} needed)"})
    checks.append({"check": "positives", "ok": pos >= ds.min_positive, "detail": f"{pos} positive examples ({ds.min_positive} needed)"})
    checks.append({"check": "negatives", "ok": len(y) - pos >= ds.min_positive, "detail": f"{len(y) - pos} negative examples"})
    dup = len(ids) - len(set(ids))
    checks.append({"check": "duplicate ids", "ok": dup == 0, "detail": f"{dup} duplicates"})
    bad = [k for k, v in missing.items() if X and v / len(X) > 0.2]
    checks.append({"check": "missing values", "ok": not bad, "detail": ("over 20% missing: " + ", ".join(bad)) if bad else "under 20% for every feature"})
    return {"rows": len(y), "positives": pos, "negatives": len(y) - pos, "positive_rate": round(pos / len(y), 4) if y else 0.0,
            "features": [{"name": k, "distinct": len({str(x.get(k)) for x in X}), "missing": missing[k]} for k in keys],
            "target": ds.label, "checks": checks, "ok": all(c["ok"] for c in checks if c["check"] in ("rows", "positives", "negatives"))}


# ── training ───────────────────────────────────────────────────────────────────────────────────────────────

def _next_version(db: Session, org: str, task: str) -> int:
    return (db.scalar(select(func.max(m.OpsModel.version)).where(m.OpsModel.org_key == org, m.OpsModel.task == task)) or 0) + 1


def _finish(db: Session, run: m.OpsTrainingRun, t0: float, status: str, why: str) -> None:
    run.status, run.why = status, why[:500]
    run.seconds = round(time.time() - t0, 3)
    run.finished_at = m.now()
    db.flush()


def train(db: Session, org: str, industry: str, task: str, reason: str = "") -> dict:
    """One training run. Returns {"trained", "model" (the selected candidate's view or None), "promoted", "why", "run"}."""
    ds = registry.get(industry).datasets().get(task)
    if ds is None:
        return {"trained": False, "model": None, "promoted": False, "why": f"{industry} supplies no dataset for {task}.", "run": None}
    t0 = time.time()
    g = gr.load(db, org, industry)
    synthetic = any(p.get("synthetic") for p in g.provenance.values())
    run = m.OpsTrainingRun(org_key=org, task=task, industry=industry, trigger=(reason or "scheduled")[:255], synthetic=int(synthetic))
    db.add(run)
    db.flush()
    try:
        if ds.kind == "forecast":
            return _train_forecast(db, org, ds, g, run, t0, synthetic, reason)
        return _train_classifier(db, org, ds, g, run, t0, synthetic, reason)
    except Exception as e:                                       # noqa: BLE001 - recorded on the run, never hidden
        _finish(db, run, t0, "failed", f"{type(e).__name__}: {str(e)[:300]}")
        return {"trained": False, "model": None, "promoted": False, "why": run.why, "run": run_view(run)}


def _train_classifier(db, org, ds, g, run, t0, synthetic, reason) -> dict:
    ids, X, y = ds.build(g)
    q = quality(ids, X, y, ds)
    q["split"] = {"train": 0, "validation": 0, "test": 0}
    run.dataset = json.dumps(q)
    if not q["ok"]:
        failed = "; ".join(c["detail"] for c in q["checks"] if not c["ok"])
        _finish(db, run, t0, "insufficient_data", f"Not enough data to train: {failed}.")
        return {"trained": False, "model": None, "promoted": False, "why": run.why, "run": run_view(run)}
    sides = [_side(k) for k in ids]
    tr = [i for i, s in enumerate(sides) if s == "train"]
    va = [i for i, s in enumerate(sides) if s == "validation"]
    te = [i for i, s in enumerate(sides) if s == "test"]
    q["split"] = {"train": len(tr), "validation": len(va), "test": len(te)}
    run.dataset = json.dumps(q)
    Xte, yte = [X[i] for i in te], [y[i] for i in te]
    dhash = hashlib.sha256(json.dumps([ids, y], sort_keys=True).encode()).hexdigest()
    base = ml.confusion([int(ds.baseline(x)) for x in Xte], yte)
    base_va = ml.confusion([int(ds.baseline(X[i])) for i in tr + va], [y[i] for i in tr + va])

    cands = []
    dev = tr + va                                             # selection: 4-fold cross-validation over train + validation
    folds = [[i for i in dev if _bucket(ids[i] + "#cv") % 4 == k] for k in range(4)]
    Xdev, ydev = [X[i] for i in dev], [y[i] for i in dev]
    for kind, (fit, proba, label) in ml.CLASSIFIERS.items():
        oof_s, oof_y = [], []
        for k in range(4):
            hold = set(folds[k])
            fp = fit([X[i] for i in dev if i not in hold], [y[i] for i in dev if i not in hold])
            oof_s += [proba(fp, X[i]) for i in folds[k]]
            oof_y += [y[i] for i in folds[k]]
        thr = ml.best_threshold(oof_s, oof_y)
        val = ml.confusion([int(v >= thr) for v in oof_s], oof_y)
        a = time.perf_counter()
        params = fit(Xdev, ydev)                              # refit on everything but the test set
        train_ms = (time.perf_counter() - a) * 1000
        a = time.perf_counter()
        ste = [proba(params, x) for x in Xte]
        lat_us = (time.perf_counter() - a) * 1e6 / max(1, len(Xte))
        test = ml.confusion([int(v >= thr) for v in ste], yte)
        test.update({"auc": ml.auc(ste, yte), **{k: v for k, v in ml.calibration(ste, yte).items()}, "threshold": thr,
                     "latency_us_per_prediction": round(lat_us, 1), "train_ms": round(train_ms, 1),
                     "cost_per_1k_predictions_usd": round(lat_us * 1e-6 * 1000 * CPU_USD_PER_SECOND, 8),
                     "baseline": base, "baseline_label": ds.baseline_label, "validation": val, "selection": "4-fold cross-validation",
                     "importance": ml.permutation_importance(lambda x, p=params, f=proba: f(p, x), Xte, yte, thr)[:12],
                     "profile": _profile(Xdev), "params_size": len(json.dumps(params))})
        if kind == "gbt":
            test["split_gain"] = params.get("gain", {})
        cands.append({"kind": kind, "label": label, "params": {**params, "threshold": thr}, "val": val, "test": test, "train_ms": train_ms})

    best = max(cands, key=lambda c: (c["val"]["f1"], c["val"]["precision"], -c["test"]["latency_us_per_prediction"]))
    inc = production(db, org, ds.task)
    inc_m = json.loads(inc.metrics) if inc else base
    inc_name = f"production v{inc.version} ({ARCH.get(inc.kind, inc.kind)})" if inc else "the deterministic rule"
    cm = best["test"]
    ok = (len(yte) >= MIN_TEST and cm["f1"] >= inc_m.get("f1", 0) + PROMOTE_MARGIN
          and cm["precision"] >= inc_m.get("precision", 0) - REGRESSION_TOLERANCE
          and cm["precision"] >= MIN_PRECISION and cm["f1"] >= MIN_F1)
    if len(yte) < MIN_TEST:
        why = f"Not promoted: tested on {len(yte)} held-out records, fewer than {MIN_TEST}."
    elif cm["precision"] < MIN_PRECISION or cm["f1"] < MIN_F1:
        why = (f"Not promoted: the best candidate ({best['label']}) reached precision {cm['precision']:.2f} and F1 {cm['f1']:.2f} on held-out "
               f"records, under the floor ({MIN_PRECISION:.2f} precision, {MIN_F1:.2f} F1). The signal in these features is too weak; "
               f"more history or new features (e.g. material lot, operator) are needed.")
    elif ok:
        why = f"Promoted {best['label']}: F1 {cm['f1']:.2f} vs {inc_m.get('f1', 0):.2f} for {inc_name}, precision {cm['precision']:.2f}."
    else:
        why = (f"Not promoted: the best candidate ({best['label']}) scored F1 {cm['f1']:.2f} vs {inc_m.get('f1', 0):.2f} for {inc_name}; "
               f"it must beat it by {PROMOTE_MARGIN:.2f} without losing more than {REGRESSION_TOLERANCE:.2f} precision. {inc_name[0].upper() + inc_name[1:]} stays.")
    summary = []
    for c in cands:
        chosen = c is best
        row = m.OpsModel(org_key=org, task=ds.task, industry=run.industry, version=_next_version(db, org, ds.task), kind=c["kind"],
                         status="production" if (chosen and ok) else "rejected", metrics=json.dumps(c["test"]), params=m.seal(c["params"]),
                         dataset_hash=dhash, n_train=len(tr) + len(va), n_test=len(yte), synthetic=int(synthetic), run_id=run.id,
                         reason=((why if chosen else f"Not selected: cross-validated F1 {c['val']['f1']:.2f} vs {best['val']['f1']:.2f} for {best['label']}.")
                                 + (f" ({reason})" if reason else ""))[:500])
        db.add(row)
        db.flush()
        c["id"] = row.id
        summary.append({"kind": c["kind"], "label": c["label"], "model_id": row.id, "selected": chosen,
                        "validation": {k: c["val"][k] for k in ("precision", "recall", "f1")},
                        "test": {k: c["test"][k] for k in ("precision", "recall", "f1", "auc", "brier", "ece", "latency_us_per_prediction")},
                        "train_ms": round(c["train_ms"], 1)})
    summary.append({"kind": "rules", "label": ds.baseline_label, "model_id": 0, "selected": False,
                    "validation": {k: base_va[k] for k in ("precision", "recall", "f1")}, "test": {k: base[k] for k in ("precision", "recall", "f1")}})
    if ok and inc:
        inc.status = "retired"
    run.candidates = json.dumps(summary)
    run.selected_model_id, run.promoted = best["id"], int(ok)
    _finish(db, run, t0, "done", why)
    sel = db.get(m.OpsModel, best["id"])
    return {"trained": True, "model": model_view(sel), "promoted": ok, "why": why, "baseline": base, "run": run_view(run)}


def _train_forecast(db, org, ds, g, run, t0, synthetic, reason) -> dict:
    series = ds.build(g)
    n = sum(len(v) for v in series.values())
    groups = {k: v for k, v in series.items() if len(v) >= 10}
    rep = {"rows": n, "groups": len(series), "usable_groups": len(groups), "target": ds.label,
           "checks": [{"check": "rows", "ok": n >= ds.min_rows, "detail": f"{n} observations ({ds.min_rows} needed)"},
                      {"check": "history per group", "ok": bool(groups), "detail": f"{len(groups)} of {len(series)} groups have 10+ observations"}]}
    rep["ok"] = all(c["ok"] for c in rep["checks"])
    run.dataset = json.dumps(rep)
    if not rep["ok"]:
        _finish(db, run, t0, "insufficient_data", "Not enough data to train: " + "; ".join(c["detail"] for c in rep["checks"] if not c["ok"]) + ".")
        return {"trained": False, "model": None, "promoted": False, "why": run.why, "run": run_view(run)}
    a = time.perf_counter()
    params, preds, bases, ys, per = {}, [], [], [], {}
    anomalies = []
    train_vals = {}
    for k, pts in groups.items():
        vals = [v for _, v in pts]
        cut = max(5, int(len(vals) * 0.8))
        fitp = ml.fit_holt(vals[:cut])
        f = ml.holt(vals, fitp["alpha"], fitp["beta"])
        mean = sum(vals[:cut]) / cut
        params[k] = {**fitp, "level_series": vals[-20:]}
        train_vals[k] = vals[:cut]
        p_te, y_te = f[cut:], vals[cut:]
        preds += p_te
        ys += y_te
        bases += [mean] * len(y_te)
        per[k] = {"model": ml.regression_metrics(p_te, y_te), "baseline": ml.regression_metrics([mean] * len(y_te), y_te), "alpha": fitp["alpha"], "beta": fitp["beta"]}
    det = ml.fit_robust_z(train_vals)
    for k, pts in groups.items():
        cut = max(5, int(len(pts) * 0.8))
        for t, v in pts[cut:]:
            z = ml.robust_z(det, k, v)
            if abs(z) > det["cut"]:
                anomalies.append({"group": k, "at": t[:10], "value": v, "z": round(z, 2)})
    train_ms = (time.perf_counter() - a) * 1000
    mm, bm = ml.regression_metrics(preds, ys), ml.regression_metrics(bases, ys)
    inc = production(db, org, ds.task)
    inc_mae = json.loads(inc.metrics).get("mae") if inc else bm["mae"]
    inc_name = f"production v{inc.version}" if inc else "the station average"
    ok = len(ys) >= MIN_TEST and mm["mae"] <= inc_mae * (1 - FORECAST_GAIN)
    why = (f"Promoted: held-out MAE {mm['mae']:.2f} h vs {inc_mae:.2f} h for {inc_name}." if ok else
           f"Not promoted: held-out MAE {mm['mae']:.2f} h vs {inc_mae:.2f} h for {inc_name}; it must be {FORECAST_GAIN:.0%} lower"
           + (f" on at least {MIN_TEST} held-out points ({len(ys)} here)" if len(ys) < MIN_TEST else "") + ".")
    met = {**mm, "baseline": bm, "baseline_label": ds.baseline_label, "per_group": per, "anomalies": anomalies[:30],
           "anomaly_detector": {"kind": "robust_z", "cut": det["cut"], "groups": det["groups"]}, "train_ms": round(train_ms, 1),
           "latency_us_per_prediction": round(train_ms * 1000 / max(1, n), 1), "cost_per_1k_predictions_usd": 0.0}
    dhash = hashlib.sha256(json.dumps(series, sort_keys=True).encode()).hexdigest()
    row = m.OpsModel(org_key=org, task=ds.task, industry=run.industry, version=_next_version(db, org, ds.task), kind="holt",
                     status="production" if ok else "rejected", metrics=json.dumps(met), params=m.seal({"groups": params, "detector": det}),
                     dataset_hash=dhash, n_train=n - len(ys), n_test=len(ys), synthetic=int(synthetic), run_id=run.id,
                     reason=(why + (f" ({reason})" if reason else ""))[:500])
    if ok and inc:
        inc.status = "retired"
    db.add(row)
    db.flush()
    run.candidates = json.dumps([{"kind": "holt", "label": ARCH["holt"], "model_id": row.id, "selected": True, "test": {"mae": mm["mae"], "rmse": mm["rmse"]}},
                                 {"kind": "rules", "label": ds.baseline_label, "model_id": 0, "selected": False, "test": {"mae": bm["mae"], "rmse": bm["rmse"]}}])
    run.selected_model_id, run.promoted = row.id, int(ok)
    _finish(db, run, t0, "done", why)
    return {"trained": True, "model": model_view(row), "promoted": ok, "why": why, "run": run_view(run)}


def incumbent_metrics(db: Session, org: str, industry: str, task: str) -> Tuple[str, dict]:
    """What the agent actually uses for the task, and how it scores on held-out records."""
    inc = production(db, org, task)
    if inc:
        return f"model v{inc.version} ({ARCH.get(inc.kind, inc.kind)})", json.loads(inc.metrics)
    ds = registry.get(industry).datasets().get(task)
    ids, X, y = ds.build(gr.load(db, org, industry))
    te = [i for i, k in enumerate(ids) if _side(k) == "test"]
    return "deterministic rule", ml.confusion([int(ds.baseline(X[i])) for i in te], [y[i] for i in te])


# ── inference and monitoring ───────────────────────────────────────────────────────────────────────────────

def predict(db: Session, org: str, model_id: int, features: dict) -> dict:
    r = db.scalar(select(m.OpsModel).where(m.OpsModel.org_key == org, m.OpsModel.id == model_id))
    if r is None:
        raise KeyError("model")
    p = m.unseal(r.params, {})
    a = time.perf_counter()
    if r.kind in ml.CLASSIFIERS:
        prob = ml.CLASSIFIERS[r.kind][1](p, {k: v for k, v in features.items() if isinstance(v, (str, int, float, bool))})
        out = {"probability": round(prob, 4), "prediction": int(prob >= p.get("threshold", 0.5)), "threshold": p.get("threshold", 0.5)}
    elif r.kind == "holt":
        grp = str(features.get("group", ""))
        gp = p["groups"].get(grp)
        if gp is None:
            raise ValueError(f"No series for {grp!r}. Known: {', '.join(sorted(p['groups']))}")
        f = ml.holt(gp["level_series"] + [gp["level_series"][-1]], gp["alpha"], gp["beta"])
        out = {"forecast": round(f[-1], 3), "group": grp}
        if "value" in features:
            z = ml.robust_z(p["detector"], grp, float(features["value"]))
            out.update({"z": round(z, 2), "anomaly": abs(z) > p["detector"]["cut"]})
    else:
        raise ValueError(f"{r.kind} models have no inference endpoint")
    out.update({"model_id": r.id, "version": r.version, "kind": r.kind, "status": r.status, "latency_us": round((time.perf_counter() - a) * 1e6, 1)})
    return out


def drift(db: Session, org: str, r: m.OpsModel) -> dict:
    """Today's records against the training profile. PSI < 0.1 stable, < 0.25 moderate, else drifted."""
    met = json.loads(r.metrics or "{}")
    prof = met.get("profile")
    ds = registry.get(r.industry).datasets().get(r.task)
    if not prof or ds is None or ds.kind != "classification":
        return {"available": False, "why": "Drift is measured for classification models with a training profile."}
    _, X, _ = ds.build(gr.load(db, org, r.industry))
    if not X:
        return {"available": False, "why": "No current records."}
    cur = _profile(X)
    out = {}
    for k, dist in prof.items():
        c = cur.get(k, {})
        s = 0.0
        for v in set(dist) | set(c):
            pa, pb = max(dist.get(v, 0.0), 1e-4), max(c.get(v, 0.0), 1e-4)
            s += (pb - pa) * math.log(pb / pa)
        out[k] = round(s, 4)
    worst = max(out.values()) if out else 0.0
    return {"available": True, "psi": out, "max_psi": worst, "rows_now": len(X), "rows_trained": r.n_train,
            "status": "stable" if worst < 0.1 else "moderate" if worst < 0.25 else "drifted"}


def registry_view(db: Session, org: str, industry: Optional[str] = None) -> dict:
    q = select(m.OpsModel).where(m.OpsModel.org_key == org)
    rq = select(m.OpsTrainingRun).where(m.OpsTrainingRun.org_key == org)
    if industry:
        q, rq = q.where(m.OpsModel.industry == industry), rq.where(m.OpsTrainingRun.industry == industry)
    rows = db.scalars(q.order_by(m.OpsModel.task, m.OpsModel.version.desc())).all()
    runs = db.scalars(rq.order_by(m.OpsTrainingRun.id.desc()).limit(60)).all()
    agents = db.scalars(select(m.OpsAgent).where(m.OpsAgent.org_key == org)).all()
    tasks = {}
    inds = [industry] if industry else [c for c in {r.industry for r in db.scalars(select(m.OpsConnector).where(m.OpsConnector.org_key == org))}]
    for ds in all_datasets([i for i in inds if i in registry.names()]):
        prod = next((r for r in rows if r.task == ds.task and r.status == "production"), None)
        last = next((r for r in runs if r.task == ds.task), None)
        tasks[ds.task] = {"task": ds.task, "label": ds.label, "objective": ds.objective, "kind": ds.kind, "baseline_label": ds.baseline_label,
                          "production": model_view(prod) if prod else None, "last_run": run_view(last) if last else None,
                          "versions": sum(1 for r in rows if r.task == ds.task),
                          "agents": [{"id": a.id, "key": a.template_key} for a in agents if a.template_key in ds.templates]}
    return {"models": [model_view(r) for r in rows], "runs": [run_view(r) for r in runs], "tasks": list(tasks.values()), "trainers": trainers(),
            "gate": {"min_precision": MIN_PRECISION, "min_f1": MIN_F1, "margin": PROMOTE_MARGIN, "regression_tolerance": REGRESSION_TOLERANCE, "min_test": MIN_TEST, "forecast_gain": FORECAST_GAIN}}
