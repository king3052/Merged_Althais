"""Home's figures, Operations, Library, one agent, and a person's own conversations (opsintel/tabs.py, opsintel/chat.py): every number comes
from rows the work wrote, nothing recorded shows as nothing, and no organization or person sees another's."""
import datetime as dt
import json
import uuid

import pytest

import agent_loop as al
from clinic_program import openemr
from opsintel import models as m
from tests.test_agent_loop import _client, _org
from tests.test_agent_rollout_ui import server  # noqa: F401
from tests.test_one_app_ui import _clinic, _open


@pytest.fixture()
def two(monkeypatch):
    monkeypatch.setenv("OPS_CHAT_MODEL", "off")
    tag = uuid.uuid4().hex[:6]
    a, o = f"a-{tag}@example.test", f"o-{tag}@example.test"
    admin = _client(a, f"Tabs {tag}", "admin")
    return {"admin": admin, "biller": _client(f"b-{tag}@example.test", f"Tabs {tag}", "biller"), "desk": _client(f"d-{tag}@example.test", f"Tabs {tag}", "front_desk"),
            "other": _client(o, f"Other {tag}", "admin"), "org": _org(a), "emails": (a, f"b-{tag}@example.test")}


def _jobs(org):
    """Two finished checks (60 s), one handed to a person, one running half way, one waiting for a yes; one more finished 40 hours ago."""
    from modelengine import models as me
    now = m.now()
    with al.tenant(org) as db:
        n = len(openemr.INSURANCE["steps"])
        for i, (st, hours, step) in enumerate([("done", 1, n), ("done", 2, n), ("stopped", 3, 5), ("running", 0, n // 2), ("waiting", 0, 0), ("done", 40, n)]):
            t = now - dt.timedelta(hours=hours)
            log = [{"n": k + 1, "outcome": "ok", "at": (t - dt.timedelta(seconds=60 - 60 * k / max(1, step - 1))).isoformat() + "Z"} for k in range(step)]
            db.add(openemr.EhrJob(org_key=org, finding_id=1, claim_id=str(i), workflow=openemr.INSURANCE["id"], visit=f"Visit {i}", status=st, step=step, log=json.dumps(log),
                                  escalation="The payer says this coverage has ended." if st == "stopped" else "", created_at=t, updated_at=t))
        db.add(me.Call(org_key=org, route="specialized", ms=20, cost=.01, created_at=now - dt.timedelta(minutes=5)))
        db.add(me.Call(org_key=org, route="error", ms=40, cost=None, created_at=now - dt.timedelta(minutes=6)))
        db.commit()


def test_nothing_recorded_shows_as_nothing(two):
    p = two["admin"].get("/api/ops/pulse").json()
    assert p["actions"] == 0 and p["success"] is None and p["p50"] is None and p["cost"] is None and p["change"] == {"actions": None, "p50": None, "cost": None, "success": None}
    assert len(p["points"]) == 30 and all(x["actions"] == 0 and x["success"] is None for x in p["points"]) and p["activity"] == []
    o = two["admin"].get("/api/ops/operations").json()
    assert o["tiles"] == {"running": 0, "done": 0, "failed": 0, "avg": None, "change": {"done": None, "failed": None, "avg": None}}
    assert o["running"] == o["executions"] == [] and next(h for h in o["health"] if h["name"] == "Live models")["ok"] is None


def test_the_numbers_are_the_rows(two):
    _jobs(two["org"])
    o = two["biller"].get("/api/ops/operations?hours=24").json()
    assert (o["tiles"]["running"], o["tiles"]["done"], o["tiles"]["failed"]) == (1, 3, 1)                      # two checks and one call; one failed call
    assert o["tiles"]["change"]["done"] == 200.0                                                             # one the day before
    assert o["running"][0]["progress"] == pytest.approx(.5, abs=.05) and [r["status"] for r in o["waiting"]] == ["approval"]
    q = next(x for x in o["queues"] if x["name"] == "Agent work in the EHR")
    assert (q["pending"], q["approval"], q["running"]) == (0, 1, 1)
    assert {a["title"] for a in o["alerts"]} >= {"Handed to a person", "1 model call failed"}
    p = two["biller"].get("/api/ops/pulse?hours=24").json()
    assert p["actions"] == 5 and p["success"] == 60.0 and p["cost"] == pytest.approx(.01) and sum(x["actions"] for x in p["points"]) == 5
    agent = next(a for a in p["agents"] if a["key"] == "insurance_check")
    assert agent["runs"] == 4 and agent["p50"] == pytest.approx(60, abs=1)
    assert two["biller"].get("/api/ops/pulse?hours=5").json()["hours"] == 720                                # only the offered ranges
    assert two["other"].get("/api/ops/pulse").json()["actions"] == 0 and two["other"].get("/api/ops/operations").json()["executions"] == []
    for u in ("pulse", "operations", "library", "agent-view/insurance_check"):
        assert two["desk"].get("/api/ops/" + u).status_code == 403, u


def test_one_agent(two):
    from clinic_program import agent_status
    _jobs(two["org"])
    for a in agent_status.AGENTS:
        v = two["admin"].get(f"/api/ops/agent-view/{a[0]}")
        assert v.status_code == 200 and v.json()["flow"]["trigger"] and v.json()["flow"]["end"], a[0]
    v = two["admin"].get("/api/ops/agent-view/insurance_check").json()
    assert len(v["runs"]) == 5 and len(v["waiting"]) == 1 and v["traces"] and len(v["steps"]) == len(openemr.INSURANCE["steps"])
    assert two["admin"].put("/api/program/registry/insurance_check", json={"status": "disabled"}).status_code == 200
    v = two["admin"].get("/api/ops/agent-view/insurance_check").json()
    assert v["registry"]["status"] == "disabled" and v["versions"][0]["what"] == "Turned off"
    assert two["admin"].get("/api/ops/agent-view/nope").status_code == 404


def test_the_library_is_shared_inside_one_organization(two):
    a, b, o = two["admin"], two["biller"], two["other"]
    i = b.post("/api/ops/library", json={"name": "Denials last week", "category": "Billing", "text": "What did payers refuse last week?"}).json()["id"]
    mine = a.post("/api/ops/library", json={"name": "Admin's", "text": "Hi"}).json()["id"]
    assert b.post("/api/ops/library", json={"name": "", "text": "x"}).status_code == 400
    row = next(x for x in a.get("/api/ops/library").json()["items"] if x.get("item") == i)
    assert (row["type"], row["category"], row["owner"], row["yours"]) == ("Prompt", "Billing", two["emails"][1], True)
    assert b.put(f"/api/ops/library/{mine}", json={"name": "No", "text": "No"}).status_code == 403 and b.delete(f"/api/ops/library/{mine}").status_code == 403
    assert not any(x.get("item") for x in o.get("/api/ops/library").json()["items"])
    assert o.put(f"/api/ops/library/{i}", json={"name": "x", "text": "x"}).status_code == 404 and o.delete(f"/api/ops/library/{i}").status_code == 404
    assert a.put(f"/api/ops/library/{i}", json={"name": "Renamed", "text": "x"}).status_code == 200 and b.delete(f"/api/ops/library/{i}").status_code == 200
    with al.tenant(two["org"]) as db:
        assert "Admin's" not in db.query(m.OpsLibraryItem).filter_by(org_key=two["org"]).one().sealed           # kept encrypted


def test_the_network_is_the_records(two):
    from modelengine import models as me
    org, tag = two["org"], uuid.uuid4().hex[:6]
    _jobs(org)
    with al.tenant(org) as db:
        src = me.Source(org_key=org, sealed=me.seal({"name": f"notes-{tag}.csv"}), counts="{}")
        w = me.Workload(org_key=org, sealed=me.seal({"name": f"Refusals {tag}"}), kind="classification")
        db.add_all([src, w])
        db.flush()
        for i in range(3):
            db.add(me.Example(org_key=org, workload_id=w.id, source_id=src.id, sealed=me.seal({"input": str(i), "output": "a"}), status="ok", digest=f"{tag}{i}"))
        db.add(m.OpsConnector(org_key=org, name=f"Billing {tag}", kind="database", industry="healthcare", health="failing"))
        db.commit()
        wid, sid = w.id, src.id
    n = two["biller"].get("/api/ops/network").json()
    by, ids = {x["id"]: x for x in n["nodes"]}, [x["id"] for x in n["nodes"]]
    assert len(ids) == len(set(ids)) and all(l["a"] in by and l["b"] in by and by[l["a"]]["col"] < by[l["b"]]["col"] for l in n["links"])
    assert by[f"data-{wid}"]["sub"] == "3 examples" and by[f"file-{sid}"]["name"] == f"notes-{tag}.csv"
    assert [(l["n"], l["live"]) for l in n["links"] if l["a"] == f"file-{sid}"] == [(3, True)]
    assert (by[f"sys-billing-{tag}"]["status"], by[f"sys-billing-{tag}"]["live"]) == ("Needs attention", False)
    assert next(l["n"] for l in n["links"] if l["a"] == "agent-insurance_check" and l["b"] == "team") == 4 and "programs" not in by
    with al.tenant(org) as db:                                                                               # work in progress shows until it ends
        db.query(openemr.EhrJob).filter_by(org_key=org, status="running").update({"status": "done"})
        db.commit()
    assert next(a["runs"] for a in n["actions"] if a["name"] == "Check insurance before a visit") == 3
    assert all(a["runs"] == 0 for a in two["other"].get("/api/ops/network").json()["actions"])
    assert two["admin"].put("/api/program/registry/insurance_check", json={"status": "disabled"}).status_code == 200
    n = two["admin"].get("/api/ops/network").json()                                                          # an agent that is off has no working link
    assert not any(l["live"] for l in n["links"] if "agent-insurance_check" in (l["a"], l["b"]))
    assert tag not in two["other"].get("/api/ops/network").text and two["desk"].get("/api/ops/network").status_code == 403


def test_a_conversation_belongs_to_the_person_who_started_it(two):
    a, b, t = two["admin"], two["biller"], "discovery~abc123def4"
    r = a.post(f"/api/ops/chat/{t}", json={"text": "What problems have you discovered?"})
    assert r.status_code == 200
    c = a.get("/api/ops/chat").json()["conversations"]
    assert [x["title"] for x in c if x["id"] == t] == ["What problems have you discovered?"]
    assert a.put(f"/api/ops/chat/{t}", json={"title": "Where time goes"}).status_code == 200
    mid = a.get(f"/api/ops/chat/{t}").json()["messages"][-1]["id"]
    assert a.post(f"/api/ops/chat/{t}/mark", json={"id": mid, "mark": "up"}).status_code == 200 and a.post(f"/api/ops/chat/{t}/mark", json={"id": mid, "mark": "x"}).status_code == 404
    assert a.get(f"/api/ops/chat/{t}").json()["messages"][-1]["mark"] == "up" and any(x["title"] == "Where time goes" for x in a.get("/api/ops/chat").json()["conversations"])
    for other in (b, two["other"]):
        assert not any(x["id"] == t for x in other.get("/api/ops/chat").json()["conversations"]) and other.get(f"/api/ops/chat/{t}").json()["messages"] == []
        assert other.put(f"/api/ops/chat/{t}", json={"title": "x"}).status_code == 404 and other.delete(f"/api/ops/chat/{t}").status_code == 404
        assert other.post(f"/api/ops/chat/{t}/mark", json={"id": mid, "mark": "down"}).status_code == 404
    assert a.delete("/api/ops/chat/discovery").status_code == 404                                            # an agent's own thread isn't theirs to delete
    assert a.delete(f"/api/ops/chat/{t}").status_code == 200 and not any(x["id"] == t for x in a.get("/api/ops/chat").json()["conversations"])
    assert a.get("/api/ops/chat/discovery~BAD!").status_code == 404 and a.get("/api/ops/chat/nobody~abc123def4").status_code == 404


def test_the_pages_work_in_a_browser(server, monkeypatch):  # noqa: F811
    from playwright.sync_api import expect, sync_playwright
    monkeypatch.setenv("OPS_CHAT_MODEL", "off")
    tag, name, c = _clinic(monkeypatch)
    org = _org(f"a-{tag}@example.test")
    _jobs(org)
    with sync_playwright() as p:
        b, pg, errors = _open(p, server, c, 1440, 900)
        pg.goto(server + "/ops")
        expect(pg.locator(".tp-nums b").first).to_have_text("6")
        assert pg.locator("#tp-plot path.tp-l").count() == 2 and pg.get_by_text("Waiting for you").count() == 1
        assert pg.get_by_text("Start setup").count() == 0 and pg.locator("#view .crumb").count() == 0
        for w, h in ((1440, 900), (1280, 720), (1100, 700)):                          # Home is one page: nothing below the window
            pg.set_viewport_size({"width": w, "height": h})
            pg.wait_for_timeout(300)
            assert pg.evaluate("(m => m.scrollHeight - m.clientHeight)(document.querySelector('.main'))") == 0, (w, h)
            assert pg.locator("#tp-htab tbody tr:visible").count() >= 2 and pg.locator("#tp-plot svg").bounding_box()["height"] >= 110
        pg.set_viewport_size({"width": 1440, "height": 900})
        pg.locator(".tp-chart .tp-seg button", has_text="24h").click()
        expect(pg.locator(".tp-nums b").first).to_have_text("5")
        pg.locator("#nav a[href='#operations']").click()
        expect(pg.locator(".tp-tile b").first).to_have_text("1")
        pg.get_by_role("button", name="Executions").click()
        pg.locator("#op-q").fill("Visit 2")
        expect(pg.locator("#op-ex tbody tr")).to_have_count(1)
        assert "Handed over" in pg.locator("#op-ex").inner_text()
        pg.locator("#nav a[href='#connections']").click()
        pg.locator("#cn-q").fill("postgres")
        expect(pg.locator("#cn-l tbody tr")).to_have_count(1)
        pg.locator("#cn-l tbody tr").click()
        expect(pg.locator("#tp-insp h2")).to_have_text("PostgreSQL")
        for key, table in (("environments", "#en-l tbody tr"), ("datasets", "#ds-l"), ("network", "#nv-l tbody tr"), ("connections", "#cn-l tbody tr"), ("library", "#lb-l tbody tr")):
            pg.locator(f"#nav a[href='#{key}']").click()                              # each page fills the window and stays inside it
            pg.locator(table).first.wait_for()
            for w, h in ((1440, 900), (1280, 720), (1100, 700)):
                pg.set_viewport_size({"width": w, "height": h})
                pg.wait_for_timeout(250)
                assert pg.evaluate("(m => [m.scrollHeight - m.clientHeight, m.scrollWidth - m.clientWidth])(document.querySelector('.main'))") == [0, 0], (key, w, h)
                assert h - 40 < pg.evaluate("document.querySelector('.tp-sp2').getBoundingClientRect().bottom") <= h, (key, w, h)
                assert pg.evaluate("(t => t.scrollWidth - t.clientWidth)(document.querySelector('.tp-fill .tp-w') || document.body)") <= 1, (key, w, h)
            pg.set_viewport_size({"width": 1440, "height": 900})
        pg.locator("#nav a[href='#environments']").click()
        pg.locator("#en-l tbody tr", has_text="Where models train and answer").click()
        expect(pg.locator("#tp-insp h2")).to_have_text("This server")
        pg.locator("#nav a[href='#network']").click()
        expect(pg.locator(".nv-n b")).to_have_text("6")
        pg.get_by_label("Time range").select_option("24")
        expect(pg.locator(".nv-n b")).to_have_text("5")
        assert pg.locator(".nv-a a:visible").count() >= 3 and pg.locator(".nv-q div", has_text="MCP").inner_text().endswith("Not built yet")
        pg.get_by_role("button", name="Actions", exact=True).click()
        assert "3 runs" in pg.locator("#nv-l tbody tr", has_text="Check insurance before a visit").inner_text()
        pg.locator(".nv-r button", has_text="View all").click()
        pg.locator("#nv-q").fill("Visit 2")
        expect(pg.locator("#nv-l tbody tr")).to_have_count(1)
        pg.get_by_role("button", name="Access", exact=True).click()
        pg.get_by_text("What agents may do").wait_for()
        pg.get_by_role("button", name="Map", exact=True).click()
        pg.locator(".tp-nn", has_text="Insurance check").click()
        expect(pg.locator("#tp-insp h2")).to_have_text("Insurance check")
        assert pg.locator("#tp-insp h3", has_text="Gives to (1)").count() == 1 and pg.locator(".tp-nt path.hot").count() >= 1
        pg.locator("#tp-insp .tp-nb button", has_text="Your team").click()
        expect(pg.locator("#tp-insp h2")).to_have_text("Your team")
        pg.locator("#nav a[href='#library']").click()
        pg.locator("summary", has_text="New resource").click()
        pg.locator(".tp-pop[open] button", has_text="Prompt").click()
        pg.locator("#lb-n").fill("Morning <b>check</b>")
        pg.locator("#lb-x").fill("What do you need from me?")
        pg.get_by_role("button", name="Save", exact=True).click()
        row = pg.locator("#lb-l tbody tr", has_text="Morning <b>check</b>")
        row.wait_for()
        row.locator("summary").click()
        row.get_by_role("button", name="Use", exact=True).click()
        expect(pg.locator(".ak-comp textarea")).to_have_value("What do you need from me?")
        pg.keyboard.press("Enter")
        pg.locator(".ak-file").wait_for()
        assert pg.locator(".ak-c.on b").inner_text() == "What do you need from me?" and "~" in pg.url
        pg.locator("#nav a[href='#employees']").click()
        pg.locator(".tp-as a", has_text="Insurance check").click()
        pg.locator(".tp-ah2 h2", has_text="Insurance check").wait_for()
        for w, h in ((1440, 900), (1280, 720), (1100, 700)):                          # the whole page is in the window, diagram included
            pg.set_viewport_size({"width": w, "height": h})
            pg.wait_for_timeout(300)
            assert pg.evaluate("(m => m.scrollHeight - m.clientHeight)(document.querySelector('.main'))") == 0, (w, h)
            assert pg.evaluate("(c => c.scrollHeight <= c.clientHeight + 1)(document.querySelector('.tp-cv'))"), (w, h)
        pg.get_by_role("button", name="Turn off").click()
        pg.locator(".tp-kv", has_text="Turned off").wait_for()
        pg.get_by_role("button", name="Turn on", exact=True).click()
        pg.locator(".tp-kv", has_text="A person approves").wait_for()
        pg.get_by_role("button", name="Traces").click()
        assert pg.locator(".tp-tr").count() >= 3
        assert not errors, errors
        b.close()
