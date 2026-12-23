"""
agent_review.py: the review queue for the Althais agents (agent_loop.py), and its API.

/agent-review (inside the app at /v4/revenue/review)
    Upload a test 835/837, see the agents' proposals (the claim as sent vs. as the agent would correct it, the evidence,
    the dollars, and the rules/model/profile versions), then Approve, Edit or Reject (with a reason). Approving sends the
    fix once, to the sandbox or Claim.MD's test account. Ledger: expected vs. paid. Activity: the audit log.

Billers and admins only. Every query is scoped to the person's clinic (agent_loop.scope), which on Postgres also turns
on that clinic's row-level security.
"""
from __future__ import annotations

import html
import json
import os
from typing import List

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select

import agent_loop as al
import lost_money as lm

router = APIRouter()


def _db():
    from auth import get_db
    yield from get_db()


def _who(request: Request, db, level: str = "biller"):
    """(user, org, error response)."""
    from auth import ROLE_LEVELS, current_user
    import billing_activation as ba
    u = current_user(request, db)
    if not u:
        return None, None, JSONResponse({"error": "Not signed in."}, status_code=401)
    if ROLE_LEVELS.get(u.role or "viewer", 0) < ROLE_LEVELS[level]:
        return u, None, JSONResponse({"error": "Billers and admins only."}, status_code=403)
    org = ba.org_of(u)
    if org.startswith("user:"):
        return u, None, JSONResponse({"error": "Add your clinic's name in Settings first."}, status_code=400)
    al.scope(db, org)
    return u, org, None


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}


def _err(e: Exception, code: int = 400):
    return JSONResponse({"error": str(e)}, status_code=code)


@router.post("/api/agent/upload")
async def upload(request: Request, files: List[UploadFile] = File(...), db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    import agent_rollout
    if not al.is_sandbox(org) and not agent_rollout.baa_on_file(db, org):
        return JSONResponse({"error": "Record the signed BAA at Clinic setup before uploading patient files."}, status_code=403)
    pairs, total = [], 0
    for f in files[:200]:
        data = await f.read(lm.MAX_FILE + 1)
        total += len(data)
        if total > lm.MAX_TOTAL:
            return JSONResponse({"error": "Too much in one go: split the upload."}, status_code=413)
        pairs.append((os.path.basename(f.filename or "file"), data))
    t = al.on_upload(db, org, u.email, pairs)
    al.scope(db, org)
    t = db.get(al.AgentTask, t.id)
    return {"task": t.id, "status": t.status, "error": t.error, "proposals": _proposals(db, org, "open")}


def _proposals(db, org, status: str = "") -> list:
    q = select(al.AgentProposal).where(al.AgentProposal.org_key == org)
    if status:
        q = q.where(al.AgentProposal.status == status)
    return [al.proposal_view(p) for p in db.scalars(q.order_by(al.AgentProposal.dollars.desc(), al.AgentProposal.id).limit(500)).all()]


@router.get("/api/agent/proposals")
def proposals(request: Request, status: str = "open", db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    import agent_rollout
    subs = {s.proposal_id: s for s in db.scalars(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org)).all()}
    real = not al.is_sandbox(org)
    if status == "ready":                              # handed off: approved, and the clinic hasn't sent it yet
        out = [p for p in _proposals(db, org) if p["id"] in subs and subs[p["id"]].status == "ready"]
        for p in out:
            p.update(agent_rollout.card(db, org, p["id"]))
        out.sort(key=lambda p: p["deadline"] or "9999")
    else:
        out = _proposals(db, org, "" if status == "all" else status)
    for p in out:
        p["attest"] = agent_rollout.coding_changes(p["edits"]) if real else []
        s = subs.get(p["id"])
        p["submission"] = {"id": s.id, "status": s.status, "environment": s.environment, "reference": s.reference, "message": s.message} if s else None
    return {"proposals": out, "connector": _connector_label(org)}


def _connector_label(org: str) -> str:
    c = al.phase1_connector(org)
    return c.label if c is not None else "your own billing system (Althais prepares each fix; you send it)"


@router.post("/api/agent/proposals/{pid}/approve")
async def approve(pid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    body = await _body(request)
    if body.get("confirm") is not True:
        return JSONResponse({"error": "Confirm to approve and send."}, status_code=400)
    try:
        al.decide(db, org, pid, u.email, "approve", body.get("reason") or "", attested=body.get("attest") is True)
        return al.submit(db, org, pid, u.email)
    except LookupError as e:
        return _err(e, 404)
    except al.IllegalTransition as e:
        return _err(e, 409)
    except ValueError as e:
        return _err(e)


@router.post("/api/agent/proposals/{pid}/edit")
async def edit(pid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    body = await _body(request)
    if body.get("confirm") is not True:
        return JSONResponse({"error": "Confirm to approve the edited claim and send it."}, status_code=400)
    try:
        al.decide(db, org, pid, u.email, "edit", body.get("reason") or "", body.get("edits"), attested=body.get("attest") is True)
        return al.submit(db, org, pid, u.email)
    except LookupError as e:
        return _err(e, 404)
    except al.IllegalTransition as e:
        return _err(e, 409)
    except ValueError as e:
        return _err(e)


@router.post("/api/agent/proposals/{pid}/reject")
async def reject(pid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    body = await _body(request)
    try:
        p = al.decide(db, org, pid, u.email, "reject", body.get("reason") or "")
        return {"ok": True, "status": p.status}
    except LookupError as e:
        return _err(e, 404)
    except al.IllegalTransition as e:
        return _err(e, 409)
    except ValueError as e:
        return _err(e)


@router.post("/api/agent/proposals/{pid}/send")
async def resend(pid: int, request: Request, db=Depends(_db)):
    """Retry the send of an approved proposal (after configuring the test clearinghouse, or a definite failure)."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    body = await _body(request)
    if body.get("confirm") is not True:
        return JSONResponse({"error": "Confirm to send."}, status_code=400)
    try:
        return al.submit(db, org, pid, u.email)
    except LookupError as e:
        return _err(e, 404)
    except al.IllegalTransition as e:
        return _err(e, 409)


@router.get("/api/agent/tasks")
def tasks(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    rows = db.scalars(select(al.AgentTask).where(al.AgentTask.org_key == org).order_by(al.AgentTask.id.desc()).limit(200)).all()
    return {"tasks": [{"id": t.id, "type": t.type, "status": t.status, "retries": t.retries, "error": t.error, "profileVersion": t.profile_version,
                       "rulesVersion": t.rules_version, "created": t.created_at.isoformat(timespec="seconds") + "Z"} for t in rows]}


@router.post("/api/agent/tasks/{tid}/retry")
async def retry(tid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    t = db.scalar(select(al.AgentTask).where(al.AgentTask.org_key == org, al.AgentTask.id == tid))
    if t is None:
        return JSONResponse({"error": "No such task."}, status_code=404)
    try:
        al.move(db, t, "queued", u.email)
        db.commit()
    except al.IllegalTransition as e:
        return _err(e, 409)
    t = al.run_task(db, t, u.email)
    return {"id": t.id, "status": t.status, "error": t.error}


@router.get("/api/agent/ledger")
def ledger(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return al.ledger_view(db, org)


@router.get("/api/agent/audit")
def audit_log(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    rows = db.scalars(select(al.AgentAudit).where(al.AgentAudit.org_key == org).order_by(al.AgentAudit.id.desc()).limit(300)).all()
    return {"verify": al.verify_audit(db, org),
            "rows": [{"id": r.id, "at": r.at.isoformat(timespec="seconds") + "Z", "actor": r.actor, "action": r.action, "task": r.task_id,
                      "proposal": r.proposal_id, "model": r.model, "version": r.version, "inputHash": r.input_hash[:12], "detail": r.detail}
                     for r in rows]}


@router.get("/api/agent/profile")
def get_profile(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    v, data = al.current_profile(db, org)
    return {"version": v, "profile": data}


@router.put("/api/agent/profile")
async def put_profile(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    body = await _body(request)
    try:
        v = al.save_profile(db, org, body.get("profile"), u.email, str(body.get("note") or ""))
        db.commit()
    except ValueError as e:
        return _err(e)
    return {"version": v}


@router.get("/api/admin/agent/status")
def admin_status(request: Request, db=Depends(_db)):
    from auth import require_admin
    try:
        require_admin(request)
    except Exception:
        return JSONResponse({"error": "Admins only."}, status_code=403)
    import ai_client
    return {"rls": al.rls_status(db), "rulesVersion": al.RULES_VERSION, "model": al.MODEL,
            "testClearinghouse": bool(os.environ.get("CLAIMMD_TEST_ACCOUNT_KEY")), "ai": ai_client.status() if hasattr(ai_client, "status") else {}}


@router.get("/api/agent/summary")
def pipeline(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return al.summary(db, org)


@router.post("/api/agent/demo/reset")
async def demo_reset(request: Request, db=Depends(_db)):
    """Test-mode clinics only: clear and load the demo claims."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if (await _body(request)).get("confirm") is not True:
        return JSONResponse({"error": "Confirm to reset the test clinic."}, status_code=400)
    try:
        return al.reset_demo(db, org, u.email)
    except PermissionError as e:
        return _err(e, 403)


@router.post("/api/agent/demo/answer")
def demo_answer(request: Request, db=Depends(_db)):
    """Test-mode clinics only: the payer's answer to everything sent."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    try:
        return al.simulate_answer(db, org, u.email)
    except PermissionError as e:
        return _err(e, 403)


@router.get("/api/agent/proposals/{pid}/letter.pdf")
def letter_pdf(pid: int, request: Request, db=Depends(_db)):
    from fastapi.responses import Response
    import recovery
    u, org, bad = _who(request, db)
    if bad:
        return bad
    p = db.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.id == pid))
    if p is None or p.kind not in al.LETTER_KINDS:
        return JSONResponse({"error": "No such letter."}, status_code=404)
    text_ = al.proposal_view(p)["letter"]
    al.audit(db, org, u.email, "letter_downloaded", task_id=p.task_id, proposal_id=p.id)
    db.commit()
    return Response(recovery.letter_pdf(text_), media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=appeal-{p.id}.pdf", "Cache-Control": "no-store"})


@router.get("/api/agent/playbooks")
def playbooks(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    rows = db.scalars(select(al.PlaybookRule).where(al.PlaybookRule.org_key == org).order_by(al.PlaybookRule.status, al.PlaybookRule.support.desc())).all()
    return {"rules": [al.rule_view(r) for r in rows], "minSupport": al.MIN_SUPPORT}


@router.post("/api/agent/playbooks/{rid}/{action}")
def playbook_decide(rid: int, action: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        r = al.set_rule(db, org, rid, {"activate": "active", "dismiss": "dismissed"}.get(action, ""), u.email)
        return al.rule_view(r)
    except LookupError as e:
        return _err(e, 404)
    except ValueError as e:
        return _err(e)


def _note_text(name: str, data: bytes) -> str:
    """A visit note from an upload: text, or the text layer of a PDF."""
    if (name or "").lower().endswith(".pdf") or data[:4] == b"%PDF":
        import io
        from pypdf import PdfReader
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(data)).pages[:20])
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return ""


@router.post("/api/agent/proposals/{pid}/note")
async def attach_note(pid: int, request: Request, db=Depends(_db)):
    """Attach the visit note to a letter proposal (pasted text as JSON, or a .txt/.pdf file) and redraft it from the chart."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if (request.headers.get("content-type") or "").startswith("multipart/"):
        form = await request.form()
        f = form.get("file")
        if f is None:
            return JSONResponse({"error": "Choose the note file."}, status_code=400)
        data = await f.read(5_000_001)
        if len(data) > 5_000_000:
            return JSONResponse({"error": "That file is too large for a visit note."}, status_code=413)
        text_ = _note_text(f.filename or "", data)
    else:
        text_ = str((await _body(request)).get("text") or "")
    try:
        p = al.attach_note(db, org, pid, text_, u.email)
        al.scope(db, org)
        return al.proposal_view(p)
    except LookupError as e:
        return _err(e, 404)
    except al.IllegalTransition as e:
        return _err(e, 409)
    except ValueError as e:
        return _err(e)


@router.get("/api/agent/demo/chart")
def demo_chart(request: Request, db=Depends(_db)):
    """Test mode only: the made-up chart that goes with the test clinic's appeal (claim DEMO1007)."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if not al.is_sandbox(org):
        return JSONResponse({"error": "Test mode only."}, status_code=403)
    return {"text": al.demo_chart()}


@router.post("/api/admin/agent/eval")
async def admin_eval(request: Request, db=Depends(_db)):
    """Run the agents' eval on the server, against the real model for the appeal suite. Made-up cases only, so it runs
    even while the agents' model is off for clinics. Admins only."""
    import asyncio
    from auth import require_admin
    try:
        require_admin(request)
    except Exception:
        return JSONResponse({"error": "Admins only."}, status_code=403)
    import agent_eval
    suite = str((await _body(request)).get("suite") or "appeals")
    if suite == "rules":
        r = await asyncio.to_thread(agent_eval.score)
        return {k: v for k, v in r.items()}
    if suite == "appeals":
        import ai_client
        if ai_client.PROVIDER != "vertex":
            return JSONResponse({"error": f"The live eval runs on Vertex only (AI_PROVIDER is {ai_client.PROVIDER})."}, status_code=400)
        return await asyncio.to_thread(agent_eval.score_appeals, None, True)
    return JSONResponse({"error": "suite is appeals or rules."}, status_code=400)


# ── the page ──

PAGE = """<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Agent review</title><style>/*STYLE*/
[hidden]{display:none!important}
.tabs{display:flex;gap:6px;margin:14px 0}.tabs button{background:var(--card);color:var(--ink);border:1px solid var(--line)}
.tabs button.on{background:var(--ink);color:#fff}
.drop{border:1px dashed var(--line);border-radius:3px;padding:18px;text-align:center;color:var(--ink2);background:var(--card);cursor:pointer}
.prop{border:1px solid var(--line);border-radius:4px;padding:14px 16px;margin:12px 0;background:var(--card)}
.prop h3{margin:0 0 4px;font-size:16px}.cols{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:10px 0}
.lines div{font:13px ui-monospace,Menlo,monospace;padding:2px 0}.chg{background:var(--accent-soft);font-weight:600}
.ev{font-size:13.5px;color:var(--ink2)}.ver{font-size:12px;color:var(--muted);margin-top:8px}
.flag{font-size:13px;color:var(--bad)}.bar{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;align-items:center}
button.ghost{background:var(--card);color:var(--ink);border-color:var(--line)}button.bad{background:var(--bad);border-color:var(--bad)}
textarea,input.ed{font:13px inherit;border:1px solid var(--line);border-radius:3px;padding:6px;width:100%}
.strip{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin:12px 0}.st{background:var(--card);border:1px solid var(--line);border-radius:4px;padding:10px 12px}
.st .k{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em}.st .v{font-size:22px;font-weight:600}.st .s{font-size:13px;color:var(--ink2)}
.st.paid{border-color:var(--good)}.st.paid .v{color:var(--good)}
.testbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;background:var(--accent-soft);border-radius:4px;padding:8px 12px;margin:8px 0;font-size:14px}
.letter{white-space:pre-wrap;font:13px/1.55 ui-monospace,Menlo,monospace;background:#fff;border:1px solid var(--line);border-radius:3px;padding:12px;max-height:420px;overflow:auto}
mark{background:#fde68a}.chart{background:#f0fdf4;border-left:3px solid var(--good);padding:8px 12px;margin:8px 0;font-size:13.5px}.chart div{margin:3px 0}.muted{color:var(--muted)}a.btn{display:inline-block;padding:6px 12px;border:1px solid var(--line);border-radius:3px;text-decoration:none;color:var(--ink);font-size:14px}
.ro{border:1px solid var(--line);border-radius:4px;background:var(--card);padding:10px 14px;margin:10px 0;font-size:14px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}.ro.off{border-color:var(--bad)}.ro span{flex:1;min-width:240px}
.sent a.btn{font-size:13px;padding:6px 12px;line-height:1.35}.steps{margin:10px 0;padding-left:22px;font-size:14px}.steps li{padding:3px 0}.att{display:flex;gap:8px;align-items:flex-start;font-size:14px;margin-top:10px}.att input{margin-top:3px}
.sent{display:flex;gap:8px;flex-wrap:wrap;align-items:end;margin-top:10px;font-size:13px}.sent input{font:14px inherit;padding:5px 7px;border:1px solid var(--line);border-radius:3px;background:var(--card);color:var(--ink)}
.ok{color:var(--good)}.err{color:var(--bad)}.pill{display:inline-block;padding:1px 8px;border-radius:9px;background:var(--accent-soft);font-size:12px}
</style></head><body><main>
<h1>Agent review</h1>
<p class=sub>The agents read your payment files, find claims they can fix, and propose the fix: a corrected claim, or an appeal letter. Nothing goes out until you approve it. Fixes go to <b id=conn>…</b>.</p>
<div class=ro id=ro hidden></div>
<div class=strip id=strip></div>
<div class=testbar id=testbar hidden><b>Test mode</b> · made-up claims, nothing reaches a payer
<button class=ghost onclick=rs()>Reset the test clinic</button><button class=ghost onclick=sa()>Simulate the payer's answer</button></div>
<div class=drop id=drop>Drop 835 / 837 files here, or click to choose<input id=pick type=file multiple hidden></div>
<p id=msg></p>
<div class=tabs><button data-t=queue class=on>Review queue</button><button data-t=ready id=rtab hidden>Ready to send</button><button data-t=done>Decided</button><button data-t=ledger>Ledger</button><button data-t=playbooks>Playbooks</button><button data-t=activity>Activity</button></div>
<div id=out></div>
<p class=more>/*CPT*/</p>
<script>
const $=i=>document.getElementById(i),e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const m=v=>'$'+Number(v||0).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});let tab='queue';
async function j(u,o){const r=await fetch(u,Object.assign({credentials:'same-origin'},o||{}));const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||r.status);return d}
const post=(u,b)=>j(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});
const ln=(l,o)=>{const k=l.code+(l.mods.length?'-'+l.mods.join('-'):'');const same=o&&o.some(x=>x.code===l.code&&x.mods.join()===l.mods.join());
return `<div class='${same?'':'chg'}'>${e(k)} &nbsp; ${l.units} × ${m(l.charge)}</div>`};
const fx=r=>{if(!r||r==='resend')return 'send it again';const a=r.split(':');if(a[0]==='add_modifier')return `add modifier ${a[2]} to ${a[1]}`;if(a[0]==='add_line')return `add ${a[1]}`;return r};
function lcard(p){const sub=p.submission;const hl=t=>e(t).replace(/\[([^\]]{2,300})\]/g,'<mark>[$1]</mark>');
let h=`<div class=prop id=p${p.id}><h3>${e(p.kind==='reconsideration'?'Reconsideration letter':'Appeal letter')} · ${e(p.payer)} · ${m(p.dollars)}</h3>
<div class=ev>Claim ${e(p.claimRef)} · visit ${e(p.dos)} · ${e((p.evidence||{}).finding)}</div>
<pre class=letter>${hl(p.letter)}</pre>
${p.placeholders.length?`<div class=flag>${p.placeholders.length} part(s) in brackets to fill before it can be approved.</div>`:''}
${(p.flags||[]).map(f=>`<div class=flag>${f.severity==='error'?'Blocked: ':'Note: '}${e(f.message)}</div>`).join('')}
${p.chartQuotes&&p.chartQuotes.length?`<div class=chart><b>From the chart</b> <span class=muted>(${e(p.noteSource)})</span>${p.chartQuotes.map(q=>`<div>“${e(q)}”</div>`).join('')}</div>`:''}
${p.citations.length?`<div class=ev>References: ${p.citations.map(e).join(', ')}</div>`:''}
<div class=ver>Written by: ${e(p.model)}${p.promptVersion?' · prompt '+e(p.promptVersion):''} · rules ${e(p.rulesVersion)} · clinic profile v${p.profileVersion} · task ${p.taskId}</div>
<div class=bar><a class='btn ghost' href='/api/agent/proposals/${p.id}/letter.pdf'>Download PDF</a>`;
if(p.status==='open'){h+=`<button onclick=ap(${p.id}) ${p.blocked||p.placeholders.length?'disabled title="Fill the brackets or fix the flagged parts first (Edit)"':''}>Approve letter</button>
<button class=ghost onclick=le(${p.id})>Edit</button><button class=ghost onclick=nt(${p.id})>${p.noteSource?'Replace the visit note':'Attach the visit note'}</button><button class=ghost onclick=rj(${p.id})>Reject</button><span id=r${p.id}></span></div><div id=x${p.id}></div>`}
else{h+=`<span class=pill>${e(p.status)}</span> by ${e(p.decidedBy)} ${p.reason?'· '+e(p.reason):''} ${sub?'· '+e(sub.message):''}</div>`}
return h+'</div>'}
function nt(id){$('x'+id).innerHTML=`<p class=ev>Paste the visit note, or upload it (.txt or .pdf). Patient identity is removed before the AI reads it, and every point the letter makes must quote the note word for word.</p>
<textarea id=n${id} rows=8 placeholder="Paste the whole visit note"></textarea>
<div class=bar><input type=file id=nf${id} accept=".txt,.pdf,text/plain,application/pdf"><button onclick=nt2(${id})>Redraft from the chart</button>${window.TEST?`<button class=ghost onclick=tc(${id})>Use the made-up test chart</button>`:''}</div>`}
async function tc(id){try{const d=await j('/api/agent/demo/chart');$('n'+id).value=d.text}catch(x){$('r'+id).innerHTML='<span class=err>'+e(x.message)+'</span>'}}
function nt2(id){const f=$('nf'+id).files[0];$('r'+id).textContent='Reading the chart and redrafting…';
act(id,()=>{if(f){const fd=new FormData();fd.append('file',f,f.name);return j(`/api/agent/proposals/${id}/note`,{method:'POST',body:fd})}
return post(`/api/agent/proposals/${id}/note`,{text:$('n'+id).value})})}
function le(id){const p=P[id];$('x'+id).innerHTML=`<p class=ev>Fill every [bracket] from the chart or the payer, and change anything you'd say differently.</p>
<textarea id=l${id} rows=18>${e(p.letter)}</textarea><input class=ed id=w${id} placeholder="What did you change, and why?"><div class=bar><button onclick=le2(${id})>Approve this letter</button></div>`}
function le2(id){act(id,()=>post(`/api/agent/proposals/${id}/edit`,{confirm:true,edits:[{op:'letter',text:$('l'+id).value}],reason:$('w'+id).value}))}
function card(p){if(p.letter)return lcard(p);const ev=p.evidence||{};const sub=p.submission;
let h=`<div class=prop id=p${p.id}><h3>${e(p.kind==='resend'?'Send again':'Corrected claim')} · ${e(p.payer)} · ${m(p.dollars)}</h3>
<div class=ev>Claim ${e(p.claimRef)} · visit ${e(p.dos)} · ${e(ev.finding)}</div>
<div class=cols><div><b>As sent</b><div class=lines>${p.oldLines.map(l=>ln(l,p.newLines)).join('')}</div></div>
<div><b>As the agent would send it</b><div class=lines>${p.newLines.map(l=>ln(l,p.oldLines)).join('')}</div></div></div>
<div class=ev><b>Why:</b> ${e(ev.why)}<br><b>Payer said:</b> ${ev.carc?e(ev.carc)+' '+e(ev.carcText):'nothing yet'} · <b>Fix:</b> ${e(fx(ev.rule))}</div>
${(p.flags||[]).map(f=>`<div class=flag>${f.severity==='error'?'Blocked: ':'Check: '}${e(f.message)}</div>`).join('')}
<div class=ver>Rules ${e(p.rulesVersion)} · model: ${e(p.model)} · clinic profile v${p.profileVersion} · task ${p.taskId}</div>`;
if(p.status==='open'){h+=`${p.attest.length&&!p.blocked?`<label class=att><input type=checkbox id=a${p.id}> I checked the visit note, and it supports ${e(p.attest.join(' and '))}.</label>`:''}
<div class=bar><button onclick=ap(${p.id}) ${p.blocked?'disabled title="The rules engine found a problem"':''}>${window.TEST?'Approve and send':'Approve'}</button>
<button class=ghost onclick=ed(${p.id})>Edit</button><button class='ghost' onclick=rj(${p.id})>Reject</button><span id=r${p.id}></span></div><div id=x${p.id}></div>`}
else{h+=`<div class=bar><span class=pill>${e(p.status)}</span> by ${e(p.decidedBy)} ${p.reason?'· '+e(p.reason):''}
${sub?` · send: <b class='${sub.status==='sent'?'ok':'err'}'>${e(sub.status)}</b> ${e(sub.environment)} ${e(sub.reference)}`:''}
${(p.status==='approved'||p.status==='edited')&&(!sub||sub.status==='failed')?`<button class=ghost onclick=sd(${p.id})>${window.TEST?'Send':'Prepare to send'}</button><span id=r${p.id}></span>`:''}</div>
${sub&&sub.message?`<div class=ev>${e(sub.message)}</div>`:''}`}
return h+'</div>'}
function rcard(p){const L=!!p.letter;return `<div class=prop id=p${p.id}><h3>${L?'Letter':p.kind==='resend'?'Send again':'Corrected claim'} · ${e(p.payer)} · ${m(p.dollars)}</h3>
<div class=ev>Claim ${e(p.claimRef)} · visit ${e(p.dos)} · approved by ${e(p.decidedBy)}${p.deadline?` · <b>payer deadline ${e(p.deadline)}</b>`:''}</div>
<ol class=steps>${p.steps.map(s=>`<li>${e(s)}</li>`).join('')}</ol>
<div class=sent><label>Date sent<br><input type=date id=d${p.id} value="${today()}" max="${today()}"></label>${L?'':`<label>New claim number, if your system gave one<br><input id=c${p.id} maxlength=64></label>`}
<button onclick=sn(${p.id})>I sent it</button><a class='btn ghost' href='/api/agent/proposals/${p.id}/${L?'letter.pdf':'claim.837'}'>Download ${L?'the letter':'the claim file (837)'}</a><button class=ghost onclick=wd(${p.id})>Not sending</button></div><div id=r${p.id}></div></div>`}
const today=()=>{const t=new Date();return new Date(t-t.getTimezoneOffset()*6e4).toISOString().slice(0,10)};
function sn(id){const c=$('c'+id);act(id,()=>post(`/api/agent/proposals/${id}/sent`,{confirm:true,sent_on:$('d'+id).value,claim_number:c?c.value:''}))}
function wd(id){const r=prompt('Why is this one not being sent?');if(r)act(id,()=>post(`/api/agent/proposals/${id}/withdraw`,{reason:r}))}
async function ro(){try{const s=await j('/api/agent/rollout'),b=$('ro');$('rtab').hidden=s.test_mode;$('rtab').textContent='Ready to send'+(s.results.ready?` (${s.results.ready})`:'');
const btn=s.admin&&!(s.paused&&s.paused_by_althais)?`<button class=ghost onclick=pz(${!s.paused})>${s.paused?'Turn the agents back on':'Pause the agents'}</button>`:'';
const t=s.paused?e(s.pause_reason?`Agents paused${s.paused_by_althais?' by Althais':''}: ${s.pause_reason}`:`Agents paused${s.paused_by_althais?' by Althais':''}.`):s.stage==='shadow'?'<b>Shadow mode.</b> Review the proposals as you normally would. Nothing is prepared or sent yet; your decisions show how often the agents get it right.':
s.stage==='pilot'?`<b>Pilot.</b> ${s.today} of ${s.cap} fixes prepared today.`:'<b>Live.</b>';
b.className='ro'+(s.paused?' off':'');b.innerHTML=`<span>${t}</span>${btn}`;b.hidden=s.test_mode&&!s.paused}catch(x){}}
async function pz(on){let r='';if(on){r=prompt('Pause every agent at this clinic? Add a reason if you like.');if(r===null)return}try{await post('/api/agent/rollout/'+(on?'pause':'resume'),{reason:r});load()}catch(x){$('msg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}
async function strip(){try{const s=await j('/api/agent/summary');const st=(k,l,x,c)=>`<div class='st ${c||''}'><div class=k>${l}</div><div class=v>${k==='paid'?m(x.dollars):x.count}</div><div class=s>${k==='paid'?x.count+' claim(s)':m(x.dollars)}</div></div>`;
$('strip').innerHTML=st('found','Found',s.found)+st('proposed','Proposed',s.proposed)+st('approved','Approved',s.approved)+st('sent','Sent, waiting',s.sent)+st('paid','Paid',s.paid,'paid');
$('testbar').hidden=!s.testMode;window.TEST=s.testMode}catch(x){}}
async function rs(){if(!confirm('Reset the test clinic and load the demo claims?'))return;$('msg').textContent='Resetting…';try{const d=await post('/api/agent/demo/reset',{confirm:true});$('msg').textContent=d.proposals+' proposals ready.';tab='queue';sel();load()}catch(x){$('msg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}
async function sa(){$('msg').textContent='The payer is answering…';try{const d=await post('/api/agent/demo/answer');$('msg').textContent=d.answered?d.answered+' test payment(s) received and reconciled.':'Nothing is waiting on the payer.';tab='ledger';sel();load()}catch(x){$('msg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}
function sel(){document.querySelectorAll('.tabs button').forEach(x=>x.classList.toggle('on',x.dataset.t===tab))}
async function load(){ro();await strip();const o=$('out');o.innerHTML='Loading…';try{
if(tab==='ready'){const d=await j('/api/agent/proposals?status=ready');$('conn').textContent=d.connector;
o.innerHTML=d.proposals.length?d.proposals.map(rcard).join(''):'<p class=sub>Nothing ready. Approved fixes appear here with the exact steps to send them.</p>'}
else if(tab==='queue'||tab==='done'){const d=await j('/api/agent/proposals?status='+(tab==='queue'?'open':'all'));$('conn').textContent=d.connector||'nowhere yet (set up the test clearinghouse)';
const ps=tab==='queue'?d.proposals:d.proposals.filter(p=>p.status!=='open');window.P={};ps.forEach(p=>P[p.id]=p);
o.innerHTML=ps.length?ps.map(card).join(''):'<p class=sub>Nothing waiting. Upload payment files above.</p>'}
else if(tab==='ledger'){const d=await j('/api/agent/ledger');const t=d.totals;
o.innerHTML=`<div class=cards><div class='card hero'><div class=k>Paid on fixes</div><div class=v>${m(t.paid)}</div><div class=s>of ${m(t.expected)} expected, reconciled</div></div>
<div class=card><div class=k>Sent</div><div class=v>${t.sent}</div><div class=s>${t.waiting} waiting on the payer</div></div></div>
<div class=wrap><table><tr><th>Claim</th><th>Payer</th><th>Sent</th><th>Status</th><th>Payment file</th><th class=n>Expected</th><th class=n>Paid</th></tr>
${d.rows.map(r=>`<tr><td>${e(r.claimRef)} ${e(r.code)}</td><td>${e(r.payer)}</td><td>${e(r.sentDay)}</td><td>${e(r.status)} ${e(r.carc)}</td><td>${e(r.remitDate)}</td><td class=n>${m(r.expected)}</td><td class=n>${m(r.paid)}</td></tr>`).join('')}</table></div>`}
else if(tab==='playbooks'){const d=await j('/api/agent/playbooks');
o.innerHTML=`<p class=sub>When billers make the same edit, or reject the same kind of proposal, ${d.minSupport} or more times for a payer, the agents suggest a rule for this clinic. An admin turns it on; from then on every proposal follows it.</p>`+
(d.rules.length?d.rules.map(r=>`<div class=prop><h3>${e(r.text)}</h3><div class=ev>Seen ${r.support} times · ${e(r.status)}${r.decidedBy?' by '+e(r.decidedBy):''}</div>
${r.examples.filter(x=>x.reason).slice(0,3).map(x=>`<div class=ev>“${e(x.reason)}”</div>`).join('')}
${r.status==='suggested'?`<div class=bar><button onclick="pb(${r.id},'activate')">Turn on</button><button class=ghost onclick="pb(${r.id},'dismiss')">Dismiss</button></div>`:''}</div>`).join(''):'<p class=sub>No rules yet. They come from your billers’ decisions in the queue.</p>')}
else{const d=await j('/api/agent/audit');o.innerHTML=`<p class='${d.verify.ok?'ok':'err'}'>${d.verify.ok?'Log intact: '+d.verify.rows+' entries, hash chain verified.':'Log check failed at entry '+d.verify.brokenAt+': '+e(d.verify.why)}</p>
<div class=wrap><table><tr><th>When</th><th>Who</th><th>What</th><th>Task</th><th>Proposal</th><th>Version</th><th>Detail</th></tr>
${d.rows.map(r=>`<tr><td style='white-space:nowrap'>${e(r.at)}</td><td>${e(r.actor)}</td><td>${e(r.action)}</td><td>${r.task||''}</td><td>${r.proposal||''}</td><td>${e(r.version)}</td><td>${e(r.detail)}</td></tr>`).join('')}</table></div>`}
}catch(x){o.innerHTML='<p class=err>'+e(x.message)+'</p>'}}
async function act(id,f){const s=$('r'+id)||$('msg');try{const d=await f();s&&(s.textContent=d.message||d.status||'Done');setTimeout(load,600)}catch(x){(s||$('msg')).innerHTML='<span class=err>'+e(x.message)+'</span>'}}
function ap(id){const c=$('a'+id);if(c&&!c.checked){$('r'+id).innerHTML='<span class=err>Check the visit note, then tick the box.</span>';return}
if(confirm(window.TEST?'Approve this corrected claim and send it to '+$('conn').textContent+'?':'Approve this fix?'))act(id,()=>post(`/api/agent/proposals/${id}/approve`,{confirm:true,attest:!!(c&&c.checked)}))}
function sd(id){if(!window.TEST||confirm('Send it now?'))act(id,()=>post(`/api/agent/proposals/${id}/send`,{confirm:true}))}
async function pb(id,a){try{await post(`/api/agent/playbooks/${id}/${a}`);load()}catch(x){$('msg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}
function rj(id){$('x'+id).innerHTML=`<textarea id=t${id} rows=2 placeholder="Why is this wrong? (required: it teaches the playbooks)"></textarea><div class=bar><button class=bad onclick=rj2(${id})>Reject</button></div>`}
function rj2(id){act(id,()=>post(`/api/agent/proposals/${id}/reject`,{reason:$('t'+id).value}))}
function ed(id){const p=P[id];$('x'+id).innerHTML=`<p class=ev>Change the edits (one per line: <code>add_modifier CODE MOD</code>, <code>add_line CODE CHARGE</code>, <code>set_member_id VALUE</code>):</p>
<textarea id=e${id} rows=3>${e((p.edits||[]).map(x=>[x.op,x.code||x.value||'',x.mod||x.charge||''].join(' ').trim()).join('\\n'))}</textarea>
<input class=ed id=w${id} placeholder="What did you change, and why?">${window.TEST?'':`<label class=att><input type=checkbox id=b${id}> I checked the visit note, and it supports these changes.</label>`}<div class=bar><button onclick=ed2(${id})>Approve the edited claim${window.TEST?' and send':''}</button></div>`}
function ed2(id){const edits=$('e'+id).value.split('\\n').map(s=>s.trim().split(/\\s+/)).filter(a=>a[0]).map(a=>a[0]==='set_member_id'?{op:a[0],value:a[1]}:a[0]==='add_line'?{op:a[0],code:(a[1]||'').toUpperCase(),charge:Number(a[2]||0),units:1}:{op:a[0],code:(a[1]||'').toUpperCase(),mod:(a[2]||'').toUpperCase()});
const b=$('b'+id);if(confirm(window.TEST?'Send the edited claim to '+$('conn').textContent+'?':'Approve the edited claim?'))act(id,()=>post(`/api/agent/proposals/${id}/edit`,{confirm:true,edits,reason:$('w'+id).value,attest:!!(b&&b.checked)}))}
document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{document.querySelectorAll('.tabs button').forEach(x=>x.classList.toggle('on',x===b));tab=b.dataset.t;load()});
const d=$('drop'),pk=$('pick');d.onclick=()=>pk.click();
async function up(fs){if(!fs.length)return;const fd=new FormData();[...fs].forEach(f=>fd.append('files',f,f.name));$('msg').textContent='Reading the files…';
try{const r=await j('/api/agent/upload',{method:'POST',body:fd});$('msg').innerHTML=`Task ${r.task}: <b>${e(r.status)}</b>${r.error?' · '+e(r.error):''} · ${r.proposals.length} proposal(s) waiting.`;tab='queue';load()}catch(x){$('msg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}
pk.onchange=()=>up(pk.files);['dragover','dragenter'].forEach(x=>d.addEventListener(x,v=>v.preventDefault()));d.addEventListener('drop',v=>{v.preventDefault();up(v.dataTransfer.files)});
load();
</script></main></body></html>"""


@router.get("/agent-review", response_class=HTMLResponse)
def page(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad is not None and u is None:
        return RedirectResponse("/login?next=/agent-review", status_code=303)
    if bad is not None:
        return HTMLResponse("Billers and admins only.", status_code=403)
    if request.headers.get("sec-fetch-dest") == "document":
        return RedirectResponse("/v4/revenue/review", status_code=302)
    return HTMLResponse(PAGE.replace("/*STYLE*/", lm.STYLE).replace("/*CPT*/", html.escape(lm._cpt_short())), headers={"Cache-Control": "no-store"})
