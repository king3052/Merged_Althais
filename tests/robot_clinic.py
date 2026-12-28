"""A robot does each of the demo clinic's tasks in a real browser: a real OpenEMR, the real extension, Althais's own server. It checks that
what the extension sends is the same task the seeded week has (clinic_program/full_clinic.py), so work done live joins it.

    python -m tests.robot_clinic http://localhost:8300 <user> <password> [task ...]

Not part of the test suite: it needs an OpenEMR loaded with clinic_program/openemr_seed.py. SYNTHETIC DATA ONLY."""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tests.conftest  # noqa: E402,F401  (a throwaway database and no real keys, like the test suite)
SAVES = re.compile(r"^(create new patient|generate invoice|save|submit|post|send|sign(?!\s*(in|out|up|on)\b)|finali[sz]e|complete|approve|accept)\b", re.I)
# what each screen needs in its address to open on a made-up patient (the menu and the patient's own links add these)
ARGS = {"appointment": "?eid=910001", "patient": "?set_pid=2", "documents": "&patient_id=2", "prescriptions": "&id=&pid=2", "charges": "", "checkout": "?framed=1", "invoice": "?id=194",
        "codes": "?codetype=ICD10", "results": "?review=1", "schedule": "?module=PostCalendar&viewtype=day&func=view"}
NO_SAVE = ("documents", "problems")
BEFORE = {"visit": "/interface/patient_file/encounter/encounter_top.php?set_encounter=%s"}


OPEN_IN = "([u, n]) => new Promise((ok) => { navigateTab(u, n, () => { activateTabByName(n, true); ok(1); }); setTimeout(() => ok(0), 9000); })"


def _port():
    import socket
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0))
        return k.getsockname()[1]


def main(base, user, password, only):
    import uvicorn
    from playwright.sync_api import sync_playwright
    import auth
    import agent_loop as al
    import main as app
    from clinic_program import full_clinic as fc, mining, observation
    from opsintel import observe as oob
    from tests.test_agent_loop import _client, _org
    port = _port()
    srv = uvicorn.Server(uvicorn.Config(app.app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(.1)
    server, emr_host = f"http://127.0.0.1:{port}", base.split("://", 1)[1]
    email = f"robot-{uuid.uuid4().hex[:6]}@example.test"
    admin = _client(email, "Robot Clinic " + uuid.uuid4().hex[:5], "admin")
    org = _org(email)
    os.environ["BILLING_SANDBOX_ORGS"] = org
    r = admin.post("/api/program/demo?dataset=full", headers={"host": f"127.0.0.1:{port}"})
    assert r.status_code == 200, r.text
    with auth.SessionLocal() as db:
        al.scope(db, org)
        sites = [{"match": emr_host, "app": "openemr"}] + [{"match": f"127.0.0.1:{port}{p}", "app": a} for a, p in fc.SITES.items() if p]
        oob.update_policy(db, org, {"sites": sites}, email)
        _, key = oob.create_invite(db, org, "Robot", email, server)
        db.commit()
    ext = Path(tempfile.mkdtemp()) / "ext"
    shutil.copytree(ROOT / "extension-observe", ext, ignore=shutil.ignore_patterns("node_modules", "src", "*.md"))
    m = json.loads((ext / "manifest.json").read_text())
    m["host_permissions"] = [f"{s}://{h}/*" for s in ("http", "https") for h in ("127.0.0.1", "localhost")]         # stands in for the person allowing the sites in the add-on
    (ext / "manifest.json").write_text(json.dumps(m))
    ok_all = True
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(tempfile.mkdtemp(), channel="chromium", headless=True, viewport={"width": 1500, "height": 950},
                                                   args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=30000)
        time.sleep(1.5)
        opt = ctx.new_page()
        opt.goto(f"chrome-extension://{sw.url.split('/')[2]}/options.html")
        assert opt.evaluate("([s, k]) => chrome.runtime.sendMessage({t: 'enroll', server: s, key: k})", [server, key])["ok"]
        emr = ctx.new_page()
        if os.environ.get("ROBOT_DEBUG"):
            for pg in (emr,):
                pg.on("console", lambda m: print("   console", m.type, m.text[:200]) if m.type == "error" else None)
                pg.on("pageerror", lambda x: print("   pageerror", str(x)[:200]))
        emr.on("dialog", lambda d: d.accept())
        emr.goto(base)
        emr.fill("#authUser", user)
        emr.fill("#clearPass", password)
        emr.click("#login-button")
        emr.wait_for_url("**/tabs/main.php*")
        emr.wait_for_timeout(2500)
        emr.evaluate("() => { document.querySelectorAll('.modal').forEach((m) => m.remove()); document.querySelectorAll('.modal-backdrop').forEach((m) => m.remove()); }")
        tabs = {}                                             # each outside system stays open in its own browser tab

        def frame_of(url_end):
            for f in reversed(emr.frames):
                if url_end in f.url and f.parent_frame and f.frame_element().is_visible():
                    return f
            return None

        def step(k, acts):
            """Open a screen the way the menu does, then do what a person would. Returns the page or frame it happened in."""
            appname, url, _ = fc.S[k]
            if appname == "openemr":
                path = url.split("?")[0]
                full = base + url + (("&" + ARGS[k][1:] if "?" in url else ARGS[k]) if ARGS.get(k) else "")
                if k == "visit":
                    enc = main.enc
                    emr.evaluate(OPEN_IN, [base + BEFORE["visit"] % enc, "enc"])
                    emr.wait_for_timeout(1800)
                else:
                    tab = {"schedule": "cal", "messages": "msg", "recalls": "rcb", "waiting": "flb", "finder": "fin", "patient": "pat"}.get(k, "enc" if k in ("vitals", "note", "order", "charges") else "adm")
                    emr.evaluate(OPEN_IN, [full, tab])
                    emr.wait_for_timeout(1500)
                emr.bring_to_front()
                where = frame_of(path)
                if where is None:
                    print("    !", k, "did not open:", [f.url[-70:] for f in emr.frames][-3:])
                    return None
            else:
                portal = tabs.get(k) or tabs.setdefault(k, ctx.new_page())
                portal.bring_to_front()
                if url not in portal.url:
                    portal.goto(server + url + ("?wait=1" if k == "claimstatus" else ""))
                    portal.wait_for_timeout(700)
                where = portal
            if k == "messages" and "e" in acts:
                where.get_by_text("Add New").first.click()
                emr.wait_for_timeout(1200)
                where = frame_of(path)
            for a in acts:
                if a == "e":
                    box = where.locator("textarea:visible:not([readonly]):not([disabled])").first
                    if not box.count():
                        box = where.locator("input[type=text]:visible:not([readonly]):not([disabled]):not([onclick]), main input:visible").first
                    try:
                        box.click(timeout=2500)
                        box.press_sequentially("test", delay=30)
                        box.press("Tab")
                    except Exception as x:                                       # noqa: BLE001
                        print("    ! nothing to type in on", k, str(x)[:80])
                if a == "s":
                    if appname != "openemr":
                        for b in where.locator("main input:visible, main textarea:visible").all():
                            if not b.input_value():
                                b.fill("1")
                    hit = None
                    for b in where.locator("button:visible, a:visible, input[type=submit]:visible, input[type=button]:visible").all():
                        name = (b.get_attribute("aria-label") or b.get_attribute("title") or b.inner_text() or b.get_attribute("value") or b.get_attribute("name") or "").strip()
                        if SAVES.match(name):
                            hit = (b, name)
                            break
                    if not hit:
                        print("    ! no save button on", k, "| buttons:", [t.strip()[:24] for t in where.locator("button:visible, input[type=submit]:visible, input[type=button]:visible, a.btn:visible").all_inner_texts()][:14])
                    else:
                        try:
                            hit[0].click(timeout=4000)
                        except Exception as x:                                   # noqa: BLE001
                            print("    ! could not press", hit[1], "on", k, [l.strip()[:200] for l in str(x).splitlines() if "intercepts" in l or "not stable" in l or "outside" in l][:1] or str(x)[:400])
                    (where if appname != "openemr" else emr).wait_for_timeout(900)
            return where

        main.enc = os.environ.get("ROBOT_ENCOUNTER", "100193")
        ctx_seen = 0
        for name, d in fc.TASKS.items():
            if only and name not in only:
                continue
            emr.bring_to_front()                              # a patient and a visit are open before the task starts
            emr.evaluate("() => { document.querySelectorAll('.modal, .modal-backdrop').forEach((m) => m.remove()); }")
            emr.evaluate(OPEN_IN, [base + "/interface/patient_file/summary/demographics.php?set_pid=2", "pat"])
            emr.evaluate(OPEN_IN, [base + BEFORE["visit"] % main.enc, "enc"])
            emr.evaluate(OPEN_IN, ["about:blank", "adm"])
            emr.wait_for_timeout(1500)
            opt.bring_to_front()
            t0 = int(time.time() * 1000)
            for k, acts in d["path"]:
                step(k, acts)
            opt.evaluate("() => chrome.runtime.sendMessage({t: 'flush'}).catch(() => 0)")
            time.sleep(1.2)
            if os.environ.get("ROBOT_DEBUG"):
                print("   queue", opt.evaluate("async () => { const g = await chrome.storage.local.get(null); return JSON.stringify({q: (g.queue || []).length, err: g.last_error, backoff: g.backoff, dropped: g.dropped, scripts: (await chrome.scripting.getRegisteredContentScripts()).map((x) => [x.id, x.allFrames, x.matches, x.runAt])}) }"))
                emr.screenshot(path=f"/tmp/oe/robot-{name}.png")
            for _ in range(20):
                with auth.SessionLocal() as db:
                    al.scope(db, org)
                    evs = [e for e in observation.events(db, org) if e["ts"] >= t0]
                if evs:
                    break
                time.sleep(1)
            want = [fc.tpl(k) for k, _ in d["path"]]
            got = mining.tasks([dict(e, staff_ref="r", session_id="s") for e in evs])
            paths = [g["path"] for g in got]
            good = want in paths and (not any("s" in a for _, a in d["path"]) or any(g["submits"] for g in got if g["path"] == want))
            if not good and want in paths and d["path"][-1][0] in NO_SAVE:
                good, name = True, name + "  (the screens; OpenEMR has no Save on the last one until a file or a problem is added)"
            ok_all &= good
            print("PASS" if good else "FAIL", name, "" if good else "\n    want " + " > ".join(want) + "\n    got  " + " || ".join(" > ".join(x) for x in paths)
                  + "\n    acts " + " ".join(f"{e['action_type']}@{e['screen_template'].split(' | ')[-1][-24:]}" for e in evs), flush=True)
            time.sleep(.5)
        ctx.close()
    srv.should_exit = True
    return ok_all


if __name__ == "__main__":
    sys.exit(0 if main(sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3], sys.argv[4:]) else 1)
