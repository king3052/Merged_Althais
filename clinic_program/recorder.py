"""Workflow Recorder -> agent: the screen-automation FALLBACK (addendum, Change 2). Used only when neither the
clearinghouse nor an EHR API can do a step (registry.py's execution hierarchy).

Recording (a staff member presses "Record this task" in the Ops Observer extension; separate from passive observation):
    each step is a TEMPLATE: the screen (path template), the control's identity (its label, role and, when stable, its
    name or id), the action (click | type | select | submit | navigate), and for typed values a VARIABLE slot
    ("{subscriber_id}"). The typed value itself is never captured, stored or sent; neither are screenshots.

Compiling a recording -> a parameterized workflow definition:
    before each step   a precondition: the expected screen is showing, exactly one control matches the identity, and no
                       dialog or popup is open
    after each write   a read-back: the control now shows the intended value
    anything else      STOP and escalate to a person: an unexpected screen, a popup, a missing or ambiguous control, a
                       mismatch. The executor never guesses.

Running:
    dry_run   (the default, and every workflow's first mode) checks every precondition on the live page and performs no
              write: it records what it would type and click
    live      performs writes only when a person approved this run, only on a test host (the mock EMR, athena's
              sandbox) while ALTHAIS keeps screen automation in development, and only with synthetic patients
Vendors whose terms may forbid automated access (Epic) are blocked unless written permission is recorded for the clinic.
A dedicated, least-privilege service account per clinic logs in to the EHR (credentials in Secret Manager); never a
staff member's own login. No model sees the screen here: controls are found by their identity, not by a model reading
pixels. (If a computer-use model is added later, it must be BAA-covered and GA for PHI; Preview = synthetic data only.)
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Dict, List, Optional, Protocol, Tuple
from urllib.parse import urlsplit

from sqlalchemy import DateTime, Integer, String, Text, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

import agent_loop as al
import vendor_blocks
from auth import Base, engine
from clinic_program import phi

_now = lambda: dt.datetime.utcnow()   # noqa: E731
ACTIONS = ("click", "type", "select", "submit", "navigate")
WRITES = ("type", "select", "submit")
_VAR = re.compile(r"\{[a-z][a-z0-9_]{0,30}\}")
_SEL = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{0,40}")          # a name or id: letters first, no long digit runs (checked below)
MAX_STEPS = 60
# Vendors whose terms may prohibit automated access: never automated without written permission recorded for the clinic.
RESTRICTED = {"epic": ("epic", "mychart", "epiccare", "epichosted"), "athenahealth": ("athenahealth", "athenanet", "athenaone"),
              "oracle_health": ("cerner", "oraclehealth"), "experity": ("experity", "docutap", "practicevelocity")}
RESTRICTED_NOTE = {"epic": "Epic's terms restrict automated access to its applications: written permission from Epic and the clinic is required.",
                   "athenahealth": vendor_blocks.why("athenahealth"),
                   "oracle_health": "Oracle Health's terms govern automated access: use the API, or get written permission.",
                   "experity": "Experity's terms govern automated access: written permission is required."}
SANDBOX_HOSTS = ("127.0.0.1", "localhost", "test.althais.com", "app.althais.com", "althais.com")


class RecorderError(ValueError):
    pass


class Recording(Base):
    __tablename__ = "program_recordings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(120))
    host: Mapped[str] = mapped_column(String(255), default="")
    staff_ref: Mapped[str] = mapped_column(String(24), default="")
    steps: Mapped[str] = mapped_column(Text, default="[]")                 # templates only (validated)
    definition: Mapped[str] = mapped_column(Text, default="")              # compiled workflow
    status: Mapped[str] = mapped_column(String(16), default="recorded")    # recorded | compiled | dry_run_ok | retired
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class WorkflowRun(Base):
    __tablename__ = "program_workflow_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    recording_id: Mapped[int] = mapped_column(Integer, index=True)
    mode: Mapped[str] = mapped_column(String(8))                            # dry_run | live
    status: Mapped[str] = mapped_column(String(16), default="pending")     # pending | approved | done | stopped | refused
    approved_by: Mapped[str] = mapped_column(String(255), default="")
    log: Mapped[str] = mapped_column(Text, default="[]")                    # per step: action, control label, variable NAME, outcome
    escalation: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class VendorPermission(Base):
    __tablename__ = "program_vendor_permissions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    vendor: Mapped[str] = mapped_column(String(40))
    document: Mapped[str] = mapped_column(String(200))
    granted_by: Mapped[str] = mapped_column(String(255))
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class RecordRequest(Base):
    """An automation candidate a person confirmed: the extension asks the people in the task's role to record it."""
    __tablename__ = "program_record_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_key: Mapped[str] = mapped_column(String(64), index=True)
    finding_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(160))                     # the task, by its screens (no patient detail)
    screens: Mapped[str] = mapped_column(Text, default="[]")           # the usual path, screen templates
    role: Mapped[str] = mapped_column(String(40), default="")
    status: Mapped[str] = mapped_column(String(12), default="open")    # open | recorded | closed
    recording_id: Mapped[int] = mapped_column(Integer, default=0)
    by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


TABLES = ("program_recordings", "program_workflow_runs", "program_vendor_permissions", "program_record_requests")
Base.metadata.create_all(engine, tables=[Base.metadata.tables[t] for t in TABLES])
try:
    with engine.begin() as _c:
        if _c.dialect.name == "postgresql":
            for _t in TABLES:
                _c.execute(text(f"ALTER TABLE {_t} ENABLE ROW LEVEL SECURITY"))
                _c.execute(text(f"ALTER TABLE {_t} FORCE ROW LEVEL SECURITY"))
                _c.execute(text(f"DROP POLICY IF EXISTS {_t}_tenant ON {_t}"))
                _c.execute(text(f"CREATE POLICY {_t}_tenant ON {_t} USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                                   f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
except Exception as _e:                  # never take the app down
    print(f"[RECORDER] row-level security not enabled: {type(_e).__name__}", flush=True)


# ── validating a recording: templates, never values ─────────────────────────────────────────────────────────────

def _label_ok(label: str) -> bool:
    return bool(label) and len(label) <= 60 and not phi.looks_like_phi(label) and re.fullmatch(r"[A-Za-z][A-Za-z0-9 #/()\-.,'?]{0,59}", label) is not None


def clean_step(raw: dict, words: set) -> Tuple[Optional[dict], str]:
    """One recorded step -> its template, or (None, why). Any key we don't know (like a value) is refused, not dropped:
    a client that sends a value is broken and the whole recording is refused."""
    allowed = {"action", "screen", "control", "variable"}
    if not isinstance(raw, dict) or set(raw) - allowed or raw.get("action") not in ACTIONS:
        return None, "shape"
    screen = phi.vocab_template(str(raw.get("screen") or ""), words)
    if not re.fullmatch(r"[a-z0-9][a-z0-9.\-]{0,59}:(/[a-z0-9_\-.:]{0,40}){0,12}/?( \| [a-z][a-z0-9 \-]{0,39})?", screen) or phi.looks_like_phi(screen):
        return None, "screen"
    c = raw.get("control") or {}
    if raw["action"] == "navigate":
        return {"action": "navigate", "screen": screen, "control": None, "variable": None}, ""
    if not isinstance(c, dict) or set(c) - {"label", "role", "name", "id"}:
        return None, "control"
    label, role = str(c.get("label") or "").strip(), str(c.get("role") or "").strip().lower()
    if not _label_ok(label) or role not in ("textbox", "combobox", "button", "link", "checkbox", "radio", "date"):
        return None, "control"
    ctl = {"label": label, "role": role}
    for k in ("name", "id"):
        v = str(c.get(k) or "")
        if v and _SEL.fullmatch(v) and not re.search(r"\d{3,}", v):
            ctl[k] = v
    var = raw.get("variable")
    if raw["action"] in ("type", "select"):
        if not isinstance(var, str) or not _VAR.fullmatch(var):
            return None, "variable"
    elif var is not None:
        return None, "variable"
    return {"action": raw["action"], "screen": screen, "control": ctl, "variable": var}, ""


def vendor_of(host: str) -> Optional[str]:
    h = (host or "").lower()
    return next((v for v, keys in RESTRICTED.items() if any(k in h for k in keys)), None)


def vendor_allowed(db: Session, org: str, host: str) -> Tuple[bool, str]:
    v = vendor_of(host)
    if v is None:
        return True, ""
    if vendor_blocks.blocked(host):                               # the vendor said no: a clinic can't permit it, Preview included
        return False, RESTRICTED_NOTE[v]
    if db.scalar(select(VendorPermission.id).where(VendorPermission.org_key == org, VendorPermission.vendor == v)):
        return True, f"written permission recorded for {v}"
    return False, RESTRICTED_NOTE[v]


def record_permission(db: Session, org: str, vendor: str, document: str, who: str) -> None:
    if vendor not in RESTRICTED:
        raise RecorderError("Unknown vendor.")
    if vendor in vendor_blocks.BLOCKED:
        raise RecorderError(vendor_blocks.why(vendor))
    document = re.sub(r"\s+", " ", str(document or "")).strip()
    if not document or len(document) > 200:
        raise RecorderError("Say where the written permission is kept.")
    db.add(VendorPermission(org_key=org, vendor=vendor, document=document, granted_by=who[:255]))
    al.audit(db, org, who, "program_vendor_permission", detail=f"{vendor}: {document[:150]}")
    db.commit()


def request_view(q: RecordRequest) -> dict:
    return {"id": q.id, "finding_id": q.finding_id, "name": q.name, "screens": json.loads(q.screens or "[]"), "role": q.role,
            "status": q.status, "recording_id": q.recording_id, "at": q.created_at.isoformat() + "Z"}


def open_requests(db: Session, org: str, role: str = "") -> List[RecordRequest]:
    """Open requests for a role ("" or "unknown" sees every open request: a person without a role set may still do it)."""
    q = select(RecordRequest).where(RecordRequest.org_key == org, RecordRequest.status == "open")
    rows = db.scalars(q.order_by(RecordRequest.id)).all()
    return [r for r in rows if not role or role == "unknown" or not r.role or r.role == role]


def request_recording(db: Session, org: str, finding, who: str) -> RecordRequest:
    """From a confirmed automation candidate: one open request per finding."""
    have = db.scalar(select(RecordRequest).where(RecordRequest.org_key == org, RecordRequest.finding_id == finding.id))
    if have:
        return have
    ev = json.loads(finding.evidence or "{}")
    c = ev.get("counts") or {}
    path = c.get("path") or []
    names = [p.split(" | ")[-1] if " | " in p else p.split(":", 1)[-1] for p in path]
    title = " → ".join(dict.fromkeys(names)) or "a routine task"          # screen names only: no counts, no numbers
    q = RecordRequest(org_key=org, finding_id=finding.id, name=title[:160], screens=json.dumps(path),
                      role=str(c.get("role") or "")[:40], by=who[:200])
    db.add(q)
    db.flush()
    al.audit(db, org, who, "program_record_request", detail=f"request {q.id} for finding {finding.id}, role {q.role or 'any'}")
    return q


def save(db: Session, org: str, name: str, host: str, staff_ref: str, steps: list, request_id: int = 0) -> Recording:
    from clinic_program import observation
    p = observation.latest(db, org)
    if p is None or not p.consent_recorded_at:
        raise RecorderError("The clinic's consent must be recorded (Observation period) before tasks can be recorded.")
    if vendor_blocks.blocked(host):
        raise RecorderError(vendor_blocks.why(vendor_blocks.blocked(host)))
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:120]
    if not name or phi.looks_like_phi(name):
        raise RecorderError("Name the task (no patient details).")
    if not isinstance(steps, list) or not 0 < len(steps) <= MAX_STEPS:
        raise RecorderError(f"A recording has 1 to {MAX_STEPS} steps.")
    words = phi.vocabulary(observation._extra_words(db, org))
    out = []
    for i, s in enumerate(steps):
        st, why = clean_step(s, words)
        if st is None:
            raise RecorderError(f"Step {i + 1} was refused ({why}); nothing was saved.")
        out.append(st)
    host = (urlsplit("https://" + str(host or "")).hostname or "")[:255]
    r = Recording(org_key=org, name=name, host=host, staff_ref=staff_ref[:24], steps=json.dumps(out))
    db.add(r)
    db.flush()
    al.audit(db, org, f"staff:{staff_ref[:8]}", "program_recording_saved", detail=f"recording {r.id}: {len(out)} steps on {host}")
    if request_id:
        q = db.scalar(select(RecordRequest).where(RecordRequest.org_key == org, RecordRequest.id == int(request_id)))
        if q is not None and q.status == "open":
            q.status, q.recording_id = "recorded", r.id
            al.audit(db, org, f"staff:{staff_ref[:8]}", "program_record_request_done", detail=f"request {q.id} -> recording {r.id}")
    db.commit()
    return r


# ── compiling ────────────────────────────────────────────────────────────────────────────────────────────────────

def compile_recording(db: Session, org: str, rid: int, who: str) -> Recording:
    r = get(db, org, rid)
    steps = json.loads(r.steps or "[]")
    params = sorted({s["variable"].strip("{}") for s in steps if s.get("variable")})
    plan = []
    for i, s in enumerate(steps, 1):
        if s["action"] == "navigate":
            plan.append({"n": i, "action": "expect_screen", "screen": s["screen"], "write": False})
            continue
        st = {"n": i, "action": s["action"], "screen": s["screen"], "write": s["action"] in WRITES,
              "precondition": {"screen": s["screen"], "control": s["control"], "unique": True, "no_dialog": True},
              "value_from": s["variable"].strip("{}") if s.get("variable") else None}
        if s["action"] in ("type", "select"):
            st["verify"] = {"readback": st["value_from"]}
        plan.append(st)
    r.definition = json.dumps({"version": 1, "name": r.name, "host": r.host, "params": params, "steps": plan,
                               "stop_on": ["unexpected_screen", "dialog", "control_missing", "control_ambiguous", "readback_mismatch",
                                           "missing_param", "vendor_blocked", "not_approved"]})
    r.status = "compiled"
    al.audit(db, org, who, "program_recording_compiled", detail=f"recording {r.id}: {len(plan)} steps, params {', '.join(params)}")
    db.commit()
    return r


def get(db: Session, org: str, rid: int) -> Recording:
    r = db.scalar(select(Recording).where(Recording.org_key == org, Recording.id == rid))
    if r is None:
        raise RecorderError("No such recording.")
    return r


# ── running ──────────────────────────────────────────────────────────────────────────────────────────────────────

class Driver(Protocol):
    """The browser the executor drives (recorder_driver.PlaywrightDriver for the mock EMR and the sandbox)."""
    def host(self) -> str: ...
    def screen(self) -> str: ...                   # the current page's path template ("/static/mock-emr/portal.html")
    def dialog_open(self) -> bool: ...
    def find(self, control: dict) -> int: ...       # how many controls match the identity
    def act(self, action: str, control: dict, value: Optional[str]) -> None: ...
    def read(self, control: dict) -> str: ...


def _screen_matches(expected: str, driver: Driver) -> bool:
    path = expected.split(":", 1)[1].split(" | ")[0] if ":" in expected else expected
    screens = driver.screens() if hasattr(driver, "screens") else [driver.screen()]     # the page and its frames
    words = phi.vocabulary()
    return any(phi.vocab_template("x:" + s, words).split(":", 1)[1].split(" | ")[0] == path for s in screens)


def is_test_host(host: str) -> bool:
    h = (host or "").lower()
    return h in SANDBOX_HOSTS or h.endswith(".localhost")


def execute(definition: dict, driver: Driver, params: Dict[str, str], mode: str = "dry_run", approved: bool = False) -> dict:
    """Run a compiled workflow. Returns {"status": done|stopped|refused, "log": [...], "escalation": str, "writes": n}.
    The log holds actions, control labels and variable NAMES only: never a value."""
    log: List[dict] = []

    def stop(n, why):
        log.append({"n": n, "outcome": "stopped", "why": why})
        return {"status": "stopped", "log": log, "escalation": f"Step {n}: {why}. A person needs to look.", "writes": writes}
    writes = 0
    if mode not in ("dry_run", "live"):
        return {"status": "refused", "log": log, "escalation": "Unknown mode.", "writes": 0}
    if mode == "live" and not approved:
        return {"status": "refused", "log": log, "escalation": "A live run needs a person's approval first.", "writes": 0}
    if mode == "live" and not is_test_host(driver.host()):
        return {"status": "refused", "log": log, "escalation": "Screen automation writes only to test systems while it is in development.", "writes": 0}
    missing = [p for p in definition.get("params", []) if not str(params.get(p) or "")]
    if missing:
        return {"status": "refused", "log": log, "escalation": f"Missing values for: {', '.join(missing)}.", "writes": 0}
    for st in definition["steps"]:
        n = st["n"]
        if driver.dialog_open():
            return stop(n, "a dialog or popup is open")
        if not _screen_matches(st["screen"], driver):
            return stop(n, "the screen isn't the one this step expects")
        if st["action"] == "expect_screen":
            log.append({"n": n, "action": "expect_screen", "outcome": "ok"})
            continue
        ctl = st["precondition"]["control"]
        k = driver.find(ctl)
        if k == 0:
            return stop(n, f"the control \"{ctl['label']}\" isn't on the screen")
        if k > 1:
            return stop(n, f"more than one control matches \"{ctl['label']}\"")
        value = params.get(st["value_from"]) if st.get("value_from") else None
        entry = {"n": n, "action": st["action"], "control": ctl["label"], "variable": st.get("value_from"), "path": "screen"}
        if st["write"] and mode == "dry_run":
            log.append(dict(entry, outcome="would_" + st["action"]))
            continue
        driver.act(st["action"], ctl, value)
        if st["write"]:
            writes += 1
        if st.get("verify"):
            if driver.read(ctl) != str(value):
                log.append(dict(entry, outcome="readback_mismatch"))
                return stop(n, f"\"{ctl['label']}\" doesn't show the value that was entered")
        if driver.dialog_open():
            log.append(dict(entry, outcome="done"))
            return stop(n, "a dialog or popup appeared after the step")
        log.append(dict(entry, outcome="done"))
    return {"status": "done", "log": log, "escalation": "", "writes": writes}


def run(db: Session, org: str, rid: int, driver: Driver, params: Dict[str, str], mode: str, who: str, approved_by: str = "") -> WorkflowRun:
    """Execute and record a run (status, the value-free log, any escalation). Live needs approved_by (a person) and a
    vendor that allows automation; every step's path ("screen") is in the log and the audit."""
    r = get(db, org, rid)
    if r.status not in ("compiled", "dry_run_ok"):
        raise RecorderError("Compile the recording first.")
    if mode == "live" and r.status != "dry_run_ok":
        raise RecorderError("Run it as a dry run first; a workflow goes live only after a clean dry run.")
    ok, why = vendor_allowed(db, org, driver.host())
    wr = WorkflowRun(org_key=org, recording_id=r.id, mode=mode, created_by=who[:255], approved_by=approved_by[:255])
    db.add(wr)
    db.flush()
    if not ok:
        wr.status, wr.escalation = "refused", why[:300]
    else:
        res = execute(json.loads(r.definition), driver, params, mode, approved=bool(approved_by))
        wr.status, wr.log, wr.escalation = res["status"], json.dumps(res["log"]), res["escalation"][:300]
        if mode == "dry_run" and res["status"] == "done":
            r.status = "dry_run_ok"
    al.audit(db, org, who, "program_workflow_run", detail=f"recording {r.id}, {mode}: {wr.status}, path: screen" + (f", approved by {approved_by}" if approved_by else ""))
    db.commit()
    return wr


def availability(db: Session, org: str) -> dict:
    """Whether screen automation can take a step for this clinic now (registry.py's third path)."""
    n = db.scalar(select(Recording.id).where(Recording.org_key == org, Recording.status == "dry_run_ok"))
    if not n:
        return {"available": False, "why": "No recorded workflow has passed a dry run for this clinic."}
    return {"available": True, "why": "A recorded workflow passed its dry run (live writes need a person's approval, test systems only)."}


def view(r: Recording) -> dict:
    d = json.loads(r.definition or "{}") if r.definition else {}
    return {"id": r.id, "name": r.name, "host": r.host, "status": r.status, "steps": json.loads(r.steps or "[]"),
            "params": d.get("params", []), "vendor": vendor_of(r.host), "vendor_note": RESTRICTED_NOTE.get(vendor_of(r.host) or "", ""),
            "created_at": r.created_at.isoformat() + "Z"}
