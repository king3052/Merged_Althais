"""
oracle_health.py: Oracle Health (Cerner) Millennium as a read-only source for the AI employees.

How a background app reads Millennium (learned on Oracle's shared sandbox, tenant ec2458f2-1e24-41c8-b71b-0e701af7583d):
  - Encounter search refuses to list visits without a patient, account, identifier or _id ("at least one of _id,
    identifier, account, -claim, -pageContext, patient, or subject must be provided"), and so do ChargeItem and Account.
    So new visits are found with Bulk Data (a Group $export of Encounter resources, the group set up by the hospital),
    and each visit's details are read with the normal FHIR API:
        ChargeItem?context=Encounter/<id>    the charges (CPT/HCPCS, modifiers, price)
        Condition?encounter=<id>             the diagnoses (ICD-10-CM)
        Coverage?-encounter=<id>             the insurance (payer name from payor.display)
  - Two Code Console apps, because a Millennium app and a Millennium Bulk Data app are separate product families:
        ORACLE_CLIENT_ID / ORACLE_CLIENT_SECRET            the per-visit reads: client_credentials with HTTP Basic auth.
                                                           Its scopes are SMART v2 ("system/Encounter.rs"): the v1 form
                                                           ("system/Encounter.read") gets invalid_scope. Verified.
        ORACLE_BULK_CLIENT_ID / ORACLE_JWT_PRIVATE_KEY     the visit list: SMART Backend Services, a JWT client assertion
                                                           signed with our private key (RS384); Oracle checks it against
                                                           the public key published at /api/integrations/oracle/jwks.json.
                                                           ORACLE_BULK_SCOPE overrides the bulk scopes (default below).
        ORACLE_FHIR_HOST    fhir-ehr-code.cerner.com (the sandbox and code environment, default) or a hospital's host.
  - The token endpoint is read from the FHIR server's /.well-known/smart-configuration, with Oracle's documented
    pattern (authorization.cerner.com/tenants/<tenant>/hosts/<host>/protocols/oauth2/profiles/smart-v1/token) as fallback.

What is NOT read, on purpose: Patient, and every patient name or reference display. The app was registered without the
Patient scope, and nothing here reads Encounter.subject or ChargeItem.subject. The AI employees work from visit IDs,
codes, payers, providers, dates and dollars. Nothing is written back to Oracle Health.

Not verified until the bulk app exists: the bulk scopes Oracle grants, and where ChargeItem keeps modifiers and price on
a real hospital (read tolerantly below). The sandbox groups have 3 and 10 patients.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import threading
import time
import uuid
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter()

SANDBOX_TENANT = "ec2458f2-1e24-41c8-b71b-0e701af7583d"
SANDBOX_GROUPS = {"11ec-d16a-b40370f8-9d31-577f11a339c5": "10 patients", "11ec-d16a-c763b73e-98e8-a31715e6a2bf": "3 patients"}
DEFAULT_HOST = "fhir-ehr-code.cerner.com"
READ_SCOPE = "system/Encounter.rs system/ChargeItem.rs system/Condition.rs system/Coverage.rs"   # granted, verified
BULK_SCOPE = "system/Encounter.r"     # what the Bulk Data app is granted (verified on the sandbox: .read is refused)
TIMEOUT = 30
MAX_VISITS = 60             # visits read in detail per sync (3 calls each), so one sync fits in a request; the rest carry over
MAX_PAGES = 5               # pages followed per search
POLL_SECONDS = 45           # how long one sync waits for an export before leaving it for the next sync
JWKS_PATH = "/api/integrations/oracle/jwks.json"

CPT_SYSTEMS = ("http://www.ama-assn.org/go/cpt", "urn:oid:2.16.840.1.113883.6.12", "http://www.cms.gov/medicare/coding/hcpcsreleasecodesets",
               "urn:oid:2.16.840.1.113883.6.285", "https://www.cms.gov/medicare/coding/hcpcsreleasecodesets")
ICD_HINT = "icd-10"
SKIP_CHARGE = {"aborted", "entered-in-error", "not-billable"}
SKIP_VISIT = {"cancelled", "entered-in-error"}


class OracleError(Exception):
    pass


class ExportGone(OracleError):
    """The export job is gone (expired or deleted): start a new one."""


# ---- settings -----------------------------------------------------------------------------------------------------

def env(name: str) -> str:
    """A setting with stray whitespace and line breaks removed (a pasted ID once arrived with a trailing newline)."""
    return (os.environ.get(name) or "").strip()


def host() -> str:
    return (env("ORACLE_FHIR_HOST") or DEFAULT_HOST).strip("/")


def base_url(tenant: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", tenant or ""):
        raise OracleError("The Oracle Health tenant ID should look like ec2458f2-1e24-41c8-b71b-0e701af7583d.")
    return f"https://{host()}/r4/{tenant}"


def read_configured() -> bool:
    return bool(env("ORACLE_CLIENT_ID") and env("ORACLE_CLIENT_SECRET"))


def bulk_configured() -> bool:
    return bool(env("ORACLE_BULK_CLIENT_ID") and env("ORACLE_JWT_PRIVATE_KEY"))


TRUSTED = (".cerner.com", ".oracle.com", ".oraclecloud.com")


def trusted(url: str) -> bool:
    """Only Oracle's own https servers ever get our token: export, file and paging URLs come from Oracle's replies."""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    netloc = (u.hostname or "").lower()
    return u.scheme == "https" and (netloc == host().lower() or netloc.endswith(TRUSTED))


def missing() -> List[str]:
    names = ("ORACLE_CLIENT_ID", "ORACLE_CLIENT_SECRET", "ORACLE_BULK_CLIENT_ID", "ORACLE_JWT_PRIVATE_KEY")
    return [n for n in names if not env(n)]


# ---- the signing key and its public half (JWKS) --------------------------------------------------------------------

def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _private_key():
    from cryptography.hazmat.primitives import serialization
    pem = env("ORACLE_JWT_PRIVATE_KEY")
    if not pem:
        raise OracleError("ORACLE_JWT_PRIVATE_KEY isn't set on the server.")
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except Exception:
        raise OracleError("ORACLE_JWT_PRIVATE_KEY isn't a readable PEM private key.")
    from cryptography.hazmat.primitives.asymmetric import rsa
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise OracleError("ORACLE_JWT_PRIVATE_KEY must be an RSA key of at least 2048 bits.")
    return key


def public_jwk() -> dict:
    """The public half of the signing key as a JWK, with its RFC 7638 thumbprint as the key ID."""
    nums = _private_key().public_key().public_numbers()
    n = _b64u(nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big"))
    e = _b64u(nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big"))
    kid = _b64u(hashlib.sha256(json.dumps({"e": e, "kty": "RSA", "n": n}, separators=(",", ":"), sort_keys=True).encode()).digest())
    return {"kty": "RSA", "use": "sig", "alg": "RS384", "kid": kid, "n": n, "e": e}


@router.get(JWKS_PATH)
def jwks():
    """Public key only: Oracle fetches this to check our signed sign-in requests. The private key never leaves the server."""
    try:
        return JSONResponse({"keys": [public_jwk()]}, headers={"Cache-Control": "public, max-age=3600"})
    except OracleError:
        return JSONResponse({"error": "No Oracle Health signing key is set on this server."}, status_code=404)


# ---- tokens ---------------------------------------------------------------------------------------------------------

_tokens: Dict[Tuple[str, str], Tuple[str, float]] = {}
_lock = threading.Lock()


def token_endpoint(tenant: str) -> str:
    base = base_url(tenant)
    try:
        r = requests.get(base + "/.well-known/smart-configuration", headers={"Accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code == 200 and r.json().get("token_endpoint"):
            return r.json()["token_endpoint"]
    except (requests.RequestException, ValueError):
        pass
    return f"https://authorization.cerner.com/tenants/{tenant}/hosts/{host()}/protocols/oauth2/profiles/smart-v1/token"


def _why(r) -> str:
    """Oracle's own reason for a refusal: an OAuth error, or a FHIR OperationOutcome. Describes the request, not patients."""
    try:
        d = r.json()
    except ValueError:
        return ""
    if isinstance(d, dict) and d.get("error"):
        return f" Oracle said: {d.get('error')}" + (f" ({d.get('error_description')})" if d.get("error_description") else "") + "."
    texts = [(i.get("diagnostics") or (i.get("details") or {}).get("text") or "") for i in (d.get("issue") or [])] if isinstance(d, dict) else []
    texts = [t for t in texts if t]
    return (" Oracle said: " + "; ".join(texts)[:300] + ".") if texts else ""


def _exchange(tenant: str, kind: str, data: dict, auth=None) -> str:
    url = token_endpoint(tenant)
    if not trusted(url):
        raise OracleError("Oracle Health's sign-in address isn't an Oracle server.")
    try:
        r = requests.post(url, data=data, auth=auth, headers={"Accept": "application/json"}, timeout=TIMEOUT)
    except requests.RequestException:
        raise OracleError("Couldn't reach Oracle Health's sign-in. Try again in a minute.")
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code != 200 or not isinstance(j, dict) or not j.get("access_token"):
        raise OracleError(f"Oracle Health didn't accept the {kind} sign-in." + _why(r))
    with _lock:
        _tokens[(tenant, kind)] = (j["access_token"], time.time() + float(j.get("expires_in") or 300))
    return j["access_token"]


def _cached(tenant: str, kind: str) -> Optional[str]:
    with _lock:
        tok = _tokens.get((tenant, kind))
    return tok[0] if tok and tok[1] - time.time() > 60 else None


def read_token(tenant: str, force: bool = False) -> str:
    """The per-visit reads: client_credentials with the app's secret (HTTP Basic)."""
    if not force and _cached(tenant, "read"):
        return _cached(tenant, "read")
    if not read_configured():
        raise OracleError("ORACLE_CLIENT_ID and ORACLE_CLIENT_SECRET aren't set on the server.")
    return _exchange(tenant, "read", {"grant_type": "client_credentials", "scope": READ_SCOPE},
                     auth=(env("ORACLE_CLIENT_ID"), env("ORACLE_CLIENT_SECRET")))


def client_assertion(token_url: str) -> str:
    """SMART Backend Services: a short-lived JWT signed with our private key (RS384)."""
    import jwt
    cid = env("ORACLE_BULK_CLIENT_ID")
    if not cid:
        raise OracleError("ORACLE_BULK_CLIENT_ID isn't set on the server.")
    now = int(time.time())
    claims = {"iss": cid, "sub": cid, "aud": token_url, "jti": uuid.uuid4().hex, "iat": now, "exp": now + 240}
    return jwt.encode(claims, _private_key(), algorithm="RS384", headers={"kid": public_jwk()["kid"], "typ": "JWT"})


def bulk_token(tenant: str, force: bool = False) -> str:
    if not force and _cached(tenant, "bulk"):
        return _cached(tenant, "bulk")
    url = token_endpoint(tenant)
    scope = env("ORACLE_BULK_SCOPE") or BULK_SCOPE
    return _exchange(tenant, "bulk", {"grant_type": "client_credentials", "scope": scope,
                                      "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                                      "client_assertion": client_assertion(url)})


# ---- FHIR reads -----------------------------------------------------------------------------------------------------

class Client:
    """Read-only FHIR client for one tenant. Counts its calls."""

    def __init__(self, tenant: str):
        self.tenant = tenant
        self.base = base_url(tenant)
        self.calls = 0

    def _get(self, url: str, kind: str = "read", params: dict = None, accept: str = "application/fhir+json", extra: dict = None):
        if not trusted(url):
            raise OracleError("Oracle Health pointed to an address that isn't an Oracle server, so it wasn't followed.")
        for attempt in (0, 1):
            tok = read_token(self.tenant, force=attempt == 1) if kind == "read" else bulk_token(self.tenant, force=attempt == 1)
            self.calls += 1
            try:
                r = requests.get(url, params=params, timeout=TIMEOUT, headers={"Authorization": "Bearer " + tok, "Accept": accept, **(extra or {})})
            except requests.RequestException:
                raise OracleError("Couldn't reach Oracle Health. Try again in a minute.")
            if r.status_code == 401 and attempt == 0:
                continue                                     # token expired or revoked: sign in again once
            return r
        return r

    def search(self, path: str, params: dict) -> List[dict]:
        """Every resource a search returns, following 'next' links (up to MAX_PAGES). OperationOutcome entries are dropped."""
        out, url, p = [], f"{self.base}/{path}", dict(params)
        for _ in range(MAX_PAGES):
            r = self._get(url, params=p)
            if r.status_code == 429:
                raise OracleError("Oracle Health's rate limit was reached. Try again in a few minutes.")
            if r.status_code != 200:
                raise OracleError(f"Oracle Health refused {path} ({r.status_code})." + _why(r))
            try:
                b = r.json()
            except ValueError:
                raise OracleError(f"Oracle Health sent an unreadable reply for {path}.")
            out += [e["resource"] for e in b.get("entry") or [] if (e.get("resource") or {}).get("resourceType") not in (None, "OperationOutcome")]
            nxt = next((ln.get("url") for ln in b.get("link") or [] if ln.get("relation") == "next"), None)
            if not nxt:
                break
            url, p = nxt, None
        return out


# ---- Bulk Data: the visit list ---------------------------------------------------------------------------------------

def start_export(client: Client, group: str, since: str) -> str:
    """Kick off a Group $export of Encounter resources changed since `since`. Returns the job's status URL."""
    if not re.fullmatch(r"[0-9A-Za-z.\-]{1,64}", group or ""):
        raise OracleError("The Oracle Health group ID has unexpected characters.")
    params = {"_type": "Encounter"}
    if since:
        params["_since"] = since
    r = client._get(f"{client.base}/Group/{group}/$export", kind="bulk", params=params, extra={"Prefer": "respond-async"})
    if r.status_code != 202 or not r.headers.get("Content-Location"):
        raise OracleError(f"Oracle Health didn't start the export for group {group} ({r.status_code})." + _why(r))
    return r.headers["Content-Location"]


def poll_export(client: Client, job: str, wait: Optional[float] = None) -> Optional[dict]:
    """The export's manifest once it's ready, or None if it's still running after `wait` seconds."""
    deadline = time.time() + (POLL_SECONDS if wait is None else wait)
    while True:
        r = client._get(job, kind="bulk", accept="application/json")
        if r.status_code == 200:
            try:
                return r.json()
            except ValueError:
                raise OracleError("Oracle Health's export finished with an unreadable manifest.")
        if r.status_code in (404, 410):
            raise ExportGone("The export expired before it was read; a new one starts on the next sync.")
        if r.status_code != 202:
            raise OracleError(f"Oracle Health's export failed ({r.status_code})." + _why(r))
        if time.time() >= deadline:
            return None
        try:
            pause = float(r.headers.get("Retry-After") or 5)
        except ValueError:
            pause = 5.0
        time.sleep(max(1.0, min(pause, 15.0, deadline - time.time())))


def read_export(client: Client, manifest: dict) -> List[dict]:
    """The Encounter resources in a finished export (NDJSON files)."""
    out = []
    for f in manifest.get("output") or []:
        if f.get("type") != "Encounter" or not f.get("url"):
            continue
        if not trusted(f["url"]):
            raise OracleError("An export file pointed to an address that isn't an Oracle server, so it wasn't read.")
        if manifest.get("requiresAccessToken", True):
            r = client._get(f["url"], kind="bulk", accept="application/fhir+ndjson")
        else:
            try:
                r = requests.get(f["url"], timeout=TIMEOUT)
            except requests.RequestException:
                raise OracleError("Couldn't download Oracle Health's export file.")
        if r.status_code != 200:
            raise OracleError(f"Oracle Health's export file couldn't be read ({r.status_code}).")
        for line in r.text.splitlines():
            line = line.strip()
            if line:
                try:
                    res = json.loads(line)
                except ValueError:
                    continue
                if res.get("resourceType") == "Encounter":
                    out.append(res)
    return out


def finish_export(client: Client, job: str) -> None:
    """Tell Oracle the files have been read (the Bulk Data spec's DELETE on the status URL). Best effort."""
    if not trusted(job):
        return
    try:
        tok = bulk_token(client.tenant)
        requests.delete(job, headers={"Authorization": "Bearer " + tok}, timeout=TIMEOUT)
    except Exception:
        pass


# ---- one visit's details -> Althais's claim shape ---------------------------------------------------------------------

def _codings(cc) -> List[dict]:
    return [c for c in ((cc or {}).get("coding") or []) if isinstance(c, dict)]


def _modifiers(res: dict) -> List[str]:
    """Modifiers wherever this ChargeItem keeps them: any extension whose URL names a modifier (read tolerantly)."""
    found: List[str] = []

    def walk(exts):
        for x in exts or []:
            if not isinstance(x, dict):
                continue
            if "modifier" in str(x.get("url", "")).lower():
                for key in ("valueCodeableConcept", "valueCoding", "valueCode", "valueString"):
                    v = x.get(key)
                    if isinstance(v, dict):
                        found.extend(str(c.get("code")) for c in ([v] if key == "valueCoding" else _codings(v)) if c.get("code"))
                    elif isinstance(v, str) and v:
                        found.append(v)
            walk(x.get("extension"))
    walk(res.get("extension"))
    walk(res.get("modifierExtension"))
    return [m.strip().upper() for m in found if re.fullmatch(r"[A-Za-z0-9]{2}", m.strip())]


def _price(res: dict) -> float:
    v = (res.get("priceOverride") or {}).get("value")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    for x in res.get("extension") or []:                      # e.g. a net or total price extension
        m = x.get("valueMoney") if isinstance(x, dict) else None
        if isinstance(m, dict) and isinstance(m.get("value"), (int, float)) and "price" in str(x.get("url", "")).lower():
            return float(m["value"])
    return 0.0


def charge_lines(charges: List[dict]) -> List[dict]:
    lines = []
    for ch in charges:
        if str(ch.get("status") or "").lower() in SKIP_CHARGE:
            continue
        code = next((str(c.get("code")).strip().upper() for c in _codings(ch.get("code"))
                     if str(c.get("system") or "").lower().rstrip("/") in CPT_SYSTEMS and c.get("code")), "")
        if not code:
            continue
        qty = (ch.get("quantity") or {}).get("value")
        qty = int(qty) if isinstance(qty, (int, float)) and qty >= 1 else 1
        lines.append({"code": code, "mods": _modifiers(ch), "charge": round(_price(ch), 2), "units": qty, "status": str(ch.get("status") or "").lower()})
    return lines


def diagnoses(conditions: List[dict]) -> List[str]:
    out = []
    for c in conditions:
        ver = " ".join(x.get("code", "") for x in _codings(c.get("verificationStatus")))
        if "entered-in-error" in ver or "refuted" in ver:
            continue
        for cd in _codings(c.get("code")):
            if ICD_HINT in str(cd.get("system") or "").lower() and cd.get("code"):
                code = str(cd["code"]).strip().upper()
                if code not in out:
                    out.append(code)
    return out


def payer(coverages: List[dict]) -> str:
    active = [c for c in coverages if str(c.get("status") or "active").lower() == "active"] or coverages
    active.sort(key=lambda c: c.get("order") if isinstance(c.get("order"), int) else 99)
    for c in active:
        for p in c.get("payor") or []:
            # Only an organization is a payer we may name. Self-pay lists the Patient or a RelatedPerson here: their name
            # must never be read, so those count as "Self pay".
            ref = str((p or {}).get("reference") or "") if isinstance(p, dict) else ""
            if ref.startswith(("Patient/", "RelatedPerson/")) or "/Patient/" in ref or "/RelatedPerson/" in ref:
                return "Self pay"
            if isinstance(p, dict) and p.get("display") and (not ref or ref.startswith("Organization/") or "/Organization/" in ref):
                return str(p["display"]).strip()
    return ""


def provider(encounter: dict) -> str:
    """The visit's practitioner, by display name (no extra call). Never the patient: only participant individuals."""
    for p in encounter.get("participant") or []:
        ind = p.get("individual") or {}
        if "Practitioner" in str(ind.get("reference", "")) and ind.get("display"):
            return str(ind["display"]).strip()
    return ""


def to_claim(encounter: dict, charges: List[dict], conditions: List[dict], coverages: List[dict]) -> dict:
    """One visit as Althais's canonical claim. No patient identity: Encounter.subject is never read."""
    lines = charge_lines(charges)
    start = str(((encounter.get("period") or {}).get("start")) or "")[:10]
    statuses = {l["status"] for l in lines}
    return {"claim_id": f"OH-{encounter.get('id')}", "patient_name": "", "mrn": "", "dob": "", "dos": start, "dos_raw": start,
            "payer": payer(coverages), "cpt": list(dict.fromkeys(l["code"] for l in lines)), "icd": diagnoses(conditions),
            "modifiers": list(dict.fromkeys(m for l in lines for m in l["mods"])), "amount": round(sum(l["charge"] for l in lines), 2),
            "provider": provider(encounter), "pos": "", "rows": [],
            "proc_lines": [{"code": l["code"], "mods": l["mods"], "charge": l["charge"]} for l in lines],
            "status": "billed" if "billed" in statuses else "draft"}


def visit_claims(client: Client, encounters: List[dict], limit: Optional[int] = None) -> Tuple[List[dict], List[str], List[str]]:
    """Each visit's charges, diagnoses and insurance, read with the normal API. Returns (claims, notes, leftover visit IDs):
    at most `limit` visits are read per sync so a sync fits inside a request; the rest are read by the next one.
    Visits with no billable charges yet are left out (they come back in a later export once charged)."""
    limit = MAX_VISITS if limit is None else limit
    claims, notes, seen, skipped = [], [], set(), 0
    visits = []
    for e in encounters:
        eid = str(e.get("id") or "")
        if eid and eid not in seen and str(e.get("status") or "").lower() not in SKIP_VISIT:
            seen.add(eid)
            visits.append(e)
    leftover = [str(e["id"]) for e in visits[limit:]]
    for enc in visits[:limit]:
        eid = str(enc["id"])
        charges = client.search("ChargeItem", {"context": f"Encounter/{eid}"})
        if not charge_lines(charges):
            skipped += 1
            continue
        conditions = client.search("Condition", {"encounter": eid})
        coverages = client.search("Coverage", {"-encounter": eid})
        claims.append(to_claim(enc, charges, conditions, coverages))
    if leftover:
        notes.append(f"{len(leftover)} more visit{'s' if len(leftover) != 1 else ''} will be read on the next sync.")
    if skipped:
        notes.append(f"{skipped} visit{'s' if skipped != 1 else ''} had no billable charges yet and {'were' if skipped != 1 else 'was'} left out.")
    notes.append(f"Read {len(claims)} visits with {client.calls} Oracle Health calls.")
    return claims, notes, leftover


def encounters_by_id(client: Client, ids: List[str]) -> List[dict]:
    """Visits by ID (Encounter search allows _id), 20 at a time: how leftover visits from an earlier sync are read."""
    out = []
    for i in range(0, len(ids), 20):
        chunk = [x for x in ids[i:i + 20] if re.fullmatch(r"[0-9A-Za-z.\-]{1,64}", x)]
        if chunk:
            out += [r for r in client.search("Encounter", {"_id": ",".join(chunk)}) if r.get("resourceType") == "Encounter"]
    return out
