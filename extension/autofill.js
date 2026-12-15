// Althais Autofill, put into a page only when a person opens Autofill in the side panel.
// It finds a page's form fields (their id, name and label). Values move only when a person presses a button:
//   Fill this page     writes a patient's details into the fields it was set up for, outlines them, and stops.
//   Capture this page  reads the fields it was set up for (and only those) so the details can be filled elsewhere.
// It never presses a button, submits a form, or reads anything else on the page.
(function () {
  if (globalThis.__althaisAutofill) return;
  const SKIP_TYPES = /^(submit|button|image|reset|hidden|password|file|checkbox|radio|range|color)$/i;
  const randomish = (s) => !s || /\d{5,}|[a-f0-9]{10,}|^(ext|ember|react|mui|rc)[-_:]/i.test(s);
  const txt = (s) => (s || "").replace(/\s+/g, " ").trim().slice(0, 120);
  const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden"; };

  function labelOf(el) {
    if (el.getAttribute("aria-label")) return txt(el.getAttribute("aria-label"));
    const by = el.getAttribute("aria-labelledby");
    if (by) { const t = by.split(/\s+/).map((id) => document.getElementById(id)).filter(Boolean).map((n) => n.textContent).join(" "); if (txt(t)) return txt(t); }
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l && txt(l.textContent)) return txt(l.textContent); }
    const wrap = el.closest("label");
    if (wrap) {                         // the label's own words, without the text of the controls inside it (a dropdown's options)
      const c = wrap.cloneNode(true); c.querySelectorAll("input,select,textarea,option").forEach((n) => n.remove());
      if (txt(c.textContent)) return txt(c.textContent);
    }
    // a table cell or a sibling right before the field (common in older EHR screens)
    const cell = el.closest("td,th"); if (cell && cell.previousElementSibling && txt(cell.previousElementSibling.textContent)) return txt(cell.previousElementSibling.textContent);
    let p = el.previousElementSibling; for (let i = 0; p && i < 3; i++, p = p.previousElementSibling) if (txt(p.textContent)) return txt(p.textContent);
    return txt(el.getAttribute("placeholder") || el.getAttribute("title") || el.name || "");
  }

  function cssPath(el) {
    const parts = [];
    for (let n = el; n && n.nodeType === 1 && parts.length < 6; n = n.parentElement) {
      if (n.id && !randomish(n.id)) { parts.unshift("#" + CSS.escape(n.id)); break; }
      let i = 1, s = n; while ((s = s.previousElementSibling)) if (s.tagName === n.tagName) i++;
      parts.unshift(n.tagName.toLowerCase() + ":nth-of-type(" + i + ")");
    }
    return parts.join(" > ");
  }

  function descriptor(el) {
    const d = { tag: el.tagName.toLowerCase(), type: (el.getAttribute("type") || "").toLowerCase(), label: labelOf(el), css: cssPath(el) };
    if (el.id && !randomish(el.id)) d.id = el.id;
    if (el.name && !randomish(el.name)) d.name = el.name;
    if (el.getAttribute("aria-label")) d.aria = txt(el.getAttribute("aria-label"));
    if (el.getAttribute("placeholder")) d.placeholder = txt(el.getAttribute("placeholder"));
    return d;
  }

  function fields() {
    return [...document.querySelectorAll("input,select,textarea")].filter((el) => !SKIP_TYPES.test(el.type || "") && !el.disabled && !el.readOnly && visible(el));
  }

  function find(d) {
    const ok = (el) => el && /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) && !SKIP_TYPES.test(el.type || "");
    if (d.id) { const el = document.getElementById(d.id); if (ok(el)) return el; }
    if (d.name) { const el = document.querySelector(d.tag + '[name="' + CSS.escape(d.name) + '"]'); if (ok(el)) return el; }
    if (d.aria) { const el = document.querySelector(d.tag + '[aria-label="' + CSS.escape(d.aria) + '"]'); if (ok(el)) return el; }
    if (d.label) { const el = fields().find((f) => labelOf(f) === d.label); if (ok(el)) return el; }
    if (d.css) { try { const el = document.querySelector(d.css); if (ok(el)) return el; } catch (e) {} }
    return null;
  }

  // Suggest which standard field each form field is, from its label (patterns come from Althais).
  function scan(patterns, order) {
    const res = {}; const used = new Set();
    for (const el of fields()) {
      const label = labelOf(el).toLowerCase().replace(/[_:*#]+/g, " ").trim();
      if (!label) continue;
      for (const k of order) {
        if (res[k] || used.has(el)) continue;
        if (new RegExp(patterns[k], "i").test(label)) { res[k] = descriptor(el); used.add(el); }
      }
    }
    return { host: location.host, path: location.pathname, top: window === window.top, count: fields().length, suggested: res };
  }

  // Teach: the next field the person clicks is reported to the side panel. Esc cancels.
  let teaching = null;
  function teach() {
    clear();
    const over = (e) => { if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)) e.target.style.outline = "2px dashed #1d5bb8"; };
    const out = (e) => { if (e.target.style) e.target.style.outline = ""; };
    const click = (e) => {
      const el = e.target.closest("input,select,textarea");
      if (!el || SKIP_TYPES.test(el.type || "")) return;
      e.stopPropagation();
      el.style.outline = "";
      chrome.runtime.sendMessage({ type: "althais-af-picked", descriptor: descriptor(el) });
      clear();
    };
    const key = (e) => { if (e.key === "Escape") { chrome.runtime.sendMessage({ type: "althais-af-picked", descriptor: null }); clear(); } };
    document.addEventListener("mouseover", over, true); document.addEventListener("mouseout", out, true);
    document.addEventListener("click", click, true); document.addEventListener("keydown", key, true);
    teaching = () => { document.removeEventListener("mouseover", over, true); document.removeEventListener("mouseout", out, true);
      document.removeEventListener("click", click, true); document.removeEventListener("keydown", key, true); };
    return true;
  }
  function clear() { if (teaching) { teaching(); teaching = null; } }

  function asDate(v, el) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v || ""); if (!m) return v;
    if (el.type === "date") return v;
    const hint = (el.getAttribute("placeholder") || "") + " " + labelOf(el);
    return /yyyy-mm-dd/i.test(hint) ? v : m[2] + "/" + m[3] + "/" + m[1];
  }

  function setValue(el, v) {
    if (el.tagName === "SELECT") {
      const want = String(v).toLowerCase();
      const alias = { f: "female", m: "male", female: "f", male: "m" }[want];
      const opt = [...el.options].find((o) => [o.value.toLowerCase(), o.text.trim().toLowerCase()].some((x) => x === want || x === alias))
        || [...el.options].find((o) => want.length > 2 && o.text.toLowerCase().includes(want));
      if (!opt) return false;
      el.value = opt.value;
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);    // as if typed, so React and other frameworks see it
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
    return true;
  }

  // Fill: for each field in the setup that has a value. Fields already holding something are left alone unless overwrite.
  function fill(map, values, overwrite) {
    const out = { filled: [], skipped: [], missing: [], nomatch: [] };
    for (const [k, d] of Object.entries(map || {})) {
      const v = values[k];
      if (v == null || v === "") continue;
      const el = find(d);
      if (!el) { out.missing.push(k); continue; }
      // a dropdown always has a value: it counts as filled only when someone moved it off its first choice
      const has = el.tagName === "SELECT" ? el.selectedIndex > 0 : !!el.value;
      if (has && !overwrite) { out.skipped.push(k); el.style.outline = "2px solid #e0a52a"; continue; }
      const ok = setValue(el, k === "dob" || k === "dos" ? asDate(String(v), el) : String(v));
      if (!ok) { out.nomatch.push(k); el.style.outline = "2px solid #e0a52a"; continue; }
      el.style.outline = "2px solid #2f9e68"; el.style.outlineOffset = "1px";
      out.filled.push(k);
    }
    return out;
  }

  // Capture: the values of the mapped fields only (a dropdown gives its visible choice: "Female", not "1").
  function capture(map) {
    const out = {};
    for (const [k, d] of Object.entries(map || {})) {
      const el = find(d);
      if (!el) continue;
      let v = el.tagName === "SELECT" ? (el.selectedIndex > 0 ? el.options[el.selectedIndex].text : "") : el.value;
      v = (v || "").trim();
      if (!v) continue;
      out[k] = v.slice(0, 200);
      el.style.outline = "2px solid #1d5bb8"; el.style.outlineOffset = "1px";
    }
    return out;
  }

  function unmark() { for (const el of fields()) { el.style.outline = ""; el.style.outlineOffset = ""; } }

  globalThis.__althaisAutofill = { scan, teach, clear, fill, capture, unmark };
})();
