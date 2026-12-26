"use strict";
// Althais Observer service worker: enrollment state, which sites to observe, the event queue, tab and idle events, and
// the toolbar badge that always shows whether observation is on.
importScripts("redact.js");
var Bg;
(function (Bg) {
    const R = globalThis.AlthaisRedact;
    const VERSION = chrome.runtime.getManifest().version;
    const MAX_QUEUE = 5000, BATCH = 200, SESSION_GAP = 30 * 60 * 1000;
    const get = () => chrome.storage.local.get(null);
    const set = (s) => chrome.storage.local.set(s);
    // ── server calls ──────────────────────────────────────────────────────────────────────────────────────────────
    async function call(path, init = {}) {
        const s = await get();
        if (!s.server)
            throw new Error("not enrolled");
        const r = await fetch(s.server + path, { ...init, headers: { "content-type": "application/json", ...(s.token ? { authorization: "Bearer " + s.token } : {}), ...(init.headers || {}) } });
        let body = {};
        try {
            body = await r.json();
        }
        catch (e) { }
        if (r.status === 401 && s.token)
            await forget("Your enrollment was revoked. Ask your administrator for a new enrollment key.");
        return { status: r.status, body };
    }
    async function forget(reason) {
        await chrome.storage.local.remove(["token", "state", "queue", "session"]);
        await set({ last_error: reason });
        await sync();
    }
    async function enroll(server, key) {
        await set({ server: server.replace(/\/+$/, ""), last_error: "" });
        try {
            const r = await call("/api/observe/enroll", { method: "POST", body: JSON.stringify({ key, consent: true, client: "browser", version: VERSION }) });
            if (r.status !== 200)
                return { ok: false, error: r.body.error || `Enrollment failed (${r.status}).` };
            const { token, ...state } = r.body;
            await set({ token, state });
            await sync();
            return { ok: true };
        }
        catch (e) {
            return { ok: false, error: "Couldn't reach Althais at " + server + "." };
        }
    }
    Bg.enroll = enroll;
    async function refresh() {
        const s = await get();
        if (!s.token)
            return sync();
        try {
            const r = await call("/api/observe/state");
            if (r.status === 200)
                await set({ state: r.body, last_error: "" });
        }
        catch (e) {
            await set({ last_error: "Couldn't reach Althais; will retry." });
        }
        // Recording requests: tasks Althais found worth automating, asked of this person's role (healthcare clinics only;
        // anything else answers 404 and there are simply none).
        try {
            const q = await call("/api/program/record-requests");
            await chrome.storage.local.set({ requests: q.status === 200 ? (q.body.requests || []) : [] });
        }
        catch (e) { /* keep the last list */ }
        await sync();
    }
    Bg.refresh = refresh;
    async function control(action) {
        const r = await call("/api/observe/self/" + action, { method: "POST" });
        if (r.status === 200)
            await set({ state: r.body });
        if (action === "leave")
            await forget("You left observation. Nothing more is collected from this browser.");
        else
            await sync();
        return r;
    }
    Bg.control = control;
    // ── what to observe: content scripts only on approved sites this browser has been granted ──────────────────────
    async function granted(st) {
        const sites = (st || (await get()).state)?.policy.sites || [];
        return Promise.all(sites.map(async (x) => ({ ...x, granted: await chrome.permissions.contains({ origins: R.origins(x.match) }) })));
    }
    Bg.granted = granted;
    async function sync() {
        const s = await get();
        const st = s.token ? s.state : undefined;
        const want = st && st.observing ? (await granted(st)).filter((x) => x.granted).map((x) => R.pattern(x.match)) : [];
        const have = await chrome.scripting.getRegisteredContentScripts({ ids: ["observer"] });
        // Frames too: EHRs such as athenaOne draw their screens in frames. Chrome injects only into frames whose own address
        // matches an approved site, so a third-party frame inside an approved page is never observed.
        const same = have.length && have[0].allFrames && JSON.stringify([...(have[0].matches || [])].sort()) === JSON.stringify([...want].sort());
        if (!same) {
            if (have.length)
                await chrome.scripting.unregisterContentScripts({ ids: ["observer"] });
            if (want.length)
                await chrome.scripting.registerContentScripts([{ id: "observer", matches: want, js: ["redact.js", "content.js"], runAt: "document_idle", persistAcrossSessions: true, allFrames: true }]);
        }
        // The agent's page script: on approved, permitted sites, only while the person has agents turned on (not tied to
        // observation: doing approved work and watching work are separate choices). Top frame only.
        const { agent_on } = (await chrome.storage.local.get("agent_on"));
        const wantAgent = s.token && st && agent_on ? (await granted(st)).filter((x) => x.granted).map((x) => R.pattern(x.match)) : [];
        const haveAgent = await chrome.scripting.getRegisteredContentScripts({ ids: ["agent"] });
        if (JSON.stringify([...((haveAgent[0] && haveAgent[0].matches) || [])].sort()) !== JSON.stringify([...wantAgent].sort())) {
            if (haveAgent.length)
                await chrome.scripting.unregisterContentScripts({ ids: ["agent"] });
            if (wantAgent.length)
                await chrome.scripting.registerContentScripts([{ id: "agent", matches: wantAgent, js: ["agent.js"], runAt: "document_idle", persistAcrossSessions: true, allFrames: false }]);
        }
        if (st)
            chrome.idle.setDetectionInterval(Math.max(15, st.policy.idle_seconds || 60));
        const tabs = await chrome.tabs.query({});
        for (const t of tabs) {
            if (t.id != null)
                chrome.tabs.sendMessage(t.id, { t: "state", state: st || null }).catch(() => { });
        }
        await badgeAll();
    }
    // ── badge: ON (observing this tab), II (paused), nothing otherwise ─────────────────────────────────────────────
    async function badge(tabId, url) {
        const s = await get();
        const st = s.token ? s.state : undefined;
        let text = "", color = "#5b6573", title = "Althais Observer: not enrolled";
        if (st) {
            const site = url ? R.siteFor(st.policy.sites, url) : null;
            if (!st.observing) {
                text = st.org_status === "terminated" ? "" : "II";
                title = "Althais Observer: paused";
            }
            else if (site) {
                text = "ON";
                color = "#1a7f37";
                title = `Althais Observer: observing ${site.app}`;
            }
            else
                title = "Althais Observer: on, but not observing this site";
        }
        await chrome.action.setBadgeText({ tabId, text });
        await chrome.action.setBadgeBackgroundColor({ tabId, color });
        await chrome.action.setTitle({ tabId, title });
    }
    async function badgeAll() {
        for (const t of await chrome.tabs.query({}))
            if (t.id != null)
                await badge(t.id, t.url).catch(() => { });
    }
    // ── queue: persisted, batched, retried with backoff; the server dedupes by event_id ────────────────────────────
    async function session() {
        const s = await get(), now = Date.now();
        let ses = s.session;
        if (!ses || now - ses.last > SESSION_GAP)
            ses = { id: crypto.randomUUID(), last: now };
        ses.last = now;
        await set({ session: ses });
        return ses.id;
    }
    let q = Promise.resolve(); // serialize queue writes
    function enqueue(ev) {
        q = q.then(async () => {
            const s = await get();
            if (!s.token || !s.state?.observing)
                return;
            if (!R.siteFor(s.state.policy.sites, String(ev.url || "")))
                return;
            ev.session_id = await session();
            const { queue = [] } = (await chrome.storage.local.get("queue"));
            queue.push(ev);
            const over = queue.length - MAX_QUEUE;
            if (over > 0) {
                queue.splice(0, over);
                await set({ dropped: (s.dropped || 0) + over });
            }
            await chrome.storage.local.set({ queue });
            if (queue.length >= 25)
                flushSoon(2000);
        });
        flushSoon(8000);
    }
    Bg.enqueue = enqueue;
    let timer = 0;
    function flushSoon(ms) { clearTimeout(timer); timer = setTimeout(() => { flush(); }, ms); }
    let flushing = false;
    async function flush() {
        if (flushing)
            return;
        flushing = true;
        try {
            await q;
            const s = await get();
            if (!s.token || (s.next_try && Date.now() < s.next_try))
                return;
            const { queue = [] } = (await chrome.storage.local.get("queue"));
            if (!queue.length)
                return;
            const batch = queue.slice(0, BATCH);
            let r;
            try {
                r = await call("/api/observe/events", { method: "POST", body: JSON.stringify({ events: batch }) });
            }
            catch (e) {
                r = { status: 0, body: {} };
            }
            if (r.status === 200) {
                const sent = new Set(batch.map((x) => x.event_id));
                const { queue: now = [] } = (await chrome.storage.local.get("queue"));
                await chrome.storage.local.set({ queue: now.filter((x) => !sent.has(x.event_id)) });
                const changed = JSON.stringify(r.body.state) !== JSON.stringify(s.state);
                await set({ backoff: 0, next_try: 0, last_sent: Date.now(), last_error: "", state: r.body.state });
                if (changed)
                    await sync();
                if (now.length > batch.length)
                    flushSoon(1000);
            }
            else if (r.status !== 401) {
                const backoff = Math.min((s.backoff || 5) * 2, 600);
                await set({ backoff, next_try: Date.now() + backoff * 1000, last_error: r.status === 0 ? "Offline; events are kept and sent later." : `Althais answered ${r.status}; retrying.` });
            }
        }
        finally {
            flushing = false;
        }
    }
    Bg.flush = flush;
    // ── tabs and idle ──────────────────────────────────────────────────────────────────────────────────────────────
    let active = null;
    async function tabEvent(action, url, extra = {}) {
        const pol = (await get()).state?.policy; // the same address rules as the page script
        enqueue({ event_id: crypto.randomUUID(), ts: new Date().toISOString(), action, url: R.cleanUrl(url, !!(pol && pol.healthcare_mode), pol ? R.siteFor(pol.sites, url) : null), source: "browser", ...extra });
    }
    async function activated(tabId, url) {
        const s = await get();
        const sites = s.state?.policy.sites || [];
        const fromSite = active ? R.siteFor(sites, active.url) : null;
        if (active && fromSite && s.state?.policy.capture.tabs)
            await tabEvent("tab_leave", active.url, { duration_ms: Date.now() - active.at });
        if (url && R.siteFor(sites, url) && s.state?.policy.capture.tabs)
            await tabEvent("tab_activate", url, { meta: { from_app: fromSite ? fromSite.app : "other" } });
        active = url ? { tabId, url, at: Date.now() } : null;
        badge(tabId, url).catch(() => { });
    }
    chrome.tabs.onActivated.addListener(async ({ tabId }) => { const t = await chrome.tabs.get(tabId).catch(() => null); activated(tabId, t?.url); });
    chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
        if (info.url || info.status === "complete") {
            badge(tabId, tab.url).catch(() => { });
            if (tab.active && active?.tabId === tabId && tab.url)
                active.url = tab.url;
        }
    });
    chrome.windows.onFocusChanged.addListener(async (wid) => {
        if (wid === chrome.windows.WINDOW_ID_NONE)
            return activated(-1, undefined);
        const [t] = await chrome.tabs.query({ active: true, windowId: wid });
        if (t && t.id != null)
            activated(t.id, t.url);
    });
    let idleSince = 0;
    chrome.idle.onStateChanged.addListener(async (st) => {
        const s = await get();
        if (!s.state?.policy.capture.idle || !active)
            return;
        if (st !== "active" && !idleSince) {
            idleSince = Date.now();
            await tabEvent("idle_start", active.url);
        }
        else if (st === "active" && idleSince) {
            await tabEvent("idle_end", active.url, { duration_ms: Date.now() - idleSince });
            idleSince = 0;
        }
    });
    let run = null, agentTabId = 0, polling = false;
    const PACE = 900; // ms between steps: a person watching can follow along
    const fillIn = (t, p) => String(t || "").replace(/\{(\$?\w+)\}/g, (_m, k) => p[k] ?? "");
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const bannerFor = (r, text, state = "running") => ({ state, title: `${/:/.test(r.job.visit) ? r.job.visit + " appointment" : "Visit " + r.job.visit} · ${r.job.workflow.name}`, text, note: `Approved by ${r.job.approved_by} · read-back on every field · stops on anything unexpected` });
    async function report(r, body) {
        try {
            await call(`/api/program/ehr-jobs/${r.job.id}/progress`, { method: "POST", body: JSON.stringify(body) });
        }
        catch (e) { /* the job stays running; the server shows it */ }
    }
    async function agentPoll() {
        const { agent_on } = (await chrome.storage.local.get("agent_on"));
        if (!agent_on || run || polling)
            return;
        polling = true;
        try {
            const r = await call("/api/program/ehr-jobs/next");
            if (r.status === 200 && r.body.job)
                await startJob(r.body.job);
        }
        catch (e) { /* offline: try again next time */ }
        polling = false;
    }
    async function startJob(job) {
        let tab = null;
        if (agentTabId) {
            try {
                tab = await chrome.tabs.get(agentTabId);
            }
            catch (e) {
                tab = null;
            }
        }
        if (!tab) {
            tab = await chrome.tabs.create({ url: "about:blank", active: true });
            agentTabId = tab.id || 0;
        }
        else
            await chrome.tabs.update(agentTabId, { active: true });
        run = { job, tabId: agentTabId, i: 0, waiting: false, gotoPending: false, expectPath: "", deadline: 0, banner: null, vars: {} };
        await advance();
    }
    async function stopRun(r, why) {
        r.banner = bannerFor(r, `Stopped and handed to a person: ${why}`, "stopped");
        chrome.tabs.sendMessage(r.tabId, { t: "agent_banner", banner: r.banner }, { frameId: 0 }).catch(() => { });
        await report(r, { final: true, status: "stopped", escalation: why });
        run = null;
        setTimeout(agentPoll, 6000);
    }
    async function finishRun(r) {
        const p = r.job.params;
        r.banner = bannerFor(r, "Done: " + (r.job.workflow.done || `modifier ${p.modifier} is on the ${p.em_code} line, saved and checked.`), "done");
        chrome.tabs.sendMessage(r.tabId, { t: "agent_banner", banner: r.banner }, { frameId: 0 }).catch(() => { });
        await report(r, { final: true, status: "done" });
        run = null;
        setTimeout(agentPoll, 4000);
    }
    async function advance() {
        while (run) {
            const r = run, steps = r.job.workflow.steps, p = r.job.params;
            if (r.i >= steps.length)
                return finishRun(r);
            const st = { ...steps[r.i] };
            for (const k of ["path", "row", "say"])
                if (st[k])
                    st[k] = fillIn(st[k], p);
            // Values read from a page earlier in this job ({$name}) only ever go into a field: not the address, the banner or a report.
            if (st.value) {
                const mine = { today: new Date().toLocaleDateString("en-US"), ...p };
                for (const k of Object.keys(r.vars))
                    mine["$" + k] = r.vars[k];
                st.value = fillIn(st.value === "{note}" ? r.job.workflow.note : st.value, mine);
            }
            r.banner = bannerFor(r, `Step ${st.n} of ${steps.length}: ${st.say}`);
            if (st.action === "goto") {
                const root = st.site === "portal" ? r.job.portal : r.job.base, url = root + st.path;
                if (!root || !url.startsWith(root + "/"))
                    return stopRun(r, "A step pointed outside the EHR.");
                Object.assign(r, { waiting: true, gotoPending: true, expectPath: new URL(url).pathname, deadline: Date.now() + 25000 });
                await chrome.tabs.update(r.tabId, { url });
                setTimeout(() => { if (run === r && r.waiting && Date.now() >= r.deadline)
                    stopRun(r, "The EHR page didn't finish loading."); }, 25500);
                return;
            }
            await sleep(PACE);
            let res;
            try {
                res = await chrome.tabs.sendMessage(r.tabId, { t: "agent_do", step: st, banner: r.banner }, { frameId: 0 });
            }
            catch (e) {
                res = { ok: false, outcome: "stopped_error", why: "The agent couldn't reach the page (is this site approved in the extension?)." };
            }
            res = res || { ok: false, outcome: "stopped_error", why: "No answer from the page." };
            await report(r, { step: st.n, outcome: res.outcome });
            if (!res.ok)
                return stopRun(r, res.why || "Something on the page wasn't as expected.");
            if (st.save)
                r.vars[st.save] = String(res.value || "");
            r.i++;
            if (res.navigates) {
                Object.assign(r, { waiting: true, gotoPending: false, expectPath: "", deadline: Date.now() + 25000 });
                setTimeout(() => { if (run === r && r.waiting && Date.now() >= r.deadline)
                    stopRun(r, "The EHR didn't answer after saving."); }, 25500);
                return;
            }
        }
    }
    async function agentReady(path, tabId) {
        const r = run;
        if (!r || tabId !== r.tabId || !r.waiting)
            return r && tabId === r.tabId ? r.banner : null;
        if (r.expectPath && path !== r.expectPath) {
            const login = /login/i.test(path);
            stopRun(r, login ? "OpenEMR asked to sign in. Sign in in this browser, then approve the visit again." : `Expected ${r.expectPath}, but the page was ${path}.`);
            return r.banner;
        }
        r.waiting = false;
        if (r.gotoPending) {
            r.gotoPending = false;
            await report(r, { step: r.job.workflow.steps[r.i].n, outcome: "opened" });
            r.i++;
        }
        setTimeout(advance, 200);
        return r.banner;
    }
    setInterval(agentPoll, 4000);
    // ── messages from the content script, popup and options page ───────────────────────────────────────────────────
    chrome.runtime.onMessage.addListener((msg, sender, reply) => {
        (async () => {
            const s = await get();
            if (msg.t === "hello")
                return reply(s.token ? { ...(s.state || {}), agent_tab: !!(run && sender.tab && sender.tab.id === run.tabId) } : null);
            if (msg.t === "agent_ready" && sender.tab && sender.frameId === 0)
                return reply(await agentReady(msg.path, sender.tab.id || 0));
            if (msg.t === "agent_state") {
                const { agent_on } = (await chrome.storage.local.get("agent_on"));
                return reply({ on: !!agent_on, running: run ? { visit: run.job.visit, step: run.i, steps: run.job.workflow.steps.length } : null });
            }
            if (msg.t === "agent_toggle") {
                await chrome.storage.local.set({ agent_on: !!msg.on });
                await sync();
                if (msg.on)
                    agentPoll();
                return reply(true);
            }
            if (msg.t === "agent_poll") {
                await agentPoll();
                return reply(true);
            }
            if (msg.t === "ev" && sender.tab) {
                enqueue(msg.ev);
                return reply(true);
            }
            if (msg.t === "enroll")
                return reply(await enroll(msg.server, msg.key));
            if (msg.t === "control") {
                const r = await control(msg.action);
                return reply({ ok: r.status === 200, error: r.body.error });
            }
            if (msg.t === "refresh") {
                await refresh();
                return reply(true);
            }
            if (msg.t === "granted") {
                await sync();
                return reply(true);
            }
            if (msg.t === "status") {
                const { queue = [] } = (await chrome.storage.local.get("queue"));
                return reply({ enrolled: !!s.token, server: s.server, state: s.state || null, sites: s.token ? await granted() : [], queued: queue.length,
                    dropped: s.dropped || 0, last_sent: s.last_sent || 0, last_error: s.last_error || "" });
            }
            if (msg.t === "flush") {
                await flush();
                return reply(true);
            }
            // "Record this task": steps are kept here until the employee stops, then sent once (templates only, no values)
            if (msg.t === "requests") {
                const { requests = [] } = (await chrome.storage.local.get("requests"));
                return reply(requests);
            }
            if (msg.t === "me") {
                const r = await call("/api/program/me");
                return reply(r.status === 200 ? r.body : { error: r.body.error || "Not available." });
            }
            if (msg.t === "rec_state") {
                const { rec } = (await chrome.storage.local.get("rec"));
                return reply({ on: !!(rec && rec.on), steps: rec ? rec.steps.length : 0, request_id: rec ? rec.request_id || 0 : 0 });
            }
            if (msg.t === "rec_start") {
                const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
                await chrome.storage.local.set({ rec: { on: true, steps: [], host: tab && tab.url ? new URL(tab.url).hostname : "", request_id: msg.request_id || 0 } });
                if (tab && tab.id)
                    chrome.tabs.sendMessage(tab.id, { t: "rec", on: true }).catch(() => { });
                return reply(true);
            }
            if (msg.t === "rec_step" && sender.tab) {
                const { rec } = (await chrome.storage.local.get("rec"));
                if (rec && rec.on && rec.steps.length < 60) {
                    rec.steps.push(msg.step);
                    await chrome.storage.local.set({ rec });
                }
                return reply(true);
            }
            if (msg.t === "rec_stop") {
                const { rec } = (await chrome.storage.local.get("rec"));
                await chrome.storage.local.remove("rec");
                const tabs = await chrome.tabs.query({});
                for (const t of tabs)
                    if (t.id)
                        chrome.tabs.sendMessage(t.id, { t: "rec", on: false }).catch(() => { });
                if (!msg.name || !rec || !rec.steps.length)
                    return reply({ ok: false, error: "Nothing was recorded." });
                const r = await call("/api/program/recordings", { method: "POST", body: JSON.stringify({ name: msg.name, host: rec.host, steps: rec.steps, request_id: rec.request_id || 0 }) });
                if (r.status === 200 && rec.request_id) {
                    const { requests = [] } = (await chrome.storage.local.get("requests"));
                    await chrome.storage.local.set({ requests: requests.filter((x) => x.id !== rec.request_id) });
                }
                return reply({ ok: r.status === 200, error: r.body.error, steps: rec.steps.length });
            }
            reply(null);
        })();
        return true;
    });
    chrome.alarms.create("state", { periodInMinutes: 5 });
    chrome.alarms.create("flush", { periodInMinutes: 0.5 });
    chrome.alarms.onAlarm.addListener((a) => { if (a.name === "state")
        refresh();
    else
        flush(); });
    chrome.runtime.onStartup.addListener(() => { refresh(); });
    chrome.runtime.onInstalled.addListener((d) => { if (d.reason === "install")
        chrome.runtime.openOptionsPage(); refresh(); });
    chrome.permissions.onAdded.addListener(() => { sync(); });
    chrome.permissions.onRemoved.addListener(() => { sync(); });
})(Bg || (Bg = {}));
