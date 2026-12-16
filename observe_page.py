"""The /observe page: repeated workflows with hours and dollars, the process map, staff validation, handoff, and (for the
clinic's admins) sites, consent, browsers and deletion. Self-contained: no outside scripts or fonts."""

HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workflow observation · Althais</title>
<style>
:root{--bg:#f4f2ee;--card:#fff;--ink:#141821;--mut:#5b6478;--line:#e7e4dd;--ehr:#2f5bea;--payer_portal:#0f7b5f;--clearinghouse:#7a3fd0;--other:#8a6a1f;--warn:#b54708;--soft:#faf9f6}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 Inter,system-ui,-apple-system,"Segoe UI",sans-serif}
a{color:var(--ehr)}header{display:flex;align-items:center;gap:14px;padding:18px 28px;border-bottom:1px solid var(--line);background:var(--card)}
header .brand{letter-spacing:.28em;font-weight:600;font-size:13px}header h1{font-size:18px;margin:0;font-weight:600}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:11.5px;font-weight:600;background:#eef0f4;color:var(--mut)}
.pill.on{background:#e3f4ec;color:#0f6b4f}.pill.test{background:#fff1d6;color:#8a5a00}.pill.off{background:#fdecea;color:#b42318}
main{max-width:1180px;margin:0 auto;padding:24px 28px 60px}h2{font-size:15px;margin:28px 0 12px;font-weight:600}
.lede{color:var(--mut);max-width:820px;margin:0 0 6px}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-bottom:14px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:16px}.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px}
.stat .k{font-size:12px;color:var(--mut)}.stat .v{font-size:24px;font-weight:600;margin-top:2px}
.wf{display:grid;grid-template-columns:1fr 280px;gap:22px}.wf h3{margin:0 0 4px;font-size:17px}.apps{display:flex;gap:6px;margin:4px 0 12px;flex-wrap:wrap}
.app{font-size:11.5px;font-weight:600;padding:2px 8px;border-radius:6px;color:#fff}
.chain{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin:6px 0 10px}.step{border:1.5px solid;border-radius:8px;padding:4px 9px;font-size:12px;background:var(--soft);max-width:220px}
.arrow{color:var(--mut);font-size:12px}.facts{font-size:13px;color:var(--mut)}.facts b{color:var(--ink)}
.big{font-size:30px;font-weight:600;line-height:1.1}.side .row{display:flex;justify-content:space-between;border-top:1px solid var(--line);padding:7px 0;font-size:13px}
.side .row span:first-child{color:var(--mut)}.flag{background:#fff6ea;border:1px solid #f3d7b0;color:#7a4300;border-radius:8px;padding:6px 10px;font-size:12.5px;margin:6px 0}
.math{font-size:12px;color:var(--mut);margin-top:6px}button{font:inherit;font-size:13px;padding:6px 12px;border-radius:8px;border:1px solid var(--line);background:#fff;cursor:pointer}
button.pri{background:var(--ink);color:#fff;border-color:var(--ink)}button:disabled{opacity:.45;cursor:default}button.danger{color:#b42318;border-color:#f1c4bf}
.acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;align-items:center}input,select{font:inherit;font-size:13px;padding:6px 8px;border:1px solid var(--line);border-radius:8px;background:#fff}
.done{color:#0f6b4f;font-weight:600;font-size:13px}.empty{color:var(--mut);padding:26px;text-align:center}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:7px 8px;border-top:1px solid var(--line)}th{color:var(--mut);font-weight:500;border-top:0}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}.code{font-family:ui-monospace,Menlo,monospace;font-size:16px;letter-spacing:.08em;background:var(--soft);padding:6px 10px;border-radius:8px}
#map{overflow:auto}#map svg{display:block}.legend{display:flex;gap:14px;font-size:12px;color:var(--mut);margin-bottom:6px}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.note{font-size:12px;color:var(--mut)}.msg{font-size:13px;margin-left:6px}
html.framed header .brand,html.framed header h1{display:none}html.framed header{padding-top:10px;padding-bottom:10px}
</style><script>if(window.top!==window)document.documentElement.classList.add('framed')</script></head><body>
<header><span class="brand">ALTHAIS</span><h1>Workflow observation</h1><span id="mode"></span><span style="flex:1"></span><a href="/ops">Operations</a><a href="/agent-review">Agent review</a></header>
<main>
<p class="lede">Where your billing team's time goes, from the screens and buttons they use: never what they type or what's on the screen. Repeated work is measured in hours a week, confirmed by the people who do it, and handed to an Althais teammate.</p>
<div class="stats" id="stats"></div>
<div id="flows"></div>
<h2>Process map <span class="note">every screen recorded in the last 30 days; arrows show what came next</span></h2>
<div class="card" id="map"></div>
<div id="admin"></div>
</main>
<script>
const ADMIN = __ADMIN__;
const $ = (id) => document.getElementById(id);
const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const money = (v) => "$" + Math.round(v || 0).toLocaleString();
const APPS = { ehr: "EHR", payer_portal: "Payer portal", clearinghouse: "Clearinghouse", other: "Other" };
const FT = { member_id: "Member ID", claim_id: "Claim number", patient_id: "Patient ID", dob: "Date of birth", date: "Date", person_name: "Name",
  procedure_code: "Procedure code", diagnosis_code: "Diagnosis code", modifier: "Modifier", amount: "Amount", payer: "Payer", npi: "NPI", phone: "Phone", address: "Address", reason_code: "Reason code" };
async function api(path, opts) {
  const r = await fetch(path, Object.assign({ credentials: "same-origin", headers: { "Content-Type": "application/json" } }, opts || {}));
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
  return j;
}
const color = (app) => "var(--" + (APPS[app] ? app : "other") + ")";
// A screen's readable name: its heading if it has one, else the last named part of its path.
function nameOf(sig) {
  const [path, head] = sig.split(" | ");
  if (head) return head.charAt(0).toUpperCase() + head.slice(1);
  const parts = path.split("/").slice(1).filter((p) => p && p !== ":x");
  return parts.length ? parts.slice(-2).join(" › ") : path.split("/")[0];
}

function flowCard(w) {
  const chain = w.screens.map((s, i) => {
    const app = (w.appsOf && w.appsOf[s]) || appOf(s);
    return (i ? '<span class="arrow">→</span>' : "") + '<span class="step" style="border-color:' + color(app) + '">' + esc(nameOf(s)) + "</span>";
  }).join("");
  const rk = (w.rekeyed || []).map((r) => '<div class="flag"><b>' + esc(FT[r.fieldType] || r.fieldType) + "</b> is typed into more than one system in " + Math.round(r.share * 100) + "% of runs: re-keying an agent can take over. <a href=\"/v4/emr/autofill\" target=\"_top\">Autofill can fill it from one record</a>.</div>").join("");
  const waits = (w.waits || []).slice(0, 2).map((x) => '<div class="flag">People wait on <b>' + esc(nameOf(x.screen)) + "</b> in " + Math.round(x.share * 100) + "% of runs.</div>").join("");
  const v = w.validations || { yes: 0, no: 0, notes: [] };
  const valid = w.validated ? '<span class="done">✓ Confirmed by the team (' + v.yes + ")</span>" : '<span class="note">' + (v.yes || v.no ? v.yes + " yes, " + v.no + " not quite" : "Not confirmed yet") + "</span>";
  let hand = "";
  if (w.handoff) {
    const s = w.handoff.since || {};
    hand = '<div class="acts"><span class="done">Handed to ' + esc(w.handoff.teammate) + " on " + esc(w.handoff.at.slice(0, 10)) + "</span> <span class=\"note\">Before: " +
      w.handoff.baselineHours + " h/week. Since: " + (s.daysObserved ? s.hoursPerWeek + " h/week over " + s.daysObserved + " day(s)" : "no steps recorded yet") + '. Fixes go to <a href="/agent-review">Agent review</a>.</span></div>';
  } else if (ADMIN && w.teammates && w.teammates.length) {
    hand = '<div class="acts">' + w.teammates.map((t) => '<button class="pri" ' + (w.validated ? "" : "disabled title='Confirm the map with the team first'") +
      ' onclick="handoff(\'' + w.key + "','" + t.key + "',this)\">Hand to " + esc(t.name) + "</button>").join("") + (w.validated ? "" : '<span class="note">Someone who does this work confirms the map first.</span>') + '<span class="msg" id="h-' + w.key + '"></span></div>';
  } else if (!(w.teammates || []).length) {
    hand = '<div class="acts note">No Althais teammate does this kind of work yet.</div>';
  }
  const d = w.dollars;
  return '<div class="card wf"><div><h3>' + esc(w.name) + '</h3><div class="apps">' + w.apps.map((a) => '<span class="app" style="background:' + color(a) + '">' + esc(APPS[a] || a) + "</span>").join("") +
    '</div><div class="chain">' + chain + "</div>" + rk + waits +
    '<div class="math">' + esc(w.arithmetic) + (w.variants > 1 ? " · " + w.variants + " variations of the same path" : "") + "</div>" +
    '<div class="acts">' + valid + ' <button onclick="val(\'' + w.key + '\',\'yes\',this)">Matches how I work</button><button onclick="val(\'' + w.key + '\',\'no\',this)">Not quite</button></div>' + hand +
    '</div><div class="side"><div class="big">' + w.hoursPerWeek + ' h</div><div class="note">a week of staff time</div>' +
    '<div class="row"><span>Runs a week</span><span>' + w.runsPerWeek + "</span></div>" +
    '<div class="row"><span>Median run</span><span>' + w.medianMinutes + " min</span></div>" +
    '<div class="row"><span>People</span><span>' + w.people + "</span></div>" +
    '<div class="row"><span>Staff cost a week</span><span>' + money(w.staffCostPerWeek) + "</span></div>" +
    (d ? '<div class="row"><span>Denial dollars it handles</span><span>' + money(d.dollarsPerWeek) + "/week</span></div><div class=\"math\">" + esc(d.how) + " (estimate, from your payment files)</div>" :
      (w.kind === "denial_follow_up" ? '<div class="math">Upload payment files to see the dollars this workflow handles.</div>' : "")) + "</div></div>";
}
let SIGAPP = {};
const appOf = (s) => SIGAPP[s] || "other";

// The process map: screens in columns by their earliest position (longest path, ignoring loops back), left to right.
function drawMap(m) {
  if (!m.nodes.length) { $("map").innerHTML = '<div class="empty">No steps recorded yet.</div>'; return; }
  const ids = m.nodes.map((n) => n.id), idx = {}; ids.forEach((id, i) => (idx[id] = i));
  const out = {}; ids.forEach((id) => (out[id] = []));
  const edges = m.edges.filter((e) => e.count >= Math.max(1, Math.round(m.edges[0].count * 0.1)));
  edges.forEach((e) => out[e.from].push(e.to));
  const state = {}, back = new Set();   // remove loops: edges to a screen still on the DFS stack
  const dfs = (u) => { state[u] = 1; for (const v of out[u]) { if (state[v] === 1) back.add(u + "\u0000" + v); else if (!state[v]) dfs(v); } state[u] = 2; };
  const starts = ids.filter((id) => !edges.some((e) => e.to === id));
  (starts.length ? starts : [ids[0]]).concat(ids).forEach((id) => { if (!state[id]) dfs(id); });
  const dag = edges.filter((e) => !back.has(e.from + "\u0000" + e.to));
  const layer = {}; ids.forEach((id) => (layer[id] = 0));
  for (let k = 0; k < ids.length; k++) dag.forEach((e) => { if (layer[e.to] < layer[e.from] + 1) layer[e.to] = layer[e.from] + 1; });
  const cols = {}; ids.forEach((id) => (cols[layer[id]] = cols[layer[id]] || []).push(id));
  const W = 172, H = 46, GX = 56, GY = 22, pos = {};
  Object.keys(cols).forEach((c) => cols[c].forEach((id, r) => (pos[id] = { x: 20 + c * (W + GX), y: 30 + r * (H + GY) })));
  const width = 40 + (Object.keys(cols).length) * (W + GX), height = 60 + Math.max(...Object.values(cols).map((c) => c.length)) * (H + GY);
  const maxc = Math.max(...edges.map((e) => e.count));
  let svg = '<svg width="' + width + '" height="' + height + '" xmlns="http://www.w3.org/2000/svg"><defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#9aa3b5"/></marker></defs>';
  edges.forEach((e) => {
    const a = pos[e.from], b = pos[e.to], w = 1 + 4 * e.count / maxc, isBack = back.has(e.from + "\u0000" + e.to);
    let d;
    if (!isBack && b.x > a.x) { const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, mx = (x1 + x2) / 2; d = "M" + x1 + "," + y1 + " C" + mx + "," + y1 + " " + mx + "," + y2 + " " + x2 + "," + y2; }
    else { const x1 = a.x + W / 2, x2 = b.x + W / 2, y = Math.max(a.y, b.y) + H; d = "M" + x1 + "," + (a.y + H) + " C" + x1 + "," + (y + 40) + " " + x2 + "," + (y + 40) + " " + x2 + "," + (b.y + H); }
    svg += '<path d="' + d + '" fill="none" stroke="#b9c0cd" stroke-width="' + w.toFixed(1) + '" marker-end="url(#ah)"' + (isBack ? ' stroke-dasharray="5 4"' : "") + "><title>" + esc(nameOf(e.from)) + " → " + esc(nameOf(e.to)) + ": " + e.count + " times, median " + e.medianSec + " s</title></path>";
  });
  m.nodes.forEach((n) => {
    const p = pos[n.id];
    svg += '<g><rect x="' + p.x + '" y="' + p.y + '" width="' + W + '" height="' + H + '" rx="9" fill="#fff" stroke="' + getComputedStyle(document.documentElement).getPropertyValue("--" + (APPS[n.app] ? n.app : "other")).trim() + '" stroke-width="1.6"/>' +
      '<text x="' + (p.x + 10) + '" y="' + (p.y + 19) + '" font-size="12.5" font-weight="600" fill="#141821">' + esc(nameOf(n.id).slice(0, 24)) + "</text>" +
      '<text x="' + (p.x + 10) + '" y="' + (p.y + 36) + '" font-size="11" fill="#5b6478">' + esc((APPS[n.app] || n.app) + " · " + n.visits + " visits") + "</text><title>" + esc(n.id) + "</title></g>";
  });
  $("map").innerHTML = '<div class="legend">' + Object.keys(APPS).filter((a) => m.nodes.some((n) => n.app === a)).map((a) => '<span><i style="background:' + color(a) + '"></i>' + APPS[a] + "</span>").join("") +
    '<span>dashed: going back to an earlier screen</span></div>' + svg + "</svg>";
}

async function load() {
  const [st, m] = await Promise.all([api("/api/observe"), api("/api/observe/map")]);
  $("mode").innerHTML = (st.testMode ? '<span class="pill test">TEST MODE</span> ' : "") + (st.allowed ? '<span class="pill on">Recording allowed</span>' : '<span class="pill off">Recording off</span>');
  SIGAPP = {}; m.map.nodes.forEach((n) => (SIGAPP[n.id] = n.app));
  const hrs = m.workflows.reduce((a, w) => a + w.hoursPerWeek, 0);
  $("stats").innerHTML = [["Steps recorded (30 days)", m.steps.toLocaleString()], ["People", m.people], ["Repeated workflows", m.workflows.length], ["Hours a week in them", hrs.toFixed(1)]]
    .map(([k, v]) => '<div class="stat"><div class="k">' + k + '</div><div class="v">' + v + "</div></div>").join("");
  const cv = m.coverage || {};
  if (cv.screensNamed != null && (cv.screensNamed < 0.6 || (cv.clicksLabelled != null && cv.clicksLabelled < 0.5)))
    $("stats").insertAdjacentHTML("afterend", '<div class="flag" style="margin-top:12px">Only ' + Math.round(cv.screensNamed * 100) + "% of screens and " + Math.round((cv.clicksLabelled || 0) * 100) +
      "% of clicks could be named. " + (ADMIN ? "Add your system's screen names and button labels under Set-up → Your systems' own words, then download the extension again." : "Ask your admin to add your system's own words.") +
      (cv.unnamedScreens.length ? '<div class="note" style="margin-top:4px">Unnamed: ' + cv.unnamedScreens.slice(0, 5).map(esc).join(" · ") + "</div>" : "") + "</div>");
  $("flows").innerHTML = "<h2>Repeated work, most hours first</h2>" + (m.workflows.length ? m.workflows.map(flowCard).join("") :
    '<div class="card empty">No repeated workflows yet: they show up once the same path has been followed at least 3 times.' +
    (ADMIN && st.testMode ? '<div class="acts" style="justify-content:center"><button class="pri" onclick="demo(this)">Load a made-up recording</button></div>' : "") + "</div>");
  drawMap(m.map);
  if (ADMIN) admin(st);
}

async function val(key, verdict, b) {
  const note = verdict === "no" ? prompt("What's different from how you do it? (optional, no patient details)") || "" : "";
  b.disabled = true;
  try { await api("/api/observe/workflows/" + key + "/validate", { method: "POST", body: JSON.stringify({ verdict, note }) }); load(); } catch (x) { alert(x.message); b.disabled = false; }
}
async function handoff(key, teammate, b) {
  b.disabled = true;
  try { const r = await api("/api/observe/workflows/" + key + "/handoff", { method: "POST", body: JSON.stringify({ teammate }) });
    $("h-" + key).textContent = "Done. " + r.openProposals + " fixes are waiting in Agent review."; setTimeout(load, 1200);
  } catch (x) { alert(x.message); b.disabled = false; }
}
async function demo(b) { b.disabled = true; b.textContent = "Loading…"; try { await api("/api/observe/demo", { method: "POST" }); load(); } catch (x) { alert(x.message); b.disabled = false; } }

function admin(st) {
  const s = st.settings;
  const sites = (s.domains || []).map((d, i) => '<tr><td><input value="' + esc(d.host) + '" data-host="' + i + '" style="width:100%"></td><td><select data-app="' + i + '">' +
    Object.keys(APPS).map((a) => '<option value="' + a + '"' + (a === d.app ? " selected" : "") + ">" + APPS[a] + "</option>").join("") + '</select></td></tr>').join("");
  const staff = (st.staff || []).map((p) => "<tr><td>" + esc(p.name) + "</td><td>" + esc(p.consentDate) + "</td><td>" + (p.revoked ? '<span class="pill off">withdrawn</span>' :
    '<button onclick="code(' + p.id + ',this)">Pairing code</button> <button class="danger" onclick="revoke(' + p.id + ')">Withdraw + delete</button>') + '</td><td><span id="c-' + p.id + '"></span></td></tr>').join("");
  const devs = (st.devices || []).map((d) => "<tr><td>Browser " + d.id + "</td><td>" + ((st.staff || []).find((p) => p.id === d.staff) || {}).name + "</td><td>" + (d.lastSeen ? d.lastSeen.slice(0, 16).replace("T", " ") : "never") + "</td><td>" +
    (d.revoked ? '<span class="pill off">revoked</span>' : '<button class="danger" onclick="revDev(' + d.id + ')">Revoke</button>') + "</td></tr>").join("");
  $("admin").innerHTML = '<h2>Set-up <span class="note">admins only</span></h2><div class="grid2"><div class="card"><b>Sites it records on</b><p class="note">One host each (no wildcards). Nothing else can be recorded.</p>' +
    "<table><tr><th>Host</th><th>System</th></tr>" + sites + '<tr><td><input id="nh" placeholder="ehr.example.com" style="width:100%"></td><td><select id="na">' + Object.keys(APPS).map((a) => '<option value="' + a + '">' + APPS[a] + "</option>").join("") + "</select></td></tr></table>" +
    '<div class="acts"><label><input type="checkbox" id="en"' + (s.enabled ? " checked" : "") + '> Recording allowed</label> From <input type="date" id="ws" value="' + esc(s.window_start || "") + '"> to <input type="date" id="we" value="' + esc(s.window_end || "") + '"></div>' +
    '<div class="acts">Keep steps <input type="number" id="rd" min="7" max="90" value="' + s.retention_days + '" style="width:64px"> days · Staff cost $<input type="number" id="hc" value="' + s.hourly_cost + '" style="width:70px">/hour</div>' +
    '<details style="margin-top:10px"><summary>Your systems\' own words</summary><p class="note">Screen names, button labels and URL path words your EHR uses, one per line. Only listed words are ever kept; anything else is dropped in the browser. No patient names or numbers.</p>' +
    '<div class="grid2"><label class="note">Screen names<textarea id="wsc" rows="4" style="width:100%">' + esc((s.screens || []).join("\n")) + '</textarea></label>' +
    '<label class="note">Button and field labels<textarea id="wlb" rows="4" style="width:100%">' + esc((s.labels || []).join("\n")) + '</textarea></label></div>' +
    '<label class="note">URL path words<textarea id="wrt" rows="2" style="width:100%">' + esc((s.route_words || []).join("\n")) + '</textarea></label>' +
    '<label class="note"><input type="checkbox" id="sf"' + (s.screen_frame === "any" ? " checked" : "") + '> This system is built from frames (the screen people work in sits inside another page)</label>' +
    '<p class="note">After changing these, download the extension again: each browser needs the new build.</p></details>' +
    '<div class="acts"><button class="pri" onclick="saveS(this)">Save</button><a href="/api/observe/extension.zip">Download this clinic\'s extension</a><span class="msg" id="smsg"></span></div></div>' +
    '<div class="card"><b>People who agreed to be observed</b><p class="note">Record the date they signed your written consent. Each person pairs their own browser with a one-time code.</p><table><tr><th>Name</th><th>Signed</th><th></th><th></th></tr>' + staff + "</table>" +
    '<div class="acts"><input id="pn" placeholder="Name"> <input type="date" id="pd"> <button onclick="addP(this)">Add</button></div>' +
    (devs ? '<p class="note" style="margin-top:14px">Paired browsers</p><table>' + devs + "</table>" : "") +
    (st.testMode ? '<div style="margin-top:16px"><b>Leak check</b> <span class="note">test mode only</span><p class="note">Paste a test system\'s made-up patient names, MRNs, member IDs and dates, one per line. Every stored step is searched for them; nothing you paste is kept.</p>' +
      '<textarea id="lk" rows="4" style="width:100%"></textarea><div class="acts"><button onclick="leak(this)">Search stored steps</button><span class="msg" id="lkm"></span></div></div>' : "") +
    '<div class="acts" style="margin-top:16px"><button class="danger" onclick="wipe()">Delete every recorded step</button><span class="note">' + st.steps + " steps stored · older than " + s.retention_days + " days are deleted daily</span></div></div></div>";
}
const words = (id) => $(id).value.split(/\n|,/).map((w) => w.trim().toLowerCase()).filter(Boolean);
async function saveS(b) {
  const doms = [...document.querySelectorAll("[data-host]")].map((el) => ({ host: el.value.trim(), app: document.querySelector('[data-app="' + el.dataset.host + '"]').value })).filter((d) => d.host);
  if ($("nh").value.trim()) doms.push({ host: $("nh").value.trim(), app: $("na").value });
  b.disabled = true;
  try { await api("/api/observe/settings", { method: "PUT", body: JSON.stringify({ domains: doms, enabled: $("en").checked, window_start: $("ws").value, window_end: $("we").value,
      retention_days: +$("rd").value, hourly_cost: +$("hc").value, screen_frame: $("sf").checked ? "any" : "top",
      screens: words("wsc"), labels: words("wlb"), route_words: words("wrt") }) }); $("smsg").textContent = "Saved."; load(); } catch (x) { $("smsg").textContent = x.message; } b.disabled = false;
}
async function addP(b) { b.disabled = true; try { await api("/api/observe/staff", { method: "POST", body: JSON.stringify({ name: $("pn").value, consentDate: $("pd").value }) }); load(); } catch (x) { alert(x.message); } b.disabled = false; }
async function code(id, b) { try { const r = await api("/api/observe/staff/" + id + "/pair", { method: "POST" }); $("c-" + id).innerHTML = '<span class="code">' + esc(r.code) + '</span> <span class="note">works once, for ' + r.expiresInHours + " hours</span>"; } catch (x) { alert(x.message); } }
async function revoke(id) { if (!confirm("Withdraw this person: their browsers stop recording and every step they recorded is deleted. Continue?")) return; await api("/api/observe/staff/" + id, { method: "DELETE" }); load(); }
async function revDev(id) { await api("/api/observe/devices/" + id, { method: "DELETE" }); load(); }
async function leak(b) {
  b.disabled = true;
  try { const r = await api("/api/observe/leak-check", { method: "POST", body: JSON.stringify({ terms: $("lk").value.split("\n") }) });
    const f = Object.keys(r.found);
    $("lkm").innerHTML = f.length ? '<b style="color:#b42318">Found ' + f.length + " of " + r.terms + " in " + r.steps + " steps: " + f.map(esc).join(", ") + "</b>" : '<span class="done">None of ' + r.terms + " found in " + r.steps + " stored steps.</span>";
  } catch (x) { $("lkm").textContent = x.message; } b.disabled = false;
}
async function wipe() { if (prompt('This deletes every recorded step for your clinic. Type DELETE to confirm.') !== "DELETE") return; await api("/api/observe/data", { method: "DELETE", body: JSON.stringify({ confirm: "DELETE" }) }); load(); }
load().catch((x) => { $("flows").innerHTML = '<div class="card empty">' + esc(x.message) + "</div>"; });
</script></body></html>"""
