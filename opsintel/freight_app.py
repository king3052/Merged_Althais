"""A SYNTHETIC freight operation for demonstrating observation (docs/AUTONOMOUS_PLATFORM_PLAN.md, section 13).

Three separate made-up applications, the kind a freight coordinator switches between all day:
    /synthetic/freight/mail     Relay Mail: an inbox of shipment requests from customers
    /synthetic/freight/tms      FreightDesk TMS: create and list shipments
    /synthetic/freight/rates    Contract Rates: the customer rate sheet used to check pricing

Every customer, lane, rate and request is invented (fixed seed) and every screen says SYNTHETIC. Shipments created here
live in this process's memory only (at most 1,000) and need a signed-in Althais user. The JSON API under
/synthetic/freight/api/ is what later phases' generated integrations will be tested against.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import random
import threading
from typing import Dict, List

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse

router = APIRouter()
SEED = 7
CUSTOMERS = ["Northwind Grocers", "Harbor Point Paper", "Cascade Outdoor Supply", "Bluestem Furniture", "Meridian Auto Parts",
             "Tidewater Beverages"]
CITIES = [("Columbus, OH", 0), ("Atlanta, GA", 570), ("Memphis, TN", 590), ("Dallas, TX", 1030), ("Chicago, IL", 355),
          ("Denver, CO", 1250), ("Charlotte, NC", 430), ("Kansas City, MO", 655)]
SERVICES = ["LTL Standard", "LTL Guaranteed", "Full truckload", "Expedited"]
MAX_SHIPMENTS = 1000


def _miles(a: str, b: str) -> int:
    pa, pb = dict(CITIES)[a], dict(CITIES)[b]
    return max(120, abs(pa - pb) + 140)


def _build():
    r = random.Random(SEED)
    rates = []
    for c in CUSTOMERS:
        base = round(r.uniform(2.05, 2.95), 2)
        for o, d in r.sample([(a, b) for a, _ in CITIES for b, _ in CITIES if a != b], 5):
            rates.append({"customer": c, "origin": o, "destination": d, "miles": _miles(o, d), "per_mile": round(base + r.uniform(-.15, .2), 2),
                          "fuel_pct": r.choice([18, 21, 24]), "minimum": r.choice([350, 425, 500])})
    start = dt.date(2026, 12, 7)
    reqs = []
    for i in range(24):
        rt = r.choice(rates)
        pallets = r.randint(4, 26)
        reqs.append({"id": f"REQ-{1100 + i}", "customer": rt["customer"], "contact": f"Shipping desk, {rt['customer']}",
                     "origin": rt["origin"], "destination": rt["destination"], "pallets": pallets, "weight_lb": pallets * r.randint(650, 1300),
                     "pickup": (start + dt.timedelta(days=r.randint(1, 9))).isoformat(), "service": r.choice(SERVICES),
                     "po": f"PO {r.randint(40000, 99999)}", "received": f"{8 + i // 3:02d}:{(i * 17) % 60:02d}"})
    return rates, reqs


RATES, REQUESTS = _build()
_lock = threading.Lock()
_shipments: List[Dict] = []


def quote(customer: str, origin: str, destination: str) -> dict:
    for rt in RATES:
        if (rt["customer"], rt["origin"], rt["destination"]) == (customer, origin, destination):
            line = rt["miles"] * rt["per_mile"]
            return {"rate": round(max(rt["minimum"], line * (1 + rt["fuel_pct"] / 100)), 2), "contract": rt}
    return {"rate": None, "contract": None}


# ── JSON API (synthetic) ───────────────────────────────────────────────────────────────────────────────────────────
def _signed_in(request: Request) -> bool:
    from auth import SessionLocal, current_user
    with SessionLocal() as db:
        return current_user(request, db) is not None


@router.get("/synthetic/freight/api/requests")
def api_requests():
    return {"synthetic": True, "requests": REQUESTS}


@router.get("/synthetic/freight/api/rates")
def api_rates():
    return {"synthetic": True, "rates": RATES}


@router.get("/synthetic/freight/api/shipments")
def api_shipments():
    with _lock:
        return {"synthetic": True, "shipments": list(_shipments)}


@router.post("/synthetic/freight/api/shipments")
async def api_create(request: Request):
    if not _signed_in(request):
        return JSONResponse({"error": "Sign in to Althais first (this synthetic app is for signed-in users)."}, status_code=401)
    try:
        b = await request.json()
    except ValueError:
        return JSONResponse({"error": "Send JSON."}, status_code=400)
    need = ("customer", "origin", "destination", "pallets", "weight_lb", "pickup", "service", "rate")
    missing = [k for k in need if not str(b.get(k, "")).strip()]
    if missing:
        return JSONResponse({"error": "Missing: " + ", ".join(missing)}, status_code=400)
    if b["customer"] not in CUSTOMERS:
        return JSONResponse({"error": "Unknown customer."}, status_code=400)
    try:
        s = {"customer": b["customer"], "origin": str(b["origin"])[:40], "destination": str(b["destination"])[:40], "pallets": int(b["pallets"]),
             "weight_lb": int(b["weight_lb"]), "pickup": str(b["pickup"])[:10], "service": str(b["service"])[:30], "rate": round(float(b["rate"]), 2),
             "request_id": str(b.get("request_id") or "")[:16], "created_by": str(b.get("created_by") or "person")[:16]}
    except (TypeError, ValueError):
        return JSONResponse({"error": "Pallets, weight and rate must be numbers."}, status_code=400)
    q = quote(s["customer"], s["origin"], s["destination"])
    with _lock:
        if len(_shipments) >= MAX_SHIPMENTS:
            return JSONResponse({"error": "This synthetic demo holds 1,000 shipments; restart the server to clear it."}, status_code=409)
        s["id"] = f"SHP-{5000 + len(_shipments)}"
        s["contract_rate"] = q["rate"]
        s["created_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        _shipments.append(s)
    return {"synthetic": True, "shipment": s}


# ── screens ────────────────────────────────────────────────────────────────────────────────────────────────────────
E = html.escape
CSS = """*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;color:#1d232b;background:#f4f5f7}
.syn{background:#7a2e0e;color:#fff;font-size:12px;letter-spacing:.04em;padding:5px 16px;text-align:center}
header{display:flex;align-items:center;gap:18px;padding:10px 18px;color:#fff}header b{font-size:16px}header nav{margin-left:auto;display:flex;gap:14px}
header a{color:#fff;opacity:.85;text-decoration:none;font-size:13px}header a:hover{opacity:1}
main{padding:18px;max-width:1200px;margin:0 auto}.card{background:#fff;border:1px solid #dde1e6;border-radius:8px}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:7px 10px;border-bottom:1px solid #eceef1;font-size:13px}th{background:#f8f9fa;font-weight:600}
button,.btn{font:inherit;border:1px solid #c5cbd3;background:#fff;border-radius:6px;padding:6px 12px;cursor:pointer}
button.primary{background:#1f5fbf;border-color:#1f5fbf;color:#fff}label{display:block;font-size:12px;color:#5b6573;margin:10px 0 3px}
input,select{font:inherit;width:100%;padding:6px 8px;border:1px solid #c5cbd3;border-radius:6px}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:0 16px}.muted{color:#6b7480}.ok{color:#176b3a}.err{color:#b3261e}"""


def _page(title: str, color: str, app: str, body: str, script: str = "") -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang=en><head><meta charset=utf-8><title>{E(title)} · {E(app)} (synthetic)</title>
<meta name=viewport content="width=device-width,initial-scale=1"><style>{CSS}</style></head><body>
<div class=syn>SYNTHETIC DEMO APPLICATION. Every customer, rate and request here is made up, for showing how Althais observes work.</div>
<header style="background:{color}"><b>{E(app)}</b><span style="opacity:.8">{E(title)}</span><nav>
<a href="/synthetic/freight/mail" target=relay-mail>Relay Mail</a><a href="/synthetic/freight/tms" target=freightdesk>FreightDesk TMS</a>
<a href="/synthetic/freight/rates" target=contract-rates>Contract Rates</a></nav></header><main>{body}</main>
<script>const REQ={json.dumps(REQUESTS)};const RATES={json.dumps(RATES)};const CUST={json.dumps(CUSTOMERS)};const CITIES={json.dumps([c for c, _ in CITIES])};
const SERV={json.dumps(SERVICES)};const $=id=>document.getElementById(id);const esc=t=>String(t).replace(/[&<>"]/g,c=>'&#'+c.charCodeAt(0)+';');
{script}</script></body></html>""")


@router.get("/synthetic/freight", response_class=HTMLResponse)
@router.get("/synthetic/freight/", response_class=HTMLResponse)
def home():
    return _page("Start", "#38424f", "Synthetic freight operation", """<div class=card style="padding:18px;max-width:640px">
<h2 style="margin-top:0">A made-up freight desk</h2><p>Three separate applications a coordinator uses to book a shipment:</p>
<ol><li><a href="/synthetic/freight/mail" target=relay-mail>Relay Mail</a>: read the customer's shipment request.</li>
<li><a href="/synthetic/freight/rates" target=contract-rates>Contract Rates</a>: look up the customer's contracted rate for the lane.</li>
<li><a href="/synthetic/freight/tms" target=freightdesk>FreightDesk TMS</a>: create the shipment.</li></ol>
<p class=muted>Approve these addresses on Althais's Observation page to watch the work happen.</p></div>""")


@router.get("/synthetic/freight/mail", response_class=HTMLResponse)
def mail():
    return _page("Inbox", "#0f5e9c", "Relay Mail", """<div style="display:grid;grid-template-columns:340px 1fr;gap:14px">
<div class=card><table><thead><tr><th>From</th><th>Received</th></tr></thead><tbody id=inbox></tbody></table></div>
<div class=card style="padding:16px" id=msg><p class=muted>Select a message.</p></div></div>""", """
const done=new Set(JSON.parse(sessionStorage.getItem('done')||'[]'));
function list(){$('inbox').innerHTML=REQ.map(r=>`<tr><td><button style="border:0;background:none;padding:0;text-align:left;${done.has(r.id)?'color:#8a929c':'font-weight:600'}" aria-label="Open message" onclick="openMsg('${r.id}')">${esc(r.customer)}<br><span class=muted>Shipment request ${esc(r.id)}</span></button></td><td class=muted>${r.received}</td></tr>`).join('')}
function openMsg(id){const r=REQ.find(x=>x.id===id);$('msg').innerHTML=`<h3 style="margin-top:0">Shipment request ${esc(r.id)}</h3><p class=muted>From: ${esc(r.contact)}</p>
<p>Hi team,</p><p>Please book the following:</p><table style="width:auto"><tr><th>Pickup</th><td>${esc(r.origin)}, ${r.pickup}</td></tr><tr><th>Deliver to</th><td>${esc(r.destination)}</td></tr>
<tr><th>Pallets</th><td>${r.pallets}</td></tr><tr><th>Weight</th><td>${r.weight_lb.toLocaleString()} lb</td></tr><tr><th>Service</th><td>${esc(r.service)}</td></tr><tr><th>Reference</th><td>${esc(r.po)}</td></tr></table>
<p>Thanks!</p><p><button onclick="markDone('${r.id}')">Mark as handled</button> <button onclick="reply('${r.id}')">Reply with confirmation</button></p><p id=sent class=ok></p>`}
function markDone(id){done.add(id);sessionStorage.setItem('done',JSON.stringify([...done]));list()}
function reply(id){$('sent').textContent='Confirmation sent (synthetic, nothing was emailed).';markDone(id)}
list();""")


@router.get("/synthetic/freight/rates", response_class=HTMLResponse)
def rates():
    return _page("Rate sheet", "#2d6a4f", "Contract Rates", """<div class=card style="padding:12px;margin-bottom:12px;display:flex;gap:12px;align-items:end">
<div style="flex:1"><label for=fc>Customer</label><select id=fc><option value="">All customers</option></select></div>
<div style="flex:1"><label for=fo>Origin</label><select id=fo><option value="">Any origin</option></select></div>
<button onclick="draw()">Filter rates</button></div><div class=card><table><thead><tr><th>Customer</th><th>Origin</th><th>Destination</th><th>Miles</th>
<th>Rate / mile</th><th>Fuel</th><th>Minimum</th><th>Contract total</th></tr></thead><tbody id=rows></tbody></table></div>""", """
$('fc').innerHTML+=CUST.map(c=>`<option>${esc(c)}</option>`).join('');$('fo').innerHTML+=CITIES.map(c=>`<option>${esc(c)}</option>`).join('');
function total(r){return Math.max(r.minimum,r.miles*r.per_mile*(1+r.fuel_pct/100)).toFixed(2)}
function draw(){const c=$('fc').value,o=$('fo').value;$('rows').innerHTML=RATES.filter(r=>(!c||r.customer===c)&&(!o||r.origin===o)).map(r=>`<tr><td>${esc(r.customer)}</td><td>${esc(r.origin)}</td><td>${esc(r.destination)}</td><td>${r.miles}</td><td>$${r.per_mile.toFixed(2)}</td><td>${r.fuel_pct}%</td><td>$${r.minimum}</td><td><b>$${total(r)}</b></td></tr>`).join('')}
draw();""")


@router.get("/synthetic/freight/tms", response_class=HTMLResponse)
def tms():
    return _page("Shipments", "#5a3e8c", "FreightDesk TMS", """<div style="display:grid;grid-template-columns:420px 1fr;gap:14px">
<form class=card style="padding:16px" id=f aria-label="New shipment"><h3 style="margin:0 0 4px">New shipment</h3><div class=grid>
<div><label for=customer>Customer</label><select id=customer name=customer required></select></div>
<div><label for=request_id>Customer reference</label><input id=request_id name=request_id placeholder="REQ-…"></div>
<div><label for=origin>Origin</label><select id=origin name=origin required></select></div>
<div><label for=destination>Destination</label><select id=destination name=destination required></select></div>
<div><label for=pallets>Pallets</label><input id=pallets name=pallets type=number min=1 required></div>
<div><label for=weight_lb>Weight (lb)</label><input id=weight_lb name=weight_lb type=number min=1 required></div>
<div><label for=pickup>Pickup date</label><input id=pickup name=pickup type=date required></div>
<div><label for=service>Service level</label><select id=service name=service required></select></div>
<div><label for=rate>Quoted rate ($)</label><input id=rate name=rate type=number step=0.01 min=0 required></div></div>
<p><button class=primary type=submit>Save shipment</button></p><p id=out></p></form>
<div class=card><table><thead><tr><th>Shipment</th><th>Customer</th><th>Lane</th><th>Pickup</th><th>Rate</th><th>Contract</th></tr></thead><tbody id=list></tbody></table></div></div>""", """
const opt=(a)=>a.map(x=>`<option>${esc(x)}</option>`).join('');$('customer').innerHTML=opt(CUST);$('origin').innerHTML=opt(CITIES);$('destination').innerHTML=opt(CITIES);$('service').innerHTML=opt(SERV);
async function load(){const r=await (await fetch('/synthetic/freight/api/shipments')).json();$('list').innerHTML=r.shipments.slice().reverse().map(s=>`<tr><td>${s.id}</td><td>${esc(s.customer)}</td><td>${esc(s.origin)} → ${esc(s.destination)}</td><td>${s.pickup}</td><td>$${s.rate.toFixed(2)}</td><td>${s.contract_rate==null?'no contract':'$'+s.contract_rate.toFixed(2)}</td></tr>`).join('')||'<tr><td colspan=6 class=muted>No shipments yet.</td></tr>'}
$('f').onsubmit=async ev=>{ev.preventDefault();const b=Object.fromEntries(new FormData($('f')));const r=await fetch('/synthetic/freight/api/shipments',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(b)});
 const j=await r.json();$('out').className=r.ok?'ok':'err';$('out').textContent=r.ok?`Saved ${j.shipment.id}.`:j.error;if(r.ok){$('f').reset();load()}};
load();""")
