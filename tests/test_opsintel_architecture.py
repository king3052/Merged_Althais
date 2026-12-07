"""The Intelligence Architecture view: seven layers built from the org's own rows, every node placed in a layer, every
edge between nodes that exist, its own nodes with a panel, and capabilities that aren't there drawn as not there."""
from tests.test_opsintel_api import _client


def _arch_clinic():
    admin = _client("arch-admin@example.test", "Arch Synthetic Clinic", "admin")
    other = _client("arch-other@example.test", "Arch Other Clinic", "admin")
    assert admin.post("/api/ops/demo/healthcare").status_code == 200
    assert admin.post("/api/ops/discover").status_code == 200
    return admin, other


def test_architecture_layers_and_panels():
    admin, other = _arch_clinic()
    d = admin.get("/api/ops/views/architecture?industry=healthcare").json()
    assert [b["title"] for b in d["bands"]] == ["Connected systems", "Organizational intelligence", "Opportunity discovery", "Model intelligence",
                                               "Intelligent execution", "Governance & oversight", "Continuous optimization"]
    ids = {n["id"] for n in d["nodes"]}
    assert {n["band"] for n in d["nodes"]} == set(range(7))
    assert all(e["source"] in ids and e["target"] in ids for e in d["edges"])
    assert all("_info" not in n for n in d["nodes"])

    # layer 1: the demo connector, its kinds of system, and the kinds nobody connected shown as not connected
    assert any(i.startswith("sys:") for i in ids)
    src = {n["id"]: n for n in d["nodes"] if n["id"].startswith("arch:src:")}
    assert src["arch:src:claims"]["badges"][0]["text"] == "connected"
    assert src["arch:src:clearinghouse"]["status"] == "available"
    sys_id = next(i for i in ids if i.startswith("sys:"))
    sp = admin.get(f"/api/ops/node?industry=healthcare&id={sys_id}").json()
    assert [s["title"] for s in sp["sections"]] == ["Synchronization", "Permissions", "Capabilities"]

    # layer 3: findings ranked, each with its priority factors
    finds = [n for n in d["nodes"] if n["id"].startswith("find:")]
    assert finds and finds[0]["badges"][0]["text"] == "#1"
    fp = admin.get(f"/api/ops/node?industry=healthcare&id={finds[0]['id']}").json()
    rows = dict(fp["sections"][0]["rows"])
    assert rows["Rank"].startswith("#1 of") and "Feasibility" in rows and "Implementation cost" in rows
    assert {r[0] for r in fp["sections"][1]["rows"]} == {"Root cause", "Affected workflow", "Discovered"}

    # layer 4: both paths out of the gate; external catalogs aren't claimed as connected
    gate_out = {(e["target"], e["label"]) for e in d["edges"] if e["source"] == "arch:m:gate"}
    assert ("arch:m:select", "meets") in gate_out and ("arch:m:prop", "fails") in gate_out
    ext = admin.get("/api/ops/node?industry=healthcare&id=arch:m:ext").json()
    assert ext["title"] == "External model discovery" and "Not connected" in str(ext["sections"])

    # feedback loops close back into earlier layers
    assert {e["target"] for e in d["edges"] if e["kind"] == "loop"} == {"arch:disc", "arch:norm", "arch:m:data"}
    assert admin.get("/api/ops/card?industry=healthcare&id=arch:kg").json()["label"] == "Knowledge graph"

    # another organization sees nothing of this one
    o = other.get("/api/ops/views/architecture?industry=healthcare").json()
    assert o["nodes"] == []


def test_committed_snapshot_is_synthetic_and_read_only():
    import json
    import os
    import re
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "ops", "arch-snapshot.json")
    snap = json.load(open(path))
    text = json.dumps(snap)
    assert snap["captured_at"] and "healthcare" in snap["data"]
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)                       # no email addresses
    for ind, d in snap["data"].items():
        ids = {n["id"] for n in d["view"]["nodes"]}
        assert len(d["view"]["bands"]) == 7 and all(e["source"] in ids and e["target"] in ids for e in d["view"]["edges"])
        assert all(i in d["details"] for i in ids)                                 # every node on the canvas has its panel
        assert not any("finding_id" in x or "evidence" in x for x in d["details"].values())   # no decisions, no records
        assert all("synthetic" in (n.get("badges") and str(n["badges"]) or "synthetic") for n in d["view"]["nodes"] if n["id"].startswith("sys:"))
