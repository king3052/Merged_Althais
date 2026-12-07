"""
precheck.py: check a batch of claims before it's sent, and fix what would be denied while it's still free to fix.

The biller drops in the claim file (837P) or a claims export (CSV) they're about to send. Every claim goes through:
  - the money checks the browser extension runs on one claim (money_checks.check): codes that can't be paid, QW on
    waived tests, modifier 25 on a visit with a procedure, drug and administration pairs, add-ons this payer pays the
    clinic, this payer's own repeated denials, the Althais network's patterns and payer changes
  - NCCI procedure-to-procedure edits (ncci_checker)
  - what payers reject before anyone reads the claim: no member ID, no diagnosis, no payer, a visit date in the future,
    the same service twice
  - the filing limit (the clinic's own, from Clinic setup, or the usual one for the kind of payer)
  - a charge set below what this payer pays the clinic (payers pay the lesser of the two)

The result ranks the claims to fix first: what would be rejected or denied, then the most money. Nothing is stored:
the files are read once. Patient names aren't shown, only the clinic's own claim numbers.
"""

import datetime as dt
import html
import io
import os
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

import lost_money as lm

router = APIRouter()

SEV = {"error": 0, "warn": 1, "info": 2}
WORDS = {"error": "Will be rejected or denied", "warn": "Likely denied or underpaid", "info": "Worth a look"}


def _flag(sev: str, key: str, msg: str, dollars: float = 0.0, fix: str = "") -> dict:
    return {"severity": sev, "code": key, "message": msg, "dollars": round(dollars or 0, 2), "fix": fix}


def _dedupe(flags: List[dict]) -> List[dict]:
    """One flag per kind of problem per code: the same payer pattern under several reasons reads as noise."""
    out, seen = [], set()
    for f in flags:
        key = (f["code"], f["message"].split(" ", 1)[0] if f["code"] in ("money_payer_pattern", "money_network") else f["message"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def _payload(c: "lm.Claim") -> dict:
    """The claim in the form money_checks.check reads (the extension's clean claim)."""
    codes, line_mods = [], []
    for ln in c.lines:
        if ln.code and ln.code not in codes:
            codes.append(ln.code)
        line_mods += [{"code": ln.code, "mod": m} for m in ln.mods if m]
    return {"cpt": codes, "line_mods": line_mods, "payer": c.payer, "dos": c.dos, "amount": c.charge}


def learned_rules(db, org: Optional[str]) -> List[dict]:
    """Checks the clinic's pre-send agent installed after it saw a denial keep coming back (opsintel's claim_precheck
    agent, action install_presend_rule): [{"code", "carc", "at"}]. None while that agent is paused or suspended."""
    if not org or db is None:
        return []
    try:
        from sqlalchemy import select
        from opsintel import models as om
        ag = db.scalar(select(om.OpsAgent).where(om.OpsAgent.org_key == org, om.OpsAgent.template_key == "claim_precheck"))
        if ag is None or ag.status in ("paused", "suspended"):
            return []
        arts = (om.unseal(ag.spec, {}) or {}).get("artifacts") or []
    except Exception:
        return []
    out, seen = [], set()
    for a in arts:
        k = (str(a.get("code") or ""), str(a.get("carc") or ""))
        if a.get("kind") == "presend_rule" and all(k) and k not in seen:
            seen.add(k)
            out.append({"code": k[0], "carc": k[1], "at": a.get("at", "")})
    return out


def _apply_learned(rules: List[dict], c: "lm.Claim", flags: List[dict]) -> None:
    """A learned check on one claim: a pattern this clinic's payers actually denied outranks the general warning."""
    codes = {ln.code: ln for ln in c.lines}
    for r in rules:
        ln = codes.get(r["code"])
        if ln is None:
            continue
        kind = lm.CARC_KIND.get(r["carc"], "")
        why = f"This clinic's payers denied {r['code']} for reason {r['carc']} ({lm.CARC.get(r['carc'], 'unlisted')}) again and again; Althais's pre-send agent added this check."
        if kind == "bundle":
            proc = any(lm._proc_needs_25(x.code) for x in c.lines if x.code != ln.code)
            if not (ln.code in lm.EM_ALL and proc and "25" not in ln.mods):
                continue
            hit = next((f for f in flags if f["code"] == "money_mod25" and f["message"].startswith(ln.code)), None)
            if hit is not None:
                hit["severity"], hit["message"] = "error", hit["message"] + " " + why
                hit["fix"] = hit.get("fix") or "Add modifier 25"
            else:
                flags.append(_flag("error", "learned_rule", f"{ln.code} is billed with a same-day procedure and no modifier 25. {why} "
                                   "Add 25 if the note shows a separate, significant visit.", fix="Add modifier 25"))
        elif kind in lm.PLAYBOOK:
            flags.append(_flag("warn", "learned_rule", f"{why} Before sending: {lm.PLAYBOOK[kind][0].rstrip('.')}."))


def check_claims(db, org: Optional[str], claims: List["lm.Claim"], terms: Optional["lm.ClinicTerms"] = None,
                 today: Optional[dt.date] = None) -> List[dict]:
    """One result per claim: {claim_id, payer, dos, codes, charge, flags, expected, at_stake, worst}."""
    import money_checks
    from ncci_checker import check_claim_ncci
    today = today or dt.date.today()
    terms = terms or lm.ClinicTerms()
    seen: Dict[Tuple[str, str, str, Tuple[str, ...]], str] = {}
    out = []
    learned = learned_rules(db, org)
    for c in claims:
        flags: List[dict] = []
        p = _payload(c)
        mods = defaultdict(list)
        for x in p["line_mods"]:
            mods[x["code"]].append(x["mod"])
        # what money_checks knows: payer memory, rules that hold everywhere, the network
        mc = {"flags": [], "expected": None, "at_stake": 0.0}
        if org and db is not None:
            try:
                mc = money_checks.check(db, org, p)
            except Exception:
                mc = {"flags": [], "expected": None, "at_stake": 0.0}
        flags += mc["flags"]
        # NCCI pairs no modifier covers yet
        try:
            for x in check_claim_ncci(p["cpt"], line_mods=dict(mods), dos=c.dos or None):
                if not x.get("bypassed"):
                    flags.append(_flag("warn" if x["modifier_allowed"] else "error", "ncci", x["message"]))
        except Exception:
            pass
        # what payers reject before anyone reads the claim
        if not c.member_id:
            flags.append(_flag("error", "no_member", "No member ID. The payer can't find the patient and rejects the claim."))
        if not c.dx:
            flags.append(_flag("error", "no_dx", "No diagnosis code on the claim. It's rejected before review."))
        if not c.payer:
            flags.append(_flag("error", "no_payer", "No payer name on the claim."))
        try:
            dos = dt.date.fromisoformat(c.dos) if c.dos else None
        except ValueError:
            dos = None
        if dos and dos > today:
            flags.append(_flag("error", "future", f"The visit date ({c.dos}) is in the future."))
        # the filing limit
        if dos:
            own = terms._days(terms.filing_days, c.payer, c.payer_type) if terms.filing_days else None
            limit = own or lm.FILING_DAYS.get(c.payer_type, 180)
            left = (dos + dt.timedelta(days=limit) - today).days
            set_by = "your clinic's setting" if own else f"the usual {limit} days for a {c.payer_type.replace('_', ' ')} payer: set the real one in Clinic setup"
            if left < 0:
                flags.append(_flag("error", "late", f"Past the filing limit by {-left} days ({set_by}). The payer will deny it as late "
                                   "unless you have proof it was filed on time."))
            elif left <= 14:
                flags.append(_flag("warn", "late_soon", f"Only {left} days left to file ({set_by}). Send this one today."))
        # the same service twice
        for ln in c.lines:
            key = (c.member_id or c.patient, c.dos, ln.code, tuple(sorted(ln.mods)))
            if key[0] and ln.code:
                if key in seen:
                    flags.append(_flag("error", "duplicate", f"{ln.code} on {c.dos} is also on claim {seen[key]} for the same patient. "
                                       "Payers deny the second one as a duplicate (reason 18)."))
                else:
                    seen[key] = c.claim_id
        # checks the clinic's own pre-send agent learned from its denials
        if learned:
            _apply_learned(learned, c, flags)
        # charges set below what this payer pays the clinic
        if org and db is not None:
            try:
                doc = money_checks._load(db, org)
                pk = money_checks._match_payer(doc.get("payers") or {}, c.payer)
                rates = ((doc.get("payers") or {}).get(pk) or {}).get("rates") or {}
                for ln in c.lines:
                    r = (rates.get(ln.code) or {}).get("rate")
                    per = ln.charge / (ln.units or 1) if ln.charge else 0
                    if r and per and per + 0.005 < r:
                        flags.append(_flag("warn", "low_charge", f"{ln.code} is charged ${per:,.2f}, but {c.payer.title()} pays you about ${r:,.2f}. "
                                           "Payers pay the lesser of the two: raise the price in your fee schedule.", (r - per) * (ln.units or 1),
                                           "Raise the charge"))
            except Exception:
                pass
        flags.sort(key=lambda f: (SEV.get(f["severity"], 3), -f["dollars"]))
        worst = flags[0]["severity"] if flags else "clean"
        flags = _dedupe(flags)
        per_code: Dict[str, float] = {}      # two flags on the same code are one payment at stake, not two
        for f in flags:
            if f["severity"] in ("error", "warn") and f["dollars"]:
                k = next((w.rstrip(".,:)") for w in f["message"].split() if w.rstrip(".,:)") in p["cpt"]), f["message"])
                per_code[k] = max(per_code.get(k, 0.0), f["dollars"])
        at_stake = sum(per_code.values())
        if worst == "error" and mc.get("expected"):     # a rejected or denied claim puts the whole payment at stake
            at_stake = max(at_stake, mc["expected"])
        at_stake = min(at_stake, mc.get("expected") or c.charge)    # one problem can't cost more than the claim brings in
        out.append({"claim_id": c.claim_id, "payer": c.payer, "dos": c.dos, "codes": [f"{ln.code}{'-' + '-'.join(ln.mods) if ln.mods else ''}" for ln in c.lines],
                    "charge": round(c.charge, 2), "flags": flags, "expected": mc.get("expected"), "at_stake": round(at_stake, 2), "worst": worst})
    out.sort(key=lambda r: (SEV.get(r["worst"], 3), -r["at_stake"]))
    return out


def summary(results: List[dict]) -> dict:
    n = Counter(r["worst"] for r in results)
    kinds = Counter(f["code"] for r in results for f in r["flags"] if f["severity"] in ("error", "warn"))
    return {"claims": len(results), "clean": n.get("clean", 0) + n.get("info", 0), "errors": n.get("error", 0), "warnings": n.get("warn", 0),
            "at_stake": round(sum(r["at_stake"] for r in results if r["worst"] in ("error", "warn")), 2),
            "priced": any(r["expected"] for r in results),
            "top": [{"code": k, "count": v} for k, v in kinds.most_common(5)]}


def to_csv(results: List[dict]) -> str:
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["claim", "payer", "visit date", "codes", "severity", "problem", "fix", "dollars"])
    for r in results:
        for f in r["flags"]:
            w.writerow([r["claim_id"], r["payer"], r["dos"], " ".join(r["codes"]), f["severity"], f["message"], f["fix"], f["dollars"]])
    buf.write("\n# " + lm._cpt_short() + "\n")
    return buf.getvalue()


def sample_batch(today: Optional[dt.date] = None) -> List[Tuple[str, bytes]]:
    """Tomorrow's claims at the made-up clinic (demo_tour.py), with the usual mistakes: QW missing on a Medicare strep test,
    no 25 on a visit with a procedure, an injection without the drug, a duplicate, a charge below the rate, a late claim."""
    today = today or dt.date.today()
    d = lambda n: (today - dt.timedelta(days=n)).isoformat()   # noqa: E731
    claims = [
        {"id": "PC1001", "payer": "MEDICARE PART B", "ind": "MB", "dos": d(1), "lines": [("99213", [], 145.0, 1), ("87880", [], 45.0, 1)]},
        {"id": "PC1002", "payer": "AETNA", "ind": "CI", "dos": d(1), "lines": [("99214", [], 210.0, 1), ("12002", [], 140.0, 1)]},
        {"id": "PC1003", "payer": "BLUE CROSS BLUE SHIELD OF TEXAS", "ind": "BL", "dos": d(2), "lines": [("99213", ["25"], 145.0, 1), ("96372", [], 45.0, 1)]},
        {"id": "PC1004", "payer": "UNITEDHEALTHCARE", "ind": "CI", "dos": d(2), "lines": [("99203", [], 185.0, 1)]},
        {"id": "PC1005", "payer": "UNITEDHEALTHCARE", "ind": "CI", "dos": d(2), "lines": [("99203", [], 185.0, 1)]},
        {"id": "PC1006", "payer": "MEDICARE PART B", "ind": "MB", "dos": d(1), "lines": [("99214", [], 210.0, 1), ("94640", [], 60.0, 1)]},
        {"id": "PC1007", "payer": "AETNA", "ind": "CI", "dos": d(3), "lines": [("99213", [], 145.0, 1), ("85025", [], 35.0, 1)]},
        {"id": "PC1008", "payer": "BLUE CROSS BLUE SHIELD OF TEXAS", "ind": "BL", "dos": d(176), "lines": [("99214", [], 210.0, 1)]},
        {"id": "PC1009", "payer": "AETNA", "ind": "CI", "dos": d(1), "lines": [("99213", [], 145.0, 1)]},
        {"id": "PC1010", "payer": "MEDICARE PART B", "ind": "MB", "dos": d(2), "lines": [("99213", [], 145.0, 1), ("87880", ["QW"], 45.0, 1)]},
    ]
    text = lm.build_837(claims)
    text = text.replace("NM1*IL*1*DOE*PAT****MI*MPC1005~", "NM1*IL*1*DOE*PAT****MI*MPC1004~")   # PC1005 repeats PC1004's visit
    return [("claims-to-send.837", text.encode())]


# ── the page (inside the app, like Lost Money) ──

PAGE = """<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Check before sending</title><style>/*STYLE*/
.drop{border:1px dashed var(--line);border-radius:3px;padding:26px 16px;color:var(--ink2);text-align:center;background:var(--card);cursor:pointer}
.drop.on{border-color:var(--accent);background:var(--accent-soft)}#err{color:var(--bad)}
.sev{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:1px}
.sev.error{background:var(--bad)}.sev.warn{background:var(--warn)}.sev.info{background:var(--muted)}.sev.clean{background:var(--good)}
.fl{margin:2px 0}.fl .fix{color:var(--good);font-weight:500}.cards .v.bad{color:var(--bad)}
button.ghost{background:var(--card);color:var(--ink);border-color:var(--line)}
</style></head><body><main>
<h1>Check before sending</h1>
<p class=sub>Drop in the claims you're about to send. Althais checks every one against payer edits, your payers' own denial history and the Althais network, and lists what to fix first. Nothing is kept.</p>
<div class=drop id=drop>Drop the claim file (837) or a claims export (CSV) here, or click to choose<input id=pick type=file multiple hidden></div>
<p style="margin-top:10px"><button id=go>Check these claims</button> <button id=sample class=ghost type=button>Try a sample batch</button> <span id=err></span></p>
<div id=out></div>
<p class=more>/*CPT*/</p>
<script>
const $=i=>document.getElementById(i),e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const m=v=>'$'+Number(v||0).toLocaleString(undefined,{maximumFractionDigits:0});let F=[],last=null;
const d=$('drop'),p=$('pick');d.onclick=()=>p.click();p.onchange=()=>{F=[...p.files];d.textContent=F.length+' file(s): '+F.map(f=>f.name).join(', ')};
['dragover','dragenter'].forEach(x=>d.addEventListener(x,v=>{v.preventDefault();d.classList.add('on')}));
['dragleave','drop'].forEach(x=>d.addEventListener(x,v=>{v.preventDefault();d.classList.remove('on')}));
d.addEventListener('drop',v=>{F=[...v.dataTransfer.files];d.textContent=F.length+' file(s): '+F.map(f=>f.name).join(', ')});
const W={error:'Will be rejected or denied',warn:'Likely denied or underpaid',info:'Worth a look',clean:'Clean'};
function show(r){last=r;const s=r.summary;let h=`<div class=cards>
<div class='card hero'><div class=k>Money at stake</div><div class=v>${m(s.at_stake)}</div><div class=s>${s.priced?'from what your payers pay you':'load payment files in Lost Money to price these'}</div></div>
<div class=card><div class=k>Fix before sending</div><div class='v bad'>${s.errors}</div><div class=s>would be rejected or denied</div></div>
<div class=card><div class=k>Check first</div><div class=v>${s.warnings}</div><div class=s>likely denied or underpaid</div></div>
<div class=card><div class=k>Clean</div><div class=v>${s.clean}</div><div class=s>of ${s.claims} claims</div></div></div>`;
if(r.files&&r.files.some(f=>f.error))h+=`<div class=note>${r.files.filter(f=>f.error).map(f=>e(f.name)+': '+e(f.error)).join('<br>')}</div>`;
h+=`<p class=more><button onclick=dl()>Download the fix list (CSV)</button></p><div class=wrap><table><tr><th>Claim</th><th>Payer</th><th>Visit</th><th>Codes</th><th>What to fix</th><th class=n>At stake</th></tr>`;
for(const c of r.results){const fl=c.flags.length?c.flags.map(f=>`<div class=fl><span class='sev ${f.severity}'></span>${e(f.message)}${f.fix?` <span class=fix>${e(f.fix)}</span>`:''}</div>`).join(''):'<span class=why>No problems found</span>';
h+=`<tr><td style='white-space:nowrap'><span class='sev ${c.worst}'></span><b>${e(c.claim_id)}</b><div class=why>${e(W[c.worst])}</div></td><td>${e(c.payer)}</td><td style='white-space:nowrap'>${e(c.dos)}</td><td>${e(c.codes.join(' '))}</td><td>${fl}</td><td class=n>${c.at_stake?m(c.at_stake):'—'}</td></tr>`}
$('out').innerHTML=h+'</table></div>'}
async function run(url,body){$('err').textContent='';const b=$('go');b.disabled=true;b.textContent='Checking…';
try{const r=await fetch(url,{method:'POST',body,credentials:'same-origin'});const d=await r.json();if(!r.ok)throw new Error(d.error||r.status);show(d)}
catch(x){$('err').textContent=x.message}finally{b.disabled=false;b.textContent='Check these claims'}}
$('go').onclick=()=>{if(!F.length){$('err').textContent='Choose a file first.';return}const fd=new FormData();F.forEach(f=>fd.append('files',f,f.name));run('/api/precheck',fd)};
$('sample').onclick=()=>run('/api/precheck/sample');
async function dl(){const r=await fetch('/api/precheck/csv',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(last.results),credentials:'same-origin'});
const u=URL.createObjectURL(await r.blob());const a=document.createElement('a');a.href=u;a.download='fix-before-sending.csv';a.click()}
</script></main></body></html>"""


def _db():
    from auth import get_db
    yield from get_db()


def _biller(request: Request, db):
    from auth import ROLE_LEVELS, current_user
    u = current_user(request, db)
    return u, bool(u) and ROLE_LEVELS.get(u.role or "viewer", 0) >= ROLE_LEVELS["biller"]


def _org_terms(db, u) -> Tuple[Optional[str], "lm.ClinicTerms"]:
    import billing_activation as ba
    org = ba.org_of(u)
    if org.startswith("user:"):
        return None, lm.ClinicTerms()
    try:
        import clinic_setup
        return org, clinic_setup.terms(db, org)
    except Exception:
        return org, lm.ClinicTerms()


def _run(db, u, pairs) -> JSONResponse:
    ds = lm.Dataset()
    for name, data in pairs:
        ds.add(name, data)
    if not ds.claims:
        errs = "; ".join(f"{f['name']}: {f['error']}" for f in ds.files if f["error"]) or "no claims found"
        return JSONResponse({"error": f"No claims to check ({errs}). Use the 837 claim file or a claims export, not payment (835) files."}, status_code=400)
    org, terms = _org_terms(db, u)
    res = check_claims(db, org, ds.claims[:5000], terms)
    return JSONResponse({"summary": summary(res), "results": res, "files": ds.files})


@router.get("/precheck", response_class=HTMLResponse)
def page(request: Request, db=Depends(_db)):
    u, ok = _biller(request, db)
    if not u:
        return RedirectResponse("/login?next=/precheck", status_code=303)
    if not ok:
        return HTMLResponse("Billers and admins only.", status_code=403)
    if request.headers.get("sec-fetch-dest") == "document":      # opened on its own: show it inside the app (v4 shell)
        return RedirectResponse("/v4/revenue/precheck", status_code=302)
    return HTMLResponse(PAGE.replace("/*STYLE*/", lm.STYLE).replace("/*CPT*/", html.escape(lm._cpt_short())), headers={"Cache-Control": "no-store"})


@router.post("/api/precheck")
async def check_upload(request: Request, files: List[UploadFile] = File(...), db=Depends(_db)):
    u, ok = _biller(request, db)
    if not ok:
        return JSONResponse({"error": "Billers and admins only."}, status_code=401 if not u else 403)
    pairs, total = [], 0
    for f in files[:200]:
        data = await f.read(lm.MAX_FILE + 1)
        total += len(data)
        if total > lm.MAX_TOTAL:
            return JSONResponse({"error": "Too much in one go: split the upload."}, status_code=413)
        pairs.append((os.path.basename(f.filename or "file"), data))
    return _run(db, u, pairs)


@router.post("/api/precheck/sample")
def check_sample(request: Request, db=Depends(_db)):
    u, ok = _biller(request, db)
    if not ok:
        return JSONResponse({"error": "Billers and admins only."}, status_code=401 if not u else 403)
    return _run(db, u, sample_batch())


@router.post("/api/precheck/csv")
async def fix_list_csv(request: Request, db=Depends(_db)):
    u, ok = _biller(request, db)
    if not ok:
        return JSONResponse({"error": "Billers and admins only."}, status_code=401 if not u else 403)
    rows = await request.json()
    return Response(to_csv(rows if isinstance(rows, list) else []), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=fix-before-sending.csv"})
