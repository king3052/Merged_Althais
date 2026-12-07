"""Integration engine: one interface for every kind of source, and read-only by construction.

A connector only ever reads. It has no method that writes back to a source, `access` is always "read", and the
database connector opens its connection read-only and builds its own SELECTs. A connector that writes needs the
Agent engine's approval flow (Phase 2), which doesn't exist yet, so none can be made.

Two ways records arrive:
    pull   fetch(cursor) -> Batch       csv, rest, database
    push   accept(rows)  -> Batch       webhook (HMAC-signed), extension (a signed-in person's browser extension)

Incremental sync: every pulled table names a cursor field (an updated-at timestamp or an increasing id). fetch()
returns rows past the cursor and the new cursor; ingest.py stores it after a successful run, and its record hashes make
a repeated row a no-op either way.

Honesty rules (as emr_connect.py): a connector with no real system behind it says simulated=True, and the UI shows it.
Nothing is shown as connected unless it is.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

MAX_ROWS = 50_000                      # per table per sync
MAX_CSV_BYTES = 25 * 1024 * 1024
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


class ConnectorError(Exception):
    pass


@dataclass
class Batch:
    rows: List[dict]                   # each row has "_table": which source table it came from
    cursor: str = ""                   # the position after this batch ("" = unchanged)
    notes: List[str] = field(default_factory=list)


ENV_PREFIX = "OPS_"          # connectors may only read environment variables named OPS_*: never Althais's own secrets


def _env(name: str, what: str) -> str:
    """The value of a connector's environment variable. A clinic admin chooses the name, so it must be one set aside for
    connectors: otherwise a REST connector pointed at their own server would be sent Althais's API keys."""
    name = str(name or "").strip()
    if not name.startswith(ENV_PREFIX) or not name.replace("_", "").isalnum():
        raise ConnectorError(f"The {what} must be in an environment variable whose name starts with {ENV_PREFIX} (e.g. {ENV_PREFIX}ACME_TOKEN).")
    return os.environ.get(name, "")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):            # a redirect could carry the token to another host, or reach http:// inside Google Cloud
        raise ConnectorError("The API answered with a redirect. Connect its final https:// address instead.")


_OPENER = urllib.request.build_opener(_NoRedirect)


def _max_cursor(cur: str, val) -> str:
    v = "" if val is None else str(val)
    if not v:
        return cur
    if not cur:
        return v
    # numbers compare as numbers, everything else (ISO timestamps) as text
    try:
        return v if float(v) > float(cur) else cur
    except ValueError:
        return v if v > cur else cur


def _after(val, cursor: str) -> bool:
    if not cursor:
        return True
    return _max_cursor(cursor, val) != cursor


class Connector:
    kind = ""
    access = "read"
    push = False
    simulated = False

    def __init__(self, config: dict):
        self.config = config or {}

    def describe(self) -> dict:
        return {"kind": self.kind, "access": self.access, "push": self.push, "simulated": self.simulated}

    def fetch(self, cursor: str) -> Batch:
        raise ConnectorError(f"A {self.kind} connector receives records; it doesn't fetch them.")

    def accept(self, rows: List[dict]) -> Batch:
        raise ConnectorError(f"A {self.kind} connector fetches records; it doesn't receive them.")

    def check(self) -> dict:
        """A quick reachability check without reading data: {"ok": bool, "text": str}."""
        return {"ok": True, "text": "Nothing to reach: records come with the connector."}


def _cursor_tables(config: dict) -> Dict[str, str]:
    return {t: (config.get("cursor_fields") or {}).get(t, "") for t in (config.get("tables") or {})}


class CsvConnector(Connector):
    """CSV exports (one or more tables). config: {"tables": {name: csv_text}, "cursor_fields": {name: column}}"""
    kind = "csv"

    def fetch(self, cursor: str) -> Batch:
        tables = self.config.get("tables") or {}
        if not tables:
            raise ConnectorError("No CSV files were added to this connector.")
        cursors = json.loads(cursor) if cursor.startswith("{") else {}
        rows, new = [], dict(cursors)
        for name, body in tables.items():
            if len(body.encode()) > MAX_CSV_BYTES:
                raise ConnectorError(f"{name}: the file is over 25 MB; split it.")
            cf = _cursor_tables(self.config).get(name, "")
            reader = csv.DictReader(io.StringIO(body.lstrip("﻿")))
            for i, r in enumerate(reader):
                if i >= MAX_ROWS:
                    break
                r = {(k or "").strip(): (v or "").strip() for k, v in r.items() if k}
                if cf and not _after(r.get(cf), cursors.get(name, "")):
                    continue
                if cf:
                    new[name] = _max_cursor(new.get(name, ""), r.get(cf))
                rows.append({**r, "_table": name})
        return Batch(rows=rows, cursor=json.dumps(new, sort_keys=True) if new else "")


class RestConnector(Connector):
    """A JSON REST API, read with GET only. config:
        {"base_url": "https://...", "endpoints": {table: "/path"}, "cursor_fields": {table: field}, "cursor_param": "since",
         "token_env": "NAME_OF_ENV_VAR"}            # the token itself never goes in config: secrets stay in the environment
    With {"simulated": true, "fixtures": {table: [rows]}} it serves the fixtures instead and says so (a demo stand-in).
    """
    kind = "rest"

    def __init__(self, config: dict, http_get: Optional[Callable[[str, dict], object]] = None):
        super().__init__(config)
        self.simulated = bool(self.config.get("simulated"))
        self._get = http_get or self._urllib_get

    @staticmethod
    def _urllib_get(url: str, headers: dict):
        if not url.lower().startswith("https://"):
            raise ConnectorError("Only https:// APIs can be connected.")
        req = urllib.request.Request(url, headers=headers, method="GET")
        with _OPENER.open(req, timeout=20) as r:                # noqa: S310 (scheme checked above; no redirects)
            return json.loads(r.read(10 * 1024 * 1024).decode())

    def _headers(self) -> dict:
        h = {"Accept": "application/json", "User-Agent": "althais-opsintel"}
        env = self.config.get("token_env")
        if env:
            tok = _env(env, "API token")
            if not tok:
                raise ConnectorError(f"The API token isn't set: add {env} to the server's environment.")
            h["Authorization"] = "Bearer " + tok
        return h

    def fetch(self, cursor: str) -> Batch:
        cursors = json.loads(cursor) if cursor.startswith("{") else {}
        new, rows = dict(cursors), []
        cfs = self.config.get("cursor_fields") or {}
        if self.simulated:
            sources = {t: list(v) for t, v in (self.config.get("fixtures") or {}).items()}
        else:
            base = (self.config.get("base_url") or "").rstrip("/")
            if not base:
                raise ConnectorError("No API address set.")
            sources = {}
            for t, path in (self.config.get("endpoints") or {}).items():
                q = {}
                if cfs.get(t) and cursors.get(t):
                    q[self.config.get("cursor_param") or "since"] = cursors[t]
                url = base + "/" + str(path).lstrip("/") + ("?" + urllib.parse.urlencode(q) if q else "")
                data = self._get(url, self._headers())
                sources[t] = data if isinstance(data, list) else (data or {}).get("data") or (data or {}).get("items") or []
        for t, items in sources.items():
            cf = cfs.get(t, "")
            for r in items[:MAX_ROWS]:
                if not isinstance(r, dict):
                    continue
                if cf and not _after(r.get(cf), cursors.get(t, "")):
                    continue
                if cf:
                    new[t] = _max_cursor(new.get(t, ""), r.get(cf))
                rows.append({**{k: v for k, v in r.items()}, "_table": t})
        return Batch(rows=rows, cursor=json.dumps(new, sort_keys=True) if new else "",
                     notes=["Simulated API: fixtures, not a live system."] if self.simulated else [])

    def check(self) -> dict:
        if self.simulated:
            return {"ok": True, "text": "Simulated: serves fixtures, no live system."}
        if not (self.config.get("base_url") or "").lower().startswith("https://"):
            return {"ok": False, "text": "Set an https:// API address."}
        env = self.config.get("token_env")
        if env and not os.environ.get(env):
            return {"ok": False, "text": f"{env} isn't set in the server's environment."}
        return {"ok": True, "text": "Configured. Run a sync to test the connection."}


class DatabaseConnector(Connector):
    """A read-only connection to a source database. config:
        {"url_env": "NAME_OF_ENV_VAR", "tables": {table: [columns]}, "cursor_fields": {table: column}}
    The connection string lives in the environment, never in config. Queries are built here from validated identifiers
    (no SQL is accepted from outside), the session is put in read-only mode, and the app's own database is refused, so
    this can't become a way to read another clinic's rows.
    """
    kind = "database"

    def __init__(self, config: dict, url: Optional[str] = None):
        super().__init__(config)
        self._url = url

    def _resolve_url(self) -> str:
        url = self._url or (_env(self.config.get("url_env"), "connection string") if self.config.get("url_env") else "")
        if not url:
            raise ConnectorError(f"The connection string isn't set: add {self.config.get('url_env') or 'its variable'} to the environment.")
        own = os.environ.get("DATABASE_URL", "sqlite:///./althais.db")
        if _same_db(url, own):
            raise ConnectorError("That is Althais's own database. Connect the source system's database instead.")
        return url

    def _engine(self):
        from sqlalchemy import create_engine, event
        url = self._resolve_url()
        if url.startswith("sqlite:///"):
            path = url[len("sqlite:///"):]
            eng = create_engine(f"sqlite:///file:{path}?mode=ro&uri=true")
        else:
            eng = create_engine(url, pool_pre_ping=True)

            @event.listens_for(eng, "connect")
            def _ro(dbapi_conn, _):                 # Postgres/MySQL: every transaction read-only
                cur = dbapi_conn.cursor()
                try:
                    cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
                finally:
                    cur.close()
        return eng

    def _queries(self, cursors: dict):
        from sqlalchemy import text
        cfs = self.config.get("cursor_fields") or {}
        for t, cols in (self.config.get("tables") or {}).items():
            if not _IDENT.match(t) or not cols or not all(_IDENT.match(c) for c in cols):
                raise ConnectorError(f"{t}: table and column names may only use letters, digits and _.")
            cf = cfs.get(t, "")
            if cf and not _IDENT.match(cf):
                raise ConnectorError(f"{t}: bad cursor column.")
            sel = ", ".join(cols + ([cf] if cf and cf not in cols else []))
            sql, params = f"SELECT {sel} FROM {t}", {}
            if cf and cursors.get(t):
                sql += f" WHERE {cf} > :c"
                params["c"] = cursors[t]
            if cf:
                sql += f" ORDER BY {cf}"
            sql += f" LIMIT {MAX_ROWS}"
            yield t, cf, text(sql), params

    def fetch(self, cursor: str) -> Batch:
        cursors = json.loads(cursor) if cursor.startswith("{") else {}
        new, rows = dict(cursors), []
        eng = self._engine()
        try:
            with eng.connect() as c:
                for t, cf, q, params in self._queries(cursors):
                    for r in c.execute(q, params).mappings():
                        d = {k: ("" if v is None else str(v)) for k, v in r.items()}
                        if cf:
                            new[t] = _max_cursor(new.get(t, ""), d.get(cf))
                        rows.append({**d, "_table": t})
        finally:
            eng.dispose()
        return Batch(rows=rows, cursor=json.dumps(new, sort_keys=True) if new else "")

    def check(self) -> dict:
        try:
            self._resolve_url()
            list(self._queries({}))
            return {"ok": True, "text": "Configured (read-only). Run a sync to test the connection."}
        except ConnectorError as e:
            return {"ok": False, "text": str(e)}


def _same_db(a: str, b: str) -> bool:
    def norm(u: str) -> str:
        u = u.strip()
        for p in ("postgres://", "postgresql+psycopg2://", "postgresql+psycopg://", "postgresql://"):
            if u.startswith(p):
                u = "pg://" + u[len(p):]
        if u.startswith("sqlite:///"):
            u = "sqlite:" + os.path.abspath(u[len("sqlite:///"):].split("?")[0])
        return u.split("?")[0].rstrip("/")
    return norm(a) == norm(b)


class _PushConnector(Connector):
    push = True

    def accept(self, rows: List[dict]) -> Batch:
        if not isinstance(rows, list):
            raise ConnectorError("Send a JSON list of records.")
        if len(rows) > MAX_ROWS:
            raise ConnectorError(f"At most {MAX_ROWS} records per delivery.")
        out = []
        for r in rows:
            if not isinstance(r, dict) or not r.get("_table"):
                raise ConnectorError('Every record needs "_table" (which kind of record it is).')
            out.append(dict(r))
        return Batch(rows=out)


class WebhookConnector(_PushConnector):
    """A source system posts records to /api/ops/webhook/{id}, signed with HMAC-SHA256 over the raw body using the
    connector's secret (header X-Althais-Signature: sha256=<hex>). config: {"secret": ...} (sealed at rest)."""
    kind = "webhook"

    def verify(self, body: bytes, signature: str) -> bool:
        secret = (self.config.get("secret") or "").encode()
        if not secret or not signature:
            return False
        want = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(want, signature.strip())

    def check(self) -> dict:
        return {"ok": bool(self.config.get("secret")), "text": "Waiting for signed deliveries." if self.config.get("secret") else "No signing secret."}


class ExtensionConnector(_PushConnector):
    """Records the Althais browser extension reads from a screen the person has open, sent with their own session."""
    kind = "extension"


KINDS = {"csv": CsvConnector, "rest": RestConnector, "webhook": WebhookConnector, "database": DatabaseConnector, "extension": ExtensionConnector}


def build(kind: str, config: dict) -> Connector:
    cls = KINDS.get(kind)
    if not cls:
        raise ConnectorError(f"Unknown connector kind: {kind}")
    return cls(config)
