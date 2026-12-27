"use strict";
// Althais Observer content script. Registered only for approved sites the employee has granted (background.ts), and
// it checks the site again itself before sending anything.
//
// What it sends: what kind of interaction happened, the semantic label of the element (its accessible name), the field's
// type, how long it took, keystroke COUNTS, and whether a field was pasted into. What it never reads into an event:
// field values, clipboard text, page text, screenshots, or anything typed into password, payment or one-time-code fields.
(() => {
    const w = window;
    if (w.__althaisObserver)
        return;
    w.__althaisObserver = true;
    const inFrame = window !== window.top; // frames run their own copy; each frame's address is checked on its own
    const R = globalThis.AlthaisRedact;
    let pol = null;
    let on = false;
    let screen = ""; // the name of the screen in front of the person, from a fixed list
    const send = (action, extra = {}) => {
        if (!on || !pol || SHELL.test(location.pathname) || hidden())
            return;
        const ev = { event_id: crypto.randomUUID(), ts: new Date().toISOString(), action, url: R.cleanUrl(location.href, hc(), pol && R.siteFor(pol.sites, location.href)), source: "browser", ...extra };
        if (inFrame)
            ev.meta = { ...(ev.meta || {}), frame: 1 };
        if (screen)
            ev.meta = { ...(ev.meta || {}), screen };
        try {
            chrome.runtime.sendMessage({ t: "ev", ev }).catch(() => { });
        }
        catch (e) {
            on = false;
        } // extension reloaded
    };
    const hc = () => !!(pol && pol.healthcare_mode);
    // Healthcare mode keeps a label only if it's an interface word ("Save", "Denial worklist"); a patient's name on a
    // schedule row or in a heading is never sent. Other industries: redacted text.
    // A clinic in an observation period turns labels off (capture.labels === false): then no element name leaves the page.
    const label = (s) => pol && pol.capture.labels === false ? "" : hc() ? R.hcLabel(s) : R.scrub(s, 80, false);
    // ── accessible names ────────────────────────────────────────────────────────────────────────────────────────────
    const textOf = (el) => (el && el.innerText || el && el.textContent || "").trim();
    function fieldLabel(el) {
        const aria = el.getAttribute("aria-label");
        if (aria)
            return aria;
        const by = el.getAttribute("aria-labelledby");
        if (by)
            return by.split(/\s+/).map((id) => textOf(document.getElementById(id))).join(" ");
        if (el.id) {
            const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
            if (l)
                return textOf(l);
        }
        const wrap = el.closest("label");
        if (wrap)
            return textOf(wrap);
        return el.getAttribute("placeholder") || el.getAttribute("name") || el.getAttribute("title") || "";
    }
    function controlLabel(el) {
        return el.getAttribute("aria-label") || el.getAttribute("title") || textOf(el) || el.value && el.type !== "text" && el.value || el.getAttribute("name") || el.tagName.toLowerCase();
    }
    function formLabel(f) {
        const h = f.querySelector("h1,h2,h3,h4,legend");
        return f.getAttribute("aria-label") || (h && textOf(h)) || f.getAttribute("name") || f.id || "form";
    }
    function sensitiveField(el, name) {
        const i = el;
        const ac = (el.getAttribute("autocomplete") || "").toLowerCase();
        return i.type === "password" || i.type === "hidden" || /cc-|one-time-code|password/.test(ac) ||
            R.sensitive(name) || R.sensitive(el.getAttribute("name") || "") || R.sensitive(el.id || "");
    }
    const isField = (t) => t instanceof HTMLInputElement && !["button", "submit", "reset", "image", "checkbox", "radio", "file"].includes(t.type) ||
        t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement || (t instanceof HTMLElement && t.isContentEditable);
    const fieldKind = (el) => el instanceof HTMLInputElement ? el.type : el instanceof HTMLSelectElement ? "select" : el instanceof HTMLTextAreaElement ? "textarea" : "rich";
    // Many EHR Save buttons submit the page from a script, and browsers fire no submit event for that. A click on a button that says
    // Save, Send, Post or Sign counts as submitted, once: the real event right after it, if there is one, isn't counted again.
    const SAVES = /^(save|submit|post|send|sign(?!\s*(in|out|up|on)\b)|finali[sz]e|complete|approve|accept)\b/;
    const FINISHES = /^(create|add|update|confirm|book|schedule|check ?in|check ?out|finish|generate|done|ok|record|apply)\b/; // only after typing something
    let sentAt = 0, typed = false;
    function submitted(f) {
        leaveField();
        if (!pol || !pol.capture.forms || Date.now() - sentAt < 1500)
            return;
        sentAt = Date.now();
        typed = false;
        const n = f ? Array.from(f.elements).filter((x) => isField(x) && !sensitiveField(x, fieldLabel(x))).length : 0;
        send("form_submit", { label: label(f ? formLabel(f) : "page"), field_kind: "form", meta: { fields: n } });
        if (task)
            send("task_end", { label: label(f ? formLabel(f) : "page"), field_kind: "form", duration_ms: Date.now() - task.at, meta: { fields: task.fields.size, ok: true } });
        task = null;
    }
    document.addEventListener("click", (e) => {
        const b = e.target?.closest?.('button,a,[role="button"],input[type="submit"],input[type="button"]');
        if (!b || b.disabled)
            return;
        const says = controlLabel(b).trim().toLowerCase();
        leaveField(); // the last field is still open when the button is pressed
        if (SAVES.test(says) || typed && FINISHES.test(says))
            submitted(b.closest("form"));
    }, true);
    // ── clicks ──────────────────────────────────────────────────────────────────────────────────────────────────────
    document.addEventListener("click", (e) => {
        if (!pol || !pol.capture.clicks)
            return;
        const el = e.target?.closest?.('button,a,[role="button"],[role="tab"],[role="menuitem"],input[type="submit"],input[type="button"],input[type="checkbox"],input[type="radio"],summary');
        if (!el)
            return;
        const name = controlLabel(el);
        if (R.sensitive(name))
            return;
        send("click", { label: label(name), field_kind: el.getAttribute("role") || el.tagName.toLowerCase() });
    }, true);
    // ── fields: focus, then one change event with counts (never the value) ──────────────────────────────────────────
    let cur = null;
    let task = null;
    const valueOf = (el) => el.isContentEditable ? el.innerText : el.value; // compared locally, never sent
    function leaveField() {
        if (!cur)
            return;
        const c = cur;
        cur = null;
        if (valueOf(c.el) !== c.start)
            typed = true;
        if (valueOf(c.el) !== c.start && pol && pol.capture.fields)
            send("field_change", { label: label(c.name), field_kind: fieldKind(c.el), duration_ms: Date.now() - c.at, meta: { keys: c.keys, pasted: c.pasted } });
    }
    document.addEventListener("focusin", (e) => {
        if (!isField(e.target))
            return;
        leaveField();
        const el = e.target, name = fieldLabel(el);
        if (sensitiveField(el, name))
            return;
        cur = { el, name, at: Date.now(), keys: 0, pasted: false, start: valueOf(el) };
        const form = el.closest("form");
        if (!task || task.form !== form) {
            task = { at: Date.now(), form, fields: new Set() };
            if (pol && pol.capture.forms)
                send("task_start", { label: label(form ? formLabel(form) : "page"), field_kind: "form" });
        }
        task.fields.add(name);
        if (pol && pol.capture.fields)
            send("field_focus", { label: label(name), field_kind: fieldKind(el) });
    }, true);
    document.addEventListener("keydown", (e) => { if (cur && e.target === cur.el && e.key.length === 1)
        cur.keys++; }, true); // a count only
    document.addEventListener("input", (e) => { if (cur && e.target === cur.el && e.inputType === "insertFromPaste")
        cur.pasted = true; }, true);
    document.addEventListener("focusout", (e) => { if (cur && e.target === cur.el)
        leaveField(); }, true);
    // A dropdown changed without being focused first (keyboard shortcuts, assistive tech, autofill): still a field change.
    document.addEventListener("change", (e) => {
        const el = e.target;
        if (!(el instanceof HTMLSelectElement) || (cur && cur.el === el) || !pol || !pol.capture.fields)
            return;
        const name = fieldLabel(el);
        if (!sensitiveField(el, name))
            send("field_change", { label: label(name), field_kind: "select", meta: { keys: 0, pasted: false } });
    }, true);
    // ── forms ───────────────────────────────────────────────────────────────────────────────────────────────────────
    document.addEventListener("submit", (e) => submitted(e.target), true);
    // ── clipboard: that it happened and how long the selection was; never the text ─────────────────────────────────
    document.addEventListener("copy", (e) => {
        if (!pol || !pol.capture.clipboard)
            return;
        const t = e.target;
        const inField = isField(t);
        if (inField && sensitiveField(t, fieldLabel(t)))
            return;
        send("copy", { label: label(inField ? fieldLabel(t) : "page selection"), field_kind: inField ? fieldKind(t) : "text", meta: { chars: (window.getSelection()?.toString() || "").length } });
    }, true);
    document.addEventListener("paste", (e) => {
        if (!pol || !pol.capture.clipboard)
            return;
        const t = e.target;
        if (!isField(t) || sensitiveField(t, fieldLabel(t)))
            return;
        send("paste", { label: label(fieldLabel(t)), field_kind: fieldKind(t) });
    }, true);
    // ── navigation, including single-page apps ──────────────────────────────────────────────────────────────────────
    // Many EHRs never change their address: the only sign of a new screen is its heading or the tab that's selected. Those are
    // looked at here and matched to a fixed list of screen names ("insurance", "schedule"); only the matching name is kept.
    let href = "", pageAt = Date.now();
    const SPOTS = ["h1,[role=heading][aria-level='1']", "[role=tab][aria-selected=true],[aria-current=page],.nav-link.active,.tab.active,li.active>a,.nav-tabs .active", "h2,[role=heading]", "h3,legend"];
    function screenName() {
        for (const q of SPOTS) {
            for (const el of Array.from(document.querySelectorAll(q)).slice(0, 12)) {
                const r = el.getBoundingClientRect();
                if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > innerHeight)
                    continue;
                const t = (el.innerText || "").trim();
                const name = t && t.length <= 80 ? R.screen(t) : "";
                if (name)
                    return name;
            }
        }
        return R.screen(document.title);
    }
    // OpenEMR keeps every open tab in its own frame, loaded but hidden. A hidden frame isn't in front of anyone: nothing is sent from
    // it, and coming back to a tab counts as opening that screen again. The page around the tabs is not a screen at all.
    const SHELL = /\/interface\/(main\/tabs\/main\.php|patient_file\/encounter\/encounter_top\.php)$/;
    function hidden() {
        try {
            for (let x = window; x !== x.top; x = x.parent) {
                const f = x.frameElement;
                if (!f)
                    return false; // the page around it is another site's: it can't be asked
                if (!f.getClientRects().length || f.offsetWidth < 2)
                    return true;
            }
        }
        catch (e) { }
        return false;
    }
    function nav() {
        if (hidden()) {
            href = "";
            return;
        }
        screen = R.known(location.href) || screenName();
        const now = R.cleanUrl(location.href, hc(), pol && R.siteFor(pol.sites, location.href)) + "|" + screen;
        if (now === href)
            return;
        const prev = href;
        href = now;
        if (pol && pol.capture.navigation)
            send("navigate", { duration_ms: prev ? Date.now() - pageAt : 0 });
        pageAt = Date.now();
    }
    // ── "Record this task" (started by the employee in the popup; separate from passive observation) ─────────────────
    // Each step is a template: the screen, the control's identity (label, role, and its name or id when stable), the action,
    // and for a typed field a variable slot ("{subscriber_id}"). The value typed is NEVER read into a step.
    let rec = false;
    const slot = (s) => "{" + (s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^(\d)/, "f_$1").slice(0, 30) || "value") + "}";
    const risky = (s) => !s || s.length > 60 || /\d{3,}|@|\b[A-Z][a-z'-]+,\s*[A-Z]/.test(s);
    const stable = (v) => v && /^[A-Za-z][A-Za-z0-9_-]{0,40}$/.test(v) && !/\d{3,}/.test(v) ? v : undefined;
    function screenTpl() {
        const site = pol && R.siteFor(pol.sites, location.href);
        const app = String((site && site.app) || location.hostname).toLowerCase().replace(/[^a-z0-9.-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "app";
        const path = location.pathname.split("/").map((s) => /\d{3,}|^[0-9a-f-]{16,}$/i.test(s) ? ":id" : s.toLowerCase()).join("/");
        return app + ":" + (path || "/");
    }
    function recStep(step) {
        try {
            chrome.runtime.sendMessage({ t: "rec_step", step }).catch(() => { });
        }
        catch (e) {
            rec = false;
        }
    }
    document.addEventListener("click", (e) => {
        if (!rec || !on)
            return;
        const el = e.target?.closest("button,a,[role=button],input[type=submit],input[type=button]");
        if (!el)
            return;
        const name = controlLabel(el).trim();
        if (risky(name))
            return; // a control named like a person or a number isn't recorded
        const submit = el.matches("button[type=submit],input[type=submit]") || (el.tagName === "BUTTON" && !el.getAttribute("type") && !!el.closest("form"));
        recStep({ action: submit ? "submit" : "click", screen: screenTpl(),
            control: { label: name, role: el.tagName === "A" ? "link" : "button", ...(stable(el.id) ? { id: el.id } : {}) }, variable: null });
    }, true);
    document.addEventListener("change", (e) => {
        if (!rec || !on)
            return;
        const el = e.target;
        if (!(el instanceof HTMLInputElement || el instanceof HTMLSelectElement || el instanceof HTMLTextAreaElement) || sensitiveField(el, fieldLabel(el)))
            return;
        const name = fieldLabel(el).trim();
        if (risky(name))
            return;
        const role = el instanceof HTMLSelectElement ? "combobox" : el instanceof HTMLInputElement && el.type === "date" ? "date" :
            el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio") ? el.type : "textbox";
        recStep({ action: el instanceof HTMLSelectElement ? "select" : "type", screen: screenTpl(),
            control: { label: name, role, ...(stable(el.getAttribute("name")) ? { name: el.getAttribute("name") } : {}), ...(stable(el.id) ? { id: el.id } : {}) },
            variable: slot(name) });
    }, true);
    // ── start: ask the background whether to observe here ───────────────────────────────────────────────────────────
    function apply(st) {
        pol = st && st.policy ? st.policy : null;
        on = !!(st && st.observing && pol && R.siteFor(pol.sites, location.href)) && !(st && st.agent_tab); // the agent's tab isn't staff work
        if (on)
            nav();
    }
    chrome.runtime.sendMessage({ t: "hello" }).then(apply).catch(() => { });
    chrome.runtime.onMessage.addListener((msg, _from, reply) => {
        if (msg && msg.t === "state")
            apply(msg.state);
        if (msg && msg.t === "seen" && on) { // the person came back to this browser tab
            href = "";
            nav();
            reply(true);
        }
        if (msg && msg.t === "rec") {
            rec = !!msg.on;
            if (rec && on)
                recStep({ action: "navigate", screen: screenTpl() });
        }
    });
    chrome.runtime.sendMessage({ t: "rec_state" }).then((r) => { rec = !!(r && r.on); }).catch(() => { });
    setInterval(() => { if (on)
        nav(); }, 1000);
    // A single-page app changes its address from its own click handler (history.pushState fires no event), so look again
    // just after each click, submit and Enter too: a screen opened and left within a second is still recorded.
    const soon = () => { for (const ms of [0, 120, 450])
        setTimeout(() => { if (on)
            nav(); }, ms); };
    document.addEventListener("click", soon, true);
    document.addEventListener("submit", soon, true);
    document.addEventListener("keydown", (e) => { if (e.key === "Enter")
        soon(); }, true);
    window.addEventListener("popstate", () => { if (on)
        nav(); });
    window.addEventListener("hashchange", () => { if (on)
        nav(); });
    window.addEventListener("pagehide", () => leaveField());
})();
