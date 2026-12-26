"""The PHI guard for workflow events. An event reaches workflow_events only if every field has exactly the allowed shape
and nothing in it looks like a person or an identifier. A refused event is counted (phi_rejections) and the Althais
team is alerted (ops_alerts, counts only); its content is never stored, logged or echoed.

Shapes allowed:
    staff_ref        16 lowercase hex (a hash made on the server)
    role             one of ROLES
    screen_template  "<app>:<path template>" with an optional " | <screen name>": short lowercase words, ":id"-style
                     placeholders, no digit runs of 3+, at most 160 characters
    action_type      one of ACTION_TYPES
    ts               epoch milliseconds within the last 8 days and not more than 10 minutes ahead
    duration_ms      0 to 24 hours
    session_id       letters, digits, _ and -, at most 64
"""
from __future__ import annotations

import re
import time
from typing import Optional

ROLES = ("front_desk", "biller", "coder", "clinician", "manager", "other", "unknown")
ACTION_TYPES = ("view", "click", "focus", "edit", "submit", "copy", "paste", "task_start", "task_end", "idle_start", "idle_end")

_STAFF = re.compile(r"[0-9a-f]{16}")
_SESSION = re.compile(r"[A-Za-z0-9_\-]{1,64}")
_TEMPLATE = re.compile(r"[a-z0-9][a-z0-9.\-]{0,59}:(/[a-z0-9_\-.:]{0,40}){0,12}/?( \| [a-z][a-z0-9 \-]{0,39})?")
# what a person, an identifier or a date looks like, in any field (belt and braces after the shape checks)
_LOOKS_LIKE = [
    ("email", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("phone", re.compile(r"\(?\b\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}\b")),
    ("date", re.compile(r"\b\d{1,4}[/\-.]\d{1,2}[/\-.]\d{1,4}\b")),
    ("digits", re.compile(r"\d{3,}")),
    ("name", re.compile(r"\b[A-Z][A-Za-z'\-]+,\s*[A-Z][A-Za-z'\-]+\b")),       # "DOE, JANE" / "Doe, Jane"
    ("mrn", re.compile(r"\b(?:mrn|dob|ssn|acct|member[ _\-]?id|patient[ _\-]?id)\b[\s:#=_\-]*[a-z]*\d", re.I)),
]
MAX_AGE_MS, MAX_AHEAD_MS = 8 * 86_400_000, 10 * 60_000

# Interface words a screen template may contain. Anything else in a path becomes ":x" and an unknown screen name is
# dropped, so a name or an identifier in a URL can't survive however it's spelled ("/patients/jane-doe" ->
# "/patients/:x"). The clinic Observer's own vocabulary (observer/src/sanitize.js) plus common EHR and billing words;
# a clinic can add words in the Observer's settings.
BASE_WORDS = {"schedule", "scheduling", "visit", "visits", "check-in", "checkin", "check-out", "checkout", "review", "scrub", "submit",
              "submission", "charge", "charges", "charge review", "charge entry", "coding", "code", "codes", "queue", "queues", "task",
              "tasks", "worklist", "work queue", "front desk", "registration", "intake", "demographics", "superbill", "batch", "post",
              "posting", "statement", "statements", "collections", "refund", "refunds", "write-off", "adjustment", "encounter",
              "patient", "insurance", "claim", "claims", "submit claim", "eligibility", "coverage", "authorization", "orders",
              "results", "documents", "notes", "chart", "summary", "settings", "reports", "search", "home", "dashboard", "inbox",
              "messages", "view", "edit", "new", "list", "detail", "details", "history", "ledger", "payments", "remits", "era",
              "appeal", "appeals", "denial", "denials", "scrubber", "rejections", "status", "appointment", "appointments", "refills", "phone", "forms",
              # Althais's own test screens (the mock EMR and payer portal), so a recorded workflow can tell them apart
              "static", "mock-emr", "mock-dental", "portal.html", "register.html", "patient.html", "claim.html", "chart.html", "index.html",
              # OpenEMR's own screen files (fixed names in its code), so its screens can be told apart
              "add_edit_event.php", "calendar", "eligibility.html", "interface", "main", "main.php", "tabs", "finder", "dynamic_finder.php", "patient_file", "encounter_top.php", "forms.php", "load_form.php", "view_form.php", "fee_sheet", "demographics.php", "patient_select.php", "billing_report.php", "front_payment.php", "pos_checkout.php", "messages.php", "index.php", "login.php", "encounters.php"}


def _screen_names() -> set:
    try:
        from opsintel.observe import HC_SCREENS
        return set(HC_SCREENS)
    except Exception:                            # noqa: BLE001
        return set()


def vocabulary(extra=()) -> set:
    try:
        import observe
        words = set(observe.ROUTE_WORDS) | set(observe.SCREENS)
    except Exception:                            # noqa: BLE001
        words = set()
    return {w.lower() for w in words} | BASE_WORDS | _screen_names() | {str(w).lower() for w in extra if isinstance(w, str)}


def vocab_template(tpl: str, words: set) -> str:
    """Keep the app, known path words and ":"-placeholders; everything else in the path -> ":x"; an unknown screen name
    (any word not in the vocabulary) is dropped."""
    if not isinstance(tpl, str) or ":" not in tpl:
        return tpl
    app, rest = tpl.split(":", 1)
    path, _, name = rest.partition(" | ")
    segs = []
    for seg in path.split("/")[1:]:
        if not seg:
            continue
        segs.append(seg if seg.startswith(":") or seg in words else ":x")
    out = f"{app}:/" + "/".join(segs)
    nm = name.strip().lower()
    if nm and (nm in words or all(w in words for w in nm.split())):
        out += " | " + nm
    return out


def looks_like_phi(value: str) -> Optional[str]:
    """The kind of identifier a string looks like, or None."""
    for kind, rx in _LOOKS_LIKE:
        if rx.search(value or ""):
            return kind
    return None


def check(ev: dict, now_ms: Optional[int] = None) -> str:
    """"" if the projected event may be stored, else the reason it's refused (a category word, never the content)."""
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    keys = {"staff_ref", "role", "screen_template", "action_type", "ts", "duration_ms", "session_id"}
    if not isinstance(ev, dict) or not keys <= set(ev):
        return "shape"
    if not isinstance(ev["staff_ref"], str) or not _STAFF.fullmatch(ev["staff_ref"]):
        return "staff_ref"
    if ev["role"] not in ROLES:
        return "role"
    if ev["action_type"] not in ACTION_TYPES:
        return "action_type"
    t = ev["ts"]
    if not isinstance(t, int) or isinstance(t, bool) or not (now_ms - MAX_AGE_MS <= t <= now_ms + MAX_AHEAD_MS):
        return "ts"
    d = ev["duration_ms"]
    if not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 86_400_000:
        return "duration"
    s = ev["session_id"]
    if not isinstance(s, str) or not _SESSION.fullmatch(s):
        return "session"
    tpl = ev["screen_template"]
    if not isinstance(tpl, str) or len(tpl) > 160 or not _TEMPLATE.fullmatch(tpl):
        return "screen_template"
    kind = looks_like_phi(tpl)
    if kind:
        return "phi_" + kind
    return ""
