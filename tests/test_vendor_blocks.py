"""athenahealth doesn't allow browser add-ons on its screens (vendor_blocks.py): no browser tool of ours starts there, on the
server or in either extension, including on athena's Preview test site and for clinics and browsers set up before the rule.
The API connection (athenahealth.py) is not affected."""
import datetime as dt
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

import vendor_blocks as vb

ROOT = Path(__file__).resolve().parent.parent
ATHENA = ["athenanet.athenahealth.com", "https://preview.athenahealth.com/1959/1/main.esp?x=1", "ATHENANET.athenahealth.com:443/a",
          "https://x@athenanet.athenahealth.com/", "login.athenaone.example", "athenanet.example.org"]
FINE = ["127.0.0.1", "app.althais.com", "ehr.example.org/athenahealth", "https://ehr.example.org/?next=athenanet.athenahealth.com", "", "app.kareo.com",
        "https://ehr.example.org/a@athenahealth"]
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def _node(js: str) -> dict:
    r = subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


@pytest.fixture
def org(monkeypatch):
    o = "org_vb_" + uuid.uuid4().hex[:8]
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", o)
    return o


def _db(org):
    import agent_loop as al
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def test_the_rule_looks_at_the_host_only():
    assert all(vb.blocked(a) == "athenahealth" for a in ATHENA), [a for a in ATHENA if not vb.blocked(a)]
    assert not any(vb.blocked(a) for a in FINE), [a for a in FINE if vb.blocked(a)]
    assert vb.blocked(None) == ""


# ── server ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("host", ["athenanet.athenahealth.com", "https://preview.athenahealth.com/1/"])
def test_a_clinic_cannot_add_athena_to_its_sites(org, host):
    from clinic_program import guide
    from opsintel import observe as ob
    with _db(org) as db:
        with pytest.raises(ob.PolicyError, match="doesn't allow browser add-ons"):
            ob.update_policy(db, org, {"sites": [{"match": "ehr.example.org", "app": "EHR"}, {"match": host, "app": "athena"}]}, "a@x.test")
        with pytest.raises(guide.GuideError, match="doesn't allow browser add-ons"):
            guide.set_sites(db, org, "a@x.test", [{"match": host, "app": "athena"}])
        assert ob.sites_of(ob.policy(db, org)) == []


def test_a_list_saved_before_the_rule_no_longer_counts(org):
    from opsintel import models as m, observe as ob
    with _db(org) as db:
        p = ob.policy(db, org)
        p.sites = json.dumps([{"match": "athenanet.athenahealth.com", "app": "athena"}, {"match": "ehr.example.org", "app": "EHR"}])
        db.flush()
        assert [s["match"] for s in ob.sites_of(p)] == ["ehr.example.org"]
        assert ob.site_for(p, "athenanet.athenahealth.com", "/") is None
        e = m.OpsObsEnrollment(org_key=org, pid="emp-1", status="active")
        assert "athena" not in json.dumps(ob.device_state(p, e))                     # what a browser is told to watch
        ev = {"event_id": uuid.uuid4().hex, "ts": dt.datetime.now(dt.timezone.utc).isoformat(), "action": "page_view", "session_id": "s" * 12}
        cap = {k: True for k in ob.capture_of(p)}
        action = next(a for a in ob.ACTIONS if cap.get(ob.NEEDS[a]))
        ok, why = ob.clean(dict(ev, action=action, url="https://ehr.example.org/schedule"), p, cap)
        assert ok, why
        for u in ("https://athenanet.athenahealth.com/1/schedule", "https://preview.athenahealth.com/1/schedule"):
            assert ob.clean(dict(ev, action=action, url=u), p, cap) == (None, "vendor_blocked")


def test_record_and_repeat_is_refused_and_no_permission_can_be_recorded(org):
    from clinic_program import observation, recorder, recorder_eval as rev
    with _db(org) as db:
        observation.start(db, org, "a@x.test")
        observation.record_consent(db, org, "a@x.test", "Pat Manager", "Manager", dt.date.today().isoformat(), "binder")
        db.add(recorder.VendorPermission(org_key=org, vendor="athenahealth", document="an old letter", granted_by="a@x.test"))      # from before the rule
        db.flush()
        for host in ("athenanet.athenahealth.com", "preview.athenahealth.com"):
            assert not recorder.vendor_allowed(db, org, host)[0] and not recorder.is_test_host(host)
            with pytest.raises(recorder.RecorderError, match="doesn't allow browser add-ons"):
                recorder.save(db, org, "Prior auth", host, "a" * 16, rev.recording_steps())
        with pytest.raises(recorder.RecorderError, match="doesn't allow browser add-ons"):
            recorder.record_permission(db, org, "athenahealth", "a letter", "a@x.test")
        assert not db.scalars(select(recorder.Recording).where(recorder.Recording.org_key == org)).all()


def test_the_older_recorder_cannot_be_built_for_athena():
    from observer import build
    pol = json.loads((ROOT / "observer" / "policies" / "synthetic.json").read_text())
    build.check(pol, dev=True)
    with pytest.raises(build.PolicyError, match="doesn't allow browser add-ons"):
        build.check(dict(pol, domains=[{"host": "athenanet.athenahealth.com", "app": "ehr"}]), dev=True)


def test_build_still_runs_as_a_script(tmp_path):
    import sys
    r = subprocess.run([sys.executable, "observer/build.py", "observer/policies/synthetic.json", str(tmp_path / "o"), "--dev"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_autofill_refuses_an_athena_page():
    import autofill
    f = {"dob": {"tag": "input", "id": "dob"}}
    assert autofill.clean_profile({"host": "ehr.example.org", "fields": f})["fields"]
    with pytest.raises(ValueError, match="doesn't allow browser add-ons"):
        autofill.clean_profile({"host": "athenanet.athenahealth.com", "fields": f})
    from tests.test_autofill import _client
    c = _client(org="Vendor Block Clinic", email="vb-biller@example.com")
    sets = c.get("/api/autofill/records").json()["sets"]
    if sets:
        ok = c.get("/api/autofill/record", params={"set": sets[0]["id"], "index": 0, "host": "ehr.example.org"})
        no = c.get("/api/autofill/record", params={"set": sets[0]["id"], "index": 0, "host": "athenanet.athenahealth.com"})
        assert ok.status_code == 200 and no.status_code == 403 and "values" not in no.json()
    r = c.post("/api/autofill/capture", json={"host": "preview.athenahealth.com", "values": {"dob": "1980-01-01"}})
    assert r.status_code == 403


def test_the_api_connection_is_not_affected():
    import athenahealth
    assert "athenahealth.com" in (ROOT / "athenahealth.py").read_text() and "vendor_blocks" not in (ROOT / "athenahealth.py").read_text()
    assert athenahealth


def test_the_landing_page_shows_no_athena_logo():
    assert "athena" not in (ROOT / "templates" / "landing.html").read_text().lower()


# ── both extensions ─────────────────────────────────────────────────────────────────────────────────────────────

def test_both_extensions_carry_the_same_words():
    words = sorted(w for ws in vb.BLOCKED.values() for w in ws)
    for f, name in (("extension-observe/src/redact.ts", "ALTHAIS_BLOCKED: string[]"), ("extension-observe/redact.js", "ALTHAIS_BLOCKED"), ("extension/shared.js", "BLOCKED")):
        hit = re.search(r"const " + re.escape(name) + r" = (\[[^\]]*\]);", (ROOT / f).read_text())
        assert hit and sorted(json.loads(hit.group(1))) == words, f


# A pretend Chrome: athena was approved and allowed before the rule. Everything the add-on asks Chrome to do is kept.
CHROME = """
const log = { scripts: [], removed: [], injected: [], messages: [], fetched: [] };
const heard = {};                         // what the add-on listens for, so a test can say "Chrome just started"
const ev = (k) => ({ addListener(f) { (heard[k] = heard[k] || []).push(f); } });
const store = %s;
let origins = ["https://athenanet.athenahealth.com/*", "https://preview.athenahealth.com/*", "https://ehr.example.org/*"];
const URLS = { 1: "https://athenanet.athenahealth.com/1/claim", 2: "https://ehr.example.org/claim" };
const area = { get: (k, cb) => { const v = JSON.parse(JSON.stringify(store)); if (cb) { cb(v); return; } return Promise.resolve(v); },
  set: (o, cb) => { Object.assign(store, o); if (cb) cb(); return Promise.resolve(); }, remove: async () => {} };
const deep = (o) => new Proxy(o, { get: (t, k) => k in t ? t[k] : (/^on[A-Z]/.test(String(k)) ? ev(k) : typeof k === "string" ? (() => Promise.resolve()) : undefined) });
globalThis.self = globalThis;
globalThis.fetch = async (u) => { log.fetched.push(String(u)); throw new Error("offline"); };   // so it works from the list it saved before
globalThis.chrome = deep({
  runtime: deep({ id: "x", getManifest: () => ({ host_permissions: [], version: "0" }), getURL: (x) => x, sendMessage: async () => {} }),
  storage: deep({ local: area, session: area, sync: area, managed: area }),
  permissions: deep({ getAll: async () => ({ origins: [...origins] }), contains: async (q) => (q.origins || []).every((o) => origins.includes(o) || origins.includes(o.replace("http:", "https:"))),
    remove: async (q) => { log.removed.push(...q.origins); origins = origins.filter((o) => !q.origins.includes(o)); return true; } }),
  scripting: deep({ registerContentScripts: async (l) => { log.scripts.push(...l.flatMap((x) => x.matches)); }, getRegisteredContentScripts: async () => [],
    unregisterContentScripts: async () => {}, executeScript: async (q) => { log.injected.push(q.target.tabId); return []; } }),
  tabs: deep({ get: async (id) => ({ id, url: URLS[id] }), query: async () => Object.keys(URLS).map((id) => ({ id: +id, url: URLS[id] })),
    sendMessage: async (id) => { log.messages.push(id); return null; } }),
  webNavigation: deep({ getAllFrames: async ({ tabId }) => [{ frameId: 0, url: URLS[tabId] }] }),
  action: deep({}), alarms: deep({}), idle: deep({}), sidePanel: deep({}), commands: deep({}), windows: deep({}) });
const fs = require("fs"), vm = require("vm");
const load = (f, more) => vm.runInThisContext(fs.readFileSync(f, "utf8") + (more || ""), { filename: f });
"""


@needs_node
def test_the_observer_addon_drops_athena_even_if_it_was_approved():
    state = {"observing": True, "pid": "emp-1", "agent": True, "policy": {"healthcare_mode": True, "capture": {"tabs": True}, "retention_days": 30,
             "sites": [{"match": "athenanet.athenahealth.com", "app": "athena"}, {"match": "ehr.example.org", "app": "EHR"}]}}
    out = _node(CHROME % json.dumps({"token": "t", "server": "https://app.althais.com", "state": state, "queue": []}) + """
globalThis.importScripts = (...fs_) => fs_.forEach((f) => load("extension-observe/" + f));
load("extension-observe/background.js");
(heard.onStartup || []).forEach((f) => f());
const R = globalThis.AlthaisRedact, sites = store.state.policy.sites;
setTimeout(() => { console.log(JSON.stringify({ log, athena: R.siteFor(sites, "https://athenanet.athenahealth.com/1"), ehr: !!R.siteFor(sites, "https://ehr.example.org/1"),
  preview: R.blocked("preview.athenahealth.com"), path: R.blocked("ehr.example.org/athenahealth") })); process.exit(0); }, 700);
""")
    assert out["athena"] is None and out["ehr"] and out["preview"] and not out["path"]
    assert sorted(out["log"]["removed"]) == ["https://athenanet.athenahealth.com/*", "https://preview.athenahealth.com/*"]
    assert out["log"]["scripts"] and all("ehr.example.org" in x for x in out["log"]["scripts"]), out["log"]["scripts"]


@needs_node
def test_the_claim_check_addon_drops_athena_even_if_it_was_allowed():
    out = _node(CHROME % json.dumps({"token": "t", "server": "https://app.althais.com", "overlay": True}) + """
globalThis.importScripts = (f) => load("extension/" + f);
load("extension/background.js");
(async () => {
  await syncScripts(); await injectOpenTabs();
  await run(1); const quiet = !log.messages.includes(1);
  await run(2);
  let said = ""; try { await afRead(1); } catch (e) { said = e.message; }
  console.log(JSON.stringify({ log, quiet, reads: log.messages.includes(2), said })); process.exit(0);
})();
""")
    assert sorted(out["log"]["removed"]) == ["https://athenanet.athenahealth.com/*", "https://preview.athenahealth.com/*"]
    assert not any("athena" in x for x in out["log"]["scripts"]) and any("ehr.example.org" in x for x in out["log"]["scripts"])
    assert 1 not in out["log"]["injected"] and 2 in out["log"]["injected"]
    assert out["quiet"] and out["reads"] and "doesn't allow browser add-ons" in out["said"]


@needs_node
def test_the_claim_check_page_script_stops_at_once_on_athena():
    out = _node("""
const fs = require("fs"), vm = require("vm");
const ran = (host) => { let touched = false; const g = { location: { host, href: "https://" + host + "/" }, console, setTimeout, clearTimeout };
  g.window = g; g.self = g; g.top = g; g.globalThis = g;
  g.chrome = { runtime: { id: "x" }, storage: { local: { get() { touched = true; throw new Error("stop here"); } } } };
  vm.createContext(g); vm.runInContext(fs.readFileSync("extension/shared.js", "utf8"), g);
  try { vm.runInContext(fs.readFileSync("extension/content.js", "utf8"), g); } catch (e) {}
  return touched; };
console.log(JSON.stringify({ athena: ran("athenanet.athenahealth.com"), ehr: ran("ehr.example.org") }));
""")
    assert out == {"athena": False, "ehr": True}
