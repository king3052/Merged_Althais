"""
Chart-review eval: run an extraction backend over the synthetic notes, keep what it returned, score it.

    python evals/chart_review_eval.py run   --backend gemini                       [--model NAME] [--only CR01,CR02]
    python evals/chart_review_eval.py run   --backend openai --base-url URL --model medgemma2   (MedGemma 2: vLLM, Ollama,
                                                                                                 a Model Garden endpoint)
    python evals/chart_review_eval.py score evals/outputs/<run>.json   [--gate]

`run` writes evals/outputs/<backend>-<model>-<date>.json: every case's facts as returned, the rules' result, time taken,
errors. Those files are what CI re-scores (no model call, no cost). `score` compares a run with the coder's labels
(evals/chart_review_labels.json). Until the coder's labels exist it scores against `intended` (the author's plan) and
says so loudly: that number is a smoke test, not the eval.

Metrics:
  E/M exact and within one level; under-coded and over-coded flags (precision and recall); "no separate E/M" agreement
  on the minor-procedure case; documented-but-not-billed services (precision and recall over case+code pairs); facts
  the quote check threw out (the model saying what the note doesn't); errors; seconds per note.
--gate exits 1 below the thresholds in GATES (precision first: a wrong flag costs coder time and carries compliance risk).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from collections import Counter
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
from chart_review_cases import CASES  # noqa: E402
import em_engine as em  # noqa: E402

OUT_DIR = os.path.join(HERE, "outputs")
LABELS = os.path.join(HERE, "chart_review_labels.json")
# starting thresholds, to be re-set after the first coder-labelled run (see the plan): precision over recall
GATES = {"under_precision": 0.85, "over_precision": 0.80, "within_one": 0.90, "missed_precision": 0.85, "quote_drop_rate_max": 0.05}


def run(backend, only: Optional[List[str]] = None, progress=print) -> dict:
    import chart_extract as cx
    results = {}
    for c in CASES:
        if only and c["id"] not in only:
            continue
        try:
            r = cx.review_note(c["note"], c["billed"], backend, synthetic=True)
            results[c["id"]] = {"ok": True, **r}
        except Exception as e:
            results[c["id"]] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}
        if progress:
            r = results[c["id"]]
            progress(f"{c['id']}: " + (f"{(r.get('em') or {}).get('supported', '-')} ({(r.get('em') or {}).get('direction', '-')}), "
                                       f"{len(r.get('missed') or [])} missed, {len(r.get('dropped') or [])} dropped, {r.get('seconds')}s"
                                       if r["ok"] else r["error"]))
    import chart_extract as cx
    return {"backend": getattr(backend, "label", ""), "prompt": cx.PROMPT_VERSION, "rules": em.TABLE_VERSION,
            "at": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z", "cases": results}


def _truth() -> (Dict[str, dict], str):
    if os.path.exists(LABELS):
        with open(LABELS) as f:
            return json.load(f)["cases"], "coder"
    return {c["id"]: {"em": c["intended"], "services": None} for c in CASES}, "intended"


def _billed_em(case) -> Optional[str]:
    return next((b for b in case["billed"] if b in em.LEVEL_OF), None)


def _direction(truth_code: str, billed: str) -> str:
    if truth_code == "none":
        return "no_em"
    d = em.LEVELS.index(em.LEVEL_OF[truth_code][1]) - em.LEVELS.index(em.LEVEL_OF[billed][1])
    return "under" if d > 0 else "over" if d < 0 else "match"


def _pr(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    return p, r


def score(run_data: dict, truth: Optional[Dict[str, dict]] = None, truth_kind: str = "") -> dict:
    if truth is None:
        truth, truth_kind = _truth()
    cases = {c["id"]: c for c in CASES}
    n = exact = within = errors = 0
    dropped = facts = 0
    secs: List[float] = []
    conf = Counter()          # (truth direction, predicted direction)
    miss_tp = miss_fp = miss_fn = 0
    no_em_hit = no_em_total = 0
    per_case = {}
    for cid, res in run_data["cases"].items():
        t = truth.get(cid)
        if not t or not t.get("em"):
            continue
        case = cases[cid]
        billed = _billed_em(case)
        if not res.get("ok"):
            errors += 1
            continue
        secs.append(res.get("seconds") or 0)
        dropped += len(res.get("dropped") or [])
        facts += (res.get("n_facts") or 0) + len(res.get("dropped") or [])
        e = res.get("em") or {}
        true_dir = _direction(t["em"], billed)
        if true_dir == "no_em":
            no_em_total += 1
            hit = bool(res.get("procedure_warning"))
            no_em_hit += hit
            per_case[cid] = {"truth": "none", "got": e.get("supported"), "ok": hit}
            continue
        n += 1
        got = e.get("supported", "")
        pred_dir = e.get("direction", "not_assessed")
        conf[(true_dir, pred_dir)] += 1
        exact += got == t["em"]
        within += got in em.LEVEL_OF and abs(em.LEVELS.index(em.LEVEL_OF[got][1]) - em.LEVELS.index(em.LEVEL_OF[t["em"]][1])) <= 1
        per_case[cid] = {"truth": t["em"], "got": got, "ok": got == t["em"], "truth_dir": true_dir, "dir": pred_dir}
        if t.get("services") is not None:            # coder labels only: what the note documents minus what was billed
            want = {s for s in t["services"]} - set(case["billed"])
            have = {c for m in res.get("missed") or [] for c in m.get("missing") or []}
            miss_tp += len(want & have)
            miss_fp += len(have - want)
            miss_fn += len(want - have)
    up, ur = _pr(conf[("under", "under")], sum(v for (td, pd), v in conf.items() if pd == "under" and td != "under"),
                 sum(v for (td, pd), v in conf.items() if td == "under" and pd != "under"))
    op, orr = _pr(conf[("over", "over")], sum(v for (td, pd), v in conf.items() if pd == "over" and td != "over"),
                  sum(v for (td, pd), v in conf.items() if td == "over" and pd != "over"))
    mp, mr = _pr(miss_tp, miss_fp, miss_fn) if truth_kind == "coder" else (None, None)
    out = {
        "backend": run_data.get("backend"), "prompt": run_data.get("prompt"), "truth": truth_kind,
        "cases_scored": n, "errors": errors,
        "exact": round(exact / n, 3) if n else None, "within_one": round(within / n, 3) if n else None,
        "under_precision": up, "under_recall": ur, "over_precision": op, "over_recall": orr,
        "no_em_flagged": f"{no_em_hit}/{no_em_total}",
        "missed_precision": mp, "missed_recall": mr,
        "quote_drop_rate": round(dropped / facts, 3) if facts else None,
        "seconds_per_note": round(sum(secs) / len(secs), 1) if secs else None,
        "confusion": {f"{a}->{b}": v for (a, b), v in sorted(conf.items())},
        "per_case": per_case,
    }
    for k in ("under_precision", "under_recall", "over_precision", "over_recall", "missed_precision", "missed_recall"):
        if out[k] is not None:
            out[k] = round(out[k], 3)
    return out


def gate_failures(s: dict) -> List[str]:
    bad = []
    for k, floor in GATES.items():
        if k == "quote_drop_rate_max":
            if s["quote_drop_rate"] is not None and s["quote_drop_rate"] > floor:
                bad.append(f"quote_drop_rate {s['quote_drop_rate']} > {floor}")
        elif s.get(k) is not None and s[k] < floor:
            bad.append(f"{k} {s[k]} < {floor}")
    if s["errors"]:
        bad.append(f"{s['errors']} notes errored")
    return bad


def table(s: dict) -> str:
    warn = ("" if s["truth"] == "coder" else
            "\n**Scored against the author's intended levels, not a coder's labels: a smoke test, not the eval.**\n")
    f = lambda v: "—" if v is None else (f"{v:.0%}" if isinstance(v, float) and v <= 1 else str(v))
    rows = [("Backend", s["backend"]), ("Cases scored", s["cases_scored"]), ("Errors", s["errors"]),
            ("E/M exact", f(s["exact"])), ("E/M within one level", f(s["within_one"])),
            ("Under-coded flags: precision / recall", f"{f(s['under_precision'])} / {f(s['under_recall'])}"),
            ("Over-coded flags: precision / recall", f"{f(s['over_precision'])} / {f(s['over_recall'])}"),
            ("No-separate-E/M case flagged", s["no_em_flagged"]),
            ("Missed services: precision / recall", f"{f(s['missed_precision'])} / {f(s['missed_recall'])}"),
            ("Facts thrown out by the quote check", f(s["quote_drop_rate"])), ("Seconds per note", f(s["seconds_per_note"]))]
    wrong = [f"{cid}: truth {v['truth']}, got {v['got'] or '-'}" for cid, v in sorted(s["per_case"].items()) if not v["ok"]]
    return (warn + "\n| Metric | Value |\n|---|---|\n" + "\n".join(f"| {a} | {b} |" for a, b in rows)
            + ("\n\nMisses:\n" + "\n".join("- " + w for w in wrong) if wrong else ""))


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--backend", choices=["gemini", "openai"], default="gemini")
    r.add_argument("--model")
    r.add_argument("--base-url")
    r.add_argument("--only")
    s = sub.add_parser("score")
    s.add_argument("path")
    s.add_argument("--gate", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        import chart_extract as cx
        backend = cx.gemini_backend(a.model) if a.backend == "gemini" else cx.openai_backend(a.base_url, a.model)
        data = run(backend, a.only.split(",") if a.only else None)
        os.makedirs(OUT_DIR, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", data["backend"]) + "-" + dt.date.today().isoformat() + ".json"
        path = os.path.join(OUT_DIR, name)
        with open(path, "w") as f:
            json.dump(data, f, indent=1)
        print(f"\nSaved {path}")
        print(table(score(data)))
        return 0
    with open(a.path) as f:
        sc = score(json.load(f))
    print(table(sc))
    if a.gate:
        bad = gate_failures(sc)
        if bad:
            print("\nGATE FAILED:\n  " + "\n  ".join(bad))
            return 1
        print("\nGate passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
