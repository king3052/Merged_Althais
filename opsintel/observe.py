"""Observation: how employees actually do their work, captured by the Althais Observer extension (extension-observe/)
and, later, the desktop app. Phase 1 of docs/AUTONOMOUS_PLATFORM_PLAN.md.

Rules this module enforces on the server, whatever a client sends:
  - The organization comes from the device token, never the request body.
  - Only sites on the org's approved list are stored; everything else is rejected and counted.
  - Nothing is stored while the org's observation is paused or terminated, or while the enrollment is paused or revoked.
  - Every text field is redacted again here (emails, phone numbers, long digit runs, card and SSN shapes, tokens), paths
    lose their query string and record ids, and field values and clipboard contents are not part of the schema at all.
  - Labels that look like credentials or payment fields are dropped with their event.
  - Event ids are unique per org, so a retried batch stores nothing twice.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import vendor_blocks
from opsintel import models as m

ACTIONS = ("click", "field_focus", "field_change", "form_submit", "navigate", "tab_activate", "tab_leave", "copy", "paste",
           "task_start", "task_end", "idle_start", "idle_end", "app_focus", "window_switch")
SOURCES = ("browser", "desktop")
PRIVACY = ("public", "internal", "restricted")
CAPTURE = {"clicks": True, "fields": True, "forms": True, "navigation": True, "tabs": True, "clipboard": True, "idle": True, "labels": True}
# which capture switch an action needs (task and idle boundaries follow "forms" and "idle")
NEEDS = {"click": "clicks", "field_focus": "fields", "field_change": "fields", "form_submit": "forms", "task_start": "forms",
         "task_end": "forms", "navigate": "navigation", "tab_activate": "tabs", "tab_leave": "tabs", "copy": "clipboard",
         "paste": "clipboard", "idle_start": "idle", "idle_end": "idle", "app_focus": "tabs", "window_switch": "tabs"}
MAX_BATCH, MAX_SITES = 500, 100
INVITE_DAYS = 7
SKEW_FUTURE, MAX_AGE = dt.timedelta(minutes=10), dt.timedelta(days=7)
RATE = (20, 60)                     # 20 batches a minute per enrollment
_hits: Dict[int, deque] = defaultdict(deque)
META_KEYS = {"keys": int, "pasted": bool, "fields": int, "chars": int, "tabs": int, "from_app": str, "kind": str, "ok": bool,
             "frame": int,
             "screen": str}                                            # 1 = the event came from a frame inside the page

# ── redaction (the extension's src/redact.ts applies the same rules before anything leaves the browser) ──────────────
_RX = [
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[ssn]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[card]"),
    (re.compile(r"(?:\+?\d{1,2}[\s.\-]?)?\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4}\b"), "[phone]"),
    (re.compile(r"\b(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{24,}\b"), "[token]"),
    (re.compile(r"\d{5,}"), "[number]"),
]
_DOB = re.compile(r"\b\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}\b")
SENSITIVE = re.compile(r"pass(word|code)?|\bpwd\b|\bpin\b|secret|token|api[ _-]?key|otp|one[ -]?time|verification code|cvv|cvc|"
                       r"security code|card ?number|credit ?card|\bssn\b|social security|routing|account number|\biban\b", re.I)
_ID_SEG = re.compile(r"^(?:\d+|[0-9a-f]{8}-[0-9a-f\-]{27,}|[0-9a-f]{16,}|[A-Za-z0-9_\-]*\d[A-Za-z0-9_\-]{6,})$", re.I)


def scrub(text: str, limit: int = 120, healthcare: bool = False) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    for rx, rep in _RX:
        s = rx.sub(rep, s)
    if healthcare:
        s = _DOB.sub("[date]", s)
    return s[:limit]


# Healthcare mode: an allowlist, not a blocklist. A click, screen or field label is kept only if it is an interface word
# on this list (or the clinic's own vocabulary); a path segment only if it is a route word. Anything else (a patient's
# name on a schedule row, "Chart: Jane Doe", /patients/jane-doe) is dropped. Same lists as observer/src/sanitize.js and
# extension-observe/src/redact.ts, which apply them in the browser first.
HC_ROUTE_WORDS = frozenset(["account", "accounts", "activity", "add", "add_edit_event.php", "adjustments", "admin", "appeal", "appeals", "appointments", "archive", "attachments", "auth", "authorization", "authorizations", "batch", "batches", "benefits", "billing", "billing_report.php", "calendar", "cart", "charge", "charges", "chart", "charts", "check", "claim", "claim-status", "claims", "clearinghouse", "coding", "corrected", "coverage", "create", "dashboard", "demographics.php", "denial", "denials", "detail", "details", "diagnoses", "documents", "dynamic_finder.php", "edit", "eligibility", "eligibility.html", "encounter", "encounter_top.php", "encounters", "encounters.php", "era", "eras", "export", "facesheet", "fee_sheet", "files", "financial", "finder", "follow-up", "followup", "forms.php", "front_payment.php", "history", "home", "inbox", "index", "index.html", "index.php", "insurance", "interface", "invoice", "invoices", "ledger", "list", "load_form.php", "login", "login.php", "main", "main.php", "messages", "messages.php", "new", "notes", "orders", "overview", "patient", "patient_file", "patient_select.php", "patients", "payer", "payers", "payment", "payments", "portal", "pos_checkout.php", "posting", "prior-auth", "procedures", "profile", "provider", "providers", "queue", "rejections", "remit", "remits", "remittance", "reports", "resubmit", "results", "review", "schedule", "scheduler", "search", "settings", "statements", "status", "submission", "submissions", "submit", "summary", "superbill", "tabs", "tasks", "transactions", "upload", "view", "view_form.php", "visit", "visits", "work", "worklist", "workqueue"])
HC_WORDS = frozenset(["account", "add", "add note", "amount", "appeal", "appeals", "apply", "assign", "attach", "back", "batch payments", "billed amount", "billing manager", "calendar", "cancel", "carc", "charge", "check eligibility", "check status", "checkout", "claim", "claim detail", "claim details", "claim edit", "claim number", "claim status", "claim status results", "claims", "close", "comments", "copy", "copy member id", "corrected claim", "cpt", "dashboard", "date of birth", "date of service", "delete", "denial", "denial detail", "denial reason", "denial worklist", "denials", "details", "diagnosis", "done", "download", "edit", "edit claim", "eligibility", "eligibility check", "era", "export", "fee sheet", "fees", "filter", "finder", "flow", "follow up", "follow-up", "frequency code", "go", "group number", "hcpcs", "home", "icd-10", "inbox", "insurance", "log in", "mark as worked", "member id", "messages", "modifier", "modifiers", "next", "notes", "npi", "ok", "open", "open claim", "paid amount", "patient chart", "patient finder", "payer", "payment", "payment posting", "payments", "place of service", "posting payments", "previous", "print", "procedure", "rarc", "reason", "refresh", "rejections", "remittance", "remittance advice", "reports", "resubmit", "resubmit claim", "save", "save current", "search", "search results", "select encounter", "send", "settings", "sign in", "sign out", "sort", "status", "submit", "subscriber id", "tasks", "units", "upload", "view", "view claim", "visit history", "work queue", "worklist"])


def _hc_norm(s: str) -> str:
    s = re.sub(r"\(\d+\)|\[\d+\]", "", str(s or "")).replace("\u2026", "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#&/ \-]+", " ", s.lower())).strip(" -#")


# Names a screen may have. An EHR that never changes its web address still says where you are in a heading or a tab; if one
# of these phrases is in it, the phrase (never the heading) is kept. Longer phrases first. Same list as redact.ts.
HC_SCREENS = ["prior authorization", "code search", "duplicate patients", "payment posting", "check eligibility", "eligibility check", "claim status", "new patient", "patient registration", "refill request", "refill requests", "refills", "lab orders", "lab results", "visit note", "progress note", "progress notes", "work queue", "work list", "worklist", "check-in", "check in", "check-out", "check out", "checkout", "patient search", "search results", "problem list", "office visit", "appointment details", "edit appointment", "new appointment", "eligibility", "coverage", "benefits", "insurance", "schedule", "scheduling", "appointments", "appointment", "calendar", "registration", "demographics", "documents", "messages", "prescriptions", "medications", "orders", "results", "referrals", "referral", "authorizations", "authorization", "intake", "forms", "encounters", "encounter", "visits", "visit", "chart", "allergies", "immunizations", "vitals", "billing", "charges", "claims", "denials", "payments", "invoice", "statements", "tasks", "inbox", "recalls", "recall", "reminders", "reports", "fax", "faxes", "waiting room", "waitlist", "patients", "patient", "dashboard", "home", "collections", "clearinghouse"]


def hc_screen(raw: str) -> str:
    n = " " + re.sub(r"[^a-z\-]+", " ", str(raw or "").lower()) + " "
    return next((s for s in HC_SCREENS if f" {s} " in n), "")


def hc_label(raw: str, extra: frozenset = frozenset()) -> str:
    """A label in healthcare mode: the interface word itself if it's on the allowlist, else ''."""
    n = _hc_norm(raw)
    return n if n and (n in HC_WORDS or n in extra) else ""


def page_template(path: str, healthcare: bool = False) -> str:
    """'/shipments/48213/edit?x=1' -> '/shipments/:id/edit'. No query string, no fragment, no record ids. In healthcare
    mode any segment that isn't a known route word becomes ':x' (a name in a path, like /patients/jane-doe)."""
    p = (path or "/").split("?")[0].split("#")[0]
    if healthcare:
        segs = [(":id" if _ID_SEG.match(s) else s.lower() if s.lower() in HC_ROUTE_WORDS else ":x") for s in p.split("/") if s]
        return ("/" + "/".join(segs))[:255]
    segs = [(":id" if _ID_SEG.match(s) else scrub(s, 40)) for s in p.split("/") if s]
    return ("/" + "/".join(segs))[:255]


# ── policy ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _norm_match(raw: str) -> str:
    """'https://Tms.example.com/app/?x' -> 'tms.example.com/app'. Host (with port) and an optional path prefix."""
    s = (raw or "").strip()
    if "://" not in s:
        s = "https://" + s
    u = urlsplit(s)
    host = (u.hostname or "").lower()
    if not host or not re.fullmatch(r"[a-z0-9.\-]+", host):
        return ""
    if u.port:
        host += f":{u.port}"
    path = re.sub(r"/+$", "", u.path or "")
    return host + path


def default_policy(org: str, industry: str = "") -> m.OpsObsPolicy:
    return m.OpsObsPolicy(org_key=org, status="active", sites="[]", capture=json.dumps(CAPTURE), healthcare_mode=0 if industry and industry != "healthcare" else 1,
                          retention_days=90, idle_seconds=60, version=1)


def policy(db: Session, org: str, create: bool = True) -> Optional[m.OpsObsPolicy]:
    p = db.scalar(select(m.OpsObsPolicy).where(m.OpsObsPolicy.org_key == org))
    if p is None and create:
        p = default_policy(org)
        db.add(p)
        db.flush()
    return p


def sites_of(p: m.OpsObsPolicy) -> List[dict]:
    """The approved sites. One saved before its vendor said no to browser tools (vendor_blocks) is treated as not there."""
    try:
        return [s for s in json.loads(p.sites or "[]") if isinstance(s, dict) and s.get("match") and not vendor_blocks.blocked(s["match"])]
    except ValueError:
        return []


def capture_of(p: m.OpsObsPolicy) -> Dict[str, bool]:
    try:
        got = json.loads(p.capture or "{}")
    except ValueError:
        got = {}
    return {k: bool(got.get(k, v)) for k, v in CAPTURE.items()}


def policy_view(p: m.OpsObsPolicy) -> dict:
    return {"status": p.status, "sites": sites_of(p), "capture": capture_of(p), "healthcare_mode": bool(p.healthcare_mode),
            "retention_days": p.retention_days, "idle_seconds": p.idle_seconds, "version": p.version,
            "updated_by": p.updated_by, "updated_at": _iso(p.updated_at)}


class PolicyError(ValueError):
    pass


def update_policy(db: Session, org: str, body: dict, actor: str) -> m.OpsObsPolicy:
    p = policy(db, org)
    if "status" in body:
        if body["status"] not in ("active", "paused", "terminated"):
            raise PolicyError("Status is active, paused or terminated.")
        p.status = body["status"]
    if "sites" in body:
        sites, seen = [], set()
        for s in body["sites"] or []:
            match = _norm_match(str((s or {}).get("match", "")))
            if not match:
                raise PolicyError(f"Not a website address: {str((s or {}).get('match', ''))[:80]}")
            if vendor_blocks.blocked(match):
                raise PolicyError(vendor_blocks.why(vendor_blocks.blocked(match)))
            if match in seen:
                continue
            seen.add(match)
            sites.append({"match": match, "app": scrub((s or {}).get("app") or match.split("/")[0], 60)})
        if len(sites) > MAX_SITES:
            raise PolicyError(f"At most {MAX_SITES} approved sites.")
        p.sites = json.dumps(sites)
    if "capture" in body:
        cur = capture_of(p)
        cur.update({k: bool(v) for k, v in (body["capture"] or {}).items() if k in CAPTURE})
        p.capture = json.dumps(cur)
    if "healthcare_mode" in body:
        p.healthcare_mode = 1 if body["healthcare_mode"] else 0
    if "retention_days" in body:
        d = int(body["retention_days"])
        if not 1 <= d <= 730:
            raise PolicyError("Keep events between 1 and 730 days.")
        p.retention_days = d
    if "idle_seconds" in body:
        p.idle_seconds = max(15, min(int(body["idle_seconds"]), 3600))
    p.version += 1
    p.updated_by, p.updated_at = actor[:255], m.now()
    db.flush()
    return p


def site_for(p: m.OpsObsPolicy, host: str, path: str) -> Optional[dict]:
    """The approved site an address falls under (longest match wins), or None."""
    host, path = (host or "").lower(), path or "/"
    best = None
    for s in sites_of(p):
        h, _, prefix = s["match"].partition("/")
        if h != host:
            continue
        if prefix and not (path == "/" + prefix or path.startswith("/" + prefix + "/")):
            continue
        if best is None or len(s["match"]) > len(best["match"]):
            best = s
    return best


# ── enrollment ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _h(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def _unb64(s: str) -> str:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()


def _iso(t) -> Optional[str]:
    return (t.isoformat() + "Z") if t else None


def create_invite(db: Session, org: str, label: str, actor: str, server: str, role: str = "") -> Tuple[m.OpsObsInvite, str]:
    """A single-use enrollment key for one employee: 'ALT1.<b64 json {s: server, o: org, c: code}>'. Shown once."""
    code = secrets.token_urlsafe(18)
    inv = m.OpsObsInvite(org_key=org, code_hash=_h(code), label=m.seal({"label": scrub(label, 80), **({"role": role[:16]} if role else {})}), created_by=actor[:255],
                         expires_at=m.now() + dt.timedelta(days=INVITE_DAYS))
    db.add(inv)
    db.flush()
    return inv, "ALT1." + _b64(json.dumps({"s": server.rstrip("/"), "o": org, "c": code}, separators=(",", ":")))


def parse_key(key: str) -> Optional[dict]:
    try:
        if not key.startswith("ALT1."):
            return None
        d = json.loads(_unb64(key[5:].strip()))
        return d if isinstance(d, dict) and d.get("o") and d.get("c") else None
    except Exception:
        return None


def enroll(db: Session, org: str, code: str, client: str, version: str) -> Tuple[Optional[m.OpsObsEnrollment], str]:
    """Exchange a valid, unused, unexpired code for a device token. Returns (enrollment, token) or (None, reason)."""
    inv = db.scalar(select(m.OpsObsInvite).where(m.OpsObsInvite.org_key == org, m.OpsObsInvite.code_hash == _h(code)))
    if inv is None or inv.used_at is not None or inv.expires_at < m.now():
        return None, "This enrollment key isn't valid. It may have been used already or expired. Ask your administrator for a new one."
    secret = secrets.token_urlsafe(32)
    token = f"obs1.{_b64(org)}.{secret}"
    e = m.OpsObsEnrollment(org_key=org, pid="emp-" + secrets.token_hex(4), label=inv.label, client=client if client in SOURCES else "browser",
                           client_version=scrub(version, 32), token_hash=_h(token), status="active", consent_at=m.now())
    db.add(e)
    db.flush()
    inv.used_at, inv.enrollment_id = m.now(), e.id
    for fn in list(ENROLL_HOOKS):
        sp = db.begin_nested()
        try:
            fn(db, org, e, inv.label)
            sp.commit()
        except Exception as ex:                    # noqa: BLE001
            sp.rollback()
            print(f"[observe] enroll hook failed: {type(ex).__name__}", flush=True)
    return e, token


def org_of_token(token: str) -> str:
    mt = re.fullmatch(r"obs1\.([A-Za-z0-9_\-]{1,400})\.[A-Za-z0-9_\-]{30,80}", token or "")
    if not mt:
        return ""
    try:
        return _unb64(mt.group(1))
    except Exception:
        return ""


def enrollment_for(db: Session, org: str, token: str) -> Optional[m.OpsObsEnrollment]:
    e = db.scalar(select(m.OpsObsEnrollment).where(m.OpsObsEnrollment.org_key == org, m.OpsObsEnrollment.token_hash == _h(token)))
    if e is not None and hmac.compare_digest(e.token_hash, _h(token)):
        return e
    return None


def device_state(p: m.OpsObsPolicy, e: m.OpsObsEnrollment) -> dict:
    """What the extension needs to know: whether to observe, where, and what."""
    observing = p.status == "active" and e.status == "active"
    try:
        import agent_loop as al
        agents = al.is_sandbox(p.org_key)                    # agents work only on test systems, so only test clinics see the switch
    except Exception:                                        # noqa: BLE001
        agents = False
    return {"observing": observing, "agents": agents, "org_status": p.status, "enrollment_status": e.status, "paused_by": e.paused_by,
            "pid": e.pid, "policy": {k: v for k, v in policy_view(p).items() if k not in ("updated_by",)}}


def limited(enrollment_id: int) -> bool:
    now, q = time.time(), _hits[enrollment_id]
    while q and now - q[0] > RATE[1]:
        q.popleft()
    if len(q) >= RATE[0]:
        return True
    q.append(now)
    return False


# ── ingestion ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _ts(v) -> Optional[dt.datetime]:
    try:
        if isinstance(v, (int, float)):
            t = dt.datetime.fromtimestamp(v / 1000 if v > 1e11 else v, dt.timezone.utc)
        else:
            t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            t = t.astimezone(dt.timezone.utc) if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
        return t.replace(tzinfo=None)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _meta(raw, healthcare: bool) -> str:
    out = {}
    for k, kind in META_KEYS.items():
        v = (raw or {}).get(k) if isinstance(raw, dict) else None
        if v is None:
            continue
        if kind is int:
            try:
                out[k] = max(0, min(int(v), 10 ** 7))
            except (TypeError, ValueError):
                continue
        elif kind is bool:
            out[k] = bool(v)
        elif k == "screen":                                     # only ever a phrase from the fixed list, in any mode
            if hc_screen(v):
                out[k] = hc_screen(v)
        else:
            out[k] = scrub(v, 60, healthcare)
    return json.dumps(out, separators=(",", ":"))[:1024]


def clean(ev: dict, p: m.OpsObsPolicy, cap: Dict[str, bool]) -> Tuple[Optional[dict], str]:
    """One raw event -> a row's fields, or (None, why it was rejected)."""
    if not isinstance(ev, dict):
        return None, "malformed"
    eid = str(ev.get("event_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{8,64}", eid):
        return None, "malformed"
    action = ev.get("action")
    if action not in ACTIONS:
        return None, "malformed"
    if not cap.get(NEEDS[action], False):
        return None, "not_captured"
    source = ev.get("source") if ev.get("source") in SOURCES else "browser"
    ts = _ts(ev.get("ts"))
    now = m.now()
    if ts is None or ts > now + SKEW_FUTURE or ts < now - MAX_AGE:
        return None, "bad_time"
    hc = bool(p.healthcare_mode)
    raw_label = str(ev.get("label") or "")
    if SENSITIVE.search(raw_label) or ev.get("field_kind") in ("password", "cc", "otp"):
        return None, "sensitive"
    host, page, app = "", "", ""
    if source == "browser":
        u = urlsplit(str(ev.get("url") or ""))
        host = (u.hostname or "").lower() + (f":{u.port}" if u.port else "")
        if vendor_blocks.blocked(host):
            return None, "vendor_blocked"
        site = site_for(p, host, u.path or "/")
        if site is None:
            return None, "unapproved_site"
        app, page = site["app"], page_template(u.path, hc)
    else:
        app = scrub(ev.get("app"), 96, hc)
        if not app:
            return None, "malformed"
        page = scrub(ev.get("window") or "", 120, hc) if not hc else ""
    privacy = ev.get("privacy") if ev.get("privacy") in PRIVACY else "internal"
    if not cap.get("labels", True):                            # labels off: no element name is kept, whatever was sent
        raw_label = ""
    return {"event_id": eid, "session_id": scrub(ev.get("session_id") or "none", 64), "ts": ts, "app": app[:96], "host": host[:255],
            "page": page, "action": action, "label": hc_label(raw_label) if hc else scrub(raw_label, 120),
            "field_kind": scrub(ev.get("field_kind") or "", 24), "duration_ms": max(0, min(int(ev.get("duration_ms") or 0), 86_400_000)),
            "source": source, "privacy": privacy, "meta": _meta(ev.get("meta"), hc)}, ""


# Called with (db, org, enrollment, stored rows) after a batch is stored. A listener's failure never affects ingestion.
# Listeners register themselves (an industry module, outside this core); nothing here knows what they do.
INGEST_HOOKS: list = []
ENROLL_HOOKS: list = []                 # called with (db, org, enrollment, sealed label) once someone joins


def ingest(db: Session, org: str, e: m.OpsObsEnrollment, events: list) -> dict:
    """Store a batch. Returns counts: accepted, duplicate, rejected (by reason). Org comes from the token's enrollment."""
    p = policy(db, org)
    out = {"accepted": 0, "duplicate": 0, "rejected": {}, "state": device_state(p, e)}
    if p.status != "active" or e.status != "active":
        out["rejected"] = {"not_observing": len(events)}
        return out
    cap = capture_of(p)
    rows, why = [], defaultdict(int)
    seen = set()
    for ev in events:
        row, reason = clean(ev, p, cap)
        if row is None:
            why[reason] += 1
            continue
        if row["event_id"] in seen:
            out["duplicate"] += 1
            continue
        seen.add(row["event_id"])
        rows.append(row)
    if rows:
        have = set(db.scalars(select(m.OpsObsEvent.event_id).where(m.OpsObsEvent.org_key == org,
                                                                   m.OpsObsEvent.event_id.in_([r["event_id"] for r in rows]))))
        for r in rows:
            if r["event_id"] in have:
                out["duplicate"] += 1
                continue
            sp = db.begin_nested()
            try:
                db.add(m.OpsObsEvent(org_key=org, enrollment_id=e.id, pid=e.pid, **{k: v for k, v in r.items() if k != "_stored"}))
                db.flush()
                sp.commit()
                out["accepted"] += 1
                r["_stored"] = True
            except IntegrityError:           # the same event arrived concurrently
                sp.rollback()
                out["duplicate"] += 1
    e.last_seen_at = m.now()
    out["rejected"] = dict(why)
    stored = [r for r in rows if r.get("_stored")]
    for r in stored:
        r.pop("_stored", None)
    for fn in list(INGEST_HOOKS):
        sp = db.begin_nested()
        try:
            fn(db, org, e, stored)
            sp.commit()
        except Exception as ex:                    # noqa: BLE001
            sp.rollback()
            print(f"[observe] ingest hook {getattr(fn, '__name__', fn)} failed: {type(ex).__name__}", flush=True)
    return out


def purge(db: Session, org: str) -> int:
    p = policy(db, org, create=False)
    if p is None:
        return 0
    cut = m.now() - dt.timedelta(days=p.retention_days)
    return db.execute(delete(m.OpsObsEvent).where(m.OpsObsEvent.org_key == org, m.OpsObsEvent.ts < cut)).rowcount or 0


# ── dashboard (every number is a count of stored rows) ─────────────────────────────────────────────────────────────
def _label(token: str) -> str:
    try:
        return (m.unseal(token, {}) or {}).get("label", "")
    except Exception:
        return ""


def dashboard(db: Session, org: str, admin: bool) -> dict:
    p = policy(db, org)
    E = m.OpsObsEvent
    total = db.scalar(select(func.count()).select_from(E).where(E.org_key == org)) or 0
    day_ago = m.now() - dt.timedelta(days=1)
    last24 = db.scalar(select(func.count()).select_from(E).where(E.org_key == org, E.ts >= day_ago)) or 0
    last = db.scalar(select(func.max(E.ts)).where(E.org_key == org))
    by_app = db.execute(select(E.app, func.count(), func.count(func.distinct(E.pid)), func.max(E.ts)).where(E.org_key == org)
                        .group_by(E.app).order_by(func.count().desc())).all()
    by_action = db.execute(select(E.action, func.count()).where(E.org_key == org).group_by(E.action).order_by(func.count().desc())).all()
    since = m.now() - dt.timedelta(days=13)
    days = defaultdict(int)
    for (t,) in db.execute(select(E.ts).where(E.org_key == org, E.ts >= since.replace(hour=0, minute=0, second=0, microsecond=0))):
        days[t.date().isoformat()] += 1
    series = [{"day": (since + dt.timedelta(days=i)).date().isoformat(), "events": days.get((since + dt.timedelta(days=i)).date().isoformat(), 0)}
              for i in range(14)]
    per_enr = dict(db.execute(select(E.enrollment_id, func.count()).where(E.org_key == org).group_by(E.enrollment_id)).all())
    enr = sorted(db.scalars(select(m.OpsObsEnrollment).where(m.OpsObsEnrollment.org_key == org)).all(),
                 key=lambda x: (x.status == "revoked", -x.id))           # active and paused first, newest first
    invites = db.scalars(select(m.OpsObsInvite).where(m.OpsObsInvite.org_key == org, m.OpsObsInvite.used_at.is_(None),
                                                      m.OpsObsInvite.expires_at > m.now()).order_by(m.OpsObsInvite.id.desc())).all()
    recent = db.scalars(select(E).where(E.org_key == org).order_by(E.ts.desc(), E.id.desc()).limit(40)).all()
    approved = {s["app"] for s in sites_of(p)}
    return {
        "policy": policy_view(p),
        "totals": {"events": total, "last_24h": last24, "last_event_at": _iso(last), "apps_seen": len(by_app),
                   "enrolled": sum(1 for x in enr if x.status != "revoked"), "observing": sum(1 for x in enr if x.status == "active") if p.status == "active" else 0},
        "apps": [{"app": a, "events": n, "employees": k, "last_at": _iso(t), "approved": a in approved, "synthetic": "(synthetic)" in a.lower() or "synthetic" in a.lower()}
                 for a, n, k, t in by_app],
        "actions": [{"action": a, "events": n} for a, n in by_action],
        "days": series,
        "enrollments": [{"id": x.id, "pid": x.pid, "label": _label(x.label) if admin else "", "client": x.client, "status": x.status,
                         "paused_by": x.paused_by, "enrolled_at": _iso(x.consent_at), "last_seen_at": _iso(x.last_seen_at),
                         "events": per_enr.get(x.id, 0)} for x in enr],
        "invites": [{"id": i.id, "label": _label(i.label) if admin else "", "expires_at": _iso(i.expires_at)} for i in invites] if admin else [],
        "recent": [{"ts": _iso(r.ts), "pid": r.pid, "app": r.app, "page": r.page, "action": r.action, "label": r.label,
                    "field_kind": r.field_kind, "duration_ms": r.duration_ms, "source": r.source,
                    "meta": json.loads(r.meta or "{}")} for r in recent],
    }
