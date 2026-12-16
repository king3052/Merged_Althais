"""The Althais admin console (/admin): the founders' view across every clinic, in the Ops console's look.

Same admin sign-in and the same admin APIs as before (auth.py, security.py, clinic_data.py, demo_data.py, ops_alerts.py,
agent_review.py, billing_activation.py); the previous page stays at /admin/classic. New here:
  * Pilot: the pilot clinics side by side, each with its readiness checklist (pilot.py) and what it has used of the MVP
    (task mining, trial matching, autofill, capture: try_page.status). Which clinics are in the pilot is an admin
    setting (auth.ADMIN_DEFAULTS["pilot_orgs"]).
  * System: email, encryption, AI and agent status, alerts, clearinghouse and demo data on one page.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

router = APIRouter()


def _db():
    from auth import get_db
    yield from get_db()


def _member(db, org_key: str):
    """One person in the clinic to read it as: an admin if there is one (pilot.readiness reads the clinic through a user)."""
    from auth import User, _doc_org_key
    people = [u for u in db.scalars(select(User).order_by(User.created_at)).all() if _doc_org_key(u) == org_key]
    people.sort(key=lambda u: (u.role != "admin", not bool(getattr(u, "active", 1))))
    return people[0] if people else None, len(people)


def clinic_pilot(db, org_key: str) -> dict:
    import pilot
    import try_page
    u, n = _member(db, org_key)
    if not u:
        return {"org_key": org_key, "error": "No accounts in this clinic yet."}
    out = {"org_key": org_key, "name": (u.organization or org_key), "people": n}
    try:
        r = pilot.readiness(db, u)
        out["readiness"] = {"done": r["done"], "required": r["required"], "ready": r["ready"], "next": r["next"],
                            "open": [s for s in r["steps"] if s["required"] and not s["done"]],
                            "sections": sorted({s["section"] for s in r["steps"]})}
    except Exception as e:                                     # one clinic's problem never hides the others
        db.rollback()
        out["readiness"] = {"error": f"Couldn't read its checklist ({type(e).__name__})."}
    try:
        out["usage"] = try_page.status(db, u)
    except Exception as e:
        db.rollback()
        out["usage"] = {"error": f"Couldn't read its usage ({type(e).__name__})."}
    return out


@router.get("/api/admin/pilot")
def api_pilot(request: Request, db=Depends(_db)):
    from auth import admin_settings, require_admin
    require_admin(request)
    keys = admin_settings(db)["pilot_orgs"]
    return JSONResponse({"pilot_orgs": keys, "clinics": [clinic_pilot(db, k) for k in keys]}, headers={"Cache-Control": "no-store"})


PAGE = r"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content="noindex,nofollow"><title>Admin · Althais</title>
<link rel=icon type=image/png sizes=32x32 href="/static/favicon/althais-tab-32.png?v=alpha3">
<script>try{const t=localStorage.getItem('althais-ops-theme');if(t&&t!=='system')document.documentElement.setAttribute('data-theme',t)}catch(x){}</script>
<style>
:root{--bg:#f5f4f0;--panel:#fff;--card:#fbfaf7;--line:#e6e3dc;--line2:#efede9;--ink:#1b1b1a;--ink2:#4f4c47;--muted:#8a867f;--hover:#ebe9e4;--active:#e8e6e1;
--green:#2f7d4a;--green-bg:#e8f3eb;--orange:#9a5a12;--orange-bg:#fbefdc;--purple:#6553b8;--purple-bg:#f0edfb;--blue:#2d5bb4;--blue-bg:#e9effb;--red:#b4322a;--red-bg:#fbeceb;--gray-bg:#f0efec;
--btn:#1b1b1a;--btn-ink:#fff;--shadow:0 1px 2px rgba(20,20,15,.04)}
:root[data-theme=dark]{color-scheme:dark;--bg:#121211;--panel:#1a1a19;--card:#1f1f1d;--line:#2e2d2a;--line2:#272624;--ink:#ecebe8;--ink2:#bdbab3;--muted:#8d8981;--hover:#262523;--active:#2b2a27;
--green:#6fcf8e;--green-bg:#17271c;--orange:#e8ad62;--orange-bg:#2b2112;--purple:#a99bff;--purple-bg:#221d3a;--blue:#8fb2f5;--blue-bg:#17213a;--red:#f08b82;--red-bg:#2d1715;--gray-bg:#252422;--btn:#ecebe8;--btn-ink:#121211}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){color-scheme:dark;--bg:#121211;--panel:#1a1a19;--card:#1f1f1d;--line:#2e2d2a;--line2:#272624;--ink:#ecebe8;--ink2:#bdbab3;--muted:#8d8981;--hover:#262523;--active:#2b2a27;
--green:#6fcf8e;--green-bg:#17271c;--orange:#e8ad62;--orange-bg:#2b2112;--purple:#a99bff;--purple-bg:#221d3a;--blue:#8fb2f5;--blue-bg:#17213a;--red:#f08b82;--red-bg:#2d1715;--gray-bg:#252422;--btn:#ecebe8;--btn-ink:#121211}}
*{box-sizing:border-box}a{color:inherit;text-decoration:none}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
.app{display:flex;height:100vh}
.side{width:244px;flex:none;padding:22px 14px 14px;display:flex;flex-direction:column;gap:4px;overflow:auto}
.brand{display:flex;align-items:center;gap:10px;padding:0 8px 14px;font-weight:500;letter-spacing:.32em;font-size:14px}
.brand i{width:24px;height:24px;background:var(--ink);-webkit-mask:url(/static/landing/img/althais-mark-ink.png) center/contain no-repeat;mask:url(/static/landing/img/althais-mark-ink.png) center/contain no-repeat}
.brand em{font-style:normal;letter-spacing:0;font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:1px 6px;margin-left:auto}
.sec{font-size:11.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);padding:14px 10px 6px}
.nav a{display:flex;align-items:center;gap:11px;padding:7px 10px;border-radius:8px;font-size:14.5px}.nav a:hover{background:var(--hover)}.nav a.on{background:var(--active)}
.nav a svg{color:var(--ink2);flex:none}.nav .n{margin-left:auto;font-size:12px;color:var(--muted)}
.theme{display:flex;border:1px solid var(--line);border-radius:9px;padding:3px;background:var(--panel);margin:auto 0 10px}
.theme button{flex:1;border:0;background:none;border-radius:6px;padding:5px 0;color:var(--muted);font:12.5px Inter,system-ui,sans-serif;cursor:pointer}.theme button.on{background:var(--active);color:var(--ink)}
.foot{border-top:1px solid var(--line);padding:10px 8px 0;font-size:12.5px;color:var(--muted);display:flex;flex-direction:column;gap:4px}
.foot a,.foot button{color:var(--ink2);text-decoration:underline;text-underline-offset:2px;background:none;border:0;padding:0;font:inherit;cursor:pointer;text-align:left}
.main{flex:1;min-width:0;margin:10px 10px 10px 0;background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:auto;box-shadow:var(--shadow)}
.view{padding:34px 32px 60px;max-width:1280px}
.head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:22px}
h1{font-size:31px;font-weight:400;letter-spacing:-.02em;margin:0 0 6px}.lead{color:var(--ink2);font-size:15px;margin:0;max-width:720px}
h2{font-size:15px;font-weight:500;margin:0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:18px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}.stat .k{color:var(--ink2);font-size:13px}
.stat .v{font-size:25px;font-weight:500;margin:5px 0 3px;letter-spacing:-.01em}.stat .s{color:var(--muted);font-size:12.5px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}@media(max-width:1000px){.grid2{grid-template-columns:1fr}}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;overflow:hidden;margin-bottom:14px}
.panel-h{display:flex;align-items:center;gap:10px;justify-content:space-between;padding:13px 18px;border-bottom:1px solid var(--line2)}
.panel-b{padding:14px 18px}
.item{display:flex;align-items:center;gap:12px;padding:10px 18px;border-bottom:1px solid var(--line2)}.item:last-child{border-bottom:0}
.av{width:30px;height:30px;border-radius:8px;background:var(--gray-bg);display:grid;place-items:center;font-size:11.5px;font-weight:600;color:var(--ink2);flex:none}
.tx{min-width:0;flex:1}.t{font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.sb{color:var(--muted);font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pill{display:inline-flex;align-items:center;gap:4px;font-size:12px;padding:1px 8px;border-radius:99px;background:var(--gray-bg);color:var(--ink2);white-space:nowrap}
.pill.green{background:var(--green-bg);color:var(--green)}.pill.orange{background:var(--orange-bg);color:var(--orange)}.pill.red{background:var(--red-bg);color:var(--red)}
.pill.blue{background:var(--blue-bg);color:var(--blue)}.pill.purple{background:var(--purple-bg);color:var(--purple)}
.btn{display:inline-flex;align-items:center;gap:6px;height:34px;padding:0 13px;border-radius:9px;border:1px solid var(--btn);background:var(--btn);color:var(--btn-ink);font:500 13.5px Inter,system-ui,sans-serif;cursor:pointer;white-space:nowrap}
.btn:hover{opacity:.9}.btn.ghost{background:var(--panel);color:var(--ink);border-color:var(--line)}.btn.ghost:hover{background:var(--hover);opacity:1}
.btn.sm{height:28px;padding:0 10px;font-size:12.5px}.btn.danger{background:var(--panel);color:var(--red);border-color:var(--line)}.btn:disabled{opacity:.5;cursor:default}
input,select,textarea{font:inherit;font-size:13.5px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);height:34px;padding:0 10px}
textarea{height:auto;padding:8px 10px}input:focus,select:focus{outline:2px solid var(--blue-bg);border-color:var(--blue)}
.tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
table{width:100%;border-collapse:collapse;font-size:13.5px}th{font-weight:500;color:var(--muted);font-size:12.5px;text-align:left;padding:10px 14px;border-bottom:1px solid var(--line)}
td{padding:10px 14px;border-bottom:1px solid var(--line2);vertical-align:middle}tr.row{cursor:pointer}tr.row:hover td{background:var(--card)}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:9px;padding:3px;background:var(--card)}.seg button{border:0;background:none;border-radius:6px;padding:4px 11px;color:var(--ink2);font:13px Inter,system-ui,sans-serif;cursor:pointer}
.seg button.on{background:var(--panel);color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.08)}
.bar{height:6px;background:var(--gray-bg);border-radius:99px;overflow:hidden}.bar i{display:block;height:100%;background:var(--ink)}.bar.g i{background:var(--green)}
.mix{display:grid;grid-template-columns:110px 1fr 34px;gap:10px;align-items:center;font-size:13px;padding:5px 0}
.muted{color:var(--muted)}.small{font-size:12.5px}.mono{font:12px ui-monospace,"SF Mono",Menlo,monospace;color:var(--ink2);word-break:break-all}
.empty{padding:34px 18px;text-align:center;color:var(--muted)}.err{color:var(--red)}
.setrow{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:13px 18px;border-bottom:1px solid var(--line2)}.setrow:last-child{border-bottom:0}
.setrow .sb{white-space:normal}
.sw{width:36px;height:20px;border-radius:99px;background:var(--line);border:0;position:relative;cursor:pointer;flex:none}.sw::after{content:'';position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;background:#fff;transition:transform .15s;box-shadow:0 1px 2px rgba(0,0,0,.2)}
.sw.on{background:var(--green)}.sw.on::after{transform:translateX(16px)}
.drawer{position:fixed;inset:0;background:rgba(15,15,12,.28);display:flex;justify-content:flex-end;z-index:50}.drawer[hidden]{display:none}
.drawer .in{width:min(560px,100%);height:100%;background:var(--panel);border-left:1px solid var(--line);overflow:auto;padding:26px 26px 40px;box-shadow:-12px 0 32px rgba(0,0,0,.08)}
.drawer h3{font-size:22px;font-weight:400;margin:0 0 4px;letter-spacing:-.01em}.drawer .x{float:right}
.field{margin:14px 0}.field>label{display:block;font-size:12.5px;color:var(--muted);margin-bottom:5px}
.checks{display:flex;flex-wrap:wrap;gap:8px}.checks label{display:inline-flex;gap:6px;align-items:center;border:1px solid var(--line);border-radius:8px;padding:6px 10px;font-size:13px;cursor:pointer}
.checks input{height:auto}
.box{border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:16px 0;background:var(--card)}.box h4{margin:0 0 8px;font-size:13.5px;font-weight:500}
.toast{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);background:var(--btn);color:var(--btn-ink);padding:9px 16px;border-radius:10px;font-size:13.5px;z-index:60;box-shadow:0 6px 20px rgba(0,0,0,.18)}
.toast.bad{background:var(--red)}
.pc{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px 20px;display:flex;flex-direction:column;gap:12px}
.pc .big{font-size:30px;font-weight:500;letter-spacing:-.02em}.pc ul{margin:0;padding-left:18px;color:var(--ink2);font-size:13px}.pc li{margin:3px 0}
.use{display:grid;grid-template-columns:1fr 1fr;gap:8px}.use div{background:var(--card);border:1px solid var(--line2);border-radius:10px;padding:9px 11px;font-size:12.5px;color:var(--ink2)}.use b{display:block;font-size:17px;font-weight:500;color:var(--ink)}
.spark{display:flex;align-items:flex-end;gap:2px;height:44px}.spark i{flex:1;background:var(--ink);opacity:.75;border-radius:2px 2px 0 0;min-height:1px}
.plan{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}.plan ul{margin:8px 0 0;padding-left:18px;color:var(--ink2);font-size:13px}
@media(max-width:820px){.app{flex-direction:column;height:auto}.side{width:auto}.main{margin:0 10px 10px}}
</style></head><body>
<div class=app>
<aside class=side>
  <div class=brand><i aria-hidden=true></i>ALTHAIS<em>Admin</em></div>
  <nav class=nav id=nav></nav>
  <div class=theme id=theme role=group aria-label="Color theme"></div>
  <div class=foot><b style="color:var(--ink);font-weight:500">Althais team</b><span id=sess></span>
    <a href="/admin/classic">Classic admin (brand colors, palette)</a><a href="/ops">Ops console</a><button id=logout>Sign out</button></div>
</aside>
<main class=main><div class=view id=view></div></main>
</div>
<div class=drawer id=drawer hidden><div class=in id=drawerIn></div></div>
<script>
const $=id=>document.getElementById(id);
const e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>'$'+Number(v||0).toLocaleString(undefined,{maximumFractionDigits:0});
const when=iso=>{if(!iso)return'never';const s=(Date.now()-new Date(iso))/1000;if(s<60)return'just now';if(s<3600)return Math.round(s/60)+'m ago';if(s<86400)return Math.round(s/3600)+'h ago';if(s<86400*30)return Math.round(s/86400)+'d ago';return new Date(iso).toLocaleDateString()};
const day=iso=>iso?new Date(iso).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}):'';
const ini=n=>String(n||'?').trim().split(/[\s@.]+/).filter(Boolean).map(w=>w[0]).slice(0,2).join('').toUpperCase();
async function j(u,o){const r=await fetch(u,Object.assign({credentials:'same-origin',headers:{'Content-Type':'application/json'}},o||{}));
 if(r.status===401){location.href='/admin/login';throw new Error('Signed out')}const b=await r.json().catch(()=>({}));if(!r.ok)throw new Error(b.error||b.detail||('HTTP '+r.status));return b}
const send=(u,m,b)=>j(u,{method:m,body:b===undefined?undefined:JSON.stringify(b)});
function toast(t,bad){const d=document.createElement('div');d.className='toast'+(bad?' bad':'');d.textContent=t;document.body.appendChild(d);setTimeout(()=>d.remove(),3200)}
const I={overview:'<rect x=3.5 y=3.5 width=7 height=7 rx=1.5 /><rect x=13.5 y=3.5 width=7 height=4.5 rx=1.5 /><rect x=13.5 y=11 width=7 height=9.5 rx=1.5 /><rect x=3.5 y=13.5 width=7 height=7 rx=1.5 />',
 clinics:'<path d="M4 20V9l8-5 8 5v11"/><path d="M9.5 20v-5h5v5M12 8.5v3M10.5 10h3"/>',accounts:'<circle cx=9 cy=8 r=3 /><path d="M3.5 19a5.5 5.5 0 0 1 11 0"/><circle cx=17 cy=9 r=2.3 /><path d="M15.5 14.2A4.5 4.5 0 0 1 21 18.5"/>',
 pilot:'<path d="M5.5 21V4M5.5 4.5h11l-2 4 2 4h-11"/>',plans:'<rect x=4 y=4.5 width=16 height=15 rx=2 /><path d="M8 9h8M8 12.5h8M8 16h5"/>',
 settings:'<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx=16 cy=7 r=2 /><circle cx=10 cy=17 r=2 />',system:'<rect x=3.5 y=4.5 width=17 height=11.5 rx=2 /><path d="M8.5 20h7M12 16v4"/>',
 audit:'<path d="M12 3.5 19.5 6v5.5c0 4.5-3.2 8-7.5 9-4.3-1-7.5-4.5-7.5-9V6z"/><path d="M9 12h6M9 15h4"/>'};
const ico=(k,s=17)=>`<svg width=${s} height=${s} viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.7 stroke-linecap=round stroke-linejoin=round>${I[k]}</svg>`;
const NAV=[['Workspace',[['overview','Overview'],['clinics','Clinics'],['accounts','Accounts'],['pilot','Pilot']]],['Configuration',[['plans','Plans & tools'],['settings','Settings'],['system','System'],['audit','Audit log']]]];
const PLAN_KEYS=['suite','scribe','coding','insurance','staff'];
const PLANS={suite:['Full Suite','All of Althais for the whole practice. Comes with Althea unless switched off.',['Overview, tasks, AI inbox and analytics','EMR: patients, charts, schedule and Scribe','Revenue: claims, denials, appeals, payments, coding review','Staff workspace']],
 scribe:['Scribe','Record a visit and get a signed SOAP note.',['Write a note from a recording or transcript','Drafts, signing, copy and download']],
 coding:['Coding','Turn a note into CPT and ICD-10 codes.',['Code a note with confidence and reasons','Check codes before a claim goes out']],
 insurance:['Insurance','Claims, denials, appeals and payments.',['Claims with import and EDI submission','Denials, appeals and letters','Payments and payer intelligence']],
 staff:['Team','The clinic’s people and setup.',['Team, onboarding and clinic setup','Credentials, training and compliance','Roles and permissions']]};
const ROLES=[['provider','Provider'],['biller','Biller'],['admin','Manager'],['front_desk','Front desk'],['viewer','Viewer']];
let D={users:[],orgs:[],set:{}};
const isTest=x=>/\.(test|local|example)$/i.test(x||'')||/@example\.com$/i.test(x||'');
const shownUsers=()=>D.set.hide_test_accounts?D.users.filter(u=>!isTest(u.email)):D.users;
const shownOrgs=()=>D.set.hide_test_accounts?D.orgs.filter(o=>!o.test_clinic):D.orgs;
const inactive=u=>!u.last_login||(Date.now()-new Date(u.last_login))/864e5>Number(D.set.inactive_after_days||30);
const planPills=o=>(o.products.length?o.products.map(k=>`<span class=pill>${e((PLANS[k]||[k])[0])}</span>`).join(' '):'<span class="pill red">No access</span>')+(o.althea?' <span class="pill purple">Althea</span>':'');
async function load(){const [u,o,s]=await Promise.all([j('/api/admin/users'),j('/api/admin/orgs'),j('/api/admin/settings')]);D.users=u;D.orgs=o;D.set=s}
function nav(active){$('nav').innerHTML=NAV.map(([g,items])=>`<div class=sec>${g}</div>`+items.map(([k,l])=>{const n=k==='clinics'?shownOrgs().length:k==='accounts'?shownUsers().length:k==='pilot'?(D.set.pilot_orgs||[]).length:'';
 return `<a href="#${k}" class="${k===active?'on':''}">${ico(k)}<span>${l}</span>${n!==''?`<span class=n>${n}</span>`:''}</a>`}).join('')).join('')}
function theme(){try{return localStorage.getItem('althais-ops-theme')||'system'}catch(x){return'system'}}
function setTheme(t){try{localStorage.setItem('althais-ops-theme',t)}catch(x){}if(t==='system')document.documentElement.removeAttribute('data-theme');else document.documentElement.setAttribute('data-theme',t);drawTheme()}
function drawTheme(){$('theme').innerHTML=[['light','Light'],['dark','Dark'],['system','System']].map(([k,l])=>`<button class="${k===theme()?'on':''}" onclick="setTheme('${k}')">${l}</button>`).join('')}
drawTheme();
$('logout').onclick=async()=>{await fetch('/admin/logout',{method:'POST',credentials:'same-origin'});location.href='/admin/login'};
const head=(t,lead,tools)=>`<div class=head><div><h1>${t}</h1><p class=lead>${lead}</p></div><div class=tools>${tools||''}</div></div>`;

// ── Overview ──
function vOverview(){const us=shownUsers(),os=shownOrgs(),logins=us.reduce((a,u)=>a+(u.login_count||0),0),mrr=os.reduce((a,o)=>a+(o.mrr||0),0);
 const week=us.filter(u=>u.last_login&&(Date.now()-new Date(u.last_login))<7*864e5).length,newM=us.filter(u=>u.created_at&&(Date.now()-new Date(u.created_at))<30*864e5).length;
 const counts=PLAN_KEYS.map(k=>[PLANS[k][0],os.filter(o=>o.products.includes(k)).length]).concat([['No access',os.filter(o=>!o.products.length).length],['+ Althea',os.filter(o=>o.althea).length]]);
 const max=Math.max(1,...counts.map(c=>c[1]));
 const byE=Object.fromEntries(us.map(u=>[u.email,u]));
 const act=os.map(o=>({o,logins:o.users.reduce((a,x)=>a+((byE[x]||{}).login_count||0),0),last:o.users.map(x=>(byE[x]||{}).last_login).filter(Boolean).sort().pop()})).sort((a,b)=>b.logins-a.logins).slice(0,6);
 const attn=[];if(!D.set.signups_open)attn.push(['New sign-ups are paused','settings','orange']);const ina=us.filter(u=>u.active&&inactive(u)).length;if(ina)attn.push([`${ina} account${ina>1?'s':''} not seen in ${D.set.inactive_after_days} days`,'accounts?f=inactive','gray']);
 if(!(D.set.pilot_orgs||[]).length)attn.push(['No pilot clinics chosen yet','pilot','orange']);
 return head('Overview','Accounts, clinics and usage across Althais.')+
 `<div class=stats><div class=stat><div class=k>Accounts</div><div class=v>${us.length}</div><div class=s>${newM} new in 30 days</div></div>
 <div class=stat><div class=k>Clinics</div><div class=v>${os.length}</div><div class=s>${os.filter(o=>o.test_clinic).length} test clinic${os.filter(o=>o.test_clinic).length==1?'':'s'}</div></div>
 <div class=stat><div class=k>Active this week</div><div class=v>${week}</div><div class=s>${logins.toLocaleString()} sign-ins in all</div></div>
 <div class=stat><div class=k>Monthly revenue</div><div class=v>${money(mrr)}</div><div class=s>${os.filter(o=>o.mrr>0).length} clinics with a contract value</div></div></div>`+
 (attn.length?`<div class=panel><div class=panel-h><h2>Needs a look</h2></div>${attn.map(([t,h,c])=>`<a class=item href="#${h}"><span class="pill ${c}">!</span><div class=tx><div class=t>${e(t)}</div></div><span class=muted>Open →</span></a>`).join('')}</div>`:'')+
 `<div class=grid2><div class=panel><div class=panel-h><h2>Clinics by plan</h2><a class="small muted" href="#plans">Plans →</a></div><div class=panel-b>${counts.map(([l,n])=>`<div class=mix><span>${e(l)}</span><div class=bar><i style="width:${n?Math.max(3,n/max*100):0}%"></i></div><span class=num style="text-align:right">${n}</span></div>`).join('')}</div></div>
 <div class=panel><div class=panel-h><h2>Newest accounts</h2><a class="small muted" href="#accounts">All →</a></div>${us.slice().sort((a,b)=>new Date(b.created_at||0)-new Date(a.created_at||0)).slice(0,6).map(u=>`<a class=item href="#accounts/${u.id}"><span class=av>${e(ini(u.full_name||u.email))}</span><div class=tx><div class=t>${e(u.full_name||u.email)}</div><div class=sb>${e(u.organization||'No clinic')}</div></div><span class="small muted">${when(u.created_at)}</span></a>`).join('')||'<div class=empty>No accounts yet.</div>'}</div></div>
 <div class=panel><div class=panel-h><h2>Most active clinics</h2><a class="small muted" href="#clinics">All →</a></div>${act.map(({o,logins,last})=>`<a class=item href="#clinics/${encodeURIComponent(o.org_key)}"><span class=av>${e(ini(o.name))}</span><div class=tx><div class=t>${e(o.name)}</div><div class=sb>${o.users.length} ${o.users.length==1?'person':'people'} · last seen ${when(last)}</div></div><span>${planPills(o)}</span><span class=num style="width:80px;text-align:right">${logins.toLocaleString()} <span class="small muted">sign-ins</span></span></a>`).join('')||'<div class=empty>No clinics yet.</div>'}</div>`}

// ── Clinics ──
let CQ='';
function vClinics(arg){const q=CQ.toLowerCase(),pil=new Set(D.set.pilot_orgs||[]);
 const rows=shownOrgs().filter(o=>!q||o.name.toLowerCase().includes(q)||o.users.some(x=>x.includes(q)));
 setTimeout(()=>{const s=$('cq');if(s){s.oninput=()=>{CQ=s.value;$('ctab').innerHTML=clinicRows()};}if(arg)openClinic(decodeURIComponent(arg))},0);
 return head('Clinics','Every clinic: its plan, people, contract value and access. Click one to change it.',`<input id=cq type=search placeholder="Search clinics or people" value="${e(CQ)}" style="width:240px"><a class="btn ghost" href="/api/admin/export/orgs.csv">Export CSV</a><button class=btn onclick="newClinic()">Add clinic</button>`)+
 `<div class=panel><table><thead><tr><th>Clinic</th><th>Plan</th><th>Type</th><th class=num>People</th><th class=num>Monthly</th><th>Started</th></tr></thead><tbody id=ctab>${clinicRows()}</tbody></table></div>`}
function clinicRows(){const q=CQ.toLowerCase(),pil=new Set(D.set.pilot_orgs||[]);const rows=shownOrgs().filter(o=>!q||o.name.toLowerCase().includes(q)||o.users.some(x=>x.includes(q)));
 return rows.map(o=>`<tr class=row onclick="location.hash='clinics/${encodeURIComponent(o.org_key)}'"><td><div class=t>${e(o.name)}</div><div class=sb>${pil.has(o.org_key)?'<span class="pill blue">Pilot</span> ':''}${o.test_clinic?'<span class="pill orange">Test clinic</span> ':''}${o.manager?'':'<span class=pill>No Manager</span>'}</div></td><td>${planPills(o)}</td><td>${o.practice==='dental'?'Dental':'Medical'}</td><td class=num>${o.users.length}</td><td class=num>${o.mrr?money(o.mrr):'<span class=muted>—</span>'}</td><td class="small muted">${day(o.startDate)}</td></tr>`).join('')||'<tr><td colspan=6 class=empty>No clinics match.</td></tr>'}
function drawer(html){$('drawerIn').innerHTML=html;$('drawer').hidden=false}
function closeDrawer(){$('drawer').hidden=true;const [k]=location.hash.slice(1).split('/');if(location.hash.includes('/'))history.replaceState(null,'','#'+k)}
$('drawer').onclick=ev=>{if(ev.target===$('drawer'))closeDrawer()};document.addEventListener('keydown',ev=>{if(ev.key==='Escape'&&!$('drawer').hidden)closeDrawer()});
async function openClinic(key){const o=D.orgs.find(x=>x.org_key===key);if(!o){toast('No such clinic.',1);return}
 const pil=(D.set.pilot_orgs||[]).includes(key);
 drawer(`<button class="btn ghost sm x" onclick="closeDrawer()">Close</button><h3>${e(o.name)}</h3><div class="small muted">${o.users.length} ${o.users.length==1?'person':'people'}${o.startDate?' · started '+day(o.startDate):''}</div>
 <div class=box><h4>Plan and access</h4><div class=checks id=cprod>${PLAN_KEYS.map(k=>`<label><input type=checkbox value=${k} ${o.products.includes(k)?'checked':''}>${PLANS[k][0]}</label>`).join('')}</div>
  <div class=checks style="margin-top:8px"><label><input type=checkbox id=calth ${o.althea?'checked':''}>Althea</label><label><input type=checkbox id=cman ${o.manager?'checked':''}>Manager</label></div>
  <div class=tools style="margin-top:10px"><select id=cprac><option value=medical ${o.practice!=='dental'?'selected':''}>Medical</option><option value=dental ${o.practice==='dental'?'selected':''}>Dental</option></select><button class="btn sm" onclick="saveAccess('${e(key)}')">Save access</button></div></div>
 <div class=box><h4>Pilot and test mode</h4>
  <div class=setrow style="padding:6px 0;border:0"><div><div class=t>In the pilot</div><div class=sb>Followed on the Pilot page, side by side with the other pilot clinic.</div></div><button class="sw ${pil?'on':''}" onclick="togglePilot('${e(key)}',this)"></button></div>
  <div class=setrow style="padding:6px 0;border:0"><div><div class=t>Test clinic</div><div class=sb>Hidden from counts when test accounts are hidden.</div></div><button class="sw ${o.test_clinic?'on':''}" onclick="toggleTest('${e(key)}',this)"></button></div></div>
 <div class=box><h4>Contract</h4><div class=tools><label class="small muted">Monthly $</label><input id=cmrr type=number min=0 step=1 value="${o.mrr||''}" style="width:120px"><label class="small muted">Start</label><input id=cstart type=date value="${(o.startDate||'').slice(0,10)}"><button class="btn sm" onclick="saveContract('${e(key)}')">Save</button></div></div>
 <div class=box><h4>People</h4><div id=cmem class="small muted">Loading…</div>
  <div id=crows style="display:flex;flex-direction:column;gap:6px;margin-top:10px"></div><div class=tools style="margin-top:8px"><button class="btn ghost sm" onclick="addRow()">+ Person</button><button class="btn sm" onclick="addPeople('${e(key)}')">Add and email them</button></div><div id=cres class=small></div></div>
 <div class=box><h4>Name</h4><div class=tools><input id=cname value="${e(o.name)}" style="flex:1"><button class="btn ghost sm" onclick="rename('${e(key)}')">Rename</button></div></div>
 <div class=box style="border-color:var(--red-bg)"><h4>Leaving Althais</h4><div class="small muted" style="margin-bottom:8px">The BAA promises a leaving clinic its data on request. Download it first, then delete.</div>
  <div class=tools><a class="btn ghost sm" href="/api/admin/clinics/${encodeURIComponent(key)}/export">Download its data</a><button class="btn danger sm" onclick="delClinic('${e(key)}')">Delete clinic…</button></div></div>`);
 addRow();
 try{const m=await j('/api/admin/org-members?org_key='+encodeURIComponent(key));$('cmem').innerHTML=m.members.map(p=>`<div class=item style="padding:7px 0"><span class=av>${e(ini(p.full_name||p.email))}</span><div class=tx><div class=t>${e(p.full_name||p.email)}</div><div class=sb>${e(p.email)} · ${e((ROLES.find(r=>r[0]===p.role)||[0,p.role])[1])}${p.mfa?' · 2-step on':''}${p.locked?' · <span class=err>locked</span>':''}${p.active?'':' · paused'}</div></div><a class="btn ghost sm" href="#accounts/${p.id}">Open</a></div>`).join('')||'Nobody yet.'}catch(x){$('cmem').textContent=x.message}}
function addRow(){$('crows').insertAdjacentHTML('beforeend',`<div class=tools data-mrow><input data-k=name placeholder="Full name" style="flex:1"><input data-k=email type=email placeholder="Work email" style="flex:1.3"><select data-k=role>${ROLES.map(([v,l])=>`<option value=${v}>${l}</option>`).join('')}</select></div>`)}
const readRows=()=>[...document.querySelectorAll('[data-mrow]')].map(r=>Object.fromEntries([...r.querySelectorAll('[data-k]')].map(x=>[x.dataset.k,x.value.trim()]))).filter(m=>m.name||m.email);
async function addPeople(key){const members=readRows();if(!members.length)return toast('Add a name and email first.',1);
 try{const r=await send('/api/admin/clinics/'+encodeURIComponent(key)+'/members','POST',{members});
  $('cres').innerHTML=(r.results||[]).map(x=>x.ok?`<div style="color:var(--green)">✓ ${e(x.name)} added.${x.tempPassword?` Email isn't set up: give them this temporary password: <span class=mono>${e(x.tempPassword)}</span>`:' Sign-in email sent.'}</div>`:`<div class=err>✗ ${e(x.name)}: ${e(x.error)}</div>`).join('');
  await load();$('crows').innerHTML='';addRow();openClinicMembers(key)}catch(x){toast(x.message,1)}}
async function openClinicMembers(key){try{const m=await j('/api/admin/org-members?org_key='+encodeURIComponent(key));$('cmem').innerHTML=m.members.map(p=>`<div class=item style="padding:7px 0"><span class=av>${e(ini(p.full_name||p.email))}</span><div class=tx><div class=t>${e(p.full_name||p.email)}</div><div class=sb>${e(p.email)}</div></div><a class="btn ghost sm" href="#accounts/${p.id}">Open</a></div>`).join('')}catch(x){}}
async function saveAccess(key){const products=[...document.querySelectorAll('#cprod input:checked')].map(x=>x.value);
 try{await send('/api/admin/orgs/products','POST',{org_key:key,products,althea:$('calth').checked,manager:$('cman').checked});await send('/api/admin/orgs/practice','POST',{org_key:key,practice:$('cprac').value});await load();toast('Saved.');$('ctab')&&($('ctab').innerHTML=clinicRows())}catch(x){toast(x.message,1)}}
async function saveContract(key){try{await send('/api/admin/orgs/mrr','PUT',{org_key:key,mrr:Number($('cmrr').value||0)});if($('cstart').value)await send('/api/admin/clinics/'+encodeURIComponent(key)+'/start-date','PUT',{date:$('cstart').value});await load();toast('Saved.')}catch(x){toast(x.message,1)}}
async function togglePilot(key,b){const cur=new Set(D.set.pilot_orgs||[]);cur.has(key)?cur.delete(key):cur.add(key);
 try{D.set=await send('/api/admin/settings','PUT',{pilot_orgs:[...cur]});b.classList.toggle('on',cur.has(key));nav(curKey());toast(cur.has(key)?'Added to the pilot.':'Taken out of the pilot.')}catch(x){toast(x.message,1)}}
async function toggleTest(key,b){const on=!b.classList.contains('on');try{await send('/api/admin/orgs/test-clinic','POST',{org_key:key,on});b.classList.toggle('on',on);await load()}catch(x){toast(x.message,1)}}
async function rename(key){const name=$('cname').value.trim();if(!name||name===key)return;try{await send('/api/admin/clinics/'+encodeURIComponent(key)+'/name','PUT',{name});await load();toast('Renamed.');location.hash='clinics'}catch(x){toast(x.message,1)}}
async function delClinic(key){const o=D.orgs.find(x=>x.org_key===key)||{users:[]};
 const typed=prompt(`Delete ${key} permanently?\n\nThis also deletes its ${o.users.length} account(s), their history, staff records, billing and settings. It can't be undone.\n\nType the clinic's name to confirm:`);
 if(typed===null)return;if(typed.trim()!==key)return toast('The name didn’t match, so nothing was deleted.',1);
 try{const r=await send('/api/admin/clinics/'+encodeURIComponent(key),'DELETE',{confirm:typed.trim()});toast(`Deleted ${key}`+(r.deletedAccounts?` and ${r.deletedAccounts} account(s)`:''));closeDrawer();await load();route()}catch(x){toast(x.message,1)}}
function newClinic(){drawer(`<button class="btn ghost sm x" onclick="closeDrawer()">Close</button><h3>Add a clinic</h3><div class="small muted">It starts with the plan you pick. Add its people now or later.</div>
 <div class=field><label>Clinic name</label><input id=nname style="width:100%"></div>
 <div class=field><label>Plan</label><div class=checks id=nprod>${PLAN_KEYS.map(k=>`<label><input type=checkbox value=${k} ${k==='suite'?'checked':''}>${PLANS[k][0]}</label>`).join('')}<label><input type=checkbox id=nalth checked>Althea</label></div></div>
 <div class=field><label>Type</label><select id=nprac><option value=medical>Medical</option><option value=dental>Dental</option></select></div>
 <div class=field><label>Start date</label><input id=nstart type=date></div>
 <div class=field><label>People</label><div id=crows style="display:flex;flex-direction:column;gap:6px"></div><button class="btn ghost sm" style="margin-top:6px" onclick="addRow()">+ Person</button></div>
 <div class=tools><button class=btn id=nsave onclick="createClinic()">Add clinic</button><span id=cres class=small></span></div>`);addRow()}
async function createClinic(){const b=$('nsave');b.disabled=true;try{const products=[...document.querySelectorAll('#nprod input[value]:checked')].map(x=>x.value);
 const r=await send('/api/admin/clinics','POST',{name:$('nname').value,products,althea:$('nalth').checked,practice:$('nprac').value});const key=r.org_key;
 if($('nstart').value)await send('/api/admin/clinics/'+encodeURIComponent(key)+'/start-date','PUT',{date:$('nstart').value});
 const members=readRows();if(members.length){const m=await send('/api/admin/clinics/'+encodeURIComponent(key)+'/members','POST',{members});
  $('cres').innerHTML=(m.results||[]).map(x=>x.ok?`<div style="color:var(--green)">✓ ${e(x.name)} added.${x.tempPassword?` Temporary password: <span class=mono>${e(x.tempPassword)}</span>`:''}</div>`:`<div class=err>✗ ${e(x.name)}: ${e(x.error)}</div>`).join('')}
 await load();toast('Added '+key);if(!members.length){location.hash='clinics/'+encodeURIComponent(key)}}catch(x){toast(x.message,1)}finally{b.disabled=false}}

// ── Accounts ──
let AQ='',AF='all';
function vAccounts(arg){const f=new URLSearchParams(location.hash.split('?')[1]||'').get('f');if(f)AF=f;
 setTimeout(()=>{const s=$('aq');if(s)s.oninput=()=>{AQ=s.value;$('atab').innerHTML=accountRows()};if(arg&&/^\d+/.test(arg))openAccount(parseInt(arg))},0);
 return head('Accounts','Everyone with an Althais sign-in. Click a person for their activity and account actions.',`<input id=aq type=search placeholder="Search name, email or clinic" value="${e(AQ)}" style="width:240px">
 <div class=seg>${[['all','All'],['active','Active'],['inactive','Not seen lately'],['paused','Paused']].map(([k,l])=>`<button class="${AF===k?'on':''}" onclick="AF='${k}';$('atab').innerHTML=accountRows();[...this.parentNode.children].forEach(b=>b.classList.toggle('on',b===this))">${l}</button>`).join('')}</div><a class="btn ghost" href="/api/admin/export/accounts.csv">Export CSV</a>`)+
 `<div class=panel><table><thead><tr><th>Person</th><th>Clinic</th><th>Role</th><th class=num>Sign-ins</th><th>Last seen</th><th>Status</th></tr></thead><tbody id=atab>${accountRows()}</tbody></table></div>`}
function accountRows(){const q=AQ.toLowerCase();return shownUsers().filter(u=>(!q||[u.full_name,u.email,u.organization].some(x=>(x||'').toLowerCase().includes(q)))&&
 (AF==='all'||(AF==='active'&&u.active&&!inactive(u))||(AF==='inactive'&&u.active&&inactive(u))||(AF==='paused'&&!u.active))).map(u=>
 `<tr class=row onclick="location.hash='accounts/${u.id}'"><td><div style="display:flex;gap:10px;align-items:center"><span class=av>${e(ini(u.full_name||u.email))}</span><div class=tx><div class=t>${e(u.full_name||'—')}</div><div class=sb>${e(u.email)}</div></div></div></td><td>${e(u.organization||'—')}</td><td>${e((ROLES.find(r=>r[0]===u.role)||[0,u.role])[1])}</td><td class=num>${(u.login_count||0).toLocaleString()}</td><td class="small muted">${when(u.last_login)}</td><td>${u.active?(inactive(u)?'<span class=pill>Quiet</span>':'<span class="pill green">Active</span>'):'<span class="pill red">Paused</span>'}</td></tr>`).join('')||'<tr><td colspan=6 class=empty>Nobody matches.</td></tr>'}
async function openAccount(id){const u=D.users.find(x=>x.id===id);if(!u){toast('No such account.',1);return}
 drawer(`<button class="btn ghost sm x" onclick="closeDrawer()">Close</button><h3>${e(u.full_name||u.email)}</h3><div class="small muted">${e(u.email)} · ${e(u.organization||'No clinic')}</div>
 <div class=tools style="margin-top:14px"><button class=btn onclick="viewAs(${id},this)" ${u.active?'':'disabled'}>View as →</button><button class="btn ghost" onclick="setActive(${id},${!u.active})">${u.active?'Pause account':'Reactivate'}</button></div>
 <div class=box><h4>Activity</h4><div id=uact class="small muted">Loading…</div></div>
 <div class=box><h4>Sign-in help</h4><div class=tools><button class="btn ghost sm" onclick="mfa(${id},false)">Unlock after failed tries</button><button class="btn ghost sm" onclick="mfa(${id},true)">Reset two-step login</button></div></div>
 <div class=box><h4>Email</h4><div class=tools><input id=uemail type=email value="${e(u.email)}" style="flex:1"><button class="btn ghost sm" onclick="setEmail(${id})">Change</button></div></div>
 <div class=box style="border-color:var(--red-bg)"><h4>Delete</h4><div class="small muted" style="margin-bottom:8px">Removes the account and its sign-in history. Their clinic stays.</div><button class="btn danger sm" onclick="delUser(${id})">Delete account…</button></div>`);
 try{const a=await j(`/api/admin/users/${id}/activity`);const w=a.weeks.slice(-16),mx=Math.max(1,...w.map(x=>x.logins));
  $('uact').innerHTML=`<div class=use style="grid-template-columns:repeat(4,1fr);margin-bottom:10px"><div><b>${a.totals.logins}</b>sign-ins</div><div><b>${a.totals.activeDays}</b>active days</div><div><b>${a.totals.codes}</b>codes</div><div><b>${a.totals.claims}</b>claims sent</div></div>
  <div class=spark title="Sign-ins a week, last 16 weeks">${w.map(x=>`<i style="height:${x.logins/mx*100}%" title="${e(x.start)}: ${x.logins}"></i>`).join('')}</div><div class="small muted" style="margin-top:4px">Sign-ins a week, last ${w.length} weeks · last seen ${when(a.user.lastLogin)}</div>`}catch(x){$('uact').textContent=x.message}}
async function viewAs(id,b){b.disabled=true;try{const r=await send('/admin/impersonate/'+id,'POST');location.href=r.redirect||'/'}catch(x){toast(x.message,1);b.disabled=false}}
async function setActive(id,on){try{await send('/api/admin/users/'+id+'/active','PUT',{active:on});await load();toast(on?'Reactivated.':'Paused.');openAccount(id);const t=$('atab');if(t)t.innerHTML=accountRows()}catch(x){toast(x.message,1)}}
async function mfa(id,reset){try{await send(`/api/admin/users/${id}/${reset?'reset-2fa':'unlock'}`,'POST');toast(reset?'Two-step login reset: they set it up again next sign-in.':'Unlocked.')}catch(x){toast(x.message,1)}}
async function setEmail(id){try{await send('/api/admin/users/'+id+'/email','PUT',{email:$('uemail').value.trim()});await load();toast('Email changed.')}catch(x){toast(x.message,1)}}
async function delUser(id){const u=D.users.find(x=>x.id===id);if(!confirm(`Delete ${u.email}? This can't be undone.`))return;try{await send('/api/admin/users/'+id,'DELETE');closeDrawer();await load();route();toast('Deleted.')}catch(x){toast(x.message,1)}}

// ── Pilot ──
async function vPilot(){const p=await j('/api/admin/pilot');const pil=new Set(p.pilot_orgs);
 const pick=`<div class=panel><div class=panel-h><h2>Clinics in the pilot</h2><span class="small muted">Switch a clinic in or out</span></div>${shownOrgs().map(o=>`<div class=item><span class=av>${e(ini(o.name))}</span><div class=tx><div class=t>${e(o.name)}</div><div class=sb>${o.users.length} ${o.users.length==1?'person':'people'}${o.test_clinic?' · test clinic':''}</div></div><button class="sw ${pil.has(o.org_key)?'on':''}" onclick="togglePilot('${e(o.org_key)}',this).then(route)"></button></div>`).join('')||'<div class=empty>No clinics yet.</div>'}</div>`;
 if(!p.clinics.length)return head('Pilot','The pilot clinics side by side: what each still needs, and what it has used of the MVP.')+`<div class=panel><div class=empty>No pilot clinics chosen yet. Switch them on below, or from a clinic's page.</div></div>`+pick;
 const card=c=>{if(c.error)return `<div class=pc><h2>${e(c.org_key)}</h2><div class=err>${e(c.error)}</div></div>`;const r=c.readiness||{},u=c.usage||{};
  const pct=r.required?Math.round(r.done/r.required*100):0;
  return `<div class=pc><div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px"><div><h2>${e(c.name)}</h2><div class="small muted">${c.people} ${c.people==1?'person':'people'}${u.allowed?' · <span class="pill orange">Test mode</span>':' · <span class="pill green">Live</span>'}</div></div><a class="btn ghost sm" href="#clinics/${encodeURIComponent(c.org_key)}">Clinic →</a></div>
  ${r.error?`<div class=err>${e(r.error)}</div>`:`<div><div style="display:flex;align-items:baseline;gap:8px"><span class=big>${r.done}/${r.required}</span><span class=muted>required steps done</span>${r.ready?'<span class="pill green">Ready</span>':''}</div><div class="bar g" style="margin-top:8px"><i style="width:${pct}%"></i></div></div>
  ${r.next?`<div class=small><span class=muted>Next:</span> <b style="font-weight:500">${e(r.next.title)}</b> <span class="pill ${r.next.owner==='althais'?'blue':'gray'}">${r.next.owner==='althais'?'Althais':'Clinic'}</span><div class=muted style="margin-top:2px">${e(r.next.how)}</div></div>`:''}
  ${(r.open||[]).length>1?`<details><summary class="small muted" style="cursor:pointer">All ${r.open.length} open steps</summary><ul>${r.open.map(s=>`<li>${e(s.title)} <span class=muted>(${s.owner==='althais'?'Althais':'clinic'})</span></li>`).join('')}</ul></details>`:''}`}
  ${u.error?`<div class=err>${e(u.error)}</div>`:`<div class=use><div><b>${(u.mining&&u.mining.steps||0).toLocaleString()}</b>task-mining steps</div><div><b>${u.trials?u.trials.patients:0}</b>patients for trial matching</div><div><b>${u.trials?u.trials.protocols.length:0}</b>sponsor protocols</div><div><b>${u.capture?u.capture.records:0}</b>patients captured in the browser</div></div>`}</div>`};
 return head('Pilot','The pilot clinics side by side: what each still needs, and what it has used of the MVP. Live from each clinic’s own checklist.',`<button class="btn ghost" onclick="route()">Refresh</button>`)+
 `<div class=grid2 style="margin-bottom:16px">${p.clinics.map(card).join('')}</div>`+pick}

// ── Plans ──
function vPlans(){const os=shownOrgs();return head('Plans & tools','What each plan opens for a clinic. Change a clinic’s plan from its page.')+
 `<div class=grid2>${PLAN_KEYS.map(k=>{const n=os.filter(o=>o.products.includes(k)).length;return `<div class=plan><div style="display:flex;justify-content:space-between"><h2>${PLANS[k][0]}</h2><span class=pill>${n} clinic${n==1?'':'s'}</span></div><div class="small muted" style="margin-top:4px">${e(PLANS[k][1])}</div><ul>${PLANS[k][2].map(x=>`<li>${e(x)}</li>`).join('')}</ul></div>`}).join('')}
 <div class=plan><div style="display:flex;justify-content:space-between"><h2>Althea</h2><span class=pill>${os.filter(o=>o.althea).length} clinics</span></div><div class="small muted" style="margin-top:4px">The assistant, on top of any plan. Switched per clinic.</div></div></div>`}

// ── Settings ──
function vSettings(){const s=D.set;const sel=(k,opts)=>`<select onchange="saveSet('${k}',${typeof s[k]==='number'?'Number(this.value)':'this.value'})">${opts.map(([v,l])=>`<option value="${v}" ${String(s[k])===String(v)?'selected':''}>${l}</option>`).join('')}</select>`;
 const sw=k=>`<button class="sw ${s[k]?'on':''}" onclick="saveSet('${k}',!this.classList.contains('on'))"></button>`;
 const row=(t,sb,ctl)=>`<div class=setrow><div><div class=t>${t}</div><div class=sb>${sb}</div></div>${ctl}</div>`;
 return head('Settings','How Althais works for new clinics, and how this console behaves.')+
 `<div class=panel><div class=panel-h><h2>Sign-ups and plans</h2></div>${row('New sign-ups open','People can create a new clinic from the sign-up form. Off: invitation only.',sw('signups_open'))}
 ${row('Plan for a brand-new clinic','What a clinic gets the moment it signs up.',sel('new_clinic_plan',[['suite','Full Suite'],['scribe','Scribe'],['coding','Coding'],['insurance','Insurance'],['staff','Team'],['none','No access until switched on']]))}
 ${row('Clinics may type their own color','Besides the palette (edit the palette in Classic admin).',sw('clinic_custom_color'))}</div>
 <div class=panel><div class=panel-h><h2>Security</h2></div>${row('Admin sign-in lasts','After this, sign in again (with two-step login).',sel('session_hours',[[1,'1 hour'],[4,'4 hours'],[8,'8 hours'],[12,'12 hours'],[24,'24 hours']]))}</div>
 <div class=panel><div class=panel-h><h2>This console</h2></div>${row('Hide test accounts','Leave out .test / .example addresses and test clinics from counts and lists.',sw('hide_test_accounts'))}
 ${row('“Not seen lately” after','When an account counts as quiet.',sel('inactive_after_days',[[14,'14 days'],[30,'30 days'],[60,'60 days'],[90,'90 days']]))}
 ${row('Opens on','The page this console starts on.',sel('start_page',[['overview','Overview'],['orgs','Clinics'],['accounts','Accounts'],['pilot','Pilot'],['plans','Plans & tools']]))}</div>`}
async function saveSet(k,v){try{D.set=await send('/api/admin/settings','PUT',{[k]:v});toast('Saved.');route()}catch(x){toast(x.message,1)}}

// ── System ──
async function vSystem(){const g=u=>j(u).catch(x=>({__err:x.message}));
 const [em,enc,ag,al,ch,dd]=await Promise.all([g('/api/admin/email'),g('/api/admin/encryption'),g('/api/admin/agent/status'),g('/api/admin/alerts'),g('/api/admin/clearinghouse'),g('/api/admin/demo-data')]);
 const st=(ok,t)=>`<span class="pill ${ok?'green':ok===false?'red':'gray'}">${t}</span>`;const fail=x=>x&&x.__err?`<div class="panel-b err">${e(x.__err)}</div>`:'';
 const ai=(ag&&ag.ai)||{};
 return head('System','Email, encryption, AI, alerts and the clearinghouse: the things that must be right before a real clinic’s data comes in.')+
 `<div class=grid2><div class=panel><div class=panel-h><h2>Email</h2>${em.__err?'':st(em.keySet&&!em.problem,em.keySet&&!em.problem?'Working':'Not set up')}</div>${fail(em)||`<div class=panel-b><div class=small>From <span class=mono>${e(em.from)}</span>${em.lastSend&&em.lastSend.at?` · last send ${when(em.lastSend.at)} ${em.lastSend.ok?'ok':'<span class=err>failed</span>'}`:''}</div>${em.problem?`<div class="small err" style="margin-top:6px">${e(em.problem)}</div>`:''}
  <div class=tools style="margin-top:10px"><input id=etest type=email placeholder="you@althais.com" style="flex:1"><button class="btn ghost sm" onclick="testEmail(this)">Send a test</button></div><div id=eres class="small muted" style="margin-top:6px"></div></div>`}</div>
 <div class=panel><div class=panel-h><h2>Encryption</h2>${enc.__err?'':st(!!enc.envelope,enc.envelope?'Cloud KMS envelope':'App key only')}</div>${fail(enc)||`<div class=panel-b small>${enc.kek?`Key: <span class=mono>${e(enc.kek.name||enc.kek)}</span><br>`:''}${(enc.dataKeys||[]).length} data key(s). Patient data is sealed before it's written.${enc.envelope?'':'<div class=muted style="margin-top:6px">Production should use the Cloud KMS envelope (KMS_KEK_NAME).</div>'}</div>`}</div>
 <div class=panel><div class=panel-h><h2>AI and agents</h2>${ag.__err?'':st(ai.provider==='vertex',ai.provider==='vertex'?'Vertex, under the BAA':'Provider: '+e(ai.provider||'none'))}</div>${fail(ag)||`<div class=panel-b small>Models: <span class=mono>${e(ai.model||'—')}</span> / <span class=mono>${e(ai.fast_model||'—')}</span>${ai.location?` · ${e(ai.location)}`:''}<br>
  Row-level security: ${ag.rls&&ag.rls.rls?st(true,'on'):st(false,'off')} <span class=muted>${e(ag.rls&&ag.rls.why||'')}</span><br>Rules version <span class=mono>${e(ag.rulesVersion||'')}</span>${ai.provider==='vertex'?'<div class=muted style="margin-top:6px">Check both models are GA (not preview) before real patient data.</div>':''}</div>`}</div>
 <div class=panel><div class=panel-h><h2>Alerts</h2>${al.__err?'':st(al.emailOn,al.emailOn?'Emailing '+al.recipients:'Not emailing')}</div>${fail(al)||((al.recent||[]).length?(al.recent||[]).slice(0,6).map(a=>`<div class=item><div class=tx><div class=t>${e(a.title||a.kind||'Alert')}</div><div class=sb>${e(a.detail||'')}</div></div><span class="small muted">${when(a.at||a.created_at)}</span></div>`).join(''):'<div class=empty>No recent alerts.</div>')}</div>
 <div class=panel><div class=panel-h><h2>Clearinghouse (Althais account)</h2>${ch.__err?'':st(!!ch.last4,ch.last4?'Connected':'Not connected')}</div>${fail(ch)||`<div class=panel-b small>${ch.last4?`${e(ch.partner||'Claim.MD')} key ••••${e(ch.last4)}, by ${e(ch.connectedBy)} ${when(ch.connectedAt)} · ${ch.sent} sent${ch.pollError?`<div class=err>${e(ch.pollError)}</div>`:''}${ch.eraError?`<div class=err>${e(ch.eraError)}</div>`:''}<div class=tools style="margin-top:8px"><button class="btn danger sm" onclick="chDisconnect()">Disconnect</button></div>`:
  `<div class=muted style="margin-bottom:8px">Paste the account key yourself; it's stored encrypted and never shown again.</div><div class=tools><input id=chkey type=password autocomplete=off placeholder="Account key" style="flex:1"><button class="btn sm" onclick="chConnect()">Connect</button></div>`}</div>`}</div>
 <div class=panel><div class=panel-h><h2>Demo clinics (for sales demos)</h2>${dd.__err?'':st(dd.loaded>0,dd.loaded?dd.loaded+' of '+dd.total+' loaded':'Not loaded')}</div>${fail(dd)||`<div class=panel-b small><div class=muted>${(dd.sites||[]).map(e).join(' · ')}</div><div class=tools style="margin-top:10px"><button class="btn ghost sm" onclick="demo('load')">Load</button><button class="btn ghost sm" onclick="demo('remove')">Remove</button></div></div>`}</div></div>`}
async function testEmail(b){b.disabled=true;try{const r=await send('/api/admin/email/test','POST',{to:$('etest').value.trim()});$('eres').innerHTML=r.ok?`<span style="color:var(--green)">Sent to ${e(r.to)}.</span>`:`<span class=err>Not sent: ${e(JSON.stringify(r.resend))}</span>`}catch(x){$('eres').innerHTML=`<span class=err>${e(x.message)}</span>`}finally{b.disabled=false}}
async function chConnect(){const k=$('chkey').value.trim();if(!k)return;try{await send('/api/admin/clearinghouse','PUT',{accountKey:k});toast('Connected.');route()}catch(x){toast(x.message,1)}}
async function chDisconnect(){if(!confirm('Disconnect the clearinghouse account? Claims stop going out until it is connected again.'))return;try{await send('/api/admin/clearinghouse','DELETE');toast('Disconnected.');route()}catch(x){toast(x.message,1)}}
async function demo(action){if(action==='remove'&&!confirm('Remove the demo clinicians and their activity?'))return;try{const r=await send('/api/admin/demo-data','POST',{action});toast(action==='load'?`Loaded ${r.added}.`:`Removed ${r.removed}.`);await load();route()}catch(x){toast(x.message,1)}}

// ── Audit log ──
async function vAudit(){const rows=await j('/api/admin/audit-log');
 return head('Audit log','Every admin action: sign-ins, access changes, views-as, deletions. Kept for compliance.')+
 `<div class=panel><table><thead><tr><th>When</th><th>Who</th><th>What</th><th>On</th><th>Detail</th></tr></thead><tbody>${rows.map(r=>`<tr><td class="small muted" style="white-space:nowrap">${new Date(r.created_at).toLocaleString()}</td><td>${e(r.actor_email)}</td><td><span class=pill>${e(String(r.action).replace(/_/g,' '))}</span></td><td>${e(r.target||'')}</td><td class="small muted">${e(r.detail||'')}</td></tr>`).join('')||'<tr><td colspan=5 class=empty>Nothing yet.</td></tr>'}</tbody></table></div>`}

const VIEWS={overview:vOverview,clinics:vClinics,orgs:vClinics,accounts:vAccounts,pilot:vPilot,plans:vPlans,settings:vSettings,system:vSystem,audit:vAudit};
const curKey=()=>{const k=location.hash.slice(1).split(/[/?]/)[0];return k==='orgs'?'clinics':k};
let N=0;
async function route(){const raw=location.hash.slice(1);const [k,arg]=[raw.split(/[/?]/)[0],raw.split('?')[0].split('/')[1]];const key=VIEWS[k]?k:(D.set.start_page==='orgs'?'clinics':D.set.start_page)||'overview';
 const n=++N;nav(key==='orgs'?'clinics':key);document.title=(NAV.flatMap(g=>g[1]).find(x=>x[0]===key)||[0,'Admin'])[1]+' · Althais admin';$('drawer').hidden=true;
 try{const html=await VIEWS[key](arg);if(n!==N)return;$('view').innerHTML=html}catch(x){if(n===N)$('view').innerHTML=head('Admin','','')+`<div class=panel><div class="empty err">${e(x.message)}</div></div>`}}
window.addEventListener('hashchange',()=>{route();document.querySelector('.main').scrollTop=0});
(async()=>{try{await load()}catch(x){$('view').innerHTML=`<div class="empty err">${e(x.message)}</div>`;return}route();
 try{const s=await j('/admin/api/session/status');if(s&&s.expires_at)$('sess').textContent='Signed in until '+new Date(s.expires_at).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})}catch(x){}})();
</script></body></html>"""
