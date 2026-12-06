"""
demo_tour.py: the 60-second demo, and a sample report anyone can open.

/tour            Four steps, one screen each, in the landing page's style: the money found, the denial to fix first, what
                 the payers taught Althais, and a claim checked before it goes out. Billers and admins only (it shows CPT
                 codes, so it sits behind the AMA notice like the other CPT pages, cpt_notice.GATED).
/tour/report     The full Lost Money Report for the made-up clinic, on screen.
/api/tour/load   Puts the made-up clinic into this account: Recovery cases and the payer memory, so the real screens have
                 something in them. Only for an account with no real Recovery cases, or one it has loaded before.
/sample-report   A one-page summary of the same report for anyone (a link in an email, a printed leave-behind). It names
                 services in plain words and shows no CPT codes: those aren't shared outside the app until the AMA
                 license is signed.

The clinic is made up: 2,400 visits over 90 days at four payers, with the usual mistakes at realistic rates
(lost_money.sample_files). Its 90 days end about five weeks before today, so its deadlines are always ahead of a demo.
Nothing here is a real clinic's data, and every page says so.
"""

import datetime as dt
import functools
import html
import json
import os
import re
from typing import List, Tuple

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import lost_money as lm

router = APIRouter()

CLINIC = "Sample Urgent Care"
SEED, VISITS, BACK = 11, 2400, 125      # 90 days of visits that start 125 days ago: the payments are in, the deadlines are ahead
MARK = "demo_tour"                      # OrgSettings category: this account holds the made-up clinic
MADE_UP = "Made-up clinic and patients, built to show how Althais works. Not a customer's data."

# plain words for the made-up clinic's services, so the shared summary carries no CPT codes or descriptors
PLAIN = {"99203": "New-patient visit", "99204": "New-patient visit", "99213": "Office visit", "99214": "Office visit",
         "87880": "Rapid strep test", "96372": "Injection", "J1885": "Injected medicine", "12002": "Wound repair",
         "99051": "After-hours visit", "94640": "Breathing treatment", "J7613": "Inhaled medicine", "36415": "Blood draw",
         "85025": "Blood count"}
_CODE = re.compile(r"\b(\d{5}|\d{4}[FTU]|[A-V]\d{4})\b")
GENERIC = {"denial": "Correct the claim and resend it, or appeal", "underpaid": "Ask the payer to reprocess at the contracted rate",
           "missed": "Add the charge on a corrected claim", "no_response": "Check the claim's status; resend if the payer never got it"}
KIND = {"denial": "Denied", "underpaid": "Paid under the usual rate", "no_response": "No answer from the payer",
        "missed": "Billable but not billed", "takeback": "Taken back", "lost": "Past the deadline"}


def today() -> dt.date:
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(os.environ.get("CLINIC_TZ", "America/Chicago"))).date()
    except Exception:
        return dt.date.today()


@functools.lru_cache(maxsize=2)
def files_for(day: dt.date) -> Tuple[Tuple[str, bytes], ...]:
    return tuple(lm.sample_files(seed=SEED, start=day - dt.timedelta(days=BACK), visits=VISITS))


@functools.lru_cache(maxsize=2)
def analysis_for(day: dt.date) -> "lm.Analysis":
    return lm.analyze(list(files_for(day)), today=day)


def _m(v: float) -> str:
    return f"${v:,.0f}"


def _plain(text: str) -> str:
    """Text with every CPT/HCPCS code taken out (for the shared summary)."""
    return re.sub(r"\s{2,}", " ", _CODE.sub("", text or "")).replace(" ,", ",").strip(" ,·—")


def _soonest(a, cats=("denial", "underpaid", "no_response"), n=4, least=75.0):
    items = [f for f in a.findings if f.category in cats and f.dollars >= least and f.days_left is not None and f.days_left >= 0]
    items.sort(key=lambda f: (f.days_left, -f.dollars))
    return items[:n]


def _biggest(a, n=5):
    """The biggest items, at most two of a kind, so the list shows the different ways money goes missing."""
    items = [f for f in a.findings if f.category in KIND and f.category != "lost" and f.dollars and f.confidence in ("high", "medium")]
    items.sort(key=lambda f: -f.dollars)
    out, per, seen = [], {}, set()
    for f in items:
        key = (f.category, f.payer, _services(f.code))
        if per.get(f.category, 0) < 2 and key not in seen:
            seen.add(key)
            out.append(f)
            per[f.category] = per.get(f.category, 0) + 1
    return sorted(out, key=lambda f: -f.dollars)[:n]


def _services(code: str) -> str:
    """'99214, 12002' -> 'Office visit + wound repair'."""
    names = []
    for c in re.split(r"[,\s]+", code or ""):
        p = PLAIN.get(c.strip())
        if p and p not in names:
            names.append(p)
    return " + ".join([names[0]] + [x.lower() for x in names[1:]]) if names else "Visit or service"


def facts(day: dt.date = None) -> dict:
    """The numbers both pages show, in one place (tests check them)."""
    a = analysis_for(day or today())
    s = a.summary()
    return {"found": s["found"], "found_annual": s["found_annual"], "possible": s["possible"], "lost": s["lost"],
            "denial_rate": s["denial_rate"] or 0, "visits": s["visits"], "period": s["period"], "act_soon": s.get("act_soon") or {},
            "categories": s["categories"], "rules": a.rules}


# ── the look: the landing page's (static/landing/landing.css) ──

FONTS = ("<link rel=preconnect href=https://fonts.googleapis.com><link rel=preconnect href=https://fonts.gstatic.com crossorigin>"
         "<link href='https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600&family=Roboto+Serif:opsz,wght@8..144,300;8..144,400&display=swap' rel=stylesheet>")
STYLE = """
:root{--ink:#141414;--body:#3A3833;--soft:#4A463E;--muted:#77776F;--cream:#F7F2E8;--sand:#EEECE7;--line:rgba(20,20,20,.12);
--teal:#326574;--good:#22663D;--good-soft:#E3F2E7;--warn:#9A5B12;--warn-soft:#FBF0DF;--serif:'Roboto Serif',Newsreader,Georgia,serif;
--sans:Inter,system-ui,-apple-system,'Segoe UI',sans-serif}
*{box-sizing:border-box}html,body{margin:0}body{background:#fff;color:var(--ink);font:16px/1.5 var(--sans);-webkit-font-smoothing:antialiased;
font-variant-numeric:tabular-nums}a{color:inherit;text-decoration:none}
.serif{font-family:var(--serif);font-variation-settings:'opsz' 144;font-weight:300;letter-spacing:-.02em}
.eyebrow{font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:var(--teal)}
.muted{color:var(--muted)}.soft{color:var(--soft)}
.btn{display:inline-flex;align-items:center;gap:8px;height:42px;padding:0 20px;border-radius:999px;background:var(--ink);color:var(--cream);
border:0;font:500 15px var(--sans);cursor:pointer;white-space:nowrap;transition:background .15s}.btn:hover{background:#33312D}
.btn.ghost{background:rgba(20,20,20,.07);color:var(--ink)}.btn.ghost:hover{background:rgba(20,20,20,.13)}
.btn:disabled{opacity:.5;cursor:default}
.chip{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12.5px;background:var(--sand);color:var(--soft);white-space:nowrap}
.chip.good{background:var(--good-soft);color:var(--good)}.chip.warn{background:var(--warn-soft);color:var(--warn)}
.grid-bg{background-image:linear-gradient(rgba(20,20,20,.045) 1px,transparent 1px),linear-gradient(90deg,rgba(20,20,20,.045) 1px,transparent 1px);
background-size:28px 28px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:12px 14px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:500;font-size:13px;color:var(--muted)}td.n,th.n{text-align:right;white-space:nowrap}tr:last-child td{border-bottom:0}
"""

LOGO = ("<a href=/ style='display:flex;align-items:center;gap:10px'><img src=/static/landing/img/althais-mark-ink.png alt='' "
        "style='height:26px'><span style='letter-spacing:.32em;font-size:13px'>ALTHAIS</span></a>")


def _head(title: str, extra: str = "") -> str:
    return (f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><link rel=icon href=/static/favicon/favicon.ico>{FONTS}<style>{STYLE}{extra}</style></head>")


# ── /tour ──

TOUR_CSS = """
body{min-height:100vh;display:flex;flex-direction:column}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:18px 40px}
.rail{display:flex;gap:6px;padding:0 40px}.rail button{flex:1;text-align:left;background:none;border:0;border-top:2px solid var(--line);
padding:12px 0 0;font:14px var(--sans);color:var(--muted);cursor:pointer}.rail button b{display:block;font-weight:500;color:var(--muted)}
.rail button.on{border-color:var(--ink);color:var(--ink)}.rail button.on b{color:var(--ink)}
main{flex:1;padding:36px 40px 48px}.step{display:none;max-width:1180px;margin:0 auto;animation:in .35s ease}.step.on{display:block}
@keyframes in{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.big{font-size:clamp(56px,9vw,120px);line-height:1;margin:14px 0 6px}
h2.serif{font-size:clamp(34px,4.2vw,54px);line-height:1.08;margin:12px 0 10px;font-weight:300}
.lede{font-size:19px;color:var(--soft);max-width:720px;margin:0 0 26px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin:30px 0}
.stat{background:var(--cream);border-radius:20px;padding:20px 22px}.stat .v{font-size:30px;font-family:var(--serif);font-weight:300;margin-top:6px}
.stat .k{font-size:13.5px;color:var(--soft)}
.panel{background:#fff;border:1px solid var(--line);border-radius:20px;overflow:hidden;margin:6px 0 26px}
.note{white-space:pre-wrap;font:13px/1.55 ui-monospace,Menlo,monospace;background:var(--cream);border-radius:20px;padding:20px 22px;
max-height:300px;overflow:auto;color:var(--body)}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
footer{padding:14px 40px;font-size:12.5px;color:var(--muted);display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
.keys{font-size:12.5px;color:var(--muted)}kbd{font:12px var(--sans);border:1px solid var(--line);border-radius:6px;padding:1px 6px}
@media (max-width:800px){header,.rail,main,footer{padding-left:18px;padding-right:18px}.rail button b{display:none}}
"""


def tour_html(day: dt.date, loaded: bool, can_load: bool) -> str:
    a = analysis_for(day)
    f = facts(day)
    e = html.escape
    soon = f["act_soon"]
    per = f["period"]
    first = _soonest(a)
    open_n = sum(f["categories"].get(k, {}).get("count", 0) for k in ("denial", "underpaid", "no_response"))
    rules = [r for r in a.rules if r["count"] >= 3][:3]

    def act(x):
        left = f"{x.days_left} days left" if x.days_left else "due today"
        return (f"<tr><td><b>{e(x.title)}</b><div class=muted style='font-size:13.5px'>{e(x.action)}</div></td><td>{e(x.payer.title())}</td>"
                f"<td style='white-space:nowrap'>{e(x.deadline)}<div><span class='chip {'warn' if (x.days_left or 0) < 30 else ''}'>{left}</span></div></td>"
                f"<td class=n><b>{_m(x.dollars)}</b></td></tr>")

    load = ("<span class='chip good'>Sample clinic loaded in this account</span>" if loaded else
            ("<button class='btn ghost' id=load>Load the sample clinic into this account</button>" if can_load else
             "<span class=chip title='This account has real Recovery items, so the sample stays out of it.'>Real clinic account: sample not loaded</span>"))
    recovery_btn = ("<a class=btn href=/v4/revenue/review target=_blank>Watch the agents fix them &rarr;</a>"
                    "<a class='btn ghost' href=/v4/revenue/recovery target=_blank>Open Recovery</a>" if loaded else
                    "<span class=muted style='font-size:14px'>Load the sample clinic (top right) to open these in Recovery.</span>")
    chart = ""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "demo_chart.txt"), encoding="utf-8") as fh:
            chart = fh.read()
    except OSError:
        pass

    steps = [
        ("Money found", "What the clinic is owed",
         f"<div class=eyebrow>Lost Money Report · {e(CLINIC)}</div>"
         f"<div class='big serif'>{_m(f['found'])}</div>"
         f"<p class=lede>found in {per['days']} days of payment files, about <b>{_m(f['found_annual'])} a year</b>. "
         f"Built in seconds from files the clinic already gets from its clearinghouse. No new EHR, no new staff.</p>"
         "<div class=stats>"
         f"<div class=stat><div class=k>Denials it can still appeal</div><div class=v>{_m(f['categories'].get('denial', {}).get('dollars', 0))}</div></div>"
         f"<div class=stat><div class=k>Claims the payer never answered</div><div class=v>{_m(f['categories'].get('no_response', {}).get('dollars', 0))}</div></div>"
         f"<div class=stat><div class=k>Paid under the usual rate</div><div class=v>{_m(f['categories'].get('underpaid', {}).get('dollars', 0))}</div></div>"
         f"<div class=stat><div class=k>Needs chart review</div><div class=v>{_m(f['possible'])}</div></div></div>"
         "<div class=row><a class=btn href=/tour/report target=_blank>Open the full report &rarr;</a>"
         "<a class='btn ghost' href=/sample-report target=_blank>One-page summary to share</a></div>"),
        ("Fix this first", "Ranked by deadline",
         "<div class=eyebrow>Recovery</div><h2 class=serif>The money with the least time left comes first.</h2>"
         f"<p class=lede>{open_n:,} items the clinic can still collect, each with its deadline and what to do. "
         "Althais drafts the appeal letter or the corrected claim.</p>"
         "<div class=panel><table><tr><th>What happened</th><th>Payer</th><th>Act by</th><th class=n>Owed</th></tr>"
         + "".join(act(x) for x in first) + "</table></div>" + f"<div class=row>{recovery_btn}</div>"),
        ("It learns each payer", "Denials become checks",
         "<div class=eyebrow>Payer rules</div><h2 class=serif>Every denial teaches Althais a check for the next claim.</h2>"
         "<p class=lede>Patterns in this clinic's own payment files, written as checks. They run on every new claim before it goes out, "
         "so the same denial doesn't happen twice.</p>"
         "<div class=panel><table><tr><th>Payer</th><th>What it denied</th><th class=n>Times</th><th>Checked before sending</th></tr>"
         + "".join(f"<tr><td>{e(r['payer'])}</td><td>{e(r['code'])} · {e(r['reason'])}</td><td class=n>{r['count']}</td><td>{e(r['check'])}</td></tr>"
                   for r in rules) + "</table></div>"
         "<div class=row><a class=btn href=/v4/revenue/precheck target=_blank>Check tomorrow's claims before they're sent &rarr;</a>"
         "<span class=muted style='font-size:14px'>Then press \u201cTry a sample batch\u201d.</span></div>"),
        ("Check before sending", "Codes with reasons",
         "<div class=eyebrow>Code a note</div><h2 class=serif>A visit note in, a checked claim out.</h2>"
         "<p class=lede>Patient identity is stripped before the AI reads the note. Then a rules engine checks every code against payer edits "
         "and explains each one, so the biller decides with the reasons in front of them.</p>"
         f"<div class=note id=chart>{e(chart)}</div>"
         "<div class=row style='margin-top:16px'><button class='btn ghost' id=copy>Copy this made-up note</button>"
         "<a class=btn href=/v4/revenue/code-a-note target=_blank>Open Code a Note &rarr;</a></div>"),
    ]
    rail = "".join(f"<button data-i={i} class='{'on' if i == 0 else ''}'>{i + 1}. {e(t)}<b>{e(s)}</b></button>" for i, (t, s, _) in enumerate(steps))
    body = "".join(f"<section class='step{' on' if i == 0 else ''}'>{c}</section>" for i, (_, _, c) in enumerate(steps))
    return (_head("Althais demo", TOUR_CSS) + "<body>"
            f"<header>{LOGO}<div class=row><span class=keys><kbd>&larr;</kbd> <kbd>&rarr;</kbd> to move</span>{load}</div></header>"
            f"<nav class=rail>{rail}</nav><main class=grid-bg>{body}</main>"
            f"<footer><span>{e(MADE_UP)}</span><span>{e(lm._cpt_short())}</span></footer>"
            "<script>(()=>{const S=[...document.querySelectorAll('.step')],R=[...document.querySelectorAll('.rail button')];let i=0;"
            "const go=n=>{i=Math.max(0,Math.min(S.length-1,n));S.forEach((s,k)=>s.classList.toggle('on',k===i));R.forEach((r,k)=>r.classList.toggle('on',k===i))};"
            "R.forEach(r=>r.onclick=()=>go(+r.dataset.i));"
            "addEventListener('keydown',e=>{if(e.target.closest('input,textarea'))return;if(e.key==='ArrowRight'||e.key===' '){e.preventDefault();go(i+1)}"
            "else if(e.key==='ArrowLeft')go(i-1);else if(e.key>='1'&&e.key<='4')go(+e.key-1)});"
            "const c=document.getElementById('copy');if(c)c.onclick=async()=>{try{await navigator.clipboard.writeText(document.getElementById('chart').textContent);"
            "c.textContent='Copied'}catch(_){c.textContent='Select the note and copy it'}};"
            "const l=document.getElementById('load');if(l)l.onclick=async()=>{l.disabled=true;l.textContent='Loading the sample clinic…';"
            "try{const r=await fetch('/api/tour/load',{method:'POST',credentials:'same-origin'});const d=await r.json();if(!r.ok)throw new Error(d.error||r.status);"
            "location.reload()}catch(x){l.textContent=x.message;l.disabled=false}}})();</script></body></html>")


# ── /sample-report: the shareable one page (no CPT codes) ──

SUMMARY_CSS = """
.sheet{max-width:860px;margin:0 auto;padding:44px 48px 36px}
.top{display:flex;justify-content:space-between;align-items:center;gap:12px}
h1.serif{font-size:46px;line-height:1.05;margin:26px 0 8px}
.hero{display:grid;grid-template-columns:1.3fr 1fr 1fr;gap:12px;margin:26px 0}
.box{background:var(--cream);border-radius:18px;padding:18px 20px}.box .v{font:300 34px/1.1 var(--serif);margin-top:4px}
.box.dark{background:var(--ink);color:var(--cream)}.box.dark .k{color:#C9C1B0}.box .k{font-size:13px;color:var(--soft)}
h3{font-size:15px;font-weight:600;margin:28px 0 8px}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:8px}.steps div{border-top:2px solid var(--ink);padding-top:10px;font-size:14px;color:var(--soft)}
.steps b{display:block;color:var(--ink);font-weight:500;margin-bottom:2px}
.fine{font-size:12px;color:var(--muted);margin-top:26px;border-top:1px solid var(--line);padding-top:12px}
td,th{padding:9px 10px;font-size:14px}
@media print{@page{size:letter;margin:.4in}body{zoom:.86}.sheet{padding:0;max-width:none}h1.serif{font-size:34px;margin-top:12px}h3{margin:14px 0 4px;font-size:13.5px}.hero{margin:14px 0}.box{padding:12px 16px}.box .v{font-size:26px}td,th{padding:5px 8px;font-size:12px}.soft{font-size:13px !important}.steps div{font-size:12px}.fine{margin-top:14px}.muted{font-size:11.5px !important}.noprint{display:none}body{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
@media (max-width:700px){.sheet{padding:24px 18px}.hero,.steps{grid-template-columns:1fr}}
"""


def summary_html(day: dt.date) -> str:
    a = analysis_for(day)
    f = facts(day)
    e = html.escape
    per = f["period"]
    cats = f["categories"]
    where = [(KIND[k], cats[k]["count"], cats[k]["dollars"]) for k in ("denial", "no_response", "missed", "underpaid") if cats.get(k, {}).get("dollars")]
    top = _biggest(a, 4)

    def item(x):
        service = _services(x.code)
        reason = (_plain(x.title.split(" — ", 1)[1]) if " — " in x.title else
                  "A charge the visit qualified for" if x.category == "missed" else _plain(x.title))
        action = _plain(x.action)
        if re.search(r"\b\d{2}\b|XU|QW|modifier", action):          # modifiers are CPT content too: say it in words
            action = GENERIC.get(x.category, "Correct the claim and resend it")
        left = f" · {x.days_left} days left" if x.days_left is not None and x.days_left >= 0 and x.category in ("denial", "underpaid", "no_response") else ""
        return (f"<tr><td><b>{e(service)}</b> · {e(KIND[x.category].lower())}<div class=muted style='font-size:13px'>{e(reason)}</div></td>"
                f"<td>{e(x.payer.title())}</td><td>{e(action)}{e(left)}</td><td class=n><b>{_m(x.dollars)}</b></td></tr>")

    rules = [r for r in a.rules if r["count"] >= 3][:2]
    learned = "".join(f"<li>{e(r['payer'])} denied {e(PLAIN.get(r['code'], 'a service').lower())}s {r['count']} times: "
                      f"{e(_plain(r['reason']).lower())}. Now checked before every claim.</li>" for r in rules)
    return (_head("Althais sample report", SUMMARY_CSS) + "<body><div class=sheet>"
            f"<div class=top>{LOGO}<span class='chip warn'>Sample · made-up clinic</span></div>"
            f"<div class=eyebrow style='margin-top:30px'>Lost Money Report · {e(CLINIC)}</div>"
            f"<h1 class=serif>{_m(f['found'])} owed to one clinic, found in {per['days']} days of its payment files.</h1>"
            f"<p class=soft style='font-size:17px;margin:0'>{f['visits']:,} visits from {e(per['start'])} to {e(per['end'])}, four payers. "
            "Althais reads the files a clinic already gets from its clearinghouse and lists every dollar it can still collect, with the deadline and the fix.</p>"
            "<div class=hero>"
            f"<div class='box dark'><div class=k>Money found</div><div class=v>{_m(f['found'])}</div><div class=k>about {_m(f['found_annual'])} a year</div></div>"
            f"<div class=box><div class=k>More if the chart supports it</div><div class=v>{_m(f['possible'])}</div></div>"
            f"<div class=box><div class=k>Lines denied</div><div class=v>{f['denial_rate']:.1%}</div></div></div>"
            "<h3>Where the money is</h3><table><tr><th>What</th><th class=n>Items</th><th class=n>Dollars</th></tr>"
            + "".join(f"<tr><td>{e(k)}</td><td class=n>{c:,}</td><td class=n>{_m(d)}</td></tr>" for k, c, d in where) + "</table>"
            "<h3>The biggest items</h3><table><tr><th>What</th><th>Payer</th><th>What to do</th><th class=n>Owed</th></tr>"
            + "".join(item(x) for x in top) + "</table>"
            + (f"<h3>What this clinic's payers taught Althais</h3><ul class=soft style='margin:0;padding-left:20px;font-size:14px'>{learned}</ul>" if learned else "")
            + "<h3>How it works</h3><div class=steps>"
            "<div><b>1. Read the payment files</b>The 835s and claim files from the clinic's clearinghouse. No new EHR, the biller stays.</div>"
            "<div><b>2. Rank what's owed</b>Denials, underpayments, unanswered claims and missed charges, soonest deadline first.</div>"
            "<div><b>3. Fix it, then prevent it</b>Appeals and corrected claims drafted; every denial becomes a check on the next claim.</div></div>"
            f"<p class=fine>{e(MADE_UP)} Its error rates are set to be realistic; the dollars are not a promise for any clinic. "
            f"Made {day:%b} {day.day}, {day.year} · althais.com · support@althais.com</p>"
            "<p class=noprint style='margin-top:18px'><button class=btn onclick=print()>Print or save as PDF</button></p>"
            "</div></body></html>")


# ── routes ──

def _db():
    from auth import get_db
    yield from get_db()


def _user(request: Request, db):
    from auth import ROLE_LEVELS, current_user
    u = current_user(request, db)
    return u, bool(u) and ROLE_LEVELS.get(u.role or "viewer", 0) >= ROLE_LEVELS["biller"]


def _state(db, org: str) -> Tuple[bool, bool]:
    """(loaded, can_load) for this account."""
    from sqlalchemy import func, select
    from auth import OrgSettings
    import recovery
    if org.startswith("user:"):
        return False, False
    loaded = db.scalar(select(OrgSettings).where(OrgSettings.org_key == org, OrgSettings.category == MARK)) is not None
    real = db.scalar(select(func.count()).select_from(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org)) or 0
    return loaded, loaded or real == 0


@router.get("/tour", response_class=HTMLResponse)
def tour(request: Request, db=Depends(_db)):
    u, ok = _user(request, db)
    if not u:
        return RedirectResponse("/login?next=/tour", status_code=303)
    if not ok:
        return HTMLResponse("Billers and admins only.", status_code=403)
    import billing_activation as ba
    loaded, can = _state(db, ba.org_of(u))
    return HTMLResponse(tour_html(today(), loaded, can), headers={"Cache-Control": "no-store"})


@router.get("/tour/report", response_class=HTMLResponse)
def tour_report(request: Request, db=Depends(_db)):
    u, ok = _user(request, db)
    if not u:
        return RedirectResponse("/login?next=/tour/report", status_code=303)
    if not ok:
        return HTMLResponse("Billers and admins only.", status_code=403)
    return HTMLResponse(lm.render_html(analysis_for(today()), clinic=CLINIC, sample=True), headers={"Cache-Control": "no-store"})


@router.post("/api/tour/load")
def tour_load(request: Request, db=Depends(_db)):
    u, ok = _user(request, db)
    if not u:
        return JSONResponse({"error": "Not signed in."}, status_code=401)
    if not ok:
        return JSONResponse({"error": "Billers and admins only."}, status_code=403)
    import billing_activation as ba
    import money_checks
    import recovery
    from auth import OrgSettings
    org = ba.org_of(u)
    loaded, can = _state(db, org)
    if not can:
        return JSONResponse({"error": "This account already has real Recovery items, so the sample clinic stays out of it. Use a separate demo account."},
                            status_code=409)
    a = analysis_for(today())
    saved = recovery.save_cases(db, org, u.email, a)
    try:
        with db.begin_nested():         # the payer memory, so Code a Note checks against these payers too
            money_checks.learn(db, org, a)
    except Exception:
        pass
    if not loaded:
        db.add(OrgSettings(org_key=org, category=MARK, data=json.dumps({"loadedBy": u.email, "at": dt.datetime.utcnow().isoformat()})))
    db.commit()
    return {"ok": True, "created": saved["created"], "refreshed": saved["refreshed"]}


@router.get("/sample-report", response_class=HTMLResponse)
def sample_report():
    return HTMLResponse(summary_html(today()), headers={"Cache-Control": "public, max-age=600"})
