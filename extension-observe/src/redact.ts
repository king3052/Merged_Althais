// Local redaction, applied to every event before it leaves the browser. The server (opsintel/observe.py) applies the
// same rules again, so a bug here can't leak more than the server allows. Field values and clipboard text are never read
// into an event at all; these rules are for labels and paths.

const ALTHAIS_RX: Array<[RegExp, string]> = [
  [/[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}/g, "[email]"],
  [/\b\d{3}-\d{2}-\d{4}\b/g, "[ssn]"],
  [/\b(?:\d[ -]?){13,19}\b/g, "[card]"],
  [/(?:\+?\d{1,2}[\s.\-]?)?\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4}\b/g, "[phone]"],
  [/\b(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{24,}\b/g, "[token]"],
  [/\d{5,}/g, "[number]"],
];
const ALTHAIS_DOB = /\b\d{1,2}[\/\-.]\d{1,2}[\/\-.]\d{2,4}\b/g;
const ALTHAIS_SENSITIVE = /pass(word|code)?|\bpwd\b|\bpin\b|secret|token|api[ _-]?key|otp|one[ -]?time|verification code|cvv|cvc|security code|card ?number|credit ?card|\bssn\b|social security|routing|account number|\biban\b/i;
const ALTHAIS_ID_SEG = /^(?:\d+|[0-9a-f]{8}-[0-9a-f\-]{27,}|[0-9a-f]{16,}|[A-Za-z0-9_\-]*\d[A-Za-z0-9_\-]{6,})$/i;

function althaisScrub(text: unknown, limit = 120, healthcare = false): string {
  let s = String(text == null ? "" : text).replace(/\s+/g, " ").trim();
  for (const [rx, rep] of ALTHAIS_RX) s = s.replace(rx, rep);
  if (healthcare) s = s.replace(ALTHAIS_DOB, "[date]");
  return s.slice(0, limit);
}

function althaisSensitive(label: string): boolean {
  return ALTHAIS_SENSITIVE.test(label || "");
}

// "https://x.com/shipments/48213/edit?q=1#a" -> "https://x.com/shipments/:id/edit". No query, no fragment, no record ids.
// `site` is the approved site the address falls under: its own path ("portal.com/provider") is what an administrator typed,
// not something about a patient, so it stays as it is. Without it, a site approved by path would stop matching its approval.
function althaisCleanUrl(href: string, healthcare = false, site: AlthaisSite | null = null): string {
  try {
    const u = new URL(href);
    const i = site ? site.match.indexOf("/") : -1, own = i < 0 || !site ? 0 : site.match.slice(i).split("/").filter(Boolean).length;
    const segs = u.pathname.split("/").filter(Boolean).map((s, k) => (k < own ? s : ALTHAIS_ID_SEG.test(s) ? ":id"
      : healthcare ? (ALTHAIS_HC_ROUTES.has(s.toLowerCase()) ? s.toLowerCase() : ":x") : althaisScrub(decodeURIComponent(s), 40)));
    return `${u.protocol}//${u.host}/${segs.join("/")}`;
  } catch (e) {
    return "";
  }
}

// Healthcare mode: an allowlist. Labels are kept only if they're interface words; path segments only if they're route
// words. Same lists as opsintel/observe.py (which applies them again) and observer/src/sanitize.js.
const ALTHAIS_HC_ROUTES = new Set<string>(["account", "accounts", "activity", "add", "add_edit_event.php", "adjustments", "admin", "appeal", "appeals", "appointments", "archive", "attachments", "auth", "authorization", "authorizations", "batch", "batches", "benefits", "billing", "billing_report.php", "calendar", "cart", "charge", "charges", "chart", "charts", "check", "claim", "claim-status", "claims", "clearinghouse", "coding", "corrected", "coverage", "create", "dashboard", "demographics.php", "denial", "denials", "detail", "details", "diagnoses", "documents", "dynamic_finder.php", "edit", "eligibility", "eligibility.html", "encounter", "encounter_top.php", "encounters", "encounters.php", "era", "eras", "export", "facesheet", "fee_sheet", "files", "financial", "finder", "follow-up", "followup", "forms.php", "front_payment.php", "history", "home", "inbox", "index", "index.html", "index.php", "insurance", "interface", "invoice", "invoices", "ledger", "list", "load_form.php", "login", "login.php", "main", "main.php", "messages", "messages.php", "new", "notes", "orders", "overview", "patient", "patient_file", "patient_select.php", "patients", "payer", "payers", "payment", "payments", "portal", "pos_checkout.php", "posting", "prior-auth", "procedures", "profile", "provider", "providers", "queue", "rejections", "remit", "remits", "remittance", "reports", "resubmit", "results", "review", "schedule", "scheduler", "search", "settings", "statements", "status", "submission", "submissions", "submit", "summary", "superbill", "tabs", "tasks", "transactions", "upload", "view", "view_form.php", "visit", "visits", "work", "worklist", "workqueue"]);
const ALTHAIS_HC_WORDS = new Set<string>(["account", "add", "add note", "amount", "appeal", "appeals", "apply", "assign", "attach", "back", "batch payments", "billed amount", "billing manager", "calendar", "cancel", "carc", "charge", "check eligibility", "check status", "checkout", "claim", "claim detail", "claim details", "claim edit", "claim number", "claim status", "claim status results", "claims", "close", "comments", "copy", "copy member id", "corrected claim", "cpt", "dashboard", "date of birth", "date of service", "delete", "denial", "denial detail", "denial reason", "denial worklist", "denials", "details", "diagnosis", "done", "download", "edit", "edit claim", "eligibility", "eligibility check", "era", "export", "fee sheet", "fees", "filter", "finder", "flow", "follow up", "follow-up", "frequency code", "go", "group number", "hcpcs", "home", "icd-10", "inbox", "insurance", "log in", "mark as worked", "member id", "messages", "modifier", "modifiers", "next", "notes", "npi", "ok", "open", "open claim", "paid amount", "patient chart", "patient finder", "payer", "payment", "payment posting", "payments", "place of service", "posting payments", "previous", "print", "procedure", "rarc", "reason", "refresh", "rejections", "remittance", "remittance advice", "reports", "resubmit", "resubmit claim", "save", "save current", "search", "search results", "select encounter", "send", "settings", "sign in", "sign out", "sort", "status", "submit", "subscriber id", "tasks", "units", "upload", "view", "view claim", "visit history", "work queue", "worklist"]);

function althaisHcNorm(s: unknown): string {
  return String(s == null ? "" : s).replace(/\(\d+\)|\[\d+\]/g, "").replace(/\u2026/g, "").toLowerCase()
    .replace(/[^a-z0-9#&/ \-]+/g, " ").replace(/\s+/g, " ").replace(/^[\s\-#]+|[\s\-#]+$/g, "");
}

// The label to send in healthcare mode: the interface word itself, or "" (the event then says only what kind of element).
function althaisHcLabel(text: unknown): string {
  const n = althaisHcNorm(text);
  return n && ALTHAIS_HC_WORDS.has(n) ? n : "";
}

interface AlthaisSite { match: string; app: string }

// EHR vendors that don't allow browser tools on their screens: never watched and never worked in, whatever the clinic's
// settings say. The same words as vendor_blocks.py on the server (tests/test_vendor_blocks.py compares them).
const ALTHAIS_BLOCKED: string[] = ["athenahealth", "athenanet", "athenaone"];
function althaisBlocked(host: string): boolean {
  const h = String(host || "").toLowerCase().split("/")[0];
  return ALTHAIS_BLOCKED.some((w) => h.includes(w));
}

// The approved site an address falls under (longest match wins). Same rule as observe.site_for on the server.
function althaisSiteFor(sites: AlthaisSite[], href: string): AlthaisSite | null {
  let u: URL;
  try { u = new URL(href); } catch (e) { return null; }
  if (u.protocol !== "https:" && u.protocol !== "http:") return null;
  const host = u.host.toLowerCase();
  if (althaisBlocked(host)) return null;
  let best: AlthaisSite | null = null;
  for (const s of sites || []) {
    const i = s.match.indexOf("/");
    const h = i < 0 ? s.match : s.match.slice(0, i);
    const prefix = i < 0 ? "" : s.match.slice(i);
    if (h !== host) continue;
    if (prefix && !(u.pathname === prefix || u.pathname.startsWith(prefix + "/"))) continue;
    if (!best || s.match.length > best.match.length) best = s;
  }
  return best;
}

// Chrome match patterns ignore ports, so "localhost:8000/x" becomes "*://localhost/x*"; althaisSiteFor still checks the port.
function althaisPattern(match: string): string {
  const i = match.indexOf("/");
  const host = (i < 0 ? match : match.slice(0, i)).replace(/:\d+$/, "");
  const prefix = i < 0 ? "" : match.slice(i);
  return `*://${host}${prefix || "/"}*`;
}

// The host permissions an approved site needs: one per scheme ("http://host/*", "https://host/*"). Chrome only accepts
// requests it can match against the manifest's optional_host_permissions, and it won't match "*://host/*" to them.
// Permissions are per host; the port and path are checked separately by althaisSiteFor.
function althaisOrigins(match: string): string[] {
  const i = match.indexOf("/");
  const host = (i < 0 ? match : match.slice(0, i)).replace(/:\d+$/, "");
  return [`http://${host}/*`, `https://${host}/*`];
}

// Names a screen may have (opsintel/observe.py HC_SCREENS). The phrase itself is returned, never the text it was found in,
// so "Insurance: Doe, Jane" becomes "insurance".
const ALTHAIS_HC_SCREENS: string[] = ["prior authorization", "code search", "duplicate patients", "payment posting", "check eligibility", "eligibility check", "claim status", "new patient", "patient registration", "refill request", "refill requests", "refills", "lab orders", "lab results", "visit note", "progress note", "progress notes", "work queue", "work list", "worklist", "check-in", "check in", "check-out", "check out", "checkout", "patient search", "search results", "problem list", "office visit", "appointment details", "edit appointment", "new appointment", "eligibility", "coverage", "benefits", "insurance", "schedule", "scheduling", "appointments", "appointment", "calendar", "registration", "demographics", "documents", "messages", "prescriptions", "medications", "orders", "results", "referrals", "referral", "authorizations", "authorization", "intake", "forms", "encounters", "encounter", "visits", "visit", "chart", "allergies", "immunizations", "vitals", "billing", "charges", "claims", "denials", "payments", "invoice", "statements", "tasks", "inbox", "recalls", "recall", "reminders", "reports", "fax", "faxes", "waiting room", "waitlist", "patients", "patient", "dashboard", "home", "collections", "clearinghouse"];
function althaisHcScreen(text: unknown): string {
  const n = " " + String(text == null ? "" : text).toLowerCase().replace(/[^a-z\-]+/g, " ") + " ";
  return ALTHAIS_HC_SCREENS.find((s) => n.includes(" " + s + " ")) || "";
}

// OpenEMR's own screens, known by the file its code gives each one: [end of the path, query key, query value, screen name].
// Kept the same as clinic_program/screens.py OPENEMR (tests/test_find_everything.py compares them). The query string is
// only compared with the fixed words here; nothing from it is kept or sent.
const ALTHAIS_OPENEMR: Array<[string, string, string, string]> = [["/patient_file/encounter/load_form.php", "formname", "fee_sheet", "charges"],
  ["/patient_file/encounter/load_form.php", "formname", "vitals", "vitals"],
  ["/patient_file/encounter/load_form.php", "formname", "soap", "visit note"],
  ["/patient_file/encounter/load_form.php", "formname", "clinical_notes", "visit note"],
  ["/patient_file/encounter/load_form.php", "formname", "procedure_order", "lab orders"],
  ["/patient_file/encounter/load_form.php", "formname", "prior_auth", "prior authorization"],
  ["/patient_file/encounter/view_form.php", "formname", "fee_sheet", "charges"],
  ["/patient_file/encounter/view_form.php", "formname", "vitals", "vitals"],
  ["/patient_file/encounter/view_form.php", "formname", "soap", "visit note"],
  ["/patient_file/encounter/view_form.php", "formname", "clinical_notes", "visit note"],
  ["/patient_file/encounter/view_form.php", "formname", "procedure_order", "lab orders"],
  ["/patient_file/encounter/view_form.php", "formname", "prior_auth", "prior authorization"],
  ["/main/messages/messages.php", "go", "Recalls", "recalls"],
  ["/main/messages/messages.php", "", "", "messages"],
  ["/controller.php", "document", "", "documents"],
  ["/controller.php", "prescription", "", "prescriptions"],
  ["/main/calendar/add_edit_event.php", "", "", "appointment"],
  ["/main/calendar/find_patient_popup.php", "", "", "patient search"],
  ["/main/calendar/index.php", "", "", "schedule"],
  ["/main/main_info.php", "", "", "schedule"],
  ["/main/finder/dynamic_finder.php", "", "", "patient search"],
  ["/main/finder/patient_select.php", "", "", "patient search"],
  ["/patient_tracker/patient_tracker.php", "", "", "waiting room"],
  ["/new/new.php", "", "", "new patient"],
  ["/new/new_comprehensive.php", "", "", "new patient"],
  ["/patient_file/summary/insurance_edit.php", "", "", "insurance"],
  ["/patient_file/summary/demographics.php", "", "", "patient"],
  ["/patient_file/summary/demographics_full.php", "", "", "demographics"],
  ["/patient_file/summary/pnotes_full.php", "", "", "messages"],
  ["/patient_file/summary/labdata.php", "", "", "lab results"],
  ["/patient_file/summary/stats_full.php", "", "", "problem list"],
  ["/patient_file/history/encounters.php", "", "", "visits"],
  ["/patient_file/encounter/forms.php", "", "", "visit"],
  ["/patient_file/encounter/find_code_popup.php", "", "", "code search"],
  ["/patient_file/transaction/transactions.php", "", "", "referrals"],
  ["/patient_file/transaction/add_transaction.php", "", "", "referral"],
  ["/patient_file/front_payment.php", "", "", "payments"],
  ["/patient_file/pos_checkout.php", "", "", "checkout"],
  ["/patient_file/manage_dup_patients.php", "", "", "duplicate patients"],
  ["/forms/newpatient/new.php", "", "", "visit"],
  ["/orders/orders_results.php", "", "", "lab results"],
  ["/orders/pending_orders.php", "", "", "lab orders"],
  ["/orders/pending_followup.php", "", "", "lab results"],
  ["/billing/billing_report.php", "", "", "claims"],
  ["/billing/billing_tracker.php", "", "", "claim status"],
  ["/billing/new_payment.php", "", "", "payment posting"],
  ["/billing/sl_eob_search.php", "", "", "invoice"],
  ["/billing/sl_eob_invoice.php", "", "", "invoice"],
  ["/billing/edi_270.php", "", "", "eligibility"],
  ["/billing/edi_271.php", "", "", "coverage"],
  ["/reports/collections_report.php", "", "", "collections"],
  ["/reports/referrals_report.php", "", "", "referrals"],
  ["/reports/appointments_report.php", "", "", "appointments"],
  ["/fax/faxq.php", "", "", "faxes"]];
function althaisKnown(href: string): string {
  try {
    const u = new URL(href);
    if (!u.pathname.includes("/interface/") && !u.pathname.endsWith("/controller.php")) return "";
    const hit = ALTHAIS_OPENEMR.find(([end, key, val]) => u.pathname.endsWith(end) && (!key || (u.searchParams.has(key) && (!val || u.searchParams.get(key) === val))));
    return hit ? hit[3] : "";
  } catch (e) {
    return "";
  }
}

(globalThis as any).AlthaisRedact = { known: althaisKnown, screen: althaisHcScreen, scrub: althaisScrub, sensitive: althaisSensitive, cleanUrl: althaisCleanUrl, hcLabel: althaisHcLabel, siteFor: althaisSiteFor, blocked: althaisBlocked, pattern: althaisPattern, origins: althaisOrigins };
