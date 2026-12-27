"""The Althais admin console (/admin): the founders' view across every clinic, in the Ops console's look.

Same admin sign-in and the same admin APIs as before (auth.py, security.py, clinic_data.py, demo_data.py, ops_alerts.py,
agent_review.py, billing_activation.py); the previous page stays at /admin/classic. Overview, Requests and each clinic's live state
come from clinic_program/monitor_page.py and refresh by themselves. System puts email, encryption, AI, alerts, the clearinghouse and demo
data on one page.
"""
from __future__ import annotations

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
.orb-w{display:inline-flex;align-items:center;gap:10px;min-width:0}.orb-x{display:flex;flex-direction:column;gap:1px;min-width:0}.orb-c{flex:none;display:inline-block;width:40px;height:40px}.orb-c canvas{display:block;width:100%;height:100%}.orb-c.off{opacity:.35;filter:grayscale(1)}.orb-c.none,.orb-t.none{display:none}
.orb-t{display:block;font-size:12.5px;line-height:1.4;color:var(--muted)}.orb-t b{font-weight:600;color:var(--ink2)}.orb-t.needs b{color:var(--orange)}.orb-t.failed b,.orb-t .orb-e{color:var(--red)}.orb-t.working b{color:var(--blue)}.orb-t.done b{color:var(--green)}.orb-t .orb-e{display:block}
.ag{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:14px 18px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);border:1px solid var(--line);border-radius:12px;overflow:hidden;margin-bottom:22px}.kpis>*{padding:15px 18px;border-left:1px solid var(--line2);background:var(--panel)}.kpis>*:first-child{border-left:0}.kpis .k{color:var(--ink2);font-size:13px}.kpis .v{font-size:25px;font-weight:500;letter-spacing:-.01em;margin:3px 0 1px;font-variant-numeric:tabular-nums}.kpis .s{color:var(--muted);font-size:12.5px}
.need{display:flex;align-items:center;gap:14px;padding:13px 18px;border-bottom:1px solid var(--line2)}.need:last-child{border-bottom:0}.need:hover{background:var(--card)}.need i{width:9px;height:9px;border-radius:50%;flex:none;background:var(--muted)}.need.bad i{background:var(--red)}.need.warn i{background:#d08a2e}.need .tx .t,.need .tx .sb{white-space:normal}
.sect{margin:0 0 26px}.sect>h2{font-size:17px;margin:0 0 11px}.okay{padding:16px 18px;color:var(--ink2);display:flex;gap:11px;align-items:center}.okay i{width:9px;height:9px;border-radius:50%;background:var(--green)}
.steps6{display:flex;gap:4px;margin:10px 0 6px}.steps6 i{flex:1;height:6px;border-radius:9px;background:var(--gray-bg)}.steps6 i.on{background:var(--ink)}
.rq{padding:16px 18px;border-bottom:1px solid var(--line2)}.rq:last-child{border-bottom:0}.rq .tools{margin-top:10px}.kvs{display:grid;grid-template-columns:130px 1fr;gap:7px 14px;font-size:13.5px}.kvs span:nth-child(odd){color:var(--muted)}
.ckl{list-style:none;margin:8px 0 0;padding:0;font-size:13px}.ckl li{padding:3px 0;color:var(--ink2)}.ckl li.ok::before{content:'✓ ';color:var(--green)}.ckl li.no::before{content:'○ ';color:var(--muted)}
.fresh{font-size:12.5px;color:var(--muted)}.fresh.bad{color:var(--red)}
@media(max-width:900px){.kpis{grid-template-columns:1fr 1fr}.kpis>*:nth-child(3){border-left:0}.kpis>*:nth-child(n+3){border-top:1px solid var(--line2)}}
@media(max-width:820px){.app{flex-direction:column;height:auto}.side{width:auto;padding:12px 14px 6px;position:sticky;top:0;z-index:20;background:var(--bg)}.brand{padding-bottom:8px}.nav{display:flex;gap:4px;overflow-x:auto}.nav .sec,.side .theme,.side .foot{display:none}.nav a{white-space:nowrap;padding:8px 11px}.nav a svg{display:none}.main{margin:0;border-radius:0;border-width:1px 0 0;overflow:visible}.view{padding:22px 14px 50px}h1{font-size:26px}.panel{overflow-x:auto}.head .tools input{width:100%!important}}
</style></head><body>
<div class=app>
<aside class=side>
  <div class=brand><i aria-hidden=true></i>ALTHAIS<em>Admin</em></div>
  <nav class=nav id=nav></nav>
  <div class=theme id=theme role=group aria-label="Color theme"></div>
  <div class=foot><b style="color:var(--ink);font-weight:500">Althais team</b><span id=sess></span>
    <a href="/admin/classic">Classic admin (brand colors)</a><button id=logout>Sign out</button></div>
</aside>
<main class=main><div class=view id=view></div></main>
</div>
<div class=drawer id=drawer hidden><div class=in id=drawerIn></div></div>
<script src="/static/ops/althais-orb.js"></script>
<script>
const $=id=>document.getElementById(id);
const e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// A value as a JavaScript string inside an onclick attribute. Clinic names come from sign-up: never put one there any other way.
const q=s=>e(JSON.stringify(String(s??'')));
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
 plans:'<rect x=4 y=4.5 width=16 height=15 rx=2 /><path d="M8 9h8M8 12.5h8M8 16h5"/>',
 settings:'<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx=16 cy=7 r=2 /><circle cx=10 cy=17 r=2 />',system:'<rect x=3.5 y=4.5 width=17 height=11.5 rx=2 /><path d="M8.5 20h7M12 16v4"/>',
 requests:'<path d="M4 13.5 6.5 5h11L20 13.5V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"/><path d="M4 13.5h4.5l1.5 2.5h4l1.5-2.5H20"/>',
 audit:'<path d="M12 3.5 19.5 6v5.5c0 4.5-3.2 8-7.5 9-4.3-1-7.5-4.5-7.5-9V6z"/><path d="M9 12h6M9 15h4"/>'};
const ico=(k,s=17)=>`<svg width=${s} height=${s} viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=1.7 stroke-linecap=round stroke-linejoin=round>${I[k]}</svg>`;
const NAV=[['Workspace',[['overview','Overview'],['requests','Requests'],['clinics','Clinics'],['accounts','Accounts']]],['Configuration',[['plans','Plans & tools'],['settings','Settings'],['system','System'],['audit','Audit log']]]];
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
function nav(active){$('nav').innerHTML=NAV.map(([g,items])=>`<div class=sec>${g}</div>`+items.map(([k,l])=>{const n=k==='requests'?openReq().length||'':k==='clinics'?shownOrgs().length:k==='accounts'?shownUsers().length:'';
 return `<a href="#${k}" class="${k===active?'on':''}">${ico(k)}<span>${l}</span>${n!==''?`<span class=n>${n}</span>`:''}</a>`}).join('')).join('')}
function theme(){try{return localStorage.getItem('althais-ops-theme')||'system'}catch(x){return'system'}}
function setTheme(t){try{localStorage.setItem('althais-ops-theme',t)}catch(x){}if(t==='system')document.documentElement.removeAttribute('data-theme');else document.documentElement.setAttribute('data-theme',t);drawTheme()}
function drawTheme(){$('theme').innerHTML=[['light','Light'],['dark','Dark'],['system','System']].map(([k,l])=>`<button class="${k===theme()?'on':''}" onclick="setTheme('${k}')">${l}</button>`).join('')}
drawTheme();
$('logout').onclick=async()=>{await fetch('/admin/logout',{method:'POST',credentials:'same-origin'});location.href='/admin/login'};
const head=(t,lead,tools)=>`<div class=head><div><h1>${t}</h1><p class=lead>${lead}</p></div><div class=tools>${tools||''}</div></div>`;

// ── Live state of every clinic (monitor_page.py) ──
let M={clinics:[],attention:[],at:null},MBAD='';
const mOf=org=>M.clinics.find(c=>c.org===org),mine=c=>!(D.set.hide_test_accounts&&c.test),live=()=>M.clinics.filter(mine);
const reqs=()=>live().flatMap(c=>(c.requests||[]).map(r=>({...r,test:c.test}))),openReq=()=>reqs().filter(r=>!['approved','declined'].includes(r.status)&&!r.test);
async function mload(fresh){try{M=await j('/api/admin/monitor'+(fresh?'?fresh=1':''));MBAD=''}catch(x){MBAD=x.message}}
const hrs=h=>Number(h||0).toLocaleString(undefined,{maximumFractionDigits:0})+' h';
const WATCH={pending_consent:['Setting up','gray'],active:['Watching','green'],paused:['Paused','orange'],complete:['Finished','blue'],'':['Not started','gray']};
const wpill=c=>{const w=WATCH[c.status||'']||[c.status,'gray'];return `<span class="pill ${w[1]}">${w[0]}${c.status==='active'&&c.progress?`, day ${c.progress.day} of ${c.progress.of}`:''}</span>`};
const freshLine=()=>!M.at&&!MBAD?'<span class=fresh>Reading every clinic…</span>':MBAD?`<span class="fresh bad">Can’t refresh: ${e(MBAD)}. Showing ${when(M.at)}.</span>`:`<span class=fresh>Updated ${when(M.at)}</span>`;
const hrefOf=a=>a.tab==='requests'?'#requests':'#clinics/'+encodeURIComponent(a.org);
// Orbs: one per agent slot, kept across redraws, state set from the server's answer only
const ORBS=new Map();
const WORD={watching:'Watching',working:'Working',needs:'Waiting on the clinic',done:'Done'};
const agent=(org,a)=>`<span class=orb-w><span class="orb-c${a.on?'':' off'}" data-o="${e(org+'|'+a.key)}" data-s="${a.state}" data-t="${a.tone}" aria-hidden=true></span><span class=orb-x><span class=t>${e(a.name)}</span><span class="orb-t ${a.rank==='failed'?'failed':a.on?a.state:''}"><b>${a.rank==='failed'?'Failed':a.on?WORD[a.state]:'Off'}</b> · ${e(a.text)}${a.error?`<span class=orb-e>${e(a.error)}</span>`:''}</span></span></span>`;
function orbs(){document.querySelectorAll('[data-o]').forEach(b=>{const id=b.dataset.o+(b.closest('.drawer')?'|d':''),s=b.dataset.s;let o=ORBS.get(id);
  if(!o){const cv=document.createElement('canvas');b.appendChild(cv);o={cv,s,orb:AlthaisOrb.mount(cv,{tone:b.dataset.t,state:s})};ORBS.set(id,o)}
  else{if(o.cv.parentNode!==b)b.appendChild(o.cv);if(o.s!==s)o.orb.set({state:o.s=s})}});
 ORBS.forEach((o,id)=>{if(!o.cv.isConnected){o.orb.destroy();ORBS.delete(id)}})}
const busyAgents=c=>(c.agents||[]).filter(a=>!a.hidden&&(a.state!=='watching'));

// ── Overview: what needs you, then every clinic ──
function vOverview(){setTimeout(orbs,0);const cs=live(),real=cs.filter(c=>!c.test),need=M.attention.filter(a=>mine(a));
 const w=cs.filter(c=>c.status==='active'),ppl=cs.reduce((n,c)=>n+(c.people||[]).filter(p=>p.state==='on').length,0),day=cs.reduce((n,c)=>n+(c.steps_day||0),0),h=cs.reduce((n,c)=>n+(c.hours||0),0);
 const act=cs.flatMap(c=>busyAgents(c).map(a=>({c,a}))).sort((x,y)=>['failed','working','needs','done'].indexOf(x.a.rank)-['failed','working','needs','done'].indexOf(y.a.rank));
 const sys=[];if(!D.set.signups_open)sys.push(['warn','New sign-ups are paused','People need an invitation to join.','#settings']);if(SYS.email)sys.push(['bad','Email isn’t going out',SYS.email,'#system']);if(SYS.alerts===false)sys.push(['warn','Alerts aren’t being emailed to anyone','Problems show only on the System page.','#system']);
 const LV={bad:0,warn:1,info:2},all=sys.map(([level,text,sub,href])=>({level,text,sub,href})).concat(need.map(a=>({...a,href:hrefOf(a)}))).sort((a,b)=>(a.test?1:0)-(b.test?1:0)||LV[a.level]-LV[b.level]);
 return head('Overview',real.length?`${real.length} clinic${real.length==1?'':'s'}${cs.length>real.length?` and ${cs.length-real.length} test clinic${cs.length-real.length==1?'':'s'}`:''}.`:'No clinics yet.',freshLine()+'<button class="btn ghost sm" onclick="again(this)">Refresh</button>')+
 `<div class=kpis><div><div class=k>Being watched now</div><div class=v>${w.length}</div><div class=s>${ppl} ${ppl==1?'person':'people'} seen working lately</div></div>
 <div><div class=k>Steps in the last day</div><div class=v>${day.toLocaleString()}</div><div class=s>across every clinic</div></div>
 <div><div class=k>Confirmed waste</div><div class=v>${hrs(h)}</div><div class=s>a month, said real by clinics</div></div>
 <a href="#requests"><div class=k>Open requests</div><div class=v>${openReq().length}</div><div class=s>fixes clinics asked for</div></a></div>
 <div class=sect><h2>Needs you</h2><div class=panel>${all.map(a=>`<a class="need ${a.level}" href="${a.href}"><i></i><div class=tx><div class=t>${a.org?e(a.org)+(a.test?' <span class="pill orange">Test</span>':'')+': ':''}${e(a.text)}</div>${a.sub?`<div class=sb>${e(a.sub)}</div>`:''}</div><span class=muted>→</span></a>`).join('')||'<div class=okay><i></i>Nothing needs you right now.</div>'}</div></div>
 <div class=sect><h2>Clinics</h2><div class=panel><table><thead><tr><th>Clinic</th><th>Watching</th><th class=num>People</th><th class=num>Steps today</th><th>Last step</th><th class=num>Findings</th><th class=num>Confirmed</th></tr></thead><tbody>${cs.map(c=>c.error?`<tr><td class=t>${e(c.org)}</td><td colspan=6 class=err>Couldn’t be read: ${e(c.error)}</td></tr>`:`<tr class=row onclick="location.hash=${q('clinics/'+encodeURIComponent(c.org))}"><td><a class=t href="#clinics/${encodeURIComponent(c.org)}">${e(c.org)}</a>${c.test?' <span class="pill orange">Test</span>':''}</td><td>${wpill(c)}</td><td class=num>${c.people.length?c.people.filter(p=>p.state==='on').length+' of '+c.people.length:'<span class=muted>none</span>'}</td><td class=num>${c.steps_day.toLocaleString()}</td><td class="small muted">${c.last_step?when(c.last_step):'never'}</td><td class=num>${c.findings.new+c.findings.confirmed+c.findings.resolved}${c.findings.new?` <span class="small muted">${c.findings.new} new</span>`:''}</td><td class=num>${c.hours?hrs(c.hours)+'/mo':'<span class=muted>0</span>'}</td></tr>`).join('')||'<tr><td colspan=7 class=empty>No clinics yet. <a href="#clinics" style="text-decoration:underline">Add one</a>.</td></tr>'}</tbody></table></div></div>
 <div class=sect><h2>Agents with something going on</h2><div class="panel">${act.length?`<div class="panel-b ag">${act.slice(0,24).map(({c,a})=>`<a href="#clinics/${encodeURIComponent(c.org)}" style="min-width:0">${agent(c.org,a)}<div class="small muted" style="margin:2px 0 0 50px">${e(c.org)}</div></a>`).join('')}</div>`:'<div class=okay><i style="background:var(--muted)"></i>Every agent is idle.</div>'}</div></div>`}
async function again(b){b.disabled=true;await mload(1);route()}

// ── Requests: what clinics asked us to fix ──
const RQ={open:['New','red'],building:['Building','blue'],testing:['Testing','purple'],approved:['Ready','green'],declined:['Declined','gray']},RQB={building:'Start building',testing:'Move to testing',approved:'Mark ready',declined:'Decline'};
function vRequests(){const all=reqs(),open=all.filter(r=>!['approved','declined'].includes(r.status)),done=all.filter(r=>['approved','declined'].includes(r.status));
 const row=r=>`<div class=rq><div style="display:flex;gap:10px;align-items:baseline;justify-content:space-between"><div class=t style="white-space:normal">${e(r.title)}</div><span class="pill ${RQ[r.status][1]}">${RQ[r.status][0]}</span></div>
  <div class="small muted" style="margin-top:3px"><a href="#clinics/${encodeURIComponent(r.org)}" style="text-decoration:underline">${e(r.org)}</a>${r.test?' (test)':''} · asked ${when(r.at)}${r.hours?' · about '+hrs(r.hours)+' a month':''}</div>${r.fix?`<div class=small style="margin-top:6px">Suggested fix: ${e(r.fix)}</div>`:''}
  ${r.next.length?`<div class=tools>${r.next.map(n=>`<button class="btn ${n==='declined'?'ghost':n===r.next[0]?'':'ghost'} sm" onclick="moveReq(${q(r.org)},${r.id},'${n}',this)">${r.status==='testing'&&n==='building'?'Back to building':RQB[n]}</button>`).join('')}</div>`:''}</div>`;
 return head('Requests','Problems a clinic confirmed and asked Althais to fix. The clinic sees each step you mark here.',freshLine())+
 `<div class=panel>${open.map(row).join('')||'<div class=okay><i></i>No open requests.</div>'}</div>${done.length?`<div class=sect><h2>Closed</h2><div class=panel>${done.map(row).join('')}</div></div>`:''}`}
async function moveReq(org,id,status,b){if(status==='declined'&&!confirm('Decline this request? The clinic sees “We can’t fix this one”. It can’t be reopened.'))return;b.disabled=true;
 try{await send('/api/admin/monitor/request','POST',{org,id,status});await mload(1);route();toast('Updated. The clinic can see it.')}catch(x){toast(x.message,1);b.disabled=false}}

// ── One clinic's live state, at the top of its page ──
const SETUP=[['start','Dates'],['consent','Consent'],['baa','BAA'],['sites','Sites'],['people','People'],['watching','Started']];
function liveBox(key){const c=mOf(key);if(!c)return '';if(c.error)return `<div class=box><h4>Right now</h4><div class="small err">Couldn’t be read: ${e(c.error)}</div></div>`;
 const at=c.next_key?SETUP.findIndex(s=>s[0]===c.next_key):SETUP.length,on=c.people.filter(p=>p.state==='on').length,quiet=c.people.filter(p=>p.state==='quiet').length;
 return `<div class=box><h4>Watching ${wpill(c)}</h4>${c.status?`<div class=steps6>${SETUP.map((s,i)=>`<i class="${i<at?'on':''}" title="${s[1]}"></i>`).join('')}</div><div class="small muted">${c.next?'Next: '+e(c.next):c.status==='active'?'Set up and running':''}</div>
  ${!c.baa&&!c.test&&c.status!=='complete'?`<div class=tools style="margin:10px 0"><button class="btn sm" onclick="confirmBaa(${q(key)},this)">Confirm its signed BAA</button><span class="small muted">Only once both sides have signed.</span></div>`:''}
  <div class=kvs style="margin-top:10px"><span>Dates</span><span>${e(c.from)} to ${e(c.to)}</span><span>Agreements</span><span>Consent ${c.consent?'recorded':'not recorded'}, BAA ${c.baa?'confirmed':c.test?'not needed (test)':'<b class=err>not confirmed</b>'}</span>
  <span>People</span><span>${c.people.length} joined, ${on} working lately${quiet?`, <span class=err>${quiet} gone quiet</span>`:''}${c.invited?`, ${c.invited} not joined yet`:''}</span><span>Steps</span><span>${c.steps.toLocaleString()} in all, ${c.steps_day.toLocaleString()} in the last day${c.last_step?', last '+when(c.last_step):''}</span>
  ${c.sites.map(s=>`<span>${e(s.app)}</span><span>${e(s.match)}: ${s.steps.toLocaleString()} steps${s.recognised==null?'':`, <span class="${s.recognised<.5?'err':''}">${Math.round(s.recognised*100)}% of screens recognised</span>`}</span>`).join('')}</div>`:'<div class="small muted">This clinic hasn’t started setup.</div>'}</div>
 <div class=box><h4>What was found</h4><div class="small muted">${c.findings.new} new, ${c.findings.confirmed} confirmed, ${c.findings.resolved} fixed, ${c.findings.rejected} said not a problem</div>${c.top.map(f=>`<div style="display:flex;justify-content:space-between;gap:12px;padding:7px 0 0;font-size:13.5px"><span>${e(f.title)}</span><span class="muted" style="white-space:nowrap">${f.hours?f.hours+' h/mo':''}</span></div>`).join('')}</div>
 <div class=box><h4>Agents</h4><div class=ag>${c.agents.filter(a=>!a.hidden).map(a=>agent(key,a)).join('')}</div></div>
 <div class=box id=rollbox><h4>How far billing agents may go</h4><div class="small muted">Loading…</div></div>`}
async function rollBox(key){const b=$('rollbox');if(!b)return;try{const c=(await j('/api/admin/agents')).clinics.find(x=>x.org===key);if(!c||c.error)throw new Error(c?c.error:'No agents yet.');
 const down={pilot:'shadow',live:'pilot'}[c.stage],ready=c.next&&c.checks.every(k=>k.ok);
 b.innerHTML=`<h4>How far billing agents may go <span class="pill">${c.test_mode?'test mode':{shadow:'suggestions only',pilot:'pilot',live:'live'}[c.stage]}</span>${c.paused?` <span class="pill red">paused ${c.paused_by_althais?'by Althais':'by the clinic'}</span>`:''}</h4>
 ${c.next?`<div class="small muted">Before it can move to ${c.next}:</div><ul class=ckl>${c.checks.map(k=>`<li class=${k.ok?'ok':'no'}>${e(k.title)} <span class=muted>· ${e(k.detail)}</span></li>`).join('')}</ul>`:''}
 <div class=tools style="margin-top:10px">${c.next?`<button class="btn sm" ${ready?'':'disabled'} onclick="roll(${q(key)},'stage','${c.next}')">Move to ${c.next}</button>`:''}${down&&!c.test_mode?`<button class="btn ghost sm" onclick="roll(${q(key)},'stage','${down}')">Back to ${down}</button>`:''}<button class="btn ghost sm" onclick="roll(${q(key)},'${c.paused?'resume':'pause'}')">${c.paused?'Turn agents back on':'Pause all agents'}</button></div>`}catch(x){b.innerHTML='<h4>How far billing agents may go</h4><div class="small muted">'+e(x.message)+'</div>'}}
async function roll(org,action,stage){let reason='';if(action==='pause'){reason=prompt('Why pause the agents at '+org+'? The clinic sees this.');if(reason===null)return}else if(!confirm((action==='resume'?'Turn the agents back on at ':'Move to '+stage+': ')+org+'?'))return;
 try{await send('/api/admin/agents','POST',{org,action,stage,reason});toast('Done.');rollBox(org);mload(1)}catch(x){toast(x.message,1)}}
async function confirmBaa(org,b){if(!confirm('Has the business associate agreement between Althais and '+org+' been signed by both sides? Real patient systems can be watched after this.'))return;b.disabled=true;
 try{await send('/api/admin/watching/baa','POST',{org});await mload(1);toast('Confirmed.');openClinic(org);nav('clinics')}catch(x){toast(x.message,1);b.disabled=false}}

// ── Clinics ──
let CQ='';
function vClinics(arg){const t=CQ.toLowerCase();
 const rows=shownOrgs().filter(o=>!t||o.name.toLowerCase().includes(t)||o.users.some(x=>x.includes(t)));
 setTimeout(()=>{const s=$('cq');if(s){s.oninput=()=>{CQ=s.value;$('ctab').innerHTML=clinicRows()};}if(arg)openClinic(decodeURIComponent(arg))},0);
 return head('Clinics','Open one to see what is happening there, and to change its plan, people or access.',`<input id=cq type=search placeholder="Search clinics or people" value="${e(CQ)}" style="width:240px"><a class="btn ghost" href="/api/admin/export/orgs.csv">Export CSV</a><button class=btn onclick="newClinic()">Add clinic</button>`)+
 `<div class=panel><table><thead><tr><th>Clinic</th><th>Watching</th><th>Plan</th><th>Type</th><th class=num>People</th><th class=num>Monthly</th><th>Started</th></tr></thead><tbody id=ctab>${clinicRows()}</tbody></table></div>`}
function clinicRows(){const t=CQ.toLowerCase();const rows=shownOrgs().filter(o=>!t||o.name.toLowerCase().includes(t)||o.users.some(x=>x.includes(t)));
 return rows.map(o=>`<tr class=row onclick="location.hash=${q('clinics/'+encodeURIComponent(o.org_key))}"><td><div class=t>${e(o.name)}</div><div class=sb>${o.test_clinic?'<span class="pill orange">Test clinic</span> ':''}${o.manager?'':'<span class=pill>No Manager</span>'}</div></td><td>${mOf(o.org_key)?wpill(mOf(o.org_key)):'<span class=muted>—</span>'}</td><td>${planPills(o)}</td><td>${o.practice==='dental'?'Dental':'Medical'}</td><td class=num>${o.users.length}</td><td class=num>${o.mrr?money(o.mrr):'<span class=muted>—</span>'}</td><td class="small muted">${day(o.startDate)}</td></tr>`).join('')||'<tr><td colspan=7 class=empty>No clinics match.</td></tr>'}
function drawer(html){$('drawerIn').innerHTML=html;$('drawer').hidden=false}
function closeDrawer(){$('drawer').hidden=true;const [k]=location.hash.slice(1).split('/');if(location.hash.includes('/'))history.replaceState(null,'','#'+k)}
$('drawer').onclick=ev=>{if(ev.target===$('drawer'))closeDrawer()};document.addEventListener('keydown',ev=>{if(ev.key==='Escape'&&!$('drawer').hidden)closeDrawer()});
async function openClinic(key){const o=D.orgs.find(x=>x.org_key===key);if(!o){toast('No such clinic.',1);return}
 drawer(`<button class="btn ghost sm x" onclick="closeDrawer()">Close</button><h3>${e(o.name)}</h3><div class="small muted">${o.users.length} ${o.users.length==1?'person':'people'}${o.startDate?' · started '+day(o.startDate):''}</div>
 ${liveBox(key)}
 <div class=box><h4>Plan and access</h4><div class=checks id=cprod>${PLAN_KEYS.map(k=>`<label><input type=checkbox value=${k} ${o.products.includes(k)?'checked':''}>${PLANS[k][0]}</label>`).join('')}</div>
  <div class=checks style="margin-top:8px"><label><input type=checkbox id=calth ${o.althea?'checked':''}>Althea</label><label><input type=checkbox id=cman ${o.manager?'checked':''}>Manager</label></div>
  <div class=tools style="margin-top:10px"><select id=cprac><option value=medical ${o.practice!=='dental'?'selected':''}>Medical</option><option value=dental ${o.practice==='dental'?'selected':''}>Dental</option></select><button class="btn sm" onclick="saveAccess(${q(key)})">Save access</button></div></div>
 <div class=box><h4>Test clinic</h4><div class=setrow style="padding:0;border:0"><div><div class=sb>Hidden from counts when test accounts are hidden.</div></div><button class="sw ${o.test_clinic?'on':''}" onclick="toggleTest(${q(key)},this)"></button></div></div>
 <div class=box><h4>Contract</h4><div class=tools><label class="small muted">Monthly $</label><input id=cmrr type=number min=0 step=1 value="${o.mrr||''}" style="width:120px"><label class="small muted">Start</label><input id=cstart type=date value="${(o.startDate||'').slice(0,10)}"><button class="btn sm" onclick="saveContract(${q(key)})">Save</button></div></div>
 <div class=box><h4>People</h4><div id=cmem class="small muted">Loading…</div>
  <div id=crows style="display:flex;flex-direction:column;gap:6px;margin-top:10px"></div><div class=tools style="margin-top:8px"><button class="btn ghost sm" onclick="addRow()">+ Person</button><button class="btn sm" onclick="addPeople(${q(key)})">Add and email them</button></div><div id=cres class=small></div></div>
 <div class=box><h4>Name</h4><div class=tools><input id=cname value="${e(o.name)}" style="flex:1"><button class="btn ghost sm" onclick="rename(${q(key)})">Rename</button></div></div>
 <div class=box style="border-color:var(--red-bg)"><h4>Leaving Althais</h4><div class="small muted" style="margin-bottom:8px">The BAA promises a leaving clinic its data on request. Download it first, then delete.</div>
  <div class=tools><a class="btn ghost sm" href="/api/admin/clinics/${encodeURIComponent(key)}/export">Download its data</a><button class="btn danger sm" onclick="delClinic(${q(key)})">Delete clinic…</button></div></div>`);
 addRow();orbs();rollBox(key);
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
 ${row('Opens on','The page this console starts on.',sel('start_page',[['overview','Overview'],['orgs','Clinics'],['accounts','Accounts'],['plans','Plans & tools']]))}</div>`}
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
  Clinic separation (row-level security): ${ag.rls&&ag.rls.rls?st(true,'on'):st(false,'off')} <span class=muted>${e(ag.rls&&ag.rls.why||'')}</span><br>Rules version <span class=mono>${e(ag.rulesVersion||'')}</span>${ai.provider==='vertex'?'<div class=muted style="margin-top:6px">Check both models are GA (not preview) before real patient data.</div>':''}</div>`}</div>
 <div class=panel><div class=panel-h><h2>Alerts</h2>${al.__err?'':st(al.emailOn,al.emailOn?'Emailing '+al.recipients:'Not emailing')}</div>${fail(al)||((al.recent||[]).length?(al.recent||[]).slice(0,6).map(a=>`<div class=item><div class=tx><div class=t>${e((a.clinic?a.clinic+': ':'')+(a.alert||'Alert'))}</div><div class=sb>${e([a.error,a.detail].filter(Boolean).join(' · '))}</div></div><span class="small muted">${when(a.at||a.created_at)}</span></div>`).join(''):'<div class=empty>No recent alerts.</div>')}</div>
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

const VIEWS={overview:vOverview,requests:vRequests,clinics:vClinics,orgs:vClinics,accounts:vAccounts,plans:vPlans,settings:vSettings,system:vSystem,audit:vAudit};
const curKey=()=>{const k=location.hash.slice(1).split(/[/?]/)[0];return k==='orgs'?'clinics':k};
let N=0;
async function route(){const raw=location.hash.slice(1);const [k,arg]=[raw.split(/[/?]/)[0],raw.split('?')[0].split('/')[1]];const key=VIEWS[k]?k:(D.set.start_page==='orgs'?'clinics':D.set.start_page)||'overview';
 const n=++N;nav(key==='orgs'?'clinics':key);document.title=(NAV.flatMap(g=>g[1]).find(x=>x[0]===key)||[0,'Admin'])[1]+' · Althais admin';$('drawer').hidden=true;
 try{const html=await VIEWS[key](arg);if(n!==N)return;$('view').innerHTML=html}catch(x){if(n===N)$('view').innerHTML=head('Admin','','')+`<div class=panel><div class="empty err">${e(x.message)}</div></div>`}}
window.addEventListener('hashchange',()=>{route();document.querySelector('.main').scrollTop=0});
// Overview and Requests refresh by themselves; a page with something being typed or a drawer open is left alone
setInterval(async()=>{const k=curKey()||'overview';if(document.hidden||!$('drawer').hidden||!['overview','requests'].includes(k)||(document.activeElement&&/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)))return;await mload();if((curKey()||'overview')===k&&$('drawer').hidden){const m=document.querySelector('.main'),y=m.scrollTop;await route();m.scrollTop=y}},15000);
const SYS={email:'',alerts:null};
async function sysCheck(){const [em,al]=await Promise.all([j('/api/admin/email').catch(()=>null),j('/api/admin/alerts').catch(()=>null)]);if(em)SYS.email=em.problem||'';if(al)SYS.alerts=!!al.emailOn;if((curKey()||'overview')==='overview'&&$('drawer').hidden)route()}
(async()=>{try{await load();sysCheck();mload().then(()=>{const [k,a]=location.hash.slice(1).split('/');if($('drawer').hidden)route();else if(k==='clinics'&&a&&!$('rollbox'))openClinic(decodeURIComponent(a))})}catch(x){$('view').innerHTML=`<div class="empty err">${e(x.message)}</div>`;return}route();
 try{const s=await j('/admin/api/session/status');if(s&&s.expires_at)$('sess').textContent='Signed in until '+new Date(s.expires_at).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})}catch(x){}})();
</script></body></html>"""
