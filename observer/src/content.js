// Althais Workflow Observer: the page side. Runs only on the clinic's allowlisted sites (the manifest matches nothing else),
// and records only while the person has recording switched on (the background worker says so).
//
// It records which screen is open and which button, link or field was used, built by sanitize.js. It listens for:
//   screen        the page loaded, or its path or main heading changed (single-page apps included)
//   click         a button, link, tab or control was clicked
//   field_edited  a field was changed (that it changed: never what it says)
//   form_submit   a form was submitted
// It never reads a field's value, selected text, the clipboard, the tab title, the query string or the fragment.
(() => {
  "use strict";
  if (window.__althaisObserver) return;
  window.__althaisObserver = true;
  const S = globalThis.AlthaisObserve;
  let on = false, v = S.vocab({}), lastSig = "", heard = { key: "", at: 0 };

  const send = (m) => { try { chrome.runtime.sendMessage(m).catch(() => {}); } catch (e) {} };

  function sig() {
    return S.screenSig(location.hostname, location.pathname, S.headingOf(document), v);
  }

  function emit(type, el) {
    if (!on) return;
    const now = Date.now(), element = S.describe(el, v), key = type + "|" + element.pos;
    if (key === heard.key && now - heard.at < 50) return;          // the same DOM event fired twice is one action
    heard = { key, at: now };
    send({ t: "event", type, screen_sig: sig(), element, ts: now });
  }

  // Only the top frame says which screen is open; a frame's clicks still carry the frame's own screen.
  // An EHR built from frames (the screen people work in sits inside a shell page) needs screen_frame "any" in its policy.
  const TOP = window === window.top;
  let anyFrame = false;
  function screen() {
    if (!on || !(TOP || anyFrame)) return;
    const s = sig();
    if (s !== lastSig) { lastSig = s; emit("screen", null); }
  }

  function state(st) {
    const was = on;
    on = !!(st && st.recording && st.allowed);
    v = S.vocab((st && st.policy) || {});
    anyFrame = !!(st && st.policy && st.policy.screen_frame === "any");
    if (on && !was) { lastSig = ""; screen(); }
  }

  chrome.runtime.onMessage.addListener((m) => { if (m && m.t === "state") state(m); });
  try { chrome.runtime.sendMessage({ t: "hello" }, (st) => { void chrome.runtime.lastError; state(st); }); } catch (e) {}

  document.addEventListener("click", (e) => {
    const el = S.actionable(e.target);
    if (!el) return;
    const r = S.roleOf(el);
    if (r === "input" || r === "textarea" || r === "select") return;   // clicking into a field isn't an action; changing it is
    emit("click", el);
  }, true);
  document.addEventListener("change", (e) => {
    const el = e.target;
    if (el && /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName) && !/^(submit|button|reset|image|hidden)$/i.test(el.type || "")) emit("field_edited", el);
  }, true);
  document.addEventListener("submit", (e) => emit("form_submit", e.target), true);

  // Screen changes: page loads, history changes and heading changes in single-page apps.
  // A single-page app changes screen from its own click handler (history.pushState, which fires no event, and a new
  // heading), so look again just after each click, submit and Enter, not only on the once-a-second check: someone who
  // opens a tab and moves on within a second still has that screen recorded. Only a changed screen is ever sent.
  const soon = () => { for (const ms of [0, 120, 450]) setTimeout(screen, ms); };
  document.addEventListener("click", soon, true);
  document.addEventListener("submit", soon, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Enter") soon(); }, true);
  window.addEventListener("popstate", screen);
  window.addEventListener("hashchange", screen);
  setInterval(screen, 1000);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", screen); else screen();
})();
