"use strict";
// The floating orb: what Althais's agent is doing, on top of the EHR or payer page a person is working in. They can drag it
// anywhere, click it for the list, or hide it. It lives in a closed shadow root on its own host element, so the page, the agent
// (agent.ts looks for fields, buttons and popups in the document) and the observer (content.ts) never see anything inside it.
//
// It decides nothing. background.ts sends what it is really doing (floatView); this file only draws that. A status is always
// written next to the orb, never shown by color alone. Appointment times and reasons only: no patient's name or value.
(() => {
    if (window !== window.top)
        return;
    const w = window;
    if (w.__althaisFloat)
        return;
    w.__althaisFloat = true;
    const ID = "__althais_float", M = 14; // the gap kept from the window's edges
    document.getElementById(ID)?.remove(); // one left by the add-on before it was reloaded
    const CSS_TEXT = `
    :host{all:initial}
    *{box-sizing:border-box;font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif}
    .w{position:fixed;z-index:2147483646;display:flex;align-items:center;gap:0;touch-action:none;user-select:none;-webkit-user-select:none}
    .w.l{flex-direction:row}.w.r{flex-direction:row-reverse}
    .o{width:76px;height:76px;padding:0;border:0;background:none;cursor:grab;border-radius:50%;flex:none;filter:drop-shadow(0 6px 16px rgba(20,24,40,.28));touch-action:none}
    .w.drag .o{cursor:grabbing}.o:focus-visible{outline:3px solid #6b5bd6;outline-offset:2px}
    canvas{width:76px;height:76px;display:block;pointer-events:none}
    .p{max-width:290px;background:#fffefb;color:#1b1b1a;border:1px solid #e3e0d8;border-radius:12px;padding:8px 12px;box-shadow:0 6px 20px rgba(20,24,40,.16);cursor:grab;line-height:1.35}
    .h{display:flex;align-items:center;gap:7px;font-size:13px;font-weight:600;white-space:nowrap}
    .d{width:8px;height:8px;border-radius:50%;background:#8b8a84;flex:none}
    .working .d{background:#6b5bd6}.needs .d{background:#e88c0a}.done .d{background:#0b8f55}
    .needs .h b{color:#9a5b00}.done .h b{color:#067647}.working .h b{color:#4b3fc4}
    .t{font-size:12.5px;color:#55534d;margin-top:2px;overflow-wrap:anywhere}
    .b{height:4px;border-radius:3px;background:#eceae3;margin-top:7px;overflow:hidden}.b i{display:block;height:100%;background:#6b5bd6;transition:width .3s}
    .c{position:fixed;z-index:2147483646;width:320px;max-width:calc(100vw - 28px);max-height:min(380px,calc(100vh - 130px));overflow:auto;background:#fffefb;color:#1b1b1a;border:1px solid #e3e0d8;border-radius:14px;padding:14px;box-shadow:0 12px 36px rgba(20,24,40,.22);font-size:13px;line-height:1.4}
    .c h3{margin:0;font-size:14px;font-weight:600}.c p{margin:4px 0 0;color:#55534d;font-size:12.5px}
    .c ul{list-style:none;margin:10px 0 0;padding:0}.c li{display:flex;gap:9px;padding:7px 0;border-top:1px solid #eceae3}
    .c li span:first-child{flex:none;width:66px;font-weight:600}.c li .k{color:#067647}.c li .n{color:#9a5b00}
    .f{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap}
    .f button,.f a{font-size:12.5px;font-weight:500;border:1px solid #d9d6cc;background:#fff;color:#1b1b1a;border-radius:8px;padding:6px 11px;cursor:pointer;text-decoration:none}
    .f .m{background:#1b1b1a;color:#fff;border-color:#1b1b1a}.f button:focus-visible,.f a:focus-visible{outline:2px solid #6b5bd6;outline-offset:2px}
    [hidden]{display:none!important}
    @media print{.w,.c{display:none}}`;
    let host = null, root, box, btn, pill, card, orb = null;
    let v = null, open = false, pos = { x: 1, y: 1 };
    const send = (m) => { try {
        return chrome.runtime.sendMessage(m).catch(() => null);
    }
    catch (e) {
        gone();
        return Promise.resolve(null);
    } }; // the add-on was reloaded or removed
    const el = (tag, cls = "", text = "") => { const x = document.createElement(tag); if (cls)
        x.className = cls; if (text)
        x.textContent = text; return x; };
    function gone() { orb?.destroy(); orb = null; host?.remove(); host = null; open = false; }
    function build() {
        host = document.createElement("div");
        host.id = ID;
        root = host.attachShadow({ mode: "closed" });
        const sheet = new CSSStyleSheet(); // not a <style> tag: a page's own rules about styles don't apply to it
        sheet.replaceSync(CSS_TEXT);
        root.adoptedStyleSheets = [sheet];
        box = el("div", "w r");
        btn = el("button", "o");
        pill = el("div", "p");
        card = el("div", "c");
        btn.type = "button";
        pill.setAttribute("role", "status");
        card.hidden = true;
        const cv = document.createElement("canvas");
        btn.append(cv);
        box.append(btn, pill);
        root.append(box, card);
        document.documentElement.appendChild(host);
        orb = window.AlthaisOrb.mount(cv, { state: "watching", tone: "althais" });
        // the page's own scripts don't get clicks, drags or keys meant for the orb
        for (const t of ["pointerdown", "pointerup", "pointermove", "mousedown", "mouseup", "click", "dblclick", "touchstart", "touchend", "keydown", "keyup", "keypress", "focusin", "focusout"])
            host.addEventListener(t, (e) => e.stopPropagation());
        drag();
        btn.addEventListener("keydown", (e) => {
            const d = { ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] }[e.key];
            if (d) {
                e.preventDefault();
                e.stopPropagation();
                const r = btn.getBoundingClientRect();
                moveTo(r.left + d[0], r.top + d[1]);
                save();
            }
            if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                toggle();
            }
            if (e.key === "Escape" && open) {
                e.stopPropagation();
                toggle();
            }
        });
    }
    // ── where it sits: kept as a share of the free space, so it stays put when the window changes size ──
    const free = () => ({ w: Math.max(1, document.documentElement.clientWidth - 76 - 2 * M), h: Math.max(1, window.innerHeight - 76 - 2 * M) });
    function place() {
        if (!host)
            return;
        const f = free(), left = M + pos.x * f.w, top = M + pos.y * f.h, right = pos.x > .5;
        box.className = `w ${right ? "r" : "l"} ${v ? v.state : ""}${box.classList.contains("drag") ? " drag" : ""}`;
        box.style.top = top + "px";
        box.style.left = right ? "auto" : left + "px";
        box.style.right = right ? document.documentElement.clientWidth - left - 76 + "px" : "auto";
        card.style.left = right ? "auto" : left + "px";
        card.style.right = box.style.right;
        const up = pos.y > .5;
        card.style.top = up ? "auto" : top + 84 + "px";
        card.style.bottom = up ? window.innerHeight - top + 8 + "px" : "auto";
    }
    function moveTo(left, top) {
        const f = free(), c = (n) => Math.min(1, Math.max(0, n));
        pos = { x: c((left - M) / f.w), y: c((top - M) / f.h) };
        place();
    }
    const save = () => send({ t: "float_pos", x: pos.x, y: pos.y });
    function drag() {
        let at = null;
        box.addEventListener("pointerdown", (e) => {
            if (e.button)
                return;
            e.preventDefault(); // the field the person was typing in keeps its cursor
            const r = btn.getBoundingClientRect();
            at = { x: e.clientX, y: e.clientY, l: r.left, t: r.top, id: e.pointerId, moved: false };
            box.setPointerCapture(e.pointerId); // keeps following over the page's own frames
        });
        box.addEventListener("pointermove", (e) => {
            if (!at || e.pointerId !== at.id)
                return;
            const dx = e.clientX - at.x, dy = e.clientY - at.y;
            if (!at.moved && Math.hypot(dx, dy) < 5)
                return;
            at.moved = true;
            box.classList.add("drag");
            moveTo(at.l + dx, at.t + dy);
        });
        const end = (e) => {
            if (!at || e.pointerId !== at.id)
                return;
            const moved = at.moved;
            at = null;
            box.classList.remove("drag");
            if (moved)
                save();
            else if (e.type === "pointerup")
                toggle();
        };
        box.addEventListener("pointerup", end);
        box.addEventListener("pointercancel", end);
    }
    function toggle() { open = !open; draw(); }
    // ── what it shows ──
    let pillSig = "", cardSig = "";
    function draw() {
        if (!v || !v.show)
            return gone();
        if (!host || !host.isConnected) {
            gone();
            build();
            pillSig = cardSig = "";
        }
        if (orb.o.state !== v.state || orb.o.tone !== v.tone)
            orb.set({ state: v.state, tone: v.tone });
        btn.setAttribute("aria-label", `Althais ${v.name}: ${v.word}. ${v.text}`);
        btn.setAttribute("aria-expanded", String(open));
        const ps = JSON.stringify([v.name, v.word, v.text, v.step, v.steps, v.state]);
        if (ps !== pillSig) {
            pillSig = ps;
            const h = el("div", "h"), b = el("b", "", v.word);
            h.append(el("span", "d"), b, el("span", "", v.name));
            pill.replaceChildren(h, el("div", "t", v.text));
            if (v.state === "working" && v.steps) {
                const bar = el("div", "b"), i = el("i");
                i.style.width = Math.round(v.step / v.steps * 100) + "%";
                bar.append(i);
                pill.append(bar);
            }
        }
        card.hidden = !open;
        pill.hidden = open;
        const cs = JSON.stringify([ps, v.items, v.result, v.by, open]);
        if (open && cs !== cardSig) {
            cardSig = cs;
            const list = el("ul");
            for (const x of v.items) {
                const li = el("li");
                li.append(el("span", "", x.at), el("span", x.ok ? "k" : "n", x.text));
                list.append(li);
            }
            const foot = el("div", "f"), act = (t, cls, f) => { const b = el("button", cls, t); b.type = "button"; b.addEventListener("click", f); foot.append(b); };
            if (v.result)
                act("Got it", "m", () => { open = false; send({ t: "float_seen" }); });
            if (v.link) {
                const a = el("a", "", "Open in Althais");
                a.href = v.link;
                a.target = "_blank";
                a.rel = "noopener";
                foot.append(a);
            }
            act("Hide", "", () => { open = false; send({ t: "float_show", on: false }); });
            act("Close", "", toggle);
            card.replaceChildren(el("h3", "", `${v.name} · ${v.word}`), el("p", "", v.text.replace(" Click to see why.", "") + (v.state === "working" && v.steps ? ` (step ${v.step} of ${v.steps})` : "")), ...(v.by ? [el("p", "", `Approved by ${v.by}.`)] : []), ...(v.items.length ? [list] : []), foot);
        }
        place();
    }
    function apply(x) {
        v = x;
        if (x && !(box && box.classList.contains("drag")))
            pos = x.pos;
        draw();
    }
    chrome.runtime.onMessage.addListener((msg) => { if (msg && msg.t === "float_state")
        apply(msg.view); });
    window.addEventListener("resize", place);
    document.addEventListener("visibilitychange", () => { if (!document.hidden)
        send({ t: "float" }).then((x) => { if (x)
            apply(x); }); });
    send({ t: "float" }).then((x) => apply(x));
})();
