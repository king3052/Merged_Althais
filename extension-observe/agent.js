"use strict";
// Althais agent (content side): carries out one step of an approved EHR job on the page in front of it, and shows a
// banner saying what the agent is doing and who approved it. The background script decides which step runs when; this
// file only acts on the page it's in (the top frame of the agent's own tab) and answers with what happened.
//
// Steps never guess. Each one checks first and stops if anything is off: a popup or dialog open, the wrong screen,
// no field or more than one matching field, a field that is locked, or a value that doesn't read back.
(() => {
    if (window.__althaisAgent)
        return;
    window.__althaisAgent = true;
    const top = window === window.top;
    const visible = (el) => {
        if (!el)
            return false;
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
    };
    const norm = (s) => (s || "").replace(/\s+/g, " ").trim();
    function dialogOpen() {
        const d = [...document.querySelectorAll("[role=dialog],[role=alertdialog],[aria-modal=true],dialog[open],.modal.show")].find(visible);
        return d ? norm(d.textContent).slice(0, 80) || "a dialog" : "";
    }
    // The input in the cell where a row (a cell whose whole text is `row`) meets a column (a header whose text is `column`).
    function cells(row, column) {
        const out = [];
        let rows = 0, locked = 0;
        for (const table of [...document.querySelectorAll("table")]) {
            const head = [...table.querySelectorAll("tr")].find((tr) => [...tr.querySelectorAll("th")].some((th) => norm(th.textContent) === column));
            if (!head)
                continue;
            const th = [...head.querySelectorAll("th")].find((x) => norm(x.textContent) === column);
            const col = th.cellIndex;
            for (const tr of [...table.querySelectorAll("tr")]) {
                if (tr === head)
                    continue;
                const tds = [...tr.querySelectorAll(":scope > td")];
                if (!tds.some((td) => norm(td.textContent) === row))
                    continue;
                rows++;
                const td = tds.find((x) => x.cellIndex === col);
                const input = td ? [...td.querySelectorAll("input,select,textarea")].find(visible) : undefined;
                if (input && !input.disabled && !input.readOnly)
                    out.push(input);
                else
                    locked++;
            }
        }
        return { inputs: out, rows, locked };
    }
    function setValue(el, v) {
        el.focus();
        const proto = Object.getPrototypeOf(el);
        const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
        if (setter)
            setter.call(el, v);
        else
            el.value = v;
        for (const t of ["input", "keyup", "change"])
            el.dispatchEvent(new Event(t, { bubbles: true }));
        el.blur();
    }
    function buttons(name) {
        return [...document.querySelectorAll("button,input[type=submit],input[type=button],[role=button]")]
            .filter((b) => visible(b) && norm(b.value && b.tagName === "INPUT" ? b.value : b.textContent) === name);
    }
    // The one visible field with this label: its <label>, its aria-label, or the text right before it ("Comments:").
    const bare = (s) => norm(s).replace(/\s*:$/, "").toLowerCase();
    function fields(label) {
        const want = bare(label), hit = new Set();
        const ok = (el) => !!el && el.matches("input:not([type=hidden]):not([type=button]):not([type=submit]),textarea,select") && visible(el);
        for (const el of [...document.querySelectorAll("input,textarea,select")])
            if (bare(el.getAttribute("aria-label")) === want && ok(el))
                hit.add(el);
        if (hit.size)
            return [...hit];
        for (const l of [...document.querySelectorAll("label,td,th,span,b,strong,div")]) {
            const own = norm([...l.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" "));
            if (bare(own) !== want || !visible(l))
                continue;
            const by = l.tagName === "LABEL" && l.htmlFor ? document.getElementById(l.htmlFor) : null;
            const near = by || l.querySelector("input,textarea,select") || (l.nextElementSibling && (l.nextElementSibling.matches("input,textarea,select") ? l.nextElementSibling : l.nextElementSibling.querySelector("input,textarea,select")))
                || (l.parentElement && l.parentElement.querySelectorAll("input:not([type=hidden]),textarea,select").length === 1 ? l.parentElement.querySelector("input:not([type=hidden]),textarea,select") : null);
            if (ok(near))
                hit.add(near);
        }
        return [...hit];
    }
    // Text shown next to a label ("Policy Number: ZZ123", a <dt>/<dd> pair, a table row). Every visible match is returned.
    function shown(label) {
        const want = bare(label), out = [];
        for (const l of [...document.querySelectorAll("strong,b,span,dt,th,td,label")]) {
            if (l.children.length || bare(l.textContent) !== want || !visible(l))
                continue;
            const box = l.closest("td") || l, n = (box !== l && !norm(box.textContent).replace(norm(l.textContent), "").trim() ? box : l).nextElementSibling;
            const v = n ? norm(n.innerText) : "";
            if (v)
                out.push(v);
        }
        return [...new Set(out)];
    }
    async function until(f, good, ms) {
        const end = Date.now() + ms;
        let v = f();
        while (!good(v) && Date.now() < end) {
            await new Promise((r) => setTimeout(r, 150));
            v = f();
        }
        return v;
    }
    function mark(label) {
        const el = [...document.querySelectorAll("strong,b,span,dt,th,td,label")].find((l) => !l.children.length && bare(l.textContent) === bare(label) && visible(l));
        const box = el && el.parentElement;
        if (el && box) {
            el.scrollIntoView({ block: "center" });
            (el.tagName === "DT" ? el.nextElementSibling || el : box).style.outline = "3px solid #7c6cf6";
        }
    }
    async function run(step) {
        const d = dialogOpen();
        if (d)
            return { ok: false, outcome: "stopped_dialog", why: `A popup is open ("${d}"). A person needs to look before the agent goes on.` };
        if (step.action === "expect") {
            if (!location.pathname.endsWith(step.screen))
                return { ok: false, outcome: "stopped_screen", why: `Expected ${step.screen}, but this is ${location.pathname}.` };
            if (step.table_column && ![...document.querySelectorAll("th")].some((th) => norm(th.textContent) === step.table_column))
                return { ok: false, outcome: "stopped_screen", why: `This page has no "${step.table_column}" column; it isn't the screen the workflow expects.` };
            return { ok: true, outcome: "ok" };
        }
        if (step.action === "fill_cell" || step.action === "verify_cell") {
            const c = cells(step.row, step.column);
            if (!c.rows)
                return { ok: false, outcome: "stopped_missing", why: `No ${step.row} line on this screen.` };
            if (c.rows > 1)
                return { ok: false, outcome: "stopped_ambiguous", why: `${c.rows} lines match ${step.row}. A person needs to say which one.` };
            if (!c.inputs.length)
                return { ok: false, outcome: "stopped_locked", why: `The ${step.column} field on the ${step.row} line is locked: this visit is marked billed. A person needs to re-open it before it can be corrected.` };
            const el = c.inputs[0];
            if (step.action === "fill_cell") {
                el.scrollIntoView({ block: "center" });
                el.style.outline = "3px solid #7c6cf6";
                setValue(el, step.value);
                await new Promise((r) => setTimeout(r, 250));
            }
            const got = norm(el.value).toUpperCase(), want = norm(step.value).toUpperCase();
            if (got !== want)
                return { ok: false, outcome: "stopped_readback", why: `The ${step.column} field reads "${norm(el.value)}" after typing, not "${step.value}".` };
            return { ok: true, outcome: step.action === "fill_cell" ? "filled_and_read_back" : "verified" };
        }
        if (step.action === "read" || step.action === "require") {
            if (step.panel && !shown(step.label).length) { // the section is folded: open it first
                const p = [...document.querySelectorAll("a,button")].filter((x) => visible(x) && norm(x.textContent) === step.panel && (x.hasAttribute("aria-expanded") || x.dataset.toggle));
                if (p.length !== 1)
                    return { ok: false, outcome: p.length ? "stopped_ambiguous" : "stopped_missing", why: `${p.length || "No"} "${step.panel}" section${p.length > 1 ? "s" : ""} on this screen.` };
                p[0].scrollIntoView({ block: "center" });
                p[0].click();
            }
            const v = await until(() => shown(step.label), (x) => x.length > 0, 9000);
            if (!v.length)
                return { ok: false, outcome: "stopped_missing", why: `No "${step.label}" on this screen.` };
            if (v.length > 1)
                return { ok: false, outcome: "stopped_ambiguous", why: `More than one "${step.label}" on this screen. A person needs to say which one.` };
            mark(step.label);
            await new Promise((r) => setTimeout(r, 350));
            if (step.action === "read")
                return { ok: true, outcome: "read", value: v[0] };
            if (v[0] === step.equals)
                return { ok: true, outcome: "as_required" };
            return { ok: false, outcome: "stopped_answer", why: (step.otherwise || {})[v[0]] || `${step.label} isn't "${step.equals}". A person needs to look.` };
        }
        if (step.action === "fill_field" || step.action === "verify_field") {
            const f = await until(() => fields(step.label), (x) => x.length > 0, 4000);
            if (!f.length)
                return { ok: false, outcome: "stopped_missing", why: `No "${step.label}" field on this screen.` };
            if (f.length > 1)
                return { ok: false, outcome: "stopped_ambiguous", why: `${f.length} "${step.label}" fields. A person needs to say which one.` };
            const el = f[0];
            if (el.disabled || el.readOnly)
                return { ok: false, outcome: "stopped_locked", why: `The "${step.label}" field is locked.` };
            el.scrollIntoView({ block: "center" });
            el.style.outline = "3px solid #7c6cf6";
            if (step.action === "verify_field") {
                if (!norm(el.value).includes(norm(step.value)))
                    return { ok: false, outcome: "stopped_readback", why: `The "${step.label}" field doesn't show what the agent saved.` };
                return { ok: true, outcome: "verified" };
            }
            if (!norm(step.value))
                return { ok: false, outcome: "stopped_missing", why: `Nothing to type in "${step.label}".` };
            const was = norm(el.value), want = step.add && was ? (was.includes(norm(step.value)) ? was : was + " | " + step.value) : step.value; // never replaces a note someone wrote
            setValue(el, want);
            await new Promise((r) => setTimeout(r, 250));
            if (norm(el.value) !== norm(want))
                return { ok: false, outcome: "stopped_readback", why: `The "${step.label}" field didn't keep what was typed.` };
            return { ok: true, outcome: "filled_and_read_back" };
        }
        if (step.action === "click") {
            const b = buttons(step.name);
            if (!b.length)
                return { ok: false, outcome: "stopped_missing", why: `No "${step.name}" button on this screen.` };
            if (b.length > 1)
                return { ok: false, outcome: "stopped_ambiguous", why: `${b.length} "${step.name}" buttons. A person needs to say which one.` };
            b[0].style.outline = "3px solid #7c6cf6";
            setTimeout(() => b[0].click(), 400); // answer first: the click submits and the page goes away
            if (step.stays)
                await new Promise((r) => setTimeout(r, 500)); // the answer appears on this page
            return { ok: true, outcome: "clicked", navigates: !step.stays };
        }
        return { ok: false, outcome: "stopped_unknown", why: `Unknown step "${step.action}".` };
    }
    // ── the banner ──────────────────────────────────────────────────────────────────────────────────────────────────
    function banner(b) {
        if (!top || !b)
            return;
        let el = document.getElementById("__althais_agent_banner");
        if (!el) {
            el = document.createElement("div");
            el.id = "__althais_agent_banner";
            el.style.cssText = "position:fixed;left:0;right:0;top:0;z-index:2147483647;font:500 14px/1.35 system-ui,-apple-system,Segoe UI,sans-serif;" +
                "color:#fff;padding:10px 16px;box-shadow:0 4px 18px rgba(0,0,0,.25);display:flex;flex-wrap:wrap;gap:2px 14px;align-items:center";
            document.documentElement.appendChild(el);
            document.body && (document.body.style.marginTop = "48px");
        }
        const colour = b.state === "stopped" ? "#b42318" : b.state === "done" ? "#067647" : "#4b3fc4";
        el.style.background = colour;
        const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
        el.innerHTML = `<b style="letter-spacing:.06em">ALTHAIS AGENT</b><span style="opacity:.9">${esc(b.title)}</span>` +
            `<span style="flex:1 1 420px"><b>${esc(b.text)}</b></span><span style="opacity:.85;font-size:12px">${esc(b.note)}</span>`;
    }
    chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
        if (!top || !msg)
            return;
        if (msg.t === "agent_banner") {
            banner(msg.banner);
            reply(true);
            return;
        }
        if (msg.t === "agent_do") {
            banner(msg.banner);
            run(msg.step).then(reply, (e) => reply({ ok: false, outcome: "stopped_error", why: String(e).slice(0, 160) }));
            return true;
        }
    });
    if (top)
        chrome.runtime.sendMessage({ t: "agent_ready", path: location.pathname }).then((b) => { if (b)
            banner(b); }).catch(() => { });
})();
