"""The model engine as a platform: outside models by their own APIs, capture, building by itself, the improvement loop, rented GPUs, drift,
encrypted storage, the assistant and self-hosting. Training is real. No outside company is called: a fake transport stands in for the AI
providers and Runpod's API, and the program that would run on the rented GPU runs here as a process of its own."""
import io
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import uuid
import zipfile

import httpx
import pytest
from sqlalchemy import func, select

import agent_loop as al
import auth
from modelengine import assistant, catalog, cloud, gateway, improve, providers, runner, store, watch
from modelengine import models as m
from tests.test_agent_loop import _client
from tests.test_model_engine import FILL, WORDS, _rows, _up, org, trains  # noqa: F401

KEYS = {"openai": "sk-o", "anthropic": "sk-a", "google": "sk-g"}


CLEAR = ["please help with the refund on my invoice statement today", "payment balance charge", "invoice refund please", "a charge on my statement", "the balance and the payment"]


def truth(text):
    return max(WORDS, key=lambda lab: sum(w in text for w in WORDS[lab]))


def outside(sent, reply=lambda t: truth(t)):
    """The three companies' APIs, each in its own format."""
    def h(req):
        b, host = json.loads(req.content), req.url.host
        sent.append((host, req, b))
        if "anthropic" in host:
            text = b["messages"][-1]["content"]
            return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": b["model"], "stop_reason": "end_turn", "stop_sequence": None,
                                             "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": reply(text)}], "usage": {"input_tokens": 100, "output_tokens": 20}})
        if "google" in host:
            text = b["contents"][-1]["parts"][0]["text"]
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [{"text": "hidden", "thought": True}, {"text": reply(text)}]}}],
                                             "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 5, "thoughtsTokenCount": 15}})
        text = b["messages"][-1]["content"]
        msg = {"role": "assistant", "content": reply(text)}
        if b.get("tools"):
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "find", "arguments": json.dumps({"who": re.search(r"\[PATIENT\]", text).group(0)})}}]}
        return httpx.Response(200, json={"choices": [{"message": msg, "finish_reason": "tool_calls" if b.get("tools") else "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}})
    return httpx.MockTransport(h)


@pytest.fixture
def ai(monkeypatch):
    sent, real = [], providers.call
    monkeypatch.setattr(providers, "call", lambda cfg, msgs, **k: real(cfg, msgs, **{**k, "transport": outside(sent)}))
    return sent


def _connect(c, **more):
    r = c.post("/api/engine/settings", json={"external_ok": True, "connections": {k: {"key": v} for k, v in KEYS.items()}, **more})
    assert r.status_code == 200, r.text


def _api(c):
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app), {"Authorization": "Bearer " + c.post("/api/engine/keys", json={"name": "t"}).json()["key"]}


def _ask(api, h, text, model="gpt-6.2-sol", **k):
    return api.post("/api/engine/v1/chat/completions", headers={**h, **k.pop("headers", {})}, json={"model": model, "messages": [{"role": "user", "content": text}], **k})


# ── outside models ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_each_company_is_called_by_its_own_api_and_tokens_are_priced():
    cfg, sent = {"external_ok": True, "connections": {k: {"key": v} for k, v in KEYS.items()}}, []
    msgs = [{"role": "system", "content": "Sort it"}, {"role": "user", "content": "refund the invoice"}]
    for name, cost in (("gpt-6.2-sol", 100 * 2 + 20 * 10), ("claude-opus-5-6", 100 * 4 + 20 * 20), ("gemini-4-carbon", 100 * 4 + 20 * 20)):
        r = providers.call(cfg, msgs, to=providers.split(cfg, name), transport=outside(sent))
        assert (r["o"], r["tin"], r["tout"]) == ("billing", 100, 20) and r["cost"] == pytest.approx(cost / 1e6), name       # thinking tokens are billed, and never shown
    o, a, g = sent
    assert o[1].headers["authorization"] == "Bearer sk-o" and o[1].url.path == "/v1/chat/completions" and "max_completion_tokens" in o[2]
    assert a[1].headers["x-api-key"] == "sk-a" and a[1].url.path == "/v1/messages" and a[2]["system"] == "Sort it"
    assert g[1].headers["x-goog-api-key"] == "sk-g" and g[1].url.path.endswith("/gemini-4-carbon:generateContent") and g[2]["systemInstruction"]["parts"][0]["text"] == "Sort it"
    assert all("sk-" not in str(x[1].url) for x in sent)
    assert providers.split({}, "made-up") is None and providers.rate({}, "openai", "made-up") is None
    with pytest.raises(providers.Refused):
        providers.call({**cfg, "external_ok": False}, msgs, to=("openai", "x"), transport=outside(sent))
    with pytest.raises(providers.Failed) as e:
        providers.call(cfg, msgs, to=("anthropic", "x"), transport=httpx.MockTransport(lambda r: httpx.Response(429, json={"secret": "refund"})))
    assert e.value.code == 429 and "refund" not in str(e.value)


def test_a_benchmark_is_complete_or_not_used(monkeypatch):
    cfg = {**runner.DEFAULTS, "external_ok": True, "connections": {"openai": {"key": "k"}}}
    n = {"n": 0}

    def call(cfg, msgs, to=None, **k):
        n["n"] += 1
        assert "billing" in msgs[0]["content"]                # told the allowed answers, like for like
        return {"o": truth(msgs[-1]["content"]), "ms": 5.0, "cost": .001, "tin": 10, "tout": 2}
    monkeypatch.setattr(providers, "call", call)
    rows = [r["input"] for r in _rows(40)]
    go = lambda money, to=("openai", "gpt-6.2-sol"): runner.measure(cfg, "classification", "", list(WORDS), rows, [truth(t) for t in rows], to, money)      # noqa: E731
    r = go(1)
    assert r["complete"] and r["score"]["accuracy"] == 1 and (r["tin"], r["tout"], r["n"]) == (400, 80, 40) and r["total"] == pytest.approx(.04)
    r = go(.01)
    assert not r["complete"] and "limit" in r["error"] and r["n"] < 20
    n["n"] = 0
    assert "price isn't known" in go(1, ("openai", "gpt-unpriced"))["error"] and n["n"] == 0


# ── the gateway: passing on, capturing, correcting ──────────────────────────────────────────────────────────────────

def test_passing_on_redacts_captures_only_when_allowed_and_counts(org, ai):  # noqa: F811
    c, key, name, tag = org
    api, h = _api(c)
    assert _ask(api, h, "hello").status_code == 400            # nothing connected yet
    _connect(c)
    r = _ask(api, h, "Patient: Jane Fiction\nneeds a refund on her invoice")
    assert r.status_code == 200 and r.json()["model"] == "gpt-6.2-sol" and r.json()["usage"]["total_tokens"] == 120 and b"Fiction" not in ai[-1][1].content
    db = auth.SessionLocal()
    al.scope(db, key)
    last = lambda: db.scalar(select(m.Call).where(m.Call.org_key == key).order_by(m.Call.id.desc()).limit(1))      # noqa: E731
    x = last()
    assert (x.route, x.provider, x.tokens_in, x.tokens_out) == ("frontier", "openai", 100, 20) and x.cost == pytest.approx(.0004) and m.unseal(x.sealed)["i"] == ""       # measured, not kept
    assert db.scalar(select(func.count(m.Example.id)).where(m.Example.org_key == key)) == 0
    assert api.post("/api/engine/v1/feedback", headers=h, json={"id": r.json()["id"], "correct": "x"}).status_code == 400
    c.post("/api/engine/settings", json={"capture": True})
    r = _ask(api, h, "a refund on the invoice please", model="claude-sonnet-5-6")
    ex = db.scalar(select(m.Example).where(m.Example.org_key == key))
    assert (ex.origin, ex.status, m.unseal(ex.sealed)["y"], m.unseal(ex.sealed)["ai"]) == ("capture", "not cleared", "", "billing")      # that provider's answers aren't cleared for training
    assert api.post("/api/engine/v1/feedback", headers=h, json={"id": r.json()["id"], "right": True}).json()["review"] == "right"
    db.expire_all()
    assert ex.status == "not cleared" and m.unseal(ex.sealed)["y"] == ""       # agreeing with it doesn't clear it either
    assert api.post("/api/engine/v1/feedback", headers=h, json={"id": r.json()["id"], "correct": "records"}).json()["review"] == "corrected"
    db.expire_all()
    assert ex.status == "ok" and ex.verified and m.unseal(ex.sealed)["y"] == "records"
    _connect(c, connections={"google": {"key": "sk-g", "may_train": True}})
    _ask(api, h, "move my appointment slot", model="google/gemini-4-carbon")
    assert db.scalar(select(m.Example.status).where(m.Example.org_key == key).order_by(m.Example.id.desc()).limit(1)) == "ok"
    n = len(ai)
    assert _ask(api, h, "a restricted chart history", headers={"X-Althais-Restricted": "true"}).status_code == 422 and len(ai) == n
    # the ways real programs call it
    r = _ask(api, h, "refund the invoice", stream=True, stream_options={"include_usage": True})
    ev = [x[6:] for x in r.text.split("\n\n") if x]
    assert ev[-1] == "[DONE]" and json.loads(ev[0])["choices"][0]["delta"]["content"] == "billing" and json.loads(ev[-2])["usage"]["total_tokens"] == 120
    r = _ask(api, h, "Patient: Jane Fiction\nfind her", tools=[{"type": "function", "function": {"name": "find"}}], temperature=.2)
    assert json.loads(r.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])["who"] == "Jane Fiction" and ai[-1][2]["temperature"] == .2
    assert b"Fiction" not in ai[-1][1].content
    pic = [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "data:..."}}]
    assert _ask(api, h, pic).status_code == 400 and _ask(api, h, "x", model="nothing-like-this").status_code == 400
    st = c.get("/api/engine/state").text
    assert not any(k in st for k in KEYS.values())
    row = next(x for x in json.loads(st)["outside"] if x["provider"] == "openai")
    assert row["n"] == 3 and row["tokens_in"] == 300
    # another company's key can't correct this one's requests
    o, oh = _api(_client(f"p-{tag}@example.test", f"Else {tag}", "admin"))
    assert o.post("/api/engine/v1/feedback", headers=oh, json={"id": f"chatcmpl-{x.id}", "right": True}).status_code == 404
    db.close()


@trains
def test_from_connected_traffic_to_a_deployed_model_by_itself(org, ai, monkeypatch):  # noqa: F811
    """The acceptance path, with real training and routing; the outside AI is the only stand-in. Nothing is uploaded and no build is asked for."""
    c, key, name, tag = org
    monkeypatch.setattr(catalog, "plan", lambda kind, n, s: [catalog._c("linear", trials=4, seconds=10, key="a"), catalog._c("linear", trials=2, seconds=10, key="b")])
    _connect(c, connections={"openai": {"key": "sk-o", "may_train": True}, "anthropic": {"key": "sk-a"}}, capture=True, auto_build=True, auto_retrain=True, approval="auto",
             bench=["gpt-6.2-sol", "claude-opus-5-6"], min_test=20)
    api, h = _api(c)
    for r in _rows(330, seed=11):
        assert _ask(api, h, r["input"]).status_code == 200
    with auth.SessionLocal() as db:
        al.scope(db, key)
        assert watch.look_at(db, key) == 1                    # grouped, found worth building, queued
        assert watch.look_at(db, key) == 0                    # and not twice
    while runner.run_one():
        pass
    s = c.get("/api/engine/state").json()
    run, w = s["runs"][0], s["workloads"][0]
    assert run["status"] == "done" and "put into use automatically" in run["outcome"], (run["error"], run["outcome"])
    assert run["report"]["why"].startswith("Started by itself") and len(run["report"]["rounds"][0]["tried"]) == 2
    f = {x["model"]: x for x in run["report"]["frontier"]}
    b = s["benchmarks"]
    assert set(f) == {"gpt-6.2-sol", "claude-opus-5-6"} and all(x["complete"] and x["n"] == run["report"]["dataset"]["test"] for x in f.values())
    assert f["gpt-6.2-sol"]["own_answers"] and not f["claude-opus-5-6"]["own_answers"]                                  # the first wrote the reference answers: its score isn't a bar
    assert len({x["rows_sha"] for x in b}) == 1 and all(x["tokens_in"] == 100 * x["n"] for x in b)                    # the very same questions
    assert s["datasets"][0]["version"] == run["report"]["dataset"]["version"] and run["config"]["spent"] > 0
    for sure in CLEAR:                                         # the first request our own model is sure of (which ones depends on this company's random split)
        n = len(ai)
        r = _ask(api, h, sure).json()
        if r["althais"]["route"] == "specialized":
            break
    assert r["choices"][0]["message"]["content"] == "billing" and r["althais"]["route"] == "specialized" and r["althais"]["asked"] == "openai/gpt-6.2-sol" and len(ai) == n
    assert _ask(api, h, "Zxqv wobble 7 kumquat").json()["althais"]["route"] == "frontier" and len(ai) == n + 1        # unfamiliar: the model that was asked for
    w = c.get("/api/engine/state").json()["workloads"][0]
    mine = next(x for x in w["calls"] if x["route"] == "specialized")
    assert mine["n"] == 1 and mine["base"] == pytest.approx(.0004) and mine["total"] < mine["base"]                  # saving = what it has really cost, less our own
    c.post("/api/engine/settings", json={"offload": False})
    assert _ask(api, h, sure).json()["althais"]["route"] == "frontier"
    # the server's disk is wiped: the model comes back from the database, and files that aren't the tested ones are refused
    with auth.SessionLocal() as db:
        al.scope(db, key)
        x = db.get(m.Model, w["active_model_id"])
        shutil.rmtree(x.folder)
        gateway.INFER.checked.clear()
        assert runner.folder_sha(store.ensure(db, key, x.folder)) == x.sha
        body = db.scalar(select(m.Blob.body).where(m.Blob.org_key == key, m.Blob.name == os.path.basename(x.folder)))
        assert b"model.joblib" not in body and body[:3] in (b"A2:", b"A3:")
    # a second build is judged against the model in use
    assert c.post(f"/api/engine/workloads/{w['id']}/build", json={}).status_code == 200
    while runner.run_one():
        pass
    r = c.get("/api/engine/state").json()["runs"][0]
    assert r["report"]["in_use"]["public_id"] == x.public_id
    # benchmark again without training
    assert c.post(f"/api/engine/models/{x.id}/benchmark").status_code == 200
    while runner.run_one():
        pass
    r = c.get("/api/engine/state").json()["runs"][0]
    assert r["status"] == "done" and r["report"]["ours"]["n"] == r["report"]["frontier"][0]["n"], r["error"]
    _serves_itself(c)


def _serves_itself(c):
    """The downloaded bundle, run as a customer would."""
    import tempfile
    d = tempfile.mkdtemp()
    zipfile.ZipFile(io.BytesIO(c.get("/api/engine/bundle").content)).extractall(d)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([runner.python(), "mlcore.py", "http", "."], cwd=d + "/company-models", env={**runner.child_env(), "PORT": str(port), "ALTHAIS_KEY": "k" * 20}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/health")
                break
            except httpx.HTTPError:
                time.sleep(.1)
        go = lambda t, k="k" * 20: httpx.post(f"http://127.0.0.1:{port}/v1/chat/completions", headers={"Authorization": "Bearer " + k}, json={"model": "auto", "messages": [{"role": "user", "content": t}]}, timeout=60)      # noqa: E731
        said = [r.json()["choices"][0]["message"]["content"] for r in map(go, CLEAR) if r.status_code == 200]
        assert said and set(said) == {"billing"}
        assert go("Zxqv wobble 7 kumquat").status_code == 422 and go("x", "wrong").status_code == 401
    finally:
        p.kill()
        shutil.rmtree(d)


# ── improving ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_causes_are_told_apart():
    per = {"a": {"recall": .5}, "b": {"recall": .9}}
    g = lambda **k: {"kind": "embed", "base": catalog.MINI, "score": {"accuracy": .7, "per_class": per}, "fit": [{"o": "a", "want": "a"}] * 10, "val": [], **k}      # noqa: E731
    flat, rows = {"curve": [{"rows": 50, "accuracy": .7}, {"rows": 100, "accuracy": .7}], "suspect": []}, [{"i": str(n), "o": "ab"[n % 2]} for n in range(100)]
    top = lambda best, an, tr=rows: improve.causes("classification", best, [best], tr, an, .9)[0]["cause"]      # noqa: E731
    assert top(g(), {**flat, "curve": [{"rows": 50, "accuracy": .6}, {"rows": 100, "accuracy": .7}]}) == "data"
    assert top(g(), {**flat, "suspect": [{"n": n} for n in range(20)]}) == "examples"
    assert top(g(kind="lora", loss=[{"loss": 3 - n * .2} for n in range(12)]), flat) == "settings" and top(g(kind="lora", stopped_at_time_limit=True), flat) == "settings"
    assert top(g(fit=[{"o": "a", "want": "b"}] * 10), flat) == "model"
    assert top(g(), flat, rows[:10]) == "data"                 # a weak answer with five examples
    why, tried, seen = improve.causes("classification", g(), [g()], rows, flat, .9), set(), []
    for n in range(12):                                       # keeps finding new experiments, never repeats one, and ends
        p = improve.plan("classification", why, g(pid="t"), tried, ["clean", "synthetic", "pool"], 600, 48, n)
        if not p:
            break
        assert not tried & {catalog.signature(x) for x in p}
        tried |= {catalog.signature(x) for x in p}
        seen += p
    assert not p and len(seen) > 6 and {"qlora", "sft", "lora", "embed"} <= {x["kind"] for x in seen}
    assert any(x["base"] == catalog.HUGE for x in seen)       # a rented 48 GB card can take the 7B model; this check doesn't hold for a small server


@trains
def test_a_miss_is_analyzed_and_another_experiment_run(org, monkeypatch):  # noqa: F811
    """Wrong training answers: they are found, taken out, and the next round is trained without them."""
    c, key, *_ = org
    rnd = random.Random(5)
    rows = _rows(420, seed=8)
    for r in rows:
        r["correct"] = rnd.choice(list(WORDS)) if rnd.random() < .25 else r["correct"]
    _up(c, rows)
    monkeypatch.setattr(catalog, "plan", lambda kind, n, s: [catalog._c("linear", trials=3, seconds=10, key="a")])
    monkeypatch.setattr(runner, "rewrites", lambda *a: [])
    real = improve.plan
    monkeypatch.setattr(improve, "plan", lambda *a, **k: [x for x in real(*a, **k) if x["kind"] == "linear"])       # the language models have tests of their own
    w = c.get("/api/engine/state").json()["workloads"][0]
    c.post(f"/api/engine/workloads/{w['id']}/build", json={"target": .99, "max_rounds": 3})
    while runner.run_one():
        pass
    r = c.get("/api/engine/state").json()["runs"][0]
    rounds = r["report"]["rounds"]
    assert r["status"] == "done" and len(rounds) >= 2, r["error"]
    assert "examples" in [x["cause"] for x in rounds[0]["causes"]] and rounds[0]["errors"]["wrong"] > 0 and rounds[0]["next"].startswith("Next: ")
    assert any(t.get("data") == "clean" for x in rounds[1:] for t in x["tried"]) and len(r["report"]["suspect"]) > 10
    assert r["outcome"].startswith("Keep your current AI") and r["report"]["stopped"]          # a quarter of the test answers are wrong too, so nothing can reach 99%


# ── continuous learning ─────────────────────────────────────────────────────────────────────────────────────────────

def test_drift_and_when_to_build_again(org):  # noqa: F811
    _, key, *_ = org
    with auth.SessionLocal() as db:
        al.scope(db, key)
        w = m.Workload(org_key=key, kind="classification", sealed=m.seal({"name": "n", "known": ["a"], "system": ""}))
        db.add(w)
        db.flush()
        x = m.Model(org_key=key, public_id=uuid.uuid4().hex, workload_id=w.id, run_id=0, kind="linear", threshold=.8, metrics=json.dumps({"accuracy": .95, "coverage": .95, "covered_accuracy": .98, "cost": 0}))
        db.add(x)
        db.flush()
        w.active_model_id = x.id

        def calls(n, conf, review=""):
            db.add_all(m.Call(org_key=key, workload_id=w.id, model_id=x.id, route="specialized" if conf >= .8 else "fallback", confidence=conf, review=review, sealed="") for _ in range(n))
            db.flush()
        calls(60, .95)
        assert watch.drift(db, key, w, x) == []
        calls(40, .5)
        assert "unsure" in watch.drift(db, key, w, x)[0]
        calls(10, .95, "corrected")
        assert "corrected 10 of 10" in watch.drift(db, key, w, x)[1]
        cfg = runner.settings(db, key)
        assert not watch.next_step(db, key, w, cfg)["build"]   # worse, but nothing new to learn from
        ok = lambda n, s: db.add_all(m.Example(org_key=key, workload_id=w.id, digest=uuid.uuid4().hex, split=s, sealed="") for _ in range(n))      # noqa: E731
        ok(70, "train")
        ok(35, "test")
        db.flush()
        assert "unsure" in watch.next_step(db, key, w, cfg)["build"]
        runner.save_settings(db, key, auto_retrain=True, monthly_usd=1)
        if not runner.ready():
            assert watch.look_at(db, key) == 0                 # over this month's limit
            runner.save_settings(db, key, monthly_usd=100)
            assert watch.look_at(db, key) == 1
        db.query(m.Run).filter(m.Run.org_key == key).delete()
        db.commit()


# ── rented GPUs ─────────────────────────────────────────────────────────────────────────────────────────────────────

CLOUD = {**runner.DEFAULTS, "cloud_ok": True, "cloud": {"name": "runpod", "gpu": "NVIDIA A40", "key": "rp-secret"}}


def test_runpod_is_asked_for_one_pod_that_ends_by_itself(monkeypatch):
    seen = []

    def api(req):
        seen.append(req)
        return httpx.Response(204) if req.method == "DELETE" else httpx.Response(201, json={"id": "pod1", "status": "PROVISIONING", "cost": .61})
    box = cloud.Runpod(CLOUD, "tok", 600, transport=httpx.MockTransport(api))
    b = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://api.runpod.io/v2/pods" and seen[0].headers["authorization"] == "Bearer rp-secret"
    assert b["gpu"] == {"id": "NVIDIA A40", "count": 1} and b["restarts"] == {"policy": "NEVER", "terminateOnExit": True} and b["stopAt"] and "rp-secret" not in seen[0].content.decode()
    assert box.rate == .61 and box.url == "https://pod1-8000.proxy.runpod.net"
    box.close()
    assert seen[-1].method == "DELETE" and seen[-1].url.path == "/v2/pods/pod1"
    assert "authorized" in cloud.why_not({**CLOUD, "cloud_ok": False}) and "connected" in cloud.why_not({**CLOUD, "cloud": {"name": "modal", "gpu": "L4", "key": "x"}})
    monkeypatch.setenv("K_SERVICE", "live")
    assert "business associate" in cloud.why_not(CLOUD)


@trains
def test_a_job_goes_to_the_gpu_and_back(tmp_path):
    """cloud.train and remote_agent.py for real, over HTTP, training a small model. Only the renting of the machine is replaced."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    closed = []

    class Here:
        rate, url = 1.0, f"http://127.0.0.1:{port}"

        def __init__(self, cfg, token, seconds, transport=None):
            env = {**runner.child_env(), "AGENT_TOKEN": token, "AGENT_SECONDS": str(seconds), "AGENT_PORT": str(port), "AGENT_HOME": str(tmp_path / "gpu"), "PYTHONPYCACHEPREFIX": str(tmp_path)}
            self.p = subprocess.Popen([runner.python(), os.path.join(runner.HERE, "remote_agent.py")], env=env)

        def close(self):
            closed.append(self.p.wait(10))
    d = tmp_path / "job"
    d.mkdir()
    rows = [{"i": r["input"], "o": r["correct"]} for r in _rows(90)]
    (d / "job.json").write_text(json.dumps({"type": "classification", "train": rows[:70], "val": rows[70:80], "test_inputs": [r["i"] for r in rows[80:]],
                                            "candidates": [{"key": "r1c1", "kind": "linear", "base": None, "trials": 2, "seconds": 5}]}))
    with pytest.raises(RuntimeError, match="isn't allowed"):  # a pickled model could run code here, so only data comes back
        cloud.train(CLOUD, str(d), 60, start=Here, install=False)
    assert closed == [0]
    r = io.BytesIO()
    with tarfile.open(fileobj=r, mode="w:gz") as t:
        for n in ("r1c1.json", "r1c1/adapter/adapter_model.safetensors"):
            t.addfile(tarfile.TarInfo(n))
    cloud._unpack(r.getvalue(), str(d), ["r1c1"])
    assert (d / "r1c1/adapter/adapter_model.safetensors").exists()
    for n in ("../x.json", "/etc/x.json", "other.json", "r1c1/a.py"):
        r = io.BytesIO()
        with tarfile.open(fileobj=r, mode="w:gz") as t:
            t.addfile(tarfile.TarInfo(n))
        with pytest.raises(RuntimeError):
            cloud._unpack(r.getvalue(), str(d), ["r1c1"])


# ── the assistant ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_assistant_uses_only_what_the_person_may_see(org, ai):  # noqa: F811
    c, key, name, tag = org
    up = lambda who, text, n: c.post("/api/engine/docs", files=[("files", (n, text, "text/plain"))], data={"who": who})      # noqa: E731
    assert up("viewer", "Parking. Staff park in the north garage and badge in at gate four.", "handbook.txt").status_code == 200
    assert up("admin", "Severance terms are twelve weeks for directors.", "board.txt").status_code == 200
    v, other = _client(f"v2-{tag}@example.test", name, "viewer"), _client(f"z-{tag}@example.test", f"Other {tag}", "admin")
    ask = lambda who, q: who.post("/api/engine/assistant", json={"question": q}).json()      # noqa: E731
    assert "north garage" in ask(v, "Where is parking for the staff?")["answer"]                                # "parking" and "park" are close enough
    c.delete("/api/engine/assistant")
    v.delete("/api/engine/assistant")
    r = ask(v, "Which garage do staff park in?")
    assert "north garage" in r["answer"] and r["sources"][0]["doc"] == "handbook.txt" and not ai               # quoted, nothing sent out
    for who in (v, other):
        r = ask(who, "What are the severance terms for directors?")
        assert not r["sources"] and "twelve" not in r["answer"]
    assert "twelve weeks" in ask(c, "What are the severance terms for directors?")["answer"]
    assert "didn't find" in ask(c, "What is the airspeed of a swallow?")["answer"]
    _connect(c, provider={"name": "openai", "model": "gpt-6.2-sol", "key": "sk-o"}, assistant_external=True)
    r = ask(v, "Which garage do staff park in?")
    assert r["by"] == "gpt-6.2-sol" and "north garage" in ai[-1][1].content.decode() and "twelve" not in ai[-1][1].content.decode()
    assert len(v.get("/api/engine/assistant").json()["turns"]) == 3 and not other.get("/api/engine/assistant").json()["turns"][0]["sources"]
    assert v.get("/models/assistant").status_code == 200 and v.get("/models").status_code == 403 and v.post("/api/engine/docs", files=[("files", ("a.txt", "x"))]).status_code == 403
    d = next(x for x in c.get("/api/engine/state").json()["docs"] if x["name"] == "handbook.txt")
    c.delete(f"/api/engine/docs/{d['id']}")
    assert not ask(v, "Which garage do staff park in?")["sources"]


# ── before patient data ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_live_server_refuses_patient_text_until_signed_off(org, monkeypatch):  # noqa: F811
    c, key, *_ = org
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    assert "patient information" in c.post("/api/engine/play", json={"text": "Patient: Jane Fiction\nDOB: 01/02/1980 refund"}).json()["error"]
    r = _up(c, [{"input": "Patient: Jane Fiction\nneeds a refund", "output": "billing"}, {"input": "a plain refund question", "output": "billing"}]).json()["files"][0]
    assert r["kept"] == 1 and r["set_aside"] == {"patient information, not stored": 1}
    assert not runner.refuses({"date": 1}) and runner.refuses({"SSN": 1})
    import tenancy
    monkeypatch.setattr(tenancy, "status", lambda: {"ok": True, "tables": 0, "why": ""})                      # a database that can't keep companies apart proves nothing
    assert not runner.controls()[1]["ok"]
    monkeypatch.setattr(runner, "controls", lambda: [{"ok": True}])
    assert not runner.refuses({"SSN": 1})


def test_columns_are_added_to_an_older_database(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    e = create_engine(f"sqlite:///{tmp_path}/old.db")
    with e.begin() as x:
        x.execute(text("CREATE TABLE me_calls (id INTEGER PRIMARY KEY, org_key VARCHAR(255))"))
    m.add_columns(e)
    m.add_columns(e)
    assert {"tokens_in", "base_cost", "provider"} <= {c["name"] for c in inspect(e).get_columns("me_calls")}
