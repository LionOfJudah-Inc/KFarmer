from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import json
import os
import re
import smtplib
import urllib.request

from models import OutboxMessage, db
from observability import logger


def has_email_provider():
    """Return True if at least one HTTP or SMTP email provider is configured."""
    return bool(
        (os.environ.get("BREVO_API_KEY") or "").strip()
        or (os.environ.get("RESEND_API_KEY") or "").strip()
        or (os.environ.get("SMTP_PASS") or "").strip()
    )


def _parse_sender(sender_raw):
    raw = (sender_raw or "KFarmer Support <supportkfarmer@gmail.com>").strip()
    m = re.match(r"^(.*?)<([^>]+)>$", raw)
    if m:
        name = m.group(1).strip().strip('"') or "KFarmer Support"
        email = m.group(2).strip()
        return name, email
    return "KFarmer Support", raw


def enqueue_email(to_email, subject, text_body, html_body=None):
    """Queue an outbound email inside the active DB transaction via Transactional Outbox."""
    payload = {
        "to_email": to_email,
        "subject": subject,
        "text_body": text_body,
        "html_body": html_body,
    }
    msg = OutboxMessage(
        event_type="SEND_EMAIL",
        payload=json.dumps(payload),
        is_dispatched=False,
    )
    db.session.add(msg)
    return msg


def enqueue_outbox_event(event_type, payload_dict):
    """Queue a generic non-email external integration event in Transactional Outbox."""
    msg = OutboxMessage(
        event_type=str(event_type)[:100],
        payload=json.dumps(payload_dict or {}),
        is_dispatched=False,
    )
    db.session.add(msg)
    return msg


def _send_via_brevo(to_email, subject, text_body, html_body=None):
    api_key = (os.environ.get("BREVO_API_KEY") or "").strip()
    if not api_key:
        return False
    sender_name, sender_email = _parse_sender(os.environ.get("BREVO_FROM") or os.environ.get("SMTP_FROM"))
    body = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": text_body or "",
    }
    if html_body:
        body["htmlContent"] = html_body
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        ok = 200 <= resp.status < 300
        if ok:
            logger.info(f"Brevo email delivered to {to_email}")
        return ok


def _send_via_resend(to_email, subject, text_body, html_body=None):
    api_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not api_key:
        return False
    sender_from = (
        os.environ.get("RESEND_FROM")
        or os.environ.get("SMTP_FROM")
        or "KFarmer <onboarding@resend.dev>"
    ).strip()
    body = {
        "from": sender_from,
        "to": [to_email],
        "subject": subject,
        "text": text_body or "",
    }
    if html_body:
        body["html"] = html_body
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        ok = 200 <= resp.status < 300
        if ok:
            logger.info(f"Resend email delivered to {to_email}")
        return ok


def send_smtp_email(to_email, subject, text_body, html_body=None):
    """Deliver an email via SMTP (STARTTLS 587 or SSL 465)."""
    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER", "supportkfarmer@gmail.com")
    smtp_pass = (os.environ.get("SMTP_PASS") or "").strip()
    smtp_from = os.environ.get("SMTP_FROM", "KFarmer Support <supportkfarmer@gmail.com>")
    if not smtp_pass:
        return False

    mime_msg = MIMEMultipart("alternative")
    mime_msg["Subject"] = subject
    mime_msg["From"] = smtp_from
    mime_msg["To"] = to_email
    mime_msg.attach(MIMEText(text_body or "", "plain", "utf-8"))
    if html_body:
        mime_msg.attach(MIMEText(html_body, "html", "utf-8"))

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=10) as server:
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [to_email], mime_msg.as_string())
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [to_email], mime_msg.as_string())
    logger.info(f"SMTP email delivered to {to_email}")
    return True


def send_email_message(to_email, subject, text_body, html_body=None):
    """Attempt HTTPS email providers first, then SMTP fallback."""
    if (os.environ.get("BREVO_API_KEY") or "").strip():
        return _send_via_brevo(to_email, subject, text_body, html_body=html_body)
    if (os.environ.get("RESEND_API_KEY") or "").strip():
        return _send_via_resend(to_email, subject, text_body, html_body=html_body)
    if (os.environ.get("SMTP_PASS") or "").strip():
        return send_smtp_email(to_email, subject, text_body, html_body=html_body)
    return False


def deliver_outbox_message(outbox_id):
    """Deliver a committed OutboxMessage outside open DB locks."""
    msg = db.session.get(OutboxMessage, outbox_id)
    if not msg or msg.is_dispatched:
        return bool(msg and msg.is_dispatched)
    try:
        data = json.loads(msg.payload)
        if msg.event_type == "SEND_EMAIL":
            ok = send_email_message(
                to_email=data["to_email"],
                subject=data["subject"],
                text_body=data.get("text_body", ""),
                html_body=data.get("html_body"),
            )
        elif msg.event_type == "SEND_PUSH":
            from webpush import send_web_push_to_user

            ok = send_web_push_to_user(
                user_id=data["user_id"],
                title=data.get("title", "KFarmer Alert"),
                body=data.get("body", ""),
                url=data.get("url", "/"),
            )
        else:
            ok = True
        msg.attempts = int(msg.attempts or 0) + 1
        if ok:
            msg.is_dispatched = True
            msg.dispatched_at = datetime.now(timezone.utc)
            msg.last_error = None
        else:
            msg.last_error = "Delivery returned False"
        db.session.commit()
        return bool(ok)
    except Exception as exc:
        db.session.rollback()
        try:
            row = db.session.get(OutboxMessage, outbox_id)
            if row:
                row.attempts = int(row.attempts or 0) + 1
                row.last_error = str(exc)[:255]
                db.session.commit()
        except Exception:
            db.session.rollback()
        logger.warning(f"Outbox delivery failed id={outbox_id}: {exc}")
        return False
