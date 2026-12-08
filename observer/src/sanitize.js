// Althais Workflow Observer: what may leave the browser, decided in the browser.
//
// Every event the observer records is built here, from the page, and nothing else is ever sent. The rule is an allowlist,
// not a blocklist: a path segment, a screen name or a button label is kept only if it is a word on a known list (below, or
// added by the clinic's policy). Anything else is replaced: a path segment becomes ":x", an unknown label becomes null and the
// element is described by its structure ("form:1>input:3"). Free text is never hashed: a hash of a patient's name is still
// derived from the patient (HIPAA 164.514(c)), and short names can be guessed back from a list.
//
// Never read here, never sent: field values, typed or selected text, the clipboard, tab titles, query strings, fragments,
// element ids or classes, data- attributes, screenshots. Raw label text is read only to classify a field ("member_id") or
// to look the label up in the vocabulary; it is never put in an event.
//
// Works in the extension (globalThis.AlthaisObserve) and in Node (module.exports) for the unit tests.
(function (root) {
  "use strict";

  // Words that may appear in a URL path template. Everything else in a path becomes ":x".
  var ROUTE_WORDS = [
    "account", "accounts", "activity", "add", "adjustments", "admin", "appeal", "appeals", "appointments", "archive", "attachments",
    "auth", "authorization", "authorizations", "batch", "batches", "benefits", "billing", "calendar", "cart", "charge", "charges",
    "chart", "charts", "check", "claim", "claim-status", "claims", "clearinghouse", "coding", "corrected", "coverage", "create",
    "dashboard", "denial", "denials", "detail", "details", "diagnoses", "documents", "edit", "eligibility", "encounter",
    "encounters", "era", "eras", "export", "facesheet", "files", "financial", "follow-up", "followup", "history", "home", "inbox",
    "index", "index.html", "insurance", "invoice", "invoices", "ledger", "list", "login", "messages", "new", "notes", "orders",
    "overview", "patient", "patients", "payer", "payers", "payment", "payments", "portal", "posting", "prior-auth", "procedures",
    "profile", "provider", "providers", "queue", "rejections", "remit", "remits", "remittance", "reports", "resubmit", "results",
    "review", "schedule", "scheduler", "search", "settings", "status", "statements", "submit", "submission", "submissions",
    "summary", "superbill", "tasks", "transactions", "upload", "view", "visit", "visits", "work", "worklist", "workqueue",
  ];

  // Screen headings that may be kept (lower-case, compared after normalising). Any other heading is left out.
  var SCREENS = [
    "account", "appeals", "claim", "claim detail", "claim details", "claim edit", "claim status", "claim status results", "claims",
    "corrected claim", "dashboard", "denial", "denial detail", "denial worklist", "denials", "edit claim", "eligibility",
    "eligibility check", "era", "follow-up", "home", "inbox", "insurance", "notes", "patient chart", "payment posting", "payments",
    "rejections", "remittance", "remittance advice", "reports", "resubmit claim", "search", "search results", "settings",
    "tasks", "work queue", "worklist",
  ];

  // Labels of buttons, links, tabs and fields that may be kept.
  var LABELS = [
    "add", "add note", "amount", "apply", "appeal", "assign", "attach", "back", "billed amount", "cancel", "carc", "charge",
    "check eligibility", "check status", "claim", "claim number", "claim status", "claims", "close", "copy", "copy member id",
    "corrected claim", "cpt", "date of service", "delete", "denial reason", "denials", "details", "diagnosis", "done", "download",
    "edit", "eligibility", "export", "filter", "follow up", "frequency code", "go", "group number", "hcpcs", "home", "icd-10",
    "insurance", "log in", "mark as worked", "member id", "modifier", "modifiers", "next", "notes", "npi", "ok", "open",
    "open claim", "paid amount", "payer", "place of service", "previous", "print", "procedure", "rarc", "reason", "refresh",
    "remittance", "reports", "resubmit", "save", "search", "send", "settings", "sign in", "sign out", "sort", "status", "submit",
    "subscriber id", "units", "upload", "view", "view claim", "worklist",
  ];

  var FIELD_TYPES = [
    // [type, pattern on the raw label/name, read locally only]
    ["member_id", /member|subscriber|insured\s*id|policy\s*(id|#|number)|insurance\s*id/],
    ["claim_id", /claim\s*(#|no|num|number|id)|\bicn\b|payer\s*claim/],
    ["patient_id", /\bmrn\b|medical record|patient\s*(id|#|number)|account\s*(#|no|number)|\bchart\s*#/],
    ["dob", /\bdob\b|birth/],
    ["date", /\bdos\b|date/],
    ["person_name", /\bname\b|first|last|middle/],
    ["phone", /phone|mobile|\bcell\b|\bfax\b/],
    ["email", /e-?mail/],
    ["address", /address|street|city|\bzip\b|postal/],
    ["procedure_code", /\bcpt\b|hcpcs|procedure/],
    ["diagnosis_code", /\bicd|diagnos/],
    ["modifier", /modifier/],
    ["amount", /amount|charge|\bpaid\b|balance|\$|fee|price/],
    ["payer", /payer|payor|insurance|carrier|\bplan\b/],
    ["npi", /\bnpi\b/],
    ["status", /status/],
    ["reason_code", /\bcarc\b|\brarc\b|reason/],
    ["free_text", /note|comment|memo|message|description/],
    ["search", /search|find|lookup/],
  ];

  var ROLES = { a: "link", button: "button", select: "select", textarea: "textarea", summary: "button", option: "option", form: "form" };
  // In a list or table, which row was used can point at which patient: rows are all "n".
  var ROW_TAGS = { tr: true, li: true, option: true, dt: true, dd: true };
  var ROLE_ATTR = { button: "button", link: "link", tab: "tab", menuitem: "menuitem", checkbox: "checkbox", radio: "radio",
    switch: "checkbox", option: "option", combobox: "select", textbox: "input", searchbox: "input", row: "row", gridcell: "cell" };
  var EVENT_TYPES = ["screen", "click", "field_edited", "form_submit"];
  var FIELDS = { event: ["clinic_id", "user_hash", "session_id", "ts", "type", "screen_sig", "element", "app"],
                 element: ["role", "label", "fieldType", "pos"] };

  function norm(s) {
    return String(s == null ? "" : s).toLowerCase().replace(/[\u2018\u2019']/g, "").replace(/[*:\u00a0]+/g, " ")
      .replace(/\s+/g, " ").trim().replace(/[.!?,;]+$/, "");
  }

  function setOf(base, extra) {
    var s = Object.create(null);
    base.concat(extra || []).forEach(function (w) { var n = norm(w); if (n) s[n] = true; });
    return s;
  }

  // Build the vocabulary for one clinic: the lists above plus the clinic's own words (from its policy). The clinic's words
  // pass the same check as an emitted string would, so a policy can't smuggle an identifier in.
  function vocab(policy) {
    policy = policy || {};
    var clean = function (list) { return (Array.isArray(list) ? list : []).map(norm).filter(function (w) { return w && safeWord(w); }); };
    return { routes: setOf(ROUTE_WORDS, clean(policy.route_words)), screens: setOf(SCREENS, clean(policy.screens)),
             labels: setOf(LABELS, clean(policy.labels)) };
  }

  // A word is safe to emit if it has no run of 3+ digits, no @, and is short. Vocabulary words are all like this.
  function safeWord(w) {
    return typeof w === "string" && w.length <= 40 && !/\d{3,}/.test(w) && !/[@?#=&%]/.test(w);
  }

  // "/patients/004512/claims/88123/edit" -> "/patients/:x/claims/:x/edit". Query and fragment are never read.
  function pathTemplate(pathname, v) {
    var segs = String(pathname || "/").split("/");
    var out = segs.map(function (s, i) {
      if (i === 0 && s === "") return "";
      if (s === "") return "";
      var d;
      try { d = decodeURIComponent(s); } catch (e) { d = s; }
      d = d.toLowerCase();
      return v.routes[d] ? d : ":x";
    });
    var t = out.join("/").replace(/(\/:x)+/g, function (m) { return m.length > 3 ? "/:x" : m; });   // a run of unknown segments is one :x
    return t || "/";
  }

  function headingOf(doc) {
    var h = doc && doc.querySelector && doc.querySelector("main h1, h1, [role=heading][aria-level='1'], main h2, h2");
    return h ? (h.textContent || "") : "";
  }

  // The screen's identity: host + path template, plus the heading only if it is a known screen name.
  function screenSig(host, pathname, heading, v) {
    var h = norm(heading);
    var known = v.screens[h] ? h : "";
    return String(host || "").toLowerCase() + pathTemplate(pathname, v) + (known ? " | " + known : "");
  }

  function roleOf(el) {
    if (!el || !el.tagName) return "other";
    var r = norm(el.getAttribute && el.getAttribute("role"));
    if (ROLE_ATTR[r]) return ROLE_ATTR[r];
    var t = el.tagName.toLowerCase();
    if (t === "input") {
      var ty = norm(el.getAttribute("type") || "text");
      if (ty === "submit" || ty === "button" || ty === "reset" || ty === "image") return "button";
      if (ty === "checkbox" || ty === "radio") return ty;
      return "input";
    }
    return ROLES[t] || "other";
  }

  // The text a person would read as this element's label. Read locally, compared to the vocabulary, never sent.
  function rawLabel(el) {
    if (!el || !el.getAttribute) return "";
    var bits = [];
    var aria = el.getAttribute("aria-label");
    if (aria) bits.push(aria);
    var doc = el.ownerDocument;
    if (el.id && doc) {
      try {
        var l = doc.querySelector('label[for="' + String(el.id).replace(/["\\]/g, "") + '"]');
        if (l) bits.push(l.textContent);
      } catch (e) {}
    }
    var wrap = el.closest && el.closest("label");
    if (wrap) bits.push(wrap.textContent);
    var tag = el.tagName.toLowerCase();
    if (tag === "button" || tag === "a" || tag === "summary" || roleOf(el) === "button" || roleOf(el) === "tab" || roleOf(el) === "link") {
      bits.push(el.textContent || "");
    }
    if (tag === "input") {
      var ty = (el.getAttribute("type") || "").toLowerCase();
      if (ty === "submit" || ty === "button") bits.push(el.getAttribute("value") || "");   // a button's caption, not a typed value
    }
    return bits.map(function (b) { return String(b || "").slice(0, 200); }).filter(Boolean);
  }

  // A label is kept only if it is exactly a vocabulary entry. Nothing else, ever.
  function labelOf(el, v) {
    var c = rawLabel(el);
    for (var i = 0; i < c.length; i++) {
      var n = norm(c[i]);
      if (v.labels[n]) return n;
    }
    return null;
  }

  // What kind of value a field holds, from its type and its (local, unsent) label and name. Never from the value.
  function fieldTypeOf(el) {
    if (!el || !el.tagName) return null;
    var tag = el.tagName.toLowerCase();
    var ty = tag === "input" ? norm(el.getAttribute("type") || "text") : tag;
    if (tag !== "input" && tag !== "select" && tag !== "textarea" && roleOf(el) !== "input" && roleOf(el) !== "select") return null;
    if (ty === "submit" || ty === "button" || ty === "reset" || ty === "image" || ty === "hidden") return null;
    if (ty === "password") return "password";
    var text = norm(rawLabel(el).concat([el.getAttribute("name") || "", el.getAttribute("placeholder") || ""]).join(" ").replace(/[_-]+/g, " "));
    for (var i = 0; i < FIELD_TYPES.length; i++) if (FIELD_TYPES[i][1].test(text)) return FIELD_TYPES[i][0];
    if (ty === "date" || ty === "datetime-local" || ty === "month") return "date";
    if (ty === "number") return "number";
    if (ty === "email") return "email";
    if (ty === "tel") return "phone";
    if (ty === "checkbox" || ty === "radio") return "choice";
    if (tag === "select") return "choice";
    if (tag === "textarea") return "free_text";
    return "text";
  }

  // Where the element sits, by tag and position only: "form:1>div:2>input:3". No ids, classes or attributes.
  function posOf(el, depth) {
    var parts = [];
    var cur = el;
    for (var d = 0; cur && cur.tagName && d < (depth || 4); d++) {
      var tag = cur.tagName.toLowerCase();
      if (tag === "html" || tag === "body") break;
      if (!/^[a-z][a-z0-9-]{0,15}$/.test(tag)) tag = "x";
      var n = 1, sib = cur.previousElementSibling;
      while (sib) { if (sib.tagName === cur.tagName) n++; sib = sib.previousElementSibling; }
      parts.unshift(tag + ":" + (ROW_TAGS[tag] ? "n" : Math.min(n, 99)));
      cur = cur.parentElement;
    }
    return parts.join(">");
  }

  // The element an action is about: the nearest interactive ancestor of what was clicked.
  function actionable(el) {
    if (!el || !el.closest) return null;
    return el.closest("button, a[href], input, select, textarea, summary, [role=button], [role=link], [role=tab], [role=menuitem], " +
      "[role=checkbox], [role=radio], [role=switch], [role=option], [role=combobox]");
  }

  function describe(el, v) {
    if (!el) return { role: "page", label: null, fieldType: null, pos: null };
    return { role: roleOf(el), label: labelOf(el, v), fieldType: fieldTypeOf(el), pos: posOf(el) };
  }

  // The last check before an event is queued (and again before a batch is sent): the shape is exactly the schema, every
  // string is built from the vocabulary, and nothing looks like an identifier. Returns a reason, or "" if clean.
  var HEX = /^[a-f0-9]{16,64}$/;
  function problem(ev, v, hosts) {
    if (!ev || typeof ev !== "object") return "not an object";
    var k = Object.keys(ev).sort().join(",");
    if (k !== FIELDS.event.slice().sort().join(",")) return "unexpected fields";
    if (!HEX.test(ev.user_hash) || !HEX.test(ev.session_id)) return "bad ids";
    if (typeof ev.clinic_id !== "string" || !/^[a-z0-9][a-z0-9-]{0,62}$/.test(ev.clinic_id)) return "bad clinic";
    if (typeof ev.ts !== "number" || !isFinite(ev.ts)) return "bad ts";
    if (EVENT_TYPES.indexOf(ev.type) < 0) return "bad type";
    if (typeof ev.app !== "string" || !/^[a-z_]{1,24}$/.test(ev.app)) return "bad app";
    var e = ev.element;
    if (!e || typeof e !== "object" || Object.keys(e).sort().join(",") !== FIELDS.element.slice().sort().join(",")) return "bad element";
    if (typeof e.role !== "string" || !/^[a-z]{1,12}$/.test(e.role)) return "bad role";
    if (e.label !== null && !(typeof e.label === "string" && v.labels[e.label])) return "label not in vocabulary";
    if (e.fieldType !== null && !(typeof e.fieldType === "string" && /^[a-z_]{1,20}$/.test(e.fieldType))) return "bad field type";
    if (e.pos !== null && !(typeof e.pos === "string" && /^([a-z][a-z0-9-]{0,15}|x):(\d{1,2}|n)(>([a-z][a-z0-9-]{0,15}|x):(\d{1,2}|n)){0,5}$/.test(e.pos))) return "bad pos";
    // screen_sig: an allowed host, then only vocabulary segments or :x, then optionally a known screen name
    var m = /^([a-z0-9.-]+)(\/[^ |]*)( \| (.+))?$/.exec(ev.screen_sig || "");
    if (!m) return "bad screen";
    if (hosts && hosts.indexOf(m[1]) < 0) return "host not allowed";
    var segs = m[2].split("/").slice(1);
    for (var i = 0; i < segs.length; i++) if (segs[i] !== "" && segs[i] !== ":x" && !v.routes[segs[i]]) return "path segment not in vocabulary";
    if (m[4] && !v.screens[m[4]]) return "screen name not in vocabulary";
    return "";
  }

  var api = { vocab: vocab, norm: norm, pathTemplate: pathTemplate, headingOf: headingOf, screenSig: screenSig, roleOf: roleOf,
              labelOf: labelOf, fieldTypeOf: fieldTypeOf, posOf: posOf, actionable: actionable, describe: describe,
              problem: problem, FIELDS: FIELDS, EVENT_TYPES: EVENT_TYPES, ROUTE_WORDS: ROUTE_WORDS, SCREENS: SCREENS, LABELS: LABELS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.AlthaisObserve = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
