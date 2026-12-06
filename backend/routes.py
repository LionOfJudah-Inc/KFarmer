from flask import Blueprint, request, jsonify, render_template, redirect, current_app, Response, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from models import (
    db,
    User,
    UserRole,
    SellerProfile,
    SellerType,
    TokenBlocklist,
    PasswordResetOTP,
    EmailVerificationOTP,
    UploadedDocument,
    Product,
    Category,
    LogisticsType,
    ProductInquiry,
    Order,
    OrderStatus,
    Review,
    ReviewComment,
    ModerationFlag,
    FlagTarget,
    UserBlock,
    ChatThread,
    ChatMessage,
    SupportTicket,
    SavedItem,
    Announcement,
    IdempotencyRecord,
    FinancialLedgerEntry,
)
from utils import (
    SECRET_KEY,
    token_required,
    generate_tokens,
    normalize_unicode,
    normalize_phone_e164,
    logger,
    require_idempotency,
    paginate_keyset,
    rate_limit,
)
import jwt
from mailer import (
    enqueue_email,
    dispatch_outbox_async,
    deliver_email_now,
    has_email_provider,
)
from sockets import (
    is_user_online,
    get_last_seen_iso,
    record_site_activity,
    get_live_site_pulse_counts,
    is_user_active_on_site,
    emit_to_room,
)

main_bp = Blueprint("main", __name__)

from datetime import datetime, timezone, timedelta
import os
import secrets
import time
import uuid
from werkzeug.utils import secure_filename

# File Upload Engine Settings
UPLOAD_FOLDER = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../static/uploads")
)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
EVIDENCE_FOLDER = os.path.join(UPLOAD_FOLDER, "evidence")
os.makedirs(EVIDENCE_FOLDER, exist_ok=True)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}
ALLOWED_EVIDENCE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "pdf"}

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


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _store_uploaded_document(filename, raw_bytes, content_type):
    """Persist uploaded binary files in the database so ephemeral hosting never loses docs."""
    doc = UploadedDocument.query.filter_by(filename=filename).first()
    if doc:
        doc.data = raw_bytes
        doc.content_type = content_type
    else:
        db.session.add(
            UploadedDocument(
                filename=filename,
                content_type=content_type,
                data=raw_bytes,
            )
        )


def _issue_user_otp(otp_model, user, subject, heading, body_intro, expiry_minutes=15):
    """Invalidate prior unused OTPs, store a fresh hashed 6-digit OTP, and deliver via email."""
    otp_model.query.filter_by(user_id=user.id, is_used=False).update({"is_used": True})
    otp_code = f"{secrets.randbelow(900000) + 100000}"
    otp_row = otp_model(
        user_id=user.id,
        otp_hash=generate_password_hash(otp_code),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=expiry_minutes),
    )
    db.session.add(otp_row)

    if user.email and has_email_provider():
        text_body = (
            f"Hello {user.full_name or 'KFarmer Member'},\n\n"
            f"{body_intro}: {otp_code}\n\n"
            f"This code expires in {expiry_minutes} minutes. If you did not request this, "
            f"please ignore this email or contact us at supportkfarmer@gmail.com.\n\n"
            f"KFarmer Support"
        )
        html_body = (
            f"<p>Hello {user.full_name or 'KFarmer Member'},</p>"
            f"<p>{heading}</p>"
            f"<h2>{otp_code}</h2>"
            f"<p>This code expires in <strong>{expiry_minutes} minutes</strong>.</p>"
            f"<p>Need help? Contact us at supportkfarmer@gmail.com or 0559477213.</p>"
        )
        outbox = enqueue_email(user.email, subject, text_body, html_body=html_body)
        db.session.commit()
        delivered = deliver_email_now(outbox.id)
        logger.info(f"Email OTP ({otp_model.__name__}) for user {user.id}: delivered={delivered}")
        return {"delivered": delivered, "channel": "email", "otp_code": otp_code}

    db.session.commit()
    if os.environ.get("APP_ENV") != "production" or os.environ.get("OTP_TEST_MODE") == "1":
        logger.info(f"Dev OTP ({otp_model.__name__}) issued for user {user.id} ({user.email}): {otp_code}")
    else:
        logger.warning(f"OTP ({otp_model.__name__}) generated for user {user.id} but no email provider configured.")
    return {
        "delivered": False,
        "channel": "email",
        "reason": "provider_not_configured",
        "otp_code": otp_code,
    }


def _verify_user_otp(otp_model, user_id, otp):
    """Verify the active 6-digit OTP row under row lock; returns error message or None."""
    otp_row = (
        otp_model.query
        .filter_by(user_id=user_id, is_used=False)
        .with_for_update()
        .order_by(otp_model.id.desc())
        .first()
    )
    if not otp_row:
        return "Invalid or expired verification code."

    now_utc = datetime.now(timezone.utc)
    expires_utc = (
        otp_row.expires_at.replace(tzinfo=timezone.utc)
        if otp_row.expires_at.tzinfo is None
        else otp_row.expires_at
    )
    if otp_row.attempts >= 5 or expires_utc <= now_utc:
        otp_row.is_used = True
        db.session.commit()
        return "Verification code has expired or exceeded attempts. Please request a new code."

    if not check_password_hash(otp_row.otp_hash, otp):
        otp_row.attempts += 1
        db.session.commit()
        return "Invalid verification code."

    otp_row.is_used = True
    return None


# --- AUTHENTICATION ---
@main_bp.route("/api/register", methods=["POST"])
@rate_limit(10, 900, "register")
@require_idempotency
def register():
    data = request.get_json() or {}
    email_raw = normalize_unicode(data.get("email"))
    password = data.get("password")

    if not email_raw or not password or len(password) < 8:
        return jsonify({"error": "Valid email and 8+ char password required"}), 400
    email = email_raw.lower()
    if not data.get("terms_agreed"):
        return jsonify({"error": "You must agree to the Terms and Conditions before signing up."}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"error": "Email already registered"}), 409

    phone_normalized = None
    if data.get("phone"):
        try:
            phone_normalized = normalize_phone_e164(data["phone"])
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    require_verify = has_email_provider() or os.environ.get("REQUIRE_EMAIL_VERIFICATION") == "1"
    new_user = User(
        email=email,
        full_name=normalize_unicode(data.get("full_name")),
        dob=normalize_unicode(data.get("dob")),
        gender=normalize_unicode(data.get("gender")),
        region=normalize_unicode(data.get("region")),
        phone=phone_normalized,
        terms_agreed=True,
        terms_agreed_at=datetime.now(timezone.utc),
        email_verified=not require_verify,
        password_hash=generate_password_hash(
            password, method="pbkdf2:sha256", salt_length=16
        ),
        role=UserRole.BUYER,
    )
    db.session.add(new_user)
    db.session.commit()
    logger.info(f"User created: {new_user.email} (id: {new_user.id})")

    if require_verify:
        otp_res = _issue_user_otp(
            EmailVerificationOTP,
            new_user,
            subject="Verify Your KFarmer Account (OTP)",
            heading="Your KFarmer email verification code (OTP) is:",
            body_intro="Your KFarmer email verification code (OTP) is",
            expiry_minutes=15,
        )
        if otp_res["delivered"]:
            return (
                jsonify(
                    {
                        "message": "Account created! Enter the 6-digit verification code sent to your email.",
                        "requires_verification": True,
                        "email": new_user.email,
                    }
                ),
                201,
            )
        if os.environ.get("APP_ENV") != "production" or os.environ.get("OTP_TEST_MODE") == "1":
            return (
                jsonify(
                    {
                        "message": f"Test Mode: Enter verification code {otp_res['otp_code']} to verify your account.",
                        "requires_verification": True,
                        "email": new_user.email,
                        "dev_otp": otp_res["otp_code"],
                    }
                ),
                201,
            )

        new_user.email_verified = True
        db.session.commit()
        logger.warning(
            f"Registration OTP email delivery failed for user {new_user.id}; auto-verified to prevent lockout. Configure BREVO_API_KEY on Render."
        )

    access_token, refresh_token = generate_tokens(new_user.id, new_user.role)
    return (
        jsonify(
            {
                "message": "Registered successfully",
                "requires_verification": False,
                "access_token": access_token,
                "refresh_token": refresh_token,
            }
        ),
        201,
    )


@main_bp.route("/api/auth/verify-email", methods=["POST"])
@rate_limit(10, 900, "verify_email")
@require_idempotency
def verify_email():
    data = request.get_json() or {}
    email_raw = normalize_unicode(data.get("email"))
    otp_raw = normalize_unicode(data.get("otp"))
    if not email_raw or not otp_raw:
        return jsonify({"error": "Email and 6-digit code are required."}), 400

    email = email_raw.lower()
    otp = otp_raw.strip()
    user = User.query.filter_by(email=email, is_active=True, is_deleted=False).first()
    if not user:
        return jsonify({"error": "Invalid or expired verification code."}), 400
    if getattr(user, "email_verified", True):
        return jsonify({"message": "Email already verified. You can sign in."}), 200

    err = _verify_user_otp(EmailVerificationOTP, user.id, otp)
    if err:
        return jsonify({"error": err}), 400

    user.email_verified = True
    db.session.commit()
    logger.info(f"Email verified for user {user.id}")
    return jsonify({"message": "Email verified successfully! You can now sign in."}), 200


@main_bp.route("/api/auth/resend-verification", methods=["POST"])
@rate_limit(5, 900, "resend_verify")
@require_idempotency
def resend_verification():
    data = request.get_json() or {}
    email_raw = normalize_unicode(data.get("email"))
    if not email_raw:
        return jsonify({"error": "Email address is required."}), 400
    email = email_raw.lower()

    user = User.query.filter_by(email=email, is_active=True, is_deleted=False).first()
    if user and not getattr(user, "email_verified", True):
        otp_res = _issue_user_otp(
            EmailVerificationOTP,
            user,
            subject="Verify Your KFarmer Account (OTP)",
            heading="Your KFarmer email verification code (OTP) is:",
            body_intro="Your KFarmer email verification code (OTP) is",
            expiry_minutes=15,
        )
        if not otp_res["delivered"]:
            if os.environ.get("APP_ENV") != "production" or os.environ.get("OTP_TEST_MODE") == "1":
                return jsonify({
                    "message": f"Test Mode: Your verification code is {otp_res['otp_code']}",
                    "dev_otp": otp_res["otp_code"],
                }), 200
            return jsonify({
                "error": (
                    "Verification email could not be delivered right now. "
                    "Add BREVO_API_KEY in Render Environment settings for Render Free tier email delivery."
                )
            }), 503
        return jsonify({"message": "A fresh 6-digit verification code has been sent to your email."}), 200

    return jsonify({"message": "If your account needs verification, a fresh 6-digit code has been sent."}), 200


@main_bp.route("/api/login", methods=["POST"])
@rate_limit(15, 300, "login")
def login():
    data = request.get_json() or {}
    if not data.get("email") or not data.get("password"):
        return jsonify({"error": "Email and password required"}), 400
    email_norm = normalize_unicode(data["email"]).lower()
    user = User.query.filter(db.func.lower(User.email) == email_norm).first()
    if not user or not check_password_hash(user.password_hash, data["password"]):
        return jsonify({"error": "Invalid credentials"}), 401
    if getattr(user, 'is_deleted', False):
        return jsonify({"error": "This account has been deleted. Please contact support."}), 403
    if not user.is_active:
        return jsonify({"error": "This account has been deactivated or suspended. Please contact support to reactivate."}), 403
    if not getattr(user, "email_verified", True):
        return jsonify({
            "error": "Please verify your email address with the 6-digit code sent to your inbox before logging in.",
            "requires_verification": True,
            "email": user.email,
        }), 403
    access_token, refresh_token = generate_tokens(user.id, user.role)
    return (
        jsonify(
            {
                "message": "Login successful",
                "access_token": access_token,
                "refresh_token": refresh_token,
            }
        ),
        200,
    )


def _revoke_current_token():
    """Decode Bearer access token and insert its JTI into TokenBlocklist if valid."""
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        return
    token_str = auth_header.split(" ", 1)[1].strip()
    try:
        payload = jwt.decode(token_str, SECRET_KEY, algorithms=["HS256"])
        jti = payload.get("jti")
        if jti and not TokenBlocklist.query.filter_by(jti=jti).first():
            db.session.add(TokenBlocklist(jti=jti))
    except Exception:
        pass


@main_bp.route("/api/logout", methods=["POST"])
@token_required
def logout(current_user):
    _revoke_current_token()
    db.session.commit()
    return jsonify({"message": "Logged out."}), 200


@main_bp.route("/api/auth/forgot-password", methods=["POST"])
@rate_limit(5, 900, "forgot_password")
@require_idempotency
def forgot_password():
    data = request.get_json() or {}
    email_raw = normalize_unicode(data.get("email"))
    if not email_raw:
        return jsonify({"error": "Email address is required."}), 400
    email = email_raw.lower()

    user = User.query.filter(
        db.func.lower(User.email) == email, User.is_active == True, User.is_deleted == False
    ).first()
    if not user:
        return jsonify({
            "message": "If an account with that email exists, a 6-digit reset code has been sent."
        }), 200

    result = _issue_user_otp(
        PasswordResetOTP,
        user,
        subject="KFarmer Password Reset Code (OTP)",
        heading="Your KFarmer password reset code (OTP) is:",
        body_intro="Your KFarmer password reset code (OTP) is",
        expiry_minutes=10,
    )

    if not result["delivered"]:
        if os.environ.get("APP_ENV") != "production" or os.environ.get("OTP_TEST_MODE") == "1":
            return jsonify({
                "message": f"Test Mode: Email provider not configured. Your 6-digit OTP is {result['otp_code']}",
                "dev_otp": result["otp_code"],
                "channel": "test",
            }), 200
        return jsonify({
            "error": (
                "OTP email could not be delivered because no email provider is configured on the server. "
                "Add BREVO_API_KEY in Render Environment settings."
            )
        }), 503

    return jsonify({
        "message": "A 6-digit reset code has been sent to your email address.",
        "channel": "email",
    }), 200


@main_bp.route("/api/auth/verify-reset-otp", methods=["POST"])
@rate_limit(10, 900, "verify_reset_otp")
@require_idempotency
def verify_reset_otp():
    data = request.get_json() or {}
    email_raw = normalize_unicode(data.get("email"))
    otp_raw = normalize_unicode(data.get("otp"))
    if not email_raw or not otp_raw:
        return jsonify({"error": "Email and 6-digit OTP are required."}), 400

    email = email_raw.lower()
    otp = otp_raw.strip()
    user = User.query.filter(
        db.func.lower(User.email) == email, User.is_active == True, User.is_deleted == False
    ).first()
    if not user:
        return jsonify({"error": "Invalid or expired OTP code."}), 400

    err = _verify_user_otp(PasswordResetOTP, user.id, otp)
    if err:
        return jsonify({"error": err}), 400

    db.session.commit()
    reset_token = jwt.encode(
        {
            "sub": str(user.id),
            "purpose": "password_reset",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        },
        SECRET_KEY,
        algorithm="HS256",
    )
    return jsonify({
        "message": "OTP verified! You can now set your new password.",
        "reset_token": reset_token,
    }), 200


@main_bp.route("/api/auth/reset-password", methods=["POST"])
@rate_limit(10, 900, "reset_password")
@require_idempotency
def reset_password():
    data = request.get_json() or {}
    reset_token = (data.get("reset_token") or "").strip()
    new_password = data.get("new_password") or ""

    if not new_password or len(new_password) < 6:
        return jsonify({"error": "New password must be at least 6 characters."}), 400

    user = None
    if reset_token:
        try:
            payload = jwt.decode(reset_token, SECRET_KEY, algorithms=["HS256"])
            if payload.get("purpose") != "password_reset":
                return jsonify({"error": "Invalid reset authorization token."}), 400
            user = User.query.filter_by(
                id=int(payload["sub"]), is_active=True, is_deleted=False
            ).first()
        except Exception:
            return jsonify({"error": "Reset session expired or invalid. Please verify a new OTP code."}), 400

        if not user:
            return jsonify({"error": "Account unavailable or inactive."}), 400
    else:
        email_raw = normalize_unicode(data.get("email"))
        otp_raw = normalize_unicode(data.get("otp"))
        if not email_raw or not otp_raw:
            return jsonify({"error": "Please verify your 6-digit OTP code before resetting your password."}), 400

        user = User.query.filter(
            db.func.lower(User.email) == email_raw.lower(),
            User.is_active == True,
            User.is_deleted == False,
        ).first()
        if not user:
            return jsonify({"error": "Invalid or expired reset code."}), 400

        err = _verify_user_otp(PasswordResetOTP, user.id, otp_raw.strip())
        if err:
            return jsonify({"error": err}), 400

    user.password_hash = generate_password_hash(
        new_password, method="pbkdf2:sha256", salt_length=16
    )
    db.session.commit()
    logger.info(f"Password reset completed for user {user.id}")
    return jsonify({"message": "Password reset successfully! You can now sign in."}), 200


def _resolve_user_avatar(user_obj, seller_prof=None):
    """Return uploaded profile photo filename from User or linked SellerProfile."""
    if user_obj and getattr(user_obj, "profile_picture", None):
        return user_obj.profile_picture
    if seller_prof and getattr(seller_prof, "profile_picture", None):
        return seller_prof.profile_picture
    return None


@main_bp.route("/api/me", methods=["GET"])
@token_required
def get_me(current_user):
    record_site_activity(f"user:{current_user.id}", user_id=current_user.id, path="/api/me")
    sp = current_user.seller_profile
    saved_count = SavedItem.query.filter_by(user_id=current_user.id).count()
    seller_prof_id = sp.id if sp else -1
    user_thread_ids = [
        row[0]
        for row in db.session.query(ChatThread.id).filter(
            (ChatThread.buyer_id == current_user.id)
            | (ChatThread.seller_id == seller_prof_id)
        ).all()
    ]
    unread_chat_count = (
        ChatMessage.query.filter(
            ChatMessage.thread_id.in_(user_thread_ids),
            ChatMessage.sender_id != current_user.id,
            ChatMessage.is_read == False,
            ChatMessage.deleted_by_recipient == False,
            ChatMessage.deleted_for_everyone == False,
        ).count()
        if user_thread_ids
        else 0
    )
    pic = _resolve_user_avatar(current_user, sp)
    return jsonify({
        "id": current_user.id,
        "email": current_user.email,
        "role": current_user.role.value,
        "full_name": current_user.full_name,
        "dob": getattr(current_user, 'dob', None),
        "gender": getattr(current_user, 'gender', None),
        "region": (sp.region if sp and sp.region else getattr(current_user, 'region', None)) or "Ghana",
        "is_active": current_user.is_active,
        "is_seller": sp is not None,
        "seller_id": sp.id if sp else None,
        "seller_type": sp.seller_type.value if sp else None,
        "business_name": sp.business_name if sp else None,
        "is_approved": sp.is_approved if sp else False,
        "is_verified": sp.is_verified if sp else False,
        "profile_picture": pic,
        "profile_picture_url": f"/api/media/{pic}" if pic else None,
        "business_certificate": sp.business_certificate if sp else None,
        "saved_count": saved_count,
        "unread_chat_count": unread_chat_count,
    }), 200


@main_bp.route("/api/account/deactivate", methods=["POST"])
@token_required
def deactivate_account(current_user):
    current_user.is_active = False
    if current_user.seller_profile:
        for p in Product.query.filter_by(seller_id=current_user.seller_profile.id).all():
            p.is_active = False
    _revoke_current_token()
    db.session.commit()
    return jsonify({"message": "Account successfully deactivated. All product listings have been hidden."}), 200


@main_bp.route("/api/account", methods=["DELETE"])
@token_required
def delete_account(current_user):
    from models import (
        SavedItem, ModerationFlag, UserBlock, ChatMessage, ChatThread,
        Order, Review, ProductInquiry, SupportTicket
    )
    user_id = current_user.id
    _revoke_current_token()

    PasswordResetOTP.query.filter_by(user_id=user_id).delete()
    EmailVerificationOTP.query.filter_by(user_id=user_id).delete()
    IdempotencyRecord.query.filter_by(user_id=user_id).delete()
    SavedItem.query.filter_by(user_id=user_id).delete()
    ChatMessage.query.filter_by(sender_id=user_id).delete()
    UserBlock.query.filter((UserBlock.blocker_id == user_id) | (UserBlock.blocked_id == user_id)).delete()
    ModerationFlag.query.filter_by(reporter_id=user_id).delete()
    SupportTicket.query.filter_by(user_id=user_id).delete()
    ProductInquiry.query.filter_by(buyer_id=user_id).delete()
    Review.query.filter((Review.reviewer_id == user_id) | (Review.reviewee_id == user_id)).delete()

    if current_user.seller_profile:
        seller_id = current_user.seller_profile.id
        orders_seller = Order.query.filter_by(seller_id=seller_id).all()
        for o in orders_seller:
            Review.query.filter_by(order_id=o.id).delete()
            db.session.delete(o)

        prods = Product.query.filter_by(seller_id=seller_id).all()
        for p in prods:
            SavedItem.query.filter_by(product_id=p.id).delete()
            ProductInquiry.query.filter_by(product_id=p.id).delete()
            ChatThread.query.filter_by(product_id=p.id).delete()
            db.session.delete(p)

        ChatThread.query.filter_by(seller_id=seller_id).delete()
        db.session.delete(current_user.seller_profile)

    orders_buyer = Order.query.filter_by(buyer_id=user_id).all()
    for o in orders_buyer:
        Review.query.filter_by(order_id=o.id).delete()
        db.session.delete(o)

    ChatThread.query.filter_by(buyer_id=user_id).delete()
    db.session.delete(current_user)
    db.session.commit()
    return jsonify({"message": "Account permanently deleted."}), 200


@main_bp.route("/api/profile", methods=["PUT"])
@token_required
def update_profile(current_user):
    data = request.get_json() or {}
    if "full_name" in data:
        current_user.full_name = normalize_unicode(data["full_name"])
        db.session.commit()
    return jsonify({"message": "Profile updated successfully."}), 200


@main_bp.route("/api/profile/change-password", methods=["POST"])
@rate_limit(10, 900, "change_pw")
@token_required
def change_password(current_user):
    data = request.get_json() or {}
    current_pw = data.get("current_password") or ""
    new_pw = data.get("new_password") or ""

    if not current_pw or not new_pw:
        return jsonify({"error": "Current password and new password are required."}), 400
    if len(new_pw) < 8:
        return jsonify({"error": "New password must be at least 8 characters."}), 400
    if not check_password_hash(current_user.password_hash, current_pw):
        return jsonify({"error": "Current password is incorrect."}), 401

    current_user.password_hash = generate_password_hash(
        new_pw, method="pbkdf2:sha256", salt_length=16
    )
    db.session.commit()
    return jsonify({"message": "Password changed successfully!"}), 200


@main_bp.route("/api/blocked-users", methods=["GET"])
@token_required
def list_blocked_users(current_user):
    blocks = UserBlock.query.filter_by(blocker_id=current_user.id).order_by(UserBlock.id.desc()).all()
    results = []
    for b in blocks:
        u = User.query.get(b.blocked_id)
        if not u:
            continue
        results.append({
            "user_id": u.id,
            "full_name": u.full_name or u.email,
            "email": u.email,
            "seller_name": u.seller_profile.business_name if u.seller_profile else None,
            "blocked_at": _format_utc_iso(b.created_at),
        })
    return jsonify(results), 200


@main_bp.route("/api/pulse/heartbeat", methods=["POST"])
def pulse_heartbeat():
    data = request.get_json(silent=True) or {}
    path = str(data.get("path") or "").strip()[:120]
    opt_user = get_current_user_optional()
    if opt_user:
        record_site_activity(f"user:{opt_user.id}", user_id=opt_user.id, path=path)
    else:
        cid = str(data.get("client_id") or "").strip()[:48] or (request.remote_addr or "anon")
        record_site_activity(f"guest:{cid}", user_id=None, path=path)
    return jsonify({"ok": True}), 200


@main_bp.route("/api/admin/pulse", methods=["GET"])
@token_required
def admin_get_pulse(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    record_site_activity(f"user:{current_user.id}", user_id=current_user.id, path="/admin")
    live = get_live_site_pulse_counts()
    active_accounts = User.query.filter_by(is_active=True, is_deleted=False).count()
    pending_sellers = SellerProfile.query.filter_by(is_approved=False).count()
    open_flags = ModerationFlag.query.filter_by(is_resolved=False).count()
    unresolved_tickets = SupportTicket.query.filter_by(is_resolved=False).all()
    open_tickets = sum(
        1
        for t in unresolved_tickets
        if not (t.message or "").startswith("[ADMIN MESSAGE]:")
        and not (t.subject or "").startswith("[ANNOUNCEMENT:")
    )
    return jsonify({
        "online_now": live["online_now"],
        "online_members": live["online_members"],
        "online_guests": live["online_guests"],
        "active_accounts": active_accounts,
        "pending_sellers": pending_sellers,
        "open_flags": open_flags,
        "open_tickets": open_tickets,
    }), 200


@main_bp.route("/api/my-notices", methods=["GET"])
@token_required
def get_my_notices(current_user):
    all_user_tickets = (
        SupportTicket.query.filter_by(user_id=current_user.id)
        .order_by(SupportTicket.id.desc())
        .all()
    )
    items = []
    for t in all_user_tickets:
        subj = t.subject or ""
        raw_msg = t.message or ""
        if subj.startswith("[ANNOUNCEMENT:") or subj.endswith("Responded to Your Review"):
            continue
        is_admin_msg = raw_msg.startswith("[ADMIN MESSAGE]:")
        clean_msg = raw_msg.replace("[ADMIN MESSAGE]:", "", 1).strip() if is_admin_msg else raw_msg
        items.append({
            "id": t.id,
            "sender": "admin" if is_admin_msg else "user",
            "subject": subj,
            "message": clean_msg,
            "created_at": _format_utc_iso(t.created_at),
        })
    return jsonify(items), 200


@main_bp.route("/api/my-notices/reply", methods=["POST"])
@rate_limit(20, 900, "admin_reply")
@token_required
def reply_to_admin_notices(current_user):
    data = request.get_json(silent=True) or {}
    msg_text = normalize_unicode(data.get("message") or "").strip()
    subj_text = normalize_unicode(data.get("subject") or "Reply to KFarmer Administration").strip()[:150]
    if not msg_text:
        return jsonify({"error": "Message content is required."}), 400
    if len(msg_text) > 2000:
        return jsonify({"error": "Message cannot exceed 2000 characters."}), 400
    ticket = SupportTicket(
        user_id=current_user.id,
        subject=subj_text or "Reply to KFarmer Administration",
        message=msg_text,
        is_resolved=False,
    )
    db.session.add(ticket)
    db.session.commit()
    return jsonify({
        "id": ticket.id,
        "sender": "user",
        "subject": ticket.subject,
        "message": ticket.message,
        "created_at": _format_utc_iso(ticket.created_at),
    }), 201

@main_bp.route("/api/upgrade", methods=["POST"])
@main_bp.route("/api/upgrade-seller", methods=["POST"])
@token_required
def upgrade_seller(current_user):
    if current_user.seller_profile:
        return jsonify({"error": "Already a seller"}), 409
    data = request.get_json()
    try:
        seller_type_enum = SellerType(data["seller_type"].lower())
    except:
        return jsonify({"error": "Invalid type"}), 400
    region_val = data.get("region")
    town_val = data.get("town")
    full_region = f"{region_val.strip()} - {town_val.strip()}" if (region_val and town_val) else (region_val.strip() if region_val else None)

    new_profile = SellerProfile(
        user_id=current_user.id,
        business_name=data["business_name"].strip(),
        seller_type=seller_type_enum,
        region=full_region,
        is_approved=False,
    )
    db.session.add(new_profile)
    db.session.commit()
    return jsonify({"message": "Profile created. Pending Admin approval."}), 201


# --- PHASE 3 FILE UPLOAD ENGINE ---
@main_bp.route("/api/media/<path:filename>", methods=["GET"])
def serve_public_media(filename):
    safe_name = os.path.basename(filename or "").strip()
    if not safe_name or not (
        safe_name.startswith("seller_")
        or safe_name.startswith("prod_")
        or safe_name.startswith("user_")
    ):
        return jsonify({"error": "Forbidden media access."}), 403

    doc = UploadedDocument.query.filter_by(filename=safe_name).first()
    if doc:
        return Response(
            doc.data,
            mimetype=doc.content_type or "image/jpeg",
            headers={
                "Content-Disposition": f'inline; filename="{safe_name}"',
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
            },
        )

    candidate = os.path.join(UPLOAD_FOLDER, safe_name)
    if os.path.isfile(candidate):
        return send_file(candidate)

    return jsonify({"error": "Media file not found."}), 404


@main_bp.route("/api/upload-picture", methods=["POST"])
@token_required
def upload_picture(current_user):
    if "file" not in request.files:
        return jsonify({"error": "No file part"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No selected file"}), 400

    clean_orig = secure_filename(file.filename)
    ext = clean_orig.rsplit(".", 1)[-1].lower() if "." in clean_orig else ""
    if ext not in {"png", "jpg", "jpeg", "webp"}:
        return jsonify({"error": "Invalid image format. Allowed: png, jpg, jpeg, webp"}), 400

    raw_bytes = file.read()
    if not raw_bytes or len(raw_bytes) > 3 * 1024 * 1024:
        return jsonify({"error": "Profile picture must be non-empty and under 3 MB."}), 400

    filename = f"user_{current_user.id}_{int(time.time())}.{ext}"
    content_type = file.mimetype or f"image/{'jpeg' if ext == 'jpg' else ext}"
    _store_uploaded_document(filename, raw_bytes, content_type)
    current_user.profile_picture = filename
    if current_user.seller_profile:
        current_user.seller_profile.profile_picture = filename
    db.session.commit()

    try:
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)
        with open(os.path.join(UPLOAD_FOLDER, filename), "wb") as fp:
            fp.write(raw_bytes)
    except Exception as exc:
        logger.warning(f"Local picture disk cache skipped: {exc}")

    return (
        jsonify({
            "message": "File uploaded successfully!",
            "filename": filename,
            "url": f"/api/media/{filename}",
        }),
        200,
    )


# --- SEARCH & CATALOG ---
@main_bp.route("/api/upload-certificate", methods=["POST"])
@token_required
def upload_certificate(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can upload certificates."}), 403
    if "file" not in request.files:
        return jsonify({"error": "No file part"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No selected file"}), 400
    if file and allowed_file(file.filename):
        raw_bytes = file.read()
        if not raw_bytes or len(raw_bytes) > 5 * 1024 * 1024:
            return jsonify({"error": "Certificate must be non-empty and under 5 MB."}), 400
        filename = secure_filename(f"cert_{current_user.seller_profile.id}_{file.filename}")
        _store_uploaded_document(filename, raw_bytes, file.mimetype or "application/octet-stream")
        try:
            os.makedirs(UPLOAD_FOLDER, exist_ok=True)
            with open(os.path.join(UPLOAD_FOLDER, filename), "wb") as fp:
                fp.write(raw_bytes)
        except Exception as exc:
            logger.warning(f"Local certificate disk cache skipped: {exc}")
        current_user.seller_profile.business_certificate = filename
        db.session.commit()
        return jsonify({"message": "Certificate uploaded! Pending Admin Verification.", "filename": filename}), 200
    return jsonify({"error": "Invalid file format."}), 400

@main_bp.route("/api/search", methods=["GET"])
def global_search():
    q = request.args.get("q", "").strip()
    region_filter = request.args.get("region")
    if not q and not region_filter:
        return jsonify({"products": [], "sellers": []}), 200
        
    product_query = Product.query.join(SellerProfile, Product.seller_id == SellerProfile.id).filter(Product.is_active == True)
    if q:
        product_query = product_query.filter(Product.name.ilike(f"%{q}%"))
    if region_filter:
        product_query = product_query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    products = product_query.all()
    
    seller_query = SellerProfile.query.filter(SellerProfile.is_approved == True)
    if q:
        seller_query = seller_query.filter(SellerProfile.business_name.ilike(f"%{q}%"))
    if region_filter:
        seller_query = seller_query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    sellers = seller_query.order_by(SellerProfile.is_verified.desc()).all()
    
    return (
        jsonify(
            {
                "products": [
                    {
                        "id": p.id, 
                        "name": p.name, 
                        "price_pesewas": p.price_pesewas,
                        "discount_price_pesewas": p.discount_price_pesewas,
                        "discount_expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None
                    }
                    for p in products
                ],
                "sellers": [
                    {
                        "id": s.id,
                        "business_name": s.business_name,
                        "region": s.region,
                        "is_verified": s.is_verified,
                    }
                    for s in sellers
                ],
            }
        ),
        200,
    )


def get_current_user_optional():
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
        try:
            data = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
            jti = data.get("jti")
            if data.get("type") == "access" and (not jti or not TokenBlocklist.query.filter_by(jti=jti).first()):
                u = User.query.get(int(data["sub"]))
                if u and u.is_active and not getattr(u, "is_deleted", False):
                    return u
        except Exception:
            pass
    return None

@main_bp.route("/api/products", methods=["GET"])
def get_products():
    from models import SavedItem
    region_filter = (request.args.get("region") or "").strip()
    category_filter = (request.args.get("category_id") or "").strip()
    q_filter = (request.args.get("q") or "").strip()
    current_user = get_current_user_optional()
    
    query = (
        db.session.query(Product, SellerProfile, Category)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .join(Category, Product.category_id == Category.id)
        .filter(Product.is_active == True)
        .filter(SellerProfile.is_approved == True)
    )
    if region_filter:
        query = query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    if category_filter and category_filter.isdigit():
        query = query.filter(Product.category_id == int(category_filter))
    if q_filter:
        query = query.filter(
            (Product.name.ilike(f"%{q_filter}%")) | (Product.description.ilike(f"%{q_filter}%"))
        )
        
    cursor_id = request.args.get("cursor_id")
    if cursor_id and cursor_id.isdigit():
        query = query.filter(Product.id < int(cursor_id))

    query = query.order_by(SellerProfile.is_verified.desc(), Product.id.desc())
    
    # Calculate average rating & review counts per seller
    reviews_agg = (
        db.session.query(
            Review.reviewee_id,
            db.func.avg(Review.rating),
            db.func.count(Review.id),
        )
        .group_by(Review.reviewee_id)
        .all()
    )
    seller_ratings = {r[0]: round(float(r[1]), 1) for r in reviews_agg}
    seller_review_counts = {r[0]: int(r[2]) for r in reviews_agg}

    saved_product_ids = set()
    if current_user:
        saved = SavedItem.query.filter_by(user_id=current_user.id).all()
        saved_product_ids = {s.product_id for s in saved}

    result = [
        {
            "id": p.id,
            "seller_id": s.id,
            "seller_user_id": s.user_id,
            "seller": s.business_name,
            "is_verified": s.is_verified,
            "seller_rating": seller_ratings.get(s.user_id),
            "review_count": seller_review_counts.get(s.user_id, 0),
            "seller_type": s.seller_type.value,
            "region": s.region,
            "category": c.name,
            "name": p.name,
            "price_pesewas": p.price_pesewas,
            "price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
            "discount_price_pesewas": p.discount_price_pesewas,
            "discount_price_ghs": round(p.discount_price_pesewas / 100, 2) if p.discount_price_pesewas else None,
            "discount_expires_at": (p.discount_expires_at.strftime('%Y-%m-%dT%H:%M:%SZ') if p.discount_expires_at else None),
            "weight_grams": p.weight_grams,
            "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
            "image_filename": p.image_filename,
            "image_url": f"/api/media/{p.image_filename}" if p.image_filename else None,
            "description": p.description,
            "logistics": p.logistics_type.value,
            "is_saved": p.id in saved_product_ids
        }
        for p, s, c in query.all()
    ]
    return jsonify(result), 200


@main_bp.route("/api/products/upload-image", methods=["POST"])
@rate_limit(30, 900, "prod_image")
@token_required
def upload_product_image(current_user):
    if not current_user.seller_profile or not current_user.seller_profile.is_approved:
        return jsonify({"error": "Only approved sellers can upload produce photos."}), 403
    file_obj = request.files.get("image") or request.files.get("file")
    if not file_obj or not file_obj.filename:
        return jsonify({"error": "Produce image file is required."}), 400

    filename = secure_filename(file_obj.filename)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in {"png", "jpg", "jpeg", "webp"}:
        return jsonify({"error": "Invalid image type. Allowed: png, jpg, jpeg, webp."}), 400

    raw_bytes = file_obj.read()
    if not raw_bytes or len(raw_bytes) > 3 * 1024 * 1024:
        return jsonify({"error": "Produce photo must be non-empty and under 3 MB."}), 400

    unique_name = f"prod_{current_user.seller_profile.id}_{int(time.time())}_{uuid.uuid4().hex[:6]}_{filename}"
    content_type = file_obj.mimetype or f"image/{'jpeg' if ext == 'jpg' else ext}"
    _store_uploaded_document(unique_name, raw_bytes, content_type)
    db.session.commit()

    try:
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)
        with open(os.path.join(UPLOAD_FOLDER, unique_name), "wb") as fp:
            fp.write(raw_bytes)
    except Exception as exc:
        logger.warning(f"Local product image disk cache skipped: {exc}")

    return jsonify({
        "filename": unique_name,
        "url": f"/api/media/{unique_name}",
    }), 201


@main_bp.route("/api/products/<int:product_id>", methods=["GET"])
def get_product_detail(product_id):
    product = Product.query.filter_by(id=product_id, is_active=True).first()
    if not product:
        return jsonify({"error": "Produce listing not found."}), 404

    seller_prof = SellerProfile.query.get(product.seller_id)
    cat = Category.query.get(product.category_id)

    opt_user = get_current_user_optional()
    current_user_id = opt_user.id if opt_user else None

    now = datetime.now(timezone.utc)
    expires = product.discount_expires_at
    if expires and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)

    is_deal_active = bool(
        product.discount_price_pesewas and (not expires or expires > now)
    )
    is_saved = bool(
        current_user_id
        and SavedItem.query.filter_by(
            user_id=current_user_id, product_id=product.id
        ).first()
    )
    is_owner = bool(
        current_user_id
        and seller_prof
        and seller_prof.user_id == current_user_id
    )

    avg_rating = None
    review_count = 0
    if seller_prof:
        reviews = Review.query.filter_by(reviewee_id=seller_prof.user_id).all()
        review_count = len(reviews)
        if review_count:
            avg_rating = round(sum(r.rating for r in reviews) / review_count, 1)

    return jsonify(
        {
            "id": product.id,
            "name": product.name,
            "description": product.description,
            "category_id": product.category_id,
            "category_name": cat.name if cat else "Produce",
            "logistics": (
                product.logistics_type.value
                if hasattr(product.logistics_type, "value")
                else str(product.logistics_type or "pickup")
            ),
            "price_pesewas": product.price_pesewas,
            "price_ghs": round(product.price_pesewas / 100, 2) if product.price_pesewas else 0.0,
            "discount_price_pesewas": product.discount_price_pesewas if is_deal_active else None,
            "discount_price_ghs": (
                round(product.discount_price_pesewas / 100, 2)
                if (is_deal_active and product.discount_price_pesewas)
                else None
            ),
            "discount_expires_at": (
                _format_utc_iso(expires) if (is_deal_active and expires) else None
            ),
            "is_deal_active": is_deal_active,
            "weight_grams": product.weight_grams,
            "weight_kg": round(product.weight_grams / 1000, 2) if product.weight_grams else None,
            "image_filename": product.image_filename,
            "image_url": f"/api/media/{product.image_filename}" if product.image_filename else None,
            "seller_id": product.seller_id,
            "seller_name": seller_prof.business_name if seller_prof else "Market Seller",
            "seller_type": (
                seller_prof.seller_type.value
                if (seller_prof and hasattr(seller_prof.seller_type, "value"))
                else "Seller"
            ).title(),
            "is_verified": bool(seller_prof and seller_prof.is_verified),
            "region": seller_prof.region if (seller_prof and seller_prof.region) else "Ghana",
            "town": None,
            "rating": avg_rating,
            "review_count": review_count,
            "is_saved": is_saved,
            "is_owner": is_owner,
            "created_at": _format_utc_iso(product.created_at),
        }
    ), 200


@main_bp.route("/api/products/<int:id>", methods=["PUT"])
@token_required
def update_product(current_user, id):
    product = Product.query.get_or_404(id)
    if not current_user.seller_profile or not current_user.seller_profile.is_approved or product.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "Unauthorized"}), 403
    
    data = request.get_json() or {}
    if "price_ghs" in data and data["price_ghs"] is not None:
        product.price_pesewas = int(round(float(data["price_ghs"]) * 100))
    elif "price_pesewas" in data and data["price_pesewas"] is not None:
        product.price_pesewas = int(data["price_pesewas"])
        
    if "discount_price_ghs" in data:
        product.discount_price_pesewas = int(round(float(data["discount_price_ghs"]) * 100)) if data["discount_price_ghs"] else None
    elif "discount_price_pesewas" in data:
        product.discount_price_pesewas = int(data["discount_price_pesewas"]) if data["discount_price_pesewas"] else None
        
    if "weight_kg" in data:
        product.weight_grams = int(round(float(data["weight_kg"]) * 1000)) if data["weight_kg"] is not None else None
    elif "weight_grams" in data:
        product.weight_grams = int(data["weight_grams"]) if data["weight_grams"] is not None else None
        
    # Handle discount duration presets or explicit expiry
    if "discount_duration" in data and data["discount_duration"]:
        from datetime import datetime, timezone, timedelta
        durations = {
            "2h": timedelta(hours=2),
            "6h": timedelta(hours=6),
            "12h": timedelta(hours=12),
            "24h": timedelta(hours=24),
            "48h": timedelta(hours=48),
            "1w": timedelta(days=7),
            "1m": timedelta(days=30),
        }
        dur = durations.get(data["discount_duration"])
        if dur:
            product.discount_expires_at = datetime.now(timezone.utc) + dur
    elif "discount_expires_at" in data:
        if data["discount_expires_at"]:
            from datetime import datetime
            product.discount_expires_at = datetime.fromisoformat(data["discount_expires_at"].replace("Z", "+00:00"))
        else:
            product.discount_expires_at = None
    elif "discount_duration" in data and not data["discount_duration"]:
        product.discount_expires_at = None

    if not product.discount_price_pesewas:
        product.discount_expires_at = None

    if "name" in data:
        product.name = data["name"]
    if "description" in data:
        product.description = data["description"]
    if "image_filename" in data:
        img_fn = (data.get("image_filename") or "").strip() or None
        if img_fn and not img_fn.startswith("prod_"):
            return jsonify({"error": "Invalid product image reference."}), 400
        product.image_filename = img_fn
        
    db.session.commit()
    return jsonify({"message": "Product updated"}), 200


@main_bp.route("/api/my-products", methods=["GET"])
@token_required
def get_my_products(current_user):
    if not current_user.seller_profile:
        return jsonify({"products": []}), 200
    products = Product.query.filter_by(
        seller_id=current_user.seller_profile.id
    ).order_by(Product.id.desc()).all()
    return jsonify({
        "products": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "price_pesewas": p.price_pesewas,
                "discount_price_pesewas": p.discount_price_pesewas,
                "discount_expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None,
                "is_active": p.is_active,
                "weight_grams": p.weight_grams,
                "image_filename": p.image_filename,
                "image_url": f"/api/media/{p.image_filename}" if p.image_filename else None,
                "logistics_type": p.logistics_type.value if hasattr(p.logistics_type, 'value') else str(p.logistics_type)
            }
            for p in products
        ]
    }), 200


@main_bp.route("/api/products/<int:product_id>", methods=["DELETE"])
@token_required
def delete_product(current_user, product_id):
    if not current_user.seller_profile and current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Unauthorized"}), 403
    
    product = Product.query.get_or_404(product_id)
    
    # Ownership verification
    if current_user.role != UserRole.ADMIN and product.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "You can only delete products from your own storefront."}), 403

    from models import SavedItem

    # Clean up associated records safely
    SavedItem.query.filter_by(product_id=product.id).delete()
    ProductInquiry.query.filter_by(product_id=product.id).delete()
    ModerationFlag.query.filter_by(target_type=FlagTarget.PRODUCT, target_id=product.id).delete()

    threads = ChatThread.query.filter_by(product_id=product.id).all()
    for t in threads:
        ChatMessage.query.filter_by(thread_id=t.id).delete()
        db.session.delete(t)

    orders = Order.query.filter_by(product_id=product.id).all()
    for o in orders:
        Review.query.filter_by(order_id=o.id).delete()
        db.session.delete(o)

    prod_name = product.name
    db.session.delete(product)
    db.session.commit()
    return jsonify({"message": f"Product '{prod_name}' has been deleted from the marketplace."}), 200

@main_bp.route("/saved")
def saved_page():
    return render_template("saved.html")

@main_bp.route("/shop-settings")
def shop_settings_page():
    return redirect("/settings?tab=store")

@main_bp.route("/api/saved_items", methods=["GET"])
@token_required
def get_saved_items(current_user):
    from models import SavedItem
    query = (
        db.session.query(Product, SellerProfile, Category, SavedItem)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .join(Category, Product.category_id == Category.id)
        .join(SavedItem, Product.id == SavedItem.product_id)
        .filter(SavedItem.user_id == current_user.id)
        .filter(Product.is_active == True)
    )
    
    # Calculate average rating per seller
    reviews_agg = db.session.query(Review.reviewee_id, db.func.avg(Review.rating)).group_by(Review.reviewee_id).all()
    seller_ratings = {r[0]: float(r[1]) for r in reviews_agg}
    
    now_utc = datetime.now(timezone.utc)
    result = []
    for p, s, c, saved in query.all():
        deal_expired = False
        original_price_pesewas = p.price_pesewas
        original_price_ghs = round(p.price_pesewas / 100, 2) if p.price_pesewas else 0

        # Check if discount has expired
        if p.discount_expires_at:
            exp_at = p.discount_expires_at
            if exp_at.tzinfo is None:
                exp_at = exp_at.replace(tzinfo=timezone.utc)
            if exp_at <= now_utc:
                deal_expired = True

        if getattr(saved, "saved_at_discount", False):
            if p.discount_price_pesewas is None:
                deal_expired = True
            elif p.discount_expires_at:
                exp_at = p.discount_expires_at
                if exp_at.tzinfo is None:
                    exp_at = exp_at.replace(tzinfo=timezone.utc)
                if exp_at <= now_utc:
                    deal_expired = True

        if deal_expired:
            active_discount_pesewas = None
            active_discount_ghs = None
        else:
            active_discount_pesewas = p.discount_price_pesewas
            active_discount_ghs = round(p.discount_price_pesewas / 100, 2) if p.discount_price_pesewas else None

        res = {
            "id": p.id,
            "seller_id": s.id,
            "seller_user_id": s.user_id,
            "seller": s.business_name,
            "seller_type": s.seller_type.value if hasattr(s.seller_type, 'value') else str(s.seller_type),
            "is_verified": s.is_verified,
            "region": s.region,
            "category": c.name,
            "name": p.name,
            "description": p.description,
            "price_pesewas": p.price_pesewas,
            "price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
            "original_price_pesewas": original_price_pesewas,
            "original_price_ghs": original_price_ghs,
            "discount_price_pesewas": active_discount_pesewas,
            "discount_price_ghs": active_discount_ghs,
            "discount_expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None,
            "deal_expired": deal_expired,
            "weight_grams": p.weight_grams,
            "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
            "image_filename": p.image_filename,
            "image_url": f"/api/media/{p.image_filename}" if p.image_filename else None,
            "logistics": p.logistics_type.value if hasattr(p.logistics_type, 'value') else str(p.logistics_type),
            "is_saved": True,
            "rating": seller_ratings.get(s.id)
        }
        result.append(res)
    return jsonify(result), 200

@main_bp.route("/api/saved_items/count", methods=["GET"])
@token_required
def get_saved_items_count(current_user):
    from models import SavedItem
    count = SavedItem.query.filter_by(user_id=current_user.id).count()
    return jsonify({"count": count}), 200

@main_bp.route("/api/saved_items", methods=["POST"])
@token_required
def toggle_saved_item(current_user):
    from models import SavedItem
    data = request.get_json() or {}
    product_id = data.get("product_id")
    if not product_id:
        return jsonify({"error": "product_id required"}), 400
        
    existing = SavedItem.query.filter_by(user_id=current_user.id, product_id=product_id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
        count = SavedItem.query.filter_by(user_id=current_user.id).count()
        return jsonify({"message": "Product unsaved", "is_saved": False, "count": count}), 200
    else:
        product = Product.query.get(product_id)
        if not product:
            return jsonify({"error": "Product not found"}), 404

        now_utc = datetime.now(timezone.utc)
        has_deal = False
        if product.discount_price_pesewas is not None:
            if product.discount_expires_at is None:
                has_deal = True
            else:
                exp_at = product.discount_expires_at
                if exp_at.tzinfo is None:
                    exp_at = exp_at.replace(tzinfo=timezone.utc)
                if exp_at > now_utc:
                    has_deal = True

        new_saved = SavedItem(
            user_id=current_user.id,
            product_id=product_id,
            saved_at_discount=has_deal
        )
        db.session.add(new_saved)
        db.session.commit()
        count = SavedItem.query.filter_by(user_id=current_user.id).count()
        return jsonify({"message": "Product saved", "is_saved": True, "count": count}), 201

@main_bp.route("/api/shop-settings", methods=["GET"])
@token_required
def get_shop_settings(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You do not have a seller profile yet.", "is_seller": False}), 404
    sp = current_user.seller_profile
    return jsonify({
        "is_seller": True,
        "id": sp.id,
        "business_name": sp.business_name,
        "seller_type": sp.seller_type.value if hasattr(sp.seller_type, 'value') else str(sp.seller_type),
        "region": sp.region,
        "is_approved": sp.is_approved,
        "is_verified": sp.is_verified,
        "profile_picture": sp.profile_picture,
        "business_certificate": sp.business_certificate
    }), 200

@main_bp.route("/api/shop-settings", methods=["PUT"])
@token_required
def update_shop_settings(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can update shop settings."}), 403
    sp = current_user.seller_profile
    data = request.get_json() or {}
    
    if "business_name" in data and data["business_name"]:
        sp.business_name = data["business_name"].strip()
    if "seller_type" in data and data["seller_type"]:
        try:
            sp.seller_type = SellerType(data["seller_type"].lower())
        except:
            return jsonify({"error": "Invalid seller type"}), 400
    if "region" in data:
        sp.region = data["region"].strip() if data["region"] else None
        
    db.session.commit()
    return jsonify({
        "message": "Shop settings updated successfully!",
        "business_name": sp.business_name,
        "seller_type": sp.seller_type.value if hasattr(sp.seller_type, 'value') else str(sp.seller_type),
        "region": sp.region
    }), 200

@main_bp.route("/api/products", methods=["POST"])
@token_required
@require_idempotency
def create_product(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must apply for a Seller account first."}), 403
    if not current_user.seller_profile.is_approved:
        return jsonify({"error": "Your seller account is pending Admin approval. You cannot list products until approved."}), 403
    
    data = request.get_json() or {}
    name = normalize_unicode(data.get("name"))
    description = normalize_unicode(data.get("description", ""))

    if not name:
        return jsonify({"error": "Product name is required"}), 400
    
    # Invariant 3: Currency minor units (BIGINT Pesewas)
    price_pesewas = None
    if "price_pesewas" in data and data["price_pesewas"] is not None:
        price_pesewas = int(data["price_pesewas"])
    elif "price_ghs" in data and data["price_ghs"] is not None:
        price_pesewas = int(round(float(data["price_ghs"]) * 100))
    else:
        return jsonify({"error": "Product price is required"}), 400
        
    # Natural KG to grams conversion support
    weight_grams = None
    if "weight_grams" in data and data["weight_grams"] is not None:
        weight_grams = int(data["weight_grams"])
    elif "weight_kg" in data and data["weight_kg"] is not None:
        weight_grams = int(round(float(data["weight_kg"]) * 1000))
        
    # Discount in GHS or pesewas
    discount_pesewas = None
    discount_expires = None
    if "discount_price_pesewas" in data and data["discount_price_pesewas"] is not None:
        discount_pesewas = int(data["discount_price_pesewas"])
    elif "discount_price_ghs" in data and data["discount_price_ghs"] is not None:
        discount_pesewas = int(round(float(data["discount_price_ghs"]) * 100))

    if discount_pesewas and "discount_duration" in data and data["discount_duration"]:
        from datetime import datetime, timezone, timedelta
        durations = {
            "2h": timedelta(hours=2),
            "6h": timedelta(hours=6),
            "12h": timedelta(hours=12),
            "24h": timedelta(hours=24),
            "48h": timedelta(hours=48),
            "1w": timedelta(days=7),
            "1m": timedelta(days=30),
        }
        dur = durations.get(data["discount_duration"])
        if dur:
            discount_expires = datetime.now(timezone.utc) + dur
    elif discount_pesewas and "discount_expires_at" in data and data["discount_expires_at"]:
        from datetime import datetime
        discount_expires = datetime.fromisoformat(data["discount_expires_at"].replace("Z", "+00:00"))

    img_fn = (data.get("image_filename") or "").strip() or None
    if img_fn and not img_fn.startswith("prod_"):
        return jsonify({"error": "Invalid product image reference."}), 400

    new_product = Product(
        seller_id=current_user.seller_profile.id,
        category_id=int(data["category_id"]),
        name=name,
        description=description,
        price_pesewas=price_pesewas,
        currency="GHS",
        discount_price_pesewas=discount_pesewas,
        discount_expires_at=discount_expires,
        weight_grams=weight_grams,
        image_filename=img_fn,
        logistics_type=LogisticsType(data.get("logistics_type", "seller_delivery").lower()),
    )
    db.session.add(new_product)
    db.session.commit()
    return jsonify({"message": "Product listed!", "product_id": new_product.id}), 201


@main_bp.route("/api/sellers/<int:seller_id>", methods=["GET"])
def get_seller(seller_id):
    seller = SellerProfile.query.get_or_404(seller_id)
    current_user = get_current_user_optional()
    blocked_by_me, blocked_by_partner = (False, False)
    if current_user and int(current_user.id) != int(seller.user_id):
        blocked_by_me, blocked_by_partner = _get_block_status(current_user.id, seller.user_id)
    seller_pic = _resolve_user_avatar(seller.user, seller)
    products = Product.query.filter_by(seller_id=seller_id, is_active=True).all()

    seller_reviews = (
        Review.query.filter_by(reviewee_id=seller.user_id)
        .order_by(Review.id.desc())
        .all()
    )
    reviewer_ids = list({r.reviewer_id for r in seller_reviews if r.reviewer_id})
    rev_order_ids = list({r.order_id for r in seller_reviews if r.order_id})
    reviewers_map = {
        u.id: u for u in User.query.filter(User.id.in_(reviewer_ids)).all()
    } if reviewer_ids else {}
    orders_map = {
        o.id: o for o in Order.query.filter(Order.id.in_(rev_order_ids)).all()
    } if rev_order_ids else {}
    ord_prod_ids = list({o.product_id for o in orders_map.values() if o.product_id})
    ord_prods_map = {
        p.id: p for p in Product.query.filter(Product.id.in_(ord_prod_ids)).all()
    } if ord_prod_ids else {}

    review_ids = [r.id for r in seller_reviews]
    raw_comments = (
        ReviewComment.query.filter(ReviewComment.review_id.in_(review_ids))
        .order_by(ReviewComment.id.asc())
        .all()
        if review_ids
        else []
    )
    comment_author_ids = list({c.author_id for c in raw_comments if c.author_id})
    comment_authors_map = {
        u.id: u for u in User.query.filter(User.id.in_(comment_author_ids)).all()
    } if comment_author_ids else {}
    comments_by_review = {}
    for c in raw_comments:
        au = comment_authors_map.get(c.author_id)
        is_seller_author = int(c.author_id) == int(seller.user_id)
        comments_by_review.setdefault(c.review_id, []).append({
            "id": c.id,
            "author_id": c.author_id,
            "author_name": (seller.business_name if is_seller_author else ((au.full_name or au.email.split("@")[0]) if au else "Verified Buyer")),
            "author_role": "Seller" if is_seller_author else "Verified Buyer",
            "body": c.body,
            "created_at": _format_utc_iso(c.created_at),
        })

    breakdown = {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0}
    review_items = []
    for r in seller_reviews:
        r_score = max(1, min(5, int(r.rating or 5)))
        breakdown[str(r_score)] += 1
        ru = reviewers_map.get(r.reviewer_id)
        ro = orders_map.get(r.order_id)
        rp = ord_prods_map.get(ro.product_id) if ro else None
        r_comments = comments_by_review.get(r.id, [])
        if not r_comments and getattr(r, "seller_reply", None):
            r_comments = [{
                "id": 0,
                "author_id": seller.user_id,
                "author_name": seller.business_name or "Seller",
                "author_role": "Seller",
                "body": r.seller_reply,
                "created_at": _format_utc_iso(getattr(r, "seller_replied_at", None)),
            }]
        review_items.append({
            "id": r.id,
            "reviewer_id": r.reviewer_id,
            "reviewee_id": r.reviewee_id,
            "order_code": _format_order_code(r.order_id),
            "product_name": rp.name if rp else "Produce Order",
            "reviewer_name": (ru.full_name or ru.email.split("@")[0]) if ru else "Verified Buyer",
            "rating": r_score,
            "comment": r.comment or "",
            "created_at": _format_utc_iso(r.created_at),
            "seller_reply": getattr(r, "seller_reply", None),
            "seller_replied_at": _format_utc_iso(getattr(r, "seller_replied_at", None)),
            "comments": r_comments,
        })

    review_count = len(review_items)
    avg_rating = round(sum(r["rating"] for r in review_items) / review_count, 1) if review_count else None

    return (
        jsonify(
            {
                "id": seller.id,
                "user_id": seller.user_id,
                "business_name": seller.business_name,
                "is_verified": seller.is_verified,
                "profile_picture": seller_pic,
                "profile_picture_url": f"/api/media/{seller_pic}" if seller_pic else None,
                "region": seller.region,
                "blocked_by_me": blocked_by_me,
                "blocked_by_partner": blocked_by_partner,
                "is_blocked": bool(blocked_by_me or blocked_by_partner),
                "avg_rating": avg_rating,
                "review_count": review_count,
                "rating_breakdown": breakdown,
                "reviews": review_items,
                "products": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "description": p.description,
                        "price_pesewas": p.price_pesewas,
                        "price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
                        "discount_price_pesewas": p.discount_price_pesewas,
                        "discount_price_ghs": round(p.discount_price_pesewas / 100, 2) if p.discount_price_pesewas else None,
                        "discount_expires_at": (p.discount_expires_at.strftime('%Y-%m-%dT%H:%M:%SZ') if p.discount_expires_at else None),
                        "weight_grams": p.weight_grams,
                        "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
                        "image_filename": p.image_filename,
                        "image_url": f"/api/media/{p.image_filename}" if p.image_filename else None,
                        "logistics": p.logistics_type.value
                    }
                    for p in products
                ],
            }
        ),
        200,
    )


def _is_thread_participant(thread, user):
    if not thread or not user:
        return False
    if int(thread.buyer_id) == int(user.id):
        return True
    sp = user.seller_profile
    return bool(sp and int(sp.id) == int(thread.seller_id))


def _get_block_status(user_id_a, user_id_b):
    """Return (blocked_by_a, blocked_by_b) tuple between two user IDs."""
    if not user_id_a or not user_id_b:
        return False, False
    uid_a = int(user_id_a)
    uid_b = int(user_id_b)
    blocked_by_me = bool(
        UserBlock.query.filter_by(blocker_id=uid_a, blocked_id=uid_b).first()
    )
    blocked_by_partner = bool(
        UserBlock.query.filter_by(blocker_id=uid_b, blocked_id=uid_a).first()
    )
    return blocked_by_me, blocked_by_partner


def _is_blocked_between(user_id_a, user_id_b):
    blocked_by_me, blocked_by_partner = _get_block_status(user_id_a, user_id_b)
    return bool(blocked_by_me or blocked_by_partner)


# --- PHASE 3 SOCIAL & MODERATION ---
def _merge_buyer_seller_threads(buyer_id, seller_id, new_product_id=None):
    """Ensure a buyer and seller share a single unified thread across all ads."""
    existing = (
        ChatThread.query.filter_by(buyer_id=buyer_id, seller_id=seller_id)
        .order_by(ChatThread.updated_at.desc(), ChatThread.id.desc())
        .all()
    )
    if not existing:
        thread = ChatThread(
            buyer_id=buyer_id,
            seller_id=seller_id,
            product_id=new_product_id,
        )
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
    if new_product_id or len(existing) > 1:
        primary.updated_at = datetime.now(timezone.utc)
        changed = True
    if changed:
        db.session.commit()
    return primary


@main_bp.route("/api/chat/thread", methods=["POST"])
@token_required
def create_thread(current_user):
    data = request.get_json() or {}
    product = Product.query.get_or_404(data["product_id"])
    seller_prof = SellerProfile.query.get(product.seller_id)
    if seller_prof and seller_prof.user_id == current_user.id:
        return jsonify({"error": "You cannot start a chat with yourself."}), 400
    if seller_prof:
        blocked_by_me, blocked_by_partner = _get_block_status(current_user.id, seller_prof.user_id)
        if blocked_by_me:
            return jsonify({"error": "You have blocked this seller. Unblock them on their store page or in Settings -> Account & Security to message them."}), 403
        if blocked_by_partner:
            return jsonify({"error": "Cannot start chat because this user has blocked messaging."}), 403

    thread = _merge_buyer_seller_threads(current_user.id, product.seller_id, new_product_id=product.id)
    return jsonify({"thread_id": thread.id}), 200


def _resolve_thread_partner(thread, current_user, seller_prof):
    """Return (partner_name, partner_user_id, partner_online, partner_last_seen, partner_avatar_url) for a thread."""
    if int(current_user.id) == int(thread.buyer_id):
        partner_name = seller_prof.business_name if seller_prof else "Seller"
        partner_user_id = seller_prof.user_id if seller_prof else None
        seller_owner = User.query.get(partner_user_id) if partner_user_id else None
        pic = _resolve_user_avatar(seller_owner, seller_prof)
    else:
        buyer_user = User.query.get(thread.buyer_id)
        partner_name = (buyer_user.full_name or buyer_user.email) if buyer_user else "User"
        partner_user_id = buyer_user.id if buyer_user else None
        pic = _resolve_user_avatar(buyer_user, buyer_user.seller_profile if buyer_user else None)

    return (
        partner_name,
        partner_user_id,
        is_user_online(partner_user_id),
        get_last_seen_iso(partner_user_id),
        f"/api/media/{pic}" if pic else None,
    )


def _format_utc_iso(dt):
    if not dt:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@main_bp.route("/api/chat/threads", methods=["GET"])
@token_required
def get_threads(current_user):
    seller_prof_id = (
        current_user.seller_profile.id if current_user.seller_profile else -1
    )
    threads = ChatThread.query.filter(
        (ChatThread.buyer_id == current_user.id)
        | (ChatThread.seller_id == seller_prof_id)
    ).order_by(ChatThread.updated_at.desc(), ChatThread.id.desc()).all()
    if not threads:
        return jsonify([]), 200

    pair_groups = {}
    for t in threads:
        pair_groups.setdefault((int(t.buyer_id), int(t.seller_id)), []).append(t)
    if any(len(v) > 1 for v in pair_groups.values()):
        threads = [
            _merge_buyer_seller_threads(b_id, s_id)
            for (b_id, s_id) in pair_groups.keys()
        ]
        threads.sort(key=lambda x: (x.updated_at or datetime.min, x.id), reverse=True)

    thread_ids = [t.id for t in threads]
    product_ids = list({t.product_id for t in threads if t.product_id})
    seller_ids = list({t.seller_id for t in threads if t.seller_id})
    buyer_ids = list({t.buyer_id for t in threads if t.buyer_id and int(t.buyer_id) != int(current_user.id)})

    products_map = {
        p.id: p for p in Product.query.filter(Product.id.in_(product_ids)).all()
    } if product_ids else {}
    sellers_map = {
        s.id: s for s in SellerProfile.query.filter(SellerProfile.id.in_(seller_ids)).all()
    } if seller_ids else {}
    seller_user_ids = list({s.user_id for s in sellers_map.values() if s and s.user_id})
    all_partner_user_ids = list(set(buyer_ids) | set(seller_user_ids))
    partner_users_map = {
        u.id: u for u in User.query.filter(User.id.in_(all_partner_user_ids)).all()
    } if all_partner_user_ids else {}

    partner_uids = set()
    for t in threads:
        if int(t.buyer_id) == int(current_user.id):
            sp = sellers_map.get(t.seller_id)
            if sp and sp.user_id:
                partner_uids.add(int(sp.user_id))
        elif t.buyer_id:
            partner_uids.add(int(t.buyer_id))

    blocked_by_me_set = set()
    blocked_by_partner_set = set()
    if partner_uids:
        p_uid_list = list(partner_uids)
        blocks = UserBlock.query.filter(
            ((UserBlock.blocker_id == current_user.id) & (UserBlock.blocked_id.in_(p_uid_list)))
            | ((UserBlock.blocked_id == current_user.id) & (UserBlock.blocker_id.in_(p_uid_list)))
        ).all()
        for blk in blocks:
            if int(blk.blocker_id) == int(current_user.id):
                blocked_by_me_set.add(int(blk.blocked_id))
            else:
                blocked_by_partner_set.add(int(blk.blocker_id))

    unread_counts_map = dict(
        db.session.query(ChatMessage.thread_id, db.func.count(ChatMessage.id))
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

    last_msgs_by_thread = {}
    for m in (
        ChatMessage.query.filter(ChatMessage.thread_id.in_(thread_ids))
        .order_by(ChatMessage.id.desc())
        .all()
    ):
        if m.thread_id in last_msgs_by_thread:
            continue
        is_sender = int(m.sender_id) == int(current_user.id)
        if (is_sender and getattr(m, "deleted_by_sender", False)) or (
            not is_sender and getattr(m, "deleted_by_recipient", False)
        ):
            continue
        last_msgs_by_thread[m.thread_id] = m

    preview_labels = {
        "audio": "[Voice Note]",
        "video": "[Video]",
        "file": "[Document]",
        "image": "[Photo]",
    }

    result = []
    for t in threads:
        p = products_map.get(t.product_id)
        product_name = p.name if p else "Deleted Product"
        product_price_ghs = round(p.price_pesewas / 100, 2) if (p and p.price_pesewas) else 0
        seller_prof = sellers_map.get(t.seller_id)

        if int(current_user.id) == int(t.buyer_id):
            partner_name = seller_prof.business_name if seller_prof else "Seller"
            partner_user_id = seller_prof.user_id if seller_prof else None
            partner_u = partner_users_map.get(partner_user_id) if partner_user_id else None
            pic = _resolve_user_avatar(partner_u, seller_prof)
        else:
            buyer_user = partner_users_map.get(t.buyer_id)
            partner_name = (buyer_user.full_name or buyer_user.email) if buyer_user else "User"
            partner_user_id = buyer_user.id if buyer_user else None
            pic = _resolve_user_avatar(buyer_user, buyer_user.seller_profile if buyer_user else None)

        partner_online = is_user_online(partner_user_id)
        partner_last_seen = get_last_seen_iso(partner_user_id)
        partner_avatar_url = f"/api/media/{pic}" if pic else None

        last_msg = last_msgs_by_thread.get(t.id)
        last_msg_at = last_msg.created_at if last_msg else t.updated_at
        unread_count = int(unread_counts_map.get(t.id, 0) or 0)
        last_message_preview = ""
        if last_msg:
            if getattr(last_msg, "deleted_for_everyone", False):
                last_message_preview = "This message was deleted"
            elif last_msg.message:
                last_message_preview = last_msg.message
            elif last_msg.image_filename:
                att = getattr(last_msg, "attachment_type", None) or "image"
                last_message_preview = preview_labels.get(att, "[Attachment]")

        p_uid_int = int(partner_user_id) if partner_user_id else None
        blocked_by_me = bool(p_uid_int and p_uid_int in blocked_by_me_set)
        blocked_by_partner = bool(p_uid_int and p_uid_int in blocked_by_partner_set)

        result.append(
            {
                "thread_id": t.id,
                "product_id": t.product_id,
                "product_name": product_name,
                "product_price_ghs": product_price_ghs,
                "partner_name": partner_name,
                "partner_user_id": partner_user_id,
                "partner_avatar_url": partner_avatar_url,
                "partner_online": partner_online,
                "partner_last_seen": partner_last_seen,
                "last_message": last_message_preview,
                "last_message_at": _format_utc_iso(last_msg_at),
                "unread_count": unread_count,
                "is_blocked": bool(blocked_by_me or blocked_by_partner),
                "blocked_by_me": blocked_by_me,
                "blocked_by_partner": blocked_by_partner,
                "is_seller": int(current_user.id) != int(t.buyer_id),
            }
        )
    return jsonify(result), 200


@main_bp.route("/api/chat/unread-count", methods=["GET"])
@token_required
def get_chat_unread_count(current_user):
    seller_prof_id = (
        current_user.seller_profile.id if current_user.seller_profile else -1
    )
    threads = ChatThread.query.filter(
        (ChatThread.buyer_id == current_user.id)
        | (ChatThread.seller_id == seller_prof_id)
    ).all()
    thread_ids = [t.id for t in threads]
    if not thread_ids:
        return jsonify({"unread_count": 0}), 200

    unread_count = ChatMessage.query.filter(
        ChatMessage.thread_id.in_(thread_ids),
        ChatMessage.sender_id != current_user.id,
        ChatMessage.is_read == False,
        ChatMessage.deleted_by_recipient == False,
        ChatMessage.deleted_for_everyone == False,
    ).count()
    return jsonify({"unread_count": unread_count}), 200


@main_bp.route("/api/users/<int:user_id>/public-profile", methods=["GET"])
@token_required
def get_public_user_profile(current_user, user_id):
    u = User.query.get_or_404(user_id)
    if getattr(u, "is_deleted", False):
        return jsonify({"error": "User not found."}), 404
    sp = u.seller_profile
    pic = _resolve_user_avatar(u, sp)
    avg_rating = None
    review_count = 0
    if sp:
        revs = Review.query.filter_by(reviewee_id=u.id).all()
        review_count = len(revs)
        if review_count:
            avg_rating = round(sum(r.rating for r in revs) / review_count, 1)
    return jsonify({
        "id": u.id,
        "full_name": u.full_name or "KFarmer Member",
        "region": (sp.region if sp and sp.region else getattr(u, "region", None)) or "Ghana",
        "role": u.role.value if hasattr(u.role, "value") else str(u.role),
        "profile_picture_url": f"/api/media/{pic}" if pic else None,
        "is_seller": sp is not None,
        "seller_id": sp.id if sp else None,
        "business_name": sp.business_name if sp else None,
        "is_verified": bool(sp and sp.is_verified),
        "avg_rating": avg_rating,
        "review_count": review_count,
        "joined_at": _format_utc_iso(u.created_at),
    }), 200


@main_bp.route("/api/chat/thread/<int:thread_id>", methods=["GET"])
@token_required
def get_thread_detail(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    if not _is_thread_participant(t, current_user):
        return jsonify({"error": "Forbidden: Not a participant in this conversation."}), 403
    p = Product.query.get(t.product_id)
    seller_prof = SellerProfile.query.get(t.seller_id)
    partner_name, partner_user_id, partner_online, partner_last_seen, partner_avatar_url = _resolve_thread_partner(
        t, current_user, seller_prof
    )
    partner_seller_id = None
    if int(current_user.id) == int(t.buyer_id) and seller_prof:
        partner_seller_id = seller_prof.id
    elif partner_user_id:
        p_user = User.query.get(partner_user_id)
        if p_user and p_user.seller_profile:
            partner_seller_id = p_user.seller_profile.id
    blocked_by_me, blocked_by_partner = _get_block_status(current_user.id, partner_user_id)
    return jsonify({
        "thread_id": t.id,
        "product_id": t.product_id,
        "product_is_active": bool(p and p.is_active),
        "seller_id": t.seller_id,
        "buyer_id": t.buyer_id,
        "is_seller": int(current_user.id) != int(t.buyer_id),
        "product_name": p.name if p else "Market Product",
        "product_price_ghs": round(p.price_pesewas / 100, 2) if (p and p.price_pesewas) else 0,
        "weight_kg": round(p.weight_grams / 1000, 2) if (p and p.weight_grams) else None,
        "seller_name": seller_prof.business_name if seller_prof else "Seller",
        "partner_name": partner_name,
        "partner_user_id": partner_user_id,
        "partner_seller_id": partner_seller_id,
        "partner_avatar_url": partner_avatar_url,
        "partner_online": partner_online,
        "partner_last_seen": partner_last_seen,
        "is_blocked": bool(blocked_by_me or blocked_by_partner),
        "blocked_by_me": blocked_by_me,
        "blocked_by_partner": blocked_by_partner,
        "region": seller_prof.region if seller_prof else "Ghana",
    }), 200


@main_bp.route("/api/chat/messages/<int:thread_id>", methods=["GET"])
@token_required
def get_messages(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    if not _is_thread_participant(t, current_user):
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

    messages = (
        ChatMessage.query.filter_by(thread_id=thread_id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        .all()
    )
    out = []
    for m in messages:
        is_sender = int(m.sender_id) == int(current_user.id)
        if (is_sender and getattr(m, "deleted_by_sender", False)) or (
            not is_sender and getattr(m, "deleted_by_recipient", False)
        ):
            continue
        is_everyone = bool(getattr(m, "deleted_for_everyone", False))
        if is_everyone:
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
                "created_at": _format_utc_iso(m.created_at),
            })
            continue
        att_type = getattr(m, "attachment_type", None) or ("image" if m.image_filename else None)
        att_url = f"/api/chat/file/{m.image_filename}" if m.image_filename else None
        out.append({
            "id": m.id,
            "sender_id": m.sender_id,
            "message": m.message,
            "deleted_for_everyone": False,
            "image_filename": m.image_filename,
            "image_url": (f"/api/chat/image/{m.image_filename}" if (m.image_filename and att_type == "image") else None),
            "attachment_type": att_type,
            "attachment_name": getattr(m, "attachment_name", None) or m.image_filename,
            "attachment_url": att_url,
            "created_at": _format_utc_iso(m.created_at),
        })
    return jsonify(out), 200


@main_bp.route("/api/chat/messages/<int:msg_id>/delete", methods=["POST"])
@token_required
def delete_chat_message(current_user, msg_id):
    msg = ChatMessage.query.get_or_404(msg_id)
    thread = ChatThread.query.get(msg.thread_id)
    if not _is_thread_participant(thread, current_user):
        return jsonify({"error": "Forbidden: Not a participant in this conversation."}), 403

    data = request.get_json(silent=True) or {}
    scope = str(data.get("scope") or "me").strip().lower()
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
        db.session.commit()
        emit_to_room(
            "message_deleted",
            {"thread_id": msg.thread_id, "message_id": msg.id, "scope": "everyone"},
            msg.thread_id,
        )
    else:
        if is_sender:
            msg.deleted_by_sender = True
        else:
            msg.deleted_by_recipient = True
        db.session.commit()

    return jsonify({
        "message": "Message deleted.",
        "message_id": msg.id,
        "scope": scope,
    }), 200


@main_bp.route("/api/chat/threads/<int:thread_id>/read", methods=["POST"])
@token_required
def mark_thread_read(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    if not _is_thread_participant(t, current_user):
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
    return jsonify({"message": "Marked as read"}), 200


@main_bp.route("/api/chat/upload-image", methods=["POST"])
@rate_limit(20, 900, "chat_image")
@token_required
def upload_chat_image(current_user):
    return _save_chat_attachment(current_user, allowed_only_images=True)


@main_bp.route("/api/chat/upload-file", methods=["POST"])
@rate_limit(20, 900, "chat_file")
@token_required
def upload_chat_file(current_user):
    return _save_chat_attachment(current_user, allowed_only_images=False)


def _save_chat_attachment(current_user, allowed_only_images=False):
    file_obj = request.files.get("file") or request.files.get("image") or request.files.get("audio")
    if not file_obj or not file_obj.filename:
        return jsonify({"error": "Attachment file is required."}), 400

    filename = secure_filename(file_obj.filename) or "attachment"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    mimetype = (file_obj.mimetype or "").lower()

    image_exts = {"png", "jpg", "jpeg", "webp"}
    audio_exts = {"ogg", "m4a", "mp3", "wav"}
    video_exts = {"mp4", "mov"}
    doc_exts = {"pdf", "doc", "docx", "txt", "xls", "xlsx", "csv"}

    att_type = None
    max_bytes = 5 * 1024 * 1024
    if ext in image_exts:
        att_type = "image"
        max_bytes = 5 * 1024 * 1024
    elif not allowed_only_images:
        if ext in audio_exts or (ext == "webm" and (mimetype.startswith("audio/") or "audio" in request.files)):
            att_type = "audio"
            max_bytes = 3 * 1024 * 1024
        elif ext in video_exts or (ext == "webm"):
            att_type = "video"
            max_bytes = 8 * 1024 * 1024
        elif ext in doc_exts:
            att_type = "file"
            max_bytes = 5 * 1024 * 1024

    if not att_type:
        return jsonify({
            "error": "Unsupported attachment format. Allowed: photos (png/jpg/webp), voice notes (webm/ogg/mp3/m4a/wav), videos (mp4/webm/mov), docs (pdf/doc/docx/xls/xlsx/csv/txt)."
        }), 400

    raw_bytes = file_obj.read()
    if not raw_bytes or len(raw_bytes) > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        return jsonify({"error": f"Attachment must be non-empty and under {limit_mb} MB."}), 400

    unique_name = f"chat_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:16]}_{filename}"
    content_type = mimetype or "application/octet-stream"
    _store_uploaded_document(unique_name, raw_bytes, content_type)
    db.session.commit()

    try:
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)
        with open(os.path.join(UPLOAD_FOLDER, unique_name), "wb") as fp:
            fp.write(raw_bytes)
    except Exception as exc:
        logger.warning(f"Local chat attachment disk cache skipped: {exc}")

    return jsonify({
        "filename": unique_name,
        "url": f"/api/chat/file/{unique_name}" if att_type != "image" else f"/api/chat/image/{unique_name}",
        "attachment_type": att_type,
        "attachment_name": filename,
    }), 201


@main_bp.route("/api/chat/image/<path:filename>", methods=["GET"])
def serve_chat_image(filename):
    return _serve_chat_stored_file(filename, force_download=False)


@main_bp.route("/api/chat/file/<path:filename>", methods=["GET"])
def serve_chat_file(filename):
    return _serve_chat_stored_file(filename, force_download=None)


def _serve_chat_stored_file(filename, force_download=None):
    safe_name = os.path.basename(filename or "").strip()
    if not safe_name or not safe_name.startswith("chat_"):
        return jsonify({"error": "Forbidden attachment access."}), 403

    ext = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    inline_safe = {"png", "jpg", "jpeg", "webp", "mp4", "webm", "mov", "ogg", "mp3", "m4a", "wav", "pdf"}
    disp = "attachment" if (force_download is True or (force_download is None and ext not in inline_safe)) else "inline"

    doc = UploadedDocument.query.filter_by(filename=safe_name).first()
    if doc:
        return Response(
            doc.data,
            mimetype=doc.content_type or "application/octet-stream",
            headers={
                "Content-Disposition": f'{disp}; filename="{safe_name}"',
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
            },
        )

    candidate = os.path.join(UPLOAD_FOLDER, safe_name)
    if os.path.isfile(candidate):
        return send_file(candidate, as_attachment=(disp == "attachment"))

    return jsonify({"error": "Attachment not found."}), 404


@main_bp.route("/api/report", methods=["POST"])
@rate_limit(10, 900, "report")
@token_required
def report_target(current_user):
    # Support both multipart/form-data and JSON payloads
    if request.content_type and "multipart/form-data" in request.content_type:
        target_type_raw = (request.form.get("type") or "").strip()
        target_id_raw = request.form.get("target_id")
        category = (request.form.get("category") or "").strip()
        reason = (request.form.get("reason") or "").strip()
        evidence_file_obj = request.files.get("evidence")
    else:
        data = request.get_json() or {}
        target_type_raw = str(data.get("type") or "").strip()
        target_id_raw = data.get("target_id")
        category = str(data.get("category") or "").strip()
        reason = str(data.get("reason") or "").strip()
        evidence_file_obj = None

    if not target_type_raw or not target_id_raw:
        return jsonify({"error": "Target type and target_id are required."}), 400

    try:
        flag_target = FlagTarget(target_type_raw)
    except ValueError:
        return jsonify({"error": f"Invalid target type '{target_type_raw}'."}), 400

    try:
        target_id = int(target_id_raw)
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid target_id."}), 400

    if not category or category not in REPORT_CATEGORIES:
        return jsonify({
            "error": "A valid violation category must be selected from the approved list.",
            "allowed_categories": list(REPORT_CATEGORIES.keys())
        }), 400

    if not reason:
        return jsonify({"error": "Please provide specific details explaining the violation."}), 400

    # Invariant 2: Unicode normalization
    reason = normalize_unicode(reason)

    # Invariant 1: Zero Client Trust - Validate target existence
    if flag_target == FlagTarget.PRODUCT:
        target_product = Product.query.get(target_id)
        if not target_product:
            return jsonify({"error": "Reported product listing does not exist."}), 404
    elif flag_target == FlagTarget.SELLER:
        target_seller = SellerProfile.query.get(target_id)
        if not target_seller:
            return jsonify({"error": "Reported seller account does not exist."}), 404
        if target_seller.user_id == current_user.id:
            return jsonify({"error": "You cannot file a moderation report against yourself."}), 400
    elif flag_target == FlagTarget.USER:
        if current_user.id == target_id:
            return jsonify({"error": "You cannot file a moderation report against yourself."}), 400
        target_user = User.query.get(target_id)
        if not target_user:
            return jsonify({"error": "Reported user account does not exist."}), 404

    # Handle optional pictorial/document evidence
    saved_evidence_name = None
    if evidence_file_obj and evidence_file_obj.filename:
        filename = secure_filename(evidence_file_obj.filename)
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in ALLOWED_EVIDENCE_EXTENSIONS:
            return jsonify({"error": f"Invalid evidence file type. Allowed: {', '.join(ALLOWED_EVIDENCE_EXTENSIONS)}"}), 400

        raw_bytes = evidence_file_obj.read()
        if not raw_bytes or len(raw_bytes) > 10 * 1024 * 1024:
            return jsonify({"error": "Evidence file must be non-empty and under 10 MB."}), 400

        import time
        unique_name = f"flag_{current_user.id}_{int(time.time())}_{filename}"
        _store_uploaded_document(unique_name, raw_bytes, evidence_file_obj.mimetype or "application/octet-stream")
        try:
            os.makedirs(EVIDENCE_FOLDER, exist_ok=True)
            with open(os.path.join(EVIDENCE_FOLDER, unique_name), "wb") as fp:
                fp.write(raw_bytes)
        except Exception as exc:
            logger.warning(f"Local evidence disk cache skipped: {exc}")
        saved_evidence_name = unique_name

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
        "flag_id": new_flag.id
    }), 201


@main_bp.route("/api/block", methods=["POST"])
@token_required
def block_user(current_user):
    data = request.get_json() or {}
    try:
        target_user_id = int(data.get("user_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid integer user_id required"}), 400
    if int(current_user.id) == target_user_id:
        return jsonify({"error": "You cannot block yourself."}), 400
    if not UserBlock.query.filter_by(
        blocker_id=int(current_user.id), blocked_id=target_user_id
    ).first():
        db.session.add(
            UserBlock(blocker_id=int(current_user.id), blocked_id=target_user_id)
        )
        db.session.commit()
    return jsonify({"message": "User blocked."}), 200


@main_bp.route("/api/unblock", methods=["POST"])
@token_required
def unblock_user(current_user):
    data = request.get_json() or {}
    try:
        target_user_id = int(data.get("user_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid integer user_id required"}), 400
    block = UserBlock.query.filter_by(
        blocker_id=int(current_user.id), blocked_id=target_user_id
    ).first()
    if block:
        db.session.delete(block)
        db.session.commit()
    return jsonify({"message": "User unblocked."}), 200


# --- PHASE 3 GOD-MODE ADMIN ENGINES ---
@main_bp.route("/api/admin/sellers", methods=["GET"])
@token_required
def admin_get_sellers(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    sellers = SellerProfile.query.order_by(SellerProfile.id.desc()).all()
    return (
        jsonify(
            [
                {
                    "id": s.id,
                    "user_id": s.user_id,
                    "name": s.business_name,
                    "business_name": s.business_name,
                    "seller_type": s.seller_type.value if hasattr(s.seller_type, 'value') else str(s.seller_type),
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
                for s in sellers
            ]
        ),
        200,
    )


def _notify_user_from_admin(user_obj, subject, message_text, email_subject=None, async_email=False):
    """Store an administrative notice for the user's inbox and deliver an email copy."""
    if not user_obj:
        return None, False
    from html import escape as _html_escape

    subj = (subject or "Official Message from Administration").strip()[:150]
    body_txt = normalize_unicode(message_text or "").strip()
    if not body_txt:
        return None, False

    notice = SupportTicket(
        user_id=user_obj.id,
        subject=subj,
        message=f"[ADMIN MESSAGE]: {body_txt}",
        is_resolved=True,
    )
    db.session.add(notice)

    email_sent = False
    if user_obj.email and has_email_provider():
        mail_subj = (email_subject or f"KFarmer: {subj}").strip()[:200]
        greeting_name = _user_display_name(user_obj)
        body_lower = body_txt.lower()
        if body_lower.startswith("dear ") or body_lower.startswith("hello "):
            plain_body = f"{body_txt}\n\n--\nKFarmer Administration & Support"
        else:
            plain_body = (
                f"Hello {greeting_name},\n\n"
                f"{body_txt}\n\n"
                f"--\nKFarmer Administration & Support"
            )
        html_body = (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:560px;margin:0 auto;"
            "padding:20px;border:1px solid #e2e8f0;border-radius:12px;'>"
            "<h2 style='margin:0 0 10px;color:#15803d;font-size:18px;'>KFarmer Administration</h2>"
            f"<p style='margin:0 0 10px;font-weight:700;color:#0f172a;'>{_html_escape(subj)}</p>"
            f"<p style='margin:0 0 16px;color:#334155;white-space:pre-line;line-height:1.55;'>{_html_escape(body_txt)}</p>"
            "<hr style='border:none;border-top:1px solid #e2e8f0;margin:16px 0;'>"
            "<p style='margin:0;font-size:12px;color:#64748b;'>You can also read this notice inside your KFarmer Messages &amp; Inbox.</p>"
            "</div>"
        )
        outbox = enqueue_email(user_obj.email, mail_subj, plain_body, html_body=html_body)
        db.session.commit()
        if async_email:
            dispatch_outbox_async(current_app._get_current_object(), outbox.id)
            email_sent = True
        else:
            email_sent = bool(deliver_email_now(outbox.id))
    else:
        db.session.commit()

    return notice, email_sent


def _user_display_name(user_obj):
    if not user_obj:
        return "KFarmer Member"
    name = (user_obj.full_name or "").strip()
    if name:
        return name
    if user_obj.email:
        return user_obj.email.split("@")[0]
    return "KFarmer Member"


def _notify_user_suspension(user_obj, async_email=False):
    name = _user_display_name(user_obj)
    msg = (
        f"Dear {name},\n\n"
        "Your KFarmer account has been suspended by Administration due to a platform policy or fair-trade review. "
        "While suspended, you cannot sign in or trade on the marketplace, and any active listings are temporarily hidden.\n\n"
        "If you believe this was a mistake or would like to appeal, please contact KFarmer Support at supportkfarmer@gmail.com or 0559477213."
    )
    return _notify_user_from_admin(
        user_obj,
        "Account Suspended",
        msg,
        email_subject="KFarmer Account Suspended",
        async_email=async_email,
    )


def _notify_user_reactivation(user_obj, async_email=False):
    name = _user_display_name(user_obj)
    msg = (
        f"Dear {name},\n\n"
        "Good news! Your KFarmer account has been reactivated by Administration. "
        "You can now sign in and resume buying, selling, and messaging on KFarmer.\n\n"
        "Welcome back to KFarmer!"
    )
    return _notify_user_from_admin(
        user_obj,
        "Account Reactivated",
        msg,
        email_subject="KFarmer Account Reactivated",
        async_email=async_email,
    )


@main_bp.route("/api/admin/sellers/<int:seller_id>/approve", methods=["POST"])
@token_required
def admin_approve_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_approved = True
    owner = User.query.get(seller.user_id)
    _, email_sent = _notify_user_from_admin(
        owner,
        "Shop / Seller Application Approved",
        f"Congratulations! Your seller storefront '{seller.business_name}' has been approved. You can now list produce on KFarmer.",
        email_subject=f"KFarmer Storefront Approved — '{seller.business_name}'",
    )
    return jsonify({
        "message": f"Seller '{seller.business_name}' approved successfully.",
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/sellers/<int:seller_id>/reject", methods=["POST"])
@token_required
def admin_reject_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get_or_404(seller_id)
    data = request.get_json(silent=True) or {}
    reason = normalize_unicode(data.get("reason") or "").strip()
    reason_suffix = f" Reason: {reason}" if reason else ""
    seller.is_approved = False
    for p in Product.query.filter_by(seller_id=seller.id).all():
        p.is_active = False
    owner = User.query.get(seller.user_id)
    _, email_sent = _notify_user_from_admin(
        owner,
        "Storefront Approval Revoked",
        f"Your seller storefront '{seller.business_name}' approval has been suspended/revoked.{reason_suffix} Please contact Support for assistance.",
        email_subject=f"KFarmer Storefront Status Update — '{seller.business_name}'",
    )
    return jsonify({
        "message": f"Seller '{seller.business_name}' approval revoked.",
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/sellers/<int:seller_id>/decline", methods=["POST"])
@token_required
def admin_decline_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get_or_404(seller_id)
    biz_name = seller.business_name
    owner = User.query.get(seller.user_id)
    data = request.get_json(silent=True) or {}
    reason = normalize_unicode(data.get("reason") or "").strip()

    # Clean up any draft products/orders/threads tied to this seller profile before deleting
    for o in Order.query.filter_by(seller_id=seller.id).all():
        Review.query.filter_by(order_id=o.id).delete()
        db.session.delete(o)
    for t in ChatThread.query.filter_by(seller_id=seller.id).all():
        ChatMessage.query.filter_by(thread_id=t.id).delete()
        db.session.delete(t)
    for p in Product.query.filter_by(seller_id=seller.id).all():
        SavedItem.query.filter_by(product_id=p.id).delete()
        ProductInquiry.query.filter_by(product_id=p.id).delete()
        ModerationFlag.query.filter_by(target_type=FlagTarget.PRODUCT, target_id=p.id).delete()
        db.session.delete(p)

    db.session.delete(seller)
    email_sent = False
    if owner:
        reason_suffix = f" Reason: {reason}" if reason else ""
        _, email_sent = _notify_user_from_admin(
            owner,
            "Shop / Seller Application Declined",
            f"Your seller application for '{biz_name}' was declined.{reason_suffix} You can update your details and re-apply anytime.",
            email_subject=f"KFarmer Shop Application Update — '{biz_name}'",
        )
    else:
        db.session.commit()

    return jsonify({
        "message": f"Seller application '{biz_name}' declined and removed.",
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/verify/<int:seller_id>", methods=["POST"])
@token_required
def admin_verify_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_verified = True
    seller.is_approved = True
    owner = User.query.get(seller.user_id)
    _, email_sent = _notify_user_from_admin(
        owner,
        "Verified Seller Badge Granted",
        f"Your storefront '{seller.business_name}' has been officially verified by KFarmer Administration.",
    )
    return jsonify({
        "message": f"Seller '{seller.business_name}' granted Verification Badge.",
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/unverify/<int:seller_id>", methods=["POST"])
@token_required
def admin_unverify_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_verified = False
    owner = User.query.get(seller.user_id)
    _, email_sent = _notify_user_from_admin(
        owner,
        "Verification Badge Removed",
        f"The Verified Seller badge has been removed from '{seller.business_name}'. You may re-submit updated documents in Shop Settings.",
    )
    return jsonify({
        "message": f"Verification Badge removed from '{seller.business_name}'.",
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/reviews", methods=["GET"])
@token_required
def admin_get_reviews(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    reviews = Review.query.all()
    return (
        jsonify(
            [{"id": r.id, "rating": r.rating, "comment": r.comment} for r in reviews]
        ),
        200,
    )


@main_bp.route("/api/admin/reviews/<int:review_id>", methods=["DELETE"])
@token_required
def admin_delete_review(current_user, review_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    review = Review.query.get(review_id)
    db.session.delete(review)
    db.session.commit()
    return jsonify({"message": "Review deleted."}), 200


@main_bp.route("/api/admin/documents/<path:filename>", methods=["GET"])
@token_required
def admin_view_document(current_user, filename):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    safe_name = os.path.basename(filename or "").strip()
    if not safe_name:
        return jsonify({"error": "Invalid document name."}), 400

    doc = UploadedDocument.query.filter_by(filename=safe_name).first()
    if doc:
        return Response(
            doc.data,
            mimetype=doc.content_type or "application/octet-stream",
            headers={
                "Content-Disposition": f'inline; filename="{safe_name}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    for folder in (UPLOAD_FOLDER, EVIDENCE_FOLDER):
        candidate = os.path.join(folder, safe_name)
        if os.path.isfile(candidate):
            return send_file(candidate)

    return jsonify({"error": "Document file not found. Ask the user to re-upload."}), 404


@main_bp.route("/api/admin/flags", methods=["GET"])
@token_required
def admin_get_flags(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    flags = ModerationFlag.query.order_by(ModerationFlag.created_at.desc()).all()
    results = []
    for f in flags:
        reporter = User.query.get(f.reporter_id)
        t_type = f.target_type.value if hasattr(f.target_type, "value") else str(f.target_type)
        target_name = f"ID #{f.target_id}"
        target_email = None
        target_user_id = None

        if t_type == "user":
            tu = User.query.get(f.target_id)
            if tu:
                target_name = tu.full_name or tu.email
                target_email = tu.email
                target_user_id = tu.id
        elif t_type == "seller":
            sp = SellerProfile.query.get(f.target_id)
            if sp:
                target_name = sp.business_name
                if sp.user:
                    target_email = sp.user.email
                    target_user_id = sp.user.id
        elif t_type == "product":
            prod = Product.query.get(f.target_id)
            if prod:
                target_name = prod.name
                sp = SellerProfile.query.get(prod.seller_id)
                if sp and sp.user:
                    target_email = sp.user.email
                    target_user_id = sp.user.id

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
            "created_at": f.created_at.strftime("%Y-%m-%d %H:%M") if f.created_at else "Recent",
        })
    return jsonify(results), 200


@main_bp.route("/api/support", methods=["POST"])
@rate_limit(10, 900, "support")
@token_required
def create_support_ticket(current_user):
    data = request.get_json()
    if not data or not data.get("subject") or not data.get("message"): return jsonify({"error": "Subject and Message required"}), 400
    ticket = SupportTicket(user_id=current_user.id, subject=data["subject"], message=data["message"])
    db.session.add(ticket)
    db.session.commit()
    return jsonify({"message": "Ticket securely transmitted to Admin HQ."}), 201

@main_bp.route("/api/admin/support", methods=["GET"])
@token_required
def admin_get_support(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    all_tickets = SupportTicket.query.order_by(SupportTicket.id.desc()).all()
    tickets = [
        t for t in all_tickets
        if not (t.message or "").startswith("[ADMIN MESSAGE]:")
        and not (t.subject or "").startswith("[ANNOUNCEMENT:")
    ]
    res = []
    for t in tickets:
        u = User.query.get(t.user_id)
        res.append({
            "id": t.id,
            "subject": t.subject,
            "message": t.message,
            "resolved": t.is_resolved,
            "email": u.email if u else "Unknown"
        })
    return jsonify(res), 200

@main_bp.route("/api/admin/support/<int:ticket_id>/reply", methods=["POST"])
@token_required
def admin_reply_support(current_user, ticket_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    ticket = SupportTicket.query.get_or_404(ticket_id)
    data = request.get_json(silent=True) or {}
    reply_text = normalize_unicode(data.get("reply") or data.get("message") or "").strip()

    ticket.is_resolved = True
    email_sent = False
    if reply_text:
        target_user = User.query.get(ticket.user_id)
        _, email_sent = _notify_user_from_admin(
            target_user,
            f"Re: {ticket.subject}"[:150],
            reply_text,
            email_subject=f"KFarmer Support Reply: {ticket.subject}",
        )
    else:
        db.session.commit()

    return jsonify({
        "message": (
            "Reply delivered to user's inbox and email; ticket marked resolved."
            if email_sent
            else "Reply delivered to user's inbox and ticket marked resolved."
        ),
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/users", methods=["GET"])
@token_required
def admin_get_users(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    users = User.query.order_by(User.id.desc()).all()
    result = []
    for u in users:
        sp = u.seller_profile
        p_count = Product.query.filter_by(seller_id=sp.id).count() if sp else 0
        is_del = getattr(u, 'is_deleted', False)
        if is_del:
            status = "deleted"
        elif not u.is_active:
            status = "suspended"
        else:
            status = "active"

        user_region = (sp.region if sp and sp.region else getattr(u, 'region', None)) or "Ghana"

        result.append({
            "id": u.id,
            "email": u.email,
            "full_name": u.full_name or "",
            "dob": getattr(u, 'dob', None) or "Not set",
            "gender": getattr(u, 'gender', None) or "Not specified",
            "region": user_region,
            "role": u.role.value,
            "is_active": u.is_active,
            "is_deleted": is_del,
            "status": status,
            "created_at": u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else "",
            "is_seller": sp is not None,
            "business_name": sp.business_name if sp else None,
            "seller_type": sp.seller_type.value if sp else None,
            "is_verified": sp.is_verified if sp else False,
            "product_count": p_count
        })
    return jsonify(result), 200


@main_bp.route("/api/admin/users/<int:user_id>", methods=["DELETE"])
@token_required
def admin_delete_user(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    if current_user.id == user_id:
        return jsonify({"error": "You cannot delete your own admin account."}), 400
    
    target_user = User.query.get(user_id)
    if not target_user:
        return jsonify({"error": "User not found."}), 404

    permanent = request.args.get("permanent", "false").lower() == "true"

    if not permanent:
        # Soft delete: mark deleted and inactive, deactivate seller listings, keep history
        target_user.is_deleted = True
        target_user.is_active = False
        if target_user.seller_profile:
            for p in Product.query.filter_by(seller_id=target_user.seller_profile.id).all():
                p.is_active = False
        db.session.commit()
        return jsonify({
            "message": f"User {target_user.email} moved to Deleted Users archive. You can restore or permanently wipe them anytime.",
            "is_deleted": True
        }), 200

    # Permanent Wipe from Database
    from models import (
        SavedItem, ModerationFlag, UserBlock, ChatMessage, ChatThread,
        Order, Review, ProductInquiry, SupportTicket
    )

    PasswordResetOTP.query.filter_by(user_id=user_id).delete()
    EmailVerificationOTP.query.filter_by(user_id=user_id).delete()
    IdempotencyRecord.query.filter_by(user_id=user_id).delete()
    SavedItem.query.filter_by(user_id=user_id).delete()
    ChatMessage.query.filter_by(sender_id=user_id).delete()
    UserBlock.query.filter((UserBlock.blocker_id == user_id) | (UserBlock.blocked_id == user_id)).delete()
    ModerationFlag.query.filter_by(reporter_id=user_id).delete()
    SupportTicket.query.filter_by(user_id=user_id).delete()
    ProductInquiry.query.filter_by(buyer_id=user_id).delete()
    Review.query.filter((Review.reviewer_id == user_id) | (Review.reviewee_id == user_id)).delete()

    if target_user.seller_profile:
        seller_id = target_user.seller_profile.id
        orders_seller = Order.query.filter_by(seller_id=seller_id).all()
        for o in orders_seller:
            Review.query.filter_by(order_id=o.id).delete()
            db.session.delete(o)

        prods = Product.query.filter_by(seller_id=seller_id).all()
        for p in prods:
            SavedItem.query.filter_by(product_id=p.id).delete()
            ProductInquiry.query.filter_by(product_id=p.id).delete()
            ChatThread.query.filter_by(product_id=p.id).delete()
            db.session.delete(p)

        ChatThread.query.filter_by(seller_id=seller_id).delete()
        db.session.delete(target_user.seller_profile)

    orders_buyer = Order.query.filter_by(buyer_id=user_id).all()
    for o in orders_buyer:
        Review.query.filter_by(order_id=o.id).delete()
        db.session.delete(o)

    ChatThread.query.filter_by(buyer_id=user_id).delete()
    email_deleted = target_user.email
    db.session.delete(target_user)
    db.session.commit()
    return jsonify({"message": f"User {email_deleted} permanently wiped from platform database."}), 200


@main_bp.route("/api/admin/users/<int:user_id>/restore", methods=["POST"])
@token_required
def admin_restore_user(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    target_user = User.query.get_or_404(user_id)
    target_user.is_deleted = False
    target_user.is_active = True
    if target_user.seller_profile and target_user.seller_profile.is_approved:
        for p in Product.query.filter_by(seller_id=target_user.seller_profile.id).all():
            p.is_active = True
    _, email_sent = _notify_user_reactivation(target_user)
    return jsonify({
        "message": f"User {target_user.email} successfully restored to Active Users.",
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/users/<int:user_id>/toggle-status", methods=["POST"])
@token_required
def admin_toggle_user_status(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    if current_user.id == user_id:
        return jsonify({"error": "You cannot deactivate your own admin account."}), 400
    target = User.query.get_or_404(user_id)
    target.is_active = not target.is_active
    if not target.is_active:
        if target.seller_profile:
            for p in Product.query.filter_by(seller_id=target.seller_profile.id).all():
                p.is_active = False
        _, email_sent = _notify_user_suspension(target)
    else:
        if target.seller_profile and target.seller_profile.is_approved:
            for p in Product.query.filter_by(seller_id=target.seller_profile.id).all():
                p.is_active = True
        _, email_sent = _notify_user_reactivation(target)
    status_label = "activated" if target.is_active else "suspended / deactivated"
    return jsonify({
        "message": f"User {target.email} is now {status_label}.",
        "is_active": target.is_active,
        "email_sent": email_sent,
    }), 200


@main_bp.route("/api/admin/users/<int:user_id>/conversation", methods=["GET"])
@token_required
def admin_get_user_conversation(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    target = User.query.get_or_404(user_id)
    rows = (
        SupportTicket.query.filter_by(user_id=target.id)
        .order_by(SupportTicket.id.asc())
        .all()
    )
    messages = []
    for t in rows:
        subj = t.subject or ""
        raw_msg = t.message or ""
        if subj.startswith("[ANNOUNCEMENT:") or subj.endswith("Responded to Your Review"):
            continue
        is_admin_msg = raw_msg.startswith("[ADMIN MESSAGE]:")
        clean_msg = raw_msg.replace("[ADMIN MESSAGE]:", "", 1).strip() if is_admin_msg else raw_msg
        messages.append({
            "id": t.id,
            "sender": "admin" if is_admin_msg else "user",
            "subject": subj,
            "message": clean_msg,
            "created_at": _format_utc_iso(t.created_at),
        })
    return jsonify({
        "user": {
            "id": target.id,
            "full_name": target.full_name,
            "email": target.email,
            "phone": getattr(target, "phone", None),
            "is_active": target.is_active,
            "online_now": is_user_active_on_site(target.id),
        },
        "messages": messages,
    }), 200


@main_bp.route("/api/admin/users/<int:user_id>/message", methods=["POST"])
@token_required
def admin_message_user(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    target = User.query.get_or_404(user_id)
    data = request.get_json() or {}
    subject = data.get("subject", "Official Message from Administration")
    message = normalize_unicode(data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Message content is required."}), 400
    ticket, email_sent = _notify_user_from_admin(target, subject, message)
    return jsonify({
        "message": (
            f"Direct message delivered to {target.email} (inbox & email)."
            if email_sent
            else f"Direct message delivered to {target.email}'s inbox."
        ),
        "email_sent": email_sent,
        "sent_message": {
            "id": ticket.id if ticket else None,
            "sender": "admin",
            "subject": subject,
            "message": message,
            "created_at": _format_utc_iso(ticket.created_at if ticket else datetime.now(timezone.utc)),
        },
    }), 200


@main_bp.route("/api/admin/users/batch", methods=["POST"])
@token_required
def admin_batch_users(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403

    data = request.get_json() or {}
    user_ids = data.get("user_ids", [])
    action = str(data.get("action", "")).strip().lower()

    if not isinstance(user_ids, list) or len(user_ids) == 0:
        return jsonify({"error": "user_ids must be a non-empty list of IDs."}), 400

    valid_actions = {"delete", "purge", "suspend", "activate"}
    if action not in valid_actions:
        return jsonify({"error": f"Invalid action '{action}'. Allowed: {', '.join(valid_actions)}"}), 400

    clean_ids = [int(uid) for uid in user_ids if isinstance(uid, (int, str)) and str(uid).isdigit() and int(uid) != current_user.id]

    if len(clean_ids) == 0:
        return jsonify({"error": "No valid user accounts targeted (cannot target your own account)."}), 400

    affected_count = 0

    if action == "suspend":
        affected_count = User.query.filter(User.id.in_(clean_ids)).update({"is_active": False}, synchronize_session=False)
        seller_ids = [s.id for s in SellerProfile.query.filter(SellerProfile.user_id.in_(clean_ids)).all()]
        if seller_ids:
            Product.query.filter(Product.seller_id.in_(seller_ids)).update({"is_active": False}, synchronize_session=False)
        db.session.commit()
        for u in User.query.filter(User.id.in_(clean_ids)).all():
            _notify_user_suspension(u, async_email=True)

    elif action == "activate":
        affected_count = User.query.filter(User.id.in_(clean_ids)).update({"is_active": True, "is_deleted": False}, synchronize_session=False)
        seller_ids = [s.id for s in SellerProfile.query.filter(SellerProfile.user_id.in_(clean_ids), SellerProfile.is_approved == True).all()]
        if seller_ids:
            Product.query.filter(Product.seller_id.in_(seller_ids)).update({"is_active": True}, synchronize_session=False)
        db.session.commit()
        for u in User.query.filter(User.id.in_(clean_ids)).all():
            _notify_user_reactivation(u, async_email=True)

    elif action == "delete":
        affected_count = User.query.filter(User.id.in_(clean_ids)).update({"is_deleted": True, "is_active": False}, synchronize_session=False)
        seller_ids = [s.id for s in SellerProfile.query.filter(SellerProfile.user_id.in_(clean_ids)).all()]
        if seller_ids:
            Product.query.filter(Product.seller_id.in_(seller_ids)).update({"is_active": False}, synchronize_session=False)
        db.session.commit()

    elif action == "purge":
        for uid in clean_ids:
            target = User.query.get(uid)
            if not target:
                continue

            PasswordResetOTP.query.filter_by(user_id=uid).delete()
            EmailVerificationOTP.query.filter_by(user_id=uid).delete()
            IdempotencyRecord.query.filter_by(user_id=uid).delete()
            SavedItem.query.filter_by(user_id=uid).delete()
            ChatMessage.query.filter_by(sender_id=uid).delete()
            UserBlock.query.filter((UserBlock.blocker_id == uid) | (UserBlock.blocked_id == uid)).delete()
            ModerationFlag.query.filter_by(reporter_id=uid).delete()
            SupportTicket.query.filter_by(user_id=uid).delete()
            ProductInquiry.query.filter_by(buyer_id=uid).delete()
            Review.query.filter((Review.reviewer_id == uid) | (Review.reviewee_id == uid)).delete()

            if target.seller_profile:
                sid = target.seller_profile.id
                orders_seller = Order.query.filter_by(seller_id=sid).all()
                for o in orders_seller:
                    Review.query.filter_by(order_id=o.id).delete()
                    db.session.delete(o)

                prods = Product.query.filter_by(seller_id=sid).all()
                for p in prods:
                    SavedItem.query.filter_by(product_id=p.id).delete()
                    ProductInquiry.query.filter_by(product_id=p.id).delete()
                    ChatThread.query.filter_by(product_id=p.id).delete()
                    ModerationFlag.query.filter_by(target_type=FlagTarget.PRODUCT, target_id=p.id).delete()
                    db.session.delete(p)

                ModerationFlag.query.filter_by(target_type=FlagTarget.SELLER, target_id=sid).delete()
                ChatThread.query.filter_by(seller_id=sid).delete()
                db.session.delete(target.seller_profile)

            orders_buyer = Order.query.filter_by(buyer_id=uid).all()
            for o in orders_buyer:
                Review.query.filter_by(order_id=o.id).delete()
                db.session.delete(o)

            ChatThread.query.filter_by(buyer_id=uid).delete()
            db.session.delete(target)
            affected_count += 1

        db.session.commit()

    logger.info(f"Admin {current_user.email} executed batch {action} on {affected_count} users")
    return jsonify({
        "message": f"Successfully executed batch {action} on {affected_count} user(s).",
        "count": affected_count,
        "action": action
    }), 200


@main_bp.route("/api/admin/sellers/batch", methods=["POST"])
@token_required
def admin_batch_sellers(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403

    data = request.get_json() or {}
    seller_ids = data.get("seller_ids", [])
    action = str(data.get("action", "")).strip().lower()

    if not isinstance(seller_ids, list) or len(seller_ids) == 0:
        return jsonify({"error": "seller_ids must be a non-empty list of IDs."}), 400

    valid_actions = {"approve", "reject", "verify", "unverify"}
    if action not in valid_actions:
        return jsonify({"error": f"Invalid action '{action}'. Allowed: {', '.join(valid_actions)}"}), 400

    clean_ids = [int(sid) for sid in seller_ids if isinstance(sid, (int, str)) and str(sid).isdigit()]
    if len(clean_ids) == 0:
        return jsonify({"error": "No valid seller IDs provided."}), 400

    affected_count = 0

    if action == "approve":
        affected_count = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update(
            {"is_approved": True}, synchronize_session=False
        )
        Product.query.filter(Product.seller_id.in_(clean_ids)).update({"is_active": True}, synchronize_session=False)
        db.session.commit()

    elif action == "reject":
        affected_count = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update(
            {"is_approved": False}, synchronize_session=False
        )
        Product.query.filter(Product.seller_id.in_(clean_ids)).update({"is_active": False}, synchronize_session=False)
        db.session.commit()

    elif action == "verify":
        affected_count = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update(
            {"is_verified": True, "is_approved": True}, synchronize_session=False
        )
        db.session.commit()

    elif action == "unverify":
        affected_count = SellerProfile.query.filter(SellerProfile.id.in_(clean_ids)).update(
            {"is_verified": False}, synchronize_session=False
        )
        db.session.commit()

    logger.info(f"Admin {current_user.email} executed batch {action} on {affected_count} sellers")
    return jsonify({
        "message": f"Successfully executed batch {action} on {affected_count} seller(s).",
        "count": affected_count,
        "action": action
    }), 200


@main_bp.route("/api/admin/users/purge-all", methods=["POST"])
@token_required
def admin_purge_all_users(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403

    data = request.get_json() or {}
    confirmation = str(data.get("confirm", "")).strip()

    if confirmation != "PURGE_ALL_USERS":
        return jsonify({
            "error": "Confirmation phrase 'PURGE_ALL_USERS' is required to execute this irreversible wipe."
        }), 400

    return jsonify({
        "error": "Total platform purge is disabled via HTTP API for safety."
    }), 403


@main_bp.route("/api/admin/announcements", methods=["POST"])
@token_required
def admin_broadcast_announcement(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    data = request.get_json() or {}
    message = data.get("message")
    title = data.get("title", "Platform Official Notice")
    region = (data.get("region") or "All Regions").strip()
    if not message:
        return jsonify({"error": "Announcement message is required."}), 400
    
    # Save persistent Announcement with target region
    new_announcement = Announcement(title=title, message=message, region=region, is_active=True)
    db.session.add(new_announcement)
    db.session.commit()
    target_desc = f"{region} region" if region.lower() not in ["all", "all regions"] else "Nationwide (All Regions)"
    return jsonify({
        "message": f"Broadcast successfully published to ticker for {target_desc}.",
        "announcement_id": new_announcement.id,
        "region": region
    }), 200


@main_bp.route("/api/admin/announcements", methods=["GET"])
@token_required
def admin_get_announcements(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    anns = Announcement.query.order_by(Announcement.id.desc()).all()
    return jsonify([
        {
            "id": a.id,
            "title": a.title,
            "message": a.message,
            "region": getattr(a, 'region', 'All Regions') or 'All Regions',
            "is_active": a.is_active,
            "created_at": a.created_at.strftime("%Y-%m-%d %H:%M") if a.created_at else ""
        }
        for a in anns
    ]), 200


@main_bp.route("/api/admin/announcements/<int:ann_id>", methods=["DELETE"])
@token_required
def admin_delete_announcement(current_user, ann_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    ann = Announcement.query.get_or_404(ann_id)
    db.session.delete(ann)
    db.session.commit()
    return jsonify({"message": "Announcement removed from ticker."}), 200


@main_bp.route("/api/ticker", methods=["GET"])
def get_ticker_feed():
    from datetime import datetime, timezone
    now_utc_naive = datetime.utcnow()
    user_region = request.args.get("region", "").strip()

    # 1. Fetch active Flash Deals
    deal_products = (
        db.session.query(Product, SellerProfile)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .filter(
            Product.is_active == True,
            SellerProfile.is_approved == True,
            Product.discount_price_pesewas.isnot(None),
            Product.discount_expires_at > now_utc_naive
        )
        .order_by(Product.discount_expires_at.asc())
        .limit(10)
        .all()
    )

    # 2. Fetch active Platform Announcements (Filtered by region if specified)
    if user_region and user_region.lower() not in ["all", "all regions"]:
        announcements = (
            Announcement.query.filter(
                Announcement.is_active == True,
                (Announcement.region == "All Regions") | (Announcement.region.ilike(f"%{user_region}%"))
            )
            .order_by(Announcement.id.desc())
            .limit(6)
            .all()
        )
    else:
        announcements = (
            Announcement.query.filter_by(is_active=True)
            .order_by(Announcement.id.desc())
            .limit(6)
            .all()
        )

    feed_items = []

    # Populate active ticker announcements without childish emojis
    for a in announcements:
        ann_region = getattr(a, 'region', 'All Regions') or 'All Regions'
        badge_title = ann_region.upper() if ann_region != 'All Regions' else "ANNOUNCEMENT"
        feed_items.append({
            "type": "announcement",
            "id": a.id,
            "badge": badge_title,
            "title": a.title,
            "region": ann_region,
            "short_text": f"{badge_title}: {a.title} – {a.message}",
            "full_text": a.message,
            "created_at": a.created_at.strftime("%b %d, %Y %H:%M") if a.created_at else "",
            "link": None
        })

    # Add active flash deals
    for p, s in deal_products:
        pct = round((1 - p.discount_price_pesewas / p.price_pesewas) * 100) if p.price_pesewas else 0
        exp = p.discount_expires_at
        if exp:
            if exp.tzinfo is not None:
                diff = exp - datetime.now(timezone.utc)
            else:
                diff = exp - now_utc_naive
            hours_left = max(0, int(diff.total_seconds() // 3600))
            mins_left = max(0, int((diff.total_seconds() % 3600) // 60))
            time_str = f"{hours_left}h {mins_left}m left" if hours_left > 0 else f"{mins_left}m left"
        else:
            time_str = "Limited time"

        feed_items.append({
            "type": "deal",
            "id": p.id,
            "badge": "FLASH DEAL",
            "title": f"{p.name} ({pct}% OFF)",
            "short_text": f"FLASH DEAL: {p.name} at {(p.discount_price_pesewas/100):.2f} GH₵ ({pct}% OFF) • {time_str} • {s.business_name} ({s.region or 'Ghana'})",
            "full_text": f"Special Flash Deal on {p.name}!\n\n• Regular Price: {(p.price_pesewas/100):.2f} GH₵\n• Flash Deal Price: {(p.discount_price_pesewas/100):.2f} GH₵ ({pct}% OFF)\n• Time Remaining: {time_str}\n• Vendor: {s.business_name} ({s.region or 'Ghana'})\n• Details: {p.description or 'Quality produce available for purchase.'}",
            "teaser_text": f"FLASH DEAL: {p.name} ({pct}% OFF) • Member Exclusive • Sign in to claim discount",
            "teaser_full": f"Flash Deal on {p.name} ({pct}% OFF)\n\nThis promotional pricing and supplier contact are reserved for registered KFarmer members.\n\nSign in or register a free account to unlock member discounts, view pickup details, and complete your order before expiry.",
            "pct": pct,
            "product_name": p.name,
            "expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None,
            "product_id": p.id,
            "seller_id": s.id,
            "link": f"/store/{s.id}?highlight={p.id}"
        })

    response = jsonify({
        "items": feed_items,
        "deals": [p.id for p, _ in deal_products],
        "announcements": [a.id for a in announcements]
    })
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response, 200


@main_bp.route("/api/admin/flags/<int:flag_id>/resolve", methods=["POST"])
@token_required
def admin_resolve_flag(current_user, flag_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    flag = ModerationFlag.query.get_or_404(flag_id)
    flag.is_resolved = True
    db.session.commit()
    return jsonify({"message": "Report marked resolved."}), 200

# --- NEW API ROUTES ---
@main_bp.route("/api/inbox", methods=["GET"])
@token_required
def get_inbox(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must be a seller."}), 403
    
    threads = ChatThread.query.filter_by(seller_id=current_user.seller_profile.id).all()
    result = []
    for thread in threads:
        product = Product.query.get(thread.product_id)
        buyer = User.query.get(thread.buyer_id)
        if not product or not buyer:
            continue
        
        latest_message = ChatMessage.query.filter_by(thread_id=thread.id).order_by(ChatMessage.created_at.desc()).first()
        latest_message_text = latest_message.message if latest_message else "Started a negotiation chat."
        
        date_str = thread.updated_at.strftime("%Y-%m-%d") if hasattr(thread, 'updated_at') and thread.updated_at else datetime.utcnow().strftime("%Y-%m-%d")

        result.append({
            "is_product_active": product.is_active,
            "product_id": product.id,
            "product_name": product.name,
            "buyer_id": buyer.id,
            "buyer_email": buyer.email,
            "date": date_str,
            "message": latest_message_text
        })
    return jsonify(result), 200

@main_bp.route("/api/products/<int:product_id>/buyers", methods=["GET"])
@token_required
def get_product_buyers(current_user, product_id):
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can view product buyers."}), 403
    product = Product.query.get_or_404(product_id)
    if int(product.seller_id) != int(current_user.seller_profile.id):
        return jsonify({"error": "Unauthorized"}), 403

    threads = (
        ChatThread.query.filter_by(product_id=product.id)
        .order_by(ChatThread.updated_at.desc(), ChatThread.id.desc())
        .all()
    )
    seen = set()
    ordered = []
    for t in threads:
        if t.buyer_id and int(t.buyer_id) != int(current_user.id) and int(t.buyer_id) not in seen:
            seen.add(int(t.buyer_id))
            ordered.append((int(t.buyer_id), t.id, t.updated_at))

    buyer_ids = [item[0] for item in ordered]
    users_map = {
        u.id: u for u in User.query.filter(User.id.in_(buyer_ids)).all()
    } if buyer_ids else {}

    buyers_out = []
    for uid, tid, upd in ordered:
        u = users_map.get(uid)
        if not u or u.is_deleted:
            continue
        buyers_out.append({
            "user_id": u.id,
            "full_name": u.full_name or u.email,
            "email": u.email,
            "thread_id": tid,
            "last_active": _format_utc_iso(upd),
        })

    return jsonify({
        "product_id": product.id,
        "product_name": product.name,
        "is_active": bool(product.is_active),
        "buyers": buyers_out,
    }), 200


_ORDER_CODE_MOD = 9000000
_ORDER_CODE_MUL = 2654437  # coprime with 9,000,000
_ORDER_CODE_OFF = 1482911
_ORDER_CODE_INV = pow(_ORDER_CODE_MUL, -1, _ORDER_CODE_MOD)


def _format_order_code(order_id):
    """Return a clean 7-digit display code like Order:4137348 mapped deterministically to order.id."""
    if not order_id:
        return "Order:0000000"
    num = 1000000 + ((int(order_id) * _ORDER_CODE_MUL + _ORDER_CODE_OFF) % _ORDER_CODE_MOD)
    return f"Order:{num}"


def _resolve_order_by_ref(raw_ref):
    """Resolve either an Order:XXXXXXX reference or raw integer order_id."""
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
            found = Order.query.get(decoded_id)
            if found:
                return found
    return Order.query.get(val)


@main_bp.route("/api/orders/accept-deal", methods=["POST"])
@token_required
@require_idempotency
def accept_deal(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must be a seller."}), 403

    data = request.get_json() or {}
    product_id = data.get("product_id")
    buyer_id = data.get("buyer_id")
    buyer_email = (data.get("buyer_email") or "").strip().lower()
    complete_now = bool(data.get("complete_now", False))

    if not product_id or (not buyer_id and not buyer_email):
        return jsonify({"error": "product_id and either buyer_id or buyer_email are required"}), 400

    # Invariant 4: Pessimistic Locking to kill inventory race condition
    product = Product.query.filter_by(id=int(product_id)).with_for_update().first()
    if not product or not product.is_active or int(product.seller_id) != int(current_user.seller_profile.id):
        return jsonify({"error": "Product is unavailable, sold, or unauthorized"}), 409

    if buyer_id:
        buyer = User.query.get(int(buyer_id))
    else:
        buyer = User.query.filter(
            db.func.lower(User.email) == buyer_email,
            User.is_deleted == False,
        ).first()

    if not buyer or buyer.is_deleted:
        return jsonify({"error": "Buyer account not found."}), 404
    if int(buyer.id) == int(current_user.id):
        return jsonify({"error": "You cannot mark a product as sold to yourself."}), 400

    # Invariant 1: Zero Client Trust - recompute exact price strictly from database
    now_utc = datetime.now(timezone.utc)
    exp_at = product.discount_expires_at
    if exp_at and exp_at.tzinfo is None:
        exp_at = exp_at.replace(tzinfo=timezone.utc)
    if product.discount_price_pesewas and exp_at and exp_at > now_utc:
        effective_price = product.discount_price_pesewas
    else:
        effective_price = product.price_pesewas

    order_status = OrderStatus.COMPLETED if complete_now else OrderStatus.AGREED
    new_order = Order(
        buyer_id=buyer.id,
        seller_id=current_user.seller_profile.id,
        product_id=product.id,
        status=order_status,
    )
    db.session.add(new_order)
    db.session.flush()

    # Invariant 3: Immutable Double-Entry Ledger Entry
    ledger_lock = FinancialLedgerEntry(
        order_id=new_order.id,
        payer_id=buyer.id,
        payee_id=current_user.id,
        amount_pesewas=effective_price,
        currency=product.currency or "GHS",
        entry_type="ESCROW_LOCK",
        created_at=now_utc,
    )
    db.session.add(ledger_lock)
    if complete_now:
        ledger_settle = FinancialLedgerEntry(
            order_id=new_order.id,
            payer_id=buyer.id,
            payee_id=current_user.id,
            amount_pesewas=effective_price,
            currency=product.currency or "GHS",
            entry_type="SETTLEMENT",
            created_at=now_utc,
        )
        db.session.add(ledger_settle)

    product.is_active = False
    db.session.commit()
    order_code = _format_order_code(new_order.id)
    logger.info(
        f"{order_code} ({order_status.value}): {product.name} "
        f"({effective_price} Pesewas) buyer={buyer.id}"
    )

    if complete_now:
        seller_name = current_user.seller_profile.business_name or "Seller"
        _notify_user_from_admin(
            buyer,
            f"Purchase Completed — Review {seller_name}",
            (
                f"{seller_name} marked '{product.name}' ({order_code}) as sold to you. "
                f"You can now rate and review this seller under More -> Orders & Handshakes."
            ),
            email_subject=f"KFarmer {order_code} Completed — Leave a Review",
        )

    return jsonify({
        "message": "Product marked as sold and tracked to buyer." if complete_now else "Deal accepted.",
        "order_id": new_order.id,
        "order_code": order_code,
        "status": order_status.value,
    }), 200

@main_bp.route("/api/orders", methods=["GET"])
@token_required
def get_orders(current_user):
    last_id = request.args.get("cursor_id")
    limit = request.args.get("limit", 20)

    # Invariant 8: Keyset Pagination on orders
    buyer_query = Order.query.filter_by(buyer_id=current_user.id)
    purchases = paginate_keyset(buyer_query, Order.id, last_id, limit)

    if current_user.seller_profile:
        seller_query = Order.query.filter_by(seller_id=current_user.seller_profile.id)
        sales = paginate_keyset(seller_query, Order.id, last_id, limit)
    else:
        sales = []

    purchase_ids = [o.id for o in purchases]
    reviewed_order_ids = {
        r[0]
        for r in db.session.query(Review.order_id).filter(Review.order_id.in_(purchase_ids)).all()
    } if purchase_ids else set()

    def format_order(order, is_sale):
        product = Product.query.get(order.product_id)
        buyer_email = None
        buyer_name = None
        if is_sale:
            buyer = User.query.get(order.buyer_id)
            buyer_email = buyer.email if buyer else None
            if buyer and buyer.full_name:
                buyer_name = f"{buyer.full_name} ({buyer.email})"
            elif buyer:
                buyer_name = buyer.email
            else:
                buyer_name = "Unknown"
            partner_name = buyer_name
        else:
            seller_prof = SellerProfile.query.get(order.seller_id)
            partner_name = seller_prof.business_name if seller_prof else "Unknown"

        return {
            "product_name": product.name if product else "Unknown",
            "order_id": order.id,
            "order_code": _format_order_code(order.id),
            "seller_id": order.seller_id,
            "seller_name": partner_name,
            "buyer_email": buyer_email,
            "buyer_name": buyer_name,
            "has_reviewed": bool(order.id in reviewed_order_ids) if not is_sale else False,
            "status": order.status.value
        }

    return jsonify({
        "purchases": [format_order(o, False) for o in purchases],
        "sales": [format_order(o, True) for o in sales]
    }), 200

@main_bp.route("/api/orders/<int:order_id>/finalize", methods=["POST"])
@token_required
@require_idempotency
def finalize_order(current_user, order_id):
    if not current_user.seller_profile:
        return jsonify({"error": "Unauthorized"}), 403
        
    order = Order.query.filter_by(id=order_id).with_for_update().first()
    if not order or order.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "Unauthorized or order not found"}), 403
    if order.status == OrderStatus.COMPLETED:
        return jsonify({"message": "Order already finalized."}), 200
        
    order.status = OrderStatus.COMPLETED
    now_utc = datetime.now(timezone.utc)

    # Invariant 1 & 3: Immutable double-entry settlement
    product = Product.query.get(order.product_id)
    settlement_amount = product.price_pesewas if product else 0
    ledger_settle = FinancialLedgerEntry(
        order_id=order.id,
        payer_id=order.buyer_id,
        payee_id=current_user.id,
        amount_pesewas=settlement_amount,
        currency="GHS",
        entry_type="SETTLEMENT",
        created_at=now_utc
    )
    db.session.add(ledger_settle)
    db.session.commit()

    buyer = User.query.get(order.buyer_id)
    seller_name = current_user.seller_profile.business_name or "Seller"
    prod_name = product.name if product else "Produce Order"
    order_code = _format_order_code(order.id)
    if buyer:
        _notify_user_from_admin(
            buyer,
            f"Order Completed — Review {seller_name}",
            (
                f"Your order ({order_code}) for '{prod_name}' with {seller_name} has been finalized. "
                f"You can now leave a verified rating under More -> Orders & Handshakes."
            ),
            email_subject=f"KFarmer {order_code} Finalized — Leave a Review",
        )

    logger.info(f"{order_code} finalized successfully.")
    return jsonify({"message": "Order finalized.", "order_code": order_code}), 200

@main_bp.route("/api/orders/<int:order_id>/cancel", methods=["POST"])
@token_required
@require_idempotency
def cancel_order(current_user, order_id):
    if not current_user.seller_profile:
        return jsonify({"error": "Unauthorized"}), 403
        
    data = request.get_json() or {}
    reason = normalize_unicode(data.get("reason", "Cancelled by seller"))
    
    order = Order.query.filter_by(id=order_id).with_for_update().first()
    if not order or order.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "Unauthorized or order not found"}), 403
    if order.status == OrderStatus.CANCELLED:
        return jsonify({"message": "Order already cancelled."}), 200
        
    order.status = OrderStatus.CANCELLED
    order.cancellation_reason = reason
    
    product = Product.query.get(order.product_id)
    if product:
        product.is_active = True
        
    db.session.commit()
    logger.info(f"Order #{order.id} cancelled. Reason: {reason}")
    return jsonify({"message": "Order cancelled."}), 200


# --- HTML WEB ROUTES ---
@main_bp.route("/")
def home():
    return render_template("index.html")


@main_bp.route("/login")
def login_page():
    return render_template("login.html")


@main_bp.route("/register")
def register_page():
    return render_template("register.html")


@main_bp.route("/terms")
def terms_page():
    return render_template("terms.html")


@main_bp.route("/dashboard")
def dashboard_page():
    categories = Category.query.all()
    return render_template("dashboard.html", categories=categories)


@main_bp.route("/inbox")
def inbox_page():
    return render_template("inbox.html")


@main_bp.route("/upgrade")
def upgrade_page():
    return render_template("upgrade.html")


@main_bp.route("/orders")
def orders_page():
    return render_template("orders.html")


@main_bp.route("/review")
def review_page():
    return render_template("review.html")


@main_bp.route("/api/reviews", methods=["POST"])
@rate_limit(10, 900, "reviews")
@token_required
def create_review(current_user):
    data = request.get_json() or {}
    order_ref_raw = data.get("order_code") or data.get("order_id")
    rating_raw = data.get("rating")
    comment = normalize_unicode(data.get("comment") or "").strip() or None

    try:
        rating = int(rating_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "Valid integer rating (1-5) is required."}), 400

    if rating < 1 or rating > 5:
        return jsonify({"error": "Rating must be between 1 and 5."}), 400

    order = _resolve_order_by_ref(order_ref_raw)
    if not order:
        return jsonify({"error": "Order not found. Check your Order reference code."}), 404
    if order.buyer_id != current_user.id:
        return jsonify({"error": "Only the buyer of this order can leave a review."}), 403
    if order.status != OrderStatus.COMPLETED:
        return jsonify({"error": "You can only review completed orders."}), 400
    if Review.query.filter_by(order_id=order.id).first():
        return jsonify({"error": "A review has already been submitted for this order."}), 409

    seller_prof = SellerProfile.query.get(order.seller_id)
    if not seller_prof:
        return jsonify({"error": "Seller profile not found."}), 404

    review = Review(
        order_id=order.id,
        reviewer_id=current_user.id,
        reviewee_id=seller_prof.user_id,
        rating=rating,
        comment=comment,
    )
    db.session.add(review)
    db.session.commit()
    return jsonify({
        "message": "Review submitted successfully!",
        "review_id": review.id,
        "seller_id": seller_prof.id,
        "order_code": _format_order_code(order.id),
    }), 201


@main_bp.route("/api/reviews/<int:review_id>/reply", methods=["POST"])
@rate_limit(20, 900, "review_reply")
@token_required
def reply_to_review(current_user, review_id):
    review = Review.query.get_or_404(review_id)
    is_seller_owner = int(review.reviewee_id) == int(current_user.id)
    is_verified_buyer = int(review.reviewer_id) == int(current_user.id)
    if not (is_seller_owner or is_verified_buyer):
        return jsonify({"error": "Only the reviewed seller or verified buyer can comment on this review."}), 403

    data = request.get_json() or {}
    reply_text = normalize_unicode(data.get("reply") or data.get("body") or "").strip()
    if not reply_text:
        return jsonify({"error": "Comment text is required."}), 400
    if len(reply_text) > 1500:
        return jsonify({"error": "Comment cannot exceed 1500 characters."}), 400

    now_utc = datetime.now(timezone.utc)
    if is_seller_owner and ReviewComment.query.filter_by(review_id=review.id).count() == 0 and getattr(review, "seller_reply", None):
        db.session.add(
            ReviewComment(
                review_id=review.id,
                author_id=review.reviewee_id,
                body=review.seller_reply,
                created_at=getattr(review, "seller_replied_at", None) or review.created_at or now_utc,
            )
        )

    new_comment = ReviewComment(
        review_id=review.id,
        author_id=current_user.id,
        body=reply_text,
        created_at=now_utc,
    )
    db.session.add(new_comment)
    if is_seller_owner:
        review.seller_reply = reply_text
        review.seller_replied_at = now_utc
    db.session.commit()

    seller_name = (
        current_user.seller_profile.business_name
        if is_seller_owner and current_user.seller_profile and current_user.seller_profile.business_name
        else (current_user.full_name or current_user.email.split("@")[0])
    )
    return jsonify({
        "message": "Public comment posted.",
        "review_id": review.id,
        "seller_reply": review.seller_reply,
        "seller_replied_at": _format_utc_iso(review.seller_replied_at),
        "comment": {
            "id": new_comment.id,
            "author_id": current_user.id,
            "author_name": seller_name,
            "author_role": "Seller" if is_seller_owner else "Verified Buyer",
            "body": new_comment.body,
            "created_at": _format_utc_iso(new_comment.created_at),
        },
    }), 200


@main_bp.route("/settings")
def settings_page():
    return render_template("settings.html")


@main_bp.route("/admin")
def admin_page():
    return render_template("admin.html")


@main_bp.route("/chat")
def chat_page():
    return render_template("chats.html")


@main_bp.route("/store/<int:seller_id>")
def store_page(seller_id):
    return render_template("store.html", seller_id=seller_id)


@main_bp.route("/ad/<int:product_id>")
def ad_detail_page(product_id):
    return render_template("ad.html", product_id=product_id)


@main_bp.route("/product/<int:product_id>")
def product_page(product_id):
    product = Product.query.get_or_404(product_id)
    return redirect(f"/store/{product.seller_id}?highlight={product.id}")

