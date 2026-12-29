// Althais on-page overlay. Runs in every frame of a site the biller allowed (and on Althais's synthetic test screens).
// Every frame: reports page changes, answers "scan" with what parse.js reads, outlines the fields a check is about, and
//              notices a click on the EMR's own Submit button. It never changes the EMR page's own content or blocks a click.
// Top frame:   draws the floating pill and result card in an isolated shadow root.
(() => {
  // After the extension updates, the old copy in this page stops working. It removes itself (see the end of this file), and a
  // fresh copy is injected; a live copy is never doubled.
  if (window.__althaisContent && window.__althaisContent()) return;
  if (window.__althaisTeardown) try { window.__althaisTeardown(); } catch (e) {}
  const alive = () => { try { return !!chrome.runtime.id; } catch (e) { return false; } };
  window.__althaisContent = alive;
  const S = globalThis.AlthaisShared;
  if (S.blocked(location.host)) return;          // a vendor that doesn't allow browser tools
  const TOP = window === window.top;
  const send = (m) => { try { chrome.runtime.sendMessage(m).catch(() => {}); } catch (e) {} };   // the extension may have been reloaded
  const esc = (t) => String(t == null ? "" : t).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
  const MARK = '<svg viewBox="120 85.5 1114 1114" aria-hidden="true"><path d="M353 179Q390 142 428 177L676 402L420 648L197 406Q162 368 199 331ZM924 177Q963 142 1000 178L1157 332Q1194 368 1158 406L930 648L676 402ZM420 648L676 884L429 1107Q390 1142 353 1105L199 952Q162 915 198 878ZM930 648L1151 878Q1187 915 1150 951L992 1106Q955 1142 917 1107L676 884Z"/></svg>';

  let verdict = null;              // latest result for this tab: { verdict, score, flags, fields }
  let outlines = true;
  chrome.storage.local.get(["outlines"], (s) => { outlines = s.outlines !== false; });

  // ---------------- change detection ----------------
  const OURS = new Set(["althais-overlay", "althais-marks"]);
  let ct = 0;
  const changed = () => { clearTimeout(ct); ct = setTimeout(() => send({ t: "changed" }), 600); };
  const mo = new MutationObserver((list) => { if (list.some((m) => !(m.target && OURS.has(m.target.id)) && !(m.addedNodes.length === 1 && OURS.has(m.addedNodes[0].id)))) changed(); });
  mo.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  document.addEventListener("input", changed, true);
  document.addEventListener("change", changed, true);
  window.addEventListener("hashchange", changed);
  window.addEventListener("popstate", changed);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) changed(); });
  changed();

  // ---------------- outlines (every frame) ----------------
  let marksRoot = null, boxes = [], raf = 0;
  function marksLayer() {
    if (marksRoot) return marksRoot;
    const host = document.createElement("div");
    host.id = "althais-marks";
    host.style.cssText = "all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147482999;";
    (document.body || document.documentElement).appendChild(host);
    marksRoot = host.attachShadow({ mode: "closed" });
    marksRoot.innerHTML = `<style>
      .b{position:fixed;box-sizing:border-box;border:2px solid var(--c);border-radius:5px;background:color-mix(in srgb,var(--c) 7%,transparent);transition:opacity .15s}
      .b span{position:absolute;right:-2px;top:-20px;font:600 11px/18px system-ui,-apple-system,"Segoe UI",sans-serif;color:#fff;background:var(--c);padding:0 7px;border-radius:4px 4px 0 4px;white-space:nowrap;letter-spacing:.01em}
      .b.below span{top:auto;bottom:-20px;border-radius:4px 0 4px 4px}
      .b.pulse{animation:p 1.1s ease-out 2}
      @keyframes p{0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--c) 55%,transparent)}100%{box-shadow:0 0 0 12px transparent}}
      @media (prefers-reduced-motion:reduce){.b.pulse{animation:none;outline:3px solid var(--c)}}
    </style><div id="w"></div>`;
    return marksRoot;
  }
  const COLOR = { error: "#d92d20", warn: "#dc8a09", info: "#1d5bb8" };
  const WORD = { error: "Fix", warn: "Check", info: "Note" };

  function targetsFor(flag) {
    const R = globalThis.__althaisRefs;
    if (!R) return [];
    const kind = S.KIND_OF[flag.code];
    if (!kind) return [];
    const live = (els) => (els || []).filter((el) => el.isConnected);
    if ((kind === "tooth" || kind === "surface" || kind === "quad" || (kind === "cpt" && flag.tooth)) && R.rows && R.rows.length) {
      const rows = R.rows.filter((r) => flag.tooth ? r.tooth === flag.tooth : (flag.codes || []).includes(r.code) || String(flag.message || "").toUpperCase().includes(r.code));
      const want = flag.code === "no_tooth" ? rows.filter((r) => !r.tooth) : rows;
      const hit = live(want.map((r) => r.els[kind] || r.els.cpt).filter(Boolean));
      if (hit.length) return hit.slice(0, 6);
    }
    let els = live(R.refs[kind]);
    if (flag.codes && flag.codes.length && els.length) {
      const hit = els.filter((el) => { const t = String(el.value || el.innerText || el.textContent || "").toUpperCase(); return flag.codes.some((c) => t.includes(String(c).toUpperCase())); });
      if (hit.length) els = hit;
    }
    const missing = /^no_/.test(flag.code);
    if (!els.length || missing) { const lab = live(R.labels[kind]); if (lab.length) els = missing ? lab : els.concat(lab).slice(0, 1); }
    // Point at the box the biller types in, not its label, whenever the field is a form control.
    const ctl = els.filter((el) => /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName));
    if (ctl.length) els = ctl;
    return els.slice(0, 6);
  }

  function drawMarks() {
    boxes = [];
    if (!verdict || !verdict.verdict || !outlines) { if (marksRoot) marksRoot.getElementById("w").innerHTML = ""; return; }
    const w = marksLayer().getElementById("w");
    w.innerHTML = "";
    const rank = { error: 3, warn: 2, info: 1 };
    const byEl = new Map();
    verdict.flags.forEach((f, i) => {
      const s = S.sev(f.severity);
      targetsFor(f).forEach((el) => {
        const cur = byEl.get(el);
        if (!cur || rank[s] > rank[cur.s]) byEl.set(el, { s, i, kind: S.KIND_OF[f.code], flags: [i].concat(cur ? cur.flags : []) });
        else cur.flags.push(i);
      });
    });
    const labelled = new Set();                 // one tag per kind, so neighbouring cells don't stack labels
    byEl.forEach((v, el) => {
      const d = document.createElement("div");
      d.className = "b";
      d.style.setProperty("--c", COLOR[v.s]);
      const key = v.s + v.kind;
      if (!labelled.has(key)) { labelled.add(key); d.innerHTML = "<span>" + WORD[v.s] + " · " + esc(S.KIND_LABEL[v.kind] || "") + "</span>"; }
      w.appendChild(d);
      boxes.push({ el, d, flags: v.flags });
    });
    place();
  }
  function place() {
    raf = 0;
    const vh = innerHeight, vw = innerWidth;
    boxes.forEach((b) => {
      const r = b.el.getBoundingClientRect();
      const vis = r.width > 2 && r.height > 2 && r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw;
      b.d.style.opacity = vis ? "1" : "0";
      if (!vis) return;
      Object.assign(b.d.style, { left: r.left - 3 + "px", top: r.top - 3 + "px", width: r.width + 6 + "px", height: r.height + 6 + "px" });
      b.d.classList.toggle("below", r.top < 24);
    });
  }
  const queuePlace = () => { if (!raf && boxes.length) raf = requestAnimationFrame(place); };
  addEventListener("scroll", queuePlace, true);
  addEventListener("resize", queuePlace);
  setInterval(queuePlace, 800);

  function focusFlag(i, code, codes) {
    if (code && verdict) {                     // the side panel names the problem by its check, not its position
      const k = JSON.stringify(codes || []);
      i = verdict.flags.findIndex((f) => f.code === code && JSON.stringify(f.codes || []) === k);
      if (i < 0) i = verdict.flags.findIndex((f) => f.code === code);
    }
    const b = boxes.find((x) => x.flags.includes(i));
    if (!b) return;
    b.el.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    b.d.classList.remove("pulse"); void b.d.offsetWidth; b.d.classList.add("pulse");
    setTimeout(queuePlace, 350);
  }

  // ---------------- the EMR's own Submit button ----------------
  document.addEventListener("click", (e) => {
    if (!verdict || verdict.verdict !== "fix") return;
    const el = e.target && e.target.closest && e.target.closest('button, input[type="submit"], input[type="button"], [role="button"], a');
    if (!el || el.closest("#althais-overlay")) return;
    const label = String(el.innerText || el.value || el.getAttribute("aria-label") || el.title || "").trim();
    if (label.length <= 40 && /\b(submit|send|release|bill)\b/i.test(label)) {
      send({ t: "submitWarn", n: verdict.flags.filter((x) => x.severity === "error").length });
    }
  }, true);

  // ---------------- chart note, patient details, and filling codes (only when the biller asks) ----------------
  const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const textOf = (el) => (el.value != null && /^(TEXTAREA|INPUT)$/.test(el.tagName) ? el.value : el.innerText || "").trim();
  const NOTE_HINT = /\b(note|progress note|visit note|chart note|soap|assessment|plan|hpi|history of present illness|chief complaint|subjective|objective|exam|impression|medical decision)\b/i;

  // The visit note: the person's selection if there is one, else the largest note-like block on the screen.
  function readNote() {
    const sel = String(getSelection ? getSelection() : "").trim();
    if (sel.length >= 40) return { text: sel.slice(0, 20000), how: "selection", score: 1e9 };
    let best = null, bestScore = 0;
    document.querySelectorAll("textarea, [contenteditable=''], [contenteditable='true'], article, section, main, div, pre").forEach((el) => {
      if (el.closest("#althais-overlay, #althais-marks") || !vis(el)) return;
      const t = textOf(el);
      if (t.length < 80 || t.length > 40000) return;
      const head = (el.getAttribute("aria-label") || el.id || el.className || "") + " " + t.slice(0, 200);
      // prefer a block that looks like a note and isn't the whole page: note words count, size counts, the outermost wrappers don't
      const kids = el.querySelectorAll("div, section, article").length, links = el.querySelectorAll("a, button, li").length;
      const score = Math.min(t.length, 6000) * (NOTE_HINT.test(head) ? 3 : 1) * (el.tagName === "TEXTAREA" ? 2 : 1) / (1 + kids / 40) / (1 + links / 8);
      if (score > bestScore) { bestScore = score; best = t; }
    });
    return best ? { text: best.slice(0, 20000), how: "page", score: bestScore } : null;
  }

  // Patient and insurance details for a claim. Read only when the biller presses Create Claim.
  function readParty() {
    const out = {};
    const body = (document.body && document.body.innerText) || "";
    const ctlBy = (re) => {
      for (const el of document.querySelectorAll("input, select")) {
        let lab = el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.name || el.id || "";
        if (el.id) { const l = document.querySelector('label[for="' + el.id.replace(/"/g, "") + '"]'); if (l) lab = l.innerText + " " + lab; }
        if (re.test(lab)) { const v = el.tagName === "SELECT" ? (el.value ? el.options[el.selectedIndex].text : "") : el.value; if (v && !/^\(|^select|^none/i.test(v)) return v.trim(); }
      }
      return "";
    };
    const rx = (re) => { const m = body.match(re); return m ? m[m.length - 1].trim() : ""; };
    out.patient = ctlBy(/patient\s*name|^\s*patient\b/i);
    if (!out.patient) {
      const box = document.querySelector('[id*="banner" i], [class*="banner" i], [id*="patient" i], [class*="patient" i], [class*="demograph" i]');
      const b = box && box.querySelector("b, strong, h1, h2, h3");
      if (b && b.innerText.trim().length <= 60) out.patient = b.innerText.trim();
    }
    out.dob = ctlBy(/date of birth|\bdob\b|birth ?date/i) || rx(/\b(?:DOB|Date of birth)[:\s]+(\d{1,2}\/\d{1,2}\/\d{2,4}|\d{4}-\d{2}-\d{2})/i);
    out.sex = ctlBy(/\b(sex|gender)\b/i) || rx(/\b(?:Sex|Gender)[:\s]+(Male|Female|M|F|Other|Unknown)\b/i);
    out.insuredId = ctlBy(/member|subscriber|policy|insured id|insurance id/i) || rx(/\b(?:Member|Subscriber|Policy|Insured)\s*(?:ID|#|No\.?|Number)[:#\s]+([A-Z0-9-]{4,20})/i);
    out.provider = ctlBy(/rendering|provider|physician|attending|dentist|billing doctor/i);
    out.mrn = rx(/\b(?:MRN|Patient ID|Account(?: #| No\.?)?)[:#\s]+([A-Z0-9-]{3,20})/i);
    return out;
  }

  // Put codes into the EMR's empty code fields, as if typed, so the EMR saves them like any other edit.
  function fill(kind, codes) {
    const R = globalThis.__althaisRefs;
    const slots = ((R && R.empties[kind]) || []).filter((el) => el.isConnected && !el.value);
    const setter = (el, v) => {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);       // works with React and other frameworks too
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    };
    let n = 0;
    codes.forEach((c, i) => {
      if (!slots[i]) return;
      const item = typeof c === "string" ? { code: c } : c;
      setter(slots[i], item.code); n++;
      // dental: put the tooth, surfaces and quadrant in the same row as the code
      ["tooth", "surface", "quad"].forEach((k) => { if (item[k]) { const el = sameRow(slots[i], k); if (el && !el.value) setter(el, item[k]); } });
    });
    return { n, more: Math.max(0, codes.length - slots.length) };
  }
  const COL = { tooth: /^(tooth|tooth number|tooth no|tooth num|th|teeth)$/, surface: /^(surface|surfaces|surf|tooth surface)$/, quad: /^(quad|quadrant|arch)$/ };
  function sameRow(el, kind) {
    const tr = el.closest("tr"), tb = tr && tr.closest("table");
    if (!tb) return null;
    const head = tb.querySelector("thead tr") || tb.querySelector("tr");
    const norm = (t) => String(t || "").toLowerCase().replace(/[^a-z0-9 ]/g, " ").replace(/\s+/g, " ").trim();
    const i = Array.prototype.findIndex.call(head.children, (h) => COL[kind].test(norm(h.innerText)));
    const td = i >= 0 ? tr.children[i] : null;
    return td ? td.querySelector("input, textarea") : null;
  }

  // ---------------- messages ----------------
  chrome.runtime.onMessage.addListener((m, _s, reply) => {
    if (m.t === "scan") {
      try { const r = globalThis.__althaisParse({ keep: true }); delete r.diag; reply(r); } catch (e) { reply(null); }
      return;
    }
    if (m.t === "verdict") {
      verdict = m.verdict ? m : null;
      drawMarks();
      if (TOP) ui.result(m);
      return;
    }
    if (m.t === "focus") { focusFlag(m.i, m.code, m.codes); return; }
    if (m.t === "note") { reply(readNote()); return; }
    if (m.t === "party") { reply(readParty()); return; }
    if (m.t === "fill") {
      try { globalThis.__althaisParse({ keep: true }); } catch (e) {}
      const present = (k) => { const R = globalThis.__althaisRefs; return ((R && R.refs[k]) || []).map((el) => String(el.value || el.innerText || "").toUpperCase()).join(" "); };
      const icd = (m.icd || []).filter((c) => !present("icd").includes(c.toUpperCase()));
      const R0 = globalThis.__althaisRefs, rows = (R0 && R0.rows) || [];
      const cpt = (m.cpt || []).filter((c) => {
        if (typeof c !== "string" && c.tooth) return !rows.some((r) => r.code === c.code && r.tooth === String(c.tooth).toUpperCase());   // the same procedure can be on several teeth
        const code = typeof c === "string" ? c : c.code;
        return !present("cpt").includes(code.toUpperCase());
      });
      const a = fill("icd", icd), b = fill("cpt", cpt);
      reply({ icd: a.n, cpt: b.n, skipped: (m.icd || []).length - icd.length + (m.cpt || []).length - cpt.length, noRoom: a.more + b.more });
      return;
    }
    if (!TOP) return;
    if (m.t === "state") ui.state(m.state, m.text);
    if (m.t === "submitWarn") ui.submitWarn(m.n);
    if (m.t === "toggle") ui.toggle();
    if (m.t === "panel") ui.panel(m.open);
  });
  chrome.storage.onChanged.addListener((ch) => {
    if (ch.outlines) { outlines = ch.outlines.newValue !== false; drawMarks(); if (TOP) ui.render(); }
  });

  // ---------------- top frame: pill + card ----------------
  const ui = TOP ? makeUi() : null;

  window.__althaisTeardown = () => {
    try { mo.disconnect(); } catch (e) {}
    const m = document.getElementById("althais-marks"); if (m) m.remove();
    if (ui) ui.remove();
    verdict = null; boxes = [];
    window.__althaisContent = null; window.__althaisTeardown = null;
  };
  if (!TOP) { const wd = setInterval(() => { if (!alive()) { clearInterval(wd); window.__althaisTeardown && window.__althaisTeardown(); } }, 1500); }

  function makeUi() {
    const host = document.createElement("div");
    host.id = "althais-overlay";
    host.style.cssText = "all:initial;position:fixed;right:20px;bottom:20px;z-index:2147483000;will-change:transform;";
    const root = host.attachShadow({ mode: "closed" });
    root.innerHTML = `<style>
      :host{all:initial}
      *{box-sizing:border-box}
      .wrap{--brand:#1b1b1a;--link:#2d5bb4;--ink:#1b1b1a;--on-ink:#fff;--fg:#1b1b1a;--fg2:#4f4c47;--mut:#8a867f;--line:#e6e3dc;--line2:#efede9;--bg:#fff;--soft:#f5f4f0;--card2:#fbfaf7;
        --red:#b4322a;--red-bg:#fbeceb;--amb:#9a5a12;--amb-bg:#fbefdc;--grn:#2f7d4a;--grn-bg:#e8f3eb;--shadow:0 18px 48px rgba(27,27,26,.16),0 2px 8px rgba(27,27,26,.06);
        font:13px/1.5 Inter,ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased;color:var(--fg);position:relative}
      @media (prefers-color-scheme:dark){.wrap{--brand:#ecebe8;--link:#8fb2f5;--ink:#ecebe8;--on-ink:#121211;--fg:#ecebe8;--fg2:#bdbab3;--mut:#8d8981;--line:#2e2d2a;--line2:#272624;--bg:#1a1a19;--soft:#232220;--card2:#1f1f1d;
        --red:#f08b82;--red-bg:#2d1715;--amb:#e8ad62;--amb-bg:#2b2112;--grn:#6fcf8e;--grn-bg:#17271c;--shadow:0 18px 48px rgba(0,0,0,.5),0 2px 8px rgba(0,0,0,.3)}}
      button{font:inherit;color:inherit;cursor:pointer}
      .pill{display:flex;align-items:center;gap:9px;height:44px;padding:0 16px 0 7px;border-radius:22px;border:0;background:var(--ink);color:var(--on-ink);
        box-shadow:0 10px 30px rgba(27,27,26,.22),0 2px 6px rgba(27,27,26,.12);user-select:none;touch-action:none;transition:box-shadow .2s,transform .2s,padding .2s}
      .pill:hover{transform:translateY(-1px);box-shadow:0 14px 36px rgba(27,27,26,.26),0 2px 6px rgba(27,27,26,.12)}
      .pill:active{transform:translateY(0) scale(.98)}
      .pill:focus-visible,.x:focus-visible,.btn:focus-visible,.lnk:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
      .m{width:30px;height:30px;border-radius:9px;background:var(--on-ink);display:grid;place-items:center;flex:none;position:relative}
      .m i,.mk{display:block;background:var(--ink);-webkit-mask:url(data:image/png;base64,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) center/contain no-repeat;mask:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAHj0lEQVR42uWba6gVVRTHf3tmrppdK5JSy0TMR2T0IUwLe5BYWUJGESaV9rSIQHrYh6QHpaE9IRWCiqQgu34os8IyexhJlpFWiL3Ibi8xzLA07d4zZ/owa8NyNzNnZs5cH/cODGfOPPbstdZ/vfcYoD9wOBABhn23tHPIeX2sr6VtJmGcpGvu9UbvyjpHyrMG2GuAhcBkoA549IzN0rouEOm3Jkigu28R0BoAofwJAT8nlA/VzSgEGKAWqAumB6DAOPQSKGlHsn8D3F7AsOEMWk84HzWYUNRg3ChFOFGDZ+zmCcJnAxPkOLAMcCexE/ismyJgm8u4IIGzvuymG9kCX6Te4l4IUogMuxkDLE3/U5We4vdTXaFXwLB0Jy+wj3XsacFPQwaYAyGJA4WIYD9Cz1NxQl0JwHPOlWVeVBUDoi4gPEyxwppwX46jojBuQgWioAvh6SvC+wHnAGcBw4GjZTLbgPXAG8D3OSJHgD4pqfK/ZdATdHHg0QrcBEwHjk+593zgDuBpYL4Ke5OIXASMBzoVslqANmCBem9TCKgK8ucB80TiADXF8N+AXcAJwGGyz5J7Z8pErTpYGzESmJqCjvdLqkClgZBNhkIhpk0IClXy8TkwDThbkpJzpSBj75kM3C/HnuOpLPE19VsHPpXdNJB+4uZVpPNGSWoeMEdll0aguQy4BHgX+BvoAH4EHgJuEQaFcjxGMS0E+gKXq7E8tb+g1I4yDKhS5x8GblQStBBeCdwmuhsotHhAL2A5MFflJnc7un8hcJwaty7v3CZjk1P6iYFQ1KQXCASOsxTxvqq6tAvxluiaQkddMWWhqAjiMU6Va4gRdd1nBLwmaPJLusfIq0DyNTF4cxRsdeVljppkPUUqdl+gBDNNnh8NjHNgbhG3tGBsEFWpAhY9RwFPKrgblU6/B6xSjMpKVT3gA2CjjDVBfq9QtkBDfR2wSanEfvcCNqydDQxyyuqWOY+UYOgrMvYQkfykFGG9WEKIlSHAcn0EMMOBp5XQWtFpL6eBslJcpezCA8BQx8v4wFbgrQLGL1WIXhPSj4BbxYrXHb0HWKImTk4GGGAL8K2MP8Zxb9b4vQr8U8L4RVUYQSvRAcAUR/rWDmwDVqt+Q1E1+Fr+d6a427aSiVG9ChWwz1wssX6opG6bLKtLSsiO81OCS9bGb3NB41epDbAvnZxQrzcqNm+m0bIj41pbE3NvmgHW8h8LnKbCUTu4L2npRhXolNlaEibuA9sLRn6V2wB7/2iBf91prETAr2Kly+iovf+khDghkrrBziZUK3RVyytZyxueYFTshNpVvl50kqGkxuMdD2KN7MsHS1F0SMbgW0vmFHYuY6R4UndiiI3AhrJpb1YcYEpwsH/GPdtLMsDef1GKy1qmbEFlW9lAqHcGkTtLBlY1gf8kBX9L8G5gRZovr1oF8ujtnoqrthaJZwCDFfxt5LcC+D0jo2w6oysK0x0ZxB7RhHQuc6Rsx9/URQs4Et2gl0OS7RnXjiwB/1DsyiRV9tLbWOVm08bwq0qGTA54b06ow9nnBhVUBTvGpcI83ZoPFAP6OmG3O6+wKgSYHGHwJuCPlPV7w1TSYnKG1oFKq3VW2SHHA8U+uNmlVYuBwJllvE8ZN+iLpV8rkw+dyQwlrvfnmYw1ahdI9KfLYx8DzygGX5eQe9iIcC7wVAEvEFVRElvqGCary72IW2CNagFGEXGXE04D3Au8rfKPiSLlmryjlxyfLInZdzloSiyJFa0K6/rdVykVn6k5kiGrJtOBU5xO0BLgC+K+wS6VdC0GRolqdIi9WSzXthSwYabZUNhK+0FnYAvJccRdn3rSwiRVSh8hko6Uem0m7g4FElavV4wfLNng48R9xHckMTPAl2UDIZPBAJOBAh9YAzwn43Q6L5ovVr1TmBDIbivEA0TSraqc/hdxb2GPevebjrD6AdcA18sYdWAv8FGOSDExHS7bGLEFyvuIy9+WMPv8icBL8tsp12pC7FjipsYIVQDdC9xA3CbXZfTXgT+Vx4lUL9FmnWskDS9aJUpdIGFyLlSwXmAGcet6ipOtnS7lseWSybUQd30mKdS0iEu9GfjQaXH7QvzzxC30TjF+gWqQIu/OI7x6nvUBRd2i9dczibu0dxIvgLBMbAWukt2tKgeCnnuAH5RtcJe1LxJLP8pBmS8q+EmOtQGJ7rCK7nCk3OGzYvweI15znBYR7hLCrwWuFOKTukeRuv9qqQno7vBSMaJ5oV/Pu1K0bJrpS9b2KPAE8aKGkeKu+gghv0gk+XPCuoKsfkG7oGAicIy44A00tzqt8lVioUpMauLSNjeIQsOc9sbajJUJ2WxU5SKpKtBQc75BMAnd4KJ5fT1juV1RpJosBJgKGRF1AXPDKpfJpRnBHvP9UFpFqLsumI7yxgFegYDoUBG0l5QOB12gZwfj1uH8ZiKgt0RcUYY6mIpVpauR5osLHeDOP0jwy8Mk1z+U9No0+NwXFXrrAqoJnDKUfTiAbv3RxD42wO8BRCeV0CPAC4j7+Xud9bkHamLRfv54eo8tKR/RwPKbBp+hR2k1twZ6Sc5P4KOCY2V9hq9zi93/Ac03W/fhWw7bAAAAAElFTkSuQmCC) center/contain no-repeat}
      .m i{width:20px;height:20px}
      .m::after{content:"";position:absolute;right:-3px;bottom:-3px;width:10px;height:10px;border-radius:50%;background:var(--dot,transparent);box-shadow:0 0 0 2.5px var(--ink);transition:background .2s}
      .pill b{font-weight:500;font-size:13.5px;letter-spacing:-.005em;white-space:nowrap}
      .n{min-width:20px;height:20px;padding:0 6px;border-radius:10px;font:600 11.5px/20px Inter,ui-sans-serif,system-ui,sans-serif;text-align:center;color:#fff;background:var(--dotc,var(--red))}
      .wrap.idle .pill,.wrap.off .pill,.wrap.dot .pill{padding:0 7px;width:44px;justify-content:center}
      .wrap.idle .pill b,.wrap.idle .n,.wrap.off .pill b,.wrap.dot .pill b{display:none}
      .wrap.dot .n{position:absolute;top:-5px;right:-5px;min-width:18px;height:18px;line-height:18px;font-size:10.5px;padding:0 5px;box-shadow:0 0 0 2px var(--bg)}
      .wrap.clean{--dot:#4cc27a}.wrap.review{--dot:#f0a63c;--dotc:#c27717}.wrap.fix{--dot:#ef5d52;--dotc:#c9352b}
      .wrap.checking .m::after{background:#9db7ea;animation:blink 1s ease-in-out infinite}
      @keyframes blink{50%{opacity:.35}}
      .wrap.shake .pill{animation:shake .5s ease 2}
      @keyframes spin{to{transform:rotate(1turn)}}
      @keyframes shake{0%,100%{transform:none}20%,60%{transform:translateX(-5px)}40%,80%{transform:translateX(5px)}}
      .card[hidden]{display:none}
      .card{position:absolute;right:0;bottom:56px;width:404px;max-width:calc(100vw - 24px);max-height:min(74vh,620px);display:flex;flex-direction:column;
        background:var(--bg);border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow);overflow:hidden;
        transform-origin:bottom right;animation:in .18s cubic-bezier(.2,.8,.2,1)}
      .wrap.down .card{bottom:auto;top:48px;transform-origin:top right}
      .wrap.left .card{right:auto;left:0;transform-origin:bottom left}
      @keyframes in{from{opacity:0;transform:translateY(8px) scale(.97)}}
      .hd{display:flex;align-items:center;gap:11px;padding:14px 12px 12px 16px}
      .hd .ic{width:32px;height:32px;border-radius:10px;display:grid;place-items:center;flex:none;background:var(--soft);color:var(--fg2)}
      .hd .ic svg{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
      .wrap.clean .hd .ic{background:var(--grn-bg);color:var(--grn)} .wrap.review .hd .ic{background:var(--amb-bg);color:var(--amb)} .wrap.fix .hd .ic{background:var(--red-bg);color:var(--red)}
      .ttl{flex:1;min-width:0}.ttl b{display:block;font-size:15px;font-weight:500;letter-spacing:-.01em}.ttl span{display:block;font-size:12px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
      .score{font:600 15px/1 Inter,ui-sans-serif,system-ui,sans-serif;color:var(--fg2);font-variant-numeric:tabular-nums}.score small{font-size:10px;color:var(--mut)}
      .tally{font-weight:500;font-size:12px;white-space:nowrap;padding:2px 9px;border-radius:99px;background:var(--soft);color:var(--fg2)}
      .wrap.fix .tally{background:var(--red-bg);color:var(--red)} .wrap.review .tally{background:var(--amb-bg);color:var(--amb)}
      .x{border:0;background:none;width:30px;height:30px;border-radius:8px;display:grid;place-items:center;color:var(--mut)}.x:hover{background:var(--soft);color:var(--fg)}
      .x svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
      .warn{margin:10px 12px 0;padding:9px 11px;border-radius:8px;background:var(--red-bg);color:var(--red);font-weight:600;font-size:12.5px}
      .list{overflow:auto;padding:4px 0}
      .it{display:grid;grid-template-columns:auto 1fr;gap:4px 10px;padding:11px 16px;border-bottom:1px solid var(--line2)}
      .it:last-child{border-bottom:0}
      .chip{grid-row:span 3;align-self:start;margin-top:1px;font:500 11px/19px Inter,ui-sans-serif,system-ui,sans-serif;padding:0 8px;border-radius:99px}
      .chip.error{background:var(--red-bg);color:var(--red)} .chip.warn{background:var(--amb-bg);color:var(--amb)} .chip.info{background:var(--soft);color:var(--fg2)}
      .msg{color:var(--fg)} .fix{color:var(--fg2);font-size:12px}
      .lnk{justify-self:start;border:0;background:none;padding:0;color:var(--link);font-weight:500;font-size:12px}
      .lnk:hover{text-decoration:underline}
      .empty{padding:20px 18px;color:var(--fg2)}
      .empty b{display:block;color:var(--fg);margin-bottom:3px;font-weight:500}
      .ft{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 14px;border-top:1px solid var(--line2);background:var(--card2)}
      .btn{border:1px solid var(--line);background:var(--bg);border-radius:9px;height:32px;padding:0 12px;font-weight:500;font-size:12.5px;display:inline-flex;align-items:center;gap:6px}
      .btn:hover{background:var(--soft)}
      .sw{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--fg2);cursor:pointer}
      .sw input{accent-color:var(--brand);margin:0}
      .sp{flex:1}
      .kbd{font:11px ui-monospace,Menlo,Consolas,monospace;color:var(--mut)}
      .hide{border:0;background:none;color:var(--mut);font-size:12px;padding:0}.hide:hover{color:var(--fg);text-decoration:underline}
      .wrap .card[data-view=code] .hd b,.wrap .card[data-view=claim] .hd b,.wrap .card[data-view=fill] .hd b,.wrap .pane b{color:var(--fg)}
      .wrap .card[data-view=code] .hd .ic,.wrap .card[data-view=claim] .hd .ic,.wrap .card[data-view=fill] .hd .ic{background:var(--soft);color:var(--fg2)}
      .card::before{content:"";position:absolute;left:0;right:0;top:0;height:3px;background:var(--ag,transparent);z-index:2;pointer-events:none}
      .wrap.clean .card{--ag:var(--grn)} .wrap.review .card{--ag:var(--amb)} .wrap.fix .card{--ag:var(--red)}
      .wrap .card[data-view=fill]{--ag:#378add} .wrap .card[data-view=code]{--ag:#1d9e75} .wrap .card[data-view=claim]{--ag:#d4537e}
      .wrap .card[data-view=code] .hd .ic,.wrap .card[data-view=claim] .hd .ic,.wrap .card[data-view=fill] .hd .ic{background:color-mix(in srgb,var(--ag) 14%,transparent);color:var(--ag)}
      .tabs{display:flex;gap:2px;margin:0 14px 10px;padding:3px;border-radius:10px;background:var(--soft);border:1px solid var(--line2)}
      .tabs button{flex:1;border:0;background:none;padding:6px 6px;border-radius:7px;font-weight:500;font-size:12.5px;color:var(--fg2);white-space:nowrap;transition:background .15s,color .15s}
      .tabs button:hover{color:var(--fg)}
      .tabs button[aria-selected="true"]{background:var(--bg);color:var(--fg);box-shadow:0 1px 2px rgba(27,27,26,.08),0 0 0 1px var(--line2)}
      .tabs button:focus-visible{outline:2px solid var(--link);outline-offset:-2px}
      .pane{overflow:auto;padding:4px 16px 14px;display:flex;flex-direction:column;gap:10px;border-top:1px solid var(--line2);padding-top:12px}
      .pane>*{flex-shrink:0}
      .lede{color:var(--fg2);font-size:12.5px;margin:0}
      .note2{color:var(--mut);font-size:11.5px;margin:0}
      .bad{color:var(--red);font-size:12.5px;margin:0}
      .ok2{color:var(--grn);font-size:12.5px;margin:0;font-weight:600}
      .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
      .btn.pri{background:var(--ink);border-color:var(--ink);color:var(--on-ink)}.btn.pri:hover{background:var(--ink);opacity:.9}
      .btn:disabled{opacity:.55;cursor:default}
      .cd{display:grid;grid-template-columns:auto 1fr auto;gap:2px 9px;padding:9px 0;border-top:1px solid var(--line)}
      .cd:first-child{border-top:0}
      .cd input{margin:3px 0 0;accent-color:var(--brand)}
      .cd .cc{font:700 13px ui-monospace,Menlo,Consolas,monospace}
      .cd .ty{font:700 9.5px/16px system-ui,sans-serif;letter-spacing:.04em;text-transform:uppercase;color:var(--mut);margin-left:6px}
      .cd .pc{font:600 11.5px ui-monospace,Menlo,monospace;color:var(--mut)}
      .cd .ds{grid-column:2/4;color:var(--fg)}
      .cd .why{grid-column:2/4;color:var(--fg2);font-size:12px}
      .cd .gap{grid-column:2/4;color:var(--amb);font-size:12px}
      .fg{display:grid;grid-template-columns:1fr 1fr;gap:8px}
      .fg label,.ln label{display:grid;gap:3px;font-size:11px;font-weight:600;color:var(--mut);text-transform:uppercase;letter-spacing:.03em}
      .fg label.w{grid-column:1/3}
      .fg input,.ln input,.fg select,.inp{font:13px Inter,ui-sans-serif,system-ui,sans-serif;color:var(--fg);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:7px 9px;width:100%;text-transform:none;letter-spacing:0}
      .fg input:focus,.ln input:focus,.inp:focus{outline:2px solid color-mix(in srgb,var(--link) 35%,transparent);outline-offset:0;border-color:var(--link)}
      .ln{display:grid;grid-template-columns:1.3fr .7fr .6fr 1fr auto;gap:6px;align-items:end}
      .ln.dn{grid-template-columns:1.1fr .65fr .65fr .6fr .9fr auto}
      .cd .tt{font:600 11.5px ui-monospace,Menlo,monospace;color:var(--brand);margin-left:7px}
      .svc td.dim{color:var(--red)}
      .ln .x2{border:0;background:none;color:var(--mut);padding:6px 4px}
      .mono{font-family:ui-monospace,Menlo,Consolas,monospace}
      .sec{font-weight:700;font-size:12px;color:var(--fg2);margin:4px 0 -2px}
      .bl{border-left:3px solid var(--amb);padding:4px 0 4px 9px;font-size:12.5px}
      .bl.e{border-color:var(--red)}
      .bl b{display:block}
      .warnbox{background:var(--amb-bg);color:var(--amb);border-radius:8px;padding:8px 10px;font-size:12px}
      .info{background:var(--soft);border-radius:8px;padding:7px 10px;font-size:12px;color:var(--fg2);margin:0}
      .pv{border:1px solid var(--line);border-radius:10px}
      .pvh{border-radius:10px 10px 0 0}.svc tfoot td:first-child{border-bottom-left-radius:10px}.svc tfoot td:last-child{border-bottom-right-radius:10px}
      .pvh{display:flex;justify-content:space-between;align-items:center;gap:8px;background:var(--soft);padding:8px 11px;border-bottom:1px solid var(--line)}
      .pvh span{font:700 10.5px system-ui,sans-serif;letter-spacing:.05em;text-transform:uppercase;color:var(--mut)}
      .pvg{display:grid;grid-template-columns:1fr 1fr;gap:8px 12px;padding:10px 11px}
      .kv{display:grid;gap:1px;min-width:0}.kv span{font-size:10.5px;font-weight:600;text-transform:uppercase;letter-spacing:.03em;color:var(--mut)}
      .kv b{font-weight:600;overflow-wrap:anywhere}
      .wrap .pane .miss{color:var(--red);font-weight:600}
      .pvs{font:700 10.5px system-ui,sans-serif;letter-spacing:.05em;text-transform:uppercase;color:var(--mut);padding:8px 11px 4px;border-top:1px solid var(--line)}
      .dxl{list-style:none;margin:0;padding:0 11px 8px;display:grid;gap:3px}
      .dxl .ltr{display:inline-block;width:18px;color:var(--mut);font-weight:700}
      .svc{width:100%;border-collapse:collapse;font-size:12.5px}
      .svc th{font-size:10.5px;color:var(--mut);text-align:left;font-weight:600;padding:3px 11px}
      .svc td{padding:5px 11px;border-top:1px solid var(--line);vertical-align:top}
      .svc td small{display:block;color:var(--mut);font-size:11px}
      .svc .r{text-align:right}
      .svc tfoot td{font-weight:700;background:var(--soft)}
      .pane > p.miss{margin:0 11px}
      .spin2{width:14px;height:14px;border-radius:50%;border:2px solid var(--line);border-top-color:var(--fg);animation:spin .8s linear infinite;display:inline-block;vertical-align:-2px;margin-right:6px}
      .plist{display:flex;flex-direction:column;gap:2px;max-height:210px;overflow:auto;margin:-2px -6px 0;padding:2px}
      .prow{display:flex;align-items:center;gap:10px;width:100%;text-align:left;border:0;background:none;border-radius:10px;padding:7px 8px;color:var(--fg)}
      .prow:hover{background:var(--soft)}
      .prow.sel{background:var(--soft);box-shadow:inset 0 0 0 1px var(--line)}
      .prow .av{width:30px;height:30px;border-radius:9px;background:var(--card2);border:1px solid var(--line);display:grid;place-items:center;font-size:11px;font-weight:600;color:var(--fg2);flex:none}
      .prow.sel .av{background:var(--ink);border-color:var(--ink);color:var(--on-ink)}
      .prow b{display:block;font-weight:500;font-size:13px}.prow small{display:block;color:var(--mut);font-size:11.5px;font-variant-numeric:tabular-nums}
      .prow .ck{margin-left:auto;color:var(--fg);opacity:0}.prow.sel .ck{opacity:1}
      .prow .ck svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round;display:block}
      .acts{display:grid;grid-template-columns:1fr 1fr;gap:8px}
      .acts .btn{justify-content:center;height:36px;font-size:13px}
      .sel2{display:flex;gap:8px}.sel2 .inp{flex:1;min-width:0}
      select.inp{appearance:none;-webkit-appearance:none;background-image:linear-gradient(45deg,transparent 50%,var(--mut) 50%),linear-gradient(135deg,var(--mut) 50%,transparent 50%);background-position:calc(100% - 14px) 50%,calc(100% - 9px) 50%;background-size:5px 5px;background-repeat:no-repeat;padding-right:26px}
      .afm{margin:0;border-radius:10px;padding:9px 11px;font-size:12.5px;line-height:1.45}
      .afm.ok{background:var(--grn-bg);color:var(--grn)}.afm.err{background:var(--red-bg);color:var(--red)}.afm.busy{background:var(--soft);color:var(--fg2)}
      .afm b{font-weight:600}
      .tip{display:flex;gap:7px;align-items:flex-start;color:var(--mut);font-size:11.5px;margin:0}
      .tip svg{width:14px;height:14px;flex:none;margin-top:1px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
      @media (prefers-reduced-motion:reduce){.card,.wrap.checking .m::after,.wrap.shake .pill,.spin2{animation:none}.pill{transition:none}}
    </style>
    <div class="wrap idle" id="w">
      <div class="card" id="card" role="dialog" aria-label="Althais claim check" hidden></div>
      <button class="pill" id="pill" type="button" aria-expanded="false"><span class="m"><i></i></span><b id="lbl">Althais</b><span class="n" id="n" hidden></span></button>
    </div>`;
    const $ = (id) => root.getElementById(id);
    const w = $("w"), pill = $("pill"), card = $("card");
    let state = "idle", stateText = "", last = null, open = false, warnN = 0, hidden = false, offHost = false, panelOpen = false;
    let mode = "check";                                                   // check | code | claim
    const cs = { busy: false, err: "", res: null, picked: {}, done: "", info: "", bound: "", label: "" };          // Code note
    const ks = { busy: false, err: "", form: null, out: null, preview: null, done: "", info: "", dirty: false, auto: false, key: "" };   // Create claim
    const call = (msg) => new Promise((res) => { try { chrome.runtime.sendMessage(msg, (r) => { void chrome.runtime.lastError; res(r || { ok: false, error: "The extension didn't answer. Reload the page." }); }); } catch (e) { res({ ok: false, error: "The extension was updated. Reload the page." }); } });
    const hostKey = "pos:" + location.host;

    // position: the bottom-left or bottom-right corner of the EMR, remembered per site. Drag the pill anywhere; on release it
    // glides to the nearer corner (FLIP: measure, re-anchor, animate the difference), so it never sits on top of the EMR's content.
    const cornerKey = "corner:" + location.host;
    let side = "right";
    function anchor() {
      host.style.bottom = "20px"; host.style.top = "auto";
      if (side === "left") { host.style.left = "20px"; host.style.right = "auto"; } else { host.style.right = "20px"; host.style.left = "auto"; }
      w.classList.toggle("left", side === "left");
    }
    chrome.storage.local.get([cornerKey, hostKey, "offHosts"], (s) => {
      side = s[cornerKey] || (s[hostKey] && s[hostKey].r > innerWidth / 2 ? "left" : "right");
      anchor();
      offHost = (s.offHosts || []).includes(location.host);
      render();
    });
    function orient() { w.classList.toggle("left", side === "left"); }
    let drag = null;
    pill.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      drag = { x: e.clientX, y: e.clientY, moved: false };
      host.style.transition = "none";
      pill.setPointerCapture(e.pointerId);
    });
    pill.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < 5) return;
      if (!drag.moved && open) setOpen(false);
      drag.moved = true;
      host.style.transform = "translate(" + dx + "px," + dy + "px)";
    });
    pill.addEventListener("pointerup", (e) => {
      if (!drag) return;
      const moved = drag.moved;
      drag = null;
      if (!moved) { host.style.transform = ""; setOpen(!open); return; }
      const before = host.getBoundingClientRect();
      side = e.clientX < innerWidth / 2 ? "left" : "right";
      host.style.transform = "";
      anchor();
      const after = host.getBoundingClientRect();
      host.style.transform = "translate(" + (before.left - after.left) + "px," + (before.top - after.top) + "px)";
      void host.offsetWidth;
      host.style.transition = "transform .38s cubic-bezier(.2,.9,.25,1)";
      host.style.transform = "translate(0,0)";
      setTimeout(() => { host.style.transition = ""; host.style.transform = ""; }, 420);
      chrome.storage.local.set({ [cornerKey]: side });
    });
    pill.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen(!open); } });
    root.addEventListener("keydown", (e) => { if (e.key === "Escape" && open) { setOpen(false); pill.focus(); } });
    addEventListener("resize", orient);

    function setOpen(v) {
      open = v; if (!v) warnN = 0;
      if (v && mode === "check" && !(last && last.verdict) && state !== "unpaired") mode = "fill";   // no claim on screen: open on Autofill
      pill.setAttribute("aria-expanded", String(v)); render(true);
    }

    const ICON = {
      clean: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
      review: '<svg viewBox="0 0 24 24"><path d="M12 8v5M12 16.5v.5"/></svg>',
      fix: '<svg viewBox="0 0 24 24"><path d="M7 7l10 10M17 7L7 17"/></svg>',
      idle: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="7"/></svg>',
      // Same symbols as the Ops console's agents (static/ops/agents.js): Autofill, Medical Coding Employee, Claims Employee.
      fill: '<svg viewBox="0 0 24 24"><path d="M4 8h13l-3-3M20 16H7l3 3"/></svg>',
      code: '<svg viewBox="0 0 24 24"><path d="M8 4H7a2 2 0 0 0-2 2v4l-1.5 2L5 14v4a2 2 0 0 0 2 2h1M16 4h1a2 2 0 0 1 2 2v4l1.5 2-1.5 2v4a2 2 0 0 1-2 2h-1"/></svg>',
      claim: '<svg viewBox="0 0 24 24"><path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5z"/><path d="M14 3.5v5h5M9 13h6M9 16.5h4"/></svg>',
    };
    const TITLE = { clean: "Ready to submit", review: "Worth a look", fix: "Fix before submitting" };
    const CLOSE = '<button class="x" id="close" type="button" aria-label="Minimize"><svg viewBox="0 0 24 24"><path d="M6 12h12"/></svg></button>';

    function render(force) {
      if (offHost || hidden) { host.style.display = "none"; return; }
      host.style.display = "";
      const v = last && last.verdict;
      const cls = state === "result" && v ? v : state === "checking" ? (v || "idle") + " checking" : state === "unpaired" || state === "error" ? "review" : "idle";
      w.className = "wrap " + cls + (side === "left" ? " left" : "") + (warnN ? " shake" : "") + (panelOpen && !open ? " dot" : "");
      const issues = last ? last.flags.filter((x) => x.severity === "error" || x.severity === "warn").length : 0;
      $("lbl").textContent = state === "unpaired" ? "Connect Althais" : state === "error" ? "Althais can't check" : v === "clean" ? "Ready to submit" : v === "review" ? "Worth a look" : v === "fix" ? "Fix first" : "Althais";
      $("n").hidden = !(v && v !== "clean" && issues && state !== "unpaired");
      $("n").textContent = issues;
      pill.title = state === "idle" ? "Althais: open a claim and it's checked automatically" : "Althais claim check (Alt+Shift+A)";
      pill.setAttribute("aria-label", "Althais: " + $("lbl").textContent + (issues && v !== "clean" ? ", " + issues + " issues" : ""));
      card.hidden = !open;
      if (!open) return;
      if (mode !== "check" && !force && card.dataset.view === mode) return;     // never wipe what the biller is typing
      card.dataset.view = mode;
      if (mode === "fill" && state !== "unpaired") return renderFill();
      if (mode === "code" && state !== "unpaired") return renderCode();
      if (mode === "claim" && state !== "unpaired") return renderClaim();
      let h = "";
      if (state === "unpaired") {
        h = head("idle", "Connect this browser", "Althais isn't connected yet") +
          '<div class="empty"><b>One step to finish setup</b>Open Althais, go to Revenue › Connect EMR › Browser Extension, and press Connect This Browser.</div>';
      } else if (state === "error" && !v) {
        h = head("review", "Couldn't check this claim", stateText || "Try again in a moment") + '<div class="empty">' + esc(stateText) + "</div>";
      } else if (!v) {
        h = head("idle", "No claim on this screen", location.host) + TABS() +
          '<div class="empty"><b>Open a claim</b>Althais reads the codes, payer, date and charge on claim screens and checks them automatically.</div>';
      } else {
        const f = last.fields || {};
        const meta = [f.claim_id && "Claim " + f.claim_id, f.payer, f.dos].filter(Boolean).join(" · ") || location.host;
        const errs = last.flags.filter((x) => x.severity === "error").length, warns = last.flags.filter((x) => x.severity === "warn").length;
        h = head(v, TITLE[v], meta, v === "clean" ? last.score : null, errs ? errs + " to fix" : warns ? warns + " to check" : "") + TABS();
        if (warnN) h += '<div class="warn" role="alert">This claim still has ' + warnN + " problem" + (warnN === 1 ? "" : "s") + " to fix before it goes out.</div>";
        if (!last.flags.length) h += '<div class="empty"><b>No problems found</b>This is a pre-submission check, not a guarantee of payment.</div>';
        else {
          const order = { error: 0, warn: 1, info: 2 };
          const items = last.flags.map((x, i) => ({ x, i })).sort((a, b) => order[S.sev(a.x.severity)] - order[S.sev(b.x.severity)]);
          h += '<div class="list">' + items.map(({ x, i }) => {
            const s = S.sev(x.severity), fix = S.FIX[x.code], kind = S.KIND_OF[x.code];
            return '<div class="it"><span class="chip ' + s + '">' + { error: "Fix", warn: "Check", info: "Note" }[s] + '</span><div class="msg">' + esc(x.message) + "</div>" +
              (fix ? '<div class="fix">' + esc(fix) + "</div>" : "<div></div>") +
              (kind && outlines ? '<button class="lnk" type="button" data-focus="' + i + '">Show on page</button>' : "<div></div>") + "</div>";
          }).join("") + "</div>";
        }
      }
      h += '<div class="ft"><button class="btn" id="re" type="button">Re-check</button><label class="sw"><input type="checkbox" id="ol"' + (outlines ? " checked" : "") +
        '> Outline fields</label><span class="sp"></span><button class="hide" id="off" type="button">Hide on this site</button></div>';
      card.innerHTML = h;
      root.getElementById("close").onclick = () => { setOpen(false); pill.focus(); };
      root.getElementById("re").onclick = () => { state = "checking"; render(); send({ t: "recheck" }); };
      root.getElementById("ol").onchange = (e) => chrome.storage.local.set({ outlines: e.target.checked });
      root.getElementById("off").onclick = () => {
        chrome.storage.local.get(["offHosts"], (s) => {
          const list = (s.offHosts || []).filter((x) => x !== location.host).concat(location.host);
          chrome.storage.local.set({ offHosts: list });
        });
      };
      card.querySelectorAll("[data-focus]").forEach((b) => (b.onclick = () => send({ t: "focus", i: +b.dataset.focus })));
      wireTabs();
    }

    // ---------- tabs ----------
    function TABS() {
      return '<div class="tabs" role="tablist">' + [["check", "Check"], ["fill", "Autofill"], ["code", "Code note"], ["claim", "New claim"]].map(([k, l]) =>
        '<button type="button" role="tab" data-mode="' + k + '" aria-selected="' + (mode === k) + '">' + l + "</button>").join("") + "</div>";
    }
    function wireTabs() {
      card.querySelectorAll("[data-mode]").forEach((b) => (b.onclick = () => {
        mode = b.dataset.mode;
        if (mode === "claim" && ks.auto && !ks.form && !ks.busy) { const i = ks.pendingInfo; ks.pendingInfo = ""; startClaim(i); return; }   // pick up the claim now on screen
        render(true);
      }));
    }
    function frame(title, meta, body, kind) {
      card.innerHTML = head(kind || "idle", title, meta) + TABS() + '<div class="pane">' + body + "</div>";
      root.getElementById("close").onclick = () => { setOpen(false); pill.focus(); };
      wireTabs();
    }

    // ---------- Autofill: fill a patient's details into this page, or capture them from it ----------
    const af = { sets: null, set: "", q: "", items: [], sel: "", msg: "", kind: "", over: false, busy: false };
    const CHECK = '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
    const ini = (n) => String(n || "?").split(/[\s,]+/).filter(Boolean).slice(0, 2).map((x) => x[0]).reverse().join("").toUpperCase();
    function afMsg(t, kind) { af.msg = t; af.kind = kind || ""; const m = root.getElementById("afMsg"); if (m) { m.hidden = !t; m.className = "afm " + af.kind; m.innerHTML = t; } }
    function afList() {
      const box = root.getElementById("afList"); if (!box) return;
      if (!af.items.length) { box.innerHTML = '<p class="note2" style="padding:6px 8px">' + (af.sets && !af.sets.length ? "No records yet. Upload a spreadsheet in Althais (Clinic tools › Autofill), or capture a patient from a chart." : af.q ? "Nobody matches." : "No patients in this set.") + "</p>"; return; }
      box.innerHTML = af.items.map((it) => {
        const p = String(it.label).split(" · "), name = p.shift();
        return '<button type="button" class="prow' + (String(it.index) === af.sel ? " sel" : "") + '" data-i="' + esc(it.index) + '"><span class="av">' + esc(ini(name)) + '</span><span><b>' + esc(name) + "</b><small>" + esc(p.join(" · ")) + '</small></span><span class="ck">' + CHECK + "</span></button>";
      }).join("");
      box.querySelectorAll(".prow").forEach((b) => (b.onclick = () => { af.sel = b.dataset.i; afKeep(); afList(); }));
      const on = box.querySelector(".prow.sel"); if (on) on.scrollIntoView({ block: "nearest" });
    }
    async function afSearch() {
      const r = await call({ t: "afSearch", set: af.set, q: af.q });
      if (!r.ok) return afMsg(esc(r.error), "err");
      af.items = r.v.items || [];
      if (!af.items.some((it) => String(it.index) === af.sel)) af.sel = af.items.length ? String(af.items[0].index) : "";
      afList();
    }
    const afKeep = () => chrome.storage.local.set({ afLast: { set: af.set, sel: af.sel } });
    async function afLoad(keepSet) {
      if (!keepSet && af.sets === null) { const st = await new Promise((r) => chrome.storage.local.get(["afLast"], r)); if (st.afLast) { af.set = String(st.afLast.set); af.sel = String(st.afLast.sel); keepSet = true; } }
      const r = await call({ t: "afSets" });
      if (!r.ok) { af.sets = []; afMsg(esc(r.error), "err"); return; }
      af.sets = r.v.sets || [];
      if (!keepSet || !af.sets.some((x) => String(x.id) === String(af.set))) af.set = af.sets.length ? String(af.sets[0].id) : "";
      const sel = root.getElementById("afSet");
      if (sel) sel.innerHTML = af.sets.map((x) => '<option value="' + esc(x.id) + '"' + (String(x.id) === String(af.set) ? " selected" : "") + ">" + esc(x.title) + " · " + x.count + "</option>").join("");
      await afSearch();
    }
    function renderFill() {
      const body = '<div class="sel2"><select class="inp" id="afSet" aria-label="Records"><option>Loading…</option></select></div>' +
        '<input class="inp" id="afQ" type="search" placeholder="Search by name, date of birth or MRN" value="' + esc(af.q) + '" aria-label="Search patients">' +
        '<div class="plist" id="afList" role="listbox" aria-label="Patients"><p class="lede"><span class="spin2"></span>Loading patients…</p></div>' +
        '<div class="acts"><button class="btn pri" id="afFill" type="button">Fill this page</button><button class="btn" id="afCap" type="button">Capture from this page</button></div>' +
        '<label class="sw"><input type="checkbox" id="afOver"' + (af.over ? " checked" : "") + "> Replace what's already typed</label>" +
        '<p class="afm ' + af.kind + '" id="afMsg"' + (af.msg ? "" : " hidden") + ">" + af.msg + "</p>" +
        '<p class="tip"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg>Fills and outlines the fields. Your team still presses the site\'s own Save or Submit.</p>';
      frame("Autofill", "Type a patient's details once, fill them anywhere", body, "fill");
      root.getElementById("afSet").onchange = (e) => { af.set = e.target.value; af.sel = ""; afSearch().then(afKeep); };
      let t = 0;
      root.getElementById("afQ").oninput = (e) => { af.q = e.target.value; clearTimeout(t); t = setTimeout(afSearch, 220); };
      root.getElementById("afOver").onchange = (e) => { af.over = e.target.checked; };
      // (hold the buttons themselves: inside a shadow root the event's target is cleared once the click is handled)
      const bFill = root.getElementById("afFill"), bCap = root.getElementById("afCap");
      bFill.onclick = async () => {
        if (af.busy) return; if (!af.sel) return afMsg("Pick a patient first.", "err");
        af.busy = true; bFill.disabled = true; afMsg('<span class="spin2"></span>Filling this page…', "busy");
        const r = await call({ t: "afFill", set: af.set, index: af.sel, over: af.over });
        af.busy = false; bFill.disabled = false;
        if (!r.ok) return afMsg(esc(r.error), "err");
        const v = r.v;
        afMsg("<b>Filled " + v.filled + " field" + (v.filled === 1 ? "" : "s") + "</b> for " + esc(v.label) + "." +
          (v.skipped.length ? " Left alone, already typed: " + esc(v.skipped.join(", ")) + "." : "") +
          (v.nomatch.length ? " No matching choice: " + esc(v.nomatch.join(", ")) + "." : "") +
          (v.saved ? "" : " Matched by label: set this page up once in the side panel to save it."), v.filled ? "ok" : "err");
      };
      bCap.onclick = async () => {
        if (af.busy) return;
        af.busy = true; bCap.disabled = true; afMsg('<span class="spin2"></span>Reading this page…', "busy");
        const r = await call({ t: "afCapture" });
        af.busy = false; bCap.disabled = false;
        if (!r.ok) return afMsg(esc(r.error), "err");
        af.set = String(r.v.set); af.q = ""; af.sel = String(r.v.index);
        const q = root.getElementById("afQ"); if (q) q.value = "";
        afKeep(); await afLoad(true);
        afMsg("<b>" + (r.v.created ? "Captured" : "Updated") + "</b> " + esc(r.v.label) + " (" + r.v.fields + " fields). Open the other system and press Fill this page.", "ok");
      };
      if (af.sets === null) afLoad(); else { afLoad(true); }
    }

    // ---------- Phase 1: code the visit note ----------
    function renderCode() {
      let b = "";
      if (cs.busy) b = '<p class="lede"><span class="spin2"></span>Reading the note and suggesting codes…</p>';
      else if (!cs.res) {
        b = (cs.info ? '<p class="info" role="status">' + esc(cs.info) + "</p>" : "") +
          '<p class="lede">Open the visit note (or select its text) and Althais suggests CPT and ICD-10 codes, each with the line from the note that supports it.</p>' +
          (cs.err ? '<p class="bad" role="alert">' + esc(cs.err) + "</p>" : "") +
          '<div class="row"><button class="btn pri" id="cn" type="button">Code this note</button></div>' +
          '<p class="note2">This sends the note text to Althais. Use synthetic notes until your practice has a signed agreement with Althais. A person must review every code.</p>';
      } else {
        const codes = cs.res.codes;
        if (!codes.length) b = '<p class="lede">No codes came back for this note. Check that the whole note is on screen, or select it and try again.</p><div class="row"><button class="btn" id="cn" type="button">Try again</button></div>';
        else {
          b = '<p class="note2">From the ' + (cs.res.how === "selection" ? "text you selected" : "note on screen") + ". Untick anything you don't want.</p><div>" + codes.map((c, i) => {
            const on = cs.picked[i] !== false;
            return '<label class="cd"><input type="checkbox" data-pick="' + i + '"' + (on ? " checked" : "") + '><span><span class="cc">' + esc(c.code) + "</span>" + (c.modifier ? '<span class="cc">-' + esc(c.modifier) + "</span>" : "") +
              (c.tooth || c.quad ? '<span class="tt">' + esc(c.tooth ? "#" + c.tooth + (c.surface ? " " + c.surface : "") : c.quad) + "</span>" : "") +
              '<span class="ty">' + esc(c.type === "CPT" || c.type === "CDT" ? c.type : "ICD-10") + '</span></span><span class="pc">' + (c.confidence != null ? Math.round(c.confidence) + "%" : "") + "</span>" +
              '<span class="ds">' + esc(c.description || "") + "</span>" + (c.justification ? '<span class="why">Because: ' + esc(c.justification) + "</span>" : "") +
              (c.documentation_gap ? '<span class="gap">Missing: ' + esc(c.documentation_gap) + "</span>" : "") + "</label>";
          }).join("") + "</div>" +
          (cs.done ? '<p class="ok2" role="status">' + esc(cs.done) + "</p>" : "") + (cs.err ? '<p class="bad" role="alert">' + esc(cs.err) + "</p>" : "") +
          '<div class="row"><button class="btn pri" id="cf" type="button">Fill into EMR</button><button class="btn" id="cu" type="button">Use in claim</button><button class="btn" id="cc" type="button">Copy</button><span class="sp"></span><button class="hide" id="cn" type="button">Code again</button></div>' +
          '<p class="note2">Fill into EMR types the picked codes into empty code fields on the claim screen. Check them and save in your EMR as usual.</p>';
        }
      }
      frame("Code this note", cs.res && cs.label ? "For claim " + cs.label : "Suggestions from the visit note", b, "code");
      const go = root.getElementById("cn");
      if (go) go.onclick = async () => {
        cs.busy = true; cs.err = ""; cs.done = ""; render(true);
        const r = await call({ t: "codeNote" });
        cs.busy = false;
        if (r.ok) { cs.res = r.v; cs.picked = {}; cs.info = ""; cs.bound = claimOnScreen && last ? claimKey(last.fields) : ""; cs.label = cs.bound && last.fields ? last.fields.claim_id || "" : ""; (r.v.codes || []).forEach((c, i) => { if (c.confidence != null && c.confidence < 60) cs.picked[i] = false; }); } else cs.err = r.error;
        render(true);
      };
      card.querySelectorAll("[data-pick]").forEach((x) => (x.onchange = () => { cs.picked[x.dataset.pick] = x.checked; }));
      const picked = () => (cs.res ? cs.res.codes.filter((c, i) => cs.picked[i] !== false) : []);
      const isProc = (c) => c.type === "CPT" || c.type === "CDT";
      // dental procedures carry their tooth, surfaces and quadrant so Fill and Create claim keep them together
      const split = () => ({ cpt: picked().filter(isProc).map((c) => c.type === "CDT" ? { code: c.code, tooth: c.tooth || "", surface: c.surface || "", quad: c.quad || "" } : c.code),
        icd: picked().filter((c) => !isProc(c)).map((c) => c.code) });
      const label = (x) => typeof x === "string" ? x : x.code + (x.tooth ? " #" + x.tooth + (x.surface ? " " + x.surface : "") : x.quad ? " " + x.quad : "");
      const f = root.getElementById("cf");
      if (f) f.onclick = async () => {
        const p = split(); f.disabled = true;
        const r = await call({ t: "fill", cpt: p.cpt, icd: p.icd });
        if (!r.ok) cs.err = r.error;
        else {
          const v = r.v, parts = [];
          if (v.icd) parts.push(v.icd + " diagnosis" + (v.icd === 1 ? "" : "es"));
          if (v.cpt) parts.push(v.cpt + " procedure" + (v.cpt === 1 ? "" : "s"));
          cs.err = ""; cs.done = parts.length ? "Filled " + parts.join(" and ") + ". Check them, then save in your EMR." + (v.skipped ? " " + (v.skipped === 1 ? "1 code was" : v.skipped + " codes were") + " already on the claim." : "")
            : v.skipped ? "Those codes are already on the claim." : "";
          if (!parts.length && !v.skipped) cs.err = "Couldn't find empty code fields on this screen. Open the claim's charge screen, or use Copy.";
        }
        render(true);
      };
      const cp = root.getElementById("cc");
      if (cp) cp.onclick = async () => {
        const p = split(), t = "Procedures: " + (p.cpt.map(label).join(", ") || "none") + "\nICD-10: " + (p.icd.join(", ") || "none");
        try { await navigator.clipboard.writeText(t); cs.done = "Copied."; } catch (e) { cs.err = "Couldn't copy. Select the codes and copy them instead."; }
        render(true);
      };
      const u = root.getElementById("cu");
      if (u) u.onclick = () => { const p = split(); ks.form = null; ks.seed = p; mode = "claim"; startClaim(); };
    }

    // ---------- Phase 2: create a claim in Althais ----------
    const POS = { "11": "Office", "19": "Off-campus outpatient hospital", "20": "Urgent care facility", "21": "Inpatient hospital", "22": "On-campus outpatient hospital", "23": "Emergency room, hospital", "02": "Telehealth", "10": "Telehealth at home" };
    const blankLine = () => ({ code: "", mod: "", units: 1, charge: "" });
    async function startClaim(info) {
      Object.assign(ks, { busy: true, err: "", out: null, preview: null, done: "", dirty: false, info: info || "", auto: true });
      render(true);
      const r = await call({ t: "claimPrefill" });
      ks.busy = false;
      if (!r.ok) { ks.err = r.error; render(true); return; }
      const p = r.v.party || {}, f = r.v.fields || {}, seed = ks.seed || {};
      let lines = (f.lines && f.lines.length ? f.lines : (f.cpt || []).map((c) => ({ code: c, mod: "", units: 1, charge: "" })));
      (seed.cpt || []).forEach((c) => {
        const it = typeof c === "string" ? { code: c } : c;
        const same = (l) => l.code === it.code && (!it.tooth || String(l.tooth || "").toUpperCase() === String(it.tooth).toUpperCase());
        const blank = lines.find((l) => l.code === it.code && "tooth" in it && !l.tooth);
        if (blank) Object.assign(blank, { tooth: it.tooth || "", surface: it.surface || blank.surface || "", quad: it.quad || blank.quad || "" });
        else if (!lines.some(same)) lines.push(Object.assign({ code: it.code, mod: "", units: 1, charge: "" }, it.tooth != null ? { tooth: it.tooth, surface: it.surface || "", quad: it.quad || "" } : {}));
      });
      if (!lines.length) lines = [blankLine()];
      const icd = [...new Set([...(f.icd || []), ...(seed.icd || [])])];
      ks.form = { patient: p.patient || "", dob: p.dob || "", sex: p.sex || "", insuredId: p.insuredId || "", mrn: p.mrn || "", payer: f.payer || "", provider: p.provider || "",
        svcDate: f.dos || "", pos: f.pos || "", claimId: f.claim_id || "", icd: icd.join(", "), lines };
      ks.key = claimKey(f) || ks.key;
      ks.seed = null;
      render(true);
    }
    function readForm() {
      if (!ks.form || ks.preview) return;
      const v = (id) => { const el = root.getElementById(id); return el ? el.value.trim() : ""; };
      ["patient", "dob", "sex", "insuredId", "payer", "provider", "svcDate", "pos", "claimId", "icd"].forEach((k) => { ks.form[k] = v("k_" + k); });
      const val = (row, k) => { const el = row.querySelector('[data-f="' + k + '"]'); return el ? el.value.trim() : ""; };
      ks.form.lines = [...card.querySelectorAll(".ln[data-i]")].map((row) => {
        const l = { code: val(row, "code").toUpperCase(), mod: val(row, "mod").toUpperCase(), units: val(row, "units"), charge: val(row, "charge") };
        if (row.querySelector('[data-f="tooth"]')) Object.assign(l, { tooth: val(row, "tooth").toUpperCase(), surface: val(row, "surface").toUpperCase(), quad: val(row, "quad").toUpperCase() });
        return l;
      });
    }
    const toClaim = () => ({ claimId: ks.form.claimId, patient: ks.form.patient, dob: ks.form.dob, sex: ks.form.sex, insuredId: ks.form.insuredId, mrn: ks.form.mrn,
      payer: ks.form.payer, provider: ks.form.provider, svcDate: ks.form.svcDate, pos: ks.form.pos,
      cpts: ks.form.lines.filter((l) => l.code).map((l) => Object.assign({ code: l.code, modifier: l.mod || "", units: l.units || 1, charge: l.charge },
        isCdt(l.code) ? { tooth: l.tooth || "", surface: l.surface || "", quad: l.quad || "" } : {})),
      icds: ks.form.icd.split(/[\s,;]+/).filter(Boolean) });
    // CDT ranges that are billed per tooth (restorative, endo, implants, fixed prosthodontics, extractions, sealants)
    const needsTooth = (code) => { const m = /^D(\d{4})$/.exec(String(code || "").toUpperCase()); if (!m) return false; const n = +m[1];
      return (n >= 2000 && n <= 3999) || (n >= 6000 && n <= 6999) || (n >= 7111 && n <= 7250) || (n >= 1351 && n <= 1355); };
    const isCdt = (code) => /^D\d{4}$/.test(String(code || "").toUpperCase());
    const dentalForm = () => !!ks.form && ks.form.lines.some((l) => isCdt(l.code) || "tooth" in l);
    const usDate = (d) => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d || ""); return m ? m[2] + "/" + m[3] + "/" + m[1] : d; };
    const money = (n) => "$" + (Number(n) || 0).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    // CPT descriptions are licensed, so the preview only names procedures the coder described on this visit.
    const cptName = (code) => { const c = cs.res && cs.res.codes.find((x) => x.code === code && (x.type === "CPT" || x.type === "CDT")); return c ? c.description : ""; };

    // What the claim will say, laid out like the paper claim form, before anything is saved or approved.
    function previewHtml() {
      const P = ks.preview, c = P.out.claim || {}, o = P.out, F = ks.form, ok = !(o.problems || []).length, dent = !!o.dental;
      const kv = (k, v, miss) => '<div class="kv"><span>' + k + "</span><b" + (v ? "" : ' class="miss"') + ">" + esc(v || miss || "Missing") + "</b></div>";
      let b = '<div class="pv" aria-label="Claim preview"><div class="pvh"><span>' + (dent ? (P.action === "queue" ? "ADA dental claim to approve" : "ADA dental claim draft") : P.action === "queue" ? "Claim to approve" : "Draft claim") + '</span><b class="mono">' + esc(F.claimId || "New claim number") + "</b></div>" +
        '<div class="pvg">' + kv("Patient", c.patient) + kv("Date of birth", usDate(c.dob)) + kv("Sex", c.sex, "Not given") + kv("Payer", c.payer) + kv("Member ID", c.insuredId) +
        kv("Rendering provider", c.provider) + kv("Date of service", usDate(c.svcDate)) + kv("Place of service", c.pos ? c.pos + (POS[c.pos] ? " · " + POS[c.pos] : "") : "") + "</div>" +
        '<div class="pvs">Diagnoses' + (dent ? " (optional on dental claims)" : "") + '</div>' + ((c.icds || []).length ? '<ol class="dxl">' + c.icds.map((d, i) => '<li><span class="ltr">' + "ABCDEFGHIJKL"[i] + '</span><b class="mono">' + esc(d.code) + "</b> " + esc(d.description || "") + "</li>").join("") + "</ol>" : dent ? '<p class="note2" style="padding:0 11px 8px">None. Most dental plans don\'t need one.</p>' : '<p class="miss">No diagnoses</p>') +
        '<div class="pvs">' + (dent ? "Procedures" : "Services") + '</div><table class="svc"><thead><tr><th>' + (dent ? "CDT" : "CPT") + "</th>" + (dent ? "<th>Tooth</th><th>Surf</th>" : "<th>Mod</th>") + '<th>Units</th><th class="r">Charge</th></tr></thead><tbody>' +
        ((c.cpts || []).length ? c.cpts.map((x) => '<tr><td><b class="mono">' + esc(x.code) + "</b>" + (cptName(x.code) ? '<small>' + esc(cptName(x.code)) + "</small>" : "") + "</td>" +
          (dent ? '<td class="mono' + (needsTooth(x.code) && !x.tooth ? " dim" : "") + '">' + esc(x.tooth ? "#" + x.tooth : x.quad || "–") + '</td><td class="mono">' + esc(x.surface || "") + "</td>" : '<td class="mono">' + esc(x.modifier || "") + "</td>") +
          "<td>" + esc(x.units) + '</td><td class="r">' + money(x.charge * 1) + "</td></tr>").join("")
          : '<tr><td colspan="' + (dent ? 5 : 4) + '" class="miss">No services</td></tr>') +
        '</tbody><tfoot><tr><td colspan="' + (dent ? 4 : 3) + '">Total charge</td><td class="r">' + money(c.totalAmt) + "</td></tr></tfoot></table></div>";
      if ((o.problems || []).length) b += '<div class="sec">Fix before ' + (P.action === "queue" ? "approving" : "sending") + "</div>" + o.problems.map((p) => '<div class="bl e">' + esc(p) + "</div>").join("");
      if ((o.findings || []).length) b += '<div class="sec">Dental plans will look at</div>' + o.findings.map((f) => '<div class="bl' + (f.severity === "error" ? " e" : "") + '">' + esc(f.message) + "</div>").join("");
      if ((o.blockers || []).length) b += '<div class="sec">Althais will hold it until</div>' + o.blockers.map((x) => '<div class="bl"><b>' + esc(x.title) + "</b>" + esc(x.reason) + (x.next ? " · " + esc(x.next) : "") + "</div>").join("");
      if (ks.done) b += '<p class="ok2" role="status">' + esc(ks.done) + "</p>";
      if (ks.err) b += '<p class="bad" role="alert">' + esc(ks.err) + "</p>";
      if (ks.done) b += '<div class="row"><button class="btn" id="kedit" type="button">Back to the claim</button></div>';
      else if (P.action === "queue") {
        b += ok ? '<div class="warnbox">Approving sends this claim with Althais\'s end-of-day batch, after Althais checks it again.' + ((o.blockers || []).length ? " Until the items above are done, it waits in Althais." : "") + "</div>" +
            '<div class="row"><button class="btn pri" id="kgo" type="button">Approve for sending</button><button class="btn" id="kedit" type="button">Edit</button></div>'
          : '<div class="row"><button class="btn pri" id="kedit" type="button">Edit the claim</button></div>';
      } else b += '<div class="row"><button class="btn pri" id="kgo" type="button">Save draft</button><button class="btn" id="kedit" type="button">Edit</button></div><p class="note2">A draft is saved to Claims in Althais. Nothing is sent.</p>';
      return b;
    }
    function renderClaim() {
      let b = "";
      if (ks.busy) b = '<p class="lede"><span class="spin2"></span>Working…</p>';
      else if (!ks.form) {
        b = '<p class="lede">Builds a claim from this visit: codes and charges from the claim screen, patient and insurance details from the page. You review every field, then save it to Althais or approve it for Althais to send.</p>' +
          '<div class="warnbox">Only for clinics where Althais sends the claims. If your EMR sends claims itself, submit there, or the payer gets the claim twice.</div>' +
          (ks.err ? '<p class="bad" role="alert">' + esc(ks.err) + "</p>" : "") +
          '<div class="row"><button class="btn pri" id="ks" type="button">Start claim from this screen</button></div>' +
          '<p class="note2">This reads the patient\'s name, date of birth and insurance ID from the page, because a claim can\'t be sent without them. After you start one, the form follows you as you open other claims. Use test patients until your practice has a signed agreement with Althais.</p>';
      } else if (ks.preview) b = previewHtml();
      else {
        const F = ks.form, inp = (k, label, cls, ph) => '<label class="' + (cls || "") + '">' + label + '<input id="k_' + k + '" value="' + esc(F[k]) + '"' + (ph ? ' placeholder="' + esc(ph) + '"' : "") + "></label>";
        b = (ks.info ? '<p class="info" role="status">' + esc(ks.info) + "</p>" : "") +
          '<div class="sec">Patient and insurance</div><div class="fg">' + inp("patient", "Patient", "w") + inp("dob", "Date of birth", "", "MM/DD/YYYY") + inp("sex", "Sex", "", "F or M") +
          inp("payer", "Payer", "w") + inp("insuredId", "Member ID", "", "") + inp("claimId", "Claim number", "", "Althais makes one") + "</div>" +
          '<div class="sec">Visit</div><div class="fg">' + inp("provider", "Rendering provider", "w") + inp("svcDate", "Date of service", "", "MM/DD/YYYY") + inp("pos", "Place of service", "", "e.g. 20") + "</div>" +
          '<div class="sec">' + (dentalForm() ? "Procedures" : "Charges") + '</div>' + F.lines.map((l, i) => dentalForm()
            ? '<div class="ln dn" data-i="' + i + '"><label>' + (i ? "" : "CDT") + '<input class="mono" data-f="code" value="' + esc(l.code) + '"></label><label>' + (i ? "" : "Tooth") +
              '<input class="mono" data-f="tooth" value="' + esc(l.tooth || "") + '" placeholder="#"></label><label>' + (i ? "" : "Surf") + '<input class="mono" data-f="surface" value="' + esc(l.surface || "") + '"></label><label>' + (i ? "" : "Quad") +
              '<input class="mono" data-f="quad" value="' + esc(l.quad || "") + '"></label><label>' + (i ? "" : "Fee $") + '<input data-f="charge" inputmode="decimal" value="' + esc(l.charge) + '"></label>' +
              '<input type="hidden" data-f="units" value="' + esc(l.units || 1) + '"><button class="x2" type="button" data-del="' + i + '" aria-label="Remove line">✕</button></div>'
            : '<div class="ln" data-i="' + i + '"><label>' + (i ? "" : "CPT") + '<input class="mono" data-f="code" value="' + esc(l.code) + '"></label><label>' + (i ? "" : "Mod") +
            '<input class="mono" data-f="mod" value="' + esc(l.mod) + '"></label><label>' + (i ? "" : "Units") + '<input data-f="units" inputmode="numeric" value="' + esc(l.units) + '"></label><label>' + (i ? "" : "Charge $") +
            '<input data-f="charge" inputmode="decimal" value="' + esc(l.charge) + '"></label><button class="x2" type="button" data-del="' + i + '" aria-label="Remove line">✕</button></div>').join("") +
          '<div class="row"><button class="hide" id="kadd" type="button">+ Add a line</button></div>' +
          '<div class="fg">' + inp("icd", dentalForm() ? "Diagnoses (ICD-10, optional for dental)" : "Diagnoses (ICD-10, in order)", "w", dentalForm() ? "Usually left empty" : "e.g. J02.9, R50.9") + "</div>" +
          (ks.err ? '<p class="bad" role="alert">' + esc(ks.err) + "</p>" : "") +
          '<div class="row"><button class="btn" id="kdraft" type="button">Preview and save draft</button><button class="btn pri" id="kq" type="button">Preview and approve</button><span class="sp"></span><button class="hide" id="kre" type="button">Reload from screen</button></div>' +
          '<p class="note2">You\'ll see the whole claim before anything is saved or approved. Approved claims go out with Althais\'s end-of-day batch, and you can follow them in Claim Tracker.</p>';
      }
      const title = ks.preview ? (ks.done ? (ks.preview.action === "queue" ? "Claim approved" : "Draft saved") : "Review the claim") : "Create claim";
      frame(title, ks.form && ks.form.claimId ? "Claim " + ks.form.claimId : "For clinics Althais bills for", b, "claim");
      const pane = card.querySelector(".pane");
      if (pane && ks.form && !ks.preview) pane.addEventListener("input", () => { ks.dirty = true; });
      const on = (id, fn) => { const el = root.getElementById(id); if (el) el.onclick = fn; };
      on("ks", () => startClaim());
      on("kre", () => startClaim());
      card.querySelectorAll("[data-del]").forEach((x) => (x.onclick = () => { readForm(); ks.form.lines.splice(+x.dataset.del, 1); if (!ks.form.lines.length) ks.form.lines.push(blankLine()); ks.dirty = true; render(true); }));
      on("kadd", () => { readForm(); ks.form.lines.push(blankLine()); render(true); });
      const preview = async (action) => {
        readForm(); ks.busy = true; ks.err = ""; ks.done = ""; ks.info = ""; render(true);
        const r = await call({ t: "claimAction", action: "check", claim: toClaim() });
        ks.busy = false;
        if (r.ok) ks.preview = { action, out: r.v }; else ks.err = r.error;
        render(true);
      };
      const commit = async () => {
        const action = ks.preview.action;
        ks.busy = true; ks.err = ""; render(true);
        const r = await call({ t: "claimAction", action, claim: toClaim() });
        ks.busy = false;
        if (r.ok) {
          ks.preview.out = r.v; ks.dirty = false;
          if (r.v.claim && r.v.claim.claimId) ks.form.claimId = r.v.claim.claimId;
          ks.done = action === "draft" ? r.v.message || "Saved to Althais." : r.v.status === "already_sent" ? "This claim was already sent." : r.v.message || "Approved.";
        } else { ks.err = r.error; if (r.data && (r.data.problems || r.data.blockers)) ks.preview.out = Object.assign({}, ks.preview.out, r.data); }
        render(true);
        const pn = card.querySelector(".pane"); if (pn) pn.scrollTop = pn.scrollHeight;
      };
      on("kdraft", () => preview("draft"));
      on("kq", () => preview("queue"));
      on("kgo", commit);
      on("kedit", () => { ks.preview = null; ks.done = ""; ks.err = ""; render(true); });
    }

    // A claim is "the same claim" while its number (or, without one, its date and payer) stays the same.
    const claimKey = (f) => (f ? f.claim_id || (f.dos ? f.dos + "|" + (f.payer || "") : "") : "");
    let seenKey = "", claimOnScreen = false;
    function claimChanged(k, f) {
      // Code suggestions belong to one visit: drop them once the biller moves to a different claim.
      if (cs.res) {
        if (cs.bound && cs.bound !== k) Object.assign(cs, { res: null, picked: {}, done: "", err: "", bound: "", label: "", info: "Cleared the codes from the last claim's note." });
      }
      // The claim form follows the screen once the biller has started one.
      if (ks.auto && ks.key !== k && !ks.busy) {
        const was = ks.form && ks.form.claimId, lost = ks.dirty && !ks.done;
        const info = "Now showing claim " + (f.claim_id || "on this screen") + "." + (lost && was ? " Changes you hadn't saved on claim " + was + " were dropped." : "");
        if (mode === "claim" && open) { ks.key = k; startClaim(info); }
        else Object.assign(ks, { form: null, preview: null, out: null, done: "", err: "", dirty: false, key: "", pendingInfo: info });
      }
      if (mode !== "check" && open) render(true);
    }
    function head(kind, title, meta, score, tally) {
      return '<div class="hd"><span class="ic">' + (ICON[kind] || ICON.idle) + '</span><div class="ttl"><b>' + esc(title) + "</b><span>" + esc(meta) + "</span></div>" +
        (tally ? '<span class="tally">' + esc(tally) + "</span>" : score != null ? '<span class="score">' + Math.round(score) + "<small>/100</small></span>" : "") + CLOSE + "</div>";
    }

    chrome.storage.onChanged.addListener((ch) => {
      if (ch.offHosts) { offHost = (ch.offHosts.newValue || []).includes(location.host); send({ t: "recheck" }); render(); }
    });

    const attach = () => { if (!host.isConnected) (document.body || document.documentElement).appendChild(host); };
    attach();
    setInterval(attach, 2000);              // single-page EMRs sometimes replace <body>
    // pick up a result the worker already has for this tab (e.g. after the page reloads)
    try { chrome.runtime.sendMessage({ t: "current" }, (r) => { void chrome.runtime.lastError; if (!r) return; panelOpen = !!r.panelOpen; if (r.result) { last = Object.assign({ fields: r.out && r.out.fields }, r.result); state = "result"; } render(); }); } catch (e) {}

    // If the extension is updated or removed, this copy stops working: take its badge and outlines off the page.
    const watchdog = setInterval(() => { if (!alive()) { clearInterval(watchdog); window.__althaisTeardown && window.__althaisTeardown(); } }, 1500);

    return {
      render,
      result(m) {
        if (!m.verdict) { last = null; state = "idle"; warnN = 0; claimOnScreen = false; render(); return; }
        claimOnScreen = true;
        const k = claimKey(m.fields);
        if (k && k !== seenKey) { const first = !seenKey; seenKey = k; if (!first) claimChanged(k, m.fields || {}); }
        if (k && cs.res && !cs.bound) { cs.bound = k; cs.label = (m.fields || {}).claim_id || ""; if (mode === "code" && open) render(true); }   // codes made on a note screen belong to the next claim opened
        const changedClaim = !last || JSON.stringify(last.fields) !== JSON.stringify(m.fields);
        last = m; state = "result";
        if (changedClaim) warnN = 0;
        if (!m.quiet && changedClaim && m.verdict === "fix" && !open) { w.classList.add("shake"); setTimeout(() => w.classList.remove("shake"), 1100); }
        render();
      },
      state(s, text) { state = s; stateText = text || ""; render(); },
      submitWarn(n) { warnN = Math.max(1, n || 1); hidden = false; mode = "check"; setOpen(true); setTimeout(() => w.classList.remove("shake"), 1100); },
      toggle() { hidden = !hidden; render(); },
      panel(v) { panelOpen = !!v; render(); },
      remove() { host.remove(); },
    };
  }
})();
