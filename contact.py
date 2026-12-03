"""
contact.py: the Contact Us page and its form.

  GET  /contact          cream page like Join Althais: ways to reach us on the left, a message form on the right
  POST /contact/message  saves the message, emails it to contact@althais.com (reply goes to the sender),
                         and sends the sender a short confirmation
"""

import datetime as dt
import html
from datetime import timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse
from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column

from auth import Base, _email_html, engine, get_db, send_email

router = APIRouter()
_templates = None   # set by main.py

CONTACT_TO = "contact@althais.com"
TOPICS = ["Book a demo", "Pricing", "Partnerships", "Careers", "Support", "Something else"]


class ContactMessage(Base):
    """Every message is saved here first, so nothing is lost if the email fails."""
    __tablename__ = "contact_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255))
    organization: Mapped[str] = mapped_column(String(255), default="")
    topic: Mapped[str] = mapped_column(String(64), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.now(timezone.utc))


Base.metadata.create_all(engine)   # creates contact_messages if it doesn't exist


@router.get("/contact")
def contact_page(request: Request):
    return _templates.TemplateResponse(request, "contact_v2.html", {"topics": TOPICS})


@router.post("/contact/message")
def contact_message(
    full_name: str = Form(...),
    email: str = Form(...),
    organization: str = Form(""),
    topic: str = Form(""),
    message: str = Form(...),
    website: str = Form(""),            # hidden field; people never fill it, bots usually do
    db: Session = Depends(get_db),
):
    if website:
        return JSONResponse({"ok": True})
    full_name, email = full_name.strip()[:255], email.strip().lower()[:255]
    organization, message = organization.strip()[:255], message.strip()[:5000]
    topic = topic if topic in TOPICS else ""
    if not full_name or "@" not in email or "." not in email.split("@")[-1] or not message:
        return JSONResponse({"ok": False, "error": "Please add your name, a valid email and a message."}, status_code=400)

    db.add(ContactMessage(full_name=full_name, email=email, organization=organization, topic=topic, message=message))
    db.commit()

    n, e, o, t = (html.escape(v) for v in (full_name, email, organization, topic))
    send_email(
        CONTACT_TO,
        f"New message{(' · ' + topic) if topic else ''}: {full_name}",
        _email_html(
            "New message from the website",
            f"""<strong>Name:</strong> {n}<br><strong>Email:</strong> {e}<br><strong>Organization:</strong> {o or '-'}<br>
            <strong>Topic:</strong> {t or '-'}<br><br><strong>Message:</strong><br>{html.escape(message).replace(chr(10), '<br>')}""",
            f"mailto:{e}", f"Reply to {n}", note=""),
        reply_to=email,
    )
    send_email(
        email,
        "We received your message",
        _email_html("Thanks for reaching out to Althais",
                    f"Hi {n}, we received your message and will reply within one business day.",
                    "https://althais.com", "Visit Althais", note=""),
    )
    return JSONResponse({"ok": True})
