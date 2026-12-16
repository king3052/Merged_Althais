"""The Workflow Observer extension (observer/): what leaves the browser is only screens, buttons and field types.

The leak test loads the real extension into Chrome, turns recording on the way a person would, runs a denial follow-up
workflow ten times across the synthetic EHR, payer portal and clearinghouse (observer/testsite: every patient made up), and
checks every event that reached the stand-in server: exactly the schema, only vocabulary words, and not one of the made-up
names, MRNs, dates of birth, phone numbers, member IDs, claim numbers or addresses on those pages.

Needs Chrome (CHROME_PATH, /usr/bin/google-chrome, or Playwright's Chromium) and Playwright; skipped if either is missing.
"""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

from observer import build as ob
from observer.testsite import server as site

ROOT = Path(__file__).resolve().parent.parent
POLICY = json.loads((ROOT / "observer" / "policies" / "synthetic.json").read_text())


# ── the policy: what a clinic's build may contain ──────────────────────────────────────────────────────────────

def test_policy_only_accepts_single_https_hosts():
    ok = dict(POLICY, server="https://app.althais.com", domains=[{"host": "ehr.example.com", "app": "ehr"}])
    assert ob.check(ok)["domains"] == [{"host": "ehr.example.com", "app": "ehr"}]
    for bad in ([{"host": "*.example.com", "app": "ehr"}], [{"host": "ehr.example.com", "app": "spy"}], [],
                [{"host": "ehr.test", "app": "ehr"}]):                                    # a test host needs --dev
        with pytest.raises(ob.PolicyError):
            ob.check(dict(ok, domains=bad))
    with pytest.raises(ob.PolicyError):
        ob.check(dict(ok, server="http://app.althais.com"))


def test_frames_setting():
    ok = dict(POLICY, server="https://app.althais.com", domains=[{"host": "ehr.example.com", "app": "ehr"}])
    assert ob.check(ok)["screen_frame"] == "top" and ob.check(dict(ok, screen_frame="any"))["screen_frame"] == "any"
    with pytest.raises(ob.PolicyError):
        ob.check(dict(ok, screen_frame="all-tabs"))


def test_policy_vocabulary_cannot_carry_identifiers():
    ok = dict(POLICY, server="https://app.althais.com", domains=[{"host": "ehr.example.com", "app": "ehr"}])
    assert ob.check(dict(ok, labels=["Post payment"]))["labels"] == ["post payment"]
    for word in ["MRN004512", "jane@x.com", "123 main", "W123456789"]:
        with pytest.raises(ob.PolicyError):
            ob.check(dict(ok, labels=[word]))


def test_manifest_asks_for_nothing_but_the_clinics_sites(tmp_path):
    out = ob.build(dict(POLICY, server="https://app.althais.com",
                        domains=[{"host": "ehr.example.com", "app": "ehr"}, {"host": "portal.payer.com", "app": "payer_portal"}]), tmp_path / "x")
    m = json.loads((out / "manifest.json").read_text())
    assert m["permissions"] == ["storage", "alarms"]
    assert m["host_permissions"] == ["https://app.althais.com/*", "https://ehr.example.com/*", "https://portal.payer.com/*"]
    assert m["content_scripts"][0]["matches"] == ["https://ehr.example.com/*", "https://portal.payer.com/*"]
    flat = json.dumps(m)
    for never in ("<all_urls>", "optional_host_permissions", "tabs", "scripting", "history", "webNavigation", "debugger",
                  "clipboard", "tabCapture", "desktopCapture", "cookies"):
        assert never not in flat


def _node(script):
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node isn't installed")
    r = subprocess.run(["node", "-e", "const S=require('./observer/src/sanitize.js');" + script], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_guard_refuses_anything_off_schema():
    """sanitize.problem() is the last check in the browser (and the background checks again before sending)."""
    got = _node("""
      const v = S.vocab({}), hosts = ['ehr.test'];
      const ok = {clinic_id:'synthetic-clinic', user_hash:'a'.repeat(32), session_id:'b'.repeat(32), ts:1, type:'click',
                  screen_sig:'ehr.test/claims/:x | claim detail', element:{role:'button', label:'submit', fieldType:null, pos:'form:1>button:2'}, app:'ehr'};
      const m = (o) => S.problem(Object.assign({}, ok, o), v, hosts);
      const el = (o) => m({element: Object.assign({}, ok.element, o)});
      console.log(JSON.stringify({ok: S.problem(ok, v, hosts),
        extra: m({title: 'Roe, Jane'}), host: m({screen_sig: 'evil.test/claims'}), seg: m({screen_sig: 'ehr.test/claims/004512'}),
        query: m({screen_sig: 'ehr.test/claims?mrn=004512'}), screen: m({screen_sig: 'ehr.test/claims | claims for jane roe'}),
        label: el({label: 'open jane roe chart'}), pos: el({pos: 'div#mrn-004512'}), value: el({value: 'W123456789'}),
        ids: m({user_hash: 'jane.roe@clinic.com'}), type: m({type: 'keystroke'})}));""")
    assert got["ok"] == ""
    assert all(got[k] for k in got if k != "ok"), got


def test_path_templates_and_vocabulary_words():
    got = _node("""const v = S.vocab({route_words: ['posting', 'W123456789'], labels: ['post payment']});
      console.log(JSON.stringify({t: ['/patients/Jane%20Roe/claims/CLM-88123/edit', '/MRN004512', '/a/b/c/claims', '/', '/era/2026-11-20']
        .map(p => S.pathTemplate(p, v)), bad: !!v.routes['w123456789'], label: !!v.labels['post payment'],
        sig: S.screenSig('EHR.example.com', '/denials/9912', 'Denial Worklist', v), sig2: S.screenSig('ehr.example.com', '/denials', 'Claims for Jane Roe', v)}));""")
    assert got["t"] == ["/patients/:x/claims/:x/edit", "/:x", "/:x/claims", "/", "/era/:x"]
    assert got["bad"] is False and got["label"] is True                         # a policy can't add an ID-like word
    assert got["sig"] == "ehr.example.com/denials/:x | denial worklist" and got["sig2"] == "ehr.example.com/denials"


# ── the browser ────────────────────────────────────────────────────────────────────────────────────────────────

def _chrome():
    """CHROME_PATH, else a local Chrome for Testing, else Playwright's own Chromium. Branded Chrome (137+) ignores
    --load-extension, so a plain installed Chrome is never used."""
    if os.environ.get("CHROME_PATH"):
        return os.environ["CHROME_PATH"]
    import subprocess
    for p in ("/usr/bin/google-chrome", "/usr/bin/chromium"):
        try:
            v = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=10).stdout
        except Exception:
            continue
        if "for Testing" in v or "Chromium" in v:
            return p
    return None


@pytest.fixture(scope="module")
def pw():
    sync = pytest.importorskip("playwright.sync_api")
    try:
        with sync.sync_playwright() as p:
            yield p
    except Exception as e:                                                       # no browser installed
        pytest.skip(f"Playwright unavailable: {e}")


@pytest.fixture(scope="module")
def web():
    s = site.serve(0)
    yield s.server_address[1]
    s.shutdown()


ARGS = ["--host-resolver-rules=MAP *.test 127.0.0.1", "--no-first-run", "--no-default-browser-check"]


def _browser(pw, ext=None):
    args = list(ARGS)
    if ext:
        args += [f"--disable-extensions-except={ext}", f"--load-extension={ext}"]
    d = tempfile.mkdtemp(prefix="obs-profile-")
    try:
        ctx = pw.chromium.launch_persistent_context(d, executable_path=_chrome(), headless=False, args=args + ["--headless=new"])
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        pytest.skip(f"Chrome couldn't start: {e}")
    return ctx, d


def _sanitized(page):
    page.add_script_tag(path=str(ROOT / "observer" / "src" / "sanitize.js"))


def test_filters_on_hostile_pages(pw, web):
    ctx, d = _browser(pw)
    try:
        pg = ctx.new_page()
        mrn, clm = site.PATIENTS[0][2], site.PATIENTS[0][5]
        pg.goto(f"http://ehr.test:{web}/patients/{mrn}/claims/{clm}?patient=Jane%20Roe#dob=04-12-1961")
        _sanitized(pg)
        got = pg.evaluate("""() => { const S = AlthaisObserve, v = S.vocab({});
            const d = (sel) => S.describe(document.querySelector(sel), v);
            return { sig: S.screenSig(location.hostname, location.pathname, S.headingOf(document), v),
                     copy: d('#copy'), chart: d('#chart'), call: d('#call'), worked: d('#worked'),
                     member: d('input[name^=member]'), dob: d('input[name=dob]'), name: d('input[name=patient_name]'),
                     note: d('#note'), submit: d('#noteform button') }; }""")
        assert got["sig"] == "ehr.test/patients/:x/claims/:x"                    # the heading names a patient: left out
        assert got["copy"]["label"] == "copy member id" and got["worked"]["label"] == "mark as worked"
        assert got["chart"]["label"] is None and got["call"]["label"] is None     # "Open Jane's chart", "Call Jane Roe at …"
        assert got["member"]["fieldType"] == "member_id" and got["member"]["label"] == "member id"
        assert got["dob"]["fieldType"] == "dob" and got["name"]["fieldType"] == "person_name" and got["name"]["label"] is None
        assert got["note"]["fieldType"] == "free_text" and got["submit"]["label"] == "add note"
        assert all(re.fullmatch(r"[a-z0-9:>-]+", x["pos"]) for x in got.values() if isinstance(x, dict))
        row = pg.evaluate("""() => { const S = AlthaisObserve; return S.posOf(document.createElement('div')); }""")
        assert row == "div:1"
        assert not _leaks(json.dumps(got))
        # path templates: anything not a route word is :x, and the query and fragment are never part of it
        t = pg.evaluate("""() => { const S = AlthaisObserve, v = S.vocab({});
            return ['/patients/Jane%20Roe/claims/CLM-88123/edit', '/MRN004512', '/claims/88123', '/a/b/c/claims', '/'].map(p => S.pathTemplate(p, v)); }""")
        assert t == ["/patients/:x/claims/:x/edit", "/:x", "/claims/:x", "/:x/claims", "/"]
    finally:
        ctx.close()
        shutil.rmtree(d, ignore_errors=True)


def _leaks(text: str):
    low = text.lower()
    hits = []
    for x in site.IDENTIFIERS:
        w = x.lower()
        if len(w) <= 4:
            if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", low):
                hits.append(x)
        elif w in low:
            hits.append(x)
    return hits


def _workflow(pg, port, p):
    f, l, mrn, dob, mem, clm, ph, st, payer = p
    pg.goto(f"http://ehr.test:{port}/denials")
    pg.click(f"a[href^='/patients/{mrn}/claims/{clm}']")
    pg.wait_for_url(re.compile(r"/claims/"))
    pg.click("#copy")
    pg.click("#tab-notes")                                                       # a single-page screen change
    pg.wait_for_timeout(700)    # under the once-a-second check on purpose: the click itself must be enough to record it
    pg.goto(f"http://payer.test:{port}/claim-status")
    pg.fill("#member", mem)
    pg.fill("#dos", "2026-11-20")
    pg.click("button[type=submit]")
    pg.wait_for_url(re.compile(r"results"))
    pg.goto(f"http://clearinghouse.test:{port}/claims/{clm}/edit")
    pg.fill("#mod", "25")
    pg.select_option("#freq", "7")
    pg.click("button[type=submit]")
    pg.wait_for_url(re.compile(r"resubmit"))
    pg.goto(f"http://ehr.test:{port}/patients/{mrn}/claims/{clm}")
    pg.fill("#note", f"Called {f} {l} at {ph} about {clm}, DOB {dob}")
    pg.click("#noteform button")
    pg.click("#worked")
    pg.wait_for_timeout(300)


def _events(port):
    import urllib.request
    rows = json.loads(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/_events", headers={"Host": "althais.test"})).read())
    return rows


def test_leak_suite_ten_denial_follow_ups(pw, web, tmp_path):
    ext = ob.build(dict(POLICY, server=f"http://althais.test:{web}"), tmp_path / "ext", dev=True)
    ctx, d = _browser(pw, ext)
    site.Site.events.clear()
    try:
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
        ext_id = sw.url.split("/")[2]
        pop = ctx.new_page()
        pop.goto(f"chrome-extension://{ext_id}/popup.html")
        pg = ctx.new_page()

        # recording is off until the person agrees and switches it on: nothing is sent before that
        _workflow(pg, web, site.PATIENTS[0])
        pop.evaluate("() => new Promise(r => chrome.runtime.sendMessage({t: 'pair', token: 'test-device-token'}, r))")
        pop.evaluate("() => new Promise(r => chrome.runtime.sendMessage({t: 'flush'}, r))")
        assert _events(web) == []
        pop.reload()
        pop.wait_for_selector("#consent", state="visible")
        pop.check("#agree")
        pop.click("#ok")
        pop.wait_for_selector("#main", state="visible")
        pop.click(".switch")
        pop.wait_for_function("() => document.getElementById('reclabel').textContent === 'Recording'")

        for p in site.PATIENTS:                                                  # ten follow-ups, one per made-up patient
            _workflow(pg, web, p)
        pg.goto(f"http://other.test:{web}/denials")                              # not on the clinic's list
        pg.click("button")
        st = pop.evaluate("() => new Promise(r => chrome.runtime.sendMessage({t: 'flush'}, r))")
        for _ in range(10):
            if not st["queued"]:
                break
            st = pop.evaluate("() => new Promise(r => chrome.runtime.sendMessage({t: 'flush'}, r))")

        # switched off: nothing more
        pop.click(".switch")
        pop.wait_for_function("() => document.getElementById('reclabel').textContent === 'Recording is off'")
        before = sum(len(json.loads(b["body"])["events"]) for b in _events(web))
        _workflow(pg, web, site.PATIENTS[1])
        pop.evaluate("() => new Promise(r => chrome.runtime.sendMessage({t: 'flush'}, r))")
        posts = _events(web)
    finally:
        ctx.close()
        shutil.rmtree(d, ignore_errors=True)

    assert posts and all(b["auth"] == "Bearer test-device-token" for b in posts)
    events = [ev for b in posts for ev in json.loads(b["body"])["events"]]
    assert len(events) == before, "events were recorded with the switch off"
    if os.environ.get("OBS_DUMP"): Path(os.environ["OBS_DUMP"]).write_text(json.dumps(events, indent=1))

    # 1. not one made-up identifier, in any form. The machine fields can't carry one: the time is a number and the two
    # ids are random hex, checked by shape here. Everything else, every readable byte that was sent, is searched.
    # (Searching the hex and the timestamps too made about one run in five fail by chance: "88126" turns up in random
    # hex. A patient's details can't hide in a field that must be exactly 13 digits or 32 hex characters.)
    for ev in events:
        assert isinstance(ev["ts"], int) and 10**12 < ev["ts"] < 10**14
        assert re.fullmatch(r"[0-9a-f]{32}", ev["user_hash"]) and re.fullmatch(r"[0-9a-f]{32}", ev["session_id"].replace("-", ""))
    readable = [{k: v for k, v in ev.items() if k not in ("ts", "user_hash", "session_id")} for ev in events]
    raw = "\n".join([json.dumps(readable)] + [
        json.dumps({k: v for k, v in json.loads(b["body"]).items() if k != "events"}) for b in posts])
    assert _leaks(raw) == []
    # 2. exactly the schema, every time
    for ev in events:
        assert sorted(ev) == sorted(["clinic_id", "user_hash", "session_id", "ts", "type", "screen_sig", "element", "app"])
        assert sorted(ev["element"]) == ["fieldType", "label", "pos", "role"]
        assert re.fullmatch(r"[a-f0-9]{32}", ev["user_hash"]) and re.fullmatch(r"[a-f0-9]{32}", ev["session_id"])
        assert ev["clinic_id"] == "synthetic-clinic" and ev["app"] in ("ehr", "payer_portal", "clearinghouse")
    # 3. no number long enough to be an identifier anywhere but the random ids and the timestamp
    for ev in events:
        rest = json.dumps({k: v for k, v in ev.items() if k not in ("user_hash", "session_id", "ts")})
        assert not re.search(r"\d{3,}", rest), rest
        assert "?" not in ev["screen_sig"] and "#" not in ev["screen_sig"] and "%" not in ev["screen_sig"]
    # 4. labels only from the vocabulary; only the clinic's three sites
    import subprocess
    words = json.loads(subprocess.run(["node", "-e", "const S=require('./observer/src/sanitize.js');console.log(JSON.stringify(S.LABELS))"],
                                      cwd=ROOT, capture_output=True, text=True, check=True).stdout)
    assert {ev["element"]["label"] for ev in events} - {None} <= set(words)
    assert {ev["screen_sig"].split("/")[0] for ev in events} == {"ehr.test", "payer.test", "clearinghouse.test"}
    # 5. what the mapping step needs is there: every kind of step, the screens, the fields by type
    kinds = {ev["type"] for ev in events}
    assert kinds == {"screen", "click", "field_edited", "form_submit"}
    sigs = {ev["screen_sig"] for ev in events if ev["type"] == "screen"}
    assert {"ehr.test/denials | denial worklist", "ehr.test/patients/:x/claims/:x", "ehr.test/patients/:x/claims/:x/notes | notes",
            "payer.test/claim-status | claim status", "payer.test/claim-status/results | claim status results",
            "clearinghouse.test/claims/:x/edit | corrected claim"} <= sigs
    edited = {(ev["app"], ev["element"]["fieldType"]) for ev in events if ev["type"] == "field_edited"}
    assert ("payer_portal", "member_id") in edited and ("clearinghouse", "modifier") in edited and ("ehr", "free_text") in edited
    rows = [ev["element"]["pos"] for ev in events if ev["type"] == "click" and "tr:" in (ev["element"]["pos"] or "")]
    assert rows and all("tr:n" in p for p in rows)                              # which row (which patient) isn't kept
    assert all(ev["screen_sig"] != "ehr.test/:x" for ev in events if ev["type"] == "screen")   # the chart iframe isn't a screen
    clicks = {ev["element"]["label"] for ev in events if ev["type"] == "click"}
    assert {"copy member id", "search", "resubmit", "mark as worked", "add note"} <= clicks
    assert sum(1 for ev in events if ev["type"] == "click" and ev["element"]["label"] == "mark as worked") == 10


# ── done for this phase: the real extension, paired with the real app ──────────────────────────────────────────

@pytest.fixture
def live_app():
    """The Althais app on a local port (same process and test database), answering as althais.test."""
    import socket
    import threading
    import time
    import uvicorn
    import main
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield port
    srv.should_exit = True
    t.join(timeout=5)


def test_done_for_this_phase(pw, web, live_app, tmp_path, monkeypatch):
    """Turn recording on, follow up 10 denials, see the workflow with hours/week, confirm it, hand it to a teammate whose
    fixes land in the review queue; and not one fake patient identifier anywhere in what was stored."""
    import io
    import uuid
    import zipfile
    import requests
    from sqlalchemy import select
    import agent_loop as al
    import auth
    import billing_activation as ba
    import observe

    email = f"done-{uuid.uuid4().hex[:6]}@example.test"
    with auth.SessionLocal() as s:
        s.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Done Admin",
                        organization=f"Done Clinic {email}", role="admin", claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
        s.commit()
        org = ba.org_of(s.scalar(select(auth.User).where(auth.User.email == email)))
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    base = f"http://127.0.0.1:{live_app}"
    http = requests.Session()
    http.headers["Host"] = f"althais.test:{live_app}"
    assert http.post(base + "/login", data={"email": email, "password": "violet maple harbor 42"}, allow_redirects=False).status_code in (200, 303)
    assert http.put(base + "/api/observe/settings", json={"domains": observe.DEMO_SITES, "enabled": True}).status_code == 200
    sid = http.post(base + "/api/observe/staff", json={"name": "Pat Biller", "consentDate": "2026-12-08"}).json()["id"]
    code = http.post(base + f"/api/observe/staff/{sid}/pair").json()["code"]
    z = http.get(base + "/api/observe/extension.zip")
    assert z.status_code == 200
    ext = tmp_path / "ext"
    zipfile.ZipFile(io.BytesIO(z.content)).extractall(ext)
    assert json.loads((ext / "policy.json").read_text())["server"] == f"http://althais.test:{live_app}"

    ctx, d = _browser(pw, str(ext))
    try:
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
        pop = ctx.new_page()
        pop.goto(f"chrome-extension://{sw.url.split('/')[2]}/popup.html")
        pop.wait_for_selector("#consent", state="visible")
        pop.check("#agree")
        pop.click("#ok")
        pop.wait_for_selector("#pairbox", state="visible")
        pop.fill("#code", code)                                                  # the person pairs with the admin's code
        pop.click("#pair")
        pop.wait_for_selector("#pairbox", state="hidden")
        pop.click(".switch")
        pop.wait_for_function("() => document.getElementById('reclabel').textContent === 'Recording'")
        pg = ctx.new_page()
        for p in site.PATIENTS:
            _workflow(pg, web, p)
        for _ in range(10):
            st = pop.evaluate("() => new Promise(r => chrome.runtime.sendMessage({t: 'flush'}, r))")
            if not st["queued"]:
                break
    finally:
        ctx.close()
        shutil.rmtree(d, ignore_errors=True)

    ov = http.get(base + "/api/observe/map").json()
    w = ov["workflows"][0]
    assert w["kind"] == "denial_follow_up" and w["runs"] >= 9 and w["hoursPerWeek"] > 0 and "h/week" in w["arithmetic"]
    assert {"fieldType": "member_id", "share": 1.0} in w["rekeyed"]
    assert len(ov["map"]["nodes"]) >= 6
    assert http.post(base + f"/api/observe/workflows/{w['key']}/validate", json={"verdict": "yes"}).json() == {"ok": True}
    with al.tenant(org) as db:
        al.reset_demo(db, org, email)                            # the clinic's payment files, so the teammate has denials to fix
    r = http.post(base + f"/api/observe/workflows/{w['key']}/handoff", json={"teammate": "denials"}).json()
    assert r["ok"] and r["openProposals"] >= 1
    assert http.get(base + "/observe").status_code == 200

    with al.tenant(org) as db:
        rows = db.scalars(select(observe.ObsEvent).where(observe.ObsEvent.org_key == org)).all()
        dump = json.dumps([[x.screen_sig, x.label, x.field_type, x.pos, x.role, x.app, x.user_hash, x.session_id] for x in rows])
    assert len(rows) > 100 and _leaks(dump) == []
