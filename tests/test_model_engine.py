"""The model engine (modelengine/): intake, splits, scoring, permissions, tenant isolation, and a real build from upload to API answer.
Tests that train need requirements-ml.txt and are skipped without it. Nothing here calls an outside provider: a fake transport stands in."""
import io
import json
import random
import uuid
import zipfile

import httpx
import pytest
from sqlalchemy import select

import auth
from modelengine import catalog, data, gateway, providers, runner, scoring
from modelengine import models as m
from tests.test_agent_loop import _client, _org

trains = pytest.mark.skipif(bool(runner.ready()), reason="requirements-ml.txt isn't installed")
WORDS = {"billing": ["invoice", "charge", "refund", "statement", "balance", "payment"], "scheduling": ["appointment", "reschedule", "calendar", "slot", "visit", "opening"],
         "records": ["chart", "transfer", "release", "documents", "history", "imaging"]}
FILL = "please could someone help with the about this needed today again still waiting for my question on that thanks team urgent soon office".split()


def _rows(n=450, seed=3):
    rnd, out = random.Random(seed), []
    while len(out) < n:
        lab = rnd.choice(list(WORDS))
        t = " ".join(rnd.sample(WORDS[lab], 2) + rnd.sample(FILL, 6))
        out.append({"input": t, "output": lab if rnd.random() > .2 else rnd.choice(list(WORDS)), "correct": lab, "cost": "0.002", "latency_ms": "800"})
    return out


@pytest.fixture
def org(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", str(tmp_path / "models"))
    tag = uuid.uuid4().hex[:8]
    c = _client(f"me-{tag}@example.test", f"Engine {tag}", "admin")
    return c, _org(f"me-{tag}@example.test"), f"Engine {tag}", tag


def _up(c, rows, ok="yes"):
    return c.post("/api/engine/upload", files=[("files", ("log.json", json.dumps(rows), "application/json"))], data={"may_train": ok})


def test_parse_reads_the_usual_shapes():
    r = data.parse("a.csv", b"Prompt,Response,Correct,Cost\nhello there,yes,no,$0.01\n")[0]
    assert (r["i"], r["ai"], r["y"], r["cost"]) == ("hello there", "yes", "no", 0.01)
    log = {"request": {"model": "big-1", "messages": [{"role": "system", "content": "S"}, {"role": "user", "content": "Q"}]}, "response": {"choices": [{"message": {"content": "A"}}]}}
    r = data.parse("a.jsonl", json.dumps(log).encode())[0]
    assert (r["system"], r["i"], r["ai"], r["model"]) == ("S", "Q", "A", "big-1")
    assert data.parse("a.jsonl", b'{"messages":[{"role":"user","content":"Q"},{"role":"assistant","content":"A"}]}')[0]["ai"] == "A"
    assert [r["i"] for r in data.parse("n.txt", b"one\n\ntwo")] == ["one", "two"]
    for name, blob in (("a.json", b"{nope"), ("a.exe", b"x"), ("a.csv", b"foo,bar\n1,2\n")):
        with pytest.raises(ValueError):
            data.parse(name, blob)


def test_redaction_is_consistent_and_keeps_json_valid():
    r = {"system": "", "i": "Patient: Jane Fiction\nCall 432-555-0188 about it", "ai": json.dumps({"name": "Jane Fiction", "amount": 1234567890}), "y": ""}
    out, found = data.redact(r)
    assert "Fiction" not in out["i"] + out["ai"] and "555" not in out["i"] and found
    assert json.loads(out["ai"])["amount"] == 1234567890 and json.loads(out["ai"])["name"].startswith("[PATIENT]")


def test_splits_are_stable_and_near_duplicates_never_cross():
    assert data.split_of("o", "Claim 123 denied!") == data.split_of("o", "claim 99 DENIED")
    n = [data.split_of("o", f"{w} {f} {g}") for w in FILL for f in FILL for g in FILL[:5]]
    assert .62 < n.count("train") / len(n) < .78 and n.count("test") > .1 * len(n)
    held = ["the quick brown fox jumps over the lazy dog near the river bank"]
    assert data.leaks([held[0] + " today", "a completely different request about invoices"], held) == [0]


def test_scoring():
    s = scoring.score("classification", ["a", "b", "c"], ["x", "y", "zzz"], ["x", "x", "y"], ["x", "y"], [1, 2, 3])
    assert s["accuracy"] == .3333 and s["valid"] == .6667 and s["per_class"]["x"] == {"precision": 1.0, "recall": .5, "f1": .6667, "n": 2}
    s = scoring.score("extraction", ["pay 40 to Al", "x"], ['{"amt": 40, "who": "Bo"}', "nope"], ['{"amt": 40.0, "who": "Al"}', '{"amt": 1, "who": "C"}'], ["amt", "who"])
    assert s["accuracy"] == 0 and s["valid"] == .5 and s["field_accuracy"] == .25 and s["hallucination"] == .5
    t = scoring.threshold("classification", [{"o": "x", "conf": .9}, {"o": "x", "conf": .8}, {"o": "y", "conf": .3}], ["x", "x", "x"], .95)
    assert t == {"threshold": .8, "coverage": .6667}
    assert scoring.threshold("classification", [{"o": "y", "conf": .9}], ["x"], .9)["threshold"] > 1


def test_gates_refuse_a_model_that_misses_any_requirement():
    cfg, s = runner.DEFAULTS, {"n": 100, "accuracy": .95, "valid": 1.0, "p95_ms": 5}
    ok = lambda *a, **k: all(g["ok"] for g in runner.gates(cfg, *a, **k))      # noqa: E731
    assert ok("classification", s, 1e-7, {"accuracy": .9, "cost": .01}, True, True)
    for bad in ({"n": 5}, {"accuracy": .8}, {"valid": .5}, {"p95_ms": 9999}):
        assert not ok("classification", {**s, **bad}, 1e-7, {}, True, True)
    assert not ok("classification", s, 1.0, {"cost": .01}, True, True)           # costs more than now
    assert not ok("classification", s, 1e-7, {"accuracy": .99}, True, True)      # worse than the current AI
    assert not ok("classification", s, 1e-7, {}, False, True) and not ok("generation", s, 1e-7, {}, True, True)


def test_catalog_only_plans_openly_licensed_models_that_fit(monkeypatch):
    monkeypatch.setattr(catalog, "memory", lambda: 4 * catalog.GB)
    for kind in ("classification", "extraction", "generation"):
        for n in range(4):
            assert all(not c["base"] or not catalog.why_not(catalog.MODELS[c["base"]]) for c in catalog.plan(kind, n, 600))
    assert catalog.why_not(catalog.MODELS["meta-llama/Llama-3.2-1B-Instruct"])


def test_who_may_do_what(org):
    c, key, name, tag = org
    from fastapi.testclient import TestClient
    import main
    biller, viewer, nobody = _client(f"b-{tag}@example.test", name, "biller"), _client(f"v-{tag}@example.test", name, "viewer"), TestClient(main.app)
    assert [x.get("/api/engine/state").status_code for x in (c, biller, viewer, nobody)] == [200, 200, 403, 401]
    assert _up(biller, _rows(5)).status_code == 403 and biller.post("/api/engine/keys", json={"name": "x"}).status_code == 403
    assert biller.post("/api/engine/settings", json={"external_ok": True}).status_code == 403
    assert "'modelengine','Models'" in c.get("/ops").text                          # in the console, not the EMR's menu
    assert c.get("/v4/models", follow_redirects=False).headers["location"] == "/ops#modelengine" and "Models" not in c.get("/static/v4/ui.js").text
    assert "Build Model" in c.get("/models/engine").text and "What should your model do?" in c.get("/models").text and nobody.get("/models", follow_redirects=False).status_code == 302
    assert _up(c, _rows(5), "").status_code == 400                                 # nothing is stored without permission to train on it
    assert not c.get("/api/engine/state").json()["sources"]
    assert nobody.post("/api/engine/v1/chat/completions", json={"messages": []}, headers={"Authorization": "Bearer alt_nope"}).status_code == 401


def test_outside_provider_needs_authorization_and_gets_only_redacted_text(org, monkeypatch):
    c, key, *_ = org
    sent = []

    def fake(req):
        sent.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello [PATIENT]"}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 100}})
    real = providers.call
    monkeypatch.setattr(providers, "call", lambda cfg, msgs, **k: real(cfg, msgs, transport=httpx.MockTransport(fake)))
    msg = {"text": "Patient: Jane Fiction\nwrite a greeting"}
    r = c.post("/api/engine/play", json=msg).json()
    assert r["route"] == "review" and not sent
    c.post("/api/engine/settings", json={"provider": {"name": "openai", "model": "big-1", "key": "sk-secret"}, "price_in": 2, "price_out": 10})
    assert c.post("/api/engine/play", json=msg).json()["route"] == "review" and not sent        # a key alone isn't permission
    c.post("/api/engine/settings", json={"external_ok": True})
    r = c.post("/api/engine/play", json=msg).json()
    assert r["route"] == "fallback" and "Jane Fiction" in r["text"] and b"Fiction" not in sent[0].content       # restored for the caller only
    assert c.post("/api/engine/play", json={**msg, "restricted": True}).json()["route"] == "review" and len(sent) == 1
    st = c.get("/api/engine/state").text
    assert "sk-secret" not in st and "key_set" in st
    with auth.SessionLocal() as db:
        assert db.scalar(select(m.Call.cost).where(m.Call.org_key == key, m.Call.route == "fallback")) == pytest.approx(.003)
    c.post("/api/engine/settings", json={"provider": {"name": "groq", "model": "x"}})            # another company never gets the old key
    assert c.post("/api/engine/play", json=msg).json()["route"] == "review" and len(sent) == 1
    monkeypatch.setenv("K_SERVICE", "live")
    assert "business associate" in providers.why_not({"external_ok": True, "provider": {"name": "openai", "model": "m", "key": "k"}})
    assert c.post("/api/engine/settings", json={"provider": {"name": "http://169.254.169.254"}}).status_code == 400


@trains
def test_too_little_data_fails_honestly(org):
    c, key, *_ = org
    assert _up(c, _rows(30)).json()["workloads"] >= 1
    w = c.get("/api/engine/state").json()["workloads"][0]
    assert c.post(f"/api/engine/workloads/{w['id']}/build", json={}).status_code == 200
    while runner.run_one():
        pass
    s = c.get("/api/engine/state").json()
    assert s["runs"][0]["status"] == "failed" and "Not enough data" in s["runs"][0]["error"] and not s["models"]


@trains
def test_upload_to_api_answer(org, monkeypatch):
    """The whole path with real training: upload, group, build, test, deploy, answer through the API, correct, roll back, download."""
    c, key, name, tag = org
    monkeypatch.setattr(catalog, "plan", lambda kind, n, s: [{"key": k, "kind": "linear", "base": None, "license": "own", "trials": 4, "seconds": 10} for k in "ab"] if n == 0 else [])
    up = _up(c, _rows()).json()
    assert up["files"][0]["kept"] > 200 and up["workloads"] == 1
    s = c.get("/api/engine/state").json()
    w = s["workloads"][0]
    assert w["kind"] == "classification" and sorted(w["known"]) == sorted(WORDS) and w["cost_now"] == pytest.approx(.002)
    # what is handed to the training process never includes a test answer, or a test question among the training rows
    seen = {}
    real = runner.ml

    def spy(cmd, folder, *a, **k):
        if cmd == "train":
            seen.update(json.load(open(folder + "/job.json")))
        return real(cmd, folder, *a, **k)
    monkeypatch.setattr(runner, "ml", spy)
    assert c.post(f"/api/engine/workloads/{w['id']}/build", json={"minutes": 3}).status_code == 200
    assert c.post(f"/api/engine/workloads/{w['id']}/build", json={}).status_code == 409
    while runner.run_one():
        pass
    assert set(map(type, seen["test_inputs"])) == {str} and not {r["i"] for r in seen["train"]} & set(seen["test_inputs"])
    s = c.get("/api/engine/state").json()
    run = s["runs"][0]
    assert run["status"] == "done" and len(s["models"]) == 2, (run["error"], run["outcome"], run["report"].get("rounds"), run["report"].get("stopped"))
    mod, spare = next(x for x in s["models"] if x["chosen"]), next(x for x in s["models"] if not x["chosen"])
    assert mod["status"] == "qualified" and mod["metrics"]["accuracy"] > max(.9, run["report"]["current"]["accuracy"]), [g for g in mod["gates"] if not g["ok"]]
    assert c.post(f"/api/engine/models/{spare['id']}/deploy").status_code == 409                   # as good on the test rows, but not the one chosen before the test
    other = _client(f"o-{tag}@example.test", f"Other {tag}", "admin")                              # another company
    assert not other.get("/api/engine/state").json()["models"]
    assert [other.post(f"/api/engine/models/{mod['id']}/deploy").status_code, other.get(f"/api/engine/models/{mod['id']}/download").status_code] == [404, 404]
    assert _client(f"b-{tag}@example.test", name, "biller").post(f"/api/engine/models/{mod['id']}/deploy").status_code == 403
    assert c.post(f"/api/engine/models/{mod['id']}/deploy").status_code == 200

    from fastapi.testclient import TestClient
    import main
    api, raw = TestClient(main.app), c.post("/api/engine/keys", json={"name": "test"}).json()["key"]
    h = {"Authorization": "Bearer " + raw}
    # clear requests, one at a time: answered rightly or handed to a person, never answered wrongly
    got = []
    for t, want in (("refund on my invoice statement", "billing"), ("payment balance charge", "billing"), ("reschedule the appointment slot", "scheduling"), ("calendar visit opening", "scheduling"),
                    ("transfer my chart documents", "records"), ("release imaging history", "records")):
        r = api.post("/api/engine/v1/chat/completions", headers=h, json={"model": "auto", "messages": [{"role": "user", "content": "please help with the " + t + " today"}]})
        if r.status_code == 200:
            assert r.json()["choices"][0]["message"]["content"] == want and r.json()["model"] == mod["public_id"]
        got.append(r.status_code)
    assert got.count(200) >= 2 and set(got) <= {200, 422}, got
    assert [x["id"] for x in api.get("/api/engine/v1/models", headers=h).json()["data"]] == ["auto", mod["public_id"]]
    r = api.post("/api/engine/v1/chat/completions", headers=h, json={"messages": [{"role": "user", "content": "Zxqv wobble 7 kumquat"}]})
    assert r.status_code == 422 and r.json()["error"]["type"] == "needs_human_review"
    assert other.post("/api/engine/play", json={"text": "refund invoice"}).json()["route"] == "review"

    call = c.get("/api/engine/calls?only=review").json()["calls"][0]
    assert c.post(f"/api/engine/calls/{call['id']}", json={"answer": "records"}).json()["review"] == "corrected"
    with auth.SessionLocal() as db:
        ex = db.scalar(select(m.Example).where(m.Example.org_key == key, m.Example.origin == "correction"))
        assert ex.verified and m.unseal(ex.sealed)["y"] == "records" and "kumquat" not in ex.sealed
    assert c.post(f"/api/engine/workloads/{w['id']}/rollback").status_code == 409                  # only one version so far
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/engine/models/{mod['id']}/download").content))
    assert {n.split("/")[1] for n in z.namelist()} >= {"model.joblib", "meta.json", "mlcore.py", "README.txt"}
    with auth.SessionLocal() as db:                                                               # files that changed after testing are refused
        folder = db.get(m.Model, mod["id"]).folder
    open(folder + "/meta.json", "a").write(" ")
    assert c.post(f"/api/engine/models/{mod['id']}/deploy").status_code == 409
    assert c.post(f"/api/engine/workloads/{w['id']}/stop").status_code == 200
    kid = c.get("/api/engine/state").json()["keys"][0]["id"]
    c.delete(f"/api/engine/keys/{kid}")
    assert api.get("/api/engine/v1/models", headers=h).status_code == 401


@trains
def test_two_tasks_are_told_apart(org):
    c, *_ = org
    rows = _rows(120) + [{"input": f"{p} denied claim C-{i} for {i % 90 + 10} dollars", "output": json.dumps({"payer": p, "amount": i % 90 + 10})}
                         for i in range(100, 200) for p in [["Aetna", "Cigna", "Humana"][i % 3]]]
    assert _up(c, rows).json()["workloads"] == 2
    ws = c.get("/api/engine/state").json()["workloads"]
    assert {w["kind"] for w in ws} == {"classification", "extraction"}
    ids = {w["id"] for w in ws}
    c.post("/api/engine/discover")
    assert {w["id"] for w in c.get("/api/engine/state").json()["workloads"]} == ids                # grouping again keeps the same workloads
