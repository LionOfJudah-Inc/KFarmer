import base64
import json
import os
import re
import smtplib
import threading
import urllib.error
import urllib.request
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from models import db, OutboxMessage
from utils import logger


def has_email_provider():
    """Return True if at least one HTTP or SMTP email provider is configured."""
    return bool(
        (os.environ.get("BREVO_API_KEY") or "").strip()
        or (os.environ.get("RESEND_API_KEY") or "").strip()
        or (os.environ.get("SMTP_PASS") or "").strip()
    )


def has_sms_provider():
    """Return True if an SMS gateway API key is configured."""
    arkesel = bool((os.environ.get("ARKESEL_API_KEY") or "").strip())
    hubtel = bool(
        (os.environ.get("HUBTEL_CLIENT_ID") or "").strip()
        and (os.environ.get("HUBTEL_CLIENT_SECRET") or "").strip()
    )
    return arkesel or hubtel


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


def _send_via_brevo(to_email, subject, text_body, html_body=None):
    api_key = (os.environ.get("BREVO_API_KEY") or "").strip()
    if not api_key:
        return False
    sender_name, sender_email = _parse_sender(
        os.environ.get("BREVO_FROM") or os.environ.get("SMTP_FROM")
    )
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
        logger.warning("SMTP_PASS not set; SMTP email skipped")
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
    """Attempt HTTPS email providers first (works on Render Free tier), then SMTP fallback."""
    if (os.environ.get("BREVO_API_KEY") or "").strip():
        return _send_via_brevo(to_email, subject, text_body, html_body=html_body)
    if (os.environ.get("RESEND_API_KEY") or "").strip():
        return _send_via_resend(to_email, subject, text_body, html_body=html_body)
    if (os.environ.get("SMTP_PASS") or "").strip():
        return send_smtp_email(to_email, subject, text_body, html_body=html_body)
    logger.warning("No email provider configured (BREVO_API_KEY, RESEND_API_KEY, or SMTP_PASS).")
    return False


def send_sms_message(to_phone_e164, message):
    """Deliver an SMS message using Arkesel or Hubtel HTTPS API."""
    arkesel_key = (os.environ.get("ARKESEL_API_KEY") or "").strip()
    if arkesel_key:
        sender_id = (os.environ.get("ARKESEL_SENDER_ID") or "KFarmer").strip()[:11]
        payload = {
            "sender": sender_id,
            "message": message,
            "recipients": [str(to_phone_e164).lstrip("+")],
        }
        req = urllib.request.Request(
            "https://sms.arkesel.com/api/v2/sms/send",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "api-key": arkesel_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                ok = 200 <= resp.status < 300
                if ok:
                    logger.info(f"Arkesel SMS delivered to {to_phone_e164}")
                return ok
        except Exception as exc:
            logger.error(f"Arkesel SMS failed for {to_phone_e164}: {exc}")
            return False

    hubtel_id = (os.environ.get("HUBTEL_CLIENT_ID") or "").strip()
    hubtel_secret = (os.environ.get("HUBTEL_CLIENT_SECRET") or "").strip()
    if hubtel_id and hubtel_secret:
        auth_b64 = base64.b64encode(f"{hubtel_id}:{hubtel_secret}".encode("utf-8")).decode("ascii")
        payload = {
            "From": (os.environ.get("ARKESEL_SENDER_ID") or "KFarmer").strip()[:11],
            "To": str(to_phone_e164).lstrip("+"),
            "Content": message,
        }
        req = urllib.request.Request(
            "https://smsc.hubtel.com/v1/messages/send",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Basic {auth_b64}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                ok = 200 <= resp.status < 300
                if ok:
                    logger.info(f"Hubtel SMS delivered to {to_phone_e164}")
                return ok
        except Exception as exc:
            logger.error(f"Hubtel SMS failed for {to_phone_e164}: {exc}")
            return False

    logger.warning("No SMS provider configured (ARKESEL_API_KEY or HUBTEL_CLIENT_ID/SECRET).")
    return False


def deliver_email_now(outbox_id):
    """Synchronously attempt delivery of a committed OutboxMessage and mark dispatched on success."""
    try:
        msg = db.session.get(OutboxMessage, outbox_id)
        if not msg:
            return False
        if msg.is_dispatched:
            return True
        data = json.loads(msg.payload)
        sent = send_email_message(
            to_email=data["to_email"],
            subject=data["subject"],
            text_body=data.get("text_body", ""),
            html_body=data.get("html_body"),
        )
        if sent:
            msg.is_dispatched = True
            db.session.commit()
        return bool(sent)
    except Exception as exc:
        db.session.rollback()
        logger.error(f"Synchronous email delivery failed for outbox {outbox_id}: {exc}")
        return False


def dispatch_outbox_async(flask_app, outbox_id):
    """Dispatch a committed OutboxMessage asynchronously in a background daemon thread."""
    def _worker():
        with flask_app.app_context():
            deliver_email_now(outbox_id)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread
