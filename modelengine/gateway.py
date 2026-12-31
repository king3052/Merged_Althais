"""One door to every model. A request that names an outside model ("gpt-...", "claude-...") goes there, unless one of the company's own
models is deployed for that task and is sure: then it answers instead, and what that saved is counted. "auto" picks: the company's own
model, else the authorized fallback, else a person. With capture on, what passes through becomes data for finding and building models."""
from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from typing import List, Optional

from sqlalchemy import func, select

import deid
from modelengine import data, providers, runner, scoring, store
from modelengine import models as m


class Inference:
    """The long-lived prediction process (mlcore.py serve), started on first use and restarted if it dies."""

    def __init__(self):
        self.p: Optional[subprocess.Popen] = None
        self.lock, self.q, self.n, self.checked = threading.Lock(), None, 0, set()

    def _start(self):
        self.p = subprocess.Popen([runner.python(), runner.HERE + "/mlcore.py", "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, env=runner.child_env())
        self.q = queue.Queue()

        def pump(p, q):
            for line in p.stdout:
                q.put(line)
            q.put(None)
        threading.Thread(target=pump, args=(self.p, self.q), daemon=True).start()

    def ask(self, op: str, folder: str, sha: str, text: str, wait: float = 120) -> dict:
        with self.lock:
            if (folder, sha) not in self.checked:            # the files must be the ones that were tested
                if runner.folder_sha(folder) != sha:
                    raise RuntimeError("The model's files have changed since it was tested.")
                self.checked.add((folder, sha))
            if self.p is None or self.p.poll() is not None:
                self._start()
            self.n += 1
            self.p.stdin.write(json.dumps({"id": self.n, "op": op, "dir": folder, "sha": sha, "text": text}) + "\n")
            self.p.stdin.flush()
            try:
                line = self.q.get(timeout=wait)
            except queue.Empty:
                line = None
            if line is None:
                self.p.kill()
                self.p = None
                raise RuntimeError("The model didn't answer.")
        r = json.loads(line)
        if not r["ok"]:
            raise RuntimeError(r["error"])
        return r


INFER = Inference()


def active(db, org: str, wid: int) -> Optional[m.Model]:
    w = db.scalar(select(m.Workload).where(m.Workload.org_key == org, m.Workload.id == wid))
    return db.scalar(select(m.Model).where(m.Model.org_key == org, m.Model.id == w.active_model_id)) if w and w.active_model_id else None


PASS = ("temperature", "top_p", "stop", "seed", "response_format", "tools", "tool_choice", "parallel_tool_calls", "reasoning_effort", "max_completion_tokens", "max_tokens")
ASIS = ("role", "type", "id", "name", "tool_call_id")        # parts of a message that are structure, not text


def _walk(v, f, key: str = ""):
    if isinstance(v, str):
        return v if key in ASIS else f(v)
    if isinstance(v, list):
        return [_walk(x, f, key) for x in v]
    return {k: _walk(x, f, k) for k, x in v.items()} if isinstance(v, dict) else v


def _texts(v, key: str = "") -> List[str]:
    if isinstance(v, str):
        return [] if key in ASIS else [v]
    return [t for x in v for t in _texts(x, key)] if isinstance(v, list) else [t for k, x in v.items() for t in _texts(x, k)] if isinstance(v, dict) else []


def specialized(db, org: str, cfg: dict, system: str, text: str, mod: Optional[m.Model] = None) -> dict:
    """What the company's own models make of this (already redacted) request: {o, why, workload, model, conf, cost}. o is None unless it is sure."""
    r = {"o": None, "why": "", "workload": mod.workload_id if mod else 0, "model": mod, "conf": None, "cost": None}
    if mod is None:
        if not cfg.get("router"):
            return {**r, "why": "No workloads yet"}
        try:
            g = INFER.ask("route", store.ensure(db, org, cfg["router"]["dir"]), cfg["router"]["sha"], system + "\n" + text)
        except (RuntimeError, OSError):
            return {**r, "why": "The router isn't available"}
        if not g["known"] or g["p"] < 0.5:
            return {**r, "why": "Doesn't look like any known task"}
        r["workload"], r["model"] = g["workload"], active(db, org, g["workload"])
        if r["model"] is None:
            return {**r, "why": "No specialized model is deployed for this task"}
    mod = r["model"]
    try:
        p = INFER.ask("predict", store.ensure(db, org, mod.folder), mod.sha, text)
    except (RuntimeError, OSError):
        return {**r, "why": "The specialized model isn't available"}
    r["conf"], known = p["conf"], m.unseal(mod.params)["known"]
    w = db.scalar(select(m.Workload).where(m.Workload.org_key == org, m.Workload.id == r["workload"]))
    valid = (p["o"] in known if w.kind == "classification" else set(scoring.obj(p["o"]) or {}) == set(known) if w.kind == "extraction" else bool(p["o"]))
    if not valid:
        return {**r, "why": "The specialized model's answer wasn't in the expected form"}
    if p["conf"] < mod.threshold:
        return {**r, "why": "The specialized model wasn't confident enough"}
    return {**r, "o": p["o"], "ms": p["ms"], "cost": p["ms"] / 3.6e6 * cfg["compute_per_hour"]}


def usual_cost(db, org: str, wid: int) -> Optional[float]:
    """What an outside model has cost for this workload, a request: the average of real calls through the gateway since it was grouped, else
    of the captured or uploaded requests it was made from, else the cheapest real benchmark. None when nothing was ever measured."""
    if not wid:
        return None
    C, B, E = m.Call, m.Benchmark, m.Example
    x = db.scalar(select(func.avg(C.cost)).where(C.org_key == org, C.workload_id == wid, C.route.in_(("frontier", "fallback")), C.cost.is_not(None)))
    if x is None:
        x = db.scalar(select(func.avg(E.ai_cost)).where(E.org_key == org, E.workload_id == wid, E.ai_cost.is_not(None)))
    return x if x is not None else db.scalar(select(func.min(B.cost / B.n)).where(B.org_key == org, B.workload_id == wid, B.complete.is_(True), B.n > 0, B.cost.is_not(None)))


def answer(db, org: str, messages: List[dict], *, model: str = "auto", restricted: bool = False, key_id: int = 0, extra: Optional[dict] = None) -> dict:
    """{ok, text, route, reason, model, workload, confidence, ms, call_id, tokens_in, tokens_out, message, finish}.
    `restricted` keeps the request off outside providers. `extra` holds the caller's other settings, for the outside model."""
    t0 = time.perf_counter()
    cfg, extra = runner.settings(db, org), {k: v for k, v in (extra or {}).items() if k in PASS and v is not None}
    messages = [x for x in messages if isinstance(x, dict)]
    if any(p.get("type") not in ("text", None) for x in messages if isinstance(x.get("content"), list) for p in x["content"] if isinstance(p, dict)):
        raise ValueError("Only text can be sent: pictures, sound and files can't be redacted.")
    system, text, _ = data.from_messages(messages)
    if not text:
        raise ValueError("Send at least one user message.")
    mod = db.scalar(select(m.Model).where(m.Model.org_key == org, m.Model.public_id == model)) if model not in ("", "auto") else None
    to = None if mod or model in ("", "auto") else providers.split(cfg, model)       # the outside model this program asked for
    if mod is not None and (active(db, org, mod.workload_id) is None or active(db, org, mod.workload_id).id != mod.id) or (mod is None and to is None and model not in ("", "auto")):
        raise ValueError("That model isn't deployed or connected.")
    if to and providers.why_not(cfg, to[0]):
        raise ValueError(providers.why_not(cfg, to[0]))
    if to and to[0] not in providers.OPENAI_STYLE and ("tools" in extra or any(x.get("tool_calls") or x.get("role") == "tool" for x in messages)):
        raise ValueError(f"Tools aren't passed on to {to[0]} models here. Call that model directly for this request.")
    s = deid.scrubber(*_texts(messages))
    ssys, stext = s.scrub(system), s.scrub(text)             # models were trained on redacted text; so is what they're asked, and what is stored
    if runner.refuses(s.found):
        raise ValueError("This looks like patient information. This server isn't approved to process it yet (Security and Permissions).")
    plain = len(text) <= data.MAX_CHARS and not extra.get("tools") and not any(x.get("role") == "tool" for x in messages)
    if not plain and not to:
        raise ValueError("Send messages of up to 6,000 characters, without tools.")
    if plain:
        r = specialized(db, org, cfg, ssys, stext, mod)
        if r["o"] is not None and to and not cfg["offload"]:
            r = {**r, "o": None, "why": "Your own models aren't set to answer for outside ones"}
    else:
        r = {"o": None, "why": "Too long for a specialized model, or uses tools", "workload": 0, "model": None, "conf": None, "cost": None}
    out, why, wid, mine = r["o"], r["why"], r["workload"], r["model"]
    route, cost, f, failed = "specialized" if out is not None else "", r["cost"], {}, ""
    if out is None:
        bad = "The request is marked restricted" if restricted else providers.why_not(cfg, to[0] if to else "")
        if not bad:
            try:
                room = extra.get("max_completion_tokens") or extra.get("max_tokens") or 2 * providers.ROOM
                if to:                                       # the whole conversation, as it was sent, redacted
                    msgs = [{**_walk(x, s.scrub), "content": s.scrub(data._content(x.get("content"))) if x.get("content") is not None else None} for x in messages]
                    more = {k: v for k, v in extra.items() if k not in ("max_tokens", "max_completion_tokens")} if to[0] in providers.OPENAI_STYLE else {}
                    f = providers.call(cfg, msgs, max_tokens=int(room), to=to, extra=more)
                else:
                    f = providers.call(cfg, ([{"role": "system", "content": ssys}] if ssys else []) + [{"role": "user", "content": stext}])
                out, cost, route = f["o"], f["cost"], "frontier" if to else "fallback"
            except Exception as e:                           # noqa: BLE001
                failed = bad = f"The outside provider failed ({e if isinstance(e, providers.Failed) else type(e).__name__})"
        if out is None:
            route, why = "error" if to and failed else "review", why + ". " + bad
    ms = (time.perf_counter() - t0) * 1000
    # a program's own traffic to an outside model is only kept when the company turned capture on; its size and cost always are
    keep = not to or cfg["capture"] or route in ("specialized", "review")
    c = m.Call(org_key=org, workload_id=wid, model_id=mine.id if mine else 0, key_id=key_id, route=route, reason=why[:160], confidence=r["conf"], ms=ms, cost=cost,
               review="open" if route == "review" else "", sealed=m.seal({"system": ssys, "i": stext, "o": out or ""} if keep else {"system": "", "i": "", "o": ""}),
               provider=f.get("provider") or (to[0] if to else None), ai_model=(f.get("model") or (to[1] if to else None) or "")[:128] or None, tokens_in=f.get("tin"), tokens_out=f.get("tout"),
               base_cost=usual_cost(db, org, wid) if route == "specialized" else None)
    db.add(c)
    db.flush()
    if route in ("frontier", "fallback") and cfg["capture"] and plain and out and not restricted:
        runner.capture(db, org, c, {"system": ssys, "i": stext, "o": out}, bool(providers.connections(cfg)[f["provider"]].get("may_train")))
    db.commit()
    msg = _walk({k: v for k, v in (f.get("message") or {}).items() if k in ("tool_calls", "refusal")}, s.restore)
    return {"ok": out is not None, "text": s.restore(out) if out else "", "route": route, "reason": why, "workload": wid, "confidence": r["conf"], "ms": round(ms, 1),
            "call_id": c.id, "model": mine.public_id if route == "specialized" else f.get("model"), "message": msg, "finish": f.get("finish") or "stop",
            "tokens_in": f.get("tin") or 0, "tokens_out": f.get("tout") or 0, "asked": f"{to[0]}/{to[1]}" if to else None}
