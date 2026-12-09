# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════
# TEMPORARY: remove when Ops views are fully ported.
#
# Ops Console (beta): the Ops Agents dashboard inside Althais, in an iframe, for admins only, and only when
# OPS_CONSOLE_ENABLED=1. Everything for it is here, in static/ops/console.js (the page and its one nav entry),
# plus two hook lines marked "TEMPORARY: Ops Console" (main.py and the /ops route in opsintel/api.py).
# To remove it: delete this file and static/ops/console.js, then those two lines. Steps in docs/DEPLOY.md.
#
#   OPS_CONSOLE_ENABLED=1                     turn it on (anything else, or unset: off, and the page is hidden)
#   OPS_AGENTS_DASHBOARD_URL=http://localhost:5173   where the Ops Agents dashboard runs (the default)
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from opsintel.api import _db, _who

router = APIRouter()

ROLES = ("admin", "owner")                      # Althais's top role is admin; owner is accepted if an org has one
DEFAULT_URL = "http://localhost:5173"


def enabled() -> bool:
    return os.getenv("OPS_CONSOLE_ENABLED", "") == "1"


def dashboard_url() -> str:
    return (os.getenv("OPS_AGENTS_DASHBOARD_URL") or DEFAULT_URL).strip().rstrip("/")


def visible_to(user) -> bool:
    return enabled() and (getattr(user, "role", "") or "") in ROLES


def script_tag(user) -> str:
    """The /ops page adds this only for admins with the console enabled, so for everyone else it doesn't exist."""
    return '<script src="/static/ops/console.js?v=1"></script>' if visible_to(user) else ""


@router.get("/api/ops/console")
def console_config(request: Request, db=Depends(_db)):
    if not enabled():
        return JSONResponse({"error": "Not found."}, status_code=404)
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if u.role not in ROLES:
        return JSONResponse({"error": "Admins only."}, status_code=403)
    return {"url": dashboard_url()}
