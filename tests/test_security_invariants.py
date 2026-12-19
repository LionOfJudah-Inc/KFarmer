import ast
import io
import os
import re
import uuid

from PIL import Image
import pytest

from config import load_runtime_config
from crypto import decrypt_text, encrypt_text
from ledger import get_or_create_wallet, record_escrow_hold_from_wallet, record_wallet_topup_confirmed
from models import (
    Category,
    LedgerEntry,
    Order,
    OrderDispute,
    OrderStatus,
    Product,
    UploadedDocument,
    UserRole,
    db,
)
from security import AuthContext, CursorPage, MoneyValue, RateDecision, SanitizedUpload

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _make_png_bytes(color=(34, 139, 34)):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=color).save(buf, format="PNG")
    return buf.getvalue()


def test_fail_closed_production_config():
    with pytest.raises(RuntimeError):
        load_runtime_config({"APP_ENV": "production", "JWT_SECRET_KEY": "short", "PII_MASTER_KEY": "00" * 32})

    with pytest.raises(RuntimeError):
        load_runtime_config({"RENDER": "1", "JWT_SECRET_KEY": "x" * 40, "PII_MASTER_KEY": ""})

    prod_cfg = load_runtime_config({
        "APP_ENV": "production",
        "JWT_SECRET_KEY": "super_secure_production_jwt_secret_key_32bytes_plus",
        "PII_MASTER_KEY": "ab" * 32,
        "ALLOW_SANDBOX_PAYMENTS": "1",
        "OTP_TEST_MODE": "1",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
    })
    assert prod_cfg["ALLOW_SANDBOX_PAYMENTS"] is False
    assert prod_cfg["OTP_TEST_MODE"] is False


def test_aes_gcm_aad_tamper_rejected(app):
    with app.app_context():
        token = encrypt_text("+233244555666", aad="user_phone:alice@kfarmer.test")
        assert token.startswith("enc:v1:")
        assert "+233" not in token
        assert decrypt_text(token, aad="user_phone:alice@kfarmer.test") == "+233244555666"
        with pytest.raises(Exception):
            decrypt_text(token, aad="user_phone:mallory@kfarmer.test")


def test_security_headers_and_csp(client, app, factories):
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert resp.headers.get("X-Trace-Id")
    csp_home = resp.headers.get("Content-Security-Policy", "")
    assert "script-src 'self'" in csp_home
    assert "cdn.tailwindcss.com" not in csp_home

    with app.app_context():
        admin_u = factories["create_user"](email="csp_admin@kfarmer.test", role=UserRole.ADMIN)
    admin_resp = client.get("/admin", headers=factories["bearer_headers"](admin_u, with_idem=False))
    assert admin_resp.status_code == 200
    csp_admin = admin_resp.headers.get("Content-Security-Policy", "")
    assert "https://cdn.tailwindcss.com" in csp_admin


def test_cookie_csrf_and_token_revocation(client, app, factories):
    with app.app_context():
        user = factories["create_user"](email="csrf_user@kfarmer.test")

    login_resp = client.post(
        "/api/login",
        json={"email": "csrf_user@kfarmer.test", "password": "TestPass123!"},
    )
    assert login_resp.status_code == 200

    # Cookie-based write without X-Requested-With must be rejected (CSRF check)
    bad_write = client.put("/api/profile", json={"full_name": "Evil CSRF"})
    assert bad_write.status_code == 403

    # Cookie-based write WITH X-Requested-With succeeds
    good_write = client.put(
        "/api/profile",
        json={"full_name": "Verified Buyer"},
        headers={"X-Requested-With": "fetch"},
    )
    assert good_write.status_code == 200

    # Logout revokes current JWT even if presented via Bearer
    token = login_resp.get_json()["access_token"]
    out_resp = client.post(
        "/api/logout",
        json={},
        headers={"Authorization": f"Bearer {token}", "X-Requested-With": "fetch"},
    )
    assert out_resp.status_code == 200
    me_after = client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me_after.status_code == 401


def test_idempotency_required_and_deduplicated(client, app, factories):
    with app.app_context():
        buyer = factories["create_user"](email="idem_buyer@kfarmer.test")
        hdrs = factories["bearer_headers"](buyer, with_idem=False)

    # Missing Idempotency-Key fails 400
    missing = client.post("/api/wallet/topup", json={"amount_ghs": "25.00", "provider": "mtn_momo"}, headers=hdrs)
    assert missing.status_code == 400

    # Duplicate Idempotency-Key replays cached response cleanly
    idem_key = f"k-{uuid.uuid4().hex}"
    hdrs["Idempotency-Key"] = idem_key
    first = client.post("/api/wallet/topup", json={"amount_ghs": "25.00", "provider": "mtn_momo"}, headers=hdrs)
    second = client.post("/api/wallet/topup", json={"amount_ghs": "25.00", "provider": "mtn_momo"}, headers=hdrs)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.get_json()["reference"] == second.get_json()["reference"]


def test_escrow_dispute_locks_handover_and_admin_resolves_balanced_ledger(client, app, factories):
    with app.app_context():
        buyer = factories["create_user"](email="esc_buyer@kfarmer.test")
        seller_u, seller_p = factories["create_seller"](approved=True)
        admin_u = factories["create_user"](email="esc_admin@kfarmer.test", role=UserRole.ADMIN)
        cat = Category.query.first()
        prod = Product(
            seller_id=seller_p.id,
            category_id=cat.id,
            name="Fresh Yam",
            description="Good yam",
            price_pesewas=10000,
            stock_quantity=10,
            unit_label="bag",
        )
        db.session.add(prod)
        db.session.flush()
        record_wallet_topup_confirmed(buyer.id, 50000, "sandbox", "sandbox", None, "TOP-TEST-1")
        db.session.commit()
        buyer_hdrs = factories["bearer_headers"](buyer)
        seller_hdrs = factories["bearer_headers"](seller_u)
        admin_hdrs = factories["bearer_headers"](admin_u)
        prod_id = prod.id

    # Attempt client price tampering -> server must still charge 2 * 100.00 = 200.00 GHS
    ord_resp = client.post(
        "/api/orders",
        json={
            "product_id": prod_id,
            "quantity": 2,
            "price_ghs": 0.01,
            "total_ghs": 0.01,
            "payment_method": "kfarmer_credit",
        },
        headers=buyer_hdrs,
    )
    assert ord_resp.status_code == 201
    ord_json = ord_resp.get_json()
    assert ord_json["total_ghs"] == 200.0
    order_id = ord_json["order_id"]

    # Seller packs & dispatches
    assert client.post(f"/api/orders/{order_id}/status", json={"status": "packed"}, headers=factories["bearer_headers"](seller_u)).status_code == 200
    assert client.post(f"/api/orders/{order_id}/status", json={"status": "dispatched"}, headers=factories["bearer_headers"](seller_u)).status_code == 200

    # Buyer opens dispute -> blocks handover and finalize
    disp_resp = client.post(
        f"/api/orders/{order_id}/dispute",
        json={"reason": "Weight shortage"},
        headers=factories["bearer_headers"](buyer),
    )
    assert disp_resp.status_code == 201
    dispute_id = disp_resp.get_json()["dispute_id"]

    handover_blocked = client.post(
        f"/api/orders/{order_id}/confirm-handover",
        json={"delivery_code": ord_json["delivery_code"]},
        headers=factories["bearer_headers"](seller_u),
    )
    assert handover_blocked.status_code == 409

    # Admin resolves dispute in buyer's favor -> refund + double entry balanced
    res_resp = client.post(
        f"/api/admin/disputes/{dispute_id}/resolve",
        json={"decision": "refund_buyer"},
        headers=admin_hdrs,
    )
    assert res_resp.status_code == 200
    assert res_resp.get_json()["order_payment_status"] == "refunded"

    with app.app_context():
        w = get_or_create_wallet(buyer.id, lock=False)
        assert int(w.balance_pesewas) == 50000
        assert int(w.escrow_held_pesewas) == 0
        debits = sum(int(e.amount_pesewas) for e in LedgerEntry.query.filter_by(direction="DEBIT").all())
        credits = sum(int(e.amount_pesewas) for e in LedgerEntry.query.filter_by(direction="CREDIT").all())
        assert debits == credits and debits > 0


def test_handover_code_brute_force_lockout(client, app, factories):
    with app.app_context():
        buyer = factories["create_user"](email="lock_buyer@kfarmer.test")
        seller_u, seller_p = factories["create_seller"](approved=True)
        cat = Category.query.first()
        prod = Product(
            seller_id=seller_p.id,
            category_id=cat.id,
            name="Maize Sack",
            description="Dry maize",
            price_pesewas=5000,
            stock_quantity=10,
            unit_label="bag",
        )
        db.session.add(prod)
        db.session.flush()
        record_wallet_topup_confirmed(buyer.id, 10000, "sandbox", "sandbox", None, "TOP-LOCK-1")
        order = Order(
            buyer_id=buyer.id,
            seller_id=seller_p.id,
            product_id=prod.id,
            status=OrderStatus.DISPATCHED,
            quantity=1,
            unit_price_pesewas=5000,
            total_pesewas=5000,
            payment_method="kfarmer_credit",
            payment_status="escrow_held",
            delivery_code="654321",
        )
        db.session.add(order)
        db.session.flush()
        record_escrow_hold_from_wallet(buyer.id, order.id, 5000, "REF-LOCK")
        db.session.commit()
        oid = order.id

    for _ in range(5):
        r = client.post(
            f"/api/orders/{oid}/confirm-handover",
            json={"delivery_code": "000000"},
            headers=factories["bearer_headers"](seller_u),
        )
        assert r.status_code == 400

    locked = client.post(
        f"/api/orders/{oid}/confirm-handover",
        json={"delivery_code": "654321"},
        headers=factories["bearer_headers"](seller_u),
    )
    assert locked.status_code == 429


def test_upload_sanitization_and_private_cert_encryption(client, app, factories):
    with app.app_context():
        seller_u, _ = factories["create_seller"](approved=True)
        other_u = factories["create_user"](email="snooper@kfarmer.test")
        admin_u = factories["create_user"](email="doc_admin@kfarmer.test", role=UserRole.ADMIN)

    # Reject fake executable/HTML masquerading as PNG
    bad_upload = client.post(
        "/api/products/upload-image",
        data={"file": (io.BytesIO(b"<script>alert(1)</script>"), "evil.png")},
        content_type="multipart/form-data",
        headers=factories["bearer_headers"](seller_u),
    )
    assert bad_upload.status_code == 400

    # Accept genuine PNG and re-encode safely
    good_upload = client.post(
        "/api/products/upload-image",
        data={"file": (io.BytesIO(_make_png_bytes()), "yam.png")},
        content_type="multipart/form-data",
        headers=factories["bearer_headers"](seller_u),
    )
    assert good_upload.status_code == 201

    # Private business certificate is encrypted at rest and forbidden to non-admins
    cert_upload = client.post(
        "/api/upload-certificate",
        data={"file": (io.BytesIO(_make_png_bytes()), "cert.png")},
        content_type="multipart/form-data",
        headers=factories["bearer_headers"](seller_u),
    )
    assert cert_upload.status_code in (200, 201)
    cert_name = cert_upload.get_json()["filename"]

    with app.app_context():
        doc = UploadedDocument.query.filter_by(filename=cert_name).first()
        assert doc is not None and doc.is_encrypted is True and doc.scope == "private_cert"

    assert client.get(f"/api/admin/documents/{cert_name}", headers=factories["bearer_headers"](other_u, with_idem=False)).status_code == 403
    assert client.get(f"/api/admin/documents/{cert_name}", headers=factories["bearer_headers"](admin_u, with_idem=False)).status_code == 200


def test_backend_and_frontend_rules_static_compliance(client):
    # 1. Backend rules: zero print(), zero db.Float, zero OFFSET, __slots__ on DTOs
    for root, _, files in os.walk(os.path.join(ROOT_DIR, "backend")):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            path = os.path.join(root, fname)
            with open(path, "r", encoding="utf-8") as fh:
                src = fh.read()
            tree = ast.parse(src, filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                    pytest.fail(f"Forbidden print() call in {path}:{node.lineno}")
            assert ".offset(" not in src.lower(), f"OFFSET pagination forbidden in {path}"
            if fname == "models.py":
                assert "db.Float" not in src and "FLOAT" not in src

    for cls in (AuthContext, MoneyValue, SanitizedUpload, RateDecision, CursorPage):
        assert hasattr(cls, "__slots__")

    # 2. Restored UI assets: modular CSS & JS files present and served cleanly
    for asset_path, mime_sub in (
        ("/static/css/base.css", "text/css"),
        ("/static/css/index.css", "text/css"),
        ("/static/css/login.css", "text/css"),
        ("/static/css/chats.css", "text/css"),
        ("/static/js/chats.js", "javascript"),
        ("/static/js/admin.js", "javascript"),
    ):
        res = client.get(asset_path)
        assert res.status_code == 200, f"Missing asset {asset_path}"
        assert mime_sub in (res.content_type or ""), f"Bad MIME for {asset_path}: {res.content_type}"

    # 3. Tailwind limited exclusively to admin.html; Socket.IO CDN completely removed
    tpl_dir = os.path.join(ROOT_DIR, "templates")
    for fname in os.listdir(tpl_dir):
        if not fname.endswith(".html"):
            continue
        with open(os.path.join(tpl_dir, fname), "r", encoding="utf-8") as fh:
            html = fh.read().lower()
        assert "socket.io" not in html, f"Deprecated socket.io CDN found in {fname}"
        if fname == "admin.html":
            assert "cdn.tailwindcss.com" in html, "admin.html must keep Tailwind CSS"
        else:
            assert "tailwindcss" not in html, f"Tailwind must not appear outside admin.html ({fname})"


def test_payments_and_escrow_disabled_by_default(tmp_path):
    """When ENABLE_PAYMENTS is omitted (default off), wallet/escrow/boost UI & APIs stay disabled and COD works."""
    import uuid
    from werkzeug.security import generate_password_hash
    from app import create_app
    from crypto import blind_index, encrypt_text
    from models import Category, Product, SellerProfile, SellerType, User, UserRole, db
    from security import generate_tokens

    disabled_app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "ENABLE_OUTBOX_WORKER": False,
        "DISABLE_RATE_LIMIT": "1",
        "PRIVATE_UPLOAD_DIR": str(tmp_path / "private_uploads_disabled"),
        "JWT_SECRET_KEY": "pytest_disabled_payments_jwt_secret_key_32bytes",
    })
    assert disabled_app.config["ENABLE_PAYMENTS"] is False
    assert disabled_app.config["ALLOW_SANDBOX_PAYMENTS"] is False

    with disabled_app.app_context():
        cat = Category.query.first()
        seller_u = User(
            full_name="COD Seller",
            email="codseller@kfarmer.test",
            password_hash=generate_password_hash("TestPass123!"),
            dob_enc=encrypt_text("1990-01-01", aad="user_dob:codseller@kfarmer.test"),
            gender="Male",
            region="Ashanti",
            phone_enc=encrypt_text("+233244111222", aad="user_phone:codseller@kfarmer.test"),
            phone_hash=blind_index("+233244111222", purpose="phone"),
            terms_agreed=True,
            role=UserRole.BUYER,
            is_active=True,
            is_deleted=False,
            email_verified=True,
        )
        buyer_u = User(
            full_name="COD Buyer",
            email="codbuyer@kfarmer.test",
            password_hash=generate_password_hash("TestPass123!"),
            dob_enc=encrypt_text("1994-06-15", aad="user_dob:codbuyer@kfarmer.test"),
            gender="Female",
            region="Greater Accra",
            phone_enc=encrypt_text("+233244333444", aad="user_phone:codbuyer@kfarmer.test"),
            phone_hash=blind_index("+233244333444", purpose="phone"),
            terms_agreed=True,
            role=UserRole.BUYER,
            is_active=True,
            is_deleted=False,
            email_verified=True,
        )
        db.session.add_all([seller_u, buyer_u])
        db.session.flush()
        sp = SellerProfile(
            user_id=seller_u.id,
            business_name="COD Farm",
            seller_type=SellerType.FARMER,
            region="Ashanti",
            is_approved=True,
            is_verified=True,
        )
        db.session.add(sp)
        db.session.flush()
        prod = Product(
            seller_id=sp.id,
            category_id=cat.id,
            name="Fresh COD Yam",
            description="Cash on delivery test listing",
            price_pesewas=10000,
            stock_quantity=5,
            unit_label="3-Tuber Bundle",
            commodity="Yam",
            variety="Pona",
            allow_cod=False,
            is_active=True,
        )
        db.session.add(prod)
        db.session.commit()

        buyer_tok, _ = generate_tokens(buyer_u)
        seller_tok, _ = generate_tokens(seller_u)
        prod_id = prod.id

    with disabled_app.test_client() as c:
        b_hdrs = {"Authorization": f"Bearer {buyer_tok}", "Idempotency-Key": f"idem-{uuid.uuid4().hex}"}
        s_hdrs = {"Authorization": f"Bearer {seller_tok}", "Idempotency-Key": f"idem-{uuid.uuid4().hex}"}

        assert c.get("/wallet").status_code == 302
        assert c.get("/api/wallet", headers=b_hdrs).status_code == 503
        assert c.post("/api/wallet/topup", headers=b_hdrs, json={"amount_ghs": 50}).status_code == 503
        assert c.post(f"/api/products/{prod_id}/boost", headers=s_hdrs, json={"tier": "24h"}).status_code == 503

        for bad_pm in ("kfarmer_credit", "mtn_momo", "telecel_cash"):
            r_bad = c.post(
                "/api/orders",
                headers={"Authorization": f"Bearer {buyer_tok}", "Idempotency-Key": f"idem-{uuid.uuid4().hex}"},
                json={"product_id": prod_id, "quantity": 1, "delivery_method": "pickup", "payment_method": bad_pm},
            )
            assert r_bad.status_code == 400

        r_cod = c.post(
            "/api/orders",
            headers={"Authorization": f"Bearer {buyer_tok}", "Idempotency-Key": f"idem-{uuid.uuid4().hex}"},
            json={"product_id": prod_id, "quantity": 1, "delivery_method": "pickup", "payment_method": "cod"},
        )
        assert r_cod.status_code == 201, r_cod.get_json()

        for page in ("/", f"/ad/{prod_id}", "/orders", "/dashboard"):
            html = c.get(page).get_data(as_text=True)
            assert "KFarmer Credit Wallet" not in html, page
            assert "MTN MoMo (Escrow)" not in html, page
            assert "Open Escrow Dispute" not in html, page

    with disabled_app.app_context():
        db.session.remove()
        db.drop_all()


def test_mobile_keyboard_back_guard_included(client, factories):
    js_res = client.get("/static/js/mobile-keyboard.js")
    assert js_res.status_code == 200
    js_text = js_res.get_data(as_text=True)
    assert "__kfKeyboardGuard" in js_text
    assert "popstate" in js_text

    home_html = client.get("/").get_data(as_text=True)
    assert "js/mobile-keyboard.js" in home_html

    admin = factories["create_user"](role=UserRole.ADMIN, full_name="Admin KB")
    admin_res = client.get("/admin", headers=factories["bearer_headers"](admin))
    assert admin_res.status_code == 200
    assert "js/mobile-keyboard.js" in admin_res.get_data(as_text=True)


def test_guest_header_and_stale_token_recovery(client):
    html = client.get("/").get_data(as_text=True)
    assert 'id="kf-unauth-header" class="kf-auth-group"' in html
    assert 'id="kf-unauth-header" class="kf-auth-group" hidden' not in html
    assert 'id="kf-auth-header" class="kf-user-pill" hidden' in html
    assert 'id="kf-drawer-logout-btn" class="kf-drawer-item kf-drawer-logout" hidden' in html
    assert 'id="kf-guest-drawer-section"' in html
    assert 'id="kf-guest-drawer-section" hidden' not in html
    assert 'id="kf-seller-drawer-section" hidden' in html
    assert 'id="kf-upgrade-drawer-section" hidden' in html
    assert "_kfClearLocalAuth" in html
    assert "/api/auth/refresh" in html


def test_admin_notice_unread_badge_clears_after_read(app, client, factories):
    from models import User, db
    from routes.helpers import notify_user_from_admin

    buyer = factories["create_user"](full_name="Notice Buyer")
    with app.app_context():
        u = db.session.get(User, buyer.id)
        notify_user_from_admin(u, "Account Update", "Your listing guidelines have been updated.")

    hdrs = factories["bearer_headers"](buyer)

    me_before = client.get("/api/me", headers=hdrs).get_json()
    assert me_before["unread_admin_notices"] == 1
    assert me_before["unread_chat_count"] >= 1

    notices_before = client.get("/api/my-notices", headers=hdrs).get_json()
    assert len(notices_before) == 1
    assert notices_before[0]["is_read"] is False

    read_res = client.post("/api/my-notices/read", headers=hdrs)
    assert read_res.status_code == 200
    assert read_res.get_json()["updated"] == 1

    notices_after = client.get("/api/my-notices", headers=hdrs).get_json()
    assert notices_after[0]["is_read"] is True

    me_after = client.get("/api/me", headers=hdrs).get_json()
    assert me_after["unread_admin_notices"] == 0
    assert me_after["unread_chat_count"] == 0


def test_web_push_crypto_and_vapid_pipeline(client, factories, monkeypatch):
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from webpush import (
        build_vapid_authorization,
        encrypt_web_push_payload,
        generate_vapid_keys,
        load_vapid_keys,
    )

    pub_b64, priv_b64 = generate_vapid_keys()
    monkeypatch.setenv("VAPID_PUBLIC_KEY", pub_b64)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", priv_b64)
    monkeypatch.setenv("VAPID_SUBJECT", "mailto:supportkfarmer@gmail.com")

    pk_res = client.get("/api/push/public-key")
    assert pk_res.status_code == 200
    pk_data = pk_res.get_json()
    assert pk_data["configured"] is True
    assert pk_data["public_key"] == pub_b64

    # Generate valid subscriber P-256 key + auth secret
    ua_priv = ec.generate_private_key(ec.SECP256R1())
    ua_pub_raw = ua_priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    p256dh = base64.urlsafe_b64encode(ua_pub_raw).rstrip(b"=").decode("ascii")
    auth_b64 = base64.urlsafe_b64encode(b"0123456789abcdef").rstrip(b"=").decode("ascii")

    encrypted = encrypt_web_push_payload(b'{"title":"Hi","body":"Test"}', p256dh, auth_b64)
    assert isinstance(encrypted, bytes)
    assert len(encrypted) > 86  # 16 salt + 4 rs + 1 idlen + 65 pubkey + ciphertext

    priv_obj, loaded_pub, subject = load_vapid_keys()
    auth_hdr = build_vapid_authorization(
        "https://fcm.googleapis.com/fcm/send/example-token", priv_obj, loaded_pub, subject
    )
    assert auth_hdr.startswith("vapid t=")
    assert f", k={pub_b64}" in auth_hdr

    user = factories["create_user"](full_name="Push Tester")
    hdrs = factories["bearer_headers"](user)

    bad_res = client.post(
        "/api/push/subscribe",
        headers=hdrs,
        json={"endpoint": "https://fcm.googleapis.com/fcm/send/missing-keys", "keys": {}},
    )
    assert bad_res.status_code == 400

    ok_res = client.post(
        "/api/push/subscribe",
        headers=hdrs,
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/valid-test-token",
            "keys": {"p256dh": p256dh, "auth": auth_b64},
        },
    )
    assert ok_res.status_code == 201


def test_production_cache_revalidation_and_manifest_launch_handler(client, tmp_path):
    from app import create_app
    from models import db

    prod_app = create_app({
        "TESTING": True,
        "APP_ENV": "production",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "ENABLE_OUTBOX_WORKER": False,
        "DISABLE_RATE_LIMIT": "1",
        "PRIVATE_UPLOAD_DIR": str(tmp_path / "private_uploads_prod"),
        "JWT_SECRET_KEY": "pytest_prod_jwt_secret_key_over_32_bytes_long_1234",
        "PII_MASTER_KEY": "01" * 32,
    })
    with prod_app.test_client() as pc:
        home_res = pc.get("/")
        assert home_res.status_code == 200
        assert "no-cache" in home_res.headers.get("Cache-Control", "")

        js_res = pc.get("/static/js/chats.js")
        assert js_res.status_code == 200
        assert "no-cache" in js_res.headers.get("Cache-Control", "")

        css_res = pc.get("/static/css/base.css")
        assert css_res.status_code == 200
        assert "no-cache" in css_res.headers.get("Cache-Control", "")

    with prod_app.app_context():
        db.session.remove()
        db.drop_all()

    manifest_res = client.get("/static/manifest.json")
    assert manifest_res.status_code == 200
    manifest_data = manifest_res.get_json()
    assert manifest_data["launch_handler"]["client_mode"] == ["navigate-existing", "auto"]
