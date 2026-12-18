"""EHR sources for the AI employees (read-only): connect a clinic's athenaOne practice or a hospital's Oracle Health
tenant to the agents' graph. Kept outside opsintel/ on purpose: opsintel's core stays industry-free
(tests/test_opsintel_core.py), and these endpoints are healthcare-specific."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from opsintel import connectors as cx
from opsintel.api import _body, _connector_view, _db, _who

router = APIRouter()


def _run_view(run) -> dict:
    return {"status": run.status, "received": run.received, "created": run.created, "error": run.error or ""}


@router.post("/api/ops/athenahealth")
async def connect_athena(request: Request, db=Depends(_db)):
    """Connect the clinic's athenaOne claims to the AI employees (read-only), or sync them again. Body: {"practice_id": "..."}
    (optional once the clinic has connected athenahealth on the Connect EMR page)."""
    from opsintel.adapters import healthcare_athena as ha
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    try:
        row, run = ha.connect(db, org, u, str(b.get("practice_id") or ""))
    except (ValueError, cx.ConnectorError, PermissionError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"connector": _connector_view(row), "run": _run_view(run)}


@router.post("/api/ops/oraclehealth")
async def connect_oracle(request: Request, db=Depends(_db)):
    """Connect the hospital's Oracle Health visits to the AI employees (read-only), or sync again.
    Body: {"tenant": "<uuid>", "group": "<group id>"} (both optional once connected; tenant defaults to Oracle's sandbox)."""
    import oracle_health as oh
    from opsintel.adapters import healthcare_oracle as ho
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    try:
        row, run = ho.connect(db, org, u, str(b.get("tenant") or ""), str(b.get("group") or ""))
    except (ValueError, oh.OracleError, cx.ConnectorError, PermissionError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"connector": _connector_view(row), "run": _run_view(run)}
