"""The engine: finds workloads, and turns one into a tested model (dataset -> candidates -> train -> test -> improve -> decide).

Training happens in a child process (mlcore.py) that gets no secrets, no database and no test answers. Runs are rows in
me_runs, so they survive a restart: a run whose server went away is started again, twice at most."""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, defaultdict
from functools import lru_cache
from typing import Dict, List, Optional

from sqlalchemy import func, or_, select, update

import agent_loop as al
import tenancy
from auth import SessionLocal
from modelengine import catalog, data, improve, providers, scoring, store
from modelengine import models as m

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("MODEL_ENGINE_DIR") or os.path.join(os.path.dirname(HERE), "model_artifacts")
WORKER = secrets.token_hex(8)
DEFAULTS = {"target": 0.9, "tolerance": 0.02, "min_test": 30, "min_valid": 0.98, "max_p95_ms": 2000, "minutes": 20, "budget_usd": 5.0,
            "compute_per_hour": 0.5, "external_ok": False, "provider": {}, "price_in": None, "price_out": None,
            # benchmarking: which outside models ("openai/gpt-..."), on at most this many test rows, for at most this much
            "connections": {}, "prices": {}, "bench": [], "bench_rows": 300, "bench_usd": 2.0,
            # the improvement loop: most rounds, and how many rounds without a gain before it stops
            "max_rounds": 6, "patience": 2,
            "cloud": {}, "cloud_ok": False,
            # working by itself: every one of these is an admin's choice, and off to begin with
            "capture": False, "offload": True, "auto_build": False, "auto_retrain": False, "approval": "person", "retrain_rows": 100, "monthly_usd": 25.0,
            "tools": [], "assistant_external": False}
SECRET = ("provider", "connections", "cloud")            # settings that hold keys: never sent to the browser
MIN_EXAMPLES = 60


class Stop(Exception):
    """Ends a run with a reason a person can read."""


# ── shared helpers ──────────────────────────────────────────────────────────────────────────────────────────────────

def ready() -> str:
    """'' when this server can train, else why not."""
    missing = _missing()
    return f"Training isn't installed on this server (missing {missing}). See docs/MODEL_ENGINE.md." if missing else ""


def python() -> str:
    """The interpreter that trains: its own environment (venv-ml), because PyTorch's libraries need newer versions of
    packages the web app pins. MODEL_ENGINE_PYTHON names another one."""
    own = os.path.join(os.path.dirname(HERE), "venv-ml", "bin", "python")
    return os.environ.get("MODEL_ENGINE_PYTHON") or (own if os.path.exists(own) else sys.executable)


@lru_cache(maxsize=1)
def _missing() -> str:
    code = "from importlib.util import find_spec as f; print(', '.join(p for p in ('torch','sklearn','transformers','peft','trl','optuna') if f(p) is None))"
    try:
        return subprocess.run([python(), "-c", code], capture_output=True, text=True, timeout=30, check=True, env=child_env()).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "a working Python for training"


def settings(db, org: str) -> dict:
    row = db.scalar(select(m.Settings).where(m.Settings.org_key == org))
    return {**DEFAULTS, **(m.unseal(row.sealed) if row else {})}


def save_settings(db, org: str, **change) -> None:
    row = db.scalar(select(m.Settings).where(m.Settings.org_key == org))
    if row is None:
        row = m.Settings(org_key=org)
        db.add(row)
    row.sealed = m.seal({**m.unseal(row.sealed), **change})
    db.flush()


def org_dir(org: str) -> str:
    d = os.path.join(ROOT, hashlib.sha256(org.encode()).hexdigest()[:24])
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def folder_sha(folder: str) -> str:
    h = hashlib.sha256()
    for base, dirs, files in os.walk(folder):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(base, f)
            h.update(os.path.relpath(p, folder).encode() + b"\0")
            with open(p, "rb") as fh:
                while chunk := fh.read(1 << 20):
                    h.update(chunk)
    return h.hexdigest()


def child_env() -> dict:
    """What the training process may see: paths and the model hub's settings. No keys, no database address."""
    keep = ("PATH", "HOME", "TMPDIR", "LANG", "HF_HOME", "HF_TOKEN", "HF_HUB_OFFLINE", "MODEL_ENGINE_LOADED", "SSL_CERT_FILE", "CUDA_VISIBLE_DEVICES")
    return {**{k: os.environ[k] for k in keep if k in os.environ}, "MODEL_ENGINE_CHILD": "1", "PYTHONUNBUFFERED": "1"}


def ml(cmd: str, folder: str, seconds: float, tick=None) -> None:
    with open(os.path.join(folder, "log.txt"), "ab") as log:
        p = subprocess.Popen([python(), os.path.join(HERE, "mlcore.py"), cmd, folder], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             env=child_env(), cwd=folder)
        end = time.time() + seconds
        try:
            while p.poll() is None:
                if time.time() > end:
                    raise TimeoutError
                if tick:
                    tick(folder)
                time.sleep(0.5)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
    if p.returncode:
        raise RuntimeError(f"the {cmd} process stopped with code {p.returncode}")


class Job:
    """A private folder for one child process, gone afterwards: it holds training text in the clear."""

    def __init__(self, doc: dict, src: Optional[Dict[str, str]] = None):
        """src: {name: folder} of earlier models that candidates in this job start from."""
        os.makedirs(ROOT, mode=0o700, exist_ok=True)
        self.dir = tempfile.mkdtemp(prefix="job-", dir=ROOT)
        for name, folder in (src or {}).items():
            shutil.copytree(folder, os.path.join(self.dir, name))
        with open(os.path.join(self.dir, "job.json"), "w", encoding="utf-8") as f:
            json.dump(doc, f)

    def read(self, name: str):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return json.load(f)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        shutil.rmtree(self.dir, ignore_errors=True)


# ── patient information ─────────────────────────────────────────────────────────────────────────────────────────────

PERSONAL = {"name", "birth date", "SSN", "record or member number", "phone number", "street address"}


def controls() -> List[dict]:
    """What has to hold on a live server before text with patient identifiers is accepted at all, even redacted."""
    sep = tenancy.status()
    return [{"name": "Its own encryption key", "ok": bool(os.environ.get("PHI_ENC_KEY") or os.environ.get("KMS_KEY")), "detail": "PHI_ENC_KEY or KMS_KEY is set, not the sign-in secret"},
            {"name": "Companies kept apart by the database", "ok": sep["ok"] is True and sep["tables"] > 0,
             "detail": sep["why"] or (f"Proved on {sep['tables']} tables" if sep["tables"] else "This database can't enforce it; Postgres can")},
            {"name": "Signed off by a person", "ok": os.environ.get("MODEL_ENGINE_PHI_OK") == "1", "detail": "MODEL_ENGINE_PHI_OK=1, set after a privacy and security review"}]


def live() -> bool:
    return bool(os.environ.get("K_SERVICE") or os.environ.get("RAILWAY_ENVIRONMENT"))


def refuses(found) -> bool:
    """Text with these identifiers may not be processed here yet."""
    return bool(PERSONAL & set(found)) and live() and not all(c["ok"] for c in controls())


# ── adding data ─────────────────────────────────────────────────────────────────────────────────────────────────────

def add_rows(db, org: str, rows: List[dict], source_id: int = 0, origin: str = "upload", verified: bool = False) -> Dict:
    have = set(db.scalars(select(m.Example.digest).where(m.Example.org_key == org)))
    counts, removed, answers = Counter(), Counter(), defaultdict(Counter)
    clean = []
    for r in rows:
        r, found = data.redact(r)
        if refuses(found):
            counts["patient information, not stored"] += 1
            continue
        removed.update(found)
        r["d"] = data.digest(org, r)
        r["status"] = data.grade(r)
        if r["status"] == "ok":
            answers[r["d"]][r["y"] or r["ai"]] += 1
        clean.append(r)
    seen = set()
    for r in clean:
        if r["d"] in have or r["d"] in seen:
            counts["duplicate"] += 1
            continue
        a = answers.get(r["d"])
        if a and r["status"] == "ok":
            top = a.most_common(2)
            if len(top) > 1 and top[0][1] == top[1][1]:
                r["status"] = "conflicting answers"
            elif (r["y"] or r["ai"]) != top[0][0]:
                continue                                    # the majority answer's own row is the one kept
        seen.add(r["d"])
        counts[r["status"]] += 1
        db.add(m.Example(org_key=org, source_id=source_id, digest=r["d"], split=data.split_of(org, r["i"]), status=r["status"], origin=origin,
                         verified=verified or bool(r["y"]), ai_model=r["model"], ai_cost=r["cost"], ai_ms=r["ms"],
                         sealed=m.seal({"system": r["system"], "task": r["task"], "i": r["i"], "y": r["y"] or ("" if r["failed"] else r["ai"]),
                                        "ai": r["ai"]})))
    db.flush()
    return {"rows": len(rows), "kept": counts.pop("ok", 0), "set_aside": dict(counts), "redacted": dict(removed)}


def capture(db, org: str, c: m.Call, d: dict, may_train: bool) -> None:
    """Keep one request a program sent through the gateway, with the outside model's answer, for finding workloads. The answer is
    only used to train on when the company has said that provider's terms allow it; otherwise the row waits for a person's answer."""
    r = {"system": d["system"], "task": "", "i": d["i"], "ai": d["o"], "y": "", "failed": False}
    dig = data.digest(org, r)
    if db.scalar(select(m.Example.id).where(m.Example.org_key == org, m.Example.digest == dig)):
        return
    status = data.grade(r)
    db.add(m.Example(org_key=org, digest=dig, split=data.split_of(org, r["i"]), status="not cleared" if status == "ok" and not may_train else status, origin="capture",
                     workload_id=c.workload_id, ai_model=(c.ai_model or "")[:128], ai_cost=c.cost, ai_ms=c.ms,
                     sealed=m.seal({"system": r["system"], "task": "", "i": r["i"], "y": r["ai"] if may_train else "", "ai": r["ai"]})))


def judge(db, org: str, c: m.Call, answer: str, right: bool = False) -> str:
    """A person (or the company's program, passing on what a person did) says an answer was right, or gives the right one. Either way
    it becomes a checked example, except an outside model's own answer when that provider's terms aren't cleared for training: then only the
    verdict is kept. Returns 'right' or 'corrected'."""
    d, y = m.unseal(c.sealed), (answer or "").strip()
    if not d["i"]:
        raise ValueError("The text of that request wasn't kept, so it can't be corrected.")
    if right and d["o"]:
        if c.route in ("frontier", "fallback") and not (providers.connections(settings(db, org)).get(c.provider) or {}).get("may_train"):
            c.review = "right"                               # agreeing doesn't make the provider's words the company's: its terms still decide
            return c.review
        y = d["o"]
    if not y:
        raise ValueError("Write the right answer first.")
    c.review = "right" if y == d["o"] else "corrected"
    rec = data.redact({"system": d["system"], "task": "", "i": d["i"], "ai": d["o"], "y": y, "failed": False, "cost": c.cost if c.route != "specialized" else None,
                       "ms": c.ms if c.route != "specialized" else None, "model": c.ai_model or ""})[0]
    q = select(m.Example).where(m.Example.org_key == org, m.Example.digest == data.digest(org, rec))
    ex = db.scalar(q)
    if ex is None:
        add_rows(db, org, [rec], origin="correction", verified=True)
        ex = db.scalar(q)
        if ex is not None:
            ex.workload_id = c.workload_id
    else:
        ex.sealed, ex.verified, ex.status = m.seal({**m.unseal(ex.sealed), "y": rec["y"]}), True, "ok"
    return c.review


# ── discovery ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _kind(refs: List[str]) -> tuple:
    """(kind, what a valid answer looks like: labels or keys)"""
    objs = [scoring.obj(r) for r in refs]
    if sum(o is not None for o in objs) >= 0.9 * len(refs):
        return "extraction", list(Counter(tuple(o) for o in objs if o).most_common(1)[0][0])
    labels = Counter(refs)
    if len(labels) <= max(2, min(80, len(refs) // 4)) and sum(len(r) <= 60 for r in refs) >= 0.95 * len(refs):
        return "classification", [k for k, _ in labels.most_common()]
    return "generation", []


def discover(db, org: str) -> int:
    """Group every usable example into workloads. A group that mostly was one workload before stays that workload."""
    if ready():
        raise ValueError(ready())
    chat = list(db.scalars(select(m.Studio.workload_id).where(m.Studio.org_key == org, m.Studio.workload_id != 0)))      # a person already said what those are
    rows = db.scalars(select(m.Example).where(m.Example.org_key == org, m.Example.status.in_(("ok", "not cleared")), m.Example.workload_id.notin_(chat)).order_by(m.Example.id)).all()
    if not rows:
        return 0
    docs = {r.id: m.unseal(r.sealed) for r in rows}
    for d in docs.values():                                  # an answer not cleared for training still shows what kind of task this is
        d["y"] = d["y"] or d["ai"]
    with Job({"rows": [{"id": i, "i": d["i"], "o": d["y"], "system": d["system"], "task": d["task"]} for i, d in docs.items()]}) as j:
        ml("discover", j.dir, 300)
        groups = j.read("groups.json")
    byid, taken, n = {r.id: r for r in rows}, set(), 0
    for name, g in sorted(groups.items(), key=lambda x: -len(x[1]["ids"])):
        before = Counter(byid[i].workload_id for i in g["ids"] if byid[i].workload_id)
        wid = next((w for w, c in before.most_common(1) if w not in taken and c * 2 > sum(before.values())), 0)
        w = db.scalar(select(m.Workload).where(m.Workload.org_key == org, m.Workload.id == wid)) if wid else None
        first = docs[g["ids"][0]]
        kind, known = _kind([docs[i]["y"] for i in g["ids"]])
        old = m.unseal(w.sealed) if w else {}
        verb = {"classification": "Sort", "extraction": "Extract", "generation": "Write"}[kind]
        title = old.get("name") or first["task"] or re.split(r"[.\n]", first["system"])[0][:70] or f"{verb}: " + ", ".join(g["terms"][:3] or ["requests"])
        if w is None:
            w = m.Workload(org_key=org, kind=kind)
            db.add(w)
        w.kind, w.sealed = kind, m.seal({"name": title, "known": known, "system": first["system"]})
        db.flush()
        taken.add(w.id)
        for i in g["ids"]:
            byid[i].workload_id = w.id
        n += 1
    db.flush()
    for w in db.scalars(select(m.Workload).where(m.Workload.org_key == org, m.Workload.id.notin_(taken | set(chat)))):
        if not db.scalar(select(func.count(m.Model.id)).where(m.Model.org_key == org, m.Model.workload_id == w.id)):
            db.delete(w)
    connect(db, org, seen=max(r.id for r in rows))
    return n


def connect(db, org: str, seen: Optional[int] = None) -> None:
    """Train the router again, so requests that name no model find the right one. A workload made in the chat joins once it has a model in
    use, unless it learned from sample data: invented examples must not draw real requests."""
    out = [s.workload_id for s in db.scalars(select(m.Studio).where(m.Studio.org_key == org, m.Studio.workload_id != 0))
           if m.unseal(s.sealed).get("sample") or not db.scalar(select(m.Workload.active_model_id).where(m.Workload.org_key == org, m.Workload.id == s.workload_id))]
    rows = db.scalars(select(m.Example).where(m.Example.org_key == org, m.Example.status.in_(("ok", "not cleared")), m.Example.split == "train", m.Example.workload_id != 0,
                                              m.Example.workload_id.notin_(out)).order_by(m.Example.id)).all()
    if len(rows) < 10:
        return
    docs = [m.unseal(r.sealed) for r in rows]
    with Job({"rows": [{"t": d["system"] + "\n" + d["i"], "w": r.workload_id} for r, d in zip(rows, docs)]}) as j:
        ml("router", j.dir, 300)
        info, dest = j.read("router.json"), os.path.join(org_dir(org), "router-" + secrets.token_hex(4))
        os.makedirs(dest, mode=0o700)
        shutil.copy(os.path.join(j.dir, "router.joblib"), dest)
    old = settings(db, org).get("router") or {}
    store.save(db, org, dest)
    save_settings(db, org, router={**info, "dir": dest, "sha": folder_sha(dest)}, **({"seen": seen} if seen else {}))
    if old.get("dir"):
        store.drop(db, org, old["dir"])
        shutil.rmtree(old["dir"], ignore_errors=True)


# ── one run ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _version(rows: List[tuple]) -> str:
    return hashlib.sha256(json.dumps(sorted((r.digest, d["y"], r.split) for r, d in rows)).encode()).hexdigest()[:12]


def dataset(db, org: str, w: m.Workload) -> dict:
    rows = [(r, m.unseal(r.sealed)) for r in db.scalars(select(m.Example).where(
        m.Example.org_key == org, m.Example.workload_id == w.id, m.Example.status == "ok").order_by(m.Example.id))]
    by = {s: [x for x in rows if x[0].split == s] for s in ("train", "val", "test")}
    held = [d["i"] for s in ("val", "test") for _, d in by[s]]
    drop = set(data.leaks([d["i"] for _, d in by["train"]], held))
    out = {id(x) for n, x in enumerate(by["train"]) if n in drop}
    by["train"] = [x for x in by["train"] if id(x) not in out]
    # requests of this task that have no usable answer: a teacher model can answer them for its student. Never held-out ones.
    pool = [m.unseal(x)["i"] for x in db.scalars(select(m.Example.sealed).where(m.Example.org_key == org, m.Example.workload_id == w.id, m.Example.split == "train",
                                                                               m.Example.status.in_(("not cleared", "needs an answer"))).limit(2000))]
    skip = set(data.leaks(pool, held))
    aside = dict(db.execute(select(m.Example.status, func.count(m.Example.id)).where(m.Example.org_key == org, m.Example.workload_id == w.id, m.Example.status != "ok").group_by(m.Example.status)).all())
    return {"version": _version(rows), "dropped": len(drop), "pool": [t for n, t in enumerate(pool) if n not in skip], "aside": aside,
            "rows": [[r.id, r.split, id(x) not in out] for x in rows for r in (x[0],)], **by}


def vary(text: str, rnd: random.Random) -> str:
    """A synthetic variant of a training request: a few words dropped. The answer stays the same."""
    w = text.split()
    return " ".join(x for x in w if rnd.random() > 0.15) or text if len(w) > 4 else text.lower()


def gates(cfg: dict, kind: str, s: dict, cost: float, base: dict, clean: bool, redacted_ok: bool) -> List[dict]:
    g = [{"name": "Enough test rows", "ok": s["n"] >= cfg["min_test"], "detail": f"{s['n']} held-out rows, {cfg['min_test']} needed"}]
    if kind == "generation":
        g.append({"name": "Quality", "ok": False, "detail": "Word overlap can't show that free text is right, so free-text models aren't approved automatically"})
    else:
        need = max(cfg["target"], (base.get("accuracy") or 0) - cfg["tolerance"])
        g.append({"name": "Quality", "ok": s["accuracy"] >= need, "detail": f"{s['accuracy']:.1%} {'agreement with your current AI' if base.get('unchecked') else 'right'}, {need:.1%} needed"})
        g.append({"name": "Valid answers", "ok": s["valid"] >= cfg["min_valid"], "detail": f"{s['valid']:.1%} valid, {cfg['min_valid']:.0%} needed"})
    g.append({"name": "Speed", "ok": s["p95_ms"] is not None and s["p95_ms"] <= cfg["max_p95_ms"], "detail": f"95% of answers within {s['p95_ms']} ms, limit {cfg['max_p95_ms']} ms"})
    g.append({"name": "Cost", "ok": base.get("cost") is None or cost <= base["cost"],
              "detail": f"${cost:.6f} a request" + (f", now ${base['cost']:.6f}" if base.get("cost") is not None else "; your current cost isn't known, so there's nothing to compare")})
    g.append({"name": "Privacy", "ok": clean and redacted_ok, "detail": "No identifiers found in the training rows or the test answers" if clean and redacted_ok
              else "Identifiers were found in " + ("the training rows" if not redacted_ok else "the test answers")})
    return g


def _identifiers(text: str) -> bool:
    import deid
    s = deid.scrubber(text)
    s.scrub(text)
    return bool(s.found)


def _mean(xs) -> Optional[float]:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def rows_sha(test_in: List[str]) -> str:
    return hashlib.sha256(json.dumps(test_in).encode()).hexdigest()


def measure(cfg: dict, kind: str, system: str, known: List[str], test_in: List[str], test_ref: List[str], to: tuple, money: float, beat=lambda: None) -> dict:
    """One outside model on the held-out rows, for real: accuracy, tokens, time and cost of each call. Stops at the spending limit.
    A result only counts as complete when every row was answered: a partial one is reported, and never used in a decision."""
    from concurrent.futures import ThreadPoolExecutor
    sys_p = providers.instructions(kind, system, known)
    head = [{"role": "system", "content": sys_p}] if sys_p else []

    def one(text):
        for wait in (1, 4, 10, None):
            try:
                return providers.call(cfg, head + [{"role": "user", "content": text}], to=to)
            except providers.Failed as e:
                if wait is None or (e.code and e.code != 429 and e.code < 500):
                    raise
                time.sleep(wait)
    res, spent, why = [], 0.0, ""
    if providers.rate(cfg, *to) is None:
        why = "Its price isn't known, so the spending limit can't be kept. Add its price under Security and Permissions."
    with ThreadPoolExecutor(4) as pool:
        for at in range(0, len(test_in), 4):
            if why:
                break
            if spent >= money:
                why = f"The ${money:.2f} limit for benchmarks was reached."
                break
            try:
                res += list(pool.map(one, test_in[at:at + 4]))
            except Exception as e:                           # noqa: BLE001
                why = f"{type(e).__name__}: {str(e)[:120]}"
            spent = sum(r["cost"] or 0 for r in res)
            beat()
    n = len(res)
    s = scoring.score(kind, test_in[:n], [r["o"] for r in res], test_ref[:n], known, [r["ms"] for r in res]) if n else None
    return {"provider": to[0], "model": to[1], "n": n, "complete": n == len(test_in) and n > 0, "error": why, "tin": sum(r["tin"] or 0 for r in res), "tout": sum(r["tout"] or 0 for r in res),
            "total": spent, "cost": _mean(r["cost"] for r in res), "score": s, "instructions": sys_p, "outputs": [r["o"] for r in res]}


def benchmarks(db, org: str, w: m.Workload, run: m.Run, cfg: dict, report: dict, stage, known, test_in, test_ref, version: str, wrote: set) -> List[dict]:
    """Every outside model the admin chose, on the same held-out rows as our own. A model in `wrote` supplied some of the reference answers,
    so it is marked against itself: its score says nothing and is flagged, never used in a decision."""
    names = [providers.split(cfg, n) for n in cfg.get("bench") or []] or ([(cfg["provider"]["name"], cfg["provider"]["model"])] if not providers.why_not(cfg) else [])
    rows_in, rows_ref, out, left = test_in[:int(cfg["bench_rows"])], test_ref[:int(cfg["bench_rows"])], [], cfg["bench_usd"]

    def beat():
        run.beat_at = m.now()
        db.commit()
        db.refresh(run)
        if run.status == "cancelled":
            raise Stop("Cancelled.")
    for to in filter(None, names):
        bad = providers.why_not(cfg, to[0])
        if bad:
            out.append({"provider": to[0], "model": to[1], "n": 0, "complete": False, "error": bad, "score": None, "cost": None, "total": 0.0, "tin": 0, "tout": 0})
            continue
        stage(f"Testing {to[1]} on the same held-out rows")
        r = measure(cfg, w.kind, m.unseal(w.sealed)["system"], known, rows_in, rows_ref, to, left, beat)
        left -= r["total"]
        db.add(m.Benchmark(org_key=org, workload_id=w.id, run_id=run.id, provider=to[0], ai_model=to[1][:128], dataset=version, rows_sha=rows_sha(rows_in), n=r["n"], complete=r["complete"],
                           tokens_in=r["tin"], tokens_out=r["tout"], cost=r["total"], metrics=json.dumps(r["score"] or {}), error=r["error"][:200],
                           sealed=m.seal({"instructions": r.pop("instructions"), "outputs": r.pop("outputs")})))
        if r["score"]:
            r["score"] = {k: v for k, v in r["score"].items() if k != "per_class"}
        r["own_answers"] = to[1] in wrote
        out.append(r)
        report["frontier"] = out
        stage(report["log"][-1]["what"])
    report["frontier"] = out
    report["spend"]["api"] = round(sum(r["total"] for r in out) + report["spend"].get("teacher", 0), 6)
    return out


def score_live(db, org: str, x: m.Model, kind: str, known, test_in, test_ref) -> dict:
    """A stored model answering these rows now, through the same process that serves it."""
    from modelengine import gateway
    res = [gateway.INFER.ask("predict", store.ensure(db, org, x.folder), x.sha, t) for t in test_in]
    return {**scoring.score(kind, test_in, [r["o"] for r in res], test_ref, known, [r["ms"] for r in res]), "public_id": x.public_id}


def rewrites(cfg: dict, kind: str, rows: List[dict], weak: List[str], best: dict, seconds: float, report: dict) -> List[dict]:
    """Synthetic training rows: new wordings of the rows it is weakest on. Written by the outside model when that provider's terms allow
    training on what it writes, otherwise by a small open model here. A check then drops any that no longer mean the same."""
    src = [r for r in rows if scoring.norm(r["o"]) in weak] or rows
    rnd, n = random.Random(13), min(200, max(40, len(src)))
    pick = [rnd.choice(src) for _ in range(n)]
    p, who = cfg.get("provider") or {}, "a small open model"
    doc = {"rows": pick, "n": n, "seconds": int(min(90, seconds * .2)), **({"src": "judge"} if kind == "classification" else {})}
    cmd = "synth"
    if not providers.why_not(cfg) and providers.connections(cfg)[p["name"]].get("may_train"):
        from concurrent.futures import ThreadPoolExecutor

        def one(k):
            try:
                r = providers.call(cfg, [{"role": "system", "content": "Rewrite the message in different words. Keep the meaning, every name, number and code. Answer with the rewritten message only."},
                                         {"role": "user", "content": pick[k]["i"]}])
                return k, r["o"], r["cost"] or 0
            except (providers.Failed, providers.Refused, ValueError):
                return k, "", 0
        with ThreadPoolExecutor(4) as pool:
            got = list(pool.map(one, range(n)))
        report["spend"]["teacher"] = report["spend"].get("teacher", 0) + sum(g[2] for g in got)
        doc["texts"], cmd, who = [[k, t] for k, t, _ in got if t], "judge", p["model"]
    else:
        md = catalog.MODELS[catalog.MID]
        if catalog.why_not(md):
            return []
        doc.update(base=md["repo"], revision=md["rev"])
    with Job(doc, {"judge": best["dest"]} if kind == "classification" else None) as j:
        ml(cmd, j.dir, doc["seconds"] + 90)
        r = j.read("synth.json")
    report["synthetic"] = {"written": r["written"], "kept": len(r["rows"]), "by": who}
    return r["rows"]


def pipeline(db, org: str, run: m.Run) -> None:
    from modelengine import cloud
    cfg = {**settings(db, org), **json.loads(run.config)}
    w = db.scalar(select(m.Workload).where(m.Workload.org_key == org, m.Workload.id == run.workload_id))
    if w is None:
        raise Stop("That workload no longer exists.")
    wd, kind, report = m.unseal(w.sealed), w.kind, {"rounds": [], "spend": {"compute": 0.0, "api": 0.0}, "why": cfg.get("why")}
    t0 = time.time()
    # the time limit, or the compute budget at the configured hourly rate, whichever ends first
    end = t0 + min(cfg["minutes"] * 60, cfg["budget_usd"] / max(1e-9, cfg["compute_per_hour"]) * 3600)
    rented = {"seconds": 0.0, "cost": 0.0}

    goal = max(cfg["target"], cfg.get("goal") or 0)          # how far to keep improving; what a model must reach to be deployed is still the target
    report["log"] = []

    def stage(text: str, more: str = "") -> None:
        if not report["log"] or report["log"][-1]["what"] != text:
            report["log"].append({"at": round(time.time() - t0, 1), "what": text})
        run.stage, run.beat_at = (text + more)[:160], m.now()
        report["spend"]["compute"] = round((time.time() - t0 - rented["seconds"]) / 3600 * cfg["compute_per_hour"] + rented["cost"], 6)
        run.config = json.dumps({**json.loads(run.config), "spent": round(report["spend"]["compute"] + report["spend"]["api"], 6)})
        run.sealed = m.seal(report)
        db.commit()

    def keep_trace(c: dict, t: dict) -> None:
        """What training looked like step by step. Its rows become example ids, so an example deleted later is gone from here too."""
        ids = lambda s, ns: [ds[s][k][0].id if isinstance(k, int) and 0 <= k < len(ds[s]) else 0 for k in ns]      # noqa: E731
        report.setdefault("trace", {})[c["key"]] = {**t, "what": label(c), "val": (ids("val", [t["val"]]) if t.get("val") is not None else [0])[0],
                                                    "frames": [{**f, "read": ids("train", f["read"])} for f in t["frames"]]}
        if t["steps"]:
            report.setdefault("losses", {})[c["key"]] = {"what": label(c), "points": t["steps"][::max(1, len(t["steps"]) // 200)]}

    last = {"beat": 0.0}

    def tick(folder: str) -> None:
        if time.time() - last["beat"] < 1:
            return
        last["beat"] = time.time()
        db.refresh(run)
        if run.status == "cancelled":
            raise Stop("Cancelled.")
        try:
            with open(os.path.join(folder, "progress.json"), encoding="utf-8") as f:
                p = json.load(f)
            c = next(x for x in plan if x["key"] == p["key"])
            report["live"] = {"round": n + 1, "what": label(c), **{k: p[k] for k in ("stage", "step", "steps", "loss", "score") if k in p}}
            if "trace" in p:
                keep_trace(c, p["trace"])
            elif "loss" in p:                                # a rented GPU sends only the latest number while it trains
                line = report.setdefault("losses", {}).setdefault(p["key"], {"what": label(c), "points": []})["points"]
                if not line or line[-1][0] != p["step"]:
                    line.append([p["step"], p["loss"]])
            how = f", step {p['step']} of {p['steps']}, loss {p['loss']}" if "loss" in p else f", trial {p['step']} of {p['steps']}, best score {p['score']}" if "score" in p else ""
            stage(f"Round {n + 1}: {'evaluating' if p.get('stage') == 'evaluating' else 'training'} {label(c)}", how)
        except (OSError, ValueError, StopIteration, KeyError):
            stage(report["log"][-1]["what"])

    stage("Preparing the dataset")
    ds = dataset(db, org, w)
    rows = {s: [{"i": d["i"], "o": d["y"]} for _, d in ds[s]] for s in ("train", "val", "test")}
    checked = sum(r.verified for s in rows for r, _ in ds[s])
    report["dataset"] = {"version": ds["version"], **{s: len(rows[s]) for s in rows}, "near_duplicates_dropped": ds["dropped"], "checked": checked, "set_aside": ds["aside"], "unanswered": len(ds["pool"]),
                         "answers": "people" if all(r.verified for r, _ in ds["test"]) else "current AI" if not any(r.verified for r, _ in ds["test"]) else "mixed"}
    snap = db.scalar(select(m.Dataset).where(m.Dataset.org_key == org, m.Dataset.workload_id == w.id, m.Dataset.version == ds["version"]))
    if snap is None:
        snap = m.Dataset(org_key=org, workload_id=w.id, run_id=run.id, version=ds["version"], counts=json.dumps(report["dataset"]),
                         sealed=m.seal({"rows": ds["rows"], "answers": Counter(r["o"] for r in rows["train"]) if kind == "classification" else {}}))
        db.add(snap)
    total = sum(map(len, rows.values()))
    if total < MIN_EXAMPLES or len(rows["val"]) < 5 or len(rows["test"]) < 5:
        raise Stop(f"Not enough data yet: {total} usable examples, at least {MIN_EXAMPLES} needed."
                   + (f" {ds['aside']['not cleared']} captured requests are waiting for a person's answer, because that provider's answers may not be used for training." if ds["aside"].get("not cleared") else ""))
    if kind == "classification":
        known = sorted({r["o"] for r in rows["train"]})
        if len(known) < 2 and cfg.get("mode") != "benchmark":
            raise Stop("Every training example has the same answer, so there is nothing to learn.")
    else:
        known = wd["known"]
    test_in, test_ref = [r["i"] for r in rows["test"]], [r["o"] for r in rows["test"]]

    wrote = {(r.ai_model or "").split("/")[-1] for r, _ in ds["test"] if not r.verified} - {""}
    # the current AI, on the same test rows: its accuracy only counts where a person supplied the right answer
    ver = [(d["i"], d["ai"], d["y"], r) for r, d in ds["test"] if r.verified and d["ai"]]
    base = {"cost": _mean(r.ai_cost for r, _ in ds["test"]), "ms": _mean(r.ai_ms for r, _ in ds["test"]), "n": len(ver)}
    if ver:
        s = scoring.score(kind, [v[0] for v in ver], [v[1] for v in ver], [v[2] for v in ver], known, [v[3].ai_ms for v in ver if v[3].ai_ms is not None])
        base.update(accuracy=s["accuracy"], score={k: v for k, v in s.items() if k != "per_class"})
    report["current"] = base
    inuse = db.scalar(select(m.Model).where(m.Model.org_key == org, m.Model.id == w.active_model_id)) if w.active_model_id else None

    if cfg.get("mode") == "benchmark":                       # measure outside models against one we already have, without training anything
        x = db.scalar(select(m.Model).where(m.Model.org_key == org, m.Model.id == cfg.get("model_id")))
        if x is None:
            raise Stop("That model no longer exists.")
        stage("Testing your model on the held-out rows")
        s = score_live(db, org, x, kind, known, test_in[:int(cfg["bench_rows"])], test_ref[:int(cfg["bench_rows"])])
        s.pop("per_class", None)
        report["ours"] = {**s, "cost": json.loads(x.metrics)["cost"]}
        got = benchmarks(db, org, w, run, cfg, report, stage, known, test_in, test_ref, ds["version"], wrote)
        ok = [r for r in got if r["complete"]]
        if not ok:
            raise Stop("No outside model could be measured. " + "; ".join(f"{r['model']}: {r['error']}" for r in got)[:300] if got else "No outside model is chosen for benchmarks (Security and Permissions).")
        run.outcome = f"{x.public_id}: {s['accuracy']:.1%}. " + ", ".join(f"{r['model']}: {r['score']['accuracy']:.1%}" + (" (marked against its own earlier answers)" if r["own_answers"] else "") for r in ok) + f". The same {ok[0]['n']} held-out rows."
        report["seconds"] = round(time.time() - t0, 1)
        return stage("Finished")

    redacted_ok = not any(_identifiers(r["i"] + "\n" + r["o"]) for r in rows["train"])
    longest = max(len(r["o"]) for r in rows["train"])
    job = {"type": kind, "system": wd["system"], "max_new": min(1024, max(24, int(longest / 2) + 16)), "val": rows["val"], "test_inputs": test_in, "pool": ds["pool"][:1000]}
    sets, done, best, rnd, tried, flat, nxt = {}, [], None, random.Random(13), set(), 0, None
    gb = (cloud.gpu(cfg) or (None,))[0]
    lm = lambda c: c["kind"] in catalog.LMS or c.get("student") == "lm" or c["kind"] == "quant"      # noqa: E731

    def attempt(plan: List[dict], n: int) -> List[dict]:
        """Train and predict with these candidates; language models on the rented GPU, if there is one."""
        got, dirs = [], {g["pid"]: g["dest"] for g in done}
        for away in (False, True):
            part = [c for c in plan if bool(gb and lm(c)) == away]
            if not part:
                continue
            for c in part:
                if c.get("teacher"):
                    c["src"] = c["teacher"]
            with Job({**job, "train": rows["train"], "sets": sets, "candidates": part}, {c["src"]: dirs[c["src"]] for c in part if c.get("src")}) as j:
                try:
                    if away:
                        r = cloud.train(cfg, j.dir, min(end - time.time(), (cfg["budget_usd"] - report["spend"]["compute"]) / cloud.gpu(cfg)[1] * 3600) + 30, tick)
                        rented["seconds"] += r["seconds"]
                        rented["cost"] += r["cost"]
                        report["gpu"] = {"name": r["gpu"], "seconds": round(rented["seconds"], 1), "cost": round(rented["cost"], 4)}
                    else:
                        ml("train", j.dir, end - time.time() + 30, tick)
                except TimeoutError:
                    report["stopped"] = "The time or compute budget ran out."
                except RuntimeError as e:
                    if not away:
                        raise
                    got += [{**c, "ok": False, "error": str(e)[:300]} for c in part]
                    continue
                for c in part:
                    try:
                        r = j.read(c["key"] + ".json")
                    except OSError:
                        continue
                    if not r["ok"]:
                        got.append({**c, "ok": False, "error": r["error"]})
                        continue
                    if r.get("trace"):
                        keep_trace(c, r.pop("trace"))
                    pid = f"{re.sub(r'[^a-z0-9]+', '-', wd['name'].lower()).strip('-')[:24] or 'model'}-{secrets.token_hex(4)}"
                    dest = os.path.join(org_dir(org), pid)
                    shutil.move(os.path.join(j.dir, c["key"]), dest)
                    shutil.rmtree(os.path.join(dest, "tmp"), ignore_errors=True)
                    r["score"] = scoring.score(kind, [x["i"] for x in rows["val"]], [p["o"] for p in r["val"]], [x["o"] for x in rows["val"]], known, [p["ms"] for p in r["val"]])
                    got.append({**c, **r, "pid": pid, "dest": dest})
        return got

    def lead() -> dict:
        # within one point of the best, the fastest (cheapest) wins. Validation rows only: the test rows play no part in choosing.
        top = max(g["score"]["accuracy"] for g in done)
        return min((g for g in done if g["score"]["accuracy"] >= top - 0.01), key=lambda g: g["score"]["p50_ms"])

    def note(got: List[dict], n: int) -> dict:
        rd = {"n": n + 1, "tried": [{"what": label(g), "for": g.get("for"), "data": g.get("data"), "val_accuracy": g["score"]["accuracy"], "seconds": g["train_seconds"], "params": g.get("params")} if g["ok"]
                                    else {"what": label(g), "for": g.get("for"), "error": g["error"]} for g in got]}
        report["rounds"].append(rd)
        return rd

    for n in range(int(cfg["max_rounds"])):
        left = end - time.time()
        plan = nxt if nxt is not None else [{**c, "seconds": min(c.get("seconds", 1e9), max(30, int(left * .6)))} for c in cfg["start"]] if n == 0 and cfg.get("start") else catalog.plan(kind, n, left)
        if cfg.get("smaller_than"):
            plan = [c for c in plan if catalog.footprint(c) < cfg["smaller_than"]]
        if not plan or left < 20:
            report["stopped"] = "The time or compute budget ran out." if plan else "Every suitable model was tried."
            break
        tried |= {catalog.signature(c) for c in plan}
        stage(f"Round {n + 1}: training {len(plan)} candidate{'' if len(plan) == 1 else 's'}")
        got = attempt(plan, n)
        done += [g for g in got if g["ok"]]
        before = best["score"]["accuracy"] if best else 0.0
        best = lead() if done else None
        rd = note(got, n)
        if best is None:
            if n >= 2 or report.get("stopped"):
                raise Stop("Every candidate failed to train: " + "; ".join(g["error"] for g in got if not g["ok"])[:250])
            nxt = None
            continue
        if best["score"]["accuracy"] >= goal and best["kind"] != "base":
            report["stopped"] = "The target was met on the validation rows."
            break
        if report.get("stopped"):
            break
        flat = flat + 1 if n and best["score"]["accuracy"] - before < 0.005 else 0
        if flat >= cfg["patience"]:
            report["stopped"] = f"{flat} rounds in a row no longer improved the result."
            break
        # why it falls short, from the training and validation rows, and what to do about it
        stage(f"Round {n + 1}: working out what went wrong")
        found = None
        if kind == "classification" and end - time.time() > 40:
            enc = catalog.MODELS[best["base"]] if best["kind"] == "embed" else None
            with Job({"train": rows["train"], "val": rows["val"], **({"base": enc["repo"], "revision": enc["rev"]} if enc else {})}) as j:
                ml("analyze", j.dir, min(120, end - time.time()))
                found = j.read("analysis.json")
            report["curve"] = found["curve"]
        why = improve.causes(kind, best, done, rows["train"], found, goal)
        rd["errors"], rd["causes"] = improve.errors(kind, best, rows["val"]), why
        rd["findings"] = [f"{c['name']}: {c['why']}" for c in why]
        if found and found["suspect"]:
            bad = {x["n"] for x in found["suspect"]}
            sets["clean"] = [r for k, r in enumerate(rows["train"]) if k not in bad]
            report["suspect"] = [{"id": ds["train"][x["n"]][0].id, "says": x["says"], "looks_like": x["looks_like"], "p": x["p"]} for x in found["suspect"][:50]]
        if why[0]["cause"] == "data" and "synthetic" not in sets and end - time.time() > 60:
            stage(f"Round {n + 1}: writing synthetic training rows")
            weak = [lab for lab, v in best["score"].get("per_class", {}).items() if v["recall"] < goal]
            try:
                extra = rewrites(cfg, kind, rows["train"], weak, best, end - time.time(), report)
            except (RuntimeError, TimeoutError):
                extra = []
            if kind == "classification":
                extra += [{"i": vary(r["i"], rnd), "o": r["o"]} for r in rows["train"] if scoring.norm(r["o"]) in weak][:len(rows["train"])]
            gone = set(data.leaks([r["i"] for r in extra], [r["i"] for s in ("val", "test") for r in rows[s]]))      # a rewrite may not repeat a held-out row
            extra = [r for k, r in enumerate(extra) if k not in gone]
            if extra:
                sets["synthetic"] = rows["train"] + extra    # synthetic rows only ever join training
                report["dataset"]["synthetic"] = len(extra)
        nxt = improve.plan(kind, why, best, tried, [*sets, *(["pool"] if len(ds["pool"]) >= 20 and best["kind"] != "base" else [])], end - time.time(), gb, n + 1)
        rd["next"] = "Next: " + "; ".join(f"{label(c)}{', ' + DATA[c['data']] if c.get('data') else ''} (for {improve.NAMES[c['for']].lower()})" for c in nxt) if nxt else "Nothing suitable is left to try"
    report.setdefault("stopped", "The most rounds allowed were used.")
    if best is None:
        raise Stop("No candidate finished within the budget. Allow more minutes.")
    if best["kind"] in ("lora", "sft") and end - time.time() > 60 and cfg.get("try_4bit", True):
        stage("Trying a 4-bit copy of the best model")
        n, plan = len(report["rounds"]), [{"kind": "quant", "base": best["base"], "revision": best["revision"], "license": best["license"], "key": "q1", "teacher": best["pid"], "seconds": 60}]
        got = attempt(plan, n)
        done += [g for g in got if g["ok"]]
        note(got, n)
        best = lead()

    # ── the held-out test, once ─────────────────────────────────────────────────────────────────────────────────────
    stage("Testing on the held-out rows")
    front = benchmarks(db, org, w, run, cfg, report, stage, known, test_in, test_ref, ds["version"], wrote)
    refs = [r for r in front if r["complete"]]
    beat = {**base, "unchecked": report["dataset"]["answers"] != "people"}
    if refs:                                                 # compare with the best of the references, at the lowest known cost
        beat["accuracy"] = max([base.get("accuracy") or 0] + [r["score"]["accuracy"] for r in refs if not r["own_answers"]]) or None
        beat["cost"] = min((c for c in [base["cost"]] + [r["cost"] for r in refs] if c is not None), default=None)
    champ = None
    if inuse is not None:
        stage("Testing the model in use on the same rows")
        try:
            champ = score_live(db, org, inuse, kind, known, test_in, test_ref)
            champ.pop("per_class", None)
            report["in_use"] = champ
        except (RuntimeError, OSError):
            report["in_use"] = {"public_id": inuse.public_id, "error": "It couldn't be loaded"}
    ver_no = (db.scalar(select(func.max(m.Model.version)).where(m.Model.org_key == org, m.Model.workload_id == w.id)) or 0)
    chosen = None
    for g in done:
        s = scoring.score(kind, test_in, [p["o"] for p in g["test"]], test_ref, known, [p["ms"] for p in g["test"]])
        away = bool(gb and lm(g))
        cost = _mean(p["ms"] for p in g["test"]) / 3.6e6 * cfg["compute_per_hour"]
        th = scoring.threshold(kind, g["val"], [r["o"] for r in rows["val"]], cfg["target"])
        sure = [(p, r) for p, r in zip(g["test"], test_ref) if p["conf"] >= th["threshold"]]
        s.update(cost=cost, coverage=round(len(sure) / len(test_ref), 4), covered_accuracy=round(_mean(scoring.right(kind, p["o"], r) for p, r in sure), 4) if sure else None,
                 train_seconds=g["train_seconds"], memory_mb=g.get("memory_mb"), size_mb=round(sum(os.path.getsize(os.path.join(b, f)) for b, _, fs in os.walk(g["dest"]) for f in fs) / 1e6, 1))
        clean = not any(_identifiers(p["o"]) for p in g["test"])
        gs = gates(cfg, kind, s, cost, beat, clean, redacted_ok)
        if champ:
            give = cfg["tolerance"] if cfg.get("smaller_than") else 0      # someone who asks for a smaller model accepts a little less
            gs.append({"name": "Better than the model in use", "ok": s["accuracy"] >= champ["accuracy"] - give, "detail": f"{s['accuracy']:.1%}, the model in use gets {champ['accuracy']:.1%} on the same rows"
                       + (f"; a smaller one may trail by {give:.0%}" if give else "")})
        if away and g is best:                               # its speed was measured on the rented GPU, but it will run here
            gs.append(_fits_here(db, org, g, kind, known, test_in, test_ref, cfg, s))
        if g["kind"] == "base":
            gs.append({"name": "Trained on your data", "ok": False, "detail": "An untrained open model, here for comparison only"})
        if g is not best:                                    # deploying whichever did best on the test rows would make them a second validation set
            gs.append({"name": "Chosen on the validation rows", "ok": False, "detail": "Another candidate was chosen before the test"})
        ver_no += 1
        per = s.pop("per_class", None)
        mod = m.Model(org_key=org, public_id=g["pid"], workload_id=w.id, run_id=run.id, version=ver_no, kind=g["kind"], base=g["base"] or "", license=g["license"],
                      status="qualified" if all(x["ok"] for x in gs) else "rejected", chosen=g is best, folder=g["dest"], sha=folder_sha(g["dest"]),
                      threshold=th["threshold"], metrics=json.dumps(s), gates=json.dumps(gs),
                      params=m.seal({"known": known, "params": g.get("params"), "loss": g.get("loss"), "trials": g.get("trials"), "per_class": per, "dataset": ds["version"], "data": g.get("data"),
                                     "misses": [[ds["val"][k][0].id, p["o"], round(p["conf"], 3)] for k, (p, r) in enumerate(zip(g["val"], rows["val"])) if scoring.right(kind, p["o"], r["o"]) < 1][:100]}))
        db.add(mod)
        chosen = mod if g is best else chosen
    db.flush()
    report["stored"] = store.save(db, org, chosen.folder)
    if chosen.status == "qualified":
        run.outcome = f"{chosen.public_id} passed every check and is ready for an admin to deploy."
    else:
        failed = [f"{x['name']}: {x['detail']}" for x in json.loads(chosen.gates) if not x["ok"]]
        run.outcome = ("Keep your current AI. The best model didn't qualify. " + "; ".join(failed))[:400]
        last_why = next((r["findings"] for r in reversed(report["rounds"]) if r.get("findings")), None)
        report["recommend"] = last_why or ["Add more examples with checked answers, then build again."]
    report["seconds"] = round(time.time() - t0, 1)
    report.pop("live", None)
    stage("Finished")


DATA = {"clean": "without the suspicious rows", "synthetic": "with synthetic rows added"}


def _fits_here(db, org, g, kind, known, test_in, test_ref, cfg, s) -> dict:
    """A model trained on a rented GPU has to load and answer on this server, fast enough, before it can qualify."""
    from modelengine import gateway
    try:
        sha = folder_sha(g["dest"])
        ms = [gateway.INFER.ask("predict", g["dest"], sha, t, wait=300)["ms"] for t in test_in[:20]][1:]
    except (RuntimeError, OSError):
        return {"name": "Runs on this server", "ok": False, "detail": "It couldn't be loaded here: this server may have too little memory for it"}
    s["p50_ms"], s["p95_ms"] = scoring.pct(ms, .5), scoring.pct(ms, .95)
    s["cost"] = _mean(ms) / 3.6e6 * cfg["compute_per_hour"]
    return {"name": "Runs on this server", "ok": s["p95_ms"] <= cfg["max_p95_ms"], "detail": f"95% of answers within {s['p95_ms']} ms here, limit {cfg['max_p95_ms']} ms"}


def deploy(db, org: str, x: m.Model, by: str) -> None:
    """Put a model into use. Only one that passed every check, whose files are the ones that were tested, and that answers."""
    from modelengine import gateway
    if x.status != "qualified":
        raise ValueError("This model didn't pass every check, so it can't be deployed.")
    try:
        folder = store.ensure(db, org, x.folder)
        if folder_sha(folder) != x.sha:
            raise ValueError("The model's files have changed since it was tested.")
        gateway.INFER.ask("predict", folder, x.sha, "warm up")            # it has to load and answer before it goes live
    except (OSError, RuntimeError):
        raise ValueError("The model's files couldn't be loaded, so nothing was changed.")
    w = db.scalar(select(m.Workload).where(m.Workload.org_key == org, m.Workload.id == x.workload_id))
    switch(db, org, w, x.id, "deploy", by)


def switch(db, org: str, w: m.Workload, mid: int, action: str, by: str) -> None:
    w.active_model_id = mid
    db.add(m.Deployment(org_key=org, workload_id=w.id, model_id=mid, action=action, by=by))
    al.audit(db, org, by, "me_" + action, detail=f"workload {w.id}, model {mid}")
    db.commit()


def after(db, org: str, run: m.Run) -> None:
    """The admin chose automatic approval: a model that passed every check, including beating the one in use, goes live."""
    x = db.scalar(select(m.Model).where(m.Model.org_key == org, m.Model.run_id == run.id, m.Model.chosen.is_(True)))
    if x is None or x.status != "qualified" or settings(db, org)["approval"] != "auto":
        return
    try:
        deploy(db, org, x, "model-engine")
        run.outcome = f"{x.public_id} passed every check and was put into use automatically." + (
            "" if m.unseal(run.sealed)["dataset"]["answers"] == "people" else " Its score is agreement with your current AI: people haven't checked all the test answers.")
    except ValueError as e:
        run.outcome = f"{x.public_id} passed every check but wasn't put into use: {e}"[:400]


def forget(org: str) -> None:
    """A clinic was deleted: its model files go too (its rows go with every other table's)."""
    shutil.rmtree(org_dir(org), ignore_errors=True)


def sweep(db, org: str) -> None:
    """Remove trained files that no model row points to: what a failed or cancelled run left behind."""
    keep = {os.path.basename(f) for f in db.scalars(select(m.Model.folder).where(m.Model.org_key == org))}
    keep.add(os.path.basename((settings(db, org).get("router") or {}).get("dir") or ""))
    for n in os.listdir(org_dir(org)):
        if n not in keep and not n.startswith("router-"):       # a router may be mid-write by a discovery
            shutil.rmtree(os.path.join(org_dir(org), n), ignore_errors=True)


def label(c: dict) -> str:
    b = (c.get("base") or "").split("/")[-1]
    return {"linear": "word-pattern classifier", "embed": f"embedding classifier ({b})", "lora": f"fine-tuned {b} (LoRA)", "qlora": f"fine-tuned {b} (QLoRA, 4-bit)",
            "sft": f"fully fine-tuned {b}", "distill": f"{b or 'word-pattern classifier'} taught by the best model", "quant": f"4-bit copy ({b})", "base": f"untrained {b}"}[c["kind"]]


# ── the queue ───────────────────────────────────────────────────────────────────────────────────────────────────────

_wake, _busy, _started = threading.Event(), threading.Lock(), False


def run_one() -> bool:
    """Claim and execute the oldest waiting run. One at a time: training uses the whole machine."""
    if not _busy.acquire(blocking=False):
        return False
    try:
        stale = m.now() - m.dt.timedelta(minutes=5)
        with tenancy.system_session() as db:                 # across clinics only to see whose run is next
            r = db.scalar(select(m.Run).where(or_(m.Run.status == "queued", (m.Run.status == "running") & (m.Run.beat_at < stale))).order_by(m.Run.id).limit(1))
            if r is None:
                return False
            rid, org, tries = r.id, r.org_key, r.attempts
            if db.execute(update(m.Run).where(m.Run.id == rid, m.Run.attempts == tries, m.Run.status.in_(("queued", "running")))
                          .values(status="running", worker=WORKER, attempts=tries + 1, beat_at=m.now(), started_at=m.now())).rowcount != 1:
                db.rollback()
                return False
            db.commit()
        with SessionLocal() as db:
            al.scope(db, org)
            run = db.scalar(select(m.Run).where(m.Run.org_key == org, m.Run.id == rid))
            try:
                if tries >= 2:
                    raise Stop("The server restarted twice during this run. Start it again.")
                if ready():
                    raise Stop(ready())
                pipeline(db, org, run)
                db.commit()
                db.refresh(run)
                run.status = run.status if run.status == "cancelled" else "done"
                if run.status == "done" and not json.loads(run.config).get("studio"):
                    after(db, org, run)
            except Stop as e:
                db.rollback()
                db.refresh(run)
                run.status, run.error = "cancelled" if run.status == "cancelled" else "failed", str(e)[:400]
            except Exception as e:                           # noqa: BLE001
                db.rollback()
                db.refresh(run)
                print(f"[MODEL ENGINE] run {rid}: {type(e).__name__}", flush=True)       # no details: they could include clinic text
                run.status, run.error = "failed", f"Something went wrong ({type(e).__name__})."
            run.finished_at = m.now()
            if run.status != "done":
                sweep(db, org)
            al.audit(db, org, "model-engine", "me_run_" + run.status, detail=f"run {rid}")
            db.commit()
            if json.loads(run.config).get("studio"):         # built from the chat: say there how it went, and deploy if the person asked for that
                from modelengine import studio
                try:
                    studio.finished(db, org, run)
                except Exception as e:                       # noqa: BLE001
                    db.rollback()
                    print(f"[MODEL ENGINE] studio {rid}: {type(e).__name__}", flush=True)
        return True
    finally:
        _busy.release()


def wake() -> None:
    _wake.set()


def start() -> None:
    """The background worker: a daemon thread, so it never holds up a restart."""
    global _started
    if _started or os.environ.get("MODEL_ENGINE_DISABLED") or os.environ.get("JOBS_DISABLED"):
        return
    _started = True
    from modelengine import watch

    def run_all():
        while run_one():
            pass

    def loop():
        while True:
            for step in (watch.look, run_all):
                try:
                    step()
                except Exception as e:                       # noqa: BLE001
                    print(f"[MODEL ENGINE] {type(e).__name__}", flush=True)
            _wake.wait(30)
            _wake.clear()
    threading.Thread(target=loop, daemon=True, name="model-engine").start()
