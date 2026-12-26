"""/admin/watching: every clinic's observation, for Althais. The one place where a clinic's signed BAA is confirmed (a real
clinic can't start being watched without it), and where someone at Althais sees a clinic that's stuck before the clinic calls."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import agent_loop as al
from clinic_program import guide, observation, upkeep
from opsintel.api import _db

router = APIRouter()
NEXT = {"start": "hasn't chosen dates", "consent": "needs the clinic's signed consent", "baa": "waiting for you: confirm the signed BAA", "sites": "hasn't said which sites to watch",
        "people": "hasn't invited anyone", "watching": "ready: they can press Start watching"}


def clinics() -> list:
    out = []
    for org in upkeep.orgs():
        try:
            with al.tenant(org) as db:
                p = observation.current(db, org) or observation.latest(db, org)
                if p is None:
                    continue
                s = guide.state(db, org)
                db.commit()
                out.append({"org": org, "status": p.status, "test_mode": al.is_sandbox(org), "from": p.start_date, "to": p.end_date, "baa": bool(p.baa_confirmed), "consent": bool(p.consent_recorded_at),
                            "next": NEXT.get(s["next"], "") if p.status != "complete" else "", "steps": s["steps"], "joined": len(s["people"]), "invited": len(s["invited"]),
                            "active": sum(1 for x in s["people"] if x["state"] == "on"), "old": sum(1 for x in s["people"] if x["old"]),
                            "sites": [{"app": x["app"], "match": x["match"], "steps": x["steps"], "recognised": x["recognised"]} for x in s["sites"]]})
        except Exception as e:                       # noqa: BLE001  one clinic's trouble doesn't hide the others
            out.append({"org": org, "error": type(e).__name__})
    order = {"pending_consent": 0, "active": 1, "paused": 2, "complete": 3}
    return sorted(out, key=lambda c: (0 if "confirm the signed" in (c.get("next") or "") else 1, order.get(c.get("status"), 9), c["org"]))


@router.get("/api/admin/watching")
def api_list(request: Request):
    from auth import current_admin
    if not current_admin(request):
        return JSONResponse({"error": "Althais admins only."}, status_code=401)
    return JSONResponse({"clinics": clinics()}, headers={"Cache-Control": "no-store"})


@router.post("/api/admin/watching/baa")
async def api_baa(request: Request, db=Depends(_db)):
    from auth import current_admin, log_admin_action
    from opsintel.api import _body
    if not current_admin(request):
        return JSONResponse({"error": "Althais admins only."}, status_code=401)
    org = str((await _body(request)).get("org") or "")
    if org not in upkeep.orgs():
        return JSONResponse({"error": "No such clinic."}, status_code=404)
    try:
        with al.tenant(org) as t:
            observation.confirm_baa(t, org, "althais-admin")
    except observation.ProgramError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    log_admin_action(db, "program_baa", org, "signed BAA confirmed")
    return {"ok": True}


PAGE = """<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Clinics being watched</title><style>/*STYLE*/
.c{border:1px solid var(--line);border-radius:6px;background:var(--card);padding:14px 16px;margin:12px 0}.h{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.h b{font-size:16px}
.pill{padding:1px 9px;border-radius:9px;background:var(--accent-soft);font-size:12px}.pill.bad{background:#fdecea;color:var(--bad)}.n{color:var(--ink2);font-size:14px;margin:8px 0}.need{color:var(--bad);font-size:14px;margin:6px 0}
</style></head><body><main><h1>Clinics being watched</h1><p class=sub>Where each clinic is, and whether anything is stuck. A clinic can't start until you confirm here that its business associate agreement is signed.</p>
<p id=msg></p><div id=out>Loading…</div><p class=more><a href=/admin>Back to admin</a></p></main><script>
const $=i=>document.getElementById(i),e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));let C=[];
async function j(u,o){const r=await fetch(u,Object.assign({credentials:'same-origin'},o||{}));const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||r.status);return d}
async function baa(i){const c=C[i];if(!confirm('Has the business associate agreement between Althais and '+c.org+' been signed by both sides? Real patient systems can be watched after this.'))return;
try{await j('/api/admin/watching/baa',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({org:c.org})});$('msg').textContent='';load()}catch(x){$('msg').innerHTML='<span class=err>'+e(x.message)+'</span>'}}
const S={pending_consent:'setting up',active:'watching',paused:'paused',complete:'finished'};
function card(c,i){if(c.error)return `<div class=c><b>${e(c.org)}</b> <span class='pill bad'>couldn't be read: ${e(c.error)}</span></div>`;
const low=c.sites.filter(s=>s.recognised!=null&&s.recognised<.5);
return `<div class=c><div class=h><b>${e(c.org)}</b><span class=pill>${S[c.status]||e(c.status)}</span>${c.test_mode?'<span class=pill>test clinic</span>':''}</div>
<div class=n>${e(c.from)} to ${e(c.to)} · ${c.joined} joined (${c.active} seen working), ${c.invited} invited · ${c.steps.toLocaleString()} steps · consent ${c.consent?'recorded':'not recorded'} · BAA ${c.baa?'confirmed':c.test_mode?'not needed':'not confirmed'}</div>
${c.next?`<div class=n>Next: ${e(c.next)}</div>`:''}${low.map(s=>`<div class=need>${e(s.app)} (${e(s.match)}): only ${Math.round(s.recognised*100)}% of its screens are recognised. Its screen names need adding (opsintel/observe.py HC_SCREENS).</div>`).join('')}
${c.old?`<div class=need>${c.old} using an old add-on.</div>`:''}${!c.baa&&!c.test_mode&&c.status!=='complete'?`<button onclick="baa(${i})">Confirm the signed BAA</button>`:''}</div>`}
async function load(){try{C=(await j('/api/admin/watching')).clinics;$('out').innerHTML=C.length?C.map(card).join(''):'<p class=sub>No clinic has started yet.</p>'}catch(x){$('out').innerHTML='<p class=err>'+e(x.message)+'</p>'}}load();
</script></body></html>"""


@router.get("/admin/watching", response_class=HTMLResponse)
def page(request: Request):
    from auth import current_admin
    import lost_money as lm
    if not current_admin(request):
        return RedirectResponse("/admin", status_code=303)
    return HTMLResponse(PAGE.replace("/*STYLE*/", lm.STYLE), headers={"Cache-Control": "no-store"})
