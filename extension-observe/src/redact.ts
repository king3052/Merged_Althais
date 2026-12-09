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
function althaisCleanUrl(href: string): string {
  try {
    const u = new URL(href);
    const segs = u.pathname.split("/").filter(Boolean).map((s) => (ALTHAIS_ID_SEG.test(s) ? ":id" : althaisScrub(decodeURIComponent(s), 40)));
    return `${u.protocol}//${u.host}/${segs.join("/")}`;
  } catch (e) {
    return "";
  }
}

interface AlthaisSite { match: string; app: string }

// The approved site an address falls under (longest match wins). Same rule as observe.site_for on the server.
function althaisSiteFor(sites: AlthaisSite[], href: string): AlthaisSite | null {
  let u: URL;
  try { u = new URL(href); } catch (e) { return null; }
  if (u.protocol !== "https:" && u.protocol !== "http:") return null;
  const host = u.host.toLowerCase();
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

(globalThis as any).AlthaisRedact = { scrub: althaisScrub, sensitive: althaisSensitive, cleanUrl: althaisCleanUrl, siteFor: althaisSiteFor, pattern: althaisPattern, origins: althaisOrigins };
