from datetime import datetime, timezone
from html import escape as html_escape

from mailer import deliver_outbox_message, enqueue_email, has_email_provider
from webpush import enqueue_web_push
from models import (
    Order,
    Product,
    SellerProfile,
    SupportTicket,
    UserBlock,
    db,
)
from security import normalize_unicode
from storage import resolve_media_url

_ORDER_CODE_MOD = 9000000
_ORDER_CODE_MUL = 2654437
_ORDER_CODE_OFF = 1482911
_ORDER_CODE_INV = pow(_ORDER_CODE_MUL, -1, _ORDER_CODE_MOD)


def format_order_code(order_id):
    """Format an integer order.id deterministically as Order:XXXXXXX."""
    if not order_id:
        return "Order:0000000"
    num = 1000000 + ((int(order_id) * _ORDER_CODE_MUL + _ORDER_CODE_OFF) % _ORDER_CODE_MOD)
    return f"Order:{num}"


def resolve_order_by_ref(raw_ref):
    """Resolve either Order:XXXXXXX or integer order_id safely."""
    s = str(raw_ref or "").strip()
    if not s:
        return None
    if s.lower().startswith("order:"):
        s = s.split(":", 1)[1].strip()
    if s.startswith("#"):
        s = s[1:].strip()
    if not s.isdigit():
        return None
    val = int(s)
    if 1000000 <= val < 10000000:
        decoded_id = ((val - 1000000 - _ORDER_CODE_OFF) * _ORDER_CODE_INV) % _ORDER_CODE_MOD
        if decoded_id > 0:
            found = db.session.get(Order, decoded_id)
            if found:
                return found
    return db.session.get(Order, val)


def user_display_name(user_obj):
    if not user_obj:
        return "KFarmer Member"
    name = (user_obj.full_name or "").strip()
    if name:
        return name
    if user_obj.email:
        return user_obj.email.split("@")[0]
    return "KFarmer Member"


def resolve_user_avatar(user_obj, seller_prof=None):
    """Return profile picture reference from User or linked SellerProfile."""
    if user_obj and getattr(user_obj, "profile_picture", None):
        return user_obj.profile_picture
    if seller_prof and getattr(seller_prof, "profile_picture", None):
        return seller_prof.profile_picture
    return None


def notify_user_from_admin(user_obj, subject, message_text, email_subject=None):
    """Persist an official admin/system notice and queue email delivery via Transactional Outbox."""
    if not user_obj:
        return None, False
    subj = normalize_unicode(subject or "Official Message from Administration")[:150]
    body_txt = normalize_unicode(message_text or "")
    if not body_txt:
        return None, False

    notice = SupportTicket(
        user_id=user_obj.id,
        subject=subj,
        message=f"[ADMIN MESSAGE]: {body_txt}",
        is_resolved=True,
        is_read_by_user=False,
    )
    db.session.add(notice)
    push_msg = enqueue_web_push(user_obj.id, subj, body_txt[:180], url="/chat")

    queued = False
    outbox_id = None
    push_outbox_id = None
    if push_msg is not None:
        db.session.flush()
        push_outbox_id = push_msg.id
    if user_obj.email and has_email_provider():
        mail_subj = normalize_unicode(email_subject or f"KFarmer: {subj}")[:200]
        greeting = user_display_name(user_obj)
        lower_b = body_txt.lower()
        if lower_b.startswith("dear ") or lower_b.startswith("hello "):
            plain_body = f"{body_txt}\n\n--\nKFarmer Administration & Support"
        else:
            plain_body = f"Hello {greeting},\n\n{body_txt}\n\n--\nKFarmer Administration & Support"
        html_body = (
            "<div>"
            "<h2>KFarmer Administration</h2>"
            f"<p><strong>{html_escape(subj)}</strong></p>"
            f"<p>{html_escape(body_txt)}</p>"
            "<hr>"
            "<p>You can also read this notice inside your KFarmer Messages &amp; Inbox.</p>"
            "</div>"
        )
        outbox = enqueue_email(user_obj.email, mail_subj, plain_body, html_body=html_body)
        db.session.flush()
        outbox_id = outbox.id
        queued = True

    db.session.commit()
    if push_outbox_id:
        try:
            deliver_outbox_message(push_outbox_id)
        except Exception:
            pass
    if outbox_id and has_email_provider():
        sent = deliver_outbox_message(outbox_id)
        return notice, bool(sent)
    return notice, queued


def get_block_status(user_id_a, user_id_b):
    """Return (blocked_by_a, blocked_by_b) between two user IDs."""
    if not user_id_a or not user_id_b:
        return False, False
    uid_a, uid_b = int(user_id_a), int(user_id_b)
    blocked_by_me = bool(UserBlock.query.filter_by(blocker_id=uid_a, blocked_id=uid_b).first())
    blocked_by_partner = bool(UserBlock.query.filter_by(blocker_id=uid_b, blocked_id=uid_a).first())
    return blocked_by_me, blocked_by_partner


def is_product_featured(product, now_utc=None):
    feat = getattr(product, "featured_until", None)
    if not feat:
        return False
    now = now_utc or datetime.now(timezone.utc)
    if feat.tzinfo is None:
        feat = feat.replace(tzinfo=timezone.utc)
    return feat > now


def effective_product_price_pesewas(product, now_utc=None):
    """Return active flash deal price if valid and unexpired, else regular price."""
    now = now_utc or datetime.now(timezone.utc)
    disc = getattr(product, "discount_price_pesewas", None)
    exp = getattr(product, "discount_expires_at", None)
    if exp and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if disc and (not exp or exp > now):
        return int(disc)
    return int(product.price_pesewas or 0)


def get_product_gallery_urls(product):
    """Return ordered list of up to 5 resolved image URLs for a produce listing."""
    refs = []
    seen = set()
    for row in getattr(product, "images", None) or []:
        ref = (getattr(row, "image_ref", None) or "").strip()
        if ref and ref not in seen:
            seen.add(ref)
            refs.append(ref)
    if getattr(product, "image_filename", None):
        primary = product.image_filename.strip()
        if primary and primary not in seen:
            refs.insert(0, primary)
    return [u for u in (resolve_media_url(r) for r in refs[:5]) if u]


def is_thread_participant(thread, user):
    if not thread or not user:
        return False
    if int(thread.buyer_id) == int(user.id):
        return True
    sp = user.seller_profile
    return bool(sp and int(sp.id) == int(thread.seller_id))
