"use strict";
// Toolbar popup: the employee's own view and controls. What's happening on this tab, pause or resume, grant approved sites.
(() => {
    const $ = (id) => document.getElementById(id);
    const R = globalThis.AlthaisRedact;
    const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
    const ask = (m) => chrome.runtime.sendMessage(m);
    async function draw() {
        const s = await ask({ t: "status" });
        const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
        if (!s.enrolled) {
            $("body").innerHTML = `<p class=lead>This browser isn't enrolled.</p>${s.last_error ? `<p class=warn>${esc(s.last_error)}</p>` : ""}
        <p>Your administrator gives you an enrollment key. Nothing is observed until you enroll and agree.</p>
        <button class=primary id=open>Enroll this browser</button>`;
            $("open").onclick = () => chrome.runtime.openOptionsPage();
            return;
        }
        const st = s.state, site = tab && tab.url ? R.siteFor(st.policy.sites, tab.url) : null;
        const rs = await ask({ t: "rec_state" });
        const reqs = await ask({ t: "requests" }) || [];
        const ag = await ask({ t: "agent_state" }) || { on: false };
        const g = site ? s.sites.find((x) => x.match === site.match) : null;
        const missing = s.sites.filter((x) => !x.granted);
        let head;
        if (!st.observing)
            head = `<div class="st paused"><b>Paused</b><span>${st.org_status !== "active" ? "Your organization " + (st.org_status === "terminated" ? "ended observation" : "paused observation") : st.paused_by === "admin" ? "Your administrator paused this browser" : "You paused observation"}. Nothing is collected.</span></div>`;
        else if (site && g && g.granted)
            head = `<div class="st on"><b>Observing ${esc(site.app)}</b><span>${st.policy.capture.labels === false ? "Which screens you use and how long steps take" : "Clicks, field labels and timings"} on this site. Never what you type.</span></div>`;
        else if (site)
            head = `<div class="st off"><b>${esc(site.app)} is approved</b><span>but this browser hasn't allowed it yet.</span></div>`;
        else
            head = `<div class="st off"><b>Not observing this site</b><span>It isn't on your organization's approved list.</span></div>`;
        $("body").innerHTML = head + `
      ${missing.length ? `<button class=primary id=grant>Allow ${missing.length} approved site${missing.length > 1 ? "s" : ""}</button>` : ""}
      <div class=row>${st.observing ? `<button id=pause>Pause observation</button>` : st.paused_by === "employee" && st.org_status === "active" ? `<button class=primary id=resume>Resume</button>` : ""}
      <button id=opts>What's collected</button></div>
      ${st.observing && site && g && g.granted ? (rs.on ? `<div class="st on"><b>Recording a task · ${rs.steps} steps</b><span>Screens, buttons and which fields you fill. Never what you type.</span></div><button class=primary id=recstop>Stop and send</button>`
            : `<button id=recstart>Record this task</button>`) : ""}
      ${!st.agents && !ag.on ? "" : `<div class="st ${ag.on ? "on" : "off"}"><b>${ag.on ? "Althais agents can work in this browser" : "Althais agents are off in this browser"}</b>
        <span>${ag.running ? `Working on visit ${esc(ag.running.visit)}, step ${esc(ag.running.step + 1)} of ${esc(ag.running.steps)}.` : "Only jobs a person approved in Althais, on approved test sites. Every step is checked; anything unexpected stops it."}</span>
        <button id=agtoggle>${ag.on ? "Turn agents off" : "Let agents work here"}</button>${ag.on ? ` <button id=agpoll>Check for approved work</button> <button id=orbtoggle>${ag.orb ? "Hide the orb" : "Show the orb"}</button>` : ""}</div>`}
      ${!rs.on && reqs.length && st.observing ? reqs.slice(0, 3).map((q) => `<div class="st off"><b>Althais asks: record "${esc(q.name)}"</b><span>Next time you do it, press Record and do it as usual. Only the screens and which fields you fill are kept.</span>
        ${site && g && g.granted ? `<button class=primary data-req="${q.id}">Record it now</button>` : ""}</div>`).join("") : ""}
      <p class=meta>Employee id ${esc(st.pid)} · ${s.queued} waiting to send${s.dropped ? ` · ${s.dropped} dropped (queue full)` : ""}${s.last_sent ? ` · last sent ${new Date(s.last_sent).toLocaleTimeString()}` : ""}</p>
      ${s.last_error ? `<p class=warn>${esc(s.last_error)}</p>` : ""}`;
        const on = (id, fn) => { const b = document.getElementById(id); if (b)
            b.onclick = fn; };
        on("pause", async () => { await ask({ t: "control", action: "pause" }); draw(); });
        on("resume", async () => { const r = await ask({ t: "control", action: "resume" }); if (!r.ok)
            alert(r.error); draw(); });
        on("opts", () => chrome.runtime.openOptionsPage());
        on("recstart", async () => { await ask({ t: "rec_start" }); draw(); });
        on("agtoggle", async () => { await ask({ t: "agent_toggle", on: !ag.on }); draw(); });
        on("orbtoggle", async () => { await ask({ t: "float_show", on: !ag.orb }); draw(); });
        on("agpoll", async () => { await ask({ t: "agent_poll" }); draw(); });
        document.querySelectorAll("[data-req]").forEach((b) => { b.onclick = async () => { await ask({ t: "rec_start", request_id: Number(b.dataset.req) }); draw(); }; });
        on("recstop", async () => {
            const asked = reqs.find((q) => q.id === rs.request_id);
            const name = prompt("Name this task (for example: Prior authorization request). No patient details.", asked ? asked.name : "");
            const r = await ask({ t: "rec_stop", name: name || "" });
            alert(r.ok ? `Sent: ${r.steps} steps. An administrator reviews it before Althais can use it.` : (r.error || "Not sent."));
            draw();
        });
        // Chrome closes a popup when its permission prompt opens (and the prompt with it), so ask from the options tab.
        on("grant", () => { chrome.tabs.create({ url: chrome.runtime.getURL("options.html#grant") }); window.close(); });
    }
    ask({ t: "refresh" }).then(draw, draw);
})();
