// Side panel: Autofill. Uses panel.js's api() (Bearer token) and the page script autofill.js.
(function () {
  const $ = (id) => document.getElementById(id);
  let FIELDS = [], PATTERNS = {}, ORDER = [], tabId = null, page = null, setup = null, picking = null;
  const ORDER_HINT = ["dob", "first_name", "last_name", "member_id", "group_number", "provider_npi", "prior_auth", "dos", "mrn",
    "diagnosis_2", "diagnosis_1", "cpt_2", "cpt_1", "subscriber_relationship", "referral_reason", "zip", "city", "state", "email",
    "phone", "address1", "payer", "provider_name", "sex", "charge"];
  const msg = (t, err) => { const m = $("afMsg"); m.textContent = t || ""; m.className = "msg" + (err ? " err" : ""); };
  const q = (o) => Object.entries(o).map(([k, v]) => k + "=" + encodeURIComponent(v)).join("&");

  async function tab() { const [t] = await chrome.tabs.query({ active: true, lastFocusedWindow: true }); tabId = t && t.id; return tabId; }
  async function inject() {
    await tab();
    let urls = [];
    try { urls = ((await chrome.webNavigation.getAllFrames({ tabId })) || []).map((f) => f.url); } catch (e) {}
    if (urls.some((u) => AlthaisShared.blocked(u))) { msg(AlthaisShared.BLOCKED_NOTE, true); return false; }
    try { await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files: ["autofill.js"] }); return true; }
    catch (e) { msg("Althais can't reach this page yet. Press Read page above once and choose Allow, then try again.", true); return false; }
  }
  async function run(func, args) {
    const res = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func, args: args || [] });
    return res.map((r) => r.result).filter((x) => x != null);
  }

  async function load() {
    try {
      const f = await api("/api/autofill/fields");
      FIELDS = f.fields; PATTERNS = f.patterns; ORDER = ORDER_HINT.filter((k) => PATTERNS[k]);
      const s = await api("/api/autofill/records");
      $("afSet").textContent = "";
      for (const x of s.sets) { const o = new Option(x.title + " (" + x.count + ")", x.id); $("afSet").append(o); }
      await search();
    } catch (e) { msg(e.message, true); }
  }
  async function search() {
    try {
      const r = await api("/api/autofill/records?" + q({ set: $("afSet").value, q: $("afQ").value }));
      $("afRec").textContent = "";
      for (const it of r.items) $("afRec").append(new Option(it.label, it.index));
      if (r.items.length) $("afRec").selectedIndex = 0;
    } catch (e) { msg(e.message, true); }
  }

  async function readPage() {
    if (!(await inject())) return null;
    const scans = await run((p, o) => globalThis.__althaisAutofill.scan(p, o), [PATTERNS, ORDER]);
    const top = scans.find((s) => s.top) || scans[0];
    if (!top) return null;
    page = { host: top.host, path: top.path };
    const suggested = Object.assign({}, ...scans.map((s) => s.suggested));
    const saved = (await api("/api/autofill/profile?" + q({ host: page.host, path: page.path }))).profile;
    return { suggested, saved, fields: scans.reduce((n, s) => n + s.count, 0) };
  }

  $("afFill").onclick = async () => {
    msg("");
    const idx = $("afRec").value;
    if (idx === "") return msg("Pick a patient first.", true);
    const p = await readPage(); if (!p) return;
    const map = (p.saved && Object.keys(p.saved.fields).length) ? p.saved.fields : p.suggested;
    if (!Object.keys(map).length) return msg("No fields on this page match yet. Press Set up this page.", true);
    try {
      const r = await api("/api/autofill/record?" + q({ set: $("afSet").value, index: idx, host: page.host }));
      const outs = await run((m, v, o) => globalThis.__althaisAutofill.fill(m, v, o), [map, r.values, $("afOver").checked]);
      const sum = (k) => [...new Set(outs.flatMap((x) => x[k]))];
      const filled = sum("filled"), skipped = sum("skipped").filter((k) => !filled.includes(k)), nomatch = sum("nomatch");
      const name = (k) => (FIELDS.find((f) => f.key === k) || {}).label || k;
      msg("Filled " + filled.length + " field" + (filled.length === 1 ? "" : "s") + " for " + r.label + "." +
        (skipped.length ? " Left alone (already filled): " + skipped.map(name).join(", ") + "." : "") +
        (nomatch.length ? " No matching choice: " + nomatch.map(name).join(", ") + "." : "") +
        (p.saved ? "" : " These were matched by label; press Set up this page to check and save them."));
    } catch (e) { msg(e.message, true); }
  };

  $("afCap").onclick = async () => {
    msg("");
    const p = await readPage(); if (!p) return;
    const map = (p.saved && Object.keys(p.saved.fields).length) ? p.saved.fields : p.suggested;
    if (!Object.keys(map).length) return msg("No fields on this page match yet. Press Set up this page.", true);
    try {
      const outs = await run((m) => globalThis.__althaisAutofill.capture(m), [map]);
      const values = Object.assign({}, ...outs);
      const r = await api("/api/autofill/capture", { method: "POST", body: JSON.stringify({ host: page.host, values }) });
      await load();
      $("afSet").value = r.set; $("afQ").value = ""; await search(); $("afRec").value = String(r.index);
      msg((r.created ? "Captured " : "Updated ") + r.label + " (" + r.fields + " fields) in Captured from browser. Open the other system and press Fill this page." +
        (p.saved ? "" : " These fields were matched by label; Set up this page to check them."));
    } catch (e) { msg(e.message, true); }
  };

  $("afSetup").onclick = async () => {
    msg("");
    const p = await readPage(); if (!p) return;
    setup = Object.assign({}, p.suggested, (p.saved && p.saved.fields) || {});
    drawSetup(p.fields);
  };

  function drawSetup(n) {
    const box = $("afMap"); box.hidden = false; box.textContent = "";
    const head = document.createElement("p"); head.className = "note";
    head.textContent = page.host + ": " + n + " fields on the page. Check each match; press Pick and click the right field on the page to change one.";
    box.append(head);
    for (const f of FIELDS) {
      const row = document.createElement("div"); row.className = "afrow";
      const lab = document.createElement("span"); lab.textContent = f.label; lab.className = "afl";
      const got = document.createElement("span"); got.className = "afd"; got.textContent = setup[f.key] ? "→ " + (setup[f.key].label || setup[f.key].name || setup[f.key].id || "field") : "not on this page";
      const pick = document.createElement("button"); pick.type = "button"; pick.className = "link"; pick.textContent = picking === f.key ? "Click a field…" : "Pick";
      pick.onclick = async () => { picking = f.key; drawSetup(n); await run(() => globalThis.__althaisAutofill.teach()); };
      const rm = document.createElement("button"); rm.type = "button"; rm.className = "link"; rm.textContent = "Clear"; rm.hidden = !setup[f.key];
      rm.onclick = () => { delete setup[f.key]; drawSetup(n); };
      row.append(lab, got, pick, rm); box.append(row);
    }
    const save = document.createElement("button"); save.className = "btn pri wide"; save.type = "button"; save.textContent = "Save setup for " + page.host;
    save.onclick = async () => {
      try {
        const r = await api("/api/autofill/profile", { method: "PUT", body: JSON.stringify({ host: page.host, path: "/", fields: setup }) });
        msg("Saved " + r.saved + " fields for " + r.host + ". Fill this page will use them from now on."); box.hidden = true;
      } catch (e) { msg(e.message, true); }
    };
    box.append(save);
  }

  chrome.runtime.onMessage.addListener((m) => {
    if (m && m.type === "althais-af-picked" && picking) {
      if (m.descriptor) setup[picking] = m.descriptor;
      picking = null;
      run(() => globalThis.__althaisAutofill.clear()).catch(() => {});
      drawSetup((setup && Object.keys(setup).length) || 0);
    }
  });

  let t = null;
  $("afQ").addEventListener("input", () => { clearTimeout(t); t = setTimeout(search, 250); });
  $("afSet").addEventListener("change", search);
  $("af").addEventListener("toggle", () => { if ($("af").open && !FIELDS.length) load(); });
})();
