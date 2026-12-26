"""The two public pages for people whose work is watched: how to join (their link opens it), and a consent form to print.
No data, no sign-in. The personal key is in the address after "#", which browsers never send to a server."""
import os

CSS = """*{box-sizing:border-box}body{font:17px/1.6 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;background:#f5f4f0;color:#1b1b1a}
main{max-width:680px;margin:0 auto;padding:40px 24px 80px}h1{font-size:32px;line-height:1.2;margin:28px 0 12px;font-weight:600;letter-spacing:-.01em}h2{font-size:20px;margin:0 0 6px;font-weight:600}
p{margin:0 0 14px}.muted{color:#5f5b54}.brand{display:flex;align-items:center;gap:12px;font-weight:500;letter-spacing:.2em}.brand img{height:30px}
ol.steps{list-style:none;margin:28px 0;padding:0;counter-reset:s}ol.steps>li{counter-increment:s;background:#fff;border:1px solid #e3e0d8;border-radius:12px;padding:20px 22px 20px 66px;margin:0 0 12px;position:relative}
ol.steps>li::before{content:counter(s);position:absolute;left:20px;top:20px;width:30px;height:30px;border-radius:50%;background:#4b3fc4;color:#fff;display:grid;place-items:center;font-weight:600;font-size:15px}
.btn{display:inline-flex;align-items:center;min-height:44px;padding:0 20px;border-radius:9px;border:0;background:#1b1b1a;color:#fff;font:inherit;font-weight:500;text-decoration:none;cursor:pointer}.btn.ghost{background:#fff;color:#1b1b1a;border:1px solid #cfcbc2}
.btn:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid #9b91f0;outline-offset:2px}textarea{width:100%;height:76px;font:13px/1.4 ui-monospace,Menlo,monospace;border:1px solid #cfcbc2;border-radius:8px;padding:10px;margin:6px 0 10px;background:#fbfaf7;resize:none}
ul{margin:6px 0 14px;padding-left:20px}.two{display:grid;grid-template-columns:1fr 1fr;gap:24px;margin-top:32px}@media(max-width:560px){.two{grid-template-columns:1fr}ol.steps>li{padding-left:22px;padding-top:60px}}
code{background:#efede7;border-radius:5px;padding:2px 7px;font-size:15px}.note{background:#fdf1dd;border-radius:10px;padding:14px 18px}details{margin-top:10px}summary{cursor:pointer;font-weight:500}
@media print{body{background:#fff;font-size:11.5pt}main{max-width:none;padding:0}.noprint{display:none}}"""


def _page(title: str, body: str) -> str:
    return (f'<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><meta name=robots content=noindex>'
            f'<title>{title}</title><link rel=icon href="/favicon.ico"><style>{CSS}</style></head><body><main>'
            f'<div class=brand><img src="/static/landing/img/althais-mark-ink.png" alt="">ALTHAIS</div>{body}</main></body></html>')


def join() -> str:
    store = os.environ.get("OBSERVER_STORE_URL", "").strip()
    if store.startswith("https://"):
        import html
        get = (f'<h2>Add it to your browser</h2><p>Use Chrome or Edge on the computer you work on. Press the button, then <b>Add to Chrome</b> (or <b>Get</b> in Edge).</p>'
               f'<a class=btn href="{html.escape(store, quote=True)}" target=_blank rel=noopener>Get the add-on</a>')
    else:
        get = ('<h2>Add it to your browser</h2><p>Use Chrome or Edge on the computer you work on. If your office has someone who looks after computers, ask them to do this step.</p>'
               '<a class=btn href="/observer/althais-observer.zip">Download the add-on</a>'
               '<details open><summary>Then turn it on</summary><ul><li>Open the downloaded file and choose <b>Extract all</b>. Keep the folder: the add-on runs from it.</li>'
               '<li>In a new tab, go to <code>chrome://extensions</code> (in Edge, <code>edge://extensions</code>).</li><li>Turn on <b>Developer mode</b>.</li>'
               '<li>Press <b>Load unpacked</b> and pick the <b>althais-observer</b> folder.</li></ul></details>')
    return _page("Join your clinic on Althais", f"""
<h1>Help your clinic find out where the time goes</h1>
<p>Your clinic is using Althais to see which office tasks take the most time, so they can be made easier. It takes about two minutes to join.</p>
<div class=note id=nokey hidden>This page needs your personal link. Open the link from your message, or ask your office manager for a new one.</div>
<ol class=steps>
<li>{get}</li>
<li><h2>Paste your personal key</h2><p>The add-on opens its own page once it's installed. Copy this key, paste it there, tick the box to agree, and press <b>Enroll</b>.</p>
<div id=haskey hidden><textarea id=k readonly aria-label="Your personal key"></textarea><button class=btn id=copy>Copy my key</button></div></li>
<li><h2>Allow your clinic's sites</h2><p>On the same page, press <b>Allow approved sites</b> and say yes when the browser asks. Then work as you normally do.</p></li>
</ol>
<div class=two><div><h2>What it notes</h2><ul><li>Which screen you're on, by its general name</li><li>That you clicked, typed or saved</li><li>How long steps take</li></ul></div>
<div><h2>What it never notes</h2><ul><li>Patient names or records</li><li>What you type</li><li>Pictures of your screen</li><li>Any site your clinic didn't choose</li></ul></div></div>
<p class=muted>Results are shown by role, not by person. You can pause or leave at any time from the Althais button in your browser's toolbar, and see what was kept about you there.</p>
<script>(function(){{var k='';try{{k=decodeURIComponent(location.hash.slice(1))}}catch(e){{}}
if(/^ALT1\\./.test(k)){{document.getElementById('haskey').hidden=false;var t=document.getElementById('k');t.value=k;t.onclick=function(){{t.select()}};
document.getElementById('copy').onclick=function(){{var b=this,ok=function(){{b.textContent='Copied'}};if(navigator.clipboard&&navigator.clipboard.writeText)navigator.clipboard.writeText(k).then(ok,function(){{t.select();document.execCommand('copy');ok()}});else{{t.select();document.execCommand('copy');ok()}}}}}}
else document.getElementById('nokey').hidden=false}})()</script>""")


def consent() -> str:
    line = '<p style="margin:26px 0 0;border-bottom:1px solid #1b1b1a;height:26px"></p>'
    sign = "".join(f'<div>{line}<span class=muted>{x}</span></div>' for x in ("Name", "Title", "Signature", "Date"))
    return _page("Clinic consent to observation", f"""
<div class="note noprint" style="margin-top:24px"><b>A starting point, not legal advice.</b> Have the clinic's lawyer read it before anyone signs. <button class="btn ghost" onclick="print()" style="margin-top:10px">Print</button></div>
<h1>Consent to observe office work</h1>
<p>Clinic: ______________________________ &nbsp; From: ______________ &nbsp; To: ______________</p>
<p>The clinic agrees that Althais may observe how office work is done, for the dates above, to find tasks that take more time than they should.</p>
<h2>What is recorded</h2><ul><li>Which approved web application and which kind of screen is open</li><li>That someone clicked, typed in a field, switched, copied, pasted or saved, and when</li><li>The person's role and a random code in place of their name</li></ul>
<h2>What is not recorded</h2><ul><li>Patient names, dates of birth, record numbers or any other patient information</li><li>What anyone types, copies or pastes</li><li>Screenshots, recordings, or any site the clinic has not approved</li></ul>
<h2>What the clinic can expect</h2><ul><li>Each person agrees for themselves before anything is recorded, and can pause or leave at any time</li><li>Findings are reported by role, never by name, and are not for judging individual performance</li><li>Recording stops by itself after the last date above</li>
<li>Recorded steps are deleted after the period the clinic sets (90 days unless changed)</li><li>Althais changes nothing in the clinic's systems during this period</li></ul>
<div class=two>{sign}</div>""")
