"""
auth.py: Self-hosted authentication for Althais.

Provides:
  • A User model (SQLAlchemy) with email + hashed password + organization.
  • Password hashing (bcrypt), raw passwords are never stored.
  • Session handling via a signed JWT kept in an HttpOnly cookie.
  • Two dependencies for protecting routes:
        current_user  -> returns the User or None   (use for HTML pages)
        require_user  -> returns the User or 401     (use for /api routes)
  • An APIRouter with /register, /login, and /logout endpoints.

Wire it into main.py with:
    from auth import router as auth_router, current_user, require_user
    app.include_router(auth_router)
"""

import os
import html
import re
import datetime as dt
from datetime import timezone, timedelta

from fastapi import APIRouter, Depends, Request, Form, status
from fastapi.responses import JSONResponse
from sqlalchemy import update as sa_update, create_engine, String, Integer, DateTime, Text, UniqueConstraint, select, text, func
from sqlalchemy.orm import declarative_base, sessionmaker, Mapped, mapped_column, Session
import bcrypt
import jwt  # PyJWT

# ──────────────────────────────────────────────────────────────────────────
#  Configuration (all overridable via environment variables)
# ──────────────────────────────────────────────────────────────────────────
# Local dev defaults to a SQLite file. In production set DATABASE_URL to your
# Railway Postgres connection string so accounts survive redeploys.
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./althais.db")

# Some hosts (Railway among them) hand out a Postgres URL using the bare
# "postgres://" scheme, or explicitly "postgresql+psycopg://" (the newer
# psycopg v3 driver). requirements.txt only installs psycopg2-binary, so a
# URL in either of those forms makes SQLAlchemy try to import a driver
# that was never installed and the app fails at startup before it can even
# serve an error page. Normalize to the psycopg2 driver we actually have,
# no matter which form the URL arrives in - this is a no-op for SQLite.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql+psycopg2://" + DATABASE_URL[len("postgres://"):]
elif DATABASE_URL.startswith("postgresql+psycopg://"):
    DATABASE_URL = "postgresql+psycopg2://" + DATABASE_URL[len("postgresql+psycopg://"):]
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = "postgresql+psycopg2://" + DATABASE_URL[len("postgresql://"):]

# Secret used to sign session tokens. MUST be set to a long random value in
# production - if it leaks or changes, all sessions are invalidated.
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-insecure-change-me")

COOKIE_NAME = "althais_session"
TOKEN_TTL_HOURS = 12
# Set COOKIE_SECURE=1 in production so the cookie is only sent over HTTPS.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"

# ──────────────────────────────────────────────────────────────────────────
#  Database setup
# ──────────────────────────────────────────────────────────────────────────
_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
# Postgres: keep enough connections open for a page's parallel API calls (each route runs in a worker thread and takes
# one), and replace connections before the host's pooler drops idle ones, so no request pays for a fresh TLS connection.
_pool_args = {} if DATABASE_URL.startswith("sqlite") else {
    "pool_size": int(os.environ.get("DB_POOL_SIZE", "10")),
    "max_overflow": int(os.environ.get("DB_MAX_OVERFLOW", "20")),
    "pool_recycle": int(os.environ.get("DB_POOL_RECYCLE", "300")),
    "pool_pre_ping": os.environ.get("DB_PRE_PING", "0") == "1",
}
engine = create_engine(DATABASE_URL, connect_args=_connect_args, **_pool_args)
import perf as _perf   # query time per request, for the Server-Timing header (perf.py)
_perf.watch(engine)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


import secrets

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(255), default="")
    organization: Mapped[str] = mapped_column(String(255), default="")
    # Role controls what actions a user can perform within their organization.
    # admin   = full access, manage users, billing, settings
    # biller  = create/edit/submit claims, edit patient billing info
    # provider = view patients + claims, limited editing
    # viewer  = read-only access to patients and claim status
    role: Mapped[str] = mapped_column(String(32), default="admin")
    # Links this login to the provider identity used throughout appointments/
    # claims data (e.g. "Dr. R. Patel") - without this, "what's my schedule"
    # has no way to mean anything more specific than "everyone's schedule".
    # Blank for accounts that aren't a specific provider (admins, office
    # managers) - Althea falls back to unfiltered results when this is empty.
    provider_name: Mapped[str] = mapped_column(String(255), default="")
    # Set to 1 after the user completes the first-login onboarding screen
    # (sets their display name and provider identity). Used to redirect
    # invited users through setup before they land in the main app.
    onboarding_complete: Mapped[int] = mapped_column(Integer, default=0)
    login_count: Mapped[int] = mapped_column(Integer, default=0)
    claims_submitted: Mapped[int] = mapped_column(Integer, default=0)
    last_login: Mapped[dt.datetime] = mapped_column(DateTime, nullable=True, default=None)
    email_verified: Mapped[bool] = mapped_column(Integer, default=0)
    # Managed by the clinic's admin on /manager: 0 = paused (can't sign in); tools = which of the clinic's
    # Althais tools this person may use, comma-separated ("" = all of them).
    active: Mapped[int] = mapped_column(Integer, default=1)
    tools: Mapped[str] = mapped_column(String(255), default="")
    # Pages and features (AREAS keys, comma-separated) the clinic's manager switched off for this person.
    blocked: Mapped[str] = mapped_column(String(1024), default="")
    # 1 = the clinic this person is signed in to only gives them the Staff Portal (/portal): invited staff who
    # are still onboarding, or whose role grants no app access. A cache of their active OrgMembership
    # (staff_onboarding.py); main.py's middleware keeps them out of every other page and API.
    portal_only: Mapped[int] = mapped_column(Integer, default=0)
    # 1 = signed in with the temporary password from a staff invitation email: they must choose their own
    # password (/set-password) before anything else (main.py's middleware holds them there).
    must_change_password: Mapped[int] = mapped_column(Integer, default=0)
    # Sign-in security (security.py): two-step login with an authenticator app, and the account lock after
    # repeated wrong passwords. mfa_secret is encrypted; mfa_recovery holds hashes of the unused recovery codes.
    mfa_enabled: Mapped[int] = mapped_column(Integer, default=0)
    mfa_secret: Mapped[str] = mapped_column(Text, nullable=True, default=None)
    mfa_recovery: Mapped[str] = mapped_column(Text, nullable=True, default=None)
    mfa_last_step: Mapped[int] = mapped_column(Integer, default=0)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[dt.datetime] = mapped_column(DateTime, nullable=True, default=None)
    password_changed_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    token: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    used: Mapped[bool] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    token: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    used: Mapped[bool] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )


def _org_namespace(user) -> str:
    """Return a stable, filesystem-safe org key for scoping DB rows to an org."""
    safe = re.sub(r'[^a-z0-9]+', '_', (user.organization or 'default').lower()).strip('_')
    return f"org_{safe or 'default'}"


from sqlalchemy.types import TypeDecorator as _TypeDecorator


class SealedPHI(_TypeDecorator):
    """Patient identity and clinical text, encrypted (AES-256-GCM, envelope keys under Cloud KMS when KMS_KEY is set)
    before it reaches the database and decrypted on read. Values stored before this was added are plain text: they read
    as they are and get sealed the next time the row is saved (or all at once by crypto_box.reencrypt).
    Encrypted columns can't be searched or sorted in SQL: filter and sort them in Python."""
    impl = Text
    cache_ok = True
    PURPOSE, ENV = "patient", "PHI_ENC_KEY"

    @staticmethod
    def sealed(value) -> bool:
        return isinstance(value, str) and value.startswith(("A2:", "A3:", "gAAAA"))

    def process_bind_param(self, value, dialect):
        if value is None or value == "" or self.sealed(value):
            return value
        import crypto_box
        return crypto_box.seal_text(str(value), self.PURPOSE, self.ENV)

    def process_result_value(self, value, dialect):
        if not value or not self.sealed(value):
            return value if value is not None else ""
        import crypto_box
        return crypto_box.open_text(value, self.PURPOSE, self.ENV)     # fails loudly: never show or re-save a blank


class OrgPatient(Base):
    """Server-side patient records scoped to an org, shared by web + desktop clients.
    Core columns (mrn/name/dob/sex/payer/provider) support simple lookups and
    the plain-CSV import path; `data` stores the full rich patient object the
    dashboard actually works with (insurance meta, allergies, problems, balance,
    etc.) as JSON, so nothing the UI tracks is lost on a round trip."""
    __tablename__ = "org_patients"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    mrn: Mapped[str] = mapped_column(String(64), default="")
    name: Mapped[str] = mapped_column(SealedPHI, default="")        # encrypted: sort and match in Python
    dob: Mapped[str] = mapped_column(SealedPHI, default="")         # encrypted
    sex: Mapped[str] = mapped_column(String(4), default="")
    payer: Mapped[str] = mapped_column(String(128), default="")
    provider: Mapped[str] = mapped_column(String(255), default="")
    data: Mapped[str] = mapped_column(SealedPHI, default="{}")      # encrypted: allergies, problems, insurance, contact
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc),
        onupdate=lambda: dt.datetime.now(timezone.utc),
    )
    __table_args__ = (UniqueConstraint("org_key", "mrn", name="uq_org_patient_mrn"),)


class OrgClaim(Base):
    """Server-side claims scoped to an org, shared by web + desktop clients."""
    __tablename__ = "org_claims"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    claim_id: Mapped[str] = mapped_column(String(64), default="")
    patient_name: Mapped[str] = mapped_column(SealedPHI, default="")   # encrypted
    mrn: Mapped[str] = mapped_column(String(64), default="")
    payer: Mapped[str] = mapped_column(String(128), default="")
    codes: Mapped[str] = mapped_column(String(8192), default="[]")
    note: Mapped[str] = mapped_column(SealedPHI, default="")           # encrypted: the visit note
    amount: Mapped[float] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="Draft")
    score: Mapped[int] = mapped_column(Integer, nullable=True)
    flags: Mapped[str] = mapped_column(String(4096), default="[]")
    appeal_letter: Mapped[str] = mapped_column(SealedPHI, default="")  # encrypted
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )
    # added for claims that arrive from an EMR export, a live EMR connection or the browser extension (emr_connect.py, extension_api.py)
    dos: Mapped[str] = mapped_column(String(20), default="", nullable=True)          # date of service, YYYY-MM-DD
    provider: Mapped[str] = mapped_column(String(255), default="", nullable=True)    # rendering provider name
    source: Mapped[str] = mapped_column(String(32), default="", nullable=True)       # "" (typed in Althais) | "import" | "drchrono" | "athenahealth" | "tebra" | "extension"
    pos: Mapped[str] = mapped_column(String(4), default="", nullable=True)           # place of service from the EMR (23 ER, 20 urgent care, 11 office); "" = the clinic's default


class UserActivity(Base):
    """What each login actually did, with a time: sign-ins, codes generated, claims sent or held.
    Powers the per-person charts in the admin console. Counts only, never patient or claim details."""
    __tablename__ = "user_activity"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    org_key: Mapped[str] = mapped_column(String(255), default="", index=True)
    kind: Mapped[str] = mapped_column(String(24))            # login | codes | claim_sent | claim_held
    count: Mapped[int] = mapped_column(Integer, default=1)    # e.g. how many codes were generated
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.now(timezone.utc), index=True)
    seeded: Mapped[int] = mapped_column(Integer, default=0)   # 1 = demo history added by hand, not real use


def record_activity(db, user, kind: str, count: int = 1) -> None:
    """Never lets a logging problem break the action being logged."""
    try:
        db.add(UserActivity(user_id=user.id, org_key=(user.organization or "").strip(), kind=kind, count=max(1, int(count or 1))))
    except Exception:
        pass


class OrgSettings(Base):
    """
    Generic per-organization settings storage, one row per (org, category).
    Each category (e.g. 'ai', 'billing', 'notifications', 'practice',
    'security', 'appearance') stores its whole settings object as a JSON
    blob in `data`. This keeps every settings tab on one flexible schema
    instead of needing a new table per tab, new toggles/fields just add
    new keys to the JSON, no migration needed.
    """
    __tablename__ = "org_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    category: Mapped[str] = mapped_column(String(64), index=True)
    data: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc),
        onupdate=lambda: dt.datetime.now(timezone.utc),
    )
    __table_args__ = (UniqueConstraint("org_key", "category", name="uq_org_settings_org_category"),)


class AdminAuditLog(Base):
    """
    A record of consequential actions taken from the Althais admin console:
    changing a clinic's plan, toggling Althea/Manager, deleting an account,
    changing admin console settings. Nothing here governs behavior; it's
    purely a record so "who changed X and when" has an answer, since this
    console can delete accounts and cut off a clinic's product access.
    """
    __tablename__ = "admin_audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_email: Mapped[str] = mapped_column(String(255), default="")
    action: Mapped[str] = mapped_column(String(64), index=True)   # e.g. "org_products_changed", "account_deleted"
    target: Mapped[str] = mapped_column(String(255), default="")  # org_key, user email, or setting name
    detail: Mapped[str] = mapped_column(Text, default="")         # short human-readable description
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc), index=True
    )


Base.metadata.create_all(engine)

# create_all() only creates tables that don't exist yet - it does NOT add
# new columns to a table that's already there. Since `users` already exists
# on any already-deployed database, provider_name needs an explicit ALTER
# TABLE to actually show up. Wrapped in try/except and safe to run every
# startup: it fails harmlessly (duplicate column) once already applied.
try:
    with engine.connect() as _conn:
        _conn.execute(text("ALTER TABLE users ADD COLUMN provider_name VARCHAR(255) DEFAULT ''"))
        _conn.commit()
except Exception:
    pass  # column already exists, this is expected on every run after the first

try:
    with engine.connect() as _conn:
        _conn.execute(text("ALTER TABLE users ADD COLUMN onboarding_complete INTEGER DEFAULT 0"))
        # Existing users who already have a session are considered complete:
        # only newly invited users (created after this migration) should see
        # the onboarding screen. Mark everyone currently in the DB as done.
        _conn.execute(text("UPDATE users SET onboarding_complete = 1"))
        _conn.commit()
except Exception:
    pass  # column already exists

for _ddl in ("ALTER TABLE users ADD COLUMN active INTEGER DEFAULT 1", "ALTER TABLE users ADD COLUMN tools VARCHAR(255) DEFAULT ''",
             "ALTER TABLE users ADD COLUMN blocked VARCHAR(1024) DEFAULT ''", "ALTER TABLE users ADD COLUMN portal_only INTEGER DEFAULT 0",
             "ALTER TABLE users ADD COLUMN must_change_password INTEGER DEFAULT 0",
             # sign-in security (security.py)
             "ALTER TABLE users ADD COLUMN mfa_enabled INTEGER DEFAULT 0", "ALTER TABLE users ADD COLUMN mfa_secret TEXT",
             "ALTER TABLE users ADD COLUMN mfa_recovery TEXT", "ALTER TABLE users ADD COLUMN mfa_last_step INTEGER DEFAULT 0",
             "ALTER TABLE users ADD COLUMN failed_logins INTEGER DEFAULT 0", "ALTER TABLE users ADD COLUMN locked_until TIMESTAMP",
             "ALTER TABLE users ADD COLUMN password_changed_at TIMESTAMP"):
    try:
        with engine.connect() as _conn:
            _conn.execute(text(_ddl))
            _conn.commit()
    except Exception:
        pass  # column already exists

# org_patients existed before the `data`/`updated_at` columns were added for
# full-object sync (allergies, insurance meta, problems, etc.) - same
# safe-ALTER pattern as above, harmless once already applied.
try:
    with engine.connect() as _conn:
        _conn.execute(text("ALTER TABLE org_patients ADD COLUMN data TEXT DEFAULT '{}'"))
        _conn.commit()
except Exception:
    pass  # column already exists

try:
    with engine.connect() as _conn:
        _conn.execute(text("ALTER TABLE org_patients ADD COLUMN updated_at TIMESTAMP"))
        _conn.commit()
except Exception:
    pass  # column already exists

# patient identity and notes became encrypted (SealedPHI): ciphertext is longer than the old VARCHAR limits, so widen
# those columns to TEXT on Postgres (SQLite doesn't enforce VARCHAR lengths). Harmless once applied.
if engine.dialect.name == "postgresql":
    for _tbl, _col in (("org_patients", "name"), ("org_patients", "dob"), ("org_claims", "patient_name"),
                       ("org_claims", "note"), ("org_claims", "appeal_letter")):
        try:
            with engine.connect() as _conn:
                _conn.execute(text(f"ALTER TABLE {_tbl} ALTER COLUMN {_col} TYPE TEXT"))
                _conn.commit()
        except Exception as _e:
            print(f"[schema] widening {_tbl}.{_col} skipped: {type(_e).__name__}", flush=True)

# org_claims gained date of service, provider and source (same safe-ALTER pattern)
for _ddl in ("ALTER TABLE org_claims ADD COLUMN dos VARCHAR(20) DEFAULT ''", "ALTER TABLE org_claims ADD COLUMN provider VARCHAR(255) DEFAULT ''",
             "ALTER TABLE org_claims ADD COLUMN source VARCHAR(32) DEFAULT ''", "ALTER TABLE org_claims ADD COLUMN pos VARCHAR(4) DEFAULT ''"):
    try:
        with engine.connect() as _conn:
            _conn.execute(text(_ddl))
            _conn.commit()
    except Exception:
        pass  # column already exists



def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────────────────
#  Password hashing
# ──────────────────────────────────────────────────────────────────────────
pwd_context = None  # using the bcrypt library directly (see below)

# bcrypt has a hard 72-byte limit on the input; we truncate to stay within it.
def hash_password(raw: str) -> str:
    pw = (raw or "").encode("utf-8")[:72]
    return bcrypt.hashpw(pw, bcrypt.gensalt()).decode("utf-8")


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw((raw or "").encode("utf-8")[:72], hashed.encode("utf-8"))
    except Exception:
        return False


# ──────────────────────────────────────────────────────────────────────────
#  Session tokens (signed JWT in an HttpOnly cookie)
# ──────────────────────────────────────────────────────────────────────────
def create_token(user_id: int, sid: str = "") -> str:
    """A signed session token. `sid` names its row in user_sessions (security.py), which is what makes idle sign-out,
    sign-out and "sign out everywhere" work on the server: a token whose session is gone is refused."""
    now = dt.datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "iat": now, "exp": now + timedelta(hours=TOKEN_TTL_HOURS), "sid": sid}
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def decode_token(token: str):
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def _set_session_cookie(resp: JSONResponse, user_id: int, request: Request = None, mfa_setup: bool = None) -> None:
    """Start a session for this person: a row in user_sessions with the clinic's idle limit, and its cookie."""
    import security
    sid = security.start_session(user_id, request, mfa_setup=mfa_setup)
    resp.set_cookie(
        key=COOKIE_NAME,
        value=create_token(user_id, sid),
        httponly=True,          # JavaScript can't read it -> protects against XSS theft
        samesite="lax",         # sent on top-level navigations, blocks most CSRF
        secure=COOKIE_SECURE,   # HTTPS-only in production
        max_age=TOKEN_TTL_HOURS * 3600,
        path="/",
    )


# ──────────────────────────────────────────────────────────────────────────
#  Admin "View As" impersonation
#
#  Design goal: reuse the exact same session cookie and decode path every
#  normal login already uses (COOKIE_NAME, decode_token, current_user,
#  require_user, require_biller, ...) so impersonation needs ZERO changes
#  to any of the many routes and dependencies that already check who's
#  logged in - an impersonation session just *is* a normal, valid session
#  for the target user, with two differences: it expires in minutes
#  instead of hours (enforced by the JWT's own `exp` claim, not just the
#  cookie's max_age, so it can't accidentally outlive its window), and it
#  carries an extra `imp`/`by` claim that normal token consumers ignore
#  but the banner helper below reads to show who's impersonating and when
#  it ends.
# ──────────────────────────────────────────────────────────────────────────
IMPERSONATION_MINUTES = 30

def create_impersonation_token(user_id: int, admin_username: str, minutes: int = IMPERSONATION_MINUTES) -> str:
    import security
    now = dt.datetime.now(timezone.utc)
    sid = security.start_session(user_id, None, kind="view_as", idle_minutes=minutes, ttl_minutes=minutes, mfa_setup=False)
    payload = {
        "sub": str(user_id), "iat": now, "exp": now + timedelta(minutes=minutes),
        "imp": True, "by": admin_username, "sid": sid,
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def _set_impersonation_cookie(resp, user_id: int, admin_username: str, minutes: int = IMPERSONATION_MINUTES) -> None:
    resp.set_cookie(
        key=COOKIE_NAME,   # same cookie the app already reads, see design note above
        value=create_impersonation_token(user_id, admin_username, minutes),
        httponly=True, samesite="lax", secure=COOKIE_SECURE,
        max_age=minutes * 60,
        path="/",
    )


def impersonation_info(request: Request):
    """
    Jinja global (registered on the template environment in main.py):
    returns {"by": admin_username, "expires_at": iso string} if the
    current session cookie is an impersonation session, else None. Used
    to show a persistent, unmissable banner on every page while active;
    the banner is the only place this matters, so failing safe (treating
    a bad/expired token as "not impersonating") is the right default.
    """
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    data = decode_token(token)
    if not data or not data.get("imp"):
        return None
    exp = data.get("exp")
    expires_at = dt.datetime.fromtimestamp(exp, tz=timezone.utc).isoformat() if exp else None
    return {"by": data.get("by", "an admin"), "expires_at": expires_at}


#  Dependencies
# ──────────────────────────────────────────────────────────────────────────
def current_user(request: Request, db: Session = Depends(get_db)):
    """Return the logged-in User, or None. Use for HTML page routes so you can
    redirect to /login yourself."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    data = decode_token(token)
    if not data:
        return None
    import security
    _perf.adopt(db, request, token)   # the session and user rows the middleware already read: no second query
    if not security.session_ok(db, data, request):   # signed out, timed out after inactivity, or replaced
        return None
    try:
        u = db.get(User, int(data["sub"]))
    except (KeyError, ValueError, TypeError):
        return None
    if u is not None and getattr(u, "active", 1) == 0:
        return None   # paused by the clinic's admin
    return u


def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Return the logged-in User, or raise 401. Use for /api/* routes."""
    user = current_user(request, db)
    if not user:
        from fastapi import HTTPException
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return user


# ── Role-based access control ──────────────────────────────────────────────
ROLE_LEVELS = {"viewer": 0, "front_desk": 0, "provider": 1, "biller": 2, "admin": 3}   # front desk: viewer level, plus patient intake and registration (require_any_role)


def app_home(user) -> str:
    """Where a signed-in person lands. Billers and admins in an organization open the Command Center (/ops); the EMR is
    reached only by going to /emr. Everyone else (who can't open /ops) keeps the EMR overview."""
    if ROLE_LEVELS.get(getattr(user, "role", None) or "viewer", 0) >= ROLE_LEVELS["biller"] and (getattr(user, "organization", "") or "").strip():
        return "/ops"
    return "/overview"


def _role_level(user: User) -> int:
    return ROLE_LEVELS.get(user.role or "viewer", 0)


def require_role(min_role: str):
    """Factory: returns a dependency that requires at least `min_role`."""
    def _check(user: User = Depends(require_user)):
        if _role_level(user) < ROLE_LEVELS.get(min_role, 0):
            from fastapi import HTTPException
            raise HTTPException(
                status_code=403,
                detail=f"Your role ({user.role}) does not have permission for this action."
            )
        return user
    return _check


def require_any_role(*roles: str):
    """Dependency for actions a fixed set of roles may take, outside the level ladder (e.g. front desk registers patients)."""
    def _check(user: User = Depends(require_user)):
        if (user.role or "viewer") not in roles:
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail=f"Your role ({user.role}) does not have permission for this action.")
        return user
    return _check


# Convenience shorthands
require_biller   = require_role("biller")    # billers, admins
require_admin_role = require_role("admin")   # org admins only (not the super-admin)


# ──────────────────────────────────────────────────────────────────────────
#  Email sending via Resend
# ──────────────────────────────────────────────────────────────────────────
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
APP_URL = os.environ.get("APP_URL", "https://app.althais.com")
FROM_EMAIL = os.environ.get("EMAIL_FROM", "noreply@app.althais.com")   # its domain has to be verified in Resend
LAST_EMAIL = {"ok": None, "status": None, "error": "", "at": ""}        # the last send's outcome, for /api/admin/email


def send_email(to: str, subject: str, html: str, attachments=None, reply_to: str = "") -> bool:
    """Send an email via Resend. Returns True on success.
    attachments: optional list of {"filename": ..., "content": <base64 string>}; reply_to: optional reply address."""
    LAST_EMAIL.update(at=dt.datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if not RESEND_API_KEY:
        print(f"[EMAIL] No RESEND_API_KEY set, would send to {to}: {subject}")
        LAST_EMAIL.update(ok=False, status=None, error="RESEND_API_KEY isn't set on this server")
        return False
    try:
        import requests as _requests
        payload = {"from": f"Althais <{FROM_EMAIL}>", "to": [to], "subject": subject, "html": html}
        if attachments:
            payload["attachments"] = attachments
        if reply_to:
            payload["reply_to"] = reply_to
        r = _requests.post(
            "https://api.resend.com/emails",
            json=payload,
            headers={"Authorization": f"Bearer {RESEND_API_KEY}"},
            timeout=10,
        )
        if r.status_code in (200, 201, 202):
            LAST_EMAIL.update(ok=True, status=r.status_code, error="")
            return True
        print(f"[EMAIL] Send failed: {r.status_code} {r.text}")
        LAST_EMAIL.update(ok=False, status=r.status_code, error=r.text[:500])
        return False
    except Exception as e:
        print(f"[EMAIL] Send failed: {e}")
        LAST_EMAIL.update(ok=False, status=None, error=f"{type(e).__name__}: {e}"[:500])
        return False


def _email_html(title: str, body: str, cta_url: str, cta_text: str,
                note: str = "This link expires in 1 hour and can only be used once.") -> str:
    return f"""<!DOCTYPE html>
<html><body style="margin:0;padding:0;background:#f4f5f7;font-family:Inter,sans-serif">
<table width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:40px 16px">
<table width="480" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:8px;border:1px solid #e4e6eb">
<tr><td style="padding:32px 40px;border-bottom:1px solid #f0f0f0">
  <span style="font-size:13px;font-weight:700;letter-spacing:0.2em;color:#0d5bd7;text-transform:uppercase">ALTHAIS</span>
</td></tr>
<tr><td style="padding:32px 40px">
  <h1 style="font-size:20px;font-weight:600;color:#0f1116;margin:0 0 12px">{title}</h1>
  <p style="font-size:14px;color:#6b7280;line-height:1.6;margin:0 0 28px">{body}</p>
  <a href="{cta_url}" style="display:inline-block;background:#0d5bd7;color:#fff;text-decoration:none;font-size:13px;font-weight:600;letter-spacing:0.05em;padding:14px 32px;border-radius:6px">{cta_text}</a>
  <p style="font-size:12px;color:#9ca3af;margin:24px 0 0">Or copy this link: <a href="{cta_url}" style="color:#0d5bd7">{cta_url}</a></p>
  <p style="font-size:12px;color:#9ca3af;margin:8px 0 0">{note}</p>
</td></tr>
<tr><td style="padding:20px 40px;border-top:1px solid #f0f0f0">
  <p style="font-size:11px;color:#d1d5db;margin:0">© 2026 Althais Inc. · If you didn't request this, ignore this email.</p>
</td></tr>
</table></td></tr></table>
</body></html>"""


# ──────────────────────────────────────────────────────────────────────────
#  Routes
# ──────────────────────────────────────────────────────────────────────────
router = APIRouter()


@router.post("/register")
def register(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    full_name: str = Form(""),
    organization: str = Form(""),
    db: Session = Depends(get_db),
):
    email = (email or "").strip().lower()
    prefs = admin_settings(db)   # Althais admin console > Settings
    if not prefs["signups_open"]:
        return JSONResponse({"error": "New sign-ups are paused right now. Contact Althais to get access."}, status_code=403)
    if not email or "@" not in email:
        return JSONResponse({"error": "Enter a valid email address."}, status_code=400)
    import security
    problem = security.password_problem(password, email, full_name)
    if problem:
        return JSONResponse({"error": problem}, status_code=400)
    if db.scalar(select(User).where(User.email == email)):
        return JSONResponse({"error": "An account with that email already exists."}, status_code=400)

    org = organization.strip()
    # Sign-up only ever starts a new clinic. Joining an existing one takes an invitation from its admins
    # (Staff > Onboarding, or Manager): typing a clinic's name must not grant access to its records.
    if org and db.scalar(select(User.id).where(func.lower(func.trim(User.organization)) == org.lower()).limit(1)):
        return JSONResponse({"error": "That practice already uses Althais. Ask one of its admins to invite you."}, status_code=403)
    new_clinic = True
    user = User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        organization=org,
        email_verified=0,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    # A brand-new clinic starts on the plan chosen in the admin console (joining an existing clinic keeps its plan)
    if new_clinic and prefs["new_clinic_plan"] != "suite":
        plan = [] if prefs["new_clinic_plan"] == "none" else [prefs["new_clinic_plan"]]
        db.add(OrgSettings(org_key=_doc_org_key(user), category=ENTITLEMENTS_CATEGORY,
                           data=_json.dumps({"rev": 0, "products": plan, "updatedAt": dt.datetime.now(timezone.utc).isoformat()})))
        db.commit()

    # Send verification email
    token = secrets.token_urlsafe(48)
    ev = EmailVerificationToken(
        user_id=user.id,
        token=token,
        expires_at=dt.datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(ev)
    db.commit()
    verify_url = f"{APP_URL}/verify-email?token={token}"
    send_email(
        email,
        "Verify your Althais email",
        _email_html(
            "Verify your email address",
            f"Hi {user.full_name or 'there'}, thanks for signing up for Althais. Click below to verify your email address and activate your account.",
            verify_url,
            "Verify email",
        ),
    )

    resp = JSONResponse({"ok": True, "redirect": "/onboarding"})   # new accounts land on the welcome page first
    _set_session_cookie(resp, user.id, request)
    return resp


@router.post("/login")
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    import audit
    import security
    email = (email or "").strip().lower()
    if security.ip_blocked(request):
        return JSONResponse({"error": "Too many sign-in attempts from this network. Try again in 15 minutes."}, status_code=429)
    user = db.scalar(select(User).where(User.email == email))
    mins = security.locked(user) if user else 0
    if mins:   # locked after repeated wrong passwords or codes: the right password doesn't help until it ends
        audit.record_request(request, user=user, email=email, action="sign_in_failed", what="session", status=429, detail="account locked")
        return JSONResponse({"error": security.lock_message(mins)}, status_code=429)
    # Same generic message whether the email is unknown or the password is wrong,
    # so an attacker can't tell which emails have accounts.
    if not user or not verify_password(password, user.password_hash):
        audit.record_request(request, user=user, email=email, action="sign_in_failed", what="session", status=401,
                             detail="unknown email" if not user else "wrong password")
        security.failed(db, user, request)
        mins = security.locked(user) if user else 0
        if mins:
            return JSONResponse({"error": security.lock_message(mins)}, status_code=429)
        return JSONResponse({"error": "Invalid email or password."}, status_code=401)
    if getattr(user, "active", 1) == 0:
        if getattr(user, "must_change_password", 0):
            return JSONResponse({"error": "That invitation was cancelled or replaced. Use the newest invitation email from your clinic."}, status_code=403)
        return JSONResponse({"error": "Your clinic’s admin has paused this account. Ask them to turn it back on."}, status_code=403)
    if user.mfa_enabled and not org_test_clinic(user, db):
        # the password was right: the code from the authenticator app finishes the sign-in (security.login_mfa).
        # A test clinic (set in /admin) skips it, even for people who turned two-step login on.
        return JSONResponse({"ok": False, "mfa": True, "challenge": security.make_challenge(user)})
    return finish_sign_in(request, db, user)


def finish_sign_in(request: Request, db: Session, user: User, detail: str = "") -> JSONResponse:
    """The password (and the two-step code, when it's on) checked out: start the session."""
    import audit
    temp_login = bool(getattr(user, "must_change_password", 0))
    if temp_login:
        # the temporary password from a staff invitation: signing in with it accepts the invitation
        from staff_onboarding import accept_pending_invites
        if not accept_pending_invites(db, user):
            return JSONResponse({"error": "Your invitation has expired or was cancelled. Ask your clinic to send a new one."}, status_code=403)

    # Track login stats
    user.failed_logins = 0
    user.login_count = (user.login_count or 0) + 1
    user.last_login = dt.datetime.now(timezone.utc)
    record_activity(db, user, "login")
    db.commit()
    audit.record_request(request, user=user, action="sign_in", what="session", detail=", ".join(x for x in ("temporary password" if temp_login else "", detail) if x))

    import security
    setup = security.mfa_required(user, db) and not user.mfa_enabled
    # invited staff whose clinic only gives them the Staff Portal land there; everyone else in the app
    resp = JSONResponse({"ok": True, "redirect": "/set-password" if temp_login else "/setup-2fa" if setup else "/portal" if getattr(user, "portal_only", 0) else app_home(user)})
    _set_session_cookie(resp, user.id, request)
    return resp


@router.post("/api/me/set-password")
async def set_own_password(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """After signing in with an invitation's temporary password: choose your own. The temporary one stops working."""
    if not getattr(user, "must_change_password", 0):
        return JSONResponse({"error": "Your password is already set. Change it from your account settings."}, status_code=400)
    body = await request.json()
    new = str(body.get("password") or "")
    import security
    problem = security.password_problem(new, user.email, user.full_name)
    if problem:
        return JSONResponse({"error": problem}, status_code=400)
    if verify_password(new, user.password_hash):
        return JSONResponse({"error": "Choose a password that’s different from the temporary one."}, status_code=400)
    user.password_hash = hash_password(new)
    user.must_change_password = 0
    user.email_verified = 1   # they signed in with a password that was only ever sent to this address
    db.commit()
    row, _ = security.session_row(request)
    security.password_changed(db, user, keep_sid=row.sid if row else "")
    setup = security.mfa_required(user, db) and not user.mfa_enabled
    return {"ok": True, "redirect": "/setup-2fa" if setup else "/portal" if user.portal_only else app_home(user)}


@router.get("/api/me")
def me(user: User = Depends(require_user)):
    """Handy endpoint for the frontend to check who's logged in."""
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "organization": user.organization,
        "email_verified": bool(user.email_verified),
        "role": user.role or "admin",
        "provider_name": user.provider_name or "",
        "portal_only": bool(getattr(user, "portal_only", 0)),
        "must_change_password": bool(getattr(user, "must_change_password", 0)),
    }


@router.post("/api/me/provider-name")
def set_provider_name(
    provider_name: str = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """
    Links this login to the provider identity used throughout appointments/
    claims data (e.g. "Dr. R. Patel"), so Althea's "what's my schedule" can
    actually mean something specific instead of showing everyone's. Blank
    is valid, clears the link for accounts that aren't a specific provider.
    """
    user.provider_name = (provider_name or "").strip()
    db.commit()
    return JSONResponse({"ok": True, "provider_name": user.provider_name})


@router.post("/api/me/complete-onboarding")
def complete_onboarding(
    full_name: str = Form(""),
    provider_name: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """
    Called from the first-login onboarding screen. Saves the user's display
    name and provider identity, then marks onboarding as complete so they
    land in the main app on all subsequent logins.
    """
    if full_name.strip():
        user.full_name = full_name.strip()
    user.provider_name = provider_name.strip()
    user.onboarding_complete = 1
    db.commit()
    return JSONResponse({"ok": True, "redirect": app_home(user)})


@router.post("/api/change-password")
def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Allow a logged-in user to change their own password."""
    if not verify_password(current_password, user.password_hash):
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    import security
    problem = security.password_problem(new_password, user.email, user.full_name)
    if problem:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=problem)
    if current_password == new_password:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="New password must be different from your current password.")
    user.password_hash = hash_password(new_password)
    db.commit()
    row, _ = security.session_row(request)
    security.password_changed(db, user, keep_sid=row.sid if row else "")   # signed out everywhere else
    return {"ok": True}


# ──────────────────────────────────────────────────────────────────────────
#  Org user management (admin role only)
# ──────────────────────────────────────────────────────────────────────────
def _same_clinic(a: User, b: User) -> bool:
    """Same clinic. People with no clinic name are each on their own, never grouped together."""
    return _doc_org_key(a) == _doc_org_key(b)


def _clinic_members(user: User, db: Session) -> list:
    if not (user.organization or "").strip():
        return [user]
    return [u for u in db.scalars(select(User).where(User.organization == user.organization).order_by(User.created_at)).all()
            if _same_clinic(u, user)]


@router.get("/api/org/users")
def org_users(user: User = Depends(require_user), db: Session = Depends(get_db)):
    """List all users in the same organization. Admins only."""
    if (user.role or "admin") != "admin":
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Admin role required.")
    users = _clinic_members(user, db)
    return [{"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role or "admin",
             "created_at": u.created_at.isoformat() if u.created_at else None} for u in users]


@router.post("/api/org/users/{user_id}/role")
def update_user_role(
    user_id: int,
    new_role: str = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Change a user's role. Admins only, cannot change their own role."""
    if (user.role or "admin") != "admin":
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Admin role required.")
    if new_role not in ROLE_LEVELS:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=f"Invalid role. Choose from: {list(ROLE_LEVELS.keys())}")
    target = db.get(User, user_id)
    if not target or not _same_clinic(target, user):
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == user.id:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="You cannot change your own role.")
    target.role = new_role
    db.commit()
    return {"ok": True, "user_id": user_id, "new_role": new_role}


@router.post("/api/org/invite")
def invite_user(
    email: str = Form(...),
    full_name: str = Form(""),
    role: str = Form("biller"),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Invite a new user to the organization with a specific role."""
    if (user.role or "admin") != "admin":
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Admin role required.")
    if role not in ROLE_LEVELS:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid role.")
    email = email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        return JSONResponse({"error": "An account with that email already exists."}, status_code=400)
    import secrets as _secrets
    temp_password = _secrets.token_urlsafe(12)
    new_user = User(
        email=email,
        password_hash=hash_password(temp_password),
        full_name=full_name.strip(),
        organization=user.organization,
        role=role,
        email_verified=0,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    # Send invite email with temp password
    app_url = APP_URL
    send_email(
        email,
        f"You've been invited to join {user.organization} on Althais",
        _email_html(
            f"You've been invited to join {user.organization}",
            f"{user.full_name or user.email} has added you to <strong>{user.organization}</strong> on Althais as a <strong>{role}</strong>.<br><br>"
            f"Your temporary password is: <strong style='font-family:monospace'>{temp_password}</strong><br><br>"
            f"Please sign in and change your password immediately.",
            f"{app_url}/login",
            "Sign in to Althais",
        ),
    )
    return JSONResponse({"ok": True, "user_id": new_user.id})


@router.delete("/api/org/users/{user_id}")
def remove_team_member(
    user_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Remove a teammate from the organization. Admins only, cannot remove self."""
    if (user.role or "admin") != "admin":
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Admin role required.")
    target = db.get(User, user_id)
    if not target or not _same_clinic(target, user):
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == user.id:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="You cannot remove your own account.")
    db.delete(target)
    db.commit()
    return {"ok": True, "removed_user_id": user_id}


# ──────────────────────────────────────────────────────────────────────────
#  Manager (/manager): the clinic's own admins manage their employees'
#  Althais logins - invite, role, provider name, which tools, pause, reset
#  password, remove. A clinic always keeps at least one active admin.
# ──────────────────────────────────────────────────────────────────────────
ROLE_LABELS = {"admin": "Admin", "biller": "Biller", "provider": "Provider", "front_desk": "Front Desk", "viewer": "Viewer"}


def _require_clinic_admin(user: User, db: Session):
    from fastapi import HTTPException
    if (user.role or "admin") != "admin":
        raise HTTPException(status_code=403, detail="Only your clinic’s admins can manage employees.")
    if not org_manager(user, db):
        raise HTTPException(status_code=403, detail="Manager isn’t switched on for your clinic. Contact Althais.")


def _member_json(u: User, me: User) -> dict:
    return {"id": u.id, "email": u.email, "full_name": u.full_name or "", "role": u.role or "admin",
            "provider_name": u.provider_name or "", "active": bool(getattr(u, "active", 1)),
            "tools": sorted(member_tools(u)), "blocked": sorted(member_blocked(u)), "login_count": u.login_count or 0,
            "last_login": u.last_login.isoformat() if u.last_login else None,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "invited": not u.last_login, "is_me": u.id == me.id}


def _clean_tools(raw, clinic: set) -> str:
    """Only tools the clinic has; everything the clinic has is the same as no limit."""
    if not isinstance(raw, list):
        return ""
    offer = set(PRODUCTS) if "suite" in clinic else clinic
    picked = {t for t in raw if t in offer}
    if not picked or picked >= offer or "suite" in picked:
        return ""
    return ",".join(sorted(picked))


def _active_admins(user: User, db: Session) -> list:
    return [u for u in _clinic_members(user, db) if (u.role or "admin") == "admin" and getattr(u, "active", 1)]


def _temp_password_email(to_user: User, by: User, temp: str, invite: bool) -> bool:
    clinic = by.organization or "your clinic"
    return send_email(
        to_user.email,
        f"You've been invited to join {clinic} on Althais" if invite else "Your Althais password was reset",
        _email_html(
            f"You've been invited to join {clinic}" if invite else "Your password was reset",
            (f"{by.full_name or by.email} added you to <strong>{clinic}</strong> on Althais as a <strong>{ROLE_LABELS.get(to_user.role, to_user.role)}</strong>.<br><br>"
             if invite else f"{by.full_name or by.email}, an admin at {clinic}, reset your Althais password.<br><br>")
            + f"Your temporary password is: <strong style='font-family:monospace'>{temp}</strong><br><br>Sign in and change it right away.",
            f"{APP_URL}/login", "Sign in to Althais"))


@router.get("/api/clinic/members")
def clinic_members(user: User = Depends(require_user), db: Session = Depends(get_db)):
    _require_clinic_admin(user, db)
    clinic = clinic_products(user, db)
    return {"clinic": user.organization or "", "products": sorted(clinic), "althea": org_althea(user, db),
            "areas": [{"key": k, "label": v[0], "tool": v[1]} for k, v in AREAS.items()],
            "members": [_member_json(u, user) for u in _clinic_members(user, db)]}


@router.post("/api/clinic/members")
async def clinic_invite(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    _require_clinic_admin(user, db)
    if not (user.organization or "").strip():
        return JSONResponse({"error": "Add your clinic’s name in Settings > Practice before inviting people."}, status_code=400)
    body = await request.json()
    email = str(body.get("email") or "").strip().lower()
    role = body.get("role") or "provider"
    if not email or "@" not in email:
        return JSONResponse({"error": "Enter a valid email address."}, status_code=400)
    if role not in ROLE_LEVELS:
        return JSONResponse({"error": "Pick a role."}, status_code=400)
    if db.scalar(select(User).where(User.email == email)):
        return JSONResponse({"error": "Someone already has an Althais account with that email."}, status_code=400)
    temp = secrets.token_urlsafe(9)
    new = User(email=email, password_hash=hash_password(temp), full_name=str(body.get("full_name") or "").strip(),
               organization=user.organization, role=role, provider_name=str(body.get("provider_name") or "").strip(),
               tools=_clean_tools(body.get("tools"), clinic_products(user, db)), email_verified=0, active=1,
               blocked=",".join(sorted({a for a in (body.get("blocked") or []) if a in AREAS})))
    db.add(new); db.commit(); db.refresh(new)
    emailed = _temp_password_email(new, user, temp, invite=True)
    out = {"ok": True, "member": _member_json(new, user), "emailed": emailed}
    if not emailed:
        out["temp_password"] = temp   # email isn't set up: show it once so the admin can pass it on
    return out


@router.patch("/api/clinic/members/{member_id}")
async def clinic_update_member(member_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    _require_clinic_admin(user, db)
    target = db.get(User, member_id)
    if not target or not _same_clinic(target, user):
        return JSONResponse({"error": "Employee not found."}, status_code=404)
    body = await request.json()
    admins = _active_admins(user, db)
    last_admin = len(admins) == 1 and admins[0].id == target.id
    if "role" in body:
        if body["role"] not in ROLE_LEVELS:
            return JSONResponse({"error": "Pick a role."}, status_code=400)
        if body["role"] != "admin" and target.id == user.id:
            return JSONResponse({"error": "You can’t take away your own admin role. Ask another admin."}, status_code=400)
        if body["role"] != "admin" and last_admin:
            return JSONResponse({"error": "Your clinic needs at least one admin."}, status_code=400)
        target.role = body["role"]
    if "active" in body:
        if not body["active"] and target.id == user.id:
            return JSONResponse({"error": "You can’t pause your own account."}, status_code=400)
        if not body["active"] and last_admin:
            return JSONResponse({"error": "Your clinic needs at least one active admin."}, status_code=400)
        target.active = 1 if body["active"] else 0
    if "full_name" in body: target.full_name = str(body["full_name"] or "").strip()[:255]
    if "provider_name" in body: target.provider_name = str(body["provider_name"] or "").strip()[:255]
    if "tools" in body:
        if target.id == user.id and body["tools"]:
            return JSONResponse({"error": "You can’t limit your own tools."}, status_code=400)
        target.tools = _clean_tools(body["tools"], clinic_products(user, db))
    if "blocked" in body:
        if target.id == user.id and body["blocked"]:
            return JSONResponse({"error": "You can’t switch things off for yourself."}, status_code=400)
        raw = body["blocked"] if isinstance(body["blocked"], list) else []
        target.blocked = ",".join(sorted({a for a in raw if a in AREAS}))
    db.commit()
    return {"ok": True, "member": _member_json(target, user)}


@router.post("/api/clinic/members/{member_id}/reset-password")
def clinic_reset_password(member_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    _require_clinic_admin(user, db)
    target = db.get(User, member_id)
    if not target or not _same_clinic(target, user):
        return JSONResponse({"error": "Employee not found."}, status_code=404)
    if target.id == user.id:
        return JSONResponse({"error": "Change your own password in Settings > Security."}, status_code=400)
    temp = secrets.token_urlsafe(9)
    target.password_hash = hash_password(temp)
    db.commit()
    import security
    security.password_changed(db, target)
    emailed = _temp_password_email(target, user, temp, invite=False)
    out = {"ok": True, "emailed": emailed}
    if not emailed:
        out["temp_password"] = temp
    return out


@router.delete("/api/clinic/members/{member_id}")
def clinic_remove_member(member_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    _require_clinic_admin(user, db)
    target = db.get(User, member_id)
    if not target or not _same_clinic(target, user):
        return JSONResponse({"error": "Employee not found."}, status_code=404)
    if target.id == user.id:
        return JSONResponse({"error": "You can’t remove your own account."}, status_code=400)
    admins = _active_admins(user, db)
    if len(admins) == 1 and admins[0].id == target.id:
        return JSONResponse({"error": "Your clinic needs at least one admin."}, status_code=400)
    db.delete(target); db.commit()
    return {"ok": True}


# ──────────────────────────────────────────────────────────────────────────
#  Org settings - generic per-category JSON storage shared across the team.
#  Powers every toggle/threshold/table in the Settings tabs (AI Automation,
#  Billing & Claims, Notifications, Security, Appearance, etc.) so changes
#  persist server-side and sync across every teammate's login, not just the
#  browser that made the change.
# ──────────────────────────────────────────────────────────────────────────
import json as _json

# Kept by their own endpoints (and the admin console), never through the generic settings API:
# otherwise a clinic could write its own plan, or skip the admins-only rule on staff and branding.
_RESERVED_SETTINGS = {"entitlements", "staff", "tasks", "branding", "admin_prefs"}
TOOL_PRODUCTS = ("scribe", "coding", "insurance", "staff")   # every single tool (Settings comes with each one)


def _settings_access(user, db, category: str, write: bool = False) -> None:
    if category in _RESERVED_SETTINGS:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="This setting can't be changed here.")
    if write:
        ensure_area(user, "settings")   # switched off: they can't change settings (pages still read how the clinic set things up)
    ensure_product(user, db, *TOOL_PRODUCTS)   # any plan


@router.get("/api/org/settings/{category}")
def get_org_settings(
    category: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    _settings_access(user, db, category)
    row = db.scalar(
        select(OrgSettings).where(
            OrgSettings.org_key == user.organization,
            OrgSettings.category == category,
        )
    )
    if not row:
        return JSONResponse({"category": category, "data": {}})
    try:
        parsed = _json.loads(row.data)
    except Exception:
        parsed = {}
    return JSONResponse({"category": category, "data": parsed,
                          "updated_at": row.updated_at.isoformat() if row.updated_at else None})


@router.post("/api/org/settings/{category}")
async def save_org_settings(
    category: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Accepts a raw JSON body and stores it as this org's settings for
    the given category. Any role can save, admins-only writes (like fee
    schedule or scrubber rules) are enforced by the frontend hiding the
    controls from non-admins; this endpoint just persists what's sent."""
    _settings_access(user, db, category, write=True)
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Request body must be valid JSON.")
    row = db.scalar(
        select(OrgSettings).where(
            OrgSettings.org_key == user.organization,
            OrgSettings.category == category,
        )
    )
    if row:
        row.data = _json.dumps(body)
    else:
        row = OrgSettings(org_key=user.organization, category=category, data=_json.dumps(body))
        db.add(row)
    db.commit()
    return {"ok": True, "category": category}


# ──────────────────────────────────────────────────────────────────────────
#  Shared workspace documents - one JSON document per organization per kind,
#  stored in org_settings under the kind's category:
#    /api/staff  team members, onboarding, credentials, training, roles and
#                clinic setup (static/js/staff-store.js). Admins only can edit.
#    /api/tasks  the practice's task list and dismissed AI Inbox alerts
#                (static/js/practice-data.js). Anyone in the org can edit.
#    /api/branding  the practice's brand color (static/js/brand.js), set in
#                Settings > Appearance. Admins only can edit.
#  Kept apart from the generic settings endpoints above because these hold
#  personal data: an account with no organization gets its own private
#  document instead of the shared "" key.
#
#  Saves are versioned: the document carries a "rev" number, a PUT must send
#  the rev it was based on, and a stale rev gets 409 plus the current
#  document, so two people editing at once never silently overwrite each other.
# ──────────────────────────────────────────────────────────────────────────
def _doc_org_key(user: User) -> str:
    return user.organization.strip() if (user.organization or "").strip() else f"user:{user.email}"


def _load_doc(user: User, db: Session, category: str):
    row = db.scalar(
        select(OrgSettings).where(
            OrgSettings.org_key == _doc_org_key(user),
            OrgSettings.category == category,
        )
    )
    doc = {}
    if row:
        try:
            doc = _json.loads(row.data) or {}
        except Exception:
            doc = {}
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("rev", 0)
    return row, doc


def _can_edit_doc(user: User, admin_only: bool) -> bool:
    return (user.role or "admin") == "admin" if admin_only else True


# ──────────────────────────────────────────────────────────────────────────
#  Product access (tiers). A clinic can buy the full Althais suite or single
#  tools: Scribe, Coding, Insurance, Staff. What each organization has is kept
#  in org_settings (category "entitlements") and switched on by Althais in the
#  admin console (/admin). An organization with no record has the full suite,
#  so every existing account keeps working exactly as before.
# ──────────────────────────────────────────────────────────────────────────
PRODUCTS = ("suite", "scribe", "coding", "insurance", "staff")
ENTITLEMENTS_CATEGORY = "entitlements"
BILLING_INFO_CATEGORY = "billing_info"   # admin-entered contract value per org, separate from entitlements


# Pages and features a clinic's manager can switch off for one person: key -> (label, the tool it belongs to, pages).
# Tool "suite" = full-suite only; "*" = every plan. main.py _gate and the API handlers enforce these.
AREAS = {
    "overview":           ("Overview", "suite", ["/overview"]),
    "patients":           ("Patients & Charts", "suite", ["/emr/patients", "/emr/encounters", "/emr/charting", "/emr/second-brain", "/emr/documents", "/emr"]),
    "schedule":           ("Schedule", "suite", ["/emr/schedule"]),
    "scribe":             ("Write A Note", "scribe", ["/scribe"]),
    "code_a_note":        ("Code A Note", "coding", ["/coding"]),
    "coding_review":      ("Coding Review", "suite", ["/revenue/coding"]),
    "claims":             ("Claims", "insurance", ["/revenue/claims"]),
    "billing_activation": ("Billing Activation", "insurance", ["/revenue/billing-activation"]),
    "denials":            ("Denials", "insurance", ["/revenue/denials"]),
    "appeals":            ("Appeals", "insurance", ["/revenue/appeals"]),
    "payments":           ("Payments", "insurance", ["/revenue/payments"]),
    "payer_intelligence": ("Payer Intelligence", "insurance", ["/revenue/payer-intelligence"]),
    "team":               ("Team", "staff", ["/staff/team"]),
    "onboarding":         ("Onboarding", "staff", ["/staff/onboarding", "/staff/todo", "/staff/needs-attention"]),
    "clinic_onboarding":  ("Clinic Onboarding", "staff", ["/staff/clinic-onboarding"]),
    "credentials":        ("Credentials", "staff", ["/staff/credentials"]),
    "compliance":         ("Compliance", "staff", ["/staff/compliance"]),
    "training":           ("Training", "staff", ["/staff/training"]),
    "roles":              ("Roles", "staff", ["/staff/roles"]),
    "althea":             ("Althea", "*", []),
    "settings":           ("Settings", "*", ["/settings"]),
}


def area_for_path(path: str):
    path = path.rstrip("/") or "/"
    for key, (_, _, pages) in AREAS.items():
        for pg in pages:
            if path == pg or (pg != "/emr" and path.startswith(pg + "/")):
                return key
    return None


def member_blocked(user: User) -> set:
    return {a for a in (getattr(user, "blocked", "") or "").split(",") if a in AREAS}


def ensure_area(user: User, *areas: str) -> None:
    """For API handlers: 403 when the clinic's manager switched off every one of these for this person."""
    if areas and set(areas) <= member_blocked(user):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Your clinic’s manager has turned this off for you.")


def member_tools(user: User) -> set:
    """The tools the clinic's admin limited this person to (empty = no limit)."""
    return {t for t in (getattr(user, "tools", "") or "").split(",") if t in PRODUCTS}


def org_products(user: User, db: Session) -> set:
    """What this person can use: the clinic's plan, narrowed to the tools their clinic admin gave them."""
    clinic = clinic_products(user, db)
    mine = member_tools(user)
    if not mine:
        return clinic
    if "suite" in clinic:
        return {"suite"} if "suite" in mine else mine          # the suite includes every tool
    return clinic & mine


def _entitlements(user: User, db: Session):
    """(row or None, doc) for the clinic's entitlements. Read once per request: a page view asks for them about seven times."""
    m = _perf.memo()
    key = ("entitlements", _doc_org_key(user))
    if m is not None and key in m:
        return m[key]
    row, doc = _load_doc(user, db, ENTITLEMENTS_CATEGORY)
    if m is not None:
        m[key] = (row, doc)
    return row, doc


def clinic_products(user: User, db: Session) -> set:
    """The products this user's organization can use. {"suite"} unlocks everything."""
    row, doc = _entitlements(user, db)
    if not row or not isinstance(doc.get("products"), list):
        return {"suite"}
    return {p for p in doc["products"] if p in PRODUCTS}


PRACTICES = ("medical", "dental")   # which version of Althais a clinic sees; set per clinic in /admin


def org_practice(user: User, db: Session) -> str:
    """"medical" (ER, urgent care, office) or "dental". Set in /admin; a clinic with no setting is medical."""
    row, doc = _entitlements(user, db)
    return doc.get("practice") if row and doc.get("practice") in PRACTICES else "medical"


def org_test_clinic(user: User, db: Session) -> bool:
    """A clinic Althais marked as a test clinic in /admin: no two-step login there, neither the setup screen
    (security.policy_for) nor the code at sign-in (login), even for people who had turned it on.
    For trying the product, never for a clinic with real patients."""
    row, doc = _entitlements(user, db)
    return bool(row and doc.get("test_clinic"))


def ensure_practice(user: User, db: Session, practice: str) -> None:
    """For API handlers that belong to one version: 403 for a clinic on the other one."""
    if org_practice(user, db) != practice:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail=f"That's part of the {practice} version of Althais, and your clinic is set up as {org_practice(user, db)}.")


def org_althea(user: User, db: Session) -> bool:
    """Althea, the assistant, is switched on per clinic in /admin. Until it's set, it comes with the full suite only."""
    row, doc = _entitlements(user, db)
    if row and isinstance(doc.get("althea"), bool):
        return doc["althea"]
    return "suite" in clinic_products(user, db)


def org_manager(user: User, db: Session) -> bool:
    """Whether the clinic's admins get Manager (/manager) to handle their employees. Switched in /admin; on by default."""
    row, doc = _entitlements(user, db)
    return doc.get("manager") is not False if row else True


def ensure_althea(user: User, db: Session) -> None:
    if not org_althea(user, db):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Althea isn't switched on for your clinic.")


def has_product(products: set, *needed: str) -> bool:
    """True when the org has the full suite, or any one of the tools named."""
    return "suite" in products or any(p in products for p in needed)


def ensure_product(user: User, db: Session, *needed: str) -> None:
    """For API handlers: 403 unless the org bought a tool that includes this feature."""
    if not has_product(org_products(user, db), *needed):
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Your Althais plan doesn't include this tool.")


def _register_doc_routes(path: str, category: str, admin_only: bool, denied_message: str, products=None, validate=None, areas=(), viewer=None):
    """GET/PUT a versioned per-organization document. `products`: None = any plan; otherwise the tools (besides the
    full suite, which can always use it) that may, so () means full suite only."""
    def check(user, db):
        if products is not None:
            ensure_product(user, db, *products)
        ensure_area(user, *areas)   # switched off for this person only when every one of these is
        if viewer is not None and not viewer(user, db):
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail="Your role doesn’t include staff records.")
    @router.get(path)
    def get_doc(user: User = Depends(require_user), db: Session = Depends(get_db)):
        check(user, db)
        _, doc = _load_doc(user, db, category)
        return JSONResponse({"data": doc, "can_edit": _can_edit_doc(user, admin_only)})

    @router.put(path)
    async def save_doc(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
        check(user, db)
        if not _can_edit_doc(user, admin_only):
            return JSONResponse({"error": denied_message}, status_code=403)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "Request body must be valid JSON."}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "Expected a JSON object."}, status_code=400)
        problem = validate(body, db) if validate else None
        if problem:
            return JSONResponse({"error": problem}, status_code=400)
        row, current = _load_doc(user, db, category)
        if body.get("rev") != current["rev"]:
            return JSONResponse({"error": "These records changed since you loaded them.", "data": current}, status_code=409)
        body["rev"] = current["rev"] + 1
        if row:
            row.data = _json.dumps(body)
        else:
            db.add(OrgSettings(org_key=_doc_org_key(user), category=category, data=_json.dumps(body)))
        db.commit()
        return JSONResponse({"ok": True, "data": body})


_register_doc_routes("/api/staff", "staff", admin_only=True, denied_message="Only admins can change staff records.", products=("staff",),
                     areas=("team", "onboarding", "clinic_onboarding", "credentials", "compliance", "training", "roles"),
                     viewer=lambda u, db: __import__("staff_onboarding").can_view_staff(u, db))   # everyone's records: admins and the Staff Records permission only
_register_doc_routes("/api/tasks", "tasks", admin_only=False, denied_message="", products=())
_register_doc_routes("/api/branding", "branding", admin_only=True, denied_message="Only admins can change the brand color.",
                     validate=lambda body, db: _check_brand_color(body, db))


# ──────────────────────────────────────────────────────────────────────────
#  Password reset
# ──────────────────────────────────────────────────────────────────────────
@router.post("/forgot-password")
def forgot_password(email: str = Form(...), db: Session = Depends(get_db)):
    email = (email or "").strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    # Always return success - don't leak whether the email exists
    if user:
        # Invalidate any existing unused tokens
        old = db.scalars(select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used == 0
        )).all()
        for t in old:
            t.used = 1
        db.commit()
        # Create new token
        token = secrets.token_urlsafe(48)
        prt = PasswordResetToken(
            user_id=user.id,
            token=token,
            expires_at=dt.datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db.add(prt)
        db.commit()
        reset_url = f"{APP_URL}/reset-password?token={token}"
        send_email(
            email,
            "Reset your Althais password",
            _email_html(
                "Reset your password",
                "We received a request to reset your password. Click the button below to choose a new one. This link expires in 1 hour.",
                reset_url,
                "Reset password",
            ),
        )
    return JSONResponse({"ok": True})


@router.post("/reset-password")
def reset_password(
    token: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    import security
    now = dt.datetime.now(timezone.utc)
    prt = db.scalar(select(PasswordResetToken).where(
        PasswordResetToken.token == token,
        PasswordResetToken.used == 0,
    ))
    if not prt:
        return JSONResponse({"error": "Invalid or expired reset link."}, status_code=400)
    expires = prt.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < now:
        return JSONResponse({"error": "This reset link has expired. Please request a new one."}, status_code=400)
    user = db.get(User, prt.user_id)
    if not user:
        return JSONResponse({"error": "Account not found."}, status_code=400)
    problem = security.password_problem(password, user.email, user.full_name)
    if problem:
        return JSONResponse({"error": problem}, status_code=400)
    user.password_hash = hash_password(password)
    prt.used = 1
    db.commit()
    security.password_changed(db, user)   # clears a lock, signs out every session
    return JSONResponse({"ok": True, "redirect": "/login"})


# ──────────────────────────────────────────────────────────────────────────
#  Email verification
# ──────────────────────────────────────────────────────────────────────────
@router.get("/verify-email")
def verify_email(token: str, db: Session = Depends(get_db)):
    from fastapi.responses import RedirectResponse as RR
    now = dt.datetime.now(timezone.utc)
    ev = db.scalar(select(EmailVerificationToken).where(
        EmailVerificationToken.token == token,
        EmailVerificationToken.used == 0,
    ))
    if not ev:
        return RR(url="/login?verified=invalid")
    expires = ev.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < now:
        return RR(url="/login?verified=expired")
    user = db.get(User, ev.user_id)
    if user:
        user.email_verified = 1
    ev.used = 1
    db.commit()
    return RR(url="/overview?verified=1")


@router.post("/resend-verification")
def resend_verification(user: User = Depends(require_user), db: Session = Depends(get_db)):
    if user.email_verified:
        return JSONResponse({"ok": True, "message": "Already verified."})
    # Invalidate old tokens
    old = db.scalars(select(EmailVerificationToken).where(
        EmailVerificationToken.user_id == user.id,
        EmailVerificationToken.used == 0,
    )).all()
    for t in old:
        t.used = 1
    db.commit()
    token = secrets.token_urlsafe(48)
    ev = EmailVerificationToken(
        user_id=user.id,
        token=token,
        expires_at=dt.datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(ev)
    db.commit()
    verify_url = f"{APP_URL}/verify-email?token={token}"
    send_email(
        user.email,
        "Verify your Althais email",
        _email_html(
            "Verify your email address",
            "Click below to verify your email address and activate your account.",
            verify_url,
            "Verify email",
        ),
    )
    return JSONResponse({"ok": True})

# ──────────────────────────────────────────────────────────────────────────
#  Admin authentication - completely separate from user sessions.
#  Admin credentials live in environment variables (not the database),
#  so there's no user account to compromise.
# ──────────────────────────────────────────────────────────────────────────
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")

def log_admin_action(db: Session, action: str, target: str = "", detail: str = ""):
    """
    Record a consequential admin-console action. Best-effort: a logging
    failure should never block the actual action, so this swallows its
    own errors rather than raising.

    Note: the admin console currently has a single shared login
    (ADMIN_USERNAME from the environment), not per-person accounts, so
    every entry is attributed to that shared identity, this answers
    "what changed and when," not yet "which of the founders did it."
    Worth splitting into separate admin logins later if that distinction
    starts to matter.
    """
    try:
        db.add(AdminAuditLog(actor_email=ADMIN_USERNAME, action=action, target=target, detail=detail))
        db.commit()
    except Exception:
        db.rollback()

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")   # must be set in production
ADMIN_COOKIE   = "althais_admin_session"
ADMIN_TOKEN_TTL_HOURS = 8


def create_admin_token(hours: int = ADMIN_TOKEN_TTL_HOURS, request: Request = None) -> str:
    import security
    now = dt.datetime.now(timezone.utc)
    sid = security.start_session(0, request, kind="admin", idle_minutes=security.ADMIN_IDLE_MINUTES, ttl_minutes=hours * 60, mfa_setup=False)
    payload = {"sub": "admin", "iat": now, "exp": now + timedelta(hours=hours), "sid": sid}
    return jwt.encode(payload, SECRET_KEY + "_admin", algorithm="HS256")


def verify_admin_token(token: str, request: Request = None) -> bool:
    try:
        data = jwt.decode(token, SECRET_KEY + "_admin", algorithms=["HS256"])
    except jwt.PyJWTError:
        return False
    if data.get("sub") != "admin":
        return False
    import security
    with SessionLocal() as db:
        return security.session_ok(db, data, request)


def current_admin(request: Request) -> bool:
    token = request.cookies.get(ADMIN_COOKIE)
    if not token:
        return False
    return verify_admin_token(token, request)


def require_admin(request: Request):
    if not current_admin(request):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="Admin access required")
    return True


@router.post("/admin/login")
def admin_login(request: Request, username: str = Form(...), password: str = Form(...), code: str = Form(""), db: Session = Depends(get_db)):
    import hmac as _hmac
    import security
    if not ADMIN_PASSWORD:
        return JSONResponse({"error": "Admin not configured."}, status_code=503)
    if security.admin_blocked(request):
        return JSONResponse({"error": "Too many sign-in attempts. Try again in 15 minutes."}, status_code=429)
    if not (_hmac.compare_digest(username.encode(), ADMIN_USERNAME.encode()) and _hmac.compare_digest(password.encode(), ADMIN_PASSWORD.encode())):
        security.admin_failed(request)
        log_admin_action(db, "admin_sign_in_failed", target=security._client_ip(request), detail="wrong username or password")
        return JSONResponse({"error": "Invalid admin credentials."}, status_code=401)
    if security.admin_secret():
        if not code:
            return JSONResponse({"ok": False, "mfa": True})   # ask for the code from the authenticator app
        if not security.admin_code_ok(code):
            security.admin_failed(request)
            log_admin_action(db, "admin_sign_in_failed", target=security._client_ip(request), detail="wrong two-step code")
            return JSONResponse({"error": "That code didn't work. Use the newest code from your authenticator app.", "mfa": True}, status_code=401)
    log_admin_action(db, "admin_sign_in", target=security._client_ip(request), detail="with two-step code" if security.admin_secret() else "password only")
    hours = admin_settings(db)["session_hours"]   # admin console > Settings
    resp = JSONResponse({"ok": True, "redirect": "/admin"})
    resp.set_cookie(
        key=ADMIN_COOKIE, value=create_admin_token(hours, request),
        httponly=True, samesite="lax", secure=COOKIE_SECURE,
        max_age=hours * 3600, path="/"
    )
    return resp


@router.post("/admin/logout")
def admin_logout(request: Request):
    import security
    security.end_request_session(request, admin=True)
    resp = JSONResponse({"ok": True, "redirect": "/admin/login"})
    resp.delete_cookie(ADMIN_COOKIE, path="/")
    return resp


@router.post("/admin/impersonate/{user_id}")
def admin_impersonate(user_id: int, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """
    Start a time-limited "View As" session for one clinic member, for
    support debugging, so a founder can see exactly what that person sees
    without needing their password. Sets a real, ordinary session cookie
    for that user (so every existing page and permission check behaves
    normally), just short-lived and flagged so the banner shows. The
    admin's own admin-console login (a separate cookie) is untouched, so
    ending impersonation always lands back in a working admin session.
    """
    user = db.get(User, user_id)
    if not user:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="User not found")
    if not bool(getattr(user, "active", 1)):
        return JSONResponse({"error": "This account is paused. Reactivate it first if you need to view as this person."}, status_code=400)
    log_admin_action(db, "impersonation_started", target=user.email,
                      detail=f"Viewing as {user.email} ({user.organization or 'no organization'}) for {IMPERSONATION_MINUTES} min")
    resp = JSONResponse({"ok": True, "redirect": "/"})
    _set_impersonation_cookie(resp, user.id, ADMIN_USERNAME)
    return resp


@router.post("/admin/end-impersonation")
def admin_end_impersonation(request: Request, db: Session = Depends(get_db)):
    """
    End a "View As" session. No admin check here on purpose, if you're
    impersonating, you're not carrying the admin cookie's privileges in
    this request, just the target user's normal session, so this simply
    clears that session and sends you back to admin sign-in. (The admin
    console itself was never logged out, its cookie is separate, so in
    practice this just needs one click to get back.)
    """
    info = impersonation_info(request)
    if info:
        log_admin_action(db, "impersonation_ended", target=info.get("by", ""), detail="Ended a View As session")
    resp = JSONResponse({"ok": True, "redirect": "/admin"})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@router.get("/api/admin/users")
def admin_users(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Return all users with stats for the admin dashboard."""
    users = db.scalars(select(User).order_by(User.created_at.desc())).all()
    starts = {}
    for u in users:
        k = _doc_org_key(u)
        if not k.startswith("user:") and k not in starts:
            starts[k] = _clinic_start(db, k, [m for m in users if _doc_org_key(m) == k])
    return [{
        "id": u.id,
        "email": u.email,
        "full_name": u.full_name,
        "organization": u.organization,
        "role": u.role or "admin",
        "active": bool(getattr(u, "active", 1)),
        "login_count": u.login_count or 0,
        "claims_submitted": u.claims_submitted or 0,
        "last_login": u.last_login.isoformat() if u.last_login else None,
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "joined": _joined(u, starts.get(_doc_org_key(u))),
    } for u in users]


def _joined(u: User, clinic_start: str | None = None):
    """What the console shows as Joined: the clinic's start date for anyone in a clinic, else when the account was made."""
    if clinic_start:
        return clinic_start + "T12:00:00"
    return u.created_at.isoformat() if u.created_at else None


@router.get("/api/admin/users/{user_id}/activity")
def admin_user_activity(user_id: int, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """One person's history for the admin console: weekly sign-ins, codes and claims, the hours they work, and recent activity."""
    u = db.get(User, user_id)
    if not u:
        return JSONResponse({"error": "Not found."}, status_code=404)
    rows = db.scalars(select(UserActivity).where(UserActivity.user_id == u.id).order_by(UserActivity.at)).all()
    today = dt.datetime.now(timezone.utc).date()
    joined = u.created_at.date() if u.created_at else today
    start = max(joined, today - dt.timedelta(weeks=26))
    start -= dt.timedelta(days=start.weekday())                    # weeks start on Monday
    weeks = []
    w = start
    while w <= today:
        weeks.append({"start": w.isoformat(), "logins": 0, "codes": 0, "claims": 0, "held": 0})
        w += dt.timedelta(days=7)
    hours, weekdays = [0] * 24, [0] * 7
    totals = {"logins": 0, "codes": 0, "codeRuns": 0, "claims": 0, "held": 0}
    days = set()
    for r in rows:
        d = r.at.date()
        days.add(d)
        hours[r.at.hour] += 1
        weekdays[d.weekday()] += 1
        key = {"login": "logins", "codes": "codes", "claim_sent": "claims", "claim_held": "held"}.get(r.kind)
        if not key:
            continue
        n = r.count if r.kind == "codes" else 1
        totals[key] += n
        if r.kind == "codes":
            totals["codeRuns"] += 1
        i = (d - start).days // 7
        if 0 <= i < len(weeks):
            weeks[i][key] += n
    recent = [{"at": r.at.isoformat(), "kind": r.kind, "count": r.count} for r in sorted(rows, key=lambda r: r.at, reverse=True)[:30]]
    return {"user": {"id": u.id, "name": u.full_name or "", "email": u.email, "organization": u.organization or "", "role": u.role or "admin",
                     "providerName": u.provider_name or "", "active": bool(getattr(u, "active", 1)),
                     "joined": _joined(u, None if _doc_org_key(u).startswith("user:") else _clinic_start(db, _doc_org_key(u))), "lastLogin": u.last_login.isoformat() if u.last_login else None,
                     "loginCount": u.login_count or 0, "claimsSubmitted": u.claims_submitted or 0},
            "totals": dict(totals, activeDays=len(days)), "weeks": weeks, "hours": hours, "weekdays": weekdays, "recent": recent,
            "recordedSince": rows[0].at.date().isoformat() if rows else None}


@router.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    user = db.get(User, user_id)
    if not user:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="User not found")
    deleted_email, deleted_org = user.email, (user.organization or "no organization")
    for row in db.scalars(select(UserActivity).where(UserActivity.user_id == user.id)):
        db.delete(row)       # their activity history goes with the account
    db.delete(user)
    db.commit()
    log_admin_action(db, "account_deleted", target=deleted_email, detail=f"Deleted account {deleted_email} ({deleted_org})")
    return {"ok": True}


@router.put("/api/admin/users/{user_id}/active")
async def admin_set_user_active(user_id: int, request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """
    Pause or reactivate an account without deleting it, a reversible
    alternative to Delete. The Accounts table already displays a 'Paused'
    status for `active == false`, but until now there was no way to
    actually set it from the console; Delete (irreversible) was the only
    real option.
    """
    body = await request.json()
    if "active" not in body or not isinstance(body["active"], bool):
        return JSONResponse({"error": "Send {\"active\": true or false}."}, status_code=400)
    user = db.get(User, user_id)
    if not user:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="User not found")
    user.active = 1 if body["active"] else 0
    db.commit()
    log_admin_action(db, "account_paused" if not body["active"] else "account_reactivated",
                      target=user.email, detail=f"{'Paused' if not body['active'] else 'Reactivated'} {user.email} ({user.organization or 'no organization'})")
    return {"ok": True, "active": bool(user.active)}


# ──────────────────────────────────────────────────────────────────────────
#  Admin console settings (the Althais team's own, not any clinic's). Kept under
#  a key no organization can have and never served by the clinic settings API.
# ──────────────────────────────────────────────────────────────────────────
ADMIN_SETTINGS_KEY = "__althais_admin__"
ADMIN_DEFAULTS = {
    "signups_open": True,          # new accounts can register
    "new_clinic_plan": "suite",    # plan a brand-new clinic starts on ("none" = no access until switched on)
    "session_hours": 8,            # how long an admin sign-in lasts
    "hide_test_accounts": False,   # admin page display only
    "inactive_after_days": 30,     # admin page display only
    "start_page": "overview",      # which admin page opens first
    "brand_color": "#0d5bd7",      # the admin console's own color (Althais blue); clinics keep theirs
    "compact": False,              # tighter table rows
    # the brand colors clinics can choose from in their Settings > Appearance (names live in static/js/brand.js)
    "clinic_palette": ["#0d5bd7", "#87cefa", "#f7b6cb", "#93dfc0", "#8b5e3c", "#c9b3f5", "#16161a", "#ffffff", "#a8bfa0", "#d4a5ae",
                       "#f5c6a5", "#f2dea0", "#a9b7ec", "#9cc5c9", "#1f3a5f", "#2f5d50", "#d18f76", "#b58db6", "#64748b", "#c8bfb3"],
    "clinic_custom_color": True,   # clinics may also type any hex code
}
BRAND_DEFAULT = "#0d5bd7"


def _is_hex(c) -> bool:
    return isinstance(c, str) and len(c) == 7 and c.startswith("#") and all(x in "0123456789abcdefABCDEF" for x in c[1:])


def admin_settings(db: Session) -> dict:
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == ADMIN_SETTINGS_KEY, OrgSettings.category == "admin_prefs"))
    try:
        saved = _json.loads(row.data) if row else {}
    except Exception:
        saved = {}
    return {**ADMIN_DEFAULTS, **{k: v for k, v in saved.items() if k in ADMIN_DEFAULTS}}


@router.get("/api/admin/settings")
def get_admin_settings(db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    return admin_settings(db)


@router.put("/api/admin/settings")
async def put_admin_settings(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    body = await request.json()
    cur = admin_settings(db)
    if "signups_open" in body: cur["signups_open"] = bool(body["signups_open"])
    if "hide_test_accounts" in body: cur["hide_test_accounts"] = bool(body["hide_test_accounts"])
    if body.get("new_clinic_plan") in PRODUCTS + ("none",): cur["new_clinic_plan"] = body["new_clinic_plan"]
    if body.get("session_hours") in (1, 4, 8, 12, 24): cur["session_hours"] = body["session_hours"]
    if body.get("inactive_after_days") in (14, 30, 60, 90): cur["inactive_after_days"] = body["inactive_after_days"]
    if body.get("start_page") in ("overview", "orgs", "accounts", "plans"): cur["start_page"] = body["start_page"]
    if "compact" in body: cur["compact"] = bool(body["compact"])
    if "clinic_custom_color" in body: cur["clinic_custom_color"] = bool(body["clinic_custom_color"])
    pal = body.get("clinic_palette")
    if isinstance(pal, list) and 0 < len(pal) <= 120 and all(_is_hex(c) for c in pal):
        cur["clinic_palette"] = list(dict.fromkeys([BRAND_DEFAULT] + [c.lower() for c in pal]))   # Althais Blue is always offered
    if _is_hex(body.get("brand_color")): cur["brand_color"] = body["brand_color"].lower()
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == ADMIN_SETTINGS_KEY, OrgSettings.category == "admin_prefs"))
    if row:
        row.data = _json.dumps(cur)
    else:
        db.add(OrgSettings(org_key=ADMIN_SETTINGS_KEY, category="admin_prefs", data=_json.dumps(cur)))
    db.commit()
    # Only the settings with real business consequence get logged - skip
    # cosmetic ones (theme, brand color, compact rows) as noise.
    if "signups_open" in body:
        log_admin_action(db, "admin_setting_changed", target="signups_open",
                          detail=f"New sign-ups {'opened' if cur['signups_open'] else 'closed'}")
    if "new_clinic_plan" in body:
        log_admin_action(db, "admin_setting_changed", target="new_clinic_plan",
                          detail=f"Default plan for new clinics set to {cur['new_clinic_plan']}")
    return cur


@router.get("/api/admin/audit-log")
def admin_audit_log(db: Session = Depends(get_db), _: bool = Depends(require_admin), limit: int = 100):
    """Most recent consequential admin actions, newest first."""
    limit = max(1, min(limit, 500))
    rows = db.scalars(
        select(AdminAuditLog).order_by(AdminAuditLog.created_at.desc()).limit(limit)
    ).all()
    return [{
        "id": r.id, "actor_email": r.actor_email, "action": r.action,
        "target": r.target, "detail": r.detail,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in rows]


def _csv_response(filename: str, header: list, rows: list) -> "StreamingResponse":
    import csv, io
    from fastapi.responses import StreamingResponse
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/admin/export/accounts.csv")
def admin_export_accounts_csv(db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    users = db.scalars(select(User).order_by(User.created_at.desc())).all()
    rows = [[
        u.email, u.full_name or "", u.organization or "", u.role or "admin",
        "yes" if bool(getattr(u, "active", 1)) else "no",
        u.login_count or 0, u.claims_submitted or 0,
        u.last_login.isoformat() if u.last_login else "",
        u.created_at.isoformat() if u.created_at else "",
    ] for u in users]
    return _csv_response(
        "althais_accounts.csv",
        ["email", "full_name", "organization", "role", "active", "login_count", "claims_submitted", "last_login", "created_at"],
        rows,
    )


@router.get("/api/admin/export/orgs.csv")
def admin_export_orgs_csv(db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    orgs = {}
    for u in db.scalars(select(User).order_by(User.created_at)).all():
        key = _doc_org_key(u)
        o = orgs.setdefault(key, {"org_key": key, "name": (u.organization or "").strip() or f"{u.email} (no organization)", "users": [], "sample": u})
        o["users"].append(u.email)
    rows = []
    for o in orgs.values():
        products = sorted(clinic_products(o["sample"], db))
        rows.append([
            o["org_key"], o["name"], len(o["users"]), ", ".join(o["users"]),
            "suite" if "suite" in products else ", ".join(products) or "none",
            "yes" if org_althea(o["sample"], db) else "no",
            "yes" if org_manager(o["sample"], db) else "no",
            org_practice(o["sample"], db),
        ])
    rows.sort(key=lambda r: r[1].lower())
    return _csv_response(
        "althais_organizations.csv",
        ["org_key", "name", "user_count", "users", "products", "althea", "manager", "practice"],
        rows,
    )


@router.get("/api/branding/palette")
def branding_palette(user: User = Depends(require_user), db: Session = Depends(get_db)):
    """The brand colors this clinic can choose from, set by Althais in the admin console."""
    prefs = admin_settings(db)
    return {"colors": prefs["clinic_palette"], "custom": prefs["clinic_custom_color"]}


def _check_brand_color(body: dict, db: Session):
    """Branding saves: when clinics can't pick their own color, only the offered ones (or Althais Blue) are allowed."""
    color = str(body.get("color") or "").lower()
    if not _is_hex(color):
        return "That isn’t a valid color."
    prefs = admin_settings(db)
    if not prefs["clinic_custom_color"] and color != BRAND_DEFAULT and color not in prefs["clinic_palette"]:
        return "That color isn’t one of the options Althais offers right now."
    return None


@router.get("/api/admin/org-members")
def admin_org_members(org_key: str, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Everyone in one clinic, for the founders' console: role (Admin = the clinic's manager), status, tools, switched-off areas."""
    members = [u for u in db.scalars(select(User).order_by(User.created_at)).all() if _doc_org_key(u) == org_key]
    return {"org_key": org_key,
            "areas": {k: v[0] for k, v in AREAS.items()},
            "members": [{"id": u.id, "email": u.email, "full_name": u.full_name or "", "role": u.role or "admin",
                         "provider_name": u.provider_name or "", "active": bool(getattr(u, "active", 1)),
                         "tools": sorted(member_tools(u)), "blocked": sorted(member_blocked(u)),
                         "login_count": u.login_count or 0, "claims_submitted": u.claims_submitted or 0,
                         "mfa": bool(getattr(u, "mfa_enabled", 0)), "locked": __import__("security").locked(u),
                         "last_login": u.last_login.isoformat() if u.last_login else None,
                         "created_at": u.created_at.isoformat() if u.created_at else None} for u in members],
            "startDate": _clinic_start(db, org_key, members)}


@router.get("/api/admin/orgs")
def admin_orgs(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Every organization (grouped the same way their records are), its people, and which Althais products it has."""
    orgs = {}
    for u in db.scalars(select(User).order_by(User.created_at)).all():
        key = _doc_org_key(u)
        o = orgs.setdefault(key, {"org_key": key, "name": (u.organization or "").strip() or f"{u.email} (no organization)", "users": [], "sample": u})
        o["users"].append(u.email)
    out = []
    for o in orgs.values():
        row, _doc = _load_doc(o["sample"], db, ENTITLEMENTS_CATEGORY)
        billing_row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == o["org_key"], OrgSettings.category == BILLING_INFO_CATEGORY))
        mrr = 0
        if billing_row:
            try:
                mrr = float(_json.loads(billing_row.data or "{}").get("mrr") or 0)
            except Exception:
                mrr = 0
        out.append({"org_key": o["org_key"], "name": o["name"], "users": o["users"],
                    "products": sorted(clinic_products(o["sample"], db)), "althea": org_althea(o["sample"], db), "manager": org_manager(o["sample"], db), "practice": org_practice(o["sample"], db), "test_clinic": org_test_clinic(o["sample"], db), "custom": bool(row),
                    "mrr": mrr, "startDate": _clinic_start(db, o["org_key"])})
    # clinics added in this console that nobody has joined yet
    for row in db.scalars(select(OrgSettings).where(OrgSettings.category == ENTITLEMENTS_CATEGORY)):
        data = _json.loads(row.data or "{}")
        if row.org_key in orgs or not data.get("createdInAdmin"):
            continue
        billing_row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == row.org_key, OrgSettings.category == BILLING_INFO_CATEGORY))
        mrr = float(_json.loads(billing_row.data or "{}").get("mrr") or 0) if billing_row else 0
        products = sorted(p for p in data.get("products") or [] if p in PRODUCTS)
        out.append({"org_key": row.org_key, "name": row.org_key, "users": [], "products": products,
                    "althea": data["althea"] if isinstance(data.get("althea"), bool) else "suite" in products,
                    "manager": data.get("manager") is not False, "practice": data.get("practice") if data.get("practice") in PRACTICES else "medical", "test_clinic": bool(data.get("test_clinic")),
                    "custom": True, "mrr": mrr, "createdInAdmin": True,
                    "createdAt": data.get("createdAt", ""), "startDate": _clinic_start(db, row.org_key, [])})
    return sorted(out, key=lambda o: o["name"].lower())


CLINIC_INFO_CATEGORY = "clinic_info"   # admin-entered facts about a clinic (its start date), kept apart from its plan


def _clinic_start(db: Session, org_key: str, members=None) -> str:
    """The start date an admin set, else when the clinic's first account was created (or when it was added here)."""
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == org_key, OrgSettings.category == CLINIC_INFO_CATEGORY))
    if row and _json.loads(row.data or "{}").get("startDate"):
        return _json.loads(row.data)["startDate"]
    members = members if members is not None else [u for u in db.scalars(select(User)) if _doc_org_key(u) == org_key]
    dates = [u.created_at for u in members if u.created_at]
    if dates:
        return min(dates).date().isoformat()
    ent = db.scalar(select(OrgSettings).where(OrgSettings.org_key == org_key, OrgSettings.category == ENTITLEMENTS_CATEGORY))
    created = _json.loads(ent.data or "{}").get("createdAt", "") if ent else ""
    return created[:10]


def _clinic_exists(db: Session, org_key: str) -> bool:
    return any(_doc_org_key(u) == org_key for u in db.scalars(select(User))) or bool(
        db.scalar(select(OrgSettings).where(OrgSettings.org_key == org_key, OrgSettings.category == ENTITLEMENTS_CATEGORY)))


@router.put("/api/admin/clinics/{org_key}/start-date")
async def admin_clinic_start(org_key: str, request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """The clinic's start date, as shown in the console. It doesn't change anyone's account dates."""
    if not _clinic_exists(db, org_key):
        return JSONResponse({"error": "Not found."}, status_code=404)
    raw = str((await request.json()).get("date") or "")[:10]
    try:
        d = dt.date.fromisoformat(raw)
    except ValueError:
        return JSONResponse({"error": "Choose a date."}, status_code=400)
    if d > dt.datetime.now(timezone.utc).date() + dt.timedelta(days=366):
        return JSONResponse({"error": "That's more than a year away."}, status_code=400)
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == org_key, OrgSettings.category == CLINIC_INFO_CATEGORY))
    data = _json.loads(row.data or "{}") if row else {}
    data["startDate"] = d.isoformat()
    if row:
        row.data = _json.dumps(data)
    else:
        db.add(OrgSettings(org_key=org_key, category=CLINIC_INFO_CATEGORY, data=_json.dumps(data)))
    db.commit()
    log_admin_action(db, "clinic_start_date", target=org_key, detail=f"{org_key}: start date set to {d.isoformat()}")
    return {"ok": True, "startDate": d.isoformat()}


@router.put("/api/admin/clinics/{org_key}/name")
async def admin_rename_clinic(org_key: str, request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Rename a clinic. Its name is also its key, so every table that stores it is updated in one transaction."""
    import re as _re
    from sqlalchemy import inspect as _inspect
    if org_key.startswith("user:") or not _clinic_exists(db, org_key):
        return JSONResponse({"error": "Not found."}, status_code=404)
    name = _re.sub(r"\s+", " ", str((await request.json()).get("name") or "")).strip()
    if len(name) < 2 or len(name) > 120 or name.startswith("user:"):
        return JSONResponse({"error": "Enter the clinic's name (2 to 120 characters)."}, status_code=400)
    if name == org_key:
        return {"ok": True, "org_key": name}
    if name.lower() != org_key.lower() and name.lower() in _clinic_names(db):
        return JSONResponse({"error": "A clinic with that name is already in Althais."}, status_code=409)
    import clinic_data
    from clinic_program import observation
    clinic_data.pin(db, org_key)
    if observation.current(db, org_key) is not None:         # staff's add-ons are enrolled under the clinic's name
        return JSONResponse({"error": "This clinic is being watched, and its staff's add-ons are tied to its name. End its observation period first, then rename it."}, status_code=409)
    try:
        tables = _org_key_tables(db)                         # looked up before anything is locked
        if db.bind.dialect.name == "postgresql":
            db.execute(text("SET LOCAL lock_timeout = '8s'"))
        forced = [r[0] for r in db.execute(text("SELECT relname FROM pg_class WHERE relforcerowsecurity"))] if db.bind.dialect.name == "postgresql" else []
        for t in forced:                                     # a row can't move between clinics under row-level security: lifted inside this transaction only
            db.execute(text(f'ALTER TABLE "{t}" NO FORCE ROW LEVEL SECURITY'))
        for table in tables:
            db.execute(text(f'UPDATE "{table}" SET org_key = :new WHERE org_key = :old'), {"new": name, "old": org_key})
        for u in db.scalars(select(User)):
            if (u.organization or "").strip() == org_key:
                u.organization = name
        db.flush()
        for t in forced:
            db.execute(text(f'ALTER TABLE "{t}" FORCE ROW LEVEL SECURITY'))
        import agent_loop
        clinic_data.pin(db, name)
        agent_loop.resign_after_rename(db, name, org_key)
        db.commit()
    except Exception:
        db.rollback()
        return JSONResponse({"error": "Could not rename the clinic. Nothing was changed."}, status_code=500)
    log_admin_action(db, "clinic_renamed", target=name, detail=f"Renamed {org_key} to {name}")
    return {"ok": True, "org_key": name}


@router.post("/api/admin/clinics/{org_key}/members")
async def admin_add_members(org_key: str, request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Add people to a clinic. Each gets an account in it with the chosen role and an email with a temporary password."""
    import html as _h
    import re as _re
    if not _clinic_exists(db, org_key):
        return JSONResponse({"error": "Not found."}, status_code=404)
    people = (await request.json()).get("members")
    if not isinstance(people, list) or not people:
        return JSONResponse({"error": "Add at least one person."}, status_code=400)
    results = []
    for m in people[:50]:
        name = str(m.get("name") or "").strip()[:120]
        email = str(m.get("email") or "").strip().lower()[:255]
        role = m.get("role") if m.get("role") in ROLE_LEVELS else "provider"
        who = name or email or "A row"
        if not name or not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            results.append({"ok": False, "name": who, "error": "Needs a name and a valid email."})
            continue
        if db.scalar(select(User).where(User.email == email)):
            results.append({"ok": False, "name": who, "error": "Someone already has an Althais account with that email."})
            continue
        temp = secrets.token_urlsafe(9)
        u = User(email=email, password_hash=hash_password(temp), full_name=name, organization=org_key, role=role,
                 provider_name=(str(m.get("providerName") or "").strip()[:120] or (name if role == "provider" else "")),
                 email_verified=0, active=1, onboarding_complete=1)
        db.add(u)
        db.commit()
        emailed = send_email(email, f"You've been added to {org_key} on Althais", _email_html(
            f"Welcome to {_h.escape(org_key)} on Althais",
            f"Hi {_h.escape(name)}, you've been added to <strong>{_h.escape(org_key)}</strong> on Althais as a "
            f"<strong>{ROLE_LABELS.get(role, role)}</strong>.<br><br>Your temporary password is: "
            f"<strong style='font-family:monospace'>{temp}</strong><br><br>Sign in and change it right away.",
            f"{APP_URL}/login", "Sign in to Althais"))
        r = {"ok": True, "name": name, "email": email, "role": role, "id": u.id, "emailed": emailed}
        if not emailed:
            r["tempPassword"] = temp     # email isn't configured: shown once so the admin can pass it on
        results.append(r)
    added = [r["email"] for r in results if r["ok"]]
    if added:
        log_admin_action(db, "clinic_members_added", target=org_key, detail=f"Added {len(added)} to {org_key}: {', '.join(added)}")
    return {"ok": bool(added), "results": results}


def _clinic_names(db: Session) -> set:
    names = {(u.organization or "").strip().lower() for u in db.scalars(select(User)) if (u.organization or "").strip()}
    names |= {r.org_key.strip().lower() for r in db.scalars(select(OrgSettings).where(OrgSettings.category == ENTITLEMENTS_CATEGORY))}
    return names


@router.post("/api/admin/clinics")
async def admin_add_clinic(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Add a clinic by name with the tools it bought. It shows in Organizations & Access right away; its people join it later."""
    import re as _re
    body = await request.json()
    name = _re.sub(r"\s+", " ", str(body.get("name") or "")).strip()
    products = body.get("products") if isinstance(body.get("products"), list) else []
    althea = body.get("althea") if isinstance(body.get("althea"), bool) else None
    practice = body.get("practice") or "medical"
    if practice not in PRACTICES:
        return JSONResponse({"error": "Practice type must be medical or dental."}, status_code=400)
    if len(name) < 2 or len(name) > 120:
        return JSONResponse({"error": "Enter the clinic's name (2 to 120 characters)."}, status_code=400)
    if name.lower() in _clinic_names(db):
        return JSONResponse({"error": "A clinic with that name is already in Althais."}, status_code=409)
    if not products or any(p not in PRODUCTS for p in products):
        return JSONResponse({"error": "Choose at least one tool."}, status_code=400)
    chosen = ["suite"] if "suite" in products else sorted(set(products))
    data = {"rev": 0, "products": chosen, "manager": True, "practice": practice, "createdInAdmin": True, "createdAt": dt.datetime.now(timezone.utc).isoformat()}
    if althea is not None:
        data["althea"] = althea
    db.add(OrgSettings(org_key=name, category=ENTITLEMENTS_CATEGORY, data=_json.dumps(data)))
    db.commit()
    log_admin_action(db, "clinic_added", target=name, detail=f"Added {name} ({practice}): " + ("the full suite" if "suite" in chosen else ", ".join(chosen)))
    return {"ok": True, "org_key": name}


def _org_key_tables(db: Session) -> list:
    """Every table that stores a clinic by its key (the admin log keeps its history as written)."""
    from sqlalchemy import inspect as _inspect
    insp = _inspect(engine)
    return [t for t in insp.get_table_names() if t != "admin_audit_log" and any(c["name"] == "org_key" for c in insp.get_columns(t))]


@router.delete("/api/admin/clinics/{org_key}")
async def admin_remove_clinic(org_key: str, request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Permanently delete a clinic: its accounts, their activity, its staff, billing and settings. Type its name to confirm."""
    from staff_onboarding import OrgMembership
    if org_key.startswith("user:") or not _clinic_exists(db, org_key):
        return JSONResponse({"error": "Not found."}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if str((body or {}).get("confirm") or "").strip() != org_key:
        return JSONResponse({"error": "Type the clinic's name exactly to confirm."}, status_code=400)
    members = [u for u in db.scalars(select(User)) if _doc_org_key(u) == org_key]
    # staff who joined only through this clinic (no organization of their own, no other clinic) go with it too
    for m in db.scalars(select(OrgMembership).where(OrgMembership.org_key == org_key)):
        u = db.get(User, m.user_id)
        if u and u not in members and not (u.organization or "").strip() and not db.scalar(
                select(OrgMembership.id).where(OrgMembership.user_id == u.id, OrgMembership.org_key != org_key)):
            members.append(u)
    import clinic_data
    import json as _json
    keys = clinic_data.keys_for(db, org_key)      # its name, and the claim store's key (org_<name>) unless another clinic shares it
    before = clinic_data.counts(db, org_key)
    try:
        ids = [u.id for u in members]
        if ids:
            from security import UserSession
            for model in (UserActivity, PasswordResetToken, EmailVerificationToken, OrgMembership, UserSession):
                db.query(model).filter(model.user_id.in_(ids)).delete(synchronize_session=False)
        db.execute(text("DELETE FROM staff_files WHERE document_id IN (SELECT id FROM staff_documents WHERE org_key = :k)"), {"k": org_key})
        for k in keys:
            clinic_data.pin(db, k)               # row-level security hides a clinic's rows from any session not pinned to it
            for table in _org_key_tables(db):
                db.execute(text(f'DELETE FROM "{table}" WHERE org_key = :k'), {"k": k})
        for u in members:
            db.delete(u)
        db.flush()
        left = {t: n for t, n in clinic_data.counts(db, org_key).items() if t not in ("access_log",)}
        if left:                                 # never certify a deletion that didn't happen
            raise RuntimeError("rows left: " + ", ".join(sorted(left)))
        db.commit()
    except Exception:
        db.rollback()
        return JSONResponse({"error": "Could not delete the clinic. Nothing was changed."}, status_code=500)
    cert = clinic_data.certificate(org_key, before, len(members), dt.datetime.utcnow())
    log_admin_action(db, "clinic_deleted", target=org_key,
                     detail=f"Deleted {org_key} and {len(members)} account{'' if len(members) == 1 else 's'}: " + (", ".join(u.email for u in members) or "none")
                     + " CERTIFICATE " + _json.dumps(cert))
    row = db.scalar(select(AdminAuditLog).where(AdminAuditLog.action == "clinic_deleted", AdminAuditLog.target == org_key).order_by(AdminAuditLog.id.desc()))
    return {"ok": True, "deletedAccounts": len(members), "certificate": cert,
            "certificateUrl": f"/admin/deletion-certificate/{row.id}" if row else ""}


@router.put("/api/admin/users/{user_id}/email")
async def admin_change_email(user_id: int, request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Change someone's login email. Their clinic's staff record follows, old reset links stop working, and both addresses are told."""
    import html as _h
    import re as _re
    import staff_onboarding as _so
    user = db.get(User, user_id)
    if not user:
        return JSONResponse({"error": "Not found."}, status_code=404)
    email = str((await request.json()).get("email") or "").strip().lower()[:255]
    if not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return JSONResponse({"error": "Enter a valid email address."}, status_code=400)
    old = user.email
    if email == old:
        return {"ok": True, "email": email}
    if db.scalar(select(User).where(User.email == email, User.id != user.id)):
        return JSONResponse({"error": "Someone already has an Althais account with that email."}, status_code=409)
    orgs = {r.org_key for r in db.scalars(select(_so.OrgMembership).where(_so.OrgMembership.user_id == user.id))}
    if (user.organization or "").strip():
        orgs.add(user.organization.strip())
    try:
        if not (user.organization or "").strip():   # a solo account's settings are keyed by its email
            for table in _org_key_tables(db):
                db.execute(text(f'UPDATE "{table}" SET org_key = :new WHERE org_key = :old'), {"new": f"user:{email}", "old": f"user:{old}"})
        user.email, user.email_verified = email, 0
        db.query(PasswordResetToken).filter(PasswordResetToken.user_id == user.id).delete(synchronize_session=False)
        db.query(EmailVerificationToken).filter(EmailVerificationToken.user_id == user.id).delete(synchronize_session=False)
        db.commit()
        for key in orgs:
            row, doc = _so.load_staff(db, key)
            hit = [p for p in doc.get("people", []) if p.get("userId") == user.id]
            for p in hit:
                p["email"] = email
            if hit and row:
                _so.save_staff(db, key, row, doc)
    except Exception:
        db.rollback()
        return JSONResponse({"error": "Could not change the email. Nothing was changed."}, status_code=500)
    body = (f"The email you sign in to Althais with was changed from <strong>{_h.escape(old)}</strong> to "
            f"<strong>{_h.escape(email)}</strong> by the Althais team. Your password is the same.<br><br>"
            "If you didn't expect this, reply to this email.")
    send_email(email, "Your Althais sign-in email changed", _email_html("Your sign-in email changed", body, f"{APP_URL}/login", "Sign in to Althais"))
    send_email(old, "Your Althais sign-in email changed", _email_html("Your sign-in email changed", body, f"{APP_URL}/login", "Sign in to Althais"))
    log_admin_action(db, "account_email_changed", target=email, detail=f"Changed {old} to {email} ({user.organization or 'no organization'})")
    return {"ok": True, "email": email}


@router.put("/api/admin/orgs/mrr")
async def admin_set_org_mrr(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """
    Record the actual signed contract value for a clinic, in dollars per
    month, entered by an admin, not computed or guessed. Nothing in the
    product tracks real billing yet, so this is deliberately just a number
    you type in after a deal closes, kept separate from entitlements so
    changing a clinic's plan never silently touches its contract value.
    """
    body = await request.json()
    key = str(body.get("org_key") or "")
    try:
        mrr = float(body.get("mrr") or 0)
    except (TypeError, ValueError):
        return JSONResponse({"error": "mrr must be a number."}, status_code=400)
    if not key or mrr < 0:
        return JSONResponse({"error": "Send an org_key and a non-negative mrr."}, status_code=400)
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == key, OrgSettings.category == BILLING_INFO_CATEGORY))
    if row:
        row.data = _json.dumps({"mrr": mrr})
    else:
        db.add(OrgSettings(org_key=key, category=BILLING_INFO_CATEGORY, data=_json.dumps({"mrr": mrr})))
    db.commit()
    log_admin_action(db, "org_mrr_changed", target=key, detail=f"{key}: MRR set to ${mrr:,.2f}")
    return {"ok": True, "org_key": key, "mrr": mrr}


@router.post("/api/admin/orgs/products")
async def admin_set_org_products(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Set which products an organization has, and whether Althea is on. Choosing the full suite clears the single
    tools (it includes them). Althea is separate: it can be on or off with any plan."""
    body = await request.json()
    key, products = str(body.get("org_key") or ""), body.get("products")
    althea, manager = body.get("althea"), body.get("manager")
    if any(v is not None and not isinstance(v, bool) for v in (althea, manager)):
        return JSONResponse({"error": "althea and manager must be true or false."}, status_code=400)
    if not key or not isinstance(products, list) or any(p not in PRODUCTS for p in products):
        return JSONResponse({"error": "Send an org_key and a list of products from: " + ", ".join(PRODUCTS)}, status_code=400)
    chosen = ["suite"] if "suite" in products else sorted(set(products))
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == key, OrgSettings.category == ENTITLEMENTS_CATEGORY))
    data = {"rev": 0, "products": chosen, "updatedAt": dt.datetime.now(timezone.utc).isoformat()}
    if althea is not None:
        data["althea"] = althea
    if manager is not None:
        data["manager"] = manager
    if row:
        prev = _json.loads(row.data or "{}")
        data["rev"] = (prev.get("rev") or 0) + 1
        for k in ("althea", "manager"):
            if k not in data and isinstance(prev.get(k), bool):
                data[k] = prev[k]   # not sent: keep what it was
        for k in ("createdInAdmin", "createdAt", "demo", "practice", "test_clinic"):
            if k in prev:
                data[k] = prev[k]   # how the clinic was created, so it still lists before anyone joins
        row.data = _json.dumps(data)
    else:
        db.add(OrgSettings(org_key=key, category=ENTITLEMENTS_CATEGORY, data=_json.dumps(data)))
    db.commit()
    plan_desc = "the full suite" if "suite" in chosen else (", ".join(chosen) if chosen else "no access")
    log_admin_action(db, "org_products_changed", target=key,
                      detail=f"{key}: {plan_desc}" + (f", Althea {'on' if data.get('althea') else 'off'}" if althea is not None else "")
                              + (f", Manager {'on' if data.get('manager') else 'off'}" if manager is not None else ""))
    return {"ok": True, "org_key": key, "products": chosen, "althea": data.get("althea", "suite" in chosen), "manager": data.get("manager", True)}


@router.post("/api/admin/orgs/practice")
async def admin_set_org_practice(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Switch a clinic between the medical (ER / urgent care) and dental versions of Althais. Its plan, Althea and
    Manager stay as they are; only what its people see changes (codes, claim form, payer rules, EMR list, sample clinic)."""
    body = await request.json()
    key, practice = str(body.get("org_key") or ""), body.get("practice")
    if not key or practice not in PRACTICES:
        return JSONResponse({"error": "Send an org_key and a practice: medical or dental."}, status_code=400)
    if not _clinic_exists(db, key):
        return JSONResponse({"error": "Not found."}, status_code=404)
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == key, OrgSettings.category == ENTITLEMENTS_CATEGORY))
    if row:
        data = _json.loads(row.data or "{}")
        before = data.get("practice") if data.get("practice") in PRACTICES else "medical"
        data["practice"] = practice
        data["rev"] = (data.get("rev") or 0) + 1
        data["updatedAt"] = dt.datetime.now(timezone.utc).isoformat()
        row.data = _json.dumps(data)
    else:
        # no plan record yet: write one with the plan it has today (the full suite), so nothing else changes
        before = "medical"
        db.add(OrgSettings(org_key=key, category=ENTITLEMENTS_CATEGORY, data=_json.dumps(
            {"rev": 0, "products": ["suite"], "practice": practice, "updatedAt": dt.datetime.now(timezone.utc).isoformat()})))
    db.commit()
    if before != practice:
        log_admin_action(db, "org_practice_changed", target=key, detail=f"{key}: {before} to {practice}")
    return {"ok": True, "org_key": key, "practice": practice}

@router.post("/api/admin/orgs/test-clinic")
async def admin_set_test_clinic(request: Request, db: Session = Depends(get_db), _: bool = Depends(require_admin)):
    """Mark a clinic as a test clinic (two-step login optional for its people) or back to a normal one. For trying the
    product only: a clinic with real patient data must not be a test clinic. Every change is in the admin audit log."""
    body = await request.json()
    key, on = str(body.get("org_key") or ""), body.get("on")
    if not key or not isinstance(on, bool):
        return JSONResponse({"error": "Send an org_key and on: true or false."}, status_code=400)
    if not _clinic_exists(db, key):
        return JSONResponse({"error": "Not found."}, status_code=404)
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == key, OrgSettings.category == ENTITLEMENTS_CATEGORY))
    if row:
        data = _json.loads(row.data or "{}")
        before = bool(data.get("test_clinic"))
        data["test_clinic"] = on
        data["rev"] = (data.get("rev") or 0) + 1
        data["updatedAt"] = dt.datetime.now(timezone.utc).isoformat()
        row.data = _json.dumps(data)
    else:
        before = False
        db.add(OrgSettings(org_key=key, category=ENTITLEMENTS_CATEGORY, data=_json.dumps(
            {"rev": 0, "products": ["suite"], "test_clinic": on, "updatedAt": dt.datetime.now(timezone.utc).isoformat()})))
    db.commit()
    # people with a session open now: no setup screen once it's optional, the setup screen again once it isn't
    import security
    for m in [u for u in db.scalars(select(User)).all() if _doc_org_key(u) == key]:   # clinics and one-person accounts ("user:...")
        db.execute(sa_update(security.UserSession).where(security.UserSession.user_id == m.id, security.UserSession.revoked == 0, security.UserSession.kind == "user")
                   .values(mfa_setup=1 if (security.mfa_required(m, db) and not m.mfa_enabled) else 0))
    db.commit()
    if before != on:
        log_admin_action(db, "org_test_clinic_changed", target=key, detail=f"{key}: test clinic {'on (no two-step login)' if on else 'off'}")
    return {"ok": True, "org_key": key, "test_clinic": on}

# ──────────────────────────────────────────────────────────────────────────
#  Demo request table + route
# ──────────────────────────────────────────────────────────────────────────
class DemoRequest(Base):
    __tablename__ = "demo_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255))
    practice_name: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )

Base.metadata.create_all(engine)   # creates demo_requests if it doesn't exist


@router.post("/api/contact-althais")
async def contact_althais(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """The no-active-plan page's Contact Althais form: saved like a demo request and emailed to the team."""
    import html as _html
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Something went wrong. Please try again."}, status_code=400)
    val = lambda k, n: str(body.get(k) or "").strip()[:n]
    name, email, practice, phone, message = val("full_name", 255), val("email", 255).lower(), val("practice_name", 255), val("phone", 64), val("message", 2000)
    if not name or not practice or "@" not in email:
        return JSONResponse({"error": "Add your name, work email and practice name to continue."}, status_code=400)
    db.add(DemoRequest(full_name=name, email=email, practice_name=practice, phone=phone))
    db.commit()
    e = lambda t: _html.escape(t or "-")
    send_email(
        "kevinqu@althais.com",
        f"Access request: {practice}",
        _email_html(
            "A signed-up clinic wants an Althais plan",
            f"""<strong>Name:</strong> {e(name)}<br><strong>Email:</strong> {e(email)}<br><strong>Practice:</strong> {e(practice)}<br>
            <strong>Phone:</strong> {e(phone)}<br><strong>Account:</strong> {e(user.email)} ({e(user.organization)})<br><br>
            <strong>Message:</strong><br>{e(message).replace(chr(10), "<br>")}<br><br>Turn their tools on in the admin console, then reply to let them know.""",
            f"mailto:{e(email)}", f"Reply to {e(name)}"),
    )
    return {"ok": True}


@router.post("/request-demo")
def request_demo(
    full_name: str = Form(...),
    email: str = Form(...),
    practice_name: str = Form(...),
    phone: str = Form(""),
    job_title: str = Form(""),
    practice_size: str = Form(""),
    emr: str = Form(""),
    interest: str = Form(""),
    message: str = Form(""),
    db: Session = Depends(get_db),
):
    # 1. Save to database (always works even if email fails)
    req = DemoRequest(
        full_name=full_name.strip(),
        email=email.strip().lower(),
        practice_name=practice_name.strip(),
        phone=phone.strip(),
    )
    db.add(req)
    db.commit()

    # 2. Send notification email to Kevin
    send_email(
        "kevinqu@althais.com",
        f"New demo request: {practice_name}",
        _email_html(
            "New demo request",
            f"""
            <strong>Name:</strong> {full_name}<br>
            <strong>Email:</strong> {email}<br>
            <strong>Practice:</strong> {practice_name}<br>
            <strong>Phone:</strong> {phone or '-'}<br>
            <strong>Job title:</strong> {html.escape(job_title[:200]) or '-'}<br>
            <strong>Practice size:</strong> {html.escape(practice_size[:40]) or '-'}<br>
            <strong>EMR:</strong> {html.escape(emr[:80]) or '-'}<br>
            <strong>Most interested in:</strong> {html.escape(interest[:80]) or '-'}<br>
            <strong>Biggest billing headache:</strong> {html.escape(message[:2000]) or '-'}<br><br>
            Reply directly to this email to follow up.
            """,
            f"mailto:{email}",
            f"Reply to {full_name}",
        ),
    )

    # 3. Send confirmation email to the requester
    send_email(
        email,
        "We received your Althais demo request",
        _email_html(
            "Thanks for your interest in Althais",
            f"Hi {full_name}, we received your demo request for <strong>{practice_name}</strong>. Someone from our team will reach out within 1 business day to schedule your demo.",
            "https://althais.com",
            "Visit Althais",
        ),
    )

    return JSONResponse({"ok": True})


class PilotRequest(Base):
    """Sign-ups from the public "Join the Pilot" page. Kept separate from
    demo_requests so the existing demo flow and its table are untouched."""
    __tablename__ = "pilot_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255))
    practice_name: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )

Base.metadata.create_all(engine)   # creates pilot_requests if it doesn't exist


@router.post("/request-pilot")
def request_pilot(
    full_name: str = Form(...),
    email: str = Form(...),
    practice_name: str = Form(...),
    phone: str = Form(""),
    db: Session = Depends(get_db),
):
    import html as _html
    full_name, email = full_name.strip()[:255], email.strip().lower()[:255]
    practice_name, phone = practice_name.strip()[:255], phone.strip()[:64]
    if not full_name or not practice_name or "@" not in email or "." not in email.split("@")[-1]:
        return JSONResponse({"ok": False, "error": "Please check your name, email and practice name."}, status_code=400)

    # 1. Save to database (always works even if email fails)
    db.add(PilotRequest(full_name=full_name, email=email, practice_name=practice_name, phone=phone))
    db.commit()

    # Values go into HTML emails, so escape them first.
    n, e, pr, ph = (_html.escape(v) for v in (full_name, email, practice_name, phone))

    # 2. Notify the team
    send_email(
        "kevinqu@althais.com",
        f"New pilot request: {practice_name}",
        _email_html(
            "New pilot request",
            f"""
            <strong>Name:</strong> {n}<br>
            <strong>Email:</strong> {e}<br>
            <strong>Practice:</strong> {pr}<br>
            <strong>Phone:</strong> {ph or '-'}<br><br>
            Reply directly to this email to follow up.
            """,
            f"mailto:{e}",
            f"Reply to {n}",
        ),
    )

    # 3. Confirm to the requester
    send_email(
        email,
        "We received your request to join Althais",
        _email_html(
            "Thanks for your interest in Althais",
            f"Hi {n}, we received your request to join Althais for <strong>{pr}</strong>. Someone from our team will reach out within 1 business day.",
            "https://althais.com",
            "Visit Althais",
        ),
    )

    return JSONResponse({"ok": True})


class NewsletterSubscriber(Base):
    __tablename__ = "newsletter_subscribers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime, default=lambda: dt.datetime.now(timezone.utc)
    )

Base.metadata.create_all(engine)   # creates newsletter_subscribers if it doesn't exist


@router.post("/api/newsletter-signup")
def newsletter_signup(email: str = Form(...), db: Session = Depends(get_db)):
    clean_email = email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        return JSONResponse({"ok": False, "error": "Enter a valid email address."}, status_code=400)

    existing = db.execute(
        select(NewsletterSubscriber).where(NewsletterSubscriber.email == clean_email)
    ).scalar_one_or_none()
    if not existing:
        db.add(NewsletterSubscriber(email=clean_email))
        db.commit()

    return JSONResponse({"ok": True})
