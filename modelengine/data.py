"""Bringing data in: read the file, find the request and the answer, redact, check quality, deduplicate, assign a split."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

import deid

MAX_ROWS, MAX_CHARS = 20000, 6000
ALIASES = {
    "i": ("input", "prompt", "request", "question", "text", "query", "user", "note", "message"),
    "ai": ("output", "response", "completion", "answer", "ai_output", "model_output", "assistant", "prediction"),
    "y": ("correct", "correct_output", "expected", "expected_output", "label", "corrected", "correction", "reference", "gold", "ground_truth"),
    "system": ("system", "system_prompt", "instructions"),
    "task": ("task", "workload", "task_name", "use_case"),
    "ok": ("success", "successful", "accepted", "ok"),
    "cost": ("cost", "cost_usd", "price_usd"),
    "ms": ("latency_ms", "duration_ms", "latency"),
    "model": ("model", "model_name", "ai_model"),
}
REFUSAL = re.compile(r"(?i)^\s*(i'?m sorry,? (but )?i (can'?t|cannot)|i (can'?t|cannot) (help|assist)|as an ai\b|i am unable to)")


def _text(v) -> str:
    if v is None:
        return ""
    return v.strip() if isinstance(v, str) else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)


def _num(v) -> Optional[float]:
    try:
        f = float(str(v).replace("$", "").replace(",", ""))
        return f if 0 <= f < 1e9 else None
    except ValueError:
        return None


def _content(c) -> str:
    return "\n".join(_text(p.get("text")) for p in c if isinstance(p, dict)) if isinstance(c, list) else _text(c)


def from_messages(msgs: list) -> Tuple[str, str, str]:
    """(system, input, trailing assistant answer) of an OpenAI-style message list."""
    msgs = [m for m in msgs if isinstance(m, dict)]
    system = "\n".join(_content(m.get("content")) for m in msgs if m.get("role") in ("system", "developer"))
    turns = [m for m in msgs if m.get("role") in ("user", "assistant")]
    out = _content(turns.pop().get("content")) if turns and turns[-1].get("role") == "assistant" else ""
    text = _content(turns[0].get("content")) if len(turns) == 1 else "\n".join(f"{m['role']}: {_content(m.get('content'))}" for m in turns)
    return system, text, out


def _record(d: dict) -> dict:
    low = {re.sub(r"[\s\-]+", "_", str(k).strip().lower()): v for k, v in d.items()}
    r = {f: next((low[a] for a in names if low.get(a) not in (None, "")), None) for f, names in ALIASES.items()}
    req = low["request"] if isinstance(low.get("request"), dict) else low
    if isinstance(req.get("messages"), list):
        s, i, o = from_messages(req["messages"])
        r["system"], r["i"], r["ai"] = s or r["system"], i, o or r["ai"]
        r["model"] = r["model"] or req.get("model")
    for k in ("response", "completion"):                   # a saved API response
        if isinstance(low.get(k), dict) and low[k].get("choices"):
            r["ai"] = _content((low[k]["choices"][0].get("message") or {}).get("content"))
    ok = _text(r["ok"]).lower()
    return {"system": _text(r["system"]), "task": _text(r["task"])[:80], "i": _text(r["i"]), "ai": _text(r["ai"]), "y": _text(r["y"]),
            "failed": ok in ("false", "0", "no", "n", "fail", "failed"), "cost": _num(r["cost"]), "ms": _num(r["ms"]), "model": _text(r["model"])[:128]}


def table(name: str, blob: bytes) -> List[dict]:
    """The file's rows as they are, {column: value}. Raises ValueError with a sentence a person can act on."""
    n = name.lower()
    if n.endswith(".pdf"):
        from pypdf import PdfReader
        try:
            pages = [(p.extract_text() or "").strip() for p in PdfReader(io.BytesIO(blob)).pages]
        except Exception:
            raise ValueError("Couldn't read that PDF.")
        rows = [{"input": p[:MAX_CHARS]} for p in pages if p]
        if not rows:
            raise ValueError("That PDF has no readable text (it may be a scan).")
    elif n.endswith(".txt"):
        rows = [{"input": p.strip()[:MAX_CHARS]} for p in re.split(r"\n\s*\n", blob.decode("utf-8", "replace")) if p.strip()]
    elif n.endswith((".json", ".jsonl", ".ndjson")):
        s = blob.decode("utf-8-sig", "replace")
        try:
            d = json.loads(s)
            one = isinstance(d, dict) and any(k in d for k in ("messages", "request", *ALIASES["i"]))
            rows = d if isinstance(d, list) else [d] if one else next((v for v in d.values() if isinstance(v, list) and v and isinstance(v[0], dict)), [d])
        except json.JSONDecodeError:
            try:
                rows = [json.loads(x) for x in s.splitlines() if x.strip()]
            except json.JSONDecodeError as e:
                raise ValueError(f"That isn't valid JSON or JSON Lines ({e.msg}, line {e.lineno}).")
        rows = [r for r in rows if isinstance(r, dict)]
    elif n.endswith((".csv", ".tsv", ".xlsx")):
        import tables
        head, body = tables.read(name, blob)
        rows = [dict(zip(head, r)) for r in body]
    else:
        raise ValueError("Use a CSV, Excel, JSON, JSON Lines, PDF or text file.")
    if len(rows) > MAX_ROWS:
        raise ValueError(f"That file has {len(rows):,} rows. The most in one upload is {MAX_ROWS:,}.")
    return rows


def parse(name: str, blob: bytes) -> List[dict]:
    """Rows of {system, task, i, ai, y, failed, cost, ms, model}. Raises ValueError with a sentence a person can act on."""
    out = [_record(r) for r in table(name, blob)]
    if not any(r["i"] for r in out):
        raise ValueError("Couldn't find the requests. Name that column \"input\" (and the AI's answer \"output\", the right answer \"correct\").")
    return out


# ── redaction ───────────────────────────────────────────────────────────────────────────────────────────────────────

def scrub_answer(s: deid.Scrubber, text: str) -> str:
    """Redact an answer; inside JSON only the string values, so it stays valid JSON."""
    try:
        d = json.loads(text)
    except Exception:
        return s.scrub(text)
    if not isinstance(d, (dict, list)):
        return s.scrub(text)

    def walk(v):
        return s.scrub(v) if isinstance(v, str) else [walk(x) for x in v] if isinstance(v, list) else {k: walk(x) for k, x in v.items()} if isinstance(v, dict) else v
    return json.dumps(walk(d), ensure_ascii=False)


def redact(r: dict) -> Tuple[dict, Dict[str, int]]:
    s = deid.scrubber(r["i"], r["ai"], r["y"])
    out = {**r, "system": deid.scrubber(r["system"]).scrub(r["system"]), "i": s.scrub(r["i"]), "ai": scrub_answer(s, r["ai"]), "y": scrub_answer(s, r["y"])}
    return out, dict(s.found)


# ── quality, duplicates and splits ──────────────────────────────────────────────────────────────────────────────────

def canonical(text: str) -> str:
    """The same request with other numbers, case or punctuation is the same request, for splitting."""
    return re.sub(r"[^a-z#]+", " ", re.sub(r"\d+", "#", text.lower())).strip()


def _keyed(org: str, text: str) -> str:
    return hmac.new((os.environ.get("SECRET_KEY") or "dev-secret").encode(), f"{org}|{text}".encode(), hashlib.sha256).hexdigest()


def digest(org: str, r: dict) -> str:
    return _keyed(org, "\x00".join((r["system"], r.get("task", ""), r["i"])))


def split_of(org: str, text: str) -> str:
    """70/15/15, decided by a hash of the canonical request: near-identical requests share a split, and a row's split never
    changes as data grows, so nothing that was ever a test question can end up in training."""
    n = int(hashlib.sha256(f"{org}|{canonical(text)}".encode()).hexdigest()[:8], 16) % 100
    return "train" if n < 70 else "val" if n < 85 else "test"


def grade(r: dict) -> str:
    """'ok', or why the row isn't used."""
    y = r["y"] or r["ai"]
    if len(r["i"]) < 2:
        return "empty request"
    if len(r["i"]) > MAX_CHARS or len(y) > MAX_CHARS:
        return "too long"
    if not y or (r["failed"] and not r["y"]):
        return "needs an answer"
    if not r["y"] and REFUSAL.search(y):
        return "refusal"
    if not r["y"] and y[:1] in "{[" and y.strip()[-1:] not in "}]":
        return "cut-off answer"
    return "ok"


def _shingles(t: str) -> set:
    w = canonical(t).split()
    return {" ".join(w[i:i + 3]) for i in range(max(1, len(w) - 2))}


def leaks(train: List[str], held: List[str], at: float = 0.8) -> List[int]:
    """Training rows that nearly repeat a validation or test row (3-word shingles, Jaccard >= at): these are dropped."""
    index, sets = defaultdict(list), [_shingles(t) for t in held]
    for n, s in enumerate(sets):
        for g in s:
            index[g].append(n)
    out = []
    for i, t in enumerate(train):
        s, seen = _shingles(t), Counter()
        for g in s:
            seen.update(index.get(g, ()))
        if any(c / (len(s) + len(sets[n]) - c) >= at for n, c in seen.items()):
            out.append(i)
    return out
