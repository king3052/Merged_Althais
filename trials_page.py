"""
trials_page.py: the trial and medicine eligibility dashboard (/trials) and its API. The engine is trials.py.

Who: signed-in providers, billers and admins of a clinic. What they see:
  * programs: the built-in examples plus the clinic's own (imported from ClinicalTrials.gov, or written as JSON)
  * a patient panel: the made-up panel, or the clinic's own de-identified upload
  * per program: eligible / needs review / not eligible counts, the funnel (patients left after each criterion), which
    criterion rules most patients out, and the patient list with every criterion's result. Export: CSV of the eligible
    and needs-review patients (pseudonymous ids only).

Storage: trial_store, encrypted, row-level security per clinic (same policy as the agent tables). Patient uploads are
refused if they carry identifying columns, and real (non-synthetic) uploads need the clinic to confirm its BAA with
Althais is signed. No patient data goes to any model; only a study id goes to ClinicalTrials.gov.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import DateTime, Integer, String, Text, select, text
from sqlalchemy.orm import Mapped, mapped_column

import crypto_box
import trials as T
from auth import Base, current_user, engine, get_db

router = APIRouter()
HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
MAX_CSV = 5 * 1024 * 1024


def _now():
    return dt.datetime.utcnow()


class TrialStore(Base):
    __tablename__ = "trial_store"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    kind: Mapped[str] = mapped_column(String(16))              # program | patients
    key: Mapped[str] = mapped_column(String(64))               # program id, or "panel"
    title: Mapped[str] = mapped_column(String(300), default="")
    basis: Mapped[str] = mapped_column(String(16), default="synthetic")
    sealed: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


Base.metadata.create_all(engine, tables=[TrialStore.__table__])


def enable_rls(conn) -> bool:
    if conn.dialect.name != "postgresql":
        return False
    import agent_loop as al
    conn.execute(text("ALTER TABLE trial_store ENABLE ROW LEVEL SECURITY"))
    conn.execute(text("ALTER TABLE trial_store FORCE ROW LEVEL SECURITY"))
    conn.execute(text("DROP POLICY IF EXISTS trial_store_tenant ON trial_store"))
    conn.execute(text(f"CREATE POLICY trial_store_tenant ON trial_store USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                      f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
    return True


try:
    with engine.begin() as _c:
        enable_rls(_c)
except Exception as _e:
    print(f"[TRIALS] row-level security not enabled: {type(_e).__name__}", flush=True)


def _seal(obj) -> str:
    return crypto_box.seal_text(json.dumps(obj), "trials", "PHI_ENC_KEY")


def _open(row: TrialStore):
    return json.loads(crypto_box.open_text(row.sealed, "trials", "PHI_ENC_KEY"))


# ── who ──

def _user(request: Request, db, page: bool = False):
    from auth import ROLE_LEVELS
    user = current_user(request, db)
    if not user:
        if page:
            return None, RedirectResponse(f"/login?next={request.url.path}", status_code=303)
        raise HTTPException(status_code=401, detail="Sign in first.")
    if ROLE_LEVELS.get(user.role or "viewer", 0) < ROLE_LEVELS["provider"]:
        if page:
            return None, HTMLResponse("Providers, billers and admins only.", status_code=403)
        raise HTTPException(status_code=403, detail="Providers, billers and admins only.")
    return user, None


def _org(user) -> str:
    import billing_activation as ba
    org = ba.org_of(user)
    if org.startswith("user:"):
        raise HTTPException(status_code=400, detail="Add your clinic's name in Settings first.")
    return org


def _scoped(db, org):
    import agent_loop as al
    al.scope(db, org)
    return db


# ── data access ──

def programs(db, org: Optional[str]) -> List[dict]:
    own = []
    if org:
        _scoped(db, org)
        for r in db.scalars(select(TrialStore).where(TrialStore.org_key == org, TrialStore.kind == "program").order_by(TrialStore.id.desc())):
            own.append(dict(_open(r), own=True))
    return own + [dict(p, own=False) for p in T.EXAMPLES]      # the clinic's own protocols first, newest on top


def program(db, org: Optional[str], pid: str) -> dict:
    p = next((x for x in programs(db, org) if x["id"] == pid), None)
    if not p:
        raise HTTPException(status_code=404, detail="No such program.")
    return p


def panel(db, org: Optional[str], which: str) -> (List[T.Patient], str):
    if which == "clinic" and org:
        _scoped(db, org)
        r = db.scalar(select(TrialStore).where(TrialStore.org_key == org, TrialStore.kind == "patients").order_by(TrialStore.id.desc()))
        if not r:
            raise HTTPException(status_code=404, detail="No patient panel uploaded yet.")
        return [T.patient_from_dict(d) for d in _open(r)], r.basis
    return T.cohort(), "synthetic"


def _save_program(db, org, who, prog: dict):
    _scoped(db, org)
    for old in db.scalars(select(TrialStore).where(TrialStore.org_key == org, TrialStore.kind == "program", TrialStore.key == prog["id"])):
        db.delete(old)
    db.add(TrialStore(org_key=org, kind="program", key=prog["id"][:64], title=prog["title"][:300], sealed=_seal(prog), created_by=who))


# ── API ──

@router.get("/api/trials/programs")
def api_programs(request: Request, db=Depends(get_db)):
    user, _ = _user(request, db)
    org = _org(user)
    return JSONResponse([{k: p.get(k) for k in ("id", "kind", "title", "phase", "sponsor", "source", "status", "note", "own")}
                         | {"criteria": len(p.get("criteria") or [])} for p in programs(db, org)], headers=HEADERS)


@router.get("/api/trials/screen/{pid}")
def api_screen(pid: str, request: Request, panel_: str = "sample", db=Depends(get_db)):
    user, _ = _user(request, db)
    org = _org(user)
    which = request.query_params.get("panel", panel_)
    pts, basis = panel(db, org, which)
    out = T.screen(program(db, org, pid), pts)
    out["panel"] = {"which": which, "basis": basis, "patients": len(pts)}
    out["patient_info"] = {p.id: {"age": p.age, "sex": p.sex, "name": p.display.get("name", ""), "mrn": p.display.get("mrn", ""),
                                  "made_up": bool(p.display.get("made_up"))} for p in pts}
    return JSONResponse(out, headers=HEADERS)


@router.get("/api/trials/summary")
def api_summary(request: Request, db=Depends(get_db)):
    """Counts for every program against a panel: the dashboard's first view. panel=auto: the clinic's uploaded patients if
    it has any, else the made-up sample (the page's first load, so a new clinic doesn't start on an error)."""
    user, _ = _user(request, db)
    org = _org(user)
    which = request.query_params.get("panel", "sample")
    if which == "auto":
        _scoped(db, org)
        has = org and db.scalar(select(TrialStore.id).where(TrialStore.org_key == org, TrialStore.kind == "patients").limit(1))
        which = "clinic" if has else "sample"
    pts, basis = panel(db, org, which)
    out = []
    for p in programs(db, org):
        s = T.screen(p, pts)
        out.append({"id": p["id"], "kind": p.get("kind"), "title": p["title"], "phase": p.get("phase"), "own": p.get("own"),
                    "source": p.get("source"), "counts": s["counts"]})
    return JSONResponse({"panel": {"which": which, "basis": basis, "patients": len(pts)}, "programs": out}, headers=HEADERS)


@router.post("/api/trials/import")
async def api_import(request: Request, db=Depends(get_db)):
    """{"nct": "NCT01234567"} fetches from ClinicalTrials.gov; {"study": {...}} takes a pasted API v2 record."""
    user, _ = _user(request, db)
    org = _org(user)
    body = await request.json()
    try:
        study = body["study"] if isinstance(body.get("study"), dict) else T.fetch_ctgov(str(body.get("nct", "")))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Couldn't reach ClinicalTrials.gov ({type(e).__name__}). Paste the study's JSON instead.")
    prog = T.from_ctgov(study)
    errs = T.validate(prog)
    if errs:
        raise HTTPException(status_code=400, detail="; ".join(errs))
    _save_program(db, org, user.email, prog)
    db.commit()
    return {"id": prog["id"], "title": prog["title"], "criteria": len(prog["criteria"]),
            "auto_read": sum(1 for c in prog["criteria"] if c["type"] != "text"),
            "review": sum(1 for c in prog["criteria"] if c["type"] == "text")}


@router.post("/api/trials/programs")
async def api_save_program(request: Request, db=Depends(get_db)):
    """A program written by hand (JSON in trials.py's criteria format)."""
    user, _ = _user(request, db)
    org = _org(user)
    prog = await request.json()
    if not isinstance(prog, dict):
        raise HTTPException(status_code=400, detail="Send one program as a JSON object.")
    prog.setdefault("kind", "trial")
    prog["source"] = prog.get("source") or "Written by the clinic"
    if any(prog.get("id") == e["id"] for e in T.EXAMPLES):
        raise HTTPException(status_code=400, detail="That id belongs to a built-in example; pick another.")
    errs = T.validate(prog)
    if errs:
        raise HTTPException(status_code=400, detail="; ".join(errs))
    _save_program(db, org, user.email, prog)
    db.commit()
    return {"id": prog["id"]}


def _model_backend():
    """The production model (ai_client). It only ever receives protocol text, which is public: no patient data."""
    import ai_client
    client = ai_client.make_client(timeout=90)
    model = "openai/gpt-oss-120b"      # the app's model name; on Vertex, ai_client maps it to the strong Gemini model

    def call(prompt: str) -> str:
        r = client.chat.completions.create(model=model, temperature=0, max_completion_tokens=4000,
                                           messages=[{"role": "user", "content": prompt}])
        return r.choices[0].message.content or ""
    return call


@router.post("/api/trials/programs/{pid}/read-with-ai")
def api_read_with_ai(pid: str, request: Request, db=Depends(get_db)):
    """Turn a study's remaining text criteria into rules with a model (protocol text only). Each new rule is marked
    auto-read; anything that doesn't validate stays for a person."""
    user, _ = _user(request, db)
    org = _org(user)
    prog = program(db, org, pid)
    if not prog.get("own"):
        raise HTTPException(status_code=400, detail="Built-in examples can't be changed.")
    before = sum(1 for c in prog["criteria"] if c["type"] == "text")
    if not before:
        return {"read": 0, "left": 0}
    try:
        prog["criteria"] = T.structure_lines_with_model(prog["criteria"], _model_backend())
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"The model didn't answer ({type(e).__name__}). Try again later.")
    prog.pop("own", None)
    _save_program(db, org, user.email, prog)
    db.commit()
    left = sum(1 for c in prog["criteria"] if c["type"] == "text")
    return {"read": before - left, "left": left}


@router.delete("/api/trials/programs/{pid}")
def api_delete_program(pid: str, request: Request, db=Depends(get_db)):
    user, _ = _user(request, db)
    org = _org(user)
    _scoped(db, org)
    n = 0
    for r in db.scalars(select(TrialStore).where(TrialStore.org_key == org, TrialStore.kind == "program", TrialStore.key == pid)):
        db.delete(r)
        n += 1
    db.commit()
    return {"deleted": n}


@router.delete("/api/trials/patients")
def api_delete_patients(request: Request, db=Depends(get_db)):
    """Remove the clinic's uploaded patients (every copy Althais keeps of them). The made-up sample panel stays."""
    user, _ = _user(request, db)
    org = _org(user)
    _scoped(db, org)
    n = 0
    for r in db.scalars(select(TrialStore).where(TrialStore.org_key == org, TrialStore.kind == "patients")):
        db.delete(r)
        n += 1
    _audit(db, org, user.email, "trials.patients_deleted", f"{n} uploaded panel(s) removed")
    db.commit()
    return {"deleted": n}


@router.post("/api/trials/patients")
async def api_patients(request: Request, files: List[UploadFile] = File(...), basis: str = Form("synthetic"),
                       baa_signed: str = Form(""), db=Depends(get_db)):
    """One or more exports (EHR patients, problem list, medicines, lab results; CSV or .xlsx), joined on the patient id.
    Names, MRNs and birth dates are kept only for real patients under a signed BAA, for the clinic's own view."""
    user, _ = _user(request, db)
    org = _org(user)
    if basis not in ("synthetic", "de_identified", "real"):
        raise HTTPException(status_code=400, detail="Say what kind of data this is.")
    if basis == "real" and baa_signed != "yes":
        raise HTTPException(status_code=400, detail="Real patient data needs a signed BAA between the clinic and Althais first.")
    tables, total = [], 0
    for f in files[:8]:
        data = await f.read(MAX_CSV + 1)
        total += len(data)
        if len(data) > MAX_CSV or total > 4 * MAX_CSV:
            raise HTTPException(status_code=413, detail="Too large: up to 5 MB a file.")
        try:
            h, rows = T.read_table(f.filename or "", data)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"{f.filename}: {e}")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"{f.filename}: couldn't read it ({type(e).__name__}). Save it as CSV or .xlsx and try again.")
        tables.append((f.filename or "file", h, rows))
    try:
        pts, report = T.merge_files(tables, identified=(basis == "real"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not pts:
        raise HTTPException(status_code=400, detail="No patients in those files.")
    _scoped(db, org)
    for old in db.scalars(select(TrialStore).where(TrialStore.org_key == org, TrialStore.kind == "patients")):
        db.delete(old)
    db.add(TrialStore(org_key=org, kind="patients", key="panel", title=f"{len(pts)} patients", basis=basis,
                      sealed=_seal([p.to_dict() for p in pts]), created_by=user.email))
    _audit(db, org, user.email, "trials.panel_uploaded", f"{len(pts)} patients, {basis}, {len(tables)} files")
    db.commit()
    return {"patients": len(pts), "basis": basis, "report": report}


def _audit(db, org, who, what, detail):
    try:
        import agent_loop as al
        al.audit(db, org, who, what, detail=detail)
    except Exception:
        pass


@router.post("/api/trials/protocol")
async def api_protocol(request: Request, file: Optional[UploadFile] = File(None), text_: str = Form("", alias="text"),
                       title: str = Form(""), sponsor: str = Form(""), ai: str = Form(""), db=Depends(get_db)):
    """A sponsor's protocol (PDF, .docx, text, or pasted): its inclusion and exclusion criteria become a program.
    With ai=yes, the lines no rule could read go to the model as text (the protocol only: never a patient)."""
    user, _ = _user(request, db)
    org = _org(user)
    if file is not None and file.filename:
        data = await file.read(20 * 1024 * 1024 + 1)
        if len(data) > 20 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Over 20 MB.")
        try:
            body = T.document_text(file.filename, data)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Couldn't read that document ({type(e).__name__}).")
    else:
        body = text_
    if len(body.strip()) < 40:
        raise HTTPException(status_code=400, detail="Upload the protocol, or paste its eligibility section.")
    try:
        prog = T.from_protocol(body, title=title.strip(), sponsor=sponsor.strip())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if any(prog["id"] == e["id"] for e in T.EXAMPLES):
        prog["id"] += "-1"
    read_by_ai = 0
    if ai == "yes":
        before = sum(1 for c in prog["criteria"] if c["type"] == "text")
        try:
            prog["criteria"] = T.structure_lines_with_model(prog["criteria"], _model_backend())
        except Exception:
            pass
        read_by_ai = before - sum(1 for c in prog["criteria"] if c["type"] == "text")
    errs = T.validate(prog)
    if errs:
        raise HTTPException(status_code=400, detail="; ".join(errs))
    _save_program(db, org, user.email, prog)
    db.commit()
    return {"id": prog["id"], "title": prog["title"], "criteria": len(prog["criteria"]), "read_by_ai": read_by_ai,
            "rules": sum(1 for c in prog["criteria"] if c["type"] != "text"),
            "review": sum(1 for c in prog["criteria"] if c["type"] == "text")}


@router.get("/api/trials/export/{pid}.csv")
def api_export(pid: str, request: Request, db=Depends(get_db)):
    """The clinic's own list of candidates, most likely first: who to look at and what still needs checking."""
    user, _ = _user(request, db)
    org = _org(user)
    which = request.query_params.get("panel", "sample")
    pts, basis = panel(db, org, which)
    s = T.screen(program(db, org, pid), pts)
    info = {p.id: p for p in pts}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["rank", "patient_id", "name", "mrn", "age", "sex", "status", "match_score", "still_to_check", "not_met"])
    n = 0
    for r in s["rows"]:
        if r["status"] in ("eligible", "review") or r["near"]:
            p = info[r["patient"]]
            n += 1
            w.writerow([n, p.id, p.display.get("name", ""), p.display.get("mrn", ""), p.age, p.sex,
                        "near miss" if r["near"] else r["status"].replace("_", " "), r["score"], "; ".join(r["unknown"]), "; ".join(r["failed"])])
    _audit(db, org, user.email, "trials.list_exported", f"{pid}: {n} candidates")
    db.commit()
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={**HEADERS, "Content-Disposition": f'attachment; filename="{pid}-candidates.csv"'})


@router.get("/api/trials/prescreen/{pid}.xlsx")
def api_prescreen(pid: str, request: Request, db=Depends(get_db)):
    """The pre-screening log a sponsor asks for: how many patients were screened, how many may qualify, and why the
    rest didn't. No names, MRNs, birth dates or initials: screening numbers, age and sex only."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    user, _ = _user(request, db)
    org = _org(user)
    which = request.query_params.get("panel", "sample")
    pts, basis = panel(db, org, which)
    prog = program(db, org, pid)
    s = T.screen(prog, pts)
    info = {p.id: p for p in pts}
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    bold = Font(bold=True)
    rows = [("Study", prog.get("title")), ("Study id", prog.get("id")), ("Sponsor", prog.get("sponsor") or ""),
            ("Prepared", dt.date.today().isoformat()), ("Patients screened", len(pts)),
            ("May be eligible", s["counts"]["eligible"]), ("Need chart review", s["counts"]["review"]),
            ("Not eligible", s["counts"]["not_eligible"]), ("", ""),
            ("Note", "Screening by the clinic's records against the protocol's criteria. Every candidate is confirmed by "
                     "the site's investigator before contact or consent. No patient identifiers in this file.")]
    for i, (a, b) in enumerate(rows, 1):
        ws.cell(row=i, column=1, value=a).font = bold
        ws.cell(row=i, column=2, value=b)
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 22, 80
    fz = wb.create_sheet("Funnel")
    fz.append(["Criterion", "Side", "Patients ruled out", "Unknown (needs chart review)", "Patients remaining"])
    for c in fz[1]:
        c.font = bold
    for c, f in zip(s["criteria"], s["funnel"][1:]):
        fz.append([c["label"], c["side"], c["fails"], c["unknown"], f["remaining"]])
    fz.column_dimensions["A"].width = 60
    lg = wb.create_sheet("Pre-screening log")
    lg.append(["Screening #", "Age", "Sex", "Outcome", "Match score", "Reason not eligible", "Still to confirm"])
    for c in lg[1]:
        c.font = bold
    for n, r in enumerate(s["rows"], 1):
        p = info[r["patient"]]
        out = {"eligible": "May be eligible", "review": "Needs chart review", "not_eligible": "Not eligible"}[r["status"]]
        lg.append([f"S-{n:04d}", p.age, p.sex, out, r["score"], "; ".join(r["failed"]), "; ".join(r["unknown"])])
    for col, wd in zip("ABCDEFG", (12, 6, 6, 20, 12, 60, 60)):
        lg.column_dimensions[col].width = wd
    out = io.BytesIO()
    wb.save(out)
    _audit(db, org, user.email, "trials.prescreen_exported", f"{pid}: {len(pts)} screened")
    db.commit()
    from fastapi.responses import Response
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={**HEADERS, "Content-Disposition": f'attachment; filename="{pid}-prescreening-log.xlsx"'})


# ── page ──

@router.get("/trials", response_class=HTMLResponse)
def trials_page(request: Request, db=Depends(get_db)):
    user, bounce = _user(request, db, page=True)
    if bounce:
        return bounce
    return HTMLResponse(PAGE, headers=HEADERS)


PAGE = """<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content=noindex><title>Trial and medicine eligibility · Althais</title><style>
:root{--ink:#17202b;--ink2:#465363;--muted:#6b7785;--line:#dfe4ea;--soft:#f4f6f9;--card:#fff;--bg:#eef1f4;--good:#17784a;--good-bg:#e7f4ec;
--warn:#8a5a00;--warn-bg:#fbf3e2;--bad:#9b2c2c;--bad-bg:#fbeaea;--accent:#1d5bb8}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;font-variant-numeric:tabular-nums}
header{background:var(--card);border-bottom:1px solid var(--line);padding:14px 22px;display:flex;align-items:center;gap:14px;flex-wrap:wrap}
header h1{font-size:18px;margin:0;font-weight:600}header .sub{color:var(--muted);font-size:13px}
header .tools{margin-left:auto;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
select,input,button{font:inherit;font-size:13px}select,input[type=text]{height:32px;border:1px solid var(--line);border-radius:8px;padding:0 8px;background:#fff}
button,.btn{height:32px;border:1px solid var(--line);border-radius:8px;background:#fff;padding:0 12px;cursor:pointer;color:var(--ink);text-decoration:none;display:inline-flex;align-items:center}
button.primary{background:var(--ink);color:#fff;border-color:var(--ink)}
main{display:grid;grid-template-columns:330px 1fr;gap:16px;padding:16px 22px;max-width:1400px;margin:0 auto}
@media(max-width:900px){main{grid-template-columns:1fr}}
.list{display:flex;flex-direction:column;gap:8px}.prog{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;cursor:pointer}
.prog.sel{border-color:var(--ink);box-shadow:0 0 0 1px var(--ink)}.prog .t{font-weight:500;font-size:13.5px}.prog .m{font-size:12px;color:var(--muted)}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:999px;background:var(--soft);color:var(--ink2);margin-right:4px}
.tag.med{background:#eef0fb;color:#3a3f8f}.tag.own{background:var(--good-bg);color:var(--good)}
.stack{display:flex;height:6px;border-radius:3px;overflow:hidden;margin-top:6px;background:var(--soft)}.stack i{display:block}
.se{background:#2f9e68}.sr{background:#e0a52a}.sn{background:#cfd6de}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px}
.panel h2{font-size:17px;margin:0 0 2px;font-weight:600}.note{font-size:12.5px;color:var(--ink2);background:var(--soft);border-radius:8px;padding:8px 10px;margin:10px 0}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:12px 0}.tile.nr{background:#eef3fb;color:#1d5bb8}
.mbar{display:inline-block;width:54px;height:6px;border-radius:3px;background:var(--soft);vertical-align:middle;overflow:hidden}.mbar i{display:block;height:6px}.tile{border-radius:10px;padding:10px 12px;cursor:pointer;border:1px solid transparent}
.tile .v{font-size:26px;font-weight:600}.tile .k{font-size:12.5px}.tile.on{border-color:var(--ink)}
.tile.e{background:var(--good-bg);color:var(--good)}.tile.r{background:var(--warn-bg);color:var(--warn)}.tile.n{background:var(--soft);color:var(--ink2)}
h3{font-size:13.5px;margin:18px 0 6px;font-weight:600}
.funnel .row{display:grid;grid-template-columns:minmax(160px,38%) 1fr 48px;gap:8px;align-items:center;font-size:12.5px;margin:3px 0}
.funnel .bar{height:14px;border-radius:3px;background:var(--accent);opacity:.85}.funnel .lbl{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
table{width:100%;border-collapse:collapse;font-size:12.5px}th,td{text-align:left;padding:6px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--ink2);font-size:12px}td.n{text-align:right}
.st{font-size:11.5px;padding:1px 8px;border-radius:999px;white-space:nowrap}.st.eligible{background:var(--good-bg);color:var(--good)}.st.review{background:var(--warn-bg);color:var(--warn)}.st.not_eligible{background:var(--soft);color:var(--ink2)}
.res{font-size:12px}.res.met{color:var(--good)}.res.confirm{color:var(--ink2)}.res.not_met{color:var(--bad)}.res.unknown{color:var(--warn)}
.src{font-size:11.5px;color:var(--muted)}.auto{font-size:10.5px;color:var(--accent)}
tr.pat{cursor:pointer}tr.pat:hover{background:var(--soft)}tr.detail td{background:#fafbfc}
.fine{font-size:12px;color:var(--muted)}dialog{border:1px solid var(--line);border-radius:12px;max-width:640px;width:92%}
textarea{width:100%;min-height:160px;font:12px ui-monospace,monospace;border:1px solid var(--line);border-radius:8px;padding:8px}
.err{color:var(--bad);font-size:12.5px;min-height:18px}

.linkish{background:none;border:0;padding:0;color:#b4322a;text-decoration:underline;cursor:pointer;font:inherit;font-size:12px}</style></head><body>
<header><div><h1>Trial and medicine eligibility</h1><div class=sub>A screening list for clinicians: every match still needs a person to confirm it.</div></div>
<div class=tools><label class=fine>Patients <select id=panelSel><option value=sample>Made-up panel (300)</option><option value=clinic selected>Your uploaded panel</option></select></label>
<button class=primary onclick="openDlg('prot')">Upload a protocol</button><button onclick="openDlg('imp')">Add from ClinicalTrials.gov</button><button onclick="openDlg('up')">Upload patients</button></div></header>
<main><div><div class=fine id=panelInfo style="margin-bottom:8px"></div><div class=list id=list></div></div>
<div class=panel id=detail><p class=fine>Pick a program on the left.</p></div></main>
<dialog id=prot><h3>Upload a sponsor's protocol</h3><p class=fine>PDF, Word (.docx) or text, or paste the eligibility section. Althais finds the
inclusion and exclusion criteria and turns each into a rule; lines no rule can read are listed for a person to check.</p>
<p class=fine>No protocol handy? Try the <a href="/static/demo/example-protocol.pdf" target=_blank>made-up example protocol (PDF)</a>.</p>
<form id=protForm><p><input type=file name=file accept=.pdf,.docx,.txt,.md></p>
<textarea name=text placeholder="Or paste: Inclusion Criteria … Exclusion Criteria …"></textarea>
<p><input type=text name=title placeholder="Study title (optional)" style="width:60%"> <input type=text name=sponsor placeholder="Sponsor (optional)" style="width:35%"></p>
<p class=fine><label><input type=checkbox name=ai value=yes checked> Read the lines rules can't with AI (only the protocol text is sent, never a patient)</label></p>
<div class=err id=protErr></div><button class=primary type=submit>Read protocol</button> <button type=button onclick="prot.close()">Close</button></form></dialog>
<dialog id=imp><h3>Add a study from ClinicalTrials.gov</h3><p class=fine>Only the study id is sent to ClinicalTrials.gov. Age, sex and the criteria lines
that match a known pattern become rules; every other line is shown as "needs review".</p>
<input type=text id=nct placeholder="NCT01234567" style="width:200px"> <button class=primary onclick=doImport()>Add</button>
<p class=fine style="margin-top:12px">No internet from the server? Paste the study's JSON (ClinicalTrials.gov API v2) instead:</p>
<textarea id=studyJson placeholder='{"protocolSection": {...}}'></textarea><div class=err id=impErr></div>
<button onclick="doImport(true)">Add pasted study</button> <button onclick="imp.close()">Close</button></dialog>
<dialog id=up><h3>Upload patients</h3><p class=fine>Your EHR's exports, CSV or Excel, up to 8 files at once. They're joined on the patient id (MRN or id):
<b>patients</b> (id, age or date of birth, sex), <b>problem list</b> (id + ICD-10 code), <b>medicines</b> (id + medication), <b>lab results</b>
(id + test name or LOINC + value + date: the newest counts, e.g. a Quest export). One wide file also works (conditions and meds separated by ;).</p>
<p class=fine>Names, MRNs and birth dates are kept only for <b>real patients with a signed BAA</b>, so your team knows who to call. Otherwise
upload de-identified files: anything identifying is refused.</p><p class=fine>To try it: the made-up clinic's
<a href="/static/demo/ehr-patients.csv">patients</a>, <a href="/static/demo/ehr-problems.csv">problem list</a>,
<a href="/static/demo/ehr-medications.csv">medicines</a> and <a href="/static/demo/quest-labs.csv">lab results</a> (choose "Real" and tick the BAA box to see names: they're invented).</p><form id=upForm><input type=file name=files accept=.csv,.xlsx multiple required>
<p class=fine><label><input type=radio name=basis value=synthetic checked> Made-up</label> <label><input type=radio name=basis value=de_identified> De-identified</label>
<label><input type=radio name=basis value=real> Real (needs a signed BAA)</label> <label><input type=checkbox name=baa_signed value=yes> Our BAA with Althais is signed</label></p>
<div class=err id=upErr></div><button class=primary type=submit>Upload</button> <button type=button onclick="up.close()">Close</button></form></dialog>
<script>
const $=s=>document.querySelector(s), el=(t,c,txt)=>{const e=document.createElement(t);if(c)e.className=c;if(txt!=null)e.textContent=txt;return e};
let sel=null, filter='all', data=null, own=new Set();
const panelQ=()=>'panel='+$('#panelSel').value;
async function j(url,opt){const r=await fetch(url,opt);let b={};try{b=await r.json()}catch(_){}if(!r.ok)throw new Error(b.detail||('Error '+r.status));return b}
async function loadList(){
  const first=!window.__trialsLoaded;window.__trialsLoaded=true;
  let s;try{s=await j('/api/trials/summary?'+(first?'panel=auto':panelQ()))}catch(e){$('#panelInfo').textContent=e.message;if($('#panelSel').value==='sample'&&!first)return;   // the made-up panel failed too: stop, never retry forever
    $('#panelSel').value='sample';return loadList()}
  if(first)$('#panelSel').value=s.panel.which;
  $('#panelInfo').textContent=s.panel.patients+' patients · '+({synthetic:'made-up',de_identified:'de-identified',real:'clinic data'}[s.panel.basis]||s.panel.basis);
  if($('#panelSel').value==='clinic'){const x=document.createElement('button');x.className='linkish';x.textContent='Remove uploaded patients';x.style.marginLeft='8px';
   x.onclick=async()=>{if(!confirm('Remove the '+s.panel.patients+' uploaded patients from Althais? The made-up sample panel stays. This can\u2019t be undone.'))return;
    try{await j('/api/trials/patients',{method:'DELETE'});$('#panelSel').value='sample';loadList()}catch(e){alert(e.message)}};$('#panelInfo').append(' · ',x)}
  const L=$('#list');L.textContent='';own=new Set(s.programs.filter(p=>p.own).map(p=>p.id));
  for(const p of s.programs){const d=el('div','prog'+(p.id===sel?' sel':''));d.onclick=()=>pick(p.id);
    const t=el('div','t');t.append(el('span','tag'+(p.kind==='medicine'?' med':''),p.kind==='medicine'?'Medicine':'Trial'));if(p.own)t.append(el('span','tag own','Yours'));t.append(document.createTextNode(p.title));d.append(t);
    const c=p.counts,tot=c.eligible+c.review+c.not_eligible||1;
    d.append(el('div','m',`${c.eligible} eligible · ${c.review} need review · ${p.id}${p.phase?' · '+p.phase:''}`));
    const st=el('div','stack');for(const[k,cl]of[['eligible','se'],['review','sr'],['not_eligible','sn']]){const i=el('i',cl);i.style.width=(100*c[k]/tot)+'%';st.append(i)}d.append(st);L.append(d)}
  if(!sel&&s.programs.length)pick(s.programs[0].id);}
async function pick(id){sel=id;filter='all';document.querySelectorAll('.prog').forEach(x=>x.classList.remove('sel'));
  try{data=await j('/api/trials/screen/'+encodeURIComponent(id)+'?'+panelQ())}catch(e){$('#detail').textContent=e.message;return}
  loadList();render()}
function render(){const D=$('#detail');D.textContent='';const p=data.program;
  D.append(el('h2',null,p.title));D.append(el('div','fine',[p.id,p.phase,p.sponsor,p.source].filter(Boolean).join(' · ')));
  if(p.note)D.append(el('div','note',p.note));
  const tiles=el('div','tiles');for(const[k,cl,lab]of[['eligible','e','May be eligible'],['review','r','Need chart review'],['near','nr','Near misses (one lab value)'],['not_eligible','n','Not eligible']]){
    const t=el('div','tile '+cl+(filter===k?' on':''));t.onclick=()=>{filter=filter===k?'all':k;render()};t.append(el('div','v',String(data.counts[k]??0)));t.append(el('div','k',lab));tiles.append(t)}D.append(tiles);
  const exp=el('div');exp.style.margin='4px 0 6px';const a1=el('a','btn','Candidate list (CSV)');a1.href='/api/trials/export/'+encodeURIComponent(p.id)+'.csv?'+panelQ();
  const a2=el('a','btn','Pre-screening log for the sponsor (Excel, no identifiers)');a2.href='/api/trials/prescreen/'+encodeURIComponent(p.id)+'.xlsx?'+panelQ();a2.style.marginLeft='8px';exp.append(a1,a2);D.append(exp);
  D.append(el('h3',null,'Funnel: patients left after each criterion'));const F=el('div','funnel');const max=data.funnel[0].remaining||1;
  for(const f of data.funnel){const r=el('div','row');r.append(el('div','lbl',f.label));const b=el('div');const bar=el('div','bar');bar.style.width=Math.max(1,100*f.remaining/max)+'%';b.append(bar);r.append(b);r.append(el('div','n',String(f.remaining)));F.append(r)}D.append(F);
  const texts=data.criteria.filter(c=>c.type==='text').length;
  const h3=el('h3',null,'Criteria');D.append(h3);
  if(texts&&own.has(p.id)){const b=el('button',null,'Read the '+texts+' text criteria with AI');b.style.marginLeft='8px';
    b.title='Only the protocol text is sent to the model, never a patient. New rules are marked for checking.';
    b.onclick=async()=>{b.disabled=true;b.textContent='Reading…';try{const r=await j('/api/trials/programs/'+encodeURIComponent(p.id)+'/read-with-ai',{method:'POST'});
      b.textContent=r.read+' read, '+r.left+' left for a person';pick(p.id)}catch(e){b.textContent=e.message}};h3.append(b)}
  const ct=el('table');ct.innerHTML='<tr><th>Criterion</th><th>Side</th><th class=n>Rule out</th><th class=n>Unknown / to confirm</th></tr>';
  for(const c of data.criteria){const tr=el('tr');const td=el('td');td.append(el('div',null,c.label));if(c.type==='text')td.append(el('div','auto','Not a rule: needs a person'));else if((c.label||'').includes('auto-read'))td.append(el('div','auto','Read from the protocol text: check it'));
    if(c.source)td.append(el('div','src',c.source));tr.append(td);tr.append(el('td',null,c.side));tr.append(el('td','n',String(c.fails)));tr.append(el('td','n',String(c.unknown)));ct.append(tr)}D.append(ct);
  if(data.confirm&&data.confirm.length){const cb=el('div','note');cb.append(el('b',null,'To confirm at screening, for every candidate ('+data.confirm.length+'): '));
    cb.append(document.createTextNode(data.confirm.map(c=>(c.side==='exclusion'?'not: ':'')+(c.source||c.label)).join(' · ')));D.append(cb)}
  D.append(el('h3',null,'Patients, most likely first'));
  const q=el('input');q.type='text';q.placeholder='Find by name, MRN or id';q.oninput=()=>draw(q.value.trim().toUpperCase());D.append(q);
  const pt=el('table');D.append(pt);
  const rows=data.rows;let limit=50;
  const more=el('button',null,'Show more');more.style.marginTop='8px';more.onclick=()=>{limit+=100;draw(q.value.trim().toUpperCase())};
  const anyName=rows.some(r=>(data.patient_info[r.patient]||{}).name);
  function draw(find){pt.textContent='';pt.insertAdjacentHTML('beforeend','<tr><th>#</th><th>Patient</th><th>Age</th><th>Sex</th><th>Match</th><th>Status</th><th>Why</th></tr>');let n=0,hidden=0,rank=0;
    for(const r of rows){rank++;if(filter==='near'?!r.near:(filter!=='all'&&r.status!==filter))continue;const info=data.patient_info[r.patient]||{};
      if(find&&!(r.patient+' '+(info.name||'')+' '+(info.mrn||'')).toUpperCase().includes(find))continue;if(++n>limit){hidden++;continue}
      const tr=el('tr','pat');tr.append(el('td','fine',String(rank)));const nm=el('td');nm.append(el('div',null,info.name||r.patient));
      if(info.name)nm.append(el('div','src',(info.mrn||r.patient)+(info.made_up?' · made-up':'')));tr.append(nm);
      tr.append(el('td',null,String(info.age??'')));tr.append(el('td',null,info.sex||''));
      const m=el('td');const bar=el('div','mbar');const fill=el('i');fill.style.width=r.score+'%';fill.className=r.status==='eligible'?'se':r.status==='review'?'sr':'sn';bar.append(fill);m.append(bar,el('span','fine',' '+r.score));tr.append(m);
      const s=el('td');s.append(el('span','st '+r.status,{eligible:'May be eligible',review:'Needs review',not_eligible:r.near?'Near miss':'Not eligible'}[r.status]));tr.append(s);
      tr.append(el('td','fine',r.status==='not_eligible'?r.failed.join('; '):r.status==='review'?'Missing from the record: '+r.unknown.join('; '):'Every rule met'+(r.confirm?' · confirm '+r.confirm+' protocol item'+(r.confirm>1?'s':''):'')));
      tr.onclick=()=>{const nx=tr.nextSibling;if(nx&&nx.classList.contains('detail')){nx.remove();return}const d=el('tr','detail');const td=el('td');td.colSpan=7;
        for(const c of r.criteria){const line=el('div','res '+c.result,({met:'✓ ',not_met:'✗ ',unknown:'? ',confirm:'• '}[c.result])+c.label+(c.side==='exclusion'?' (exclusion)':'')+(c.result==='confirm'?' (confirm at screening)':''));td.append(line)}d.append(td);tr.after(d)};pt.append(tr)}
    if(!n)pt.insertAdjacentHTML('beforeend','<tr><td colspan=7 class=fine>No patients here.</td></tr>');
    more.textContent='Show more ('+hidden+' more)';more.style.display=hidden?'':'none'}
  D.append(more);draw('')}
function openDlg(id){$('#'+id).showModal()}
async function doImport(pasted){$('#impErr').textContent='';let body;
  if(pasted){try{body={study:JSON.parse($('#studyJson').value)}}catch(_){ $('#impErr').textContent='That isn\\'t valid JSON.';return}}else body={nct:$('#nct').value};
  try{const r=await j('/api/trials/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});imp.close();sel=r.id;await loadList();pick(r.id)}catch(e){$('#impErr').textContent=e.message}}
$('#upForm').addEventListener('submit',async ev=>{ev.preventDefault();$('#upErr').textContent='';
  try{const r=await j('/api/trials/patients',{method:'POST',body:new FormData(ev.target)});
    const rep=r.report||{};$('#upErr').style.color='var(--good)';$('#upErr').textContent=r.patients+' patients from '+(rep.files||[]).map(f=>f.file+' ('+f.kind+', '+f.rows+')').join(', ')+
      ((rep.unmatched_labs||[]).length?'. Labs not used: '+rep.unmatched_labs.join(', '):'')+'.';
    setTimeout(()=>{up.close();$('#upErr').textContent='';$('#upErr').style.color=''},2500);$('#panelSel').value='clinic';sel=null;loadList()}catch(e){$('#upErr').style.color='';$('#upErr').textContent=e.message}});
$('#protForm').addEventListener('submit',async ev=>{ev.preventDefault();$('#protErr').textContent='Reading…';
  try{const r=await j('/api/trials/protocol',{method:'POST',body:new FormData(ev.target)});prot.close();$('#protErr').textContent='';sel=r.id;await loadList();pick(r.id)}
  catch(e){$('#protErr').textContent=e.message}});
$('#panelSel').onchange=()=>{const k=sel;sel=null;loadList().then(()=>k&&pick(k))};
loadList();
</script></body></html>"""
