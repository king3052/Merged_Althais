"use strict";
// Options page: enrollment with explicit consent, the full list of what is and isn't collected, and leaving.
(() => {
    const $ = (id) => document.getElementById(id);
    const R = globalThis.AlthaisRedact;
    const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
    const ask = (m) => chrome.runtime.sendMessage(m);
    const CAP = {
        clicks: "Which buttons and links you click, by their label",
        fields: "Which form fields you use, by their label and type, how many keys you pressed and whether you pasted (never what you typed)",
        forms: "When you start and submit a form, and how long it took",
        navigation: "Which kind of screen you're on, such as “insurance” or “schedule” (no names or record numbers)",
        tabs: "When you switch between approved applications, and how long you stayed",
        clipboard: "That you copied or pasted, and how many characters (never the text)",
        idle: "When you're idle and for how long",
    };
    const NEVER = ["What you type into any field", "Clipboard contents", "Screenshots or screen recordings", "Passwords, payment details, one-time codes or tokens",
        "Anything on a site that isn't on your organization's approved list, or that this browser hasn't allowed", "Anything while observation is paused"];
    function decode(key) {
        try {
            if (!key.startsWith("ALT1."))
                return null;
            const b = key.slice(5).trim().replace(/-/g, "+").replace(/_/g, "/");
            return JSON.parse(atob(b + "=".repeat((4 - (b.length % 4)) % 4)));
        }
        catch (e) {
            return null;
        }
    }
    const PLAIN = {
        clicks: "That you clicked a button or link (not which one)",
        fields: "That you filled in a field, how many keys you pressed and whether you pasted (not which field, and never what you typed)",
    };
    const capList = (cap) => Object.entries(CAP).filter(([k]) => !cap || cap[k]).map(([k, v]) => `<li>${esc((cap && cap.labels === false && PLAIN[k]) || v)}</li>`).join("");
    const never = `<h3>Never collected</h3><ul class=never>${NEVER.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
    async function draw() {
        const s = await ask({ t: "status" });
        if (!s.enrolled) {
            $("main").innerHTML = `<h2>Enroll this browser</h2>
        <p>Althais learns how work actually gets done so it can find and remove repetitive manual steps. Your organization chooses which
        work applications are observed. You can pause observation or leave at any time from the toolbar button.</p>
        ${s.last_error ? `<p class=warn>${esc(s.last_error)}</p>` : ""}
        <label for=key>Enrollment key from your administrator</label><textarea id=key rows=3 placeholder="ALT1.…"></textarea>
        <h3>Collected on approved sites</h3><ul>${capList()}</ul>${never}
        <label class=check><input type=checkbox id=consent> I understand what is collected and agree to be observed on my organization's approved work applications.</label>
        <p><button class=primary id=go>Enroll</button> <span id=msg></span></p>`;
            $("go").onclick = async () => {
                const key = $("key").value.trim(), d = decode(key);
                if (!d || !d.s) {
                    $("msg").textContent = "That isn't a complete enrollment key.";
                    return;
                }
                if (!$("consent").checked) {
                    $("msg").textContent = "Tick the box to agree first.";
                    return;
                }
                const origin = new URL(d.s).origin + "/*";
                if (!(await chrome.permissions.request({ origins: [origin] }))) {
                    $("msg").textContent = "The extension needs permission to reach Althais at " + d.s + ".";
                    return;
                }
                $("msg").textContent = "Enrolling…";
                const r = await ask({ t: "enroll", server: d.s, key });
                if (!r.ok) {
                    $("msg").textContent = r.error;
                    return;
                }
                draw();
            };
            return;
        }
        const st = s.state, missing = s.sites.filter((x) => !x.granted);
        $("main").innerHTML = `<h2>Althais Observer</h2>
      <p>Enrolled with <b>${esc(s.server)}</b> as employee <b>${esc(st.pid)}</b>. Observation is <b>${st.observing ? "on" : "paused"}</b>${st.policy.healthcare_mode ? " (healthcare mode: stricter redaction)" : ""}.</p>
      <h3>Approved applications</h3>
      ${s.sites.length ? `<table><tr><th>Application</th><th>Address</th><th>This browser</th></tr>${s.sites.map((x) => `<tr><td>${esc(x.app)}</td><td>${esc(x.match)}</td><td>${x.granted ? "Allowed" : "Not allowed yet"}</td></tr>`).join("")}</table>` : `<p class=meta>Your administrator hasn't approved any sites yet, so nothing is observed.</p>`}
      ${missing.length ? `<p><button class=primary id=grant>Allow ${missing.length} approved site${missing.length > 1 ? "s" : ""}</button> <span class=meta>Chrome will ask you to confirm.</span></p>` : `<p class=meta>All approved sites are allowed in this browser.</p>`}
      <h3>Collected on approved sites</h3><ul>${capList(st.policy.capture)}</ul>${never}
      <p class=meta>Events are cleaned in this browser before sending, sent in batches, and kept for ${st.policy.retention_days} days.</p>
      <h3>What was recorded about you</h3><div id=me><p class=meta>Loading…</p></div>
      <p><button id=leave class=danger>Leave observation</button></p>`;
        ask({ t: "me" }).then((m) => {
            const box = document.getElementById("me");
            if (!box)
                return;
            if (!m || m.error) {
                box.innerHTML = `<p class=meta>${esc((m && m.error) || "Not available for your organization.")}</p>`;
                return;
            }
            const acts = Object.entries(m.by_action || {}).map(([k, v]) => `${esc(k.replace(/_/g, " "))}: ${esc(v)}`).join(" · ");
            box.innerHTML = `<p>${esc(m.events)} steps kept over ${esc(m.days)} day${m.days === 1 ? "" : "s"}${m.period ? ` (observation ${esc(m.period.start_date)} to ${esc(m.period.end_date)}, ${esc(m.period.status)})` : ""}. ${esc(m.kept)}</p>
        ${acts ? `<p class=meta>${acts}</p>` : ""}
        ${m.tasks && m.tasks.length ? `<table><tr><th>Task</th><th>Times</th><th>Your typical time</th><th>Clinic's fastest quarter</th></tr>${m.tasks.map((t) => `<tr><td>${esc(t.task)}</td><td>${esc(t.runs)}</td><td>${esc(t.my_median_min)} min</td><td>${t.fastest_quarter_min == null ? "not enough people to compare" : esc(t.fastest_quarter_min) + " min"}</td></tr>`).join("")}</table>` : ""}
        <p class=meta>Only you see this page. ${esc(m.shown_to_managers)}</p>`;
        });
        const g = document.getElementById("grant");
        if (g) {
            g.onclick = async () => {
                let ok = false;
                try {
                    ok = await chrome.permissions.request({ origins: [...new Set(missing.flatMap((x) => R.origins(x.match)))] });
                }
                catch (e) {
                    alert("Chrome refused the request: " + e.message);
                }
                if (ok) {
                    await ask({ t: "granted" });
                    for (const t of await chrome.tabs.query({}))
                        if (t.id != null && t.url && R.siteFor(st.policy.sites, t.url))
                            chrome.tabs.reload(t.id);
                }
                draw();
            };
            if (location.hash === "#grant") {
                g.scrollIntoView({ block: "center" });
                g.focus();
            }
        }
        $("leave").onclick = async () => {
            if (!confirm("Leave observation? This browser stops sending anything, and you'd need a new key to rejoin."))
                return;
            await ask({ t: "control", action: "leave" });
            draw();
        };
    }
    ask({ t: "refresh" }).then(draw, draw);
})();
