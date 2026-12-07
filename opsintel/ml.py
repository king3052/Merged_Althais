"""The learners Althais trains, in pure Python (no ML runtime is installed in this service, and the datasets are
thousands of rows, not millions). Every learner is fit on real rows, persisted as a JSON artifact (sealed in
ops_models.params), and loaded again for inference: these are executable models, not labels on rules.

Classification (features are dicts of categorical/boolean values, one-hot encoded as "key=value"):
    logreg   logistic regression, SGD with L2
    gbt      gradient-boosted decision trees (depth 2, log-loss), splits on one-hot features
    mlp      a small neural network: one hidden layer of 16 tanh units, sigmoid output, SGD

Unlabelled / time series:
    robust_z anomaly detection: median and MAD per group; |z| > 3.5 is an anomaly
    holt     Holt's linear exponential smoothing, one-step-ahead forecasts, smoothing chosen on the training part

Evaluation: precision, recall, F1, accuracy, ROC AUC, Brier score, expected calibration error, permutation feature
importance; MAE/RMSE for forecasts; population stability index (PSI) for drift.
"""
from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from typing import Callable, Dict, List, Sequence, Tuple


def feats(x: dict) -> List[str]:
    out = [f"{k}={v}" for k, v in sorted(x.items())]
    if "payer" in x and "code" in x:
        out.append(f"payer|code={x['payer']}|{x['code']}")
    return out


def sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


# ── logistic regression ────────────────────────────────────────────────────────────────────────────────────

def fit_logreg(X: List[dict], y: List[int], epochs: int = 40, lr: float = 0.2, l2: float = 1e-4, seed: int = 13) -> dict:
    w: Dict[str, float] = {}
    b = 0.0
    idx = list(range(len(X)))
    rnd = random.Random(seed)
    F = [feats(x) for x in X]
    for _ in range(epochs):
        rnd.shuffle(idx)
        for i in idx:
            g = sigmoid(b + sum(w.get(f, 0.0) for f in F[i])) - y[i]
            b -= lr * g
            for f in F[i]:
                w[f] = w.get(f, 0.0) - lr * (g + l2 * w.get(f, 0.0))
    return {"w": {k: round(v, 6) for k, v in w.items() if abs(v) > 1e-6}, "b": round(b, 6)}


def proba_logreg(p: dict, x: dict) -> float:
    return sigmoid(p["b"] + sum(p["w"].get(f, 0.0) for f in feats(x)))


# ── gradient-boosted trees ─────────────────────────────────────────────────────────────────────────────────

def _best_split(rows: List[int], F: List[set], g: List[float], h: List[float], lam: float, min_leaf: int):
    G, H = sum(g[i] for i in rows), sum(h[i] for i in rows)
    sg, sh, cnt = defaultdict(float), defaultdict(float), Counter()
    for i in rows:
        for f in F[i]:
            sg[f] += g[i]
            sh[f] += h[i]
            cnt[f] += 1
    base = G * G / (H + lam)
    best, gain = None, 1e-9
    for f, n in cnt.items():
        if n < min_leaf or len(rows) - n < min_leaf:
            continue
        gl, hl = sg[f], sh[f]
        gr_, hr = G - gl, H - hl
        v = gl * gl / (hl + lam) + gr_ * gr_ / (hr + lam) - base
        if v > gain:
            best, gain = f, v
    return best, gain


def _tree(rows, F, g, h, depth, lam, min_leaf, imp):
    if depth > 0 and len(rows) >= 2 * min_leaf:
        f, gain = _best_split(rows, F, g, h, lam, min_leaf)
        if f is not None:
            imp[f] += gain
            yes = [i for i in rows if f in F[i]]
            no = [i for i in rows if f not in F[i]]
            return {"f": f, "y": _tree(yes, F, g, h, depth - 1, lam, min_leaf, imp), "n": _tree(no, F, g, h, depth - 1, lam, min_leaf, imp)}
    G, H = sum(g[i] for i in rows), sum(h[i] for i in rows)
    return {"v": round(-G / (H + lam), 6)}


def _walk(t: dict, fs: set) -> float:
    while "f" in t:
        t = t["y"] if t["f"] in fs else t["n"]
    return t["v"]


def fit_gbt(X: List[dict], y: List[int], rounds: int = 60, lr: float = 0.2, depth: int = 2, lam: float = 1.0, min_leaf: int = 5) -> dict:
    F = [set(feats(x)) for x in X]
    pos = max(1, sum(y))
    b = math.log(pos / max(1, len(y) - pos))
    z = [b] * len(X)
    trees, imp = [], Counter()
    rows = list(range(len(X)))
    for _ in range(rounds):
        p = [sigmoid(v) for v in z]
        g = [p[i] - y[i] for i in rows]
        h = [max(1e-6, p[i] * (1 - p[i])) for i in rows]
        t = _tree(rows, F, g, h, depth, lam, min_leaf, imp)
        if "f" not in t and abs(t["v"]) < 1e-6:
            break
        trees.append(t)
        for i in rows:
            z[i] += lr * _walk(t, F[i])
    return {"b": round(b, 6), "lr": lr, "trees": trees, "gain": {k: round(v, 4) for k, v in imp.most_common(40)}}


def proba_gbt(p: dict, x: dict) -> float:
    fs = set(feats(x))
    return sigmoid(p["b"] + p["lr"] * sum(_walk(t, fs) for t in p["trees"]))


# ── small neural network ───────────────────────────────────────────────────────────────────────────────────

def fit_mlp(X: List[dict], y: List[int], hidden: int = 16, epochs: int = 25, lr: float = 0.05, seed: int = 7) -> dict:
    rnd = random.Random(seed)
    F = [feats(x) for x in X]
    vocab = sorted({f for fs in F for f in fs})
    W1 = {f: [rnd.gauss(0, 0.3) for _ in range(hidden)] for f in vocab}
    b1 = [0.0] * hidden
    W2 = [rnd.gauss(0, 0.3) for _ in range(hidden)]
    b2 = 0.0
    idx = list(range(len(X)))
    for _ in range(epochs):
        rnd.shuffle(idx)
        for i in idx:
            pre = b1[:]
            for f in F[i]:
                wf = W1[f]
                for k in range(hidden):
                    pre[k] += wf[k]
            a = [math.tanh(v) for v in pre]
            out = sigmoid(b2 + sum(W2[k] * a[k] for k in range(hidden)))
            d = out - y[i]
            dh = [d * W2[k] * (1 - a[k] * a[k]) for k in range(hidden)]
            for k in range(hidden):
                W2[k] -= lr * d * a[k]
                b1[k] -= lr * dh[k]
            b2 -= lr * d
            for f in F[i]:
                wf = W1[f]
                for k in range(hidden):
                    wf[k] -= lr * dh[k]
    r = lambda v: round(v, 5)
    return {"W1": {f: [r(v) for v in ws] for f, ws in W1.items()}, "b1": [r(v) for v in b1], "W2": [r(v) for v in W2], "b2": r(b2)}


def proba_mlp(p: dict, x: dict) -> float:
    h = list(p["b1"])
    for f in feats(x):
        wf = p["W1"].get(f)
        if wf:
            for k in range(len(h)):
                h[k] += wf[k]
    return sigmoid(p["b2"] + sum(w * math.tanh(v) for w, v in zip(p["W2"], h)))


CLASSIFIERS: Dict[str, Tuple[Callable, Callable, str]] = {
    "logreg": (fit_logreg, proba_logreg, "Logistic regression (one-hot features, L2)"),
    "gbt": (fit_gbt, proba_gbt, "Gradient-boosted trees (60 rounds, depth 2)"),
    "mlp": (fit_mlp, proba_mlp, "Neural network (1 hidden layer, 16 units)"),
}


# ── classification metrics ─────────────────────────────────────────────────────────────────────────────────

def confusion(pred: Sequence[int], y: Sequence[int]) -> dict:
    tp = sum(1 for p, t in zip(pred, y) if p and t)
    fp = sum(1 for p, t in zip(pred, y) if p and not t)
    fn = sum(1 for p, t in zip(pred, y) if not p and t)
    tn = len(y) - tp - fp - fn
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4), "accuracy": round((tp + tn) / len(y), 4) if y else 0.0,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": len(y)}


def auc(scores: Sequence[float], y: Sequence[int]) -> float:
    pos = [s for s, t in zip(scores, y) if t]
    neg = [s for s, t in zip(scores, y) if not t]
    if not pos or not neg:
        return 0.0
    ranked = sorted((s, t) for s, t in zip(scores, y))
    i, rank_sum = 0, 0.0
    while i < len(ranked):
        j = i
        while j < len(ranked) and ranked[j][0] == ranked[i][0]:
            j += 1
        avg = (i + j + 1) / 2
        rank_sum += avg * sum(1 for k in range(i, j) if ranked[k][1])
        i = j
    return round((rank_sum - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)), 4)


def calibration(scores: Sequence[float], y: Sequence[int], bins: int = 10) -> dict:
    brier = sum((s - t) ** 2 for s, t in zip(scores, y)) / max(1, len(y))
    table, ece = [], 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, s in enumerate(scores) if lo <= s < hi or (b == bins - 1 and s == 1.0)]
        if not idx:
            continue
        conf = sum(scores[i] for i in idx) / len(idx)
        acc = sum(y[i] for i in idx) / len(idx)
        ece += len(idx) / len(y) * abs(conf - acc)
        table.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": len(idx), "predicted": round(conf, 3), "observed": round(acc, 3)})
    return {"brier": round(brier, 4), "ece": round(ece, 4), "reliability": table}


def best_threshold(scores: Sequence[float], y: Sequence[int]) -> float:
    best, at = -1.0, 0.5
    for t in [i / 20 for i in range(2, 19)]:
        f = confusion([int(s >= t) for s in scores], y)["f1"]
        if f > best + 1e-9:
            best, at = f, t
    return at


def permutation_importance(proba: Callable[[dict], float], X: List[dict], y: List[int], threshold: float, seed: int = 3) -> List[dict]:
    """F1 lost when one feature's values are shuffled among the evaluation rows: what the model actually relies on."""
    base = confusion([int(proba(x) >= threshold) for x in X], y)["f1"]
    keys = sorted({k for x in X for k in x})
    rnd = random.Random(seed)
    out = []
    for k in keys:
        vals = [x.get(k) for x in X]
        rnd.shuffle(vals)
        Xp = [{**x, k: v} for x, v in zip(X, vals)]
        f = confusion([int(proba(x) >= threshold) for x in Xp], y)["f1"]
        out.append({"feature": k, "importance": round(base - f, 4)})
    return sorted(out, key=lambda d: -d["importance"])


# ── drift ──────────────────────────────────────────────────────────────────────────────────────────────────

def psi(train: List[dict], current: List[dict]) -> Dict[str, float]:
    """Population stability index per feature (categorical). < 0.1 stable, 0.1-0.25 moderate, > 0.25 drifted."""
    out = {}
    for k in sorted({k for x in train for k in x}):
        a = Counter(str(x.get(k)) for x in train)
        b = Counter(str(x.get(k)) for x in current)
        na, nb = sum(a.values()) or 1, sum(b.values()) or 1
        s = 0.0
        for v in set(a) | set(b):
            pa, pb = max(a[v] / na, 1e-4), max(b[v] / nb, 1e-4)
            s += (pb - pa) * math.log(pb / pa)
        out[k] = round(s, 4)
    return out


# ── anomaly detection and forecasting ──────────────────────────────────────────────────────────────────────

def _median(v: List[float]) -> float:
    s = sorted(v)
    n = len(s)
    return (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2) if n else 0.0


def fit_robust_z(groups: Dict[str, List[float]]) -> dict:
    out = {}
    for g, v in groups.items():
        med = _median(v)
        mad = _median([abs(x - med) for x in v]) or 1e-6
        out[g] = {"median": round(med, 4), "mad": round(mad, 4), "n": len(v)}
    return {"groups": out, "cut": 3.5}


def robust_z(p: dict, group: str, value: float) -> float:
    s = p["groups"].get(group)
    return 0.0 if not s else 0.6745 * (value - s["median"]) / s["mad"]


def holt(series: List[float], alpha: float, beta: float) -> List[float]:
    """One-step-ahead forecasts: out[i] is the forecast for series[i] made from series[:i]."""
    if not series:
        return []
    level, trend = series[0], 0.0
    out = [series[0]]
    for x in series[1:]:
        out.append(level + trend)
        prev = level
        level = alpha * x + (1 - alpha) * (level + trend)
        trend = beta * (level - prev) + (1 - beta) * trend
    return out


def fit_holt(series: List[float]) -> dict:
    best = None
    for a in (0.1, 0.2, 0.3, 0.5, 0.7):
        for b in (0.0, 0.05, 0.1, 0.2):
            f = holt(series, a, b)
            err = sum(abs(x - y) for x, y in zip(series[1:], f[1:])) / max(1, len(series) - 1)
            if best is None or err < best[0]:
                best = (err, a, b)
    return {"alpha": best[1], "beta": best[2]} if best else {"alpha": 0.3, "beta": 0.0}


def regression_metrics(pred: List[float], y: List[float]) -> dict:
    n = max(1, len(y))
    mae = sum(abs(p - t) for p, t in zip(pred, y)) / n
    rmse = math.sqrt(sum((p - t) ** 2 for p, t in zip(pred, y)) / n)
    return {"mae": round(mae, 4), "rmse": round(rmse, 4), "n": len(y)}
