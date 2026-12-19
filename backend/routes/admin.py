from datetime import datetime, timedelta, timezone
import os
import uuid

from flask import Blueprint, Response, jsonify, request

from crypto import decrypt_text
from ledger import record_escrow_refund, record_escrow_release
from models import (
    Announcement,
    Category,
    MarketPriceAlert,
    ModerationFlag,
    Order,
    OrderDispute,
    OrderStatus,
    Product,
    Review,
    SavedItem,
    SellerProfile,
    SupportTicket,
    UploadedDocument,
    User,
    db,
)
from observability import logger
from presence import get_live_site_pulse_counts, is_user_active_on_site
from routes.chat import REPORT_CATEGORIES
from routes.helpers import format_order_code, notify_user_from_admin
from security import (
    admin_required,
    format_utc_iso,
    normalize_unicode,
    paginate_keyset,
    require_idempotency,
)
from storage import read_document_bytes

admin_bp = Blueprint("admin", __name__)


def _notify_user_suspension(user_obj):
    msg = (
        "Your KFarmer account has been suspended by Administration due to a platform policy review. "
        "While suspended, you cannot sign in or trade on the marketplace."
    )
    return notify_user_from_admin(user_obj, "Account Suspended", msg, email_subject="KFarmer Account Suspended")


def _notify_user_reactivation(user_obj):
    msg = (
        "Good news! Your KFarmer account has been reactivated by Administration. "
        "You can now sign in and resume trading on KFarmer."
    )
    return notify_user_from_admin(user_obj, "Account Reactivated", msg, email_subject="KFarmer Account Reactivated")


@admin_bp.route("/api/admin/pulse", methods=["GET"])
@admin_required
def admin_get_pulse(current_user):
    live = get_live_site_pulse_counts()
    open_tickets = SupportTicket.query.filter(
        SupportTicket.is_resolved == False,
        ~SupportTicket.message.startswith("[ADMIN MESSAGE]:"),
        ~SupportTicket.subject.startswith("[ANNOUNCEMENT:"),
    ).count()
    return jsonify({
        "online_now": live["online_now"],
        "online_members": live["online_members"],
        "online_guests": live["online_guests"],
        "active_accounts": User.query.filter_by(is_active=True, is_deleted=False).count(),
        "pending_sellers": SellerProfile.query.filter_by(is_approved=False).count(),
        "open_flags": ModerationFlag.query.filter_by(is_resolved=False).count(),
        "open_disputes": OrderDispute.query.filter_by(status="open").count(),
        "pending_price_alerts": MarketPriceAlert.query.filter_by(status="pending").count(),
        "open_tickets": open_tickets,
    }), 200


@admin_bp.route("/api/admin/sellers", methods=["GET"])
@admin_required
def admin_get_sellers(current_user):
    page = paginate_keyset(
        SellerProfile.query, SellerProfile.id, request.args.get("cursor_id"), request.args.get("limit", 100)
    )
    return jsonify([
        {
            "id": s.id,
            "user_id": s.user_id,
            "name": s.business_name,
            "business_name": s.business_name,
            "seller_type": s.seller_type.value if hasattr(s.seller_type, "value") else str(s.seller_type),
            "region": s.region or "Unknown",
            "approved": s.is_approved,
            "is_approved": s.is_approved,
            "verified": s.is_verified,
            "is_verified": s.is_verified,
            "business_certificate": s.business_certificate,
            "profile_picture": s.profile_picture,
            "user_email": s.user.email if s.user else "Unknown",
            "user_name": s.user.full_name if s.user else "Unknown",
        }
        for s in page.items
    ]), 200


@admin_bp.route("/api/admin/sellers/<int:seller_id>/approve", methods=["POST"])
@admin_required
def admin_approve_seller(current_user, seller_id):
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_approved = True
    owner = db.session.get(User, seller.user_id)
    _, email_sent = notify_user_from_admin(
        owner,
        "Shop / Seller Application Approved",
        f"Congratulations! Your seller storefront '{seller.business_name}' has been approved.",
        email_subject=f"KFarmer Storefront Approved - '{seller.business_name}'",
    )
    return jsonify({
        "message": f"Seller '{seller.business_name}' approved successfully.",
        "email_sent": email_sent,
    }), 200


@admin_bp.route("/api/admin/sellers/<int:seller_id>/reject", methods=["POST"])
@admin_required
def admin_reject_seller(current_user, seller_id):
    seller = SellerProfile.query.get_or_404(seller_id)
    data = request.get_json(silent=True) or {}
    reason = normalize_unicode(data.get("reason") or "")
    reason_suffix = f" Reason: {reason}" if reason else ""
    seller.is_approved = False
    Product.query.filter_by(seller_id=seller.id).update({"is_active": False}, synchronize_session=False)
    owner = db.session.get(User, seller.user_id)
    _, email_sent = notify_user_from_admin(
        owner,
        "Storefront Approval Revoked",
        f"Your seller storefront '{seller.business_name}' approval has been revoked.{reason_suffix}",
        email_subject=f"KFarmer Storefront Status Update - '{seller.business_name}'",
    )
    return jsonify({
        "message": f"Seller '{seller.business_name}' approval revoked.",
        "email_sent": email_sent,
    }), 200


@admin_bp.route("/api/admin/sellers/<int:seller_id>/decline", methods=["POST"])
@admin_required
def admin_decline_seller(current_user, seller_id):
    seller = SellerProfile.query.get_or_404(seller_id)
    if Order.query.filter_by(seller_id=seller.id).first():
        return jsonify({"error": "Cannot delete seller profile with order history; revoke approval instead."}), 409
    biz_name = seller.business_name
    owner = db.session.get(User, seller.user_id)
    data = request.get_json(silent=True) or {}
    reason = normalize_unicode(data.get("reason") or "")
    for p in Product.query.filter_by(seller_id=seller.id).all():
        SavedItem.query.filter_by(product_id=p.id).delete()
        db.session.delete(p)
    db.session.delete(seller)
    email_sent = False
    if owner:
        reason_suffix = f" Reason: {reason}" if reason else ""
        _, email_sent = notify_user_from_admin(
            owner,
            "Shop / Seller Application Declined",
            f"Your seller application for '{biz_name}' was declined.{reason_suffix}",
            email_subject=f"KFarmer Shop Application Update - '{biz_name}'",
        )
    else:
        db.session.commit()
    return jsonify({"message": f"Seller application '{biz_name}' declined and removed.", "email_sent": email_sent}), 200


@admin_bp.route("/api/admin/verify/<int:seller_id>", methods=["POST"])
@admin_required
def admin_verify_seller(current_user, seller_id):
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_verified = True
    seller.is_approved = True
    owner = db.session.get(User, seller.user_id)
    _, email_sent = notify_user_from_admin(
        owner,
        "Verified Seller Badge Granted",
        f"Your storefront '{seller.business_name}' has been officially verified by KFarmer Administration.",
    )
    return jsonify({"message": f"Seller '{seller.business_name}' granted Verification Badge.", "email_sent": email_sent}), 200


@admin_bp.route("/api/admin/unverify/<int:seller_id>", methods=["POST"])
@admin_required
def admin_unverify_seller(current_user, seller_id):
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_verified = False
    owner = db.session.get(User, seller.user_id)
    _, email_sent = notify_user_from_admin(
        owner,
        "Verification Badge Removed",
        f"The Verified Seller badge has been removed from '{seller.business_name}'.",
    )
    return jsonify({"message": f"Verification Badge removed from '{seller.business_name}'.", "email_sent": email_sent}), 200


@admin_bp.route("/api/admin/reviews", methods=["GET"])
@admin_required
def admin_get_reviews(current_user):
    page = paginate_keyset(Review.query, Review.id, request.args.get("cursor_id"), request.args.get("limit", 50))
    return jsonify([{"id": r.id, "rating": r.rating, "comment": r.comment} for r in page.items]), 200


@admin_bp.route("/api/admin/reviews/<int:review_id>", methods=["DELETE"])
@admin_required
def admin_delete_review(current_user, review_id):
    review = Review.query.get_or_404(review_id)
    db.session.delete(review)
    db.session.commit()
    return jsonify({"message": "Review deleted."}), 200


@admin_bp.route("/api/admin/documents/<path:filename>", methods=["GET"])
@admin_required
def admin_view_document(current_user, filename):
    safe_name = os.path.basename(filename or "").strip()
    if not safe_name:
        return jsonify({"error": "Invalid document name."}), 400
    doc = UploadedDocument.query.filter_by(filename=safe_name).first()
    if not doc:
        return jsonify({"error": "Document file not found."}), 404
    raw = read_document_bytes(doc)
    is_img = (doc.content_type or "").startswith("image/")
    disp = "inline" if is_img else "attachment"
    return Response(
        raw,
        mimetype=doc.content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'{disp}; filename="{safe_name}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@admin_bp.route("/api/admin/flags", methods=["GET"])
@admin_required
def admin_get_flags(current_user):
    page = paginate_keyset(
        ModerationFlag.query, ModerationFlag.id, request.args.get("cursor_id"), request.args.get("limit", 100)
    )
    results = []
    for f in page.items:
        reporter = db.session.get(User, f.reporter_id)
        t_type = f.target_type.value if hasattr(f.target_type, "value") else str(f.target_type)
        target_name, target_email, target_user_id = f"ID #{f.target_id}", None, None
        if t_type == "user":
            tu = db.session.get(User, f.target_id)
            if tu:
                target_name, target_email, target_user_id = (tu.full_name or tu.email), tu.email, tu.id
        elif t_type == "seller":
            sp = db.session.get(SellerProfile, f.target_id)
            if sp:
                target_name = sp.business_name
                if sp.user:
                    target_email, target_user_id = sp.user.email, sp.user.id
        elif t_type == "product":
            prod = db.session.get(Product, f.target_id)
            if prod:
                target_name = prod.name
                sp = db.session.get(SellerProfile, prod.seller_id)
                if sp and sp.user:
                    target_email, target_user_id = sp.user.email, sp.user.id

        results.append({
            "id": f.id,
            "target": t_type,
            "target_id": f.target_id,
            "target_name": target_name,
            "target_email": target_email,
            "target_user_id": target_user_id,
            "reporter_id": f.reporter_id,
            "reporter_name": (reporter.full_name or reporter.email) if reporter else "Unknown",
            "reporter_email": reporter.email if reporter else None,
            "category": f.category,
            "category_label": REPORT_CATEGORIES.get(f.category, f.category or "General"),
            "reason": f.reason,
            "evidence_file": f.evidence_file,
            "resolved": f.is_resolved,
            "created_at": format_utc_iso(f.created_at),
        })
    return jsonify(results), 200


@admin_bp.route("/api/admin/flags/<int:flag_id>/resolve", methods=["POST"])
@admin_required
def admin_resolve_flag(current_user, flag_id):
    flag = ModerationFlag.query.get_or_404(flag_id)
    flag.is_resolved = True
    db.session.commit()
    return jsonify({"message": "Report marked resolved."}), 200


@admin_bp.route("/api/admin/support", methods=["GET"])
@admin_required
def admin_get_support(current_user):
    q = SupportTicket.query.filter(
        ~SupportTicket.message.startswith("[ADMIN MESSAGE]:"),
        ~SupportTicket.subject.startswith("[ANNOUNCEMENT:"),
    )
    page = paginate_keyset(q, SupportTicket.id, request.args.get("cursor_id"), request.args.get("limit", 100))
    res = []
    for t in page.items:
        u = db.session.get(User, t.user_id)
        res.append({
            "id": t.id,
            "subject": t.subject,
            "message": t.message,
            "resolved": t.is_resolved,
            "email": u.email if u else "Unknown",
        })
    return jsonify(res), 200


@admin_bp.route("/api/admin/support/<int:ticket_id>/reply", methods=["POST"])
@admin_required
def admin_reply_support(current_user, ticket_id):
    ticket = SupportTicket.query.get_or_404(ticket_id)
    data = request.get_json(silent=True) or {}
    reply_text = normalize_unicode(data.get("reply") or data.get("message") or "")
    ticket.is_resolved = True
    email_sent = False
    if reply_text:
        target_user = db.session.get(User, ticket.user_id)
        _, email_sent = notify_user_from_admin(
            target_user,
            f"Re: {ticket.subject}"[:150],
            reply_text,
            email_subject=f"KFarmer Support Reply: {ticket.subject}",
        )
    else:
        db.session.commit()
    return jsonify({"message": "Reply delivered and ticket marked resolved.", "email_sent": email_sent}), 200


@admin_bp.route("/api/admin/users", methods=["GET"])
@admin_required
def admin_get_users(current_user):
    page = paginate_keyset(User.query, User.id, request.args.get("cursor_id"), request.args.get("limit", 100))
    result = []
    for u in page.items:
        sp = u.seller_profile
        p_count = Product.query.filter_by(seller_id=sp.id).count() if sp else 0
        status = "deleted" if u.is_deleted else ("active" if u.is_active else "suspended")
        dob_plain = decrypt_text(u.dob_enc, aad=f"user_dob:{u.email}") if u.dob_enc else "Not set"
        result.append({
            "id": u.id,
            "email": u.email,
            "full_name": u.full_name or "",
            "dob": dob_plain or "Not set",
            "gender": u.gender or "Not specified",
            "region": (sp.region if sp and sp.region else u.region) or "Ghana",
            "role": u.role.value,
            "is_active": u.is_active,
            "is_deleted": u.is_deleted,
            "status": status,
            "created_at": format_utc_iso(u.created_at),
            "is_seller": sp is not None,
            "business_name": sp.business_name if sp else None,
            "seller_type": sp.seller_type.value if sp else None,
            "is_verified": sp.is_verified if sp else False,
            "product_count": p_count,
        })
    return jsonify(result), 200


@admin_bp.route("/api/admin/users/<int:user_id>", methods=["DELETE"])
@admin_required
def admin_delete_user(current_user, user_id):
    if int(current_user.id) == int(user_id):
        return jsonify({"error": "You cannot delete your own admin account."}), 400
    target_user = db.session.get(User, user_id)
    if not target_user:
        return jsonify({"error": "User not found."}), 404

    permanent = request.args.get("permanent", "false").lower() == "true"
    target_user.is_deleted = True
    target_user.is_active = False
    target_user.token_version = int(getattr(target_user, "token_version", 1) or 1) + 1
    if target_user.seller_profile:
        Product.query.filter_by(seller_id=target_user.seller_profile.id).update(
            {"is_active": False}, synchronize_session=False
        )
    if permanent:
        # Anonymize PII while preserving immutable ledger/order history
        target_user.email = f"purged_{target_user.id}_{uuid.uuid4().hex[:8]}@deleted.kfarmer.local"
        target_user.full_name = "Purged User"
        target_user.dob_enc = None
        target_user.phone_enc = None
        target_user.phone_hash = None
        target_user.profile_picture = None
    db.session.commit()
    return jsonify({
        "message": (
            "User PII permanently purged while preserving audit ledger."
            if permanent
            else f"User {target_user.email} moved to Deleted Users archive."
        ),
        "is_deleted": True,
    }), 200


@admin_bp.route("/api/admin/users/<int:user_id>/restore", methods=["POST"])
@admin_required
def admin_restore_user(current_user, user_id):
    target_user = User.query.get_or_404(user_id)
    target_user.is_deleted = False
    target_user.is_active = True
    if target_user.seller_profile and target_user.seller_profile.is_approved:
        Product.query.filter_by(seller_id=target_user.seller_profile.id).update(
            {"is_active": True}, synchronize_session=False
        )
    _, email_sent = _notify_user_reactivation(target_user)
    return jsonify({"message": f"User {target_user.email} restored to Active Users.", "email_sent": email_sent}), 200


@admin_bp.route("/api/admin/users/<int:user_id>/toggle-status", methods=["POST"])
@admin_required
def admin_toggle_user_status(current_user, user_id):
    if int(current_user.id) == int(user_id):
        return jsonify({"error": "You cannot deactivate your own admin account."}), 400
    target = User.query.get_or_404(user_id)
    target.is_active = not target.is_active
    if not target.is_active:
        target.token_version = int(getattr(target, "token_version", 1) or 1) + 1
        if target.seller_profile:
            Product.query.filter_by(seller_id=target.seller_profile.id).update(
                {"is_active": False}, synchronize_session=False
            )
        _, email_sent = _notify_user_suspension(target)
    else:
        if target.seller_profile and target.seller_profile.is_approved:
            Product.query.filter_by(seller_id=target.seller_profile.id).update(
                {"is_active": True}, synchronize_session=False
            )
        _, email_sent = _notify_user_reactivation(target)
    label = "activated" if target.is_active else "suspended"
    return jsonify({"message": f"User {target.email} is now {label}.", "is_active": target.is_active, "email_sent": email_sent}), 200


@admin_bp.route("/api/admin/users/<int:user_id>/conversation", methods=["GET"])
@admin_required
def admin_get_user_conversation(current_user, user_id):
    target = User.query.get_or_404(user_id)
    rows = SupportTicket.query.filter_by(user_id=target.id).order_by(SupportTicket.id.asc()).limit(100).all()
    messages = []
    for t in rows:
        subj = t.subject or ""
        raw_msg = t.message or ""
        if subj.startswith("[ANNOUNCEMENT:") or subj.endswith("Responded to Your Review"):
            continue
        is_admin = raw_msg.startswith("[ADMIN MESSAGE]:")
        messages.append({
            "id": t.id,
            "sender": "admin" if is_admin else "user",
            "subject": subj,
            "message": raw_msg.replace("[ADMIN MESSAGE]:", "", 1).strip() if is_admin else raw_msg,
            "created_at": format_utc_iso(t.created_at),
        })
    phone_plain = decrypt_text(target.phone_enc, aad=f"user_phone:{target.email}") if target.phone_enc else None
    return jsonify({
        "user": {
            "id": target.id,
            "full_name": target.full_name,
            "email": target.email,
            "phone": phone_plain,
            "is_active": target.is_active,
            "online_now": is_user_active_on_site(target.id),
        },
        "messages": messages,
    }), 200


@admin_bp.route("/api/admin/users/<int:user_id>/message", methods=["POST"])
@admin_required
def admin_message_user(current_user, user_id):
    target = User.query.get_or_404(user_id)
    data = request.get_json(silent=True) or {}
    subject = normalize_unicode(data.get("subject") or "Official Message from Administration")[:150]
    message = normalize_unicode(data.get("message") or "")
    if not message:
        return jsonify({"error": "Message content is required."}), 400
    ticket, email_sent = notify_user_from_admin(target, subject, message)
    return jsonify({
        "message": f"Direct message delivered to {target.email}.",
        "email_sent": email_sent,
        "sent_message": {
            "id": ticket.id if ticket else None,
            "sender": "admin",
            "subject": subject,
            "message": message,
            "created_at": format_utc_iso(ticket.created_at if ticket else datetime.now(timezone.utc)),
        },
    }), 200


@admin_bp.route("/api/admin/users/batch", methods=["POST"])
@admin_required
def admin_batch_users(current_user):
    data = request.get_json(silent=True) or {}
    user_ids = data.get("user_ids", [])
    action = normalize_unicode(data.get("action") or "").lower()
    if not isinstance(user_ids, list) or not user_ids:
        return jsonify({"error": "user_ids must be a non-empty list."}), 400
    if action not in {"delete", "purge", "suspend", "activate"}:
        return jsonify({"error": "Invalid batch action."}), 400
    clean_ids = [int(uid) for uid in user_ids if str(uid).isdigit() and int(uid) != int(current_user.id)]
    if not clean_ids:
        return jsonify({"error": "No valid user accounts targeted."}), 400

    affected = 0
    if action == "suspend":
        affected = User.query.filter(User.id.in_(clean_ids)).update(
            {"is_active": False, "token_version": User.token_version + 1}, synchronize_session=False
        )
        sids = [s.id for s in SellerProfile.query.filter(SellerProfile.user_id.in_(clean_ids)).all()]
        if sids:
            Product.query.filter(Product.seller_id.in_(sids)).update({"is_active": False}, synchronize_session=False)
        db.session.commit()
    elif action == "activate":
        affected = User.query.filter(User.id.in_(clean_ids)).update(
            {"is_active": True, "is_deleted": False}, synchronize_session=False
        )
        sids = [s.id for s in SellerProfile.query.filter(SellerProfile.user_id.in_(clean_ids), SellerProfile.is_approved == True).all()]
        if sids:
            Product.query.filter(Product.seller_id.in_(sids)).update({"is_active": True}, synchronize_session=False)
        db.session.commit()
    elif action == "delete":
        affected = User.query.filter(User.id.in_(clean_ids)).update(
            {"is_deleted": True, "is_active": False, "token_version": User.token_version + 1}, synchronize_session=False
        )
        sids = [s.id for s in SellerProfile.query.filter(SellerProfile.user_id.in_(clean_ids)).all()]
        if sids:
            Product.query.filter(Product.seller_id.in_(sids)).update({"is_active": False}, synchronize_session=False)
        db.session.commit()
    elif action == "purge":
        for uid in clean_ids:
            target = db.session.get(User, uid)
            if not target:
                continue
            target.is_deleted = True
            target.is_active = False
            target.token_version = int(getattr(target, "token_version", 1) or 1) + 1
            target.email = f"purged_{target.id}_{uuid.uuid4().hex[:8]}@deleted.kfarmer.local"
            target.full_name = "Purged User"
            target.dob_enc = None
            target.phone_enc = None
            target.phone_hash = None
            if target.seller_profile:
                Product.query.filter_by(seller_id=target.seller_profile.id).update({"is_active": False}, synchronize_session=False)
            affected += 1
        db.session.commit()
    logger.info(f"Admin {current_user.email} executed batch {action} on {affected} users")
    return jsonify({"message": f"Executed batch {action} on {affected} user(s).", "count": affected, "action": action}), 200


@admin_bp.route("/api/admin/sellers/batch", methods=["POST"])
@admin_required
def admin_batch_sellers(current_user):
    data = request.get_json(silent=True) or {}
    seller_ids = data.get("seller_ids", [])
    action = normalize_unicode(data.get("action") or "").lower()
    if not isinstance(seller_ids, list) or not seller_ids:
        return jsonify({"error": "seller_ids must be a non-empty list."}), 400
    if action not in {"approve", "reject", "verify", "unverify"}:
        return jsonify({"error": "Invalid seller batch action."}), 400
    clean_ids = [int(sid) for sid in seller_ids if str(sid).isdigit()]
    if not clean_ids:
        return jsonify({"error": "No valid seller IDs provided."}), 400

    affected = 0
    if action == "approve":
        affected = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update({"is_approved": True}, synchronize_session=False)
        Product.query.filter(Product.seller_id.in_(clean_ids)).update({"is_active": True}, synchronize_session=False)
    elif action == "reject":
        affected = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update({"is_approved": False}, synchronize_session=False)
        Product.query.filter(Product.seller_id.in_(clean_ids)).update({"is_active": False}, synchronize_session=False)
    elif action == "verify":
        affected = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update({"is_verified": True, "is_approved": True}, synchronize_session=False)
    elif action == "unverify":
        affected = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update({"is_verified": False}, synchronize_session=False)
    db.session.commit()
    return jsonify({"message": f"Executed batch {action} on {affected} seller(s).", "count": affected, "action": action}), 200


@admin_bp.route("/api/admin/users/purge-all", methods=["POST"])
@admin_required
def admin_purge_all_users(current_user):
    return jsonify({"error": "Total platform purge is disabled via HTTP API for safety."}), 403


@admin_bp.route("/api/admin/announcements", methods=["POST"])
@admin_required
def admin_broadcast_announcement(current_user):
    data = request.get_json(silent=True) or {}
    message = normalize_unicode(data.get("message") or "")
    title = normalize_unicode(data.get("title") or "Platform Official Notice")[:150]
    region = normalize_unicode(data.get("region") or "All Regions")[:100]
    if not message:
        return jsonify({"error": "Announcement message is required."}), 400
    ann = Announcement(title=title, message=message, region=region, is_active=True)
    db.session.add(ann)
    db.session.commit()
    return jsonify({"message": f"Broadcast published for {region}.", "announcement_id": ann.id, "region": region}), 200


@admin_bp.route("/api/admin/announcements", methods=["GET"])
@admin_required
def admin_get_announcements(current_user):
    page = paginate_keyset(Announcement.query, Announcement.id, request.args.get("cursor_id"), request.args.get("limit", 50))
    return jsonify([
        {
            "id": a.id,
            "title": a.title,
            "message": a.message,
            "region": a.region or "All Regions",
            "is_active": a.is_active,
            "created_at": format_utc_iso(a.created_at),
        }
        for a in page.items
    ]), 200


@admin_bp.route("/api/admin/announcements/<int:ann_id>", methods=["DELETE"])
@admin_required
def admin_delete_announcement(current_user, ann_id):
    ann = Announcement.query.get_or_404(ann_id)
    db.session.delete(ann)
    db.session.commit()
    return jsonify({"message": "Announcement removed from ticker."}), 200


@admin_bp.route("/api/admin/disputes", methods=["GET"])
@admin_required
def admin_list_disputes(current_user):
    page = paginate_keyset(OrderDispute.query, OrderDispute.id, request.args.get("cursor_id"), request.args.get("limit", 50))
    disputes = sorted(page.items, key=lambda d: (1 if d.status == "open" else 0, d.id), reverse=True)
    order_ids = [d.order_id for d in disputes]
    orders_map = {o.id: o for o in Order.query.filter(Order.id.in_(order_ids)).all()} if order_ids else {}
    prod_ids = list({o.product_id for o in orders_map.values()})
    prods_map = {p.id: p for p in Product.query.filter(Product.id.in_(prod_ids)).all()} if prod_ids else {}
    seller_ids = list({o.seller_id for o in orders_map.values()})
    sellers_map = {s.id: s for s in SellerProfile.query.filter(SellerProfile.id.in_(seller_ids)).all()} if seller_ids else {}
    user_ids = list({d.opened_by_id for d in disputes} | {o.buyer_id for o in orders_map.values()} | {s.user_id for s in sellers_map.values()})
    users_map = {u.id: u for u in User.query.filter(User.id.in_(user_ids)).all()} if user_ids else {}

    out = []
    for d in disputes:
        o = orders_map.get(d.order_id)
        p = prods_map.get(o.product_id) if o else None
        sp = sellers_map.get(o.seller_id) if o else None
        buyer_u = users_map.get(o.buyer_id) if o else None
        opener_u = users_map.get(d.opened_by_id)
        total_p = int(o.total_pesewas or 0) if o else 0
        out.append({
            "id": d.id,
            "order_id": d.order_id,
            "order_code": format_order_code(d.order_id),
            "product_name": p.name if p else "Produce",
            "buyer_email": buyer_u.email if buyer_u else "Unknown",
            "buyer_name": (buyer_u.full_name or buyer_u.email) if buyer_u else "Unknown",
            "seller_name": sp.business_name if sp else "Seller",
            "opened_by": (opener_u.full_name or opener_u.email) if opener_u else "User",
            "total_pesewas": total_p,
            "total_ghs": round(total_p / 100.0, 2),
            "payment_method": o.payment_method if o else "kfarmer_credit",
            "payment_status": o.payment_status if o else "escrow_held",
            "reason": d.reason,
            "details": d.details,
            "status": d.status,
            "admin_note": d.admin_note,
            "created_at": format_utc_iso(d.created_at),
            "resolved_at": format_utc_iso(d.resolved_at),
        })
    return jsonify({"disputes": out}), 200


@admin_bp.route("/api/admin/disputes/<int:dispute_id>/resolve", methods=["POST"])
@admin_required
@require_idempotency
def admin_resolve_dispute(current_user, dispute_id):
    dispute = OrderDispute.query.filter_by(id=dispute_id).with_for_update().first()
    if not dispute:
        return jsonify({"error": "Dispute not found."}), 404
    if dispute.status != "open":
        return jsonify({"error": f"Dispute is already {dispute.status}."}), 409

    order = Order.query.filter_by(id=dispute.order_id).with_for_update().first()
    if not order:
        return jsonify({"error": "Associated order not found."}), 404
    if order.payment_status != "escrow_held":
        return jsonify({"error": f"Order payment_status is '{order.payment_status}', not 'escrow_held'."}), 409

    data = request.get_json(silent=True) or {}
    decision = normalize_unicode(data.get("decision") or "").lower()
    admin_note = normalize_unicode(data.get("admin_note") or "") or None
    if decision not in ("refund_buyer", "release_seller"):
        return jsonify({"error": "decision must be 'refund_buyer' or 'release_seller'."}), 400

    now_utc = datetime.now(timezone.utc)
    order_code = format_order_code(order.id)
    product = Product.query.filter_by(id=order.product_id).with_for_update().first()
    seller_prof = db.session.get(SellerProfile, order.seller_id)

    if decision == "refund_buyer":
        record_escrow_refund(order, order_code, f"Admin Dispute #{dispute.id}: {dispute.reason}")
        order.status = OrderStatus.CANCELLED
        if product:
            product.stock_quantity = int(product.stock_quantity or 0) + int(order.quantity or 1)
            product.is_active = True
        dispute.status = "resolved_refund"
        summary_msg = f"Dispute resolved: GH₵ {int(order.total_pesewas or 0) / 100.0:.2f} refunded to buyer wallet."
    else:
        record_escrow_release(order, seller_prof.user_id if seller_prof else None, order_code, now_utc)
        order.status = OrderStatus.COMPLETED
        order.completed_at = now_utc
        dispute.status = "resolved_release"
        summary_msg = f"Dispute resolved: GH₵ {int(order.total_pesewas or 0) / 100.0:.2f} released to seller wallet."

    dispute.admin_note = admin_note
    dispute.resolved_by_id = current_user.id
    dispute.resolved_at = now_utc
    db.session.commit()

    buyer_user = db.session.get(User, order.buyer_id)
    seller_user = db.session.get(User, seller_prof.user_id) if seller_prof else None
    note_suffix = f" Note: {admin_note}" if admin_note else ""
    if buyer_user:
        notify_user_from_admin(buyer_user, f"Dispute Resolved: {order_code}", summary_msg + note_suffix)
    if seller_user:
        notify_user_from_admin(seller_user, f"Dispute Resolved: {order_code}", summary_msg + note_suffix)

    return jsonify({
        "message": summary_msg,
        "dispute_id": dispute.id,
        "status": dispute.status,
        "order_payment_status": order.payment_status,
        "order_status": order.status.value,
    }), 200


@admin_bp.route("/api/admin/price-movements", methods=["GET"])
@admin_required
def admin_list_price_movements(current_user):
    page = paginate_keyset(
        MarketPriceAlert.query, MarketPriceAlert.id, request.args.get("cursor_id"), request.args.get("limit", 100)
    )
    rows = sorted(page.items, key=lambda a: (1 if a.status == "pending" else 0, a.id), reverse=True)
    user_ids = list({a.submitted_by_id for a in rows})
    cat_ids = list({a.category_id for a in rows})
    users_map = {u.id: u for u in User.query.filter(User.id.in_(user_ids)).all()} if user_ids else {}
    cats_map = {c.id: c.name for c in Category.query.filter(Category.id.in_(cat_ids)).all()} if cat_ids else {}

    out = []
    for a in rows:
        u = users_map.get(a.submitted_by_id)
        out.append({
            "id": a.id,
            "submitted_by": (u.full_name or u.email) if u else "User",
            "submitted_email": u.email if u else "",
            "submitter_role": a.submitter_role,
            "category_name": cats_map.get(a.category_id, "Produce"),
            "commodity": a.commodity,
            "variety": a.variety,
            "unit_label": a.unit_label,
            "region": a.region,
            "direction": a.direction,
            "previous_price_ghs": round(int(a.previous_price_pesewas or 0) / 100.0, 2),
            "new_price_ghs": round(int(a.new_price_pesewas or 0) / 100.0, 2),
            "percent_change": round(int(a.percent_change_bps or 0) / 10.0, 1),
            "market_note": a.market_note,
            "status": a.status,
            "admin_note": a.admin_note,
            "broadcast_announcement_id": a.broadcast_announcement_id,
            "created_at": format_utc_iso(a.created_at),
            "reviewed_at": format_utc_iso(a.reviewed_at),
        })
    return jsonify({"alerts": out}), 200


@admin_bp.route("/api/admin/price-movements/<int:alert_id>/review", methods=["POST"])
@admin_required
@require_idempotency
def admin_review_price_movement(current_user, alert_id):
    alert = MarketPriceAlert.query.get_or_404(alert_id)
    data = request.get_json(silent=True) or {}
    decision = normalize_unicode(data.get("decision") or "").lower()
    admin_note = normalize_unicode(data.get("admin_note") or "")[:255] or None
    broadcast_ticker = bool(data.get("broadcast_ticker", False))
    if decision not in ("approve", "reject", "archive"):
        return jsonify({"error": "decision must be 'approve', 'reject', or 'archive'."}), 400

    now_utc = datetime.now(timezone.utc)
    if decision == "approve":
        alert.status = "approved"
        alert.expires_at = now_utc + timedelta(days=14)
        if broadcast_ticker and not alert.broadcast_announcement_id:
            pct_val = round(int(alert.percent_change_bps or 0) / 10.0, 1)
            dir_label = "DROP" if alert.direction == "drop" else "INCREMENT"
            sign = "" if pct_val < 0 else "+"
            var_label = f" ({alert.variety})" if alert.variety and alert.variety != "Standard" else ""
            title = f"PRICE {dir_label}: {alert.commodity}{var_label} in {alert.region}"[:150]
            msg = (
                f"{alert.commodity}{var_label} per {alert.unit_label} in {alert.region} moved from "
                f"GH₵ {alert.previous_price_pesewas / 100.0:.2f} to GH₵ {alert.new_price_pesewas / 100.0:.2f} "
                f"({sign}{pct_val:.1f}%)."
            )
            if alert.market_note:
                msg += f" {alert.market_note}"
            ann = Announcement(title=title, message=msg, region=alert.region, is_active=True)
            db.session.add(ann)
            db.session.flush()
            alert.broadcast_announcement_id = ann.id
    elif decision == "reject":
        alert.status = "rejected"
    else:
        alert.status = "archived"

    alert.admin_note = admin_note
    alert.reviewed_by_id = current_user.id
    alert.reviewed_at = now_utc
    db.session.commit()

    submitter = db.session.get(User, alert.submitted_by_id)
    if submitter:
        notify_user_from_admin(
            submitter,
            f"Price Report {alert.status.title()}: {alert.commodity}",
            f"Your {alert.direction} report for {alert.commodity} ({alert.variety}) in {alert.region} was {alert.status}."
            + (f" Note: {admin_note}" if admin_note else ""),
        )
    return jsonify({
        "message": f"Price alert marked {alert.status}.",
        "alert_id": alert.id,
        "status": alert.status,
        "broadcast_announcement_id": alert.broadcast_announcement_id,
    }), 200
