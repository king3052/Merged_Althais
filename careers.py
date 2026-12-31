"""
careers.py: open roles and job applications.

  GET  /careers/<slug>   a role page: what the role is, plus the application form (templates/careers_role.html)
  POST /careers/apply    saves the application, then emails it to contact@althais.com with the resume attached,
                         and sends the applicant a short confirmation

The Careers page itself (/careers) lists the roles from ROLES below (see explore_pages.py).
Role descriptions are drafts; edit the text in ROLES.
"""

import base64
import datetime as dt
import html
from datetime import timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column

from auth import Base, _email_html, engine, get_db, send_email

router = APIRouter()
_templates = None   # set by main.py

APPLY_TO = "contact@althais.com"
MAX_RESUME = 8 * 1024 * 1024          # 8 MB
RESUME_TYPES = {".pdf", ".doc", ".docx"}

ROLES = {
    "software-engineer": {
        "title": "Software Engineer",
        "team": "Engineering",
        "type": "Full-time",
        "summary": "Build the infrastructure businesses use to create, optimize, and own their intelligence, from the engineering underneath to the product teams use every day.",
        "do": ["Build and ship features across the stack, from Python services to the web product",
               "Design intelligent systems that take on real business workflows end to end",
               "Integrate with the software, databases and healthcare systems our customers run",
               "Work directly with customers, from operations teams to clinicians, to understand their problems",
               "Own what you build, from first idea to production"],
        "look": ["Solid experience building production software, ideally in Python",
                 "Experience with LLMs or AI applications is a plus",
                 "Care for reliability and security, especially with sensitive data",
                 "Comfort in a small, fast-moving team",
                 "Curiosity about how different businesses operate"],
    },
    "gtm-engineer": {
        "title": "GTM Engineer",
        "team": "Go-to-market",
        "type": "Full-time",
        "summary": "Help organizations see what Althais can do for them, pairing technical depth with customer-facing work to turn conversations into deployments.",
        "do": ["Run technical demos and pilots with businesses and healthcare organizations",
               "Build the tools, integrations and automations that make our go-to-market faster",
               "Help prospective customers map their workflows and find the biggest opportunities",
               "Bring what you hear from customers back to the product team",
               "Create materials that explain Althais clearly"],
        "look": ["A technical background: you can write code, work with APIs and automate workflows",
                 "Clear communication with both technical and non-technical people",
                 "Experience in sales engineering, solutions or growth is a plus",
                 "Curiosity about how organizations operate",
                 "A self-starter who likes working in an early-stage team"],
    },
}


class JobApplication(Base):
    """Every application is saved here first, so nothing is lost if the email fails."""
    __tablename__ = "job_applications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(64))
    full_name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str] = mapped_column(String(64), default="")
    location: Mapped[str] = mapped_column(String(255), default="")
    linkedin: Mapped[str] = mapped_column(String(500), default="")
    portfolio: Mapped[str] = mapped_column(String(500), default="")
    resume_name: Mapped[str] = mapped_column(String(255), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.now(timezone.utc))


Base.metadata.create_all(engine)   # creates job_applications if it doesn't exist


@router.get("/careers/{slug}")
def role_page(request: Request, slug: str):
    role = ROLES.get(slug)
    if not role:
        raise HTTPException(status_code=404)
    return _templates.TemplateResponse(request, "careers_role.html", {"role": role, "slug": slug})


@router.post("/careers/apply")
async def apply(
    role: str = Form(...),
    first_name: str = Form(...),
    last_name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(""),
    location: str = Form(""),
    linkedin: str = Form(""),
    portfolio: str = Form(""),
    note: str = Form(""),
    website: str = Form(""),            # hidden field; people never fill it, bots usually do
    resume: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    if website:
        return JSONResponse({"ok": True})
    r = ROLES.get(role)
    name = f"{first_name.strip()} {last_name.strip()}".strip()[:255]
    email = email.strip().lower()[:255]
    if not r or not first_name.strip() or not last_name.strip() or "@" not in email or "." not in email.split("@")[-1]:
        return JSONResponse({"ok": False, "error": "Please add your first and last name and a valid email."}, status_code=400)

    attachments, resume_name = [], ""
    if resume is not None and resume.filename:
        resume_name = resume.filename[-200:]
        ext = "." + resume_name.rsplit(".", 1)[-1].lower() if "." in resume_name else ""
        if ext not in RESUME_TYPES:
            return JSONResponse({"ok": False, "error": "Please attach your resume as a PDF or Word file."}, status_code=400)
        data = await resume.read(MAX_RESUME + 1)
        if len(data) > MAX_RESUME:
            return JSONResponse({"ok": False, "error": "Your resume is over 8 MB. Please attach a smaller file."}, status_code=400)
        attachments.append({"filename": resume_name, "content": base64.b64encode(data).decode()})
    if not resume_name and not linkedin.strip():
        return JSONResponse({"ok": False, "error": "Please attach a resume or add your LinkedIn profile."}, status_code=400)

    fields = {"phone": phone.strip()[:64], "location": location.strip()[:255], "linkedin": linkedin.strip()[:500],
              "portfolio": portfolio.strip()[:500], "note": note.strip()[:5000]}
    db.add(JobApplication(role=role, full_name=name, email=email, resume_name=resume_name, **fields))
    db.commit()

    e = {k: html.escape(v) for k, v in fields.items()}
    n, em, title = html.escape(name), html.escape(email), html.escape(r["title"])
    link = lambda u: f'<a href="{u}">{u}</a>' if u.startswith(("http://", "https://")) else (u or "-")
    send_email(
        APPLY_TO,
        f"New application: {r['title']} — {name}",
        _email_html(
            f"New application: {title}",
            f"""<strong>Name:</strong> {n}<br><strong>Email:</strong> {em}<br><strong>Phone:</strong> {e['phone'] or '-'}<br>
            <strong>Location:</strong> {e['location'] or '-'}<br><strong>LinkedIn:</strong> {link(e['linkedin'])}<br>
            <strong>Portfolio / GitHub:</strong> {link(e['portfolio'])}<br><strong>Resume:</strong> {html.escape(resume_name) or 'not attached'}<br><br>
            <strong>Why Althais:</strong><br>{e['note'].replace(chr(10), '<br>') or '-'}""",
            f"mailto:{em}", f"Reply to {n}", note="The resume, if any, is attached to this email."),
        attachments=attachments, reply_to=email,
    )
    send_email(
        email,
        f"We received your application for {r['title']}",
        _email_html("Thanks for applying to Althais",
                    f"Hi {html.escape(first_name.strip())}, we received your application for <strong>{title}</strong>. We read every application and will be in touch.",
                    "https://althais.com/about", "Read our story", note=""),
    )
    return JSONResponse({"ok": True})
