"""The Models chat: messages are understood by fixed rules, and every step it reports is a real call into the engine. Training is real; nothing
outside is called (a socket to anywhere but this machine fails the test)."""
import base64
import csv
import io
import json
import re
import zipfile

import pytest
from sqlalchemy import select

import agent_loop as al
import auth
import deid
from modelengine import providers, runner, samples, studio
from modelengine import models as m
from tests.test_agent_loop import _client
from tests.test_model_engine import org, trains  # noqa: F401


@pytest.fixture(autouse=True)
def nothing_outside(monkeypatch):
    def no(*a, **k):
        raise AssertionError("an outside AI was called")
    monkeypatch.setattr(providers, "call", no)


def _csv(rows):
    f = io.StringIO()
    w = csv.DictWriter(f, list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return f.getvalue().encode()


def _send(c, text="", sid=0, files=(), code=200, **more):
    r = c.post("/api/engine/studio", data={"session": sid, "text": text, **({"may_train": "yes"} if files else {}), **more}, files=[("files", (n, b, "text/csv")) for n, b in files])
    assert r.status_code == code, r.text
    return r.json()


def _build(c, d):
    while runner.run_one():
        pass
    return c.get(f"/api/engine/studio/{d['id']}").json()


def _said(d, last=1):
    return " ".join(b.get("text", "") for t in d["turns"][-last:] for b in t["blocks"])


def _blocks(d, kind):
    return [b for t in d["turns"] for b in t["blocks"] if b["t"] == kind]


@pytest.mark.parametrize("text,has,want", [
    ("Build a model that sorts refunds", False, "build"), ("Make this model more accurate.", True, "accurate"), ("Train a smaller version.", True, "smaller"),
    ("Use this additional dataset.", True, "data"), ("Show me where the model makes mistakes.", True, "mistakes"), ("Retrain the model.", True, "retrain"),
    ("Deploy this version.", True, "deploy"), ("deploy version 2", True, "deploy"), ("Export the model.", True, "export"), ("How accurate is it?", True, "results"),
    ("Take the model offline", True, "undeploy"), ("Fine-tune a language model on this data", True, "finetune"), ("retrain but don't deploy it", True, "retrain"), ("classify: my refund is late", True, "test"),
    ("Show me how to call the API", True, "api"), ("the weather is nice", True, ""), ("Why did rollouts fail on step 8?", True, "explain"), ("what happened?", False, "explain"), ("Why did it stop?", True, "explain")])
def test_what_a_message_means(text, has, want):
    assert studio.intent(text, has, False) == want


def test_what_a_message_asks_for():
    assert studio.options("at least 95% accuracy, within 30 minutes, on this server, and do not deploy it") == {"target": .95, "minutes": 30, "place": "local", "deploy": False}
    assert studio.options("Sort claims where 20% was paid") == {}


def test_finding_the_columns():
    rows = [{"id": str(n), "Message": f"please send order {n} back to the shop {n}", "Topic": ["refund", "delivery"][n % 2], "Priority": ["low", "high", "mid"][n % 3]} for n in range(90)]
    f = studio.fields(rows)
    assert (f["input"], f["output"], f["choose"]) == (["Message"], ["Topic"], [])
    assert studio.fields(rows, "predict the priority")["output"] == ["Priority"]
    odd = [{"a": r["Message"], "b": r["Topic"], "c": r["Priority"]} for r in rows]
    assert studio.fields(odd)["choose"] == ["b", "c"]                       # it asks, it doesn't guess
    inv = studio.fields([{k: v for k, v in r.items()} for r in samples.rows("invoices")])
    assert inv["input"] == ["text"] and set(inv["output"]) == {"vendor", "invoice_number", "total", "terms"} and inv["json"]
    with pytest.raises(ValueError, match="amounts"):
        studio.fields([{"text": f"a house with {n} rooms and a garden", "answer": str(n * 317.5)} for n in range(200)])


@pytest.mark.parametrize("key", list(samples.SAMPLES))
def test_samples_hold_nobody(key):
    rows = samples.rows(key)
    assert len(rows) >= 300 and len({r["text"] for r in rows}) == len(rows)
    for r in rows:
        s = deid.scrubber(*r.values())
        [s.scrub(v) for v in r.values()]
        assert not runner.PERSONAL & set(s.found), r


@trains
def test_from_a_sentence_to_a_model_in_use_and_every_follow_up(org):  # noqa: F811
    c, o, company, tag = org
    d = _send(c, "I need a model that sorts denied claims, at least 80% accurate, within 2 minutes")
    assert not d["runs"] and any(x.get("key") == "billing" for x in _blocks(d, "offer")[-1]["items"])      # it suggests sample data, and doesn't start on its own
    sid = d["id"]
    d = _send(c, sid=sid, sample="billing")
    assert d["running"] and [s["tool"] for s in _blocks(d, "steps")[-1]["items"]] == ["read_request", "inspect_dataset", "check_data", "plan_training", "start_training"]
    assert "already running" in _said(_send(c, "retrain the model", sid))
    d = _build(c, d)
    run, res = list(d["runs"].values())[0], _blocks(d, "result")[0]
    x = d["models"][str(res["model"])]
    assert run["status"] == "done" and run["report"]["log"] and x["active"] and d["active"] == x["id"] and x["metrics"]["accuracy"] >= .8 and run["config"]["target"] == .8 and run["config"]["minutes"] == 2
    assert f"{x['metrics']['accuracy']:.1%}" in _said(d)                      # the number it says is the one that was measured
    # the live connection gives the same run and ends
    ev = c.get(f"/api/engine/studio/{sid}/events").text
    assert json.loads(re.search(r"event: run\ndata: (.*)\n", ev).group(1))["id"] == run["id"] and ev.rstrip().endswith("event: end\ndata: {}")
    tr = list(c.get(f"/api/engine/studio/{sid}/runs/{run['id']}").json()["traces"].values())      # a classifier's steps are the setups it tried
    assert tr[0]["kind"] == "tries" and [f["step"] for f in tr[0]["frames"]] == list(range(1, len(tr[0]["frames"]) + 1)) and all(0 <= f["score"] <= 1 and f["params"] and f["probs"] for f in tr[0]["frames"])
    assert any(f.get("words") for f in tr[0]["frames"])
    # test it here: the real model answers
    t = _send(c, samples.SAMPLES["billing"]["try"], sid, mode="test")
    a = t["turns"][-1]
    assert a["blocks"][0]["o"] in d["known"] and t["live"] == a["blocks"][0]["o"] and a["blocks"][0]["ms"] > 0
    r = c.post(f"/api/engine/studio/{sid}/turns/{a['id']}", json={"answer": "eligibility"})
    assert r.status_code == 200 and r.json()["turns"][-1]["blocks"][0]["corrected"] == "eligibility"
    # mistakes come from validation rows, never the test
    d = _send(c, "Show me where the model makes mistakes.", sid)
    with auth.SessionLocal() as db:
        s = db.get(m.Studio, sid)
        assert s.org_key == o
        al.scope(db, o)
        mod = db.get(m.Model, x["id"])
        ids = [i for i, _, _ in m.unseal(mod.params)["misses"]]
        assert {e.split for e in db.scalars(select(m.Example).where(m.Example.id.in_(ids)))} <= {"val"}
    assert "validation examples" in _said(d)
    # a version made to be smaller is smaller, and is a real second build
    if x["what"].startswith("embedding"):
        d = _build(c, _send(c, "Train a smaller version but don't deploy it", sid))
        two = d["models"][str(_blocks(d, "result")[-1]["model"])]
        assert two["what"] == "word-pattern classifier" and two["id"] != x["id"] and d["active"] == x["id"] and d["opts"]["deploy"] is False
    # a question about a step is answered from what that training recorded
    d = _send(c, "Why did step 3 do worse?", sid)
    tb, run = _blocks(d, "table")[-1], c.get(f"/api/engine/studio/{sid}/runs/{max(map(int, d['runs']))}").json()
    kept = {(t["what"], f["step"]): f"{f['score']:.3f}" for t in run["traces"].values() for f in t["frames"]}
    assert "step 3" in _said(d) and "What changed from the step before" in _said(d) and tb["run"] == run["id"]
    assert tb["rows"] and all(kept[(w, int(n.split()[1]))] == v for n, w, v, _ in tb["rows"]) and any(q == "this step" for *_, q in tb["rows"])
    assert "wasn't recorded" in _said(_send(c, "What happened on step 999?", sid))
    assert "best was" in _said(_send(c, "Summarize this training", sid))
    d = _send(c, "how accurate is it?", sid)
    assert _blocks(d, "versions")
    d = _send(c, "Export the model", sid)
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/engine/models/{_blocks(d, 'export')[-1]['model']}/download").content))
    assert any(n.endswith("mlcore.py") for n in z.namelist())
    # programs reach it by name with a key
    from fastapi.testclient import TestClient
    import main
    key = c.post("/api/engine/keys", json={"name": "t"}).json()["key"]
    r = TestClient(main.app).post("/api/engine/v1/chat/completions", headers={"Authorization": "Bearer " + key}, json={"model": x["public_id"], "messages": [{"role": "user", "content": "the plan excludes the ultrasound"}]})
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] in d["known"] or r.status_code == 422
    d = _send(c, "Take the model offline", sid)
    assert d["active"] == 0
    assert "I didn't understand" in _said(_send(c, "the weather is nice", sid))
    # nobody else sees the conversation: not a colleague, not another company
    for other in (_client(f"z-{tag}@example.test", "Other " + tag, "admin"), _client(f"b-{tag}@example.test", company, "biller")):
        assert other.get(f"/api/engine/studio/{sid}").status_code == 404 and other.get(f"/api/engine/studio/{sid}/events").status_code == 404 and other.delete(f"/api/engine/studio/{sid}").status_code == 404
    assert c.delete(f"/api/engine/studio/{sid}").json()["ok"] and c.get(f"/api/engine/studio/{sid}").status_code == 404
    with auth.SessionLocal() as db:
        al.scope(db, o)
        assert not db.scalar(select(m.Turn.id).where(m.Turn.studio_id == sid)) and db.get(m.Model, x["id"]) is not None


@trains
def test_your_own_file_a_question_and_more_data(org):  # noqa: F811
    c = org[0]
    all_ = [{"a": r["text"], "b": r["label"], "c": ["north", "south", "west"][n % 3]} for n, r in enumerate(samples.rows("support"))]
    d = _send(c, "Sort these messages, 80% accuracy, within 2 minutes", files=[("m.csv", _csv(all_[:300]))])
    assert not d["runs"] and [x["label"] for x in _blocks(d, "offer")[-1]["items"]] == ["b", "c"]
    d = _send(c, "The answer is in b", d["id"])
    assert d["running"] and d["kind"] == "classification" and set(d["known"]) == {r["b"] for r in all_}
    sid = d["id"]
    assert "Wait for it" in _said(_send(c, "", sid, files=[("n.csv", _csv(all_[300:]))]))
    d = _build(c, d)
    first = list(d["runs"].values())[0]["report"]["dataset"]
    # data for another task is refused, and changes nothing
    assert "different task" in _said(_send(c, "", sid, files=[("inv.csv", _csv([dict(r) for r in samples.rows("invoices")][:80]))]))
    d = _send(c, "Use this additional dataset", sid, files=[("n.csv", _csv([{"a": r["a"], "b": r["b"]} for r in all_[300:]]))])
    assert d["running"]
    d = _build(c, d)
    second = list(d["runs"].values())[-1]["report"]["dataset"]
    assert second["train"] > first["train"] and second["version"] != first["version"] and "aren't directly comparable" in _said(d)


def test_who_may_and_what_is_refused(org, monkeypatch):  # noqa: F811
    a, _, name, tag = org
    b, v = _client(f"b-{tag}@example.test", name, "biller"), _client(f"v-{tag}@example.test", name, "viewer")
    assert v.get("/api/engine/studio").status_code == 403 and v.get("/models").status_code == 403
    assert "Only an admin" in _said(_send(b, sample="billing"))
    f = [("m.csv", _csv([{"text": "hello there friend", "label": "x"}]))]
    _send(b, files=f, code=403)
    assert a.post("/api/engine/studio", data={"text": "x"}, files=[("files", f[0])]).status_code == 400      # no statement that the data may be used
    d = _send(a, "Build a model that sorts these", files=f)
    assert "at least 60" in _said(d) and not d["runs"]
    assert "only build models that read text" in _said(_send(a, "Build a model that finds cats in photos"))
    d = _send(a, sample="contracts", place="cloud")
    assert "GPU cloud" in _said(d) and not d["runs"]                        # says why, doesn't quietly train somewhere else
    d = _send(a, sample="contracts", place="local")
    d = _send(a, "stop", d["id"])
    assert "Stopped" in _said(d) and not d["running"]
    # on a live server that hasn't been signed off, patient details are never stored
    monkeypatch.setattr(runner, "refuses", lambda found: bool(runner.PERSONAL & set(found)))
    r = a.post("/api/engine/studio", data={"text": "Build a model for John Smith, SSN 123-45-6789, phone 555-201-3344"})
    assert r.status_code == 400 and "patient information" in r.json()["error"]


@trains
def test_a_fine_tune_can_be_stepped_through(org):  # noqa: F811
    c, _, company, tag = org
    d = _send(c, "Build a model that extracts these, within 1 minutes, 50% accuracy", files=[("i.csv", _csv([dict(r) for r in samples.rows("invoices")][:90]))])
    d = _build(c, d)
    run = list(d["runs"].values())[0]
    assert run["status"] == "done", run["error"]
    assert all(isinstance(v, int) for v in run["report"]["trace"].values())   # the page asks for the rest when someone opens it
    t = c.get(f"/api/engine/studio/{d['id']}/runs/{run['id']}").json()
    tr = list(t["traces"].values())[0]
    f, last = tr["frames"][0], tr["frames"][-1]
    assert f["step"] == 0 and not any(f["moved"]) and set(base64.b64decode(f["grid"])) == {0} and len(base64.b64decode(f["grid"])) == 30 * 48 * 2            # nothing has moved before training
    assert last["step"] > 5 and all(v > 0 for v in last["moved"]) and len(set(base64.b64decode(last["grid"]))) > 50 and f["o"] != last["o"]
    assert [n for n, _ in tr["steps"]] == list(range(1, len(tr["steps"]) + 1)) and 0 < tr["trained"] < tr["weights"]
    assert last["read"] and all(str(i) in t["texts"] for i in last["read"])
    with auth.SessionLocal() as db:
        al.scope(db, org[1])
        assert db.get(m.Example, tr["val"]).split == "val" and all(db.get(m.Example, i).split == "train" for i in last["read"])
    assert c.get("/api/engine/studio").json()["sessions"][0]["runs"][0]["id"] == run["id"]
    other = _client(f"q-{tag}@example.test", "Other " + tag, "admin")
    assert other.get(f"/api/engine/studio/{d['id']}/runs/{run['id']}").status_code == 404
