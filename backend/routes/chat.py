from datetime import datetime, timezone
import os
import time
import uuid

from flask import Blueprint, Response, jsonify, request
from sqlalchemy import func

from models import (
    ChatMessage,
    ChatThread,
    FlagTarget,
    ModerationFlag,
    Product,
    SellerProfile,
    SupportTicket,
    UploadedDocument,
    User,
    UserBlock,
    UserRole,
    db,
)
from presence import is_user_active_on_site
from routes.helpers import get_block_status, is_thread_participant, resolve_user_avatar, user_display_name
from webpush import enqueue_web_push
from security import (
    format_utc_iso,
    normalize_unicode,
    paginate_keyset,
    rate_limit,
    require_idempotency,
    token_required,
    validate_and_sanitize_upload,
)
from storage import read_document_bytes, resolve_media_url, store_document

chat_bp = Blueprint("chat", __name__)

REPORT_CATEGORIES = {
    "scam_fraud": "Scam or Financial Fraud",
    "fake_produce": "Fake, Misrepresented, or Non-existent Produce",
    "spoiled_delivery": "Spoiled or Decayed Delivery (Fair Trade Violation)",
    "banned_chemicals": "Banned Agro-Chemicals, Toxic Inputs, or Illicit Content",
    "spam_abuse": "Spam, Threats, or Abusive Communication",
    "off_platform_diversion": "Off-Platform Payment Diversion / Extortion",
    "impersonation": "Identity Theft / Impersonation",
    "other": "Other Policy Violation",
}


def _merge_buyer_seller_threads(buyer_id, seller_id, new_product_id=None):
    existing = (
        ChatThread.query.filter_by(buyer_id=buyer_id, seller_id=seller_id)
        .order_by(ChatThread.updated_at.desc(), ChatThread.id.desc())
        .all()
    )
    if not existing:
        thread = ChatThread(buyer_id=buyer_id, seller_id=seller_id, product_id=new_product_id)
        db.session.add(thread)
        db.session.commit()
        return thread
    primary = existing[0]
    changed = False
    if len(existing) > 1:
        dup_ids = [t.id for t in existing[1:]]
        ChatMessage.query.filter(ChatMessage.thread_id.in_(dup_ids)).update(
            {"thread_id": primary.id}, synchronize_session=False
        )
        for dup in existing[1:]:
            db.session.delete(dup)
        changed = True
    if new_product_id and int(primary.product_id or 0) != int(new_product_id):
        primary.product_id = int(new_product_id)
        changed = True
    if changed:
        primary.updated_at = datetime.now(timezone.utc)
        db.session.commit()
    return primary


@chat_bp.route("/api/chat/thread", methods=["POST"])
@rate_limit(30, 900, "create_thread")
@token_required
def create_thread(current_user):
    data = request.get_json(silent=True) or {}
    try:
        product_id = int(data.get("product_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid product_id is required."}), 400
    product = Product.query.get_or_404(product_id)
    seller_prof = db.session.get(SellerProfile, product.seller_id)
    if seller_prof and int(seller_prof.user_id) == int(current_user.id):
        return jsonify({"error": "You cannot start a chat with yourself."}), 400
    if seller_prof:
        blocked_by_me, blocked_by_partner = get_block_status(current_user.id, seller_prof.user_id)
        if blocked_by_me:
            return jsonify({"error": "You have blocked this seller. Unblock them to message."}), 403
        if blocked_by_partner:
            return jsonify({"error": "Cannot start chat because this user has blocked messaging."}), 403
    thread = _merge_buyer_seller_threads(current_user.id, product.seller_id, new_product_id=product.id)
    return jsonify({"thread_id": thread.id}), 200


@chat_bp.route("/api/chat/threads", methods=["GET"])
@token_required
def get_threads(current_user):
    seller_prof_id = current_user.seller_profile.id if current_user.seller_profile else -1
    base_q = ChatThread.query.filter(
        (ChatThread.buyer_id == current_user.id) | (ChatThread.seller_id == seller_prof_id)
    )
    page = paginate_keyset(base_q, ChatThread.id, request.args.get("cursor_id"), request.args.get("limit", 40))
    threads = page.items
    if not threads:
        return jsonify([]), 200

    thread_ids = [t.id for t in threads]
    product_ids = list({t.product_id for t in threads if t.product_id})
    seller_ids = list({t.seller_id for t in threads if t.seller_id})
    buyer_ids = list({t.buyer_id for t in threads if t.buyer_id and int(t.buyer_id) != int(current_user.id)})

    products_map = {p.id: p for p in Product.query.filter(Product.id.in_(product_ids)).all()} if product_ids else {}
    sellers_map = {s.id: s for s in SellerProfile.query.filter(SellerProfile.id.in_(seller_ids)).all()} if seller_ids else {}
    seller_uids = list({s.user_id for s in sellers_map.values() if s and s.user_id})
    all_partner_uids = list(set(buyer_ids) | set(seller_uids))
    partner_users_map = {u.id: u for u in User.query.filter(User.id.in_(all_partner_uids)).all()} if all_partner_uids else {}

    partner_uids = set()
    for t in threads:
        if int(t.buyer_id) == int(current_user.id):
            sp = sellers_map.get(t.seller_id)
            if sp and sp.user_id:
                partner_uids.add(int(sp.user_id))
        elif t.buyer_id:
            partner_uids.add(int(t.buyer_id))

    blocked_by_me_set, blocked_by_partner_set = set(), set()
    if partner_uids:
        p_list = list(partner_uids)
        blocks = UserBlock.query.filter(
            ((UserBlock.blocker_id == current_user.id) & (UserBlock.blocked_id.in_(p_list)))
            | ((UserBlock.blocked_id == current_user.id) & (UserBlock.blocker_id.in_(p_list)))
        ).all()
        for blk in blocks:
            if int(blk.blocker_id) == int(current_user.id):
                blocked_by_me_set.add(int(blk.blocked_id))
            else:
                blocked_by_partner_set.add(int(blk.blocker_id))

    unread_map = dict(
        db.session.query(ChatMessage.thread_id, func.count(ChatMessage.id))
        .filter(
            ChatMessage.thread_id.in_(thread_ids),
            ChatMessage.sender_id != current_user.id,
            ChatMessage.is_read == False,
            ChatMessage.deleted_by_recipient == False,
            ChatMessage.deleted_for_everyone == False,
        )
        .group_by(ChatMessage.thread_id)
        .all()
    )

    # Fetch ONLY the latest message ID per thread via SQL aggregation (no full-table scan)
    latest_subq = (
        db.session.query(ChatMessage.thread_id, func.max(ChatMessage.id).label("max_id"))
        .filter(ChatMessage.thread_id.in_(thread_ids))
        .group_by(ChatMessage.thread_id)
        .subquery()
    )
    last_msgs = (
        db.session.query(ChatMessage)
        .join(latest_subq, ChatMessage.id == latest_subq.c.max_id)
        .all()
    )
    last_msgs_by_thread = {m.thread_id: m for m in last_msgs}

    preview_labels = {"audio": "[Voice Note]", "video": "[Video]", "file": "[Document]", "image": "[Photo]"}
    result = []
    for t in threads:
        p = products_map.get(t.product_id)
        seller_prof = sellers_map.get(t.seller_id)
        if int(current_user.id) == int(t.buyer_id):
            partner_name = seller_prof.business_name if seller_prof else "Seller"
            partner_user_id = seller_prof.user_id if seller_prof else None
            partner_u = partner_users_map.get(partner_user_id) if partner_user_id else None
            pic = resolve_user_avatar(partner_u, seller_prof)
        else:
            buyer_user = partner_users_map.get(t.buyer_id)
            partner_name = (buyer_user.full_name or buyer_user.email) if buyer_user else "User"
            partner_user_id = buyer_user.id if buyer_user else None
            pic = resolve_user_avatar(buyer_user, buyer_user.seller_profile if buyer_user else None)

        last_msg = last_msgs_by_thread.get(t.id)
        last_msg_at = last_msg.created_at if last_msg else t.updated_at
        last_preview = ""
        if last_msg:
            if last_msg.deleted_for_everyone:
                last_preview = "This message was deleted"
            elif last_msg.message:
                last_preview = last_msg.message
            elif last_msg.image_filename:
                last_preview = preview_labels.get(last_msg.attachment_type or "image", "[Attachment]")

        p_uid_int = int(partner_user_id) if partner_user_id else None
        b_me = bool(p_uid_int and p_uid_int in blocked_by_me_set)
        b_partner = bool(p_uid_int and p_uid_int in blocked_by_partner_set)
        result.append({
            "thread_id": t.id,
            "product_id": t.product_id,
            "product_name": p.name if p else "Deleted Product",
            "product_price_ghs": round(p.price_pesewas / 100, 2) if (p and p.price_pesewas) else 0,
            "partner_name": partner_name,
            "partner_user_id": partner_user_id,
            "partner_avatar_url": resolve_media_url(pic),
            "partner_online": is_user_active_on_site(partner_user_id),
            "last_message": last_preview,
            "last_message_at": format_utc_iso(last_msg_at),
            "unread_count": int(unread_map.get(t.id, 0) or 0),
            "is_blocked": bool(b_me or b_partner),
            "blocked_by_me": b_me,
            "blocked_by_partner": b_partner,
            "is_seller": int(current_user.id) != int(t.buyer_id),
        })
    return jsonify(result), 200


@chat_bp.route("/api/chat/unread-count", methods=["GET"])
@token_required
def get_chat_unread_count(current_user):
    seller_prof_id = current_user.seller_profile.id if current_user.seller_profile else -1
    thread_ids = [
        r[0]
        for r in db.session.query(ChatThread.id)
        .filter((ChatThread.buyer_id == current_user.id) | (ChatThread.seller_id == seller_prof_id))
        .all()
    ]
    if not thread_ids:
        return jsonify({"unread_count": 0}), 200
    cnt = ChatMessage.query.filter(
        ChatMessage.thread_id.in_(thread_ids),
        ChatMessage.sender_id != current_user.id,
        ChatMessage.is_read == False,
        ChatMessage.deleted_by_recipient == False,
        ChatMessage.deleted_for_everyone == False,
    ).count()
    return jsonify({"unread_count": cnt}), 200


@chat_bp.route("/api/chat/thread/<int:thread_id>", methods=["GET"])
@token_required
def get_thread_detail(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    if not is_thread_participant(t, current_user):
        return jsonify({"error": "Forbidden: Not a participant in this conversation."}), 403
    p = db.session.get(Product, t.product_id)
    seller_prof = db.session.get(SellerProfile, t.seller_id)
    if int(current_user.id) == int(t.buyer_id):
        partner_name = seller_prof.business_name if seller_prof else "Seller"
        partner_user_id = seller_prof.user_id if seller_prof else None
        partner_u = db.session.get(User, partner_user_id) if partner_user_id else None
        pic = resolve_user_avatar(partner_u, seller_prof)
        partner_seller_id = seller_prof.id if seller_prof else None
    else:
        buyer_u = db.session.get(User, t.buyer_id)
        partner_name = (buyer_u.full_name or buyer_u.email) if buyer_u else "User"
        partner_user_id = buyer_u.id if buyer_u else None
        pic = resolve_user_avatar(buyer_u, buyer_u.seller_profile if buyer_u else None)
        partner_seller_id = buyer_u.seller_profile.id if (buyer_u and buyer_u.seller_profile) else None

    b_me, b_partner = get_block_status(current_user.id, partner_user_id)
    return jsonify({
        "thread_id": t.id,
        "product_id": t.product_id,
        "product_is_active": bool(p and p.is_active),
        "seller_id": t.seller_id,
        "buyer_id": t.buyer_id,
        "is_seller": int(current_user.id) != int(t.buyer_id),
        "product_name": p.name if p else "Market Product",
        "product_price_ghs": round(p.price_pesewas / 100, 2) if (p and p.price_pesewas) else 0,
        "seller_name": seller_prof.business_name if seller_prof else "Seller",
        "partner_name": partner_name,
        "partner_user_id": partner_user_id,
        "partner_seller_id": partner_seller_id,
        "partner_avatar_url": resolve_media_url(pic),
        "partner_online": is_user_active_on_site(partner_user_id),
        "is_blocked": bool(b_me or b_partner),
        "blocked_by_me": b_me,
        "blocked_by_partner": b_partner,
        "region": seller_prof.region if seller_prof else "Ghana",
    }), 200


@chat_bp.route("/api/chat/messages/<int:thread_id>", methods=["GET"])
@token_required
def get_messages(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    if not is_thread_participant(t, current_user):
        return jsonify({"error": "Forbidden: Not a participant in this conversation."}), 403

    unread_msgs = ChatMessage.query.filter(
        ChatMessage.thread_id == thread_id,
        ChatMessage.sender_id != current_user.id,
        ChatMessage.is_read == False,
    ).all()
    if unread_msgs:
        for msg in unread_msgs:
            msg.is_read = True
        db.session.commit()

    after_id = request.args.get("after_id")
    cursor_id = request.args.get("cursor_id")
    q = ChatMessage.query.filter_by(thread_id=thread_id)
    if after_id and str(after_id).isdigit():
        messages = q.filter(ChatMessage.id > int(after_id)).order_by(ChatMessage.id.asc()).limit(100).all()
    else:
        page = paginate_keyset(q, ChatMessage.id, cursor_id, request.args.get("limit", 80))
        messages = list(reversed(page.items))

    out = []
    for m in messages:
        is_sender = int(m.sender_id) == int(current_user.id)
        if (is_sender and m.deleted_by_sender) or (not is_sender and m.deleted_by_recipient):
            continue
        if m.deleted_for_everyone:
            out.append({
                "id": m.id,
                "sender_id": m.sender_id,
                "message": "This message was deleted",
                "deleted_for_everyone": True,
                "image_filename": None,
                "image_url": None,
                "attachment_type": None,
                "attachment_name": None,
                "attachment_url": None,
                "created_at": format_utc_iso(m.created_at),
            })
            continue
        att_type = m.attachment_type or ("image" if m.image_filename else None)
        att_url = f"/api/chat/file/{m.image_filename}" if m.image_filename else None
        out.append({
            "id": m.id,
            "sender_id": m.sender_id,
            "message": m.message,
            "deleted_for_everyone": False,
            "image_filename": m.image_filename,
            "image_url": (f"/api/chat/image/{m.image_filename}" if (m.image_filename and att_type == "image") else None),
            "attachment_type": att_type,
            "attachment_name": m.attachment_name or m.image_filename,
            "attachment_url": att_url,
            "created_at": format_utc_iso(m.created_at),
        })
    return jsonify(out), 200


@chat_bp.route("/api/chat/messages/<int:thread_id>/send", methods=["POST"])
@rate_limit(60, 60, "chat_send")
@token_required
@require_idempotency
def send_chat_message(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    if not is_thread_participant(t, current_user):
        return jsonify({"error": "Forbidden: Not a participant in this conversation."}), 403

    seller_prof = db.session.get(SellerProfile, t.seller_id)
    partner_uid = seller_prof.user_id if (int(t.buyer_id) == int(current_user.id) and seller_prof) else t.buyer_id
    b_me, b_partner = get_block_status(current_user.id, partner_uid)
    if b_me or b_partner:
        return jsonify({"error": "Messaging disabled because one participant has blocked the other."}), 403

    data = request.get_json(silent=True) or {}
    message = normalize_unicode(data.get("message") or "")
    if len(message) > 4000:
        return jsonify({"error": "Message cannot exceed 4000 characters."}), 400
    att_filename = normalize_unicode(data.get("image_filename") or "") or None
    if not message and not att_filename:
        return jsonify({"error": "Message text or attachment is required."}), 400

    att_type = None
    att_name = None
    if att_filename:
        doc = UploadedDocument.query.filter_by(
            filename=os.path.basename(att_filename),
            scope="private_chat",
            owner_user_id=current_user.id,
        ).first()
        if not doc:
            return jsonify({"error": "Invalid or unauthorized chat attachment reference."}), 403
        doc.thread_id = t.id
        att_filename = doc.filename
        att_type = normalize_unicode(data.get("attachment_type") or "")[:20] or (
            "image" if (doc.content_type or "").startswith("image/") else "file"
        )
        att_name = normalize_unicode(data.get("attachment_name") or doc.filename)[:255]

    now_utc = datetime.now(timezone.utc)
    new_msg = ChatMessage(
        thread_id=t.id,
        sender_id=current_user.id,
        message=message,
        image_filename=att_filename,
        attachment_type=att_type,
        attachment_name=att_name,
        is_read=False,
        created_at=now_utc,
    )
    db.session.add(new_msg)
    t.updated_at = now_utc
    if partner_uid:
        sender_label = user_display_name(current_user)
        preview = (message or "").strip()[:140] or (
            f"Sent a {att_type}" if att_type else "New message"
        )
        enqueue_web_push(partner_uid, f"Message from {sender_label}", preview, url="/chat")
    db.session.commit()

    att_url = f"/api/chat/file/{att_filename}" if att_filename else None
    return jsonify({
        "id": new_msg.id,
        "thread_id": t.id,
        "sender_id": current_user.id,
        "message": message,
        "image_filename": att_filename,
        "image_url": f"/api/chat/image/{att_filename}" if (att_filename and att_type == "image") else None,
        "attachment_type": att_type,
        "attachment_name": att_name,
        "attachment_url": att_url,
        "created_at": format_utc_iso(now_utc),
    }), 201


@chat_bp.route("/api/chat/messages/<int:msg_id>/delete", methods=["POST"])
@token_required
@require_idempotency
def delete_chat_message(current_user, msg_id):
    msg = ChatMessage.query.get_or_404(msg_id)
    thread = db.session.get(ChatThread, msg.thread_id)
    if not is_thread_participant(thread, current_user):
        return jsonify({"error": "Forbidden: Not a participant in this conversation."}), 403
    data = request.get_json(silent=True) or {}
    scope = normalize_unicode(data.get("scope") or "me").lower()
    if scope not in ("me", "everyone"):
        return jsonify({"error": "Delete scope must be 'me' or 'everyone'."}), 400
    is_sender = int(msg.sender_id) == int(current_user.id)
    if scope == "everyone":
        if not is_sender:
            return jsonify({"error": "Only the sender can delete a message for everyone."}), 403
        msg.deleted_for_everyone = True
        msg.message = ""
        msg.image_filename = None
        msg.attachment_type = None
        msg.attachment_name = None
    elif is_sender:
        msg.deleted_by_sender = True
    else:
        msg.deleted_by_recipient = True
    db.session.commit()
    return jsonify({"message": "Message deleted.", "message_id": msg.id, "scope": scope}), 200


@chat_bp.route("/api/chat/threads/<int:thread_id>/read", methods=["POST"])
@token_required
def mark_thread_read(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    if not is_thread_participant(t, current_user):
        return jsonify({"error": "Forbidden"}), 403
    ChatMessage.query.filter(
        ChatMessage.thread_id == thread_id,
        ChatMessage.sender_id != current_user.id,
        ChatMessage.is_read == False,
    ).update({"is_read": True}, synchronize_session=False)
    db.session.commit()
    return jsonify({"message": "Marked as read"}), 200


@chat_bp.route("/api/chat/upload-image", methods=["POST"])
@rate_limit(20, 900, "chat_image")
@token_required
def upload_chat_image(current_user):
    return _save_chat_attachment(current_user, images_only=True)


@chat_bp.route("/api/chat/upload-file", methods=["POST"])
@rate_limit(20, 900, "chat_file")
@token_required
def upload_chat_file(current_user):
    return _save_chat_attachment(current_user, images_only=False)


def _save_chat_attachment(current_user, images_only=False):
    file_obj = request.files.get("file") or request.files.get("image") or request.files.get("audio")
    kind = "image" if images_only else "chat"
    try:
        sanitized = validate_and_sanitize_upload(file_obj, kind, 8 * 1024 * 1024)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    unique_name = f"chat_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:12]}_{sanitized.filename}"[:255]
    store_document(
        unique_name,
        sanitized.data,
        sanitized.content_type,
        owner_user_id=current_user.id,
        scope="private_chat",
        encrypt=True,
    )
    db.session.commit()
    return jsonify({
        "filename": unique_name,
        "url": f"/api/chat/image/{unique_name}" if sanitized.attachment_type == "image" else f"/api/chat/file/{unique_name}",
        "attachment_type": sanitized.attachment_type,
        "attachment_name": sanitized.filename,
    }), 201


@chat_bp.route("/api/chat/image/<path:filename>", methods=["GET"])
@token_required
def serve_chat_image(current_user, filename):
    return _serve_private_chat_file(current_user, filename, force_download=False)


@chat_bp.route("/api/chat/file/<path:filename>", methods=["GET"])
@token_required
def serve_chat_file(current_user, filename):
    return _serve_private_chat_file(current_user, filename, force_download=None)


def _serve_private_chat_file(current_user, filename, force_download=None):
    safe_name = os.path.basename(filename or "").strip()
    if not safe_name:
        return jsonify({"error": "Forbidden attachment access."}), 403
    doc = UploadedDocument.query.filter_by(filename=safe_name, scope="private_chat").first()
    if not doc:
        return jsonify({"error": "Attachment not found."}), 404

    authorized = (
        current_user.role == UserRole.ADMIN
        or (doc.owner_user_id is not None and int(doc.owner_user_id) == int(current_user.id))
    )
    if not authorized and doc.thread_id:
        thread = db.session.get(ChatThread, doc.thread_id)
        authorized = is_thread_participant(thread, current_user)
    if not authorized:
        msg = ChatMessage.query.filter_by(image_filename=safe_name).first()
        if msg:
            thread = db.session.get(ChatThread, msg.thread_id)
            authorized = is_thread_participant(thread, current_user)
    if not authorized:
        return jsonify({"error": "Forbidden attachment access."}), 403

    raw = read_document_bytes(doc)
    inline_safe = {"image/png", "image/jpeg", "image/webp", "audio/ogg", "audio/wav", "audio/mpeg", "audio/mp4", "audio/webm", "video/mp4", "video/quicktime", "video/webm"}
    disp = "inline" if (force_download is False or (force_download is None and doc.content_type in inline_safe)) else "attachment"
    return Response(
        raw,
        mimetype=doc.content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'{disp}; filename="{safe_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@chat_bp.route("/api/inbox", methods=["GET"])
@token_required
def get_inbox(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must be a seller."}), 403
    threads = ChatThread.query.filter_by(seller_id=current_user.seller_profile.id).order_by(ChatThread.id.desc()).limit(100).all()
    result = []
    for thread in threads:
        product = db.session.get(Product, thread.product_id)
        buyer = db.session.get(User, thread.buyer_id)
        if not product or not buyer:
            continue
        latest_msg = ChatMessage.query.filter_by(thread_id=thread.id).order_by(ChatMessage.id.desc()).first()
        result.append({
            "is_product_active": product.is_active,
            "product_id": product.id,
            "product_name": product.name,
            "buyer_id": buyer.id,
            "buyer_email": buyer.email,
            "date": (thread.updated_at.strftime("%Y-%m-%d") if thread.updated_at else datetime.now(timezone.utc).strftime("%Y-%m-%d")),
            "message": latest_msg.message if latest_msg else "Started a negotiation chat.",
        })
    return jsonify(result), 200


@chat_bp.route("/api/my-notices", methods=["GET"])
@token_required
def get_my_notices(current_user):
    rows = SupportTicket.query.filter_by(user_id=current_user.id).order_by(SupportTicket.id.desc()).limit(100).all()
    items = []
    for t in rows:
        subj = t.subject or ""
        raw_msg = t.message or ""
        if subj.startswith("[ANNOUNCEMENT:") or subj.endswith("Responded to Your Review"):
            continue
        is_admin = raw_msg.startswith("[ADMIN MESSAGE]:")
        clean_msg = raw_msg.replace("[ADMIN MESSAGE]:", "", 1).strip() if is_admin else raw_msg
        items.append({
            "id": t.id,
            "sender": "admin" if is_admin else "user",
            "subject": subj,
            "message": clean_msg,
            "is_read": True if not is_admin else bool(t.is_read_by_user),
            "created_at": format_utc_iso(t.created_at),
        })
    return jsonify(items), 200


@chat_bp.route("/api/my-notices/read", methods=["POST"])
@token_required
def mark_my_notices_read(current_user):
    updated = SupportTicket.query.filter(
        SupportTicket.user_id == current_user.id,
        SupportTicket.message.startswith("[ADMIN MESSAGE]:"),
        ~SupportTicket.subject.startswith("[ANNOUNCEMENT:"),
        ~SupportTicket.subject.endswith("Responded to Your Review"),
        SupportTicket.is_read_by_user == False,
    ).update({"is_read_by_user": True}, synchronize_session=False)
    db.session.commit()
    return jsonify({"message": "Admin notices marked as read.", "updated": int(updated or 0)}), 200


@chat_bp.route("/api/my-notices/reply", methods=["POST"])
@rate_limit(20, 900, "admin_reply")
@token_required
@require_idempotency
def reply_to_admin_notices(current_user):
    data = request.get_json(silent=True) or {}
    msg_text = normalize_unicode(data.get("message") or "")
    subj_text = normalize_unicode(data.get("subject") or "Reply to KFarmer Administration")[:150]
    if not msg_text:
        return jsonify({"error": "Message content is required."}), 400
    if len(msg_text) > 2000:
        return jsonify({"error": "Message cannot exceed 2000 characters."}), 400
    ticket = SupportTicket(
        user_id=current_user.id,
        subject=subj_text or "Reply to KFarmer Administration",
        message=msg_text,
        is_resolved=False,
        is_read_by_user=True,
    )
    db.session.add(ticket)
    db.session.commit()
    return jsonify({
        "id": ticket.id,
        "sender": "user",
        "subject": ticket.subject,
        "message": ticket.message,
        "is_read": True,
        "created_at": format_utc_iso(ticket.created_at),
    }), 201


@chat_bp.route("/api/support", methods=["POST"])
@rate_limit(10, 900, "support")
@token_required
@require_idempotency
def create_support_ticket(current_user):
    data = request.get_json(silent=True) or {}
    subject = normalize_unicode(data.get("subject") or "")[:150]
    message = normalize_unicode(data.get("message") or "")
    if not subject or not message:
        return jsonify({"error": "Subject and Message required"}), 400
    if len(message) > 3000:
        return jsonify({"error": "Message cannot exceed 3000 characters."}), 400
    db.session.add(SupportTicket(user_id=current_user.id, subject=subject, message=message, is_read_by_user=True))
    db.session.commit()
    return jsonify({"message": "Ticket securely transmitted to Admin HQ."}), 201


@chat_bp.route("/api/report", methods=["POST"])
@rate_limit(10, 900, "report")
@token_required
@require_idempotency
def report_target(current_user):
    if request.content_type and "multipart/form-data" in request.content_type:
        target_type_raw = normalize_unicode(request.form.get("type") or "")
        target_id_raw = request.form.get("target_id")
        category = normalize_unicode(request.form.get("category") or "")
        reason = normalize_unicode(request.form.get("reason") or "")
        evidence_file_obj = request.files.get("evidence")
    else:
        data = request.get_json(silent=True) or {}
        target_type_raw = normalize_unicode(data.get("type") or "")
        target_id_raw = data.get("target_id")
        category = normalize_unicode(data.get("category") or "")
        reason = normalize_unicode(data.get("reason") or "")
        evidence_file_obj = None

    if not target_type_raw or not target_id_raw:
        return jsonify({"error": "Target type and target_id are required."}), 400
    try:
        flag_target = FlagTarget(target_type_raw)
        target_id = int(target_id_raw)
    except Exception:
        return jsonify({"error": "Invalid report target or target_id."}), 400

    if not category or category not in REPORT_CATEGORIES:
        return jsonify({
            "error": "A valid violation category must be selected.",
            "allowed_categories": list(REPORT_CATEGORIES.keys()),
        }), 400
    if not reason:
        return jsonify({"error": "Please provide specific details explaining the violation."}), 400

    if flag_target == FlagTarget.PRODUCT:
        if not db.session.get(Product, target_id):
            return jsonify({"error": "Reported product listing does not exist."}), 404
    elif flag_target == FlagTarget.SELLER:
        sp = db.session.get(SellerProfile, target_id)
        if not sp:
            return jsonify({"error": "Reported seller account does not exist."}), 404
        if int(sp.user_id) == int(current_user.id):
            return jsonify({"error": "You cannot file a moderation report against yourself."}), 400
    elif flag_target == FlagTarget.USER:
        if int(current_user.id) == target_id:
            return jsonify({"error": "You cannot file a moderation report against yourself."}), 400
        if not db.session.get(User, target_id):
            return jsonify({"error": "Reported user account does not exist."}), 404

    saved_evidence_name = None
    if evidence_file_obj and evidence_file_obj.filename:
        try:
            sanitized = validate_and_sanitize_upload(evidence_file_obj, "evidence", 10 * 1024 * 1024)
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400
        saved_evidence_name = f"flag_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:6]}_{sanitized.filename}"[:255]
        store_document(
            saved_evidence_name,
            sanitized.data,
            sanitized.content_type,
            owner_user_id=current_user.id,
            scope="private_evidence",
            encrypt=True,
        )

    new_flag = ModerationFlag(
        reporter_id=current_user.id,
        target_type=flag_target,
        target_id=target_id,
        category=category,
        reason=reason,
        evidence_file=saved_evidence_name,
    )
    db.session.add(new_flag)
    db.session.commit()
    return jsonify({
        "message": "Report submitted successfully to administration for review.",
        "flag_id": new_flag.id,
    }), 201
