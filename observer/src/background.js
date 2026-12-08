// Althais Workflow Observer: the background worker.
// - Holds the switch: recording is off until the person reads the notice, agrees and turns it on, and it stays scoped to
//   the clinic's allowlisted sites and observation window.
// - Checks every event again (sanitize.js problem()) and drops anything that isn't exactly the schema.
// - Batches events in memory (chrome.storage.session: never written to disk) and sends them every 30 seconds, or at 200,
//   to Althais with this device's token.
// - Shows "REC" on each tab it is recording.
importScripts("sanitize.js");
const S = self.AlthaisObserve;

const MAX_BATCH = 200, MAX_QUEUE = 2000, IDLE_MS = 10 * 60 * 1000;
const local = (k) => new Promise((r) => chrome.storage.local.get(k, r));
const setLocal = (o) => new Promise((r) => chrome.storage.local.set(o, r));
const sess = (k) => new Promise((r) => chrome.storage.session.get(k, r));
const setSess = (o) => new Promise((r) => chrome.storage.session.set(o, r));
const hex = (n) => Array.from(crypto.getRandomValues(new Uint8Array(n)), (b) => b.toString(16).padStart(2, "0")).join("");

// One change to the queue at a time: events and sends never read and write it over each other.
let chain = Promise.resolve();
const serial = (fn) => (chain = chain.then(fn, fn));

let policyCache = null;
// The policy baked into this clinic's build (policy.json), narrowed by Chrome's managed storage if the clinic's IT set one.
// Managed storage can narrow the sites and window, never widen them: the manifest only matches the baked sites anyway.
async function policy() {
  if (policyCache) return policyCache;
  let baked = {};
  try { baked = await (await fetch(chrome.runtime.getURL("policy.json"))).json(); } catch (e) {}
  let managed = {};
  try { managed = await new Promise((r) => chrome.storage.managed.get(null, (x) => { void chrome.runtime.lastError; r(x || {}); })); } catch (e) {}
  const p = Object.assign({}, baked);
  for (const k of ["server", "window_start", "window_end"]) if (managed[k]) p[k] = managed[k];
  if (Array.isArray(managed.domains)) {
    const keep = new Set(managed.domains.map((d) => String(d.host || d).toLowerCase()));
    p.domains = (baked.domains || []).filter((d) => keep.has(d.host));
  }
  if (managed.recording_disabled === true) p.recording_disabled = true;
  // What Althais says now (GET /api/observe/policy, fetched every 5 minutes): the clinic can switch observation off, end
  // it, or drop sites. Like managed storage, it only narrows.
  const { server: live = null } = await sess(["server"]);
  if (live) {
    if (live.recording_allowed === false) p.recording_disabled = true;
    if (Array.isArray(live.domains)) { const keep = new Set(live.domains); p.domains = (p.domains || []).filter((d) => keep.has(d.host)); }
    if (live.window_start) p.window_start = live.window_start;
    if (live.window_end) p.window_end = live.window_end;
  }
  policyCache = p;
  return p;
}

async function refreshPolicy() {
  const { token = "" } = await local(["token"]);
  policyCache = null;
  const base = await policy();
  if (!token || !base.server) return;
  try {
    const r = await fetch(String(base.server).replace(/\/$/, "") + "/api/observe/policy", { headers: { Authorization: "Bearer " + token }, credentials: "omit", cache: "no-store" });
    if (r.status === 401) { await setLocal({ token: "", recording: false }); await setSess({ server: null }); }
    else if (r.ok) await setSess({ server: await r.json() });
  } catch (e) {}
  policyCache = null;
  await broadcast();
}
chrome.storage.onChanged.addListener((_c, area) => { if (area === "managed") policyCache = null; });

function inWindow(p, now = new Date()) {
  const day = now.toISOString().slice(0, 10);
  if (p.window_start && day < p.window_start) return false;
  if (p.window_end && day > p.window_end) return false;
  return true;
}

async function status() {
  const p = await policy();
  const { recording = false, consentAt = "", token = "" } = await local(["recording", "consentAt", "token"]);
  const { queue = [], sent = 0, dropped = 0, lastSend = "" } = await sess(["queue", "sent", "dropped", "lastSend"]);
  const active = inWindow(p) && !p.recording_disabled;
  return { recording: !!recording && !!consentAt && active, consentAt, active, windowStart: p.window_start || "", windowEnd: p.window_end || "",
           sites: (p.domains || []).map((d) => ({ host: d.host, app: d.app })), clinic: p.clinic_name || p.clinic_id || "",
           paired: !!token, queued: queue.length, sent, dropped, lastSend };
}

function hostOf(url) { try { return new URL(url).hostname.toLowerCase(); } catch (e) { return ""; } }

async function tabState(url) {
  const p = await policy();
  const st = await status();
  const host = hostOf(url);
  const site = (p.domains || []).find((d) => d.host === host);
  return { t: "state", recording: st.recording, allowed: !!site, policy: { route_words: p.route_words, screens: p.screens, labels: p.labels, screen_frame: p.screen_frame || "top" } };
}

// Tabs this worker has heard from, so a switch change reaches them and their badge.
async function tabsHeard() { const { tabs = [] } = await sess(["tabs"]); return tabs; }
async function rememberTab(id) { const t = await tabsHeard(); if (!t.includes(id)) { t.push(id); await setSess({ tabs: t.slice(-200) }); } }

async function badge(tabId, url) {
  const st = await tabState(url);
  const rec = st.recording && st.allowed;
  try {
    await chrome.action.setBadgeText({ tabId, text: rec ? "REC" : "" });
    if (rec) await chrome.action.setBadgeBackgroundColor({ tabId, color: "#c62828" });
  } catch (e) {}
  return st;
}

async function broadcast() {
  for (const id of await tabsHeard()) {
    try {
      const tab = await chrome.tabs.get(id).catch(() => null);
      if (!tab) continue;
      const st = await badge(id, tab.url || "");
      chrome.tabs.sendMessage(id, st).catch(() => {});
    } catch (e) {}
  }
}

async function sessionId(now) {
  const { session_id = "", last_ts = 0 } = await sess(["session_id", "last_ts"]);
  if (session_id && now - last_ts < IDLE_MS) { await setSess({ last_ts: now }); return session_id; }
  const id = hex(16);
  await setSess({ session_id: id, last_ts: now });
  return id;
}

async function userHash() {
  let { user_hash = "" } = await local(["user_hash"]);
  if (!user_hash) { user_hash = hex(16); await setLocal({ user_hash }); }   // a random id for this browser: not derived from the person
  return user_hash;
}

async function record(m, sender) {
  const url = (sender && (sender.url || (sender.tab && sender.tab.url))) || "";
  const st = await tabState(url);
  if (!st.recording || !st.allowed) return;
  const p = await policy();
  const host = hostOf(url);
  const site = (p.domains || []).find((d) => d.host === host);
  if (!site || !String(m.screen_sig || "").startsWith(host + "/")) return;       // a frame may only speak for its own site
  const ev = { clinic_id: String(p.clinic_id || ""), user_hash: await userHash(), session_id: await sessionId(m.ts || Date.now()),
               ts: Number(m.ts) || Date.now(), type: m.type, screen_sig: m.screen_sig, element: m.element, app: site.app };
  const v = S.vocab(p);
  const why = S.problem(ev, v, (p.domains || []).map((d) => d.host));
  const s = await sess(["queue", "dropped"]);
  if (why) { await setSess({ dropped: (s.dropped || 0) + 1 }); return; }
  const queue = (s.queue || []).concat([ev]).slice(-MAX_QUEUE);
  await setSess({ queue });
  if (queue.length >= MAX_BATCH) setTimeout(flush, 0);
}

function flush() { return serial(send); }
async function send() {
  try {
    const p = await policy();
    const { token = "" } = await local(["token"]);
    const { queue = [] } = await sess(["queue"]);
    if (!queue.length || !p.server || !token) return;
    const batch = queue.slice(0, MAX_BATCH);
    const v = S.vocab(p), hosts = (p.domains || []).map((d) => d.host);
    const clean = batch.filter((e) => !S.problem(e, v, hosts));                     // checked again on the way out
    const r = await fetch(String(p.server).replace(/\/$/, "") + "/api/observe/ingest", {
      method: "POST", headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify({ events: clean }), credentials: "omit", cache: "no-store" });
    const left = (await sess(["queue"])).queue || [];
    if (r.ok) {
      const { sent = 0 } = await sess(["sent"]);
      await setSess({ queue: left.slice(batch.length), sent: sent + clean.length, lastSend: new Date().toISOString() });
    } else if (r.status === 401) {                                                 // this browser was revoked
      await setLocal({ token: "", recording: false });
      await setSess({ queue: [] });
      await broadcast();
    } else if (r.status === 403) {                                                 // the clinic switched observation off
      await setSess({ queue: [], server: { recording_allowed: false } });
      policyCache = null;
      await broadcast();
    } else if (r.status === 422 || r.status === 413 || r.status === 400) {         // refused: it never will pass, drop it
      const { dropped = 0 } = await sess(["dropped"]);
      await setSess({ queue: left.slice(batch.length), dropped: dropped + batch.length });
    }
  } catch (e) {}
}

chrome.alarms.create("flush", { periodInMinutes: 0.5 });
chrome.alarms.create("policy", { periodInMinutes: 5 });
chrome.alarms.onAlarm.addListener((a) => { if (a.name === "flush") flush(); if (a.name === "policy") refreshPolicy(); });

chrome.runtime.onMessage.addListener((m, sender, reply) => {
  if (!m || !m.t) return;
  const fromUI = String(sender.url || "").startsWith(chrome.runtime.getURL(""));   // the popup (or its page in a tab)
  if (!fromUI && m.t === "hello" && sender.tab) {
    rememberTab(sender.tab.id).then(() => badge(sender.tab.id, sender.url || sender.tab.url || "")).then(reply);
    return true;
  }
  if (!fromUI && m.t === "event" && sender.tab) { serial(() => record(m, sender)); return; }
  if (!fromUI) return;                                                            // the rest come from the popup only
  if (m.t === "status") { status().then(reply); return true; }
  if (m.t === "consent") { setLocal({ consentAt: new Date().toISOString() }).then(status).then(reply); return true; }
  if (m.t === "recording") {
    (async () => {
      const { consentAt = "" } = await local(["consentAt"]);
      await setLocal({ recording: !!m.on && !!consentAt });
      await setSess({ session_id: "" });                                          // a new session after every switch
      if (!m.on) await flush();
      await broadcast();
      reply(await status());
    })();
    return true;
  }
  if (m.t === "pair") {                                                           // a one-time code from the clinic's admin
    (async () => {
      const p = await policy();
      let error = "";
      if (m.code) {
        try {
          const r = await fetch(String(p.server).replace(/\/$/, "") + "/api/observe/pair", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ code: String(m.code).trim().slice(0, 40) }), credentials: "omit", cache: "no-store" });
          const j = await r.json().catch(() => ({}));
          if (r.ok && j.token) await setLocal({ token: j.token }); else error = j.error || "That code didn't work.";
        } catch (e) { error = "Couldn't reach Althais."; }
      } else if (m.token) await setLocal({ token: String(m.token).slice(0, 200) });  // tests only: a token handed in directly
      await refreshPolicy();
      reply(Object.assign(await status(), { error }));
    })();
    return true;
  }
  if (m.t === "flush") { flush().then(status).then(reply); return true; }
});

chrome.runtime.onInstalled.addListener(() => { userHash(); refreshPolicy(); });
chrome.runtime.onStartup.addListener(refreshPolicy);
