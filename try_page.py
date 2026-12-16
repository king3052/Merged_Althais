"""Start here (/try, shown in the app as /v4/start): the test site's guided tour of the MVP.

One button loads a whole made-up clinic: the task-mining recording, the example sponsor protocol, 120 made-up patients
(EHR, problem list, medicines, Quest labs) for trial matching, and the same patients as an autofill record set. Then
four short steps say where to go and what to look for, and tick themselves off as each part has data.

Only where nothing can be real: the test site (TEST_SITE=1) or a clinic in test mode. Everything it loads is made up and
says so (static/demo/, scripts/make_trials_demo.py).
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select

router = APIRouter()
DEMO = Path(__file__).resolve().parent / "static" / "demo"
PATIENT_FILES = ["ehr-patients.csv", "ehr-problems.csv", "ehr-medications.csv", "quest-labs.csv"]
RECORD_SET = "Demo clinic patients (made up)"
HEADERS = {"Cache-Control": "no-store"}


def _db():
    from auth import get_db
    yield from get_db()


def _allowed(org: str) -> bool:
    import os

    import agent_loop as al
    return bool(os.environ.get("TEST_SITE")) or al.is_sandbox(org)


def _user(request: Request, db):
    from auth import ROLE_LEVELS, current_user
    u = current_user(request, db)
    if not u:
        return None, JSONResponse({"error": "Sign in."}, status_code=401)
    if ROLE_LEVELS.get(u.role or "viewer", 0) < ROLE_LEVELS["admin"]:
        return None, JSONResponse({"error": "Only the clinic's admins can load the demo."}, status_code=403)
    return u, None


def status(db, user) -> dict:
    """What the demo clinic has so far, per part of the tour."""
    import autofill as A
    import billing_activation as ba
    import observe as obs
    import trials_page as TP
    org = ba.org_of(user)
    obs.al.scope(db, org)
    steps = db.scalar(select(func.count()).select_from(obs.ObsEvent).where(obs.ObsEvent.org_key == org)) or 0
    torg = TP._org(user)
    TP._scoped(db, torg)
    programs = [r.title for r in db.scalars(select(TP.TrialStore).where(TP.TrialStore.org_key == torg, TP.TrialStore.kind == "program"))]
    panel = db.scalar(select(TP.TrialStore).where(TP.TrialStore.org_key == torg, TP.TrialStore.kind == "patients"))
    ns = A._org_namespace(user)
    A._scope(db, ns)
    sets = {r.title: r for r in db.scalars(select(A.AutofillStore).where(A.AutofillStore.org_key == ns, A.AutofillStore.kind == "records"))}
    captured = sets.get("Captured from browser")
    return {
        "allowed": _allowed(org),
        "mining": {"steps": int(steps)},
        "trials": {"protocols": programs, "patients": int(panel.title.split()[0]) if panel and panel.title.split()[0].isdigit() else 0},
        "autofill": {"sets": sorted(sets), "demo": RECORD_SET in sets},
        "capture": {"records": len(json.loads(A.crypto_box.open_text(captured.sealed, "autofill", "PHI_ENC_KEY"))) if captured else 0},
    }


def load(db, user, server: str) -> dict:
    """Load (or reload) the whole made-up clinic. Safe to press twice: each part replaces its own earlier demo data."""
    import autofill as A
    import billing_activation as ba
    import observe as obs
    import trials as T
    import trials_page as TP
    org = ba.org_of(user)
    if not _allowed(org):
        raise PermissionError("The demo clinic loads only on the test site or for a clinic in test mode.")
    out = {}
    # 1. task mining: three made-up billers' recorded screens
    out["mining"] = obs.load_demo(db, org, user.email, server)
    # 2. trials: the example protocol (made up: EXM-401-302) and 120 made-up patients from four exports
    torg = TP._org(user)
    prog = T.from_protocol(T.document_text("example-protocol.pdf", (DEMO / "example-protocol.pdf").read_bytes()))
    TP._scoped(db, torg)
    for old in db.scalars(select(TP.TrialStore).where(TP.TrialStore.org_key == torg, TP.TrialStore.kind == "program",
                                                      TP.TrialStore.key == prog["id"])):
        db.delete(old)
    db.flush()
    TP._save_program(db, torg, user.email, prog)
    tables = []
    for n in PATIENT_FILES:
        h, rows = T.read_table(n, (DEMO / n).read_bytes())
        tables.append((n, h, rows))
    pts, report = T.merge_files(tables, identified=True)        # names kept: they're made up, and marked so below
    for p in pts:
        p.display["made_up"] = True
    for old in db.scalars(select(TP.TrialStore).where(TP.TrialStore.org_key == torg, TP.TrialStore.kind == "patients")):
        db.delete(old)
    db.add(TP.TrialStore(org_key=torg, kind="patients", key="panel", title=f"{len(pts)} patients", basis="synthetic",
                         sealed=TP._seal([p.to_dict() for p in pts]), created_by=user.email))
    out["trials"] = {"protocol": prog["id"], "title": prog["title"], "patients": len(pts), "unused": report.get("unused", [])}
    # 3. autofill: the same patients as a record set, to fill forms with
    h, rows = A.read_table("ehr-patients.csv", (DEMO / "ehr-patients.csv").read_bytes())
    recs = A.to_records(h, rows, A.guess_columns(h))
    ns = A._org_namespace(user)
    A._scope(db, ns)
    for old in db.scalars(select(A.AutofillStore).where(A.AutofillStore.org_key == ns, A.AutofillStore.kind == "records",
                                                        A.AutofillStore.title == RECORD_SET)):
        db.delete(old)
    db.add(A.AutofillStore(org_key=ns, kind="records", key=RECORD_SET, title=RECORD_SET, basis="synthetic",
                           sealed=A.crypto_box.seal_text(json.dumps(recs), "autofill", "PHI_ENC_KEY"), created_by=user.email))
    out["autofill"] = {"records": len(recs)}
    TP._audit(db, torg, user.email, "try.demo_loaded", "made-up clinic: task mining, protocol, 120 patients, record set")
    db.commit()
    return out


@router.get("/api/try/status")
def api_status(request: Request, db=Depends(_db)):
    from auth import current_user
    u = current_user(request, db)
    if not u:
        return JSONResponse({"error": "Sign in."}, status_code=401)
    return JSONResponse(status(db, u), headers=HEADERS)


@router.post("/api/try/load")
def api_load(request: Request, db=Depends(_db)):
    import observe as obs
    u, bad = _user(request, db)
    if bad:
        return bad
    try:
        out = load(db, u, obs._server(request))
    except PermissionError as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    return JSONResponse({"ok": True, **out, "status": status(db, u)}, headers=HEADERS)


@router.get("/try", response_class=HTMLResponse)
def page(request: Request, db=Depends(_db)):
    from auth import current_user
    from fastapi.responses import RedirectResponse
    if not current_user(request, db):
        return RedirectResponse("/login?next=/v4/start", status_code=302)
    return HTMLResponse(PAGE, headers=HEADERS)


PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Start here · Althais</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#14202b;--ink2:#4a5866;--mut:#7b8794;--line:#e3e7ec;--brand:#1d5bb8;--good:#17784a;--good-bg:#e6f4ec;--soft:#eef2f7}
[data-theme-resolved=dark]{--bg:#0f1419;--card:#171e26;--ink:#e8edf2;--ink2:#b5c0cb;--mut:#8593a0;--line:#26313c;--soft:#1e2731;--good-bg:#12301f}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 Inter,system-ui,sans-serif}
main{max-width:1040px;margin:0 auto;padding:28px 22px 60px}
h1{font-size:24px;font-weight:600;margin:0 0 4px}.lede{color:var(--ink2);margin:0 0 20px;max-width:720px}
.hero{display:flex;gap:18px;align-items:center;justify-content:space-between;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin-bottom:18px}
.hero b{font-size:15px}.hero p{margin:2px 0 0;color:var(--ink2)}
button.go{background:var(--brand);color:#fff;border:0;border-radius:10px;padding:11px 18px;font:600 14px Inter,system-ui,sans-serif;cursor:pointer;white-space:nowrap}
button.go:disabled{opacity:.6;cursor:wait}
.bar{height:6px;background:var(--soft);border-radius:99px;overflow:hidden;margin-top:10px;width:220px}.bar i{display:block;height:100%;background:var(--good);width:0;transition:width .4s}
.steps{display:grid;grid-template-columns:repeat(2,1fr);gap:14px}@media(max-width:760px){.steps{grid-template-columns:1fr}.hero{flex-direction:column;align-items:flex-start}}
.step{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;display:flex;flex-direction:column;gap:8px}
.step h2{font-size:16px;margin:0;display:flex;align-items:center;gap:10px}
.num{width:26px;height:26px;border-radius:50%;background:var(--soft);color:var(--ink2);display:inline-flex;align-items:center;justify-content:center;font-size:13px;font-weight:600;flex:none}
.step.done .num{background:var(--good);color:#fff}
.what{color:var(--ink2);margin:0}.look{margin:0;padding-left:18px;color:var(--ink)}.look li{margin:2px 0}
.state{font-size:12px;color:var(--mut)}.step.done .state{color:var(--good)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:auto;padding-top:6px}
a.btn{display:inline-block;border:1px solid var(--line);border-radius:9px;padding:7px 12px;color:var(--ink);text-decoration:none;font-weight:500;background:var(--card)}
a.btn.p{background:var(--ink);color:var(--card);border-color:var(--ink)}a.btn:hover{border-color:var(--ink2)}
.msg{margin:0 0 14px;padding:10px 14px;border-radius:10px;background:var(--good-bg);color:var(--good);display:none}.msg.err{background:#fdecec;color:#a12020}
.fine{font-size:12px;color:var(--mut)}code{background:var(--soft);padding:1px 5px;border-radius:5px;font-size:12px}
</style></head><body><main>
<h1>Try the Althais MVP</h1>
<p class=lede>A made-up clinic to click through: trial matching, task mining, and autofill across systems. Everything here is invented, and nothing leaves this test site.</p>
<div id=msg class=msg></div>
<div class=hero><div><b>1 · Load the demo clinic</b><p id=heroTxt>Loads three made-up billers' recorded work, a sponsor protocol, and 120 made-up patients with their problems, medicines and Quest labs.</p>
<div class=bar><i id=prog></i></div></div><button class=go id=load>Load the demo clinic</button></div>
<div class=steps>
<section class=step id=s-trials><h2><span class=num>2</span>Match patients to a trial</h2>
<p class=what>The sponsor's criteria, checked against every patient's record, most likely first.</p>
<ul class=look><li>It opens on the uploaded protocol, <b>EXM-401-302</b> (marked "Yours")</li><li>The tiles: may be eligible, chart review, <b>near misses</b> (one lab away)</li><li>The ranked list: each patient's match and what's missing from the record</li><li>Download the <b>sponsor's log</b>: no names or MRNs in it</li></ul>
<span class=state></span><div class=row><a class="btn p" href="/v4/emr/trials" target=_top>Open Trial eligibility</a><a class=btn href="/static/demo/example-protocol.pdf" target=_blank>See the protocol (PDF)</a></div></section>
<section class=step id=s-mining><h2><span class=num>3</span>See where staff time goes</h2>
<p class=what>From the screens billers agreed to record: repeated tasks, hours a week, and the same field typed into two systems.</p>
<ul class=look><li>Hours a week per task, most first</li><li>The yellow note: <b>Member ID typed twice</b> in every run</li><li>The process map: every screen and what came next</li></ul>
<span class=state></span><div class=row><a class="btn p" href="/v4/emr/task-mining" target=_top>Open Task mining</a></div></section>
<section class=step id=s-autofill><h2><span class=num>4</span>Stop the re-typing</h2>
<p class=what>Task mining's finding, turned into setups: which fields, which sites. Then fill a spreadsheet from the records.</p>
<ul class=look><li>Top of the page: <b>what was typed twice</b> and which sites still need setting up</li><li>Record sets: <b>Demo clinic patients</b></li><li>Fill an Excel template: try the <b>example referral log</b> with records "Demo clinic patients"</li></ul>
<span class=state></span><div class=row><a class="btn p" href="/v4/emr/autofill" target=_top>Open Autofill</a><a class=btn href="/static/demo/referral-log-template.xlsx" download>Example template (.xlsx)</a></div></section>
<section class=step id=s-capture><h2><span class=num>5</span>Chart → payer portal, in the browser</h2>
<p class=what>With the Althais extension: read a patient off the EHR chart, then fill a payer portal whose labels are all different.</p>
<ul class=look><li>Extension › Autofill › server <code id=host></code>, then pair</li><li>On the <b>made-up chart</b>: <i>Capture from this page</i></li><li>On the <b>made-up portal</b>: <i>Fill this page</i>. About 10 fields fill; nothing is submitted</li></ul>
<span class=state></span><div class=row><a class="btn p" href="/static/mock-emr/patient.html" target=_blank>Made-up chart</a><a class=btn href="/static/mock-emr/portal.html" target=_blank>Made-up payer portal</a></div>
<p class=fine id=extNote></p></section>
</div>
<p class=fine style="margin-top:18px">Pilot readiness (Settings › Pilot readiness) shows what a real clinic still needs before the pilot: BAA, staff consent, files. On the test site most of it stays red, on purpose.</p>
</main>
<script>
if(window.top!==window)document.documentElement.classList.add('framed');
const $=s=>document.querySelector(s);
function msg(t,err){const m=$('#msg');m.textContent=t;m.className='msg'+(err?' err':'');m.style.display=t?'block':'none'}
async function j(u,o){const r=await fetch(u,Object.assign({credentials:'same-origin'},o||{}));const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||d.detail||('HTTP '+r.status));return d}
function mark(id,done,txt){const s=$(id);s.classList.toggle('done',done);s.querySelector('.state').textContent=txt}
function show(st){
  const t=st.trials,m=st.mining,a=st.autofill,c=st.capture;
  mark('#s-trials',t.protocols.length>0&&t.patients>0,t.patients?(t.patients+' patients · '+t.protocols.length+' uploaded protocol'+(t.protocols.length==1?'':'s')):'Needs the demo clinic');
  mark('#s-mining',m.steps>0,m.steps?m.steps.toLocaleString()+' recorded steps':'Needs the demo clinic');
  mark('#s-autofill',a.demo,a.demo?'Demo record set ready':'Needs the demo clinic');
  mark('#s-capture',c.records>0,c.records?(c.records+' captured from the browser'):'Not tried yet');
  const n=[t.patients>0,m.steps>0,a.demo,c.records>0].filter(Boolean).length;$('#prog').style.width=(n*25)+'%';
  const loaded=t.patients>0&&m.steps>0&&a.demo;$('#load').textContent=loaded?'Reload the demo clinic':'Load the demo clinic';
  if(!st.allowed){$('#load').disabled=true;$('#heroTxt').textContent='The demo clinic loads only on the test site (test.althais.com) or for a clinic in test mode.'}
}
async function refresh(){try{show(await j('/api/try/status'))}catch(e){msg(e.message,true)}}
$('#load').onclick=async()=>{const b=$('#load');b.disabled=true;b.textContent='Loading…';msg('');
  try{const r=await j('/api/try/load',{method:'POST'});show(r.status);msg('Loaded: '+r.trials.patients+' made-up patients, the protocol '+r.trials.protocol+', '+(r.status.mining.steps).toLocaleString()+' recorded steps, and '+r.autofill.records+' records for autofill. Start with step 2.')}
  catch(e){msg(e.message,true);b.textContent='Load the demo clinic'}finally{b.disabled=false}};
const h=location.host;$('#host').textContent='https://'+h;
if(!/althais\\.com$/.test(location.hostname))$('#extNote').textContent='The extension talks only to althais.com addresses: use test.althais.com for this step.';
refresh();window.addEventListener('focus',refresh);
</script></body></html>"""
