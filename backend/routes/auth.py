from datetime import datetime, timedelta, timezone
from html import escape as html_escape
import re
import secrets
import uuid

from flask import Blueprint, current_app, g, jsonify, make_response, request
import jwt
from werkzeug.security import check_password_hash, generate_password_hash

from crypto import blind_index, decrypt_text, encrypt_text
from mailer import deliver_outbox_message, enqueue_email, has_email_provider
from models import (
    ChatMessage,
    ChatThread,
    EmailVerificationOTP,
    Order,
    PasswordResetOTP,
    Product,
    SavedItem,
    SupportTicket,
    TokenBlocklist,
    User,
    UserBlock,
    UserRole,
    WalletAccount,
    db,
)
from observability import logger
from presence import record_site_activity
from routes.helpers import resolve_user_avatar
from security import (
    clear_auth_cookies,
    decode_active_user,
    format_utc_iso,
    generate_tokens,
    normalize_phone_e164,
    normalize_unicode,
    rate_limit,
    require_idempotency,
    revoke_jti,
    set_auth_cookies,
    token_required,
)
from storage import resolve_media_url

auth_bp = Blueprint("auth", __name__)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_dob_min_age(dob_raw, min_age=16, max_age=110):
    """Validate YYYY-MM-DD birth date and enforce minimum age."""
    dob_str = normalize_unicode(dob_raw)
    if not dob_str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dob_str):
        raise ValueError("Please enter a complete Date of Birth (YYYY-MM-DD).")
    try:
        dob_date = datetime.strptime(dob_str, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("Please enter a valid calendar Date of Birth.")
    today = datetime.now(timezone.utc).date()
    if dob_date >= today:
        raise ValueError(f"You must be at least {min_age} years old to register on KFarmer.")
    age = today.year - dob_date.year - ((today.month, today.day) < (dob_date.month, dob_date.day))
    if age < min_age:
        raise ValueError(f"You must be at least {min_age} years old to register on KFarmer.")
    if age > max_age:
        raise ValueError("Please enter a valid Date of Birth.")
    return dob_date.isoformat()


def _issue_user_otp(otp_model, user, subject, heading, body_intro, expiry_minutes=15):
    """Invalidate prior unused OTPs, store hashed 6-digit OTP, and send via Outbox."""
    otp_model.query.filter_by(user_id=user.id, is_used=False).update({"is_used": True})
    otp_code = f"{secrets.randbelow(900000) + 100000}"
    otp_row = otp_model(
        user_id=user.id,
        otp_hash=generate_password_hash(otp_code, method="pbkdf2:sha256", salt_length=16),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=expiry_minutes),
    )
    db.session.add(otp_row)

    outbox_id = None
    if user.email and has_email_provider():
        safe_name = html_escape(user.full_name or "KFarmer Member")
        safe_heading = html_escape(heading)
        text_body = (
            f"Hello {user.full_name or 'KFarmer Member'},\n\n"
            f"{body_intro}: {otp_code}\n\n"
            f"This code expires in {expiry_minutes} minutes.\n\nKFarmer Support"
        )
        html_body = (
            f"<p>Hello {safe_name},</p>"
            f"<p>{safe_heading}</p>"
            f"<h2>{otp_code}</h2>"
            f"<p>This code expires in <strong>{expiry_minutes} minutes</strong>.</p>"
        )
        outbox = enqueue_email(user.email, subject, text_body, html_body=html_body)
        db.session.flush()
        outbox_id = outbox.id

    db.session.commit()
    if outbox_id:
        delivered = deliver_outbox_message(outbox_id)
        return {"delivered": bool(delivered), "otp_code": otp_code}

    return {"delivered": False, "otp_code": otp_code}


def _verify_user_otp(otp_model, user_id, otp):
    """Verify active 6-digit OTP under row lock with max 5 attempts."""
    otp_row = (
        otp_model.query.filter_by(user_id=user_id, is_used=False)
        .with_for_update()
        .order_by(otp_model.id.desc())
        .first()
    )
    if not otp_row:
        return "Invalid or expired verification code."
    now_utc = datetime.now(timezone.utc)
    expires_utc = otp_row.expires_at
    if expires_utc.tzinfo is None:
        expires_utc = expires_utc.replace(tzinfo=timezone.utc)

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


@auth_bp.route("/api/register", methods=["POST"])
@rate_limit(10, 900, "register")
@require_idempotency
def register():
    data = request.get_json(silent=True) or {}
    email_raw = normalize_unicode(data.get("email"))
    password = data.get("password") or ""
    if not email_raw or not _EMAIL_RE.fullmatch(email_raw) or len(password) < 8:
        return jsonify({"error": "Valid email and 8+ character password are required."}), 400
    email = email_raw.lower()
    if not data.get("terms_agreed"):
        return jsonify({"error": "You must agree to the Terms and Conditions before signing up."}), 400
    try:
        dob_norm = _validate_dob_min_age(data.get("dob"))
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    if User.query.filter(db.func.lower(User.email) == email).first():
        return jsonify({"error": "Email already registered"}), 409

    phone_norm = None
    if data.get("phone"):
        try:
            phone_norm = normalize_phone_e164(data["phone"])
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    require_verify = has_email_provider() or bool(current_app.config.get("IS_PRODUCTION"))
    new_user = User(
        email=email,
        full_name=normalize_unicode(data.get("full_name"))[:120] if data.get("full_name") else None,
        dob_enc=encrypt_text(dob_norm, aad=f"user_dob:{email}"),
        gender=normalize_unicode(data.get("gender"))[:50] if data.get("gender") else None,
        region=normalize_unicode(data.get("region"))[:100] if data.get("region") else None,
        phone_enc=encrypt_text(phone_norm, aad=f"user_phone:{email}") if phone_norm else None,
        phone_hash=blind_index(phone_norm, purpose="phone") if phone_norm else None,
        terms_agreed=True,
        terms_agreed_at=datetime.now(timezone.utc),
        email_verified=not require_verify,
        password_hash=generate_password_hash(password, method="pbkdf2:sha256", salt_length=16),
        role=UserRole.BUYER,
        token_version=1,
    )
    db.session.add(new_user)
    db.session.commit()
    logger.info(f"User created id={new_user.id}")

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
                jsonify({
                    "message": "Account created! Enter the 6-digit verification code sent to your email.",
                    "requires_verification": True,
                    "email": new_user.email,
                }),
                201,
            )
        if not current_app.config.get("IS_PRODUCTION") and current_app.config.get("OTP_TEST_MODE"):
            return (
                jsonify({
                    "message": f"Test Mode: Enter verification code {otp_res['otp_code']} to verify your account.",
                    "requires_verification": True,
                    "email": new_user.email,
                    "dev_otp": otp_res["otp_code"],
                }),
                201,
            )
        return (
            jsonify({
                "message": "Account created, but verification email could not be delivered right now. Please resend verification code.",
                "requires_verification": True,
                "email": new_user.email,
            }),
            201,
        )

    access_token, refresh_token = generate_tokens(new_user)
    resp = make_response(
        jsonify({
            "message": "Registered successfully",
            "requires_verification": False,
            "access_token": access_token,
            "refresh_token": refresh_token,
        }),
        201,
    )
    set_auth_cookies(resp, access_token, refresh_token)
    return resp


@auth_bp.route("/api/auth/verify-email", methods=["POST"])
@rate_limit(10, 900, "verify_email")
@require_idempotency
def verify_email():
    data = request.get_json(silent=True) or {}
    email_raw = normalize_unicode(data.get("email"))
    otp_raw = normalize_unicode(data.get("otp"))
    if not email_raw or not otp_raw:
        return jsonify({"error": "Email and 6-digit code are required."}), 400
    email = email_raw.lower()
    user = User.query.filter(
        db.func.lower(User.email) == email, User.is_active == True, User.is_deleted == False
    ).first()
    if not user:
        return jsonify({"error": "Invalid or expired verification code."}), 400
    if user.email_verified:
        return jsonify({"message": "Email already verified. You can sign in."}), 200
    err = _verify_user_otp(EmailVerificationOTP, user.id, otp_raw)
    if err:
        return jsonify({"error": err}), 400
    user.email_verified = True
    db.session.commit()
    return jsonify({"message": "Email verified successfully! You can now sign in."}), 200


@auth_bp.route("/api/auth/resend-verification", methods=["POST"])
@rate_limit(5, 900, "resend_verify")
@require_idempotency
def resend_verification():
    data = request.get_json(silent=True) or {}
    email_raw = normalize_unicode(data.get("email"))
    if not email_raw:
        return jsonify({"error": "Email address is required."}), 400
    email = email_raw.lower()
    user = User.query.filter(
        db.func.lower(User.email) == email, User.is_active == True, User.is_deleted == False
    ).first()
    if user and not user.email_verified:
        otp_res = _issue_user_otp(
            EmailVerificationOTP,
            user,
            subject="Verify Your KFarmer Account (OTP)",
            heading="Your KFarmer email verification code (OTP) is:",
            body_intro="Your KFarmer email verification code (OTP) is",
            expiry_minutes=15,
        )
        if not otp_res["delivered"]:
            if not current_app.config.get("IS_PRODUCTION") and current_app.config.get("OTP_TEST_MODE"):
                return jsonify({
                    "message": f"Test Mode: Your verification code is {otp_res['otp_code']}",
                    "dev_otp": otp_res["otp_code"],
                }), 200
            return jsonify({"error": "Verification email could not be delivered right now."}), 503
        return jsonify({"message": "A fresh 6-digit verification code has been sent to your email."}), 200
    return jsonify({"message": "If your account needs verification, a fresh 6-digit code has been sent."}), 200


@auth_bp.route("/api/login", methods=["POST"])
@rate_limit(15, 300, "login")
def login():
    data = request.get_json(silent=True) or {}
    email_in = normalize_unicode(data.get("email"))
    pw_in = data.get("password") or ""
    if not email_in or not pw_in:
        return jsonify({"error": "Email and password required"}), 400
    user = User.query.filter(db.func.lower(User.email) == email_in.lower()).first()
    if not user or not check_password_hash(user.password_hash, pw_in):
        return jsonify({"error": "Invalid credentials"}), 401
    if user.is_deleted:
        return jsonify({"error": "This account has been deleted. Please contact support."}), 403
    if not user.is_active:
        return jsonify({"error": "This account has been deactivated or suspended."}), 403
    if not user.email_verified:
        return (
            jsonify({
                "error": "Please verify your email address with the 6-digit code before logging in.",
                "requires_verification": True,
                "email": user.email,
            }),
            403,
        )

    access_token, refresh_token = generate_tokens(user)
    resp = make_response(
        jsonify({
            "message": "Login successful",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "role": user.role.value,
        }),
        200,
    )
    set_auth_cookies(resp, access_token, refresh_token)
    return resp


@auth_bp.route("/api/auth/refresh", methods=["POST"])
@rate_limit(20, 300, "refresh")
def refresh_auth_tokens():
    data = request.get_json(silent=True) or {}
    ref_tok = (data.get("refresh_token") or request.cookies.get("kf_refresh") or "").strip()
    user, ctx = decode_active_user(ref_tok, expected_type="refresh")
    if not user or not ctx:
        return jsonify({"error": "Invalid or expired refresh token."}), 401
    revoke_jti(ctx.token_jti)
    access_token, new_refresh = generate_tokens(user)
    db.session.commit()
    resp = make_response(
        jsonify({
            "access_token": access_token,
            "refresh_token": new_refresh,
            "role": user.role.value,
        }),
        200,
    )
    set_auth_cookies(resp, access_token, new_refresh)
    return resp


@auth_bp.route("/api/logout", methods=["POST"])
@token_required
def logout(current_user):
    auth_ctx = getattr(g, "auth_ctx", None)
    if auth_ctx:
        revoke_jti(auth_ctx.token_jti)
    data = request.get_json(silent=True) or {}
    ref_tok = (data.get("refresh_token") or request.cookies.get("kf_refresh") or "").strip()
    if ref_tok:
        _, ref_ctx = decode_active_user(ref_tok, expected_type="refresh")
        if ref_ctx:
            revoke_jti(ref_ctx.token_jti)
    db.session.commit()
    resp = make_response(jsonify({"message": "Logged out."}), 200)
    clear_auth_cookies(resp)
    return resp


@auth_bp.route("/api/auth/forgot-password", methods=["POST"])
@rate_limit(5, 900, "forgot_password")
@require_idempotency
def forgot_password():
    data = request.get_json(silent=True) or {}
    email_raw = normalize_unicode(data.get("email"))
    if not email_raw:
        return jsonify({"error": "Email address is required."}), 400
    email = email_raw.lower()
    user = User.query.filter(
        db.func.lower(User.email) == email, User.is_active == True, User.is_deleted == False
    ).first()
    if not user:
        return jsonify({"message": "If an account with that email exists, a 6-digit reset code has been sent."}), 200

    res = _issue_user_otp(
        PasswordResetOTP,
        user,
        subject="KFarmer Password Reset Code (OTP)",
        heading="Your KFarmer password reset code (OTP) is:",
        body_intro="Your KFarmer password reset code (OTP) is",
        expiry_minutes=10,
    )
    if not res["delivered"]:
        if not current_app.config.get("IS_PRODUCTION") and current_app.config.get("OTP_TEST_MODE"):
            return jsonify({
                "message": f"Test Mode: Your 6-digit OTP is {res['otp_code']}",
                "dev_otp": res["otp_code"],
                "channel": "test",
            }), 200
        return jsonify({"error": "OTP email could not be delivered right now."}), 503
    return jsonify({"message": "A 6-digit reset code has been sent to your email address.", "channel": "email"}), 200


@auth_bp.route("/api/auth/verify-reset-otp", methods=["POST"])
@rate_limit(10, 900, "verify_reset_otp")
@require_idempotency
def verify_reset_otp():
    data = request.get_json(silent=True) or {}
    email_raw = normalize_unicode(data.get("email"))
    otp_raw = normalize_unicode(data.get("otp"))
    if not email_raw or not otp_raw:
        return jsonify({"error": "Email and 6-digit OTP are required."}), 400

    user = User.query.filter(
        db.func.lower(User.email) == email_raw.lower(), User.is_active == True, User.is_deleted == False
    ).first()
    if not user:
        return jsonify({"error": "Invalid or expired OTP code."}), 400
    err = _verify_user_otp(PasswordResetOTP, user.id, otp_raw)
    if err:
        return jsonify({"error": err}), 400
    db.session.commit()

    reset_jti = f"rst_{uuid.uuid4().hex}"
    reset_token = jwt.encode(
        {
            "sub": str(user.id),
            "purpose": "password_reset",
            "jti": reset_jti,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
        },
        current_app.config["JWT_SECRET_KEY"],
        algorithm="HS256",
    )
    return jsonify({"message": "OTP verified! You can now set your new password.", "reset_token": reset_token}), 200


@auth_bp.route("/api/auth/reset-password", methods=["POST"])
@rate_limit(10, 900, "reset_password")
@require_idempotency
def reset_password():
    data = request.get_json(silent=True) or {}
    reset_token = (data.get("reset_token") or "").strip()
    new_password = data.get("new_password") or ""
    if len(new_password) < 8:
        return jsonify({"error": "New password must be at least 8 characters."}), 400

    user = None
    if reset_token:
        try:
            payload = jwt.decode(
                reset_token, current_app.config["JWT_SECRET_KEY"], algorithms=["HS256"]
            )
            jti = payload.get("jti")
            if payload.get("purpose") != "password_reset" or not jti:
                return jsonify({"error": "Invalid reset authorization token."}), 400
            if TokenBlocklist.query.filter_by(jti=jti).first():
                return jsonify({"error": "Reset token has already been used."}), 400
            user = User.query.filter_by(id=int(payload["sub"]), is_active=True, is_deleted=False).first()
            if not user:
                return jsonify({"error": "Account unavailable or inactive."}), 400
            revoke_jti(jti)
        except Exception:
            return jsonify({"error": "Reset session expired or invalid."}), 400
    else:
        email_raw = normalize_unicode(data.get("email"))
        otp_raw = normalize_unicode(data.get("otp"))
        if not email_raw or not otp_raw:
            return jsonify({"error": "Verify your 6-digit OTP before resetting your password."}), 400
        user = User.query.filter(
            db.func.lower(User.email) == email_raw.lower(),
            User.is_active == True,
            User.is_deleted == False,
        ).first()
        if not user:
            return jsonify({"error": "Invalid or expired reset code."}), 400
        err = _verify_user_otp(PasswordResetOTP, user.id, otp_raw)
        if err:
            return jsonify({"error": err}), 400

    user.password_hash = generate_password_hash(new_password, method="pbkdf2:sha256", salt_length=16)
    user.token_version = int(getattr(user, "token_version", 1) or 1) + 1
    db.session.commit()
    logger.info(f"Password reset completed for user_id={user.id}")
    return jsonify({"message": "Password reset successfully! You can now sign in."}), 200


@auth_bp.route("/api/me", methods=["GET"])
@token_required
def get_me(current_user):
    record_site_activity(f"user:{current_user.id}", user_id=current_user.id, path="/api/me")
    sp = current_user.seller_profile
    saved_count = SavedItem.query.filter_by(user_id=current_user.id).count()
    seller_prof_id = sp.id if sp else -1
    user_thread_ids = [
        row[0]
        for row in db.session.query(ChatThread.id)
        .filter((ChatThread.buyer_id == current_user.id) | (ChatThread.seller_id == seller_prof_id))
        .all()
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
    unread_admin_notices = SupportTicket.query.filter(
        SupportTicket.user_id == current_user.id,
        SupportTicket.message.startswith("[ADMIN MESSAGE]:"),
        ~SupportTicket.subject.startswith("[ANNOUNCEMENT:"),
        ~SupportTicket.subject.endswith("Responded to Your Review"),
        SupportTicket.is_read_by_user == False,
    ).count()
    pic = resolve_user_avatar(current_user, sp)
    wallet_row = WalletAccount.query.filter_by(user_id=current_user.id).first()
    wallet_bal_ghs = round(int(wallet_row.balance_pesewas or 0) / 100.0, 2) if wallet_row else 0.0
    phone_plain = decrypt_text(current_user.phone_enc, aad=f"user_phone:{current_user.email}") if current_user.phone_enc else None
    dob_plain = decrypt_text(current_user.dob_enc, aad=f"user_dob:{current_user.email}") if current_user.dob_enc else None

    return jsonify({
        "id": current_user.id,
        "email": current_user.email,
        "phone": phone_plain,
        "role": current_user.role.value,
        "full_name": current_user.full_name,
        "dob": dob_plain,
        "gender": current_user.gender,
        "region": (sp.region if sp and sp.region else current_user.region) or "Ghana",
        "is_active": current_user.is_active,
        "is_seller": sp is not None,
        "seller_id": sp.id if sp else None,
        "seller_type": sp.seller_type.value if sp else None,
        "business_name": sp.business_name if sp else None,
        "is_approved": sp.is_approved if sp else False,
        "is_verified": sp.is_verified if sp else False,
        "profile_picture": pic,
        "profile_picture_url": resolve_media_url(pic),
        "business_certificate": sp.business_certificate if sp else None,
        "saved_count": saved_count,
        "unread_admin_notices": unread_admin_notices,
        "unread_chat_count": unread_chat_count + unread_admin_notices,
        "wallet_balance_ghs": wallet_bal_ghs,
    }), 200


@auth_bp.route("/api/profile", methods=["PUT"])
@token_required
def update_profile(current_user):
    data = request.get_json(silent=True) or {}
    if "full_name" in data:
        cleaned = normalize_unicode(data.get("full_name"))
        if not cleaned:
            return jsonify({"error": "Full name cannot be empty."}), 400
        current_user.full_name = cleaned[:120]
    if "region" in data:
        current_user.region = normalize_unicode(data.get("region"))[:100] or None
    if "phone" in data:
        raw_p = data.get("phone")
        if raw_p:
            try:
                norm_p = normalize_phone_e164(raw_p)
            except ValueError as ve:
                return jsonify({"error": str(ve)}), 400
            current_user.phone_enc = encrypt_text(norm_p, aad=f"user_phone:{current_user.email}")
            current_user.phone_hash = blind_index(norm_p, purpose="phone")
        else:
            current_user.phone_enc = None
            current_user.phone_hash = None
    db.session.commit()
    return jsonify({"message": "Profile updated successfully."}), 200


@auth_bp.route("/api/profile/change-password", methods=["POST"])
@rate_limit(10, 900, "change_pw")
@token_required
@require_idempotency
def change_password(current_user):
    data = request.get_json(silent=True) or {}
    current_pw = data.get("current_password") or ""
    new_pw = data.get("new_password") or ""
    if not current_pw or not new_pw:
        return jsonify({"error": "Current password and new password are required."}), 400
    if len(new_pw) < 8:
        return jsonify({"error": "New password must be at least 8 characters."}), 400
    if not check_password_hash(current_user.password_hash, current_pw):
        return jsonify({"error": "Current password is incorrect."}), 401

    auth_ctx = getattr(g, "auth_ctx", None)
    if auth_ctx:
        revoke_jti(auth_ctx.token_jti)
    current_user.password_hash = generate_password_hash(new_pw, method="pbkdf2:sha256", salt_length=16)
    current_user.token_version = int(getattr(current_user, "token_version", 1) or 1) + 1
    db.session.commit()

    access_token, refresh_token = generate_tokens(current_user)
    resp = make_response(
        jsonify({
            "message": "Password changed successfully!",
            "access_token": access_token,
            "refresh_token": refresh_token,
        }),
        200,
    )
    set_auth_cookies(resp, access_token, refresh_token)
    return resp


@auth_bp.route("/api/account/deactivate", methods=["POST"])
@token_required
def deactivate_account(current_user):
    current_user.is_active = False
    current_user.token_version = int(getattr(current_user, "token_version", 1) or 1) + 1
    if current_user.seller_profile:
        Product.query.filter_by(seller_id=current_user.seller_profile.id).update(
            {"is_active": False}, synchronize_session=False
        )
    auth_ctx = getattr(g, "auth_ctx", None)
    if auth_ctx:
        revoke_jti(auth_ctx.token_jti)
    db.session.commit()
    resp = make_response(
        jsonify({"message": "Account successfully deactivated. All product listings have been hidden."}),
        200,
    )
    clear_auth_cookies(resp)
    return resp


@auth_bp.route("/api/account", methods=["DELETE"])
@token_required
def delete_account(current_user):
    wallet = WalletAccount.query.filter_by(user_id=current_user.id).first()
    if wallet and (int(wallet.escrow_held_pesewas or 0) > 0 or int(wallet.balance_pesewas or 0) > 0):
        return jsonify({"error": "Withdraw remaining wallet funds and resolve active escrow orders before deleting account."}), 409

    active_escrow = Order.query.filter(
        (Order.buyer_id == current_user.id) | (Order.seller_id == (current_user.seller_profile.id if current_user.seller_profile else -1)),
        Order.payment_status == "escrow_held",
    ).first()
    if active_escrow:
        return jsonify({"error": "Cannot delete account while escrow orders are active."}), 409

    auth_ctx = getattr(g, "auth_ctx", None)
    if auth_ctx:
        revoke_jti(auth_ctx.token_jti)

    # Preserve immutable ledger/order integrity via PII anonymization & soft-delete
    current_user.is_deleted = True
    current_user.is_active = False
    current_user.token_version = int(getattr(current_user, "token_version", 1) or 1) + 1
    current_user.email = f"deleted_{current_user.id}_{uuid.uuid4().hex[:8]}@deleted.kfarmer.local"
    current_user.full_name = "Deleted Account"
    current_user.dob_enc = None
    current_user.phone_enc = None
    current_user.phone_hash = None
    current_user.profile_picture = None
    if current_user.seller_profile:
        current_user.seller_profile.is_approved = False
        current_user.seller_profile.is_verified = False
        Product.query.filter_by(seller_id=current_user.seller_profile.id).update(
            {"is_active": False}, synchronize_session=False
        )
    SavedItem.query.filter_by(user_id=current_user.id).delete()
    db.session.commit()

    resp = make_response(jsonify({"message": "Account permanently closed and personal data erased."}), 200)
    clear_auth_cookies(resp)
    return resp


@auth_bp.route("/api/blocked-users", methods=["GET"])
@token_required
def list_blocked_users(current_user):
    blocks = UserBlock.query.filter_by(blocker_id=current_user.id).order_by(UserBlock.id.desc()).all()
    results = []
    for b in blocks:
        u = db.session.get(User, b.blocked_id)
        if not u or u.is_deleted:
            continue
        results.append({
            "user_id": u.id,
            "full_name": u.full_name or "KFarmer Member",
            "seller_name": u.seller_profile.business_name if u.seller_profile else None,
            "blocked_at": format_utc_iso(b.created_at),
        })
    return jsonify(results), 200


@auth_bp.route("/api/block", methods=["POST"])
@token_required
def block_user(current_user):
    data = request.get_json(silent=True) or {}
    try:
        target_uid = int(data.get("user_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid integer user_id required."}), 400
    if int(current_user.id) == target_uid:
        return jsonify({"error": "You cannot block yourself."}), 400
    target = db.session.get(User, target_uid)
    if not target or target.is_deleted:
        return jsonify({"error": "User not found."}), 404
    if not UserBlock.query.filter_by(blocker_id=current_user.id, blocked_id=target_uid).first():
        db.session.add(UserBlock(blocker_id=current_user.id, blocked_id=target_uid))
        db.session.commit()
    return jsonify({"message": "User blocked."}), 200


@auth_bp.route("/api/unblock", methods=["POST"])
@token_required
def unblock_user(current_user):
    data = request.get_json(silent=True) or {}
    try:
        target_uid = int(data.get("user_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid integer user_id required."}), 400
    block = UserBlock.query.filter_by(blocker_id=current_user.id, blocked_id=target_uid).first()
    if block:
        db.session.delete(block)
        db.session.commit()
    return jsonify({"message": "User unblocked."}), 200
