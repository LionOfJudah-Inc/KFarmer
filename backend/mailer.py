import json
import os
import smtplib
import threading
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from models import db, OutboxMessage
from utils import logger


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


def send_smtp_email(to_email, subject, text_body, html_body=None):
    """Deliver an email via STARTTLS SMTP without holding database row locks."""
    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER", "supportkfarmer@gmail.com")
    smtp_pass = os.environ.get("SMTP_PASS", "")
    smtp_from = os.environ.get("SMTP_FROM", "KFarmer Support <supportkfarmer@gmail.com>")

    if not smtp_pass:
        logger.warning("SMTP_PASS not set; email kept in outbox")
        return False

    mime_msg = MIMEMultipart("alternative")
    mime_msg["Subject"] = subject
    mime_msg["From"] = smtp_from
    mime_msg["To"] = to_email
    mime_msg.attach(MIMEText(text_body or "", "plain", "utf-8"))
    if html_body:
        mime_msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(smtp_user, smtp_pass)
        server.sendmail(smtp_user, [to_email], mime_msg.as_string())

    logger.info(f"Outbox email delivered to {to_email}")
    return True


def dispatch_outbox_async(flask_app, outbox_id):
    """Dispatch a committed OutboxMessage asynchronously in a background daemon thread."""
    def _worker():
        with flask_app.app_context():
            try:
                msg = db.session.get(OutboxMessage, outbox_id)
                if not msg or msg.is_dispatched:
                    return
                data = json.loads(msg.payload)
                sent = send_smtp_email(
                    to_email=data["to_email"],
                    subject=data["subject"],
                    text_body=data.get("text_body", ""),
                    html_body=data.get("html_body"),
                )
                if sent:
                    msg.is_dispatched = True
                    db.session.commit()
            except Exception as exc:
                db.session.rollback()
                logger.error(f"Outbox dispatch failed for message {outbox_id}: {exc}")

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread
