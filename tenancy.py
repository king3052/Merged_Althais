"""Keeping clinics apart. Four parts, each of which has to fail before one clinic could see another's records:

1. ONE KEY PER CLINIC. Rows are filed under a clinic's name ("Mesa Family Clinic") or its claim-store key made from the name
   ("org_mesa_family_clinic"). The second drops punctuation, so two names can give the same key. taken() refuses a new clinic
   whose name would share a key with one already here; collisions() finds any that got in before; a later one is locked.
   An account with no clinic, and a clinic whose name has no a-z or 0-9, get a key of their own instead of a shared one.
2. EVERY REQUEST IS PINNED. begin_request() (pure ASGI, outermost) opens a box; auth.current_user() puts the signed-in person's
   clinic in it. Every database session opened during that request is limited to that clinic, whatever the code forgot.
3. THE DATABASE REFUSES. enable() puts row-level security on every table that holds a clinic's rows. A session in a request with no
   clinic sees nothing. Only code that says so sees across clinics: as_system() (sign-in, a link's token), a verified Althais admin,
   and work outside a request (nightly jobs, startup).
4. IT FAILS CLOSED. check() proves on the running database that the rules hold. On a live server, until they do, scope() refuses
   every clinic except the made-up test ones.

The policy lets a connection through when `app.guard` isn't set. Every session this version opens sets it. That is for one
reason: during a deploy the previous version is still serving, and after a rollback it would serve again; it never sets app.guard, and
without this it would show every clinic an empty chart. Raw engine connections (schema changes at startup) don't set it either:
never read or write a clinic's rows with one."""
from __future__ import annotations

import contextvars
import hashlib
import os
import re
import threading
import time
from contextlib import contextmanager
from typing import Dict, List, Optional

from sqlalchemy import event, text
from sqlalchemy.orm import Session

# Tables with an org_key that can't have the rule, and why. A test fails if a new table is in neither list.
EXEMPT = {
    "admin_audit_log": "Althais's own log of admin actions; no clinic reads it",
    "org_memberships": "which clinics a login belongs to: read before a clinic is known. No patient data",
}
# A clinic's files whose own table has no org_key: reached only through the row that owns them
CHILDREN = {"staff_files": ("document_id", "staff_documents")}
STRICT = "current_setting('app.org_key', true)"           # the newer tables' own rule (agent_loop.enable_rls and friends) stays as it is


NOBODY = "(none)"        # the key of a request with no clinic: not "", because old rows with a blank clinic exist


class Locked(Exception):
    """This clinic can't be opened right now. The message is safe to show."""


# ── 1. one key per clinic ───────────────────────────────────────────────────────────────────────────────────────────

def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:24]


def namespace(organization: str, email: str = "") -> str:
    """The claim-store key. A clinic's is made from its name; anything that would be shared gets a hash of its own."""
    org = (organization or "").strip()
    if not org or org.lower().startswith("user:"):
        who = org[5:] if org else email
        return "org_solo_" + _hash((who or "").strip().lower())
    return "org_" + _slug(org) if _slug(org) else "org_x_" + _hash(org.lower())


def key_of(user) -> str:
    """The name most tables file a clinic under."""
    org = (getattr(user, "organization", "") or "").strip()
    return org or f"user:{user.email}"


def reserved(name: str) -> bool:
    n = (name or "").strip().lower()
    return n.startswith(("user:", "org_", "__", NOBODY)) or bool(re.fullmatch(r"(solo|x)_[0-9a-f]{24}", _slug(n))) or _slug(n) == "default"


def _clinics(db: Session) -> Dict[str, Optional[int]]:
    """Every clinic here -> its first account's id (None: added in the admin console, nobody has joined)."""
    from auth import ENTITLEMENTS_CATEGORY, OrgSettings, User
    out: Dict[str, Optional[int]] = {}
    with as_system(db):
        for uid, org in db.query(User.id, User.organization).order_by(User.id):
            if (org or "").strip():
                out.setdefault(org.strip(), uid)
        for (k,) in db.query(OrgSettings.org_key).filter(OrgSettings.category == ENTITLEMENTS_CATEGORY):
            if k and not k.startswith("user:"):
                out.setdefault(k.strip(), None)
    return out


def taken(db: Session, name: str, but: str = "") -> bool:
    """Whether a new clinic can't have this name: someone has it, or has one that would share its records."""
    if reserved(name):
        return True
    ns, low = namespace(name), name.strip().lower()
    return any(o != but and (o.lower() == low or namespace(o) == ns) for o in _clinics(db))


def collisions(db: Session) -> Dict[str, str]:
    """Clinics locked because an earlier clinic already owns their records key: {clinic: the earlier one}."""
    first: Dict[str, str] = {}
    out: Dict[str, str] = {}
    for org, uid in sorted(_clinics(db).items(), key=lambda kv: (kv[1] is None, kv[1] or 0, kv[0])):
        ns = namespace(org)
        if ns in first:
            out[org] = first[ns]
        first.setdefault(ns, org)
    return out


# ── 2. every request is pinned ──────────────────────────────────────────────────────────────────────────────────────

class _Box:
    __slots__ = ("org", "admin")

    def __init__(self):
        self.org, self.admin = "", False


_box: contextvars.ContextVar = contextvars.ContextVar("althais_tenant", default=None)


class RequestBox:
    """ASGI middleware, outermost: everything a request does, in any thread, shares one box."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        tok = _box.set(_Box())
        try:
            await self.app(scope, receive, send)
        finally:
            _box.reset(tok)


def signed_in(db: Session, user) -> None:
    """auth.current_user() found who this is: the whole request is theirs from here."""
    org = key_of(user)
    b = _box.get()
    if b is not None:
        b.org = org
    if db.info.get("system"):
        return
    pin(db, org)


def verified_admin() -> None:
    """auth.current_admin() checked an Althais admin's session: the admin console reads every clinic."""
    b = _box.get()
    if b is not None:
        b.admin = True


def _settings(db: Session) -> Dict[str, str]:
    org, b = db.info.get("agent_org"), _box.get()
    if db.info.get("system"):
        org, system = "", True
    elif org:
        system = False
    elif b is None:
        system = True                                     # not a request: a nightly job, startup, a script
    elif b.org and not b.admin:
        org, system = b.org, False
    else:
        system = b.admin
    if not org and not system:
        org = NOBODY
    ns = "" if not org else org if org.startswith("org_") or org == NOBODY else namespace(org)
    return {"o": org or "", "n": ns, "s": "on" if system else "off"}


_SET = text("SELECT set_config('app.org_key', :o, true), set_config('app.org_ns', :n, true), set_config('app.system', :s, true), set_config('app.guard', 'on', true)")


@event.listens_for(Session, "after_begin")
def _begin(session, transaction, connection):
    if connection.dialect.name == "postgresql":
        connection.execute(_SET, _settings(session))


def _apply(db: Session) -> None:
    if db.in_transaction() and db.bind.dialect.name == "postgresql":
        db.execute(_SET, _settings(db))


def pin(db: Session, org: str) -> Session:
    """Limit a session to one clinic, now and in every transaction it begins. Refuses a locked clinic."""
    refuse_if_locked(org)
    b = _box.get()
    if b is not None and not b.org:                       # a link or a device token, not a sign-in: helpers that open their own session
        b.org = org                                       # in this request get the same clinic
    was = db.info.get("agent_org")
    if was and was != org and (db.new or db.dirty or db.deleted):
        db.flush()                                        # what's queued belongs to the clinic pinned until now
    db.info["agent_org"] = org
    _apply(db)
    return db


@contextmanager
def as_system(db: Session):
    """See across clinics on this session, for one lookup: whose link is this, which clinic is this login's. Say why where you use it,
    and keep it to the lookup."""
    if db.info.get("system"):
        yield db
        return
    if db.new or db.dirty or db.deleted:
        db.flush()
    db.info["system"] = True
    _apply(db)
    try:
        yield db
        if db.new or db.dirty or db.deleted:
            db.flush()
    finally:
        db.info.pop("system", None)
        try:
            _apply(db)
        except Exception:                                 # noqa: BLE001  a failed transaction: the next one sets it again
            pass


def owned(db: Session, query):
    """The row a link, a device token or an invitation names, whoever's it is. From here the session is limited to that row's clinic."""
    with as_system(db):
        row = db.scalar(query)
    if row is not None:
        pin(db, row.org_key)
    return row


def system_session():
    """A session of its own that sees across clinics (the access log's writer, a token's owner)."""
    from auth import SessionLocal
    db = SessionLocal()
    db.info["system"] = True
    return db


# ── 3. the database refuses ─────────────────────────────────────────────────────────────────────────────────────────

_OPEN = "coalesce(current_setting('app.guard', true), '') <> 'on' OR current_setting('app.system', true) = 'on'"
_MINE = ("org_key IN (current_setting('app.org_key', true), current_setting('app.org_ns', true)) "
         "OR left(org_key, 2) = '__'")                    # Althais's own shared rows (code tables, payer rules, settings): no clinic can be named "__..."
VERSION = "1"                                             # change it when the rule's text changes: startup then rewrites the policies


def rule(table: str) -> str:
    if table in CHILDREN:
        col, parent = CHILDREN[table]
        return f"({_OPEN}) OR EXISTS (SELECT 1 FROM {parent} p WHERE p.id = {table}.{col})"      # the parent's own rule decides
    return f"({_OPEN}) OR {_MINE}"


def tables(conn) -> List[str]:
    """Every table that holds a clinic's rows, but the exempt ones."""
    rows = conn.execute(text("SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'org_key' AND NOT a.attisdropped "
                             "WHERE c.relkind IN ('r','p') AND c.relnamespace = current_schema()::regnamespace")).scalars().all()
    kids = [k for k, (_, parent) in CHILDREN.items() if parent in rows]
    return sorted(t for t in list(rows) + kids if t not in EXEMPT)


def enable(engine) -> List[str]:
    """Give every clinic table the rule (Postgres; safe to repeat). A table that already has another module's strict rule keeps it.
    Each table is its own short transaction, so a busy one can't hold up the rest. Returns what couldn't be done."""
    if engine.dialect.name != "postgresql":
        return []
    failed = []
    with engine.connect() as c:
        names = tables(c)
        have = {}
        for t, on, forced, pol, note in c.execute(text(
                "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, p.polname, obj_description(p.oid, 'pg_policy') FROM pg_class c "
                "LEFT JOIN pg_policy p ON p.polrelid = c.oid WHERE c.relname = ANY(:t)"), {"t": names}):
            have.setdefault(t, [on and forced, {}])[1][pol] = note
        c.rollback()
    for t in names:
        ok, pols = have.get(t, [False, {}])
        ours = f"{t}_clinic"
        others = [p for p in pols if p and p != ours]
        if ok and (others or pols.get(ours) == VERSION):
            continue
        for attempt in range(3):
            try:
                with engine.begin() as c:
                    c.execute(text("SET LOCAL lock_timeout = '4s'"))
                    if not others:
                        c.execute(text(f'DROP POLICY IF EXISTS "{ours}" ON "{t}"'))
                        c.execute(text(f'CREATE POLICY "{ours}" ON "{t}" USING ({rule(t)}) WITH CHECK ({rule(t)})'))
                        c.execute(text(f"COMMENT ON POLICY \"{ours}\" ON \"{t}\" IS '{VERSION}'"))
                    c.execute(text(f'ALTER TABLE "{t}" ENABLE ROW LEVEL SECURITY'))
                    c.execute(text(f'ALTER TABLE "{t}" FORCE ROW LEVEL SECURITY'))
                break
            except Exception as e:                        # noqa: BLE001
                if attempt == 2:
                    failed.append(f"{t}: {type(e).__name__}")
                time.sleep(0.5)
    return failed


# ── 4. it fails closed ──────────────────────────────────────────────────────────────────────────────────────────────

_state = {"ok": None, "why": "not checked yet", "at": 0.0, "tables": 0, "locked": {}}
_lock = threading.Lock()


def check(engine) -> dict:
    """Prove the separation on this database, and look for clinics that share a key. Reads only; the probe is a made-up clinic."""
    why, n = "", 0
    if engine.dialect.name == "postgresql":
        try:
            with engine.connect() as c:
                r = c.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).first()
                names = tables(c)
                n = len(names)
                bare = c.execute(text("SELECT relname FROM pg_class c WHERE relname = ANY(:t) AND NOT (relrowsecurity AND relforcerowsecurity AND EXISTS "
                                      "(SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid))"), {"t": names}).scalars().all()
                if r is None or r[0] or r[1]:
                    why = "The app's database user is a superuser or can bypass row-level security, so the rules don't bind it. Use an ordinary user."
                elif bare:
                    why = "No rule on: " + ", ".join(sorted(bare)[:8]) + (f" and {len(bare) - 8} more" if len(bare) > 8 else "")
                else:
                    for who in (NOBODY, "org_probe_nobody"):   # no clinic, then a clinic that doesn't exist: both must see nothing at all
                        c.execute(_SET, {"o": who, "n": who, "s": "off"})
                        for t in names:
                            shared = "" if t in CHILDREN else " WHERE left(org_key, 2) <> '__'"       # Althais's own rows are for everyone
                            if c.execute(text(f'SELECT EXISTS (SELECT 1 FROM "{t}"{shared})')).scalar():
                                why = f"{t} shows rows to a session with no clinic."
                                break
                        if why:
                            break
                c.rollback()
        except Exception as e:                            # noqa: BLE001
            why = f"Couldn't check: {type(e).__name__}"
    elif live():
        why = f"The database is {engine.dialect.name}: only Postgres can keep clinics apart."
    try:
        db = system_session()
        try:
            shared = collisions(db)
        finally:
            db.close()
    except Exception as e:                                # noqa: BLE001
        shared, why = _state["locked"], why or f"Couldn't check clinic names: {type(e).__name__}"
    with _lock:
        was = _state["ok"]
        _state.update(ok=not why, why=why, at=time.time(), tables=n, locked=shared)
    if live() and (why or shared) and was is not False:
        import ops_alerts
        ops_alerts.notify("Clinic separation isn't holding: real clinics are locked" if why else "Two clinics share a records key: the newer one is locked",
                          detail=why or f"{len(shared)} clinic(s); see /admin")
    return status()


def status() -> dict:
    return {"ok": _state["ok"], "why": _state["why"], "tables": _state["tables"], "locked": dict(_state["locked"]), "checked_at": _state["at"]}


def live() -> bool:
    return bool(os.environ.get("K_SERVICE"))              # set by Cloud Run


def refresh_locked(db: Session) -> None:
    """After a clinic is renamed or removed: the clash may be gone. (Other running copies of the app find out at their next check.)"""
    _state["locked"] = collisions(db)


def refuse_if_locked(org: str) -> None:
    """For people's requests. Althais's admins still get in, to put it right; nightly jobs work one clinic at a time by its own name."""
    b = _box.get()
    if b is None or b.admin:
        return
    if org in _state["locked"]:
        raise Locked("This clinic's name is too close to another clinic's, so it's locked to keep their records apart. Contact Althais and we'll fix it.")
    if live() and _state["ok"] is not True:
        import clearinghouse as chx
        test = chx.sandbox_orgs()
        if not (chx.environment_for(org) == "sandbox" or org in {namespace(o) for o in test}):
            raise Locked("Althais is locked while we check that every clinic's records are separate. Nothing is lost. Please try again soon.")


def move_clinic(db: Session, old: str, new: str) -> None:
    """Move every row a clinic has, under both its keys, to its new name. (Moving only the first is what used to lose a renamed clinic its
    charts, and leave them for the next clinic to take the old name.) Doesn't commit: the caller does, or rolls all of it back."""
    from auth import _org_key_tables
    import agent_loop
    import audit
    ns = namespace(old)
    shared = any(o != old and namespace(o) == ns for o in _clinics(db))      # a clash from before names were checked: those rows are the earlier clinic's
    moves = [(a, b) for a, b in ((old, new), ("" if shared else ns, namespace(new))) if a and a != b]
    names = _org_key_tables(db)
    pg = db.bind.dialect.name == "postgresql"
    with as_system(db):
        lifted = []
        if pg:
            db.execute(text("SET LOCAL lock_timeout = '8s'"))
            strict = db.execute(text("SELECT c.relname FROM pg_class c WHERE c.relforcerowsecurity AND c.relname = ANY(:t) AND NOT EXISTS (SELECT 1 FROM pg_policy p "
                                     "WHERE p.polrelid = c.oid AND p.polname = c.relname || '_clinic')"), {"t": names}).scalars().all()
            for a, _ in moves:                            # the newer tables' rule lets no session move a row between clinics: lifted for
                db.execute(text("SELECT set_config('app.org_key', :o, true)"), {"o": a})            # this transaction, only where there are rows
                lifted += [t for t in strict if t not in lifted and db.execute(text(f'SELECT EXISTS (SELECT 1 FROM "{t}" WHERE org_key = :o)'), {"o": a}).scalar()]
            for t in lifted:
                db.execute(text(f'ALTER TABLE "{t}" NO FORCE ROW LEVEL SECURITY'))
        for a, b in moves:
            for t in names:
                if t != "access_log":
                    db.execute(text(f'UPDATE "{t}" SET org_key = :b WHERE org_key = :a'), {"a": a, "b": b})
            audit.move_log(db, a, b)
        for t in lifted:
            db.execute(text(f'ALTER TABLE "{t}" FORCE ROW LEVEL SECURITY'))
    pin(db, new)
    agent_loop.resign_after_rename(db, new, old)


def _legacy(org: str, email: str) -> set:
    """The keys earlier versions used: a shared "org_default", and an email turned into a key."""
    return {"org_" + (_slug(org) or "default")} if org else {"org_default", "org_" + _slug(email)}


def adopt_legacy(db: Session) -> dict:
    """Once, after the upgrade: rows filed under a key that could be shared move to their owner's own key, when exactly one account or clinic
    could have made them. Rows several could claim stay where nobody sees them, and are counted for /admin."""
    from auth import User, _org_key_tables
    owners: Dict[str, set] = {}
    with as_system(db):
        for org in _clinics(db):
            owners.setdefault(namespace(org), set()).add(namespace(org))
            for k in _legacy(org, ""):
                owners.setdefault(k, set()).add(namespace(org))
        for org, email in db.query(User.organization, User.email):
            if not (org or "").strip():
                for k in _legacy("", email):
                    owners.setdefault(k, set()).add(namespace("", email))
        moved, stuck = 0, 0
        for t in _org_key_tables(db):
            if t == "access_log" or t in EXEMPT:
                continue
            for (k,) in db.execute(text(f"SELECT DISTINCT org_key FROM \"{t}\" WHERE org_key LIKE 'org!_%' ESCAPE '!'")).all():
                who = owners.get(k, set())
                if len(who) == 1 and k not in who:
                    moved += db.execute(text(f'UPDATE "{t}" SET org_key = :b WHERE org_key = :a'), {"a": k, "b": next(iter(who))}).rowcount or 0
                elif len(who) > 1:
                    stuck += 1
        db.commit()
    return {"moved": moved, "unclaimed": stuck}


def start(engine) -> None:
    """At startup, after every table exists."""
    failed = enable(engine)
    if failed:
        print("[separation] rules not applied: " + "; ".join(failed), flush=True)
    try:
        db = system_session()
        try:
            r = adopt_legacy(db)
        finally:
            db.close()
        if r["moved"] or r["unclaimed"]:
            print(f"[separation] old keys: {r['moved']} rows moved to their owner, {r['unclaimed']} groups nobody can claim", flush=True)
    except Exception as e:                                # noqa: BLE001
        print(f"[separation] old keys not moved: {type(e).__name__}", flush=True)
    s = check(engine)
    print(f"[separation] {'holding on ' + str(s['tables']) + ' tables' if s['ok'] else 'NOT HOLDING: ' + s['why']}", flush=True)
