"""The Discovery Agent looks through a messy OpenEMR for real (real browser, real extension, Althais's own server), and what it counted is
compared with the answers asked of the database directly (clinic_program/messy.py TRUTH).

    python -m tests.robot_records http://localhost:8300 <user> <password> "<mysql client command>" [seed ...]

Not part of the test suite: it needs an OpenEMR loaded with clinic_program/openemr_seed.py. SYNTHETIC DATA ONLY."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tests.conftest  # noqa: E402,F401


def main(base, user, password, client, seeds):
    import uvicorn
    from playwright.sync_api import sync_playwright
    import agent_loop as al
    import auth
    import main as app
    from clinic_program import messy, openemr, records
    from opsintel import observe as oob
    from tests.robot_clinic import _port
    from tests.test_agent_loop import _client, _org
    sh = shlex.split(client)
    ask = lambda q: int(subprocess.run(sh + ["-N", "-e", q], capture_output=True, text=True, check=True).stdout.split()[0])   # noqa: E731
    port = _port()
    srv = uvicorn.Server(uvicorn.Config(app.app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(.1)
    server = f"http://127.0.0.1:{port}"
    email = f"rec-{uuid.uuid4().hex[:6]}@example.test"
    admin = _client(email, "Records Clinic " + uuid.uuid4().hex[:5], "admin")
    org = _org(email)
    os.environ["BILLING_SANDBOX_ORGS"] = org
    with auth.SessionLocal() as db:
        al.scope(db, org)
        oob.update_policy(db, org, {"sites": [{"match": base.split("://", 1)[1], "app": "openemr"}]}, email)
        _, key = oob.create_invite(db, org, "Robot", email, server)
        db.commit()
    ext = Path(tempfile.mkdtemp()) / "ext"
    shutil.copytree(ROOT / "extension-observe", ext, ignore=shutil.ignore_patterns("node_modules", "src", "*.md"))
    m = json.loads((ext / "manifest.json").read_text())
    m["host_permissions"] = [f"{s}://{h}/*" for s in ("http", "https") for h in ("127.0.0.1", "localhost")]
    (ext / "manifest.json").write_text(json.dumps(m))
    right = total = 0
    sent = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(tempfile.mkdtemp(), channel="chromium", headless=True, viewport={"width": 1440, "height": 900}, args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        ctx.on("request", lambda r: sent.append(r.post_data or "") if server in r.url else None)
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=30000)
        time.sleep(1.5)
        opt = ctx.new_page()
        opt.goto(f"chrome-extension://{sw.url.split('/')[2]}/options.html")
        assert opt.evaluate("([s, k]) => chrome.runtime.sendMessage({t: 'enroll', server: s, key: k})", [server, key])["ok"]
        emr = ctx.new_page()
        emr.goto(base)
        emr.fill("#authUser", user)
        emr.fill("#clearPass", password)
        emr.click("#login-button")
        emr.wait_for_url("**/tabs/main.php*")
        opt.evaluate("() => chrome.runtime.sendMessage({t: 'agent_toggle', on: true})")
        for seed in seeds:
            subprocess.run(sh, input=messy.sql(seed), text=True, check=True, capture_output=True)
            truth = {k: ask(q) for k, q in messy.TRUTH.items()}
            r = admin.post("/api/program/records/look", json={"base": base})
            assert r.status_code == 200, r.text
            jid, end = r.json()["id"], time.time() + 200
            while time.time() < end:
                opt.evaluate("() => chrome.runtime.sendMessage({t: 'agent_poll'})")
                with auth.SessionLocal() as db:
                    al.scope(db, org)
                    j = db.get(openemr.EhrJob, jid)
                    state, got, why, log = j.status, openemr.look_results(j), j.escalation, json.loads(j.log or "[]")
                if state in ("done", "stopped"):
                    break
                time.sleep(1)
            ok, n, off = records.score(got, truth)
            right, total = right + ok, total + n
            v = admin.get("/api/program/records").json()["look"]
            print(f"seed {seed}: {state} {why} in {v['seconds']} s, {v['read']} of {len(records.PAGES)} lists, {ok} of {n} checks exactly right", "" if not off else "\n   " + "\n   ".join(off),
                  "" if v["read"] == len(records.PAGES) else [(x["n"], x["outcome"]) for x in log if x["outcome"] not in ("opened", "asked", "read")], flush=True)
        fs = [f for f in admin.get("/api/program/findings").json()["findings"] if f["finding_type"].startswith("record_") and f["status"] == "proposed"]
        for f in fs:
            print("  ", f["stage"], "|", f["title"], "|", f["evidence"]["text"][:2])
        ctx.close()
    leaked = re.findall(r"Zztest[^\"]{0,20}|ZZ\d{5}", " ".join(sent))
    print(f"{right} of {total} exactly right. Patient identifiers sent to Althais: {len(leaked)}")
    srv.should_exit = True
    return right == total and not leaked


if __name__ == "__main__":
    sys.exit(0 if main(sys.argv[1].rstrip("/"), *sys.argv[2:5], [int(x) for x in sys.argv[5:]] or [1]) else 1)
