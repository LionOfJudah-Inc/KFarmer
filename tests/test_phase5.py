import os
import sys
import re
import glob
import json
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'backend')))

BASE_URL = os.environ.get("TEST_BASE_URL", "http://127.0.0.1:5050")

def http_request(method, path, data=None, headers=None, is_form=False):
    url = f"{BASE_URL}{path}"
    req_headers = headers.copy() if headers else {}
    req_data = None

    if data is not None:
        if is_form:
            req_data = data
        else:
            req_data = json.dumps(data).encode("utf-8")
            req_headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=req_data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            status = resp.status
            try:
                parsed_json = json.loads(body)
            except:
                parsed_json = None
            return status, parsed_json, body
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        try:
            parsed_json = json.loads(err_body)
        except:
            parsed_json = None
        return e.code, parsed_json, err_body

def run_tests():
    print("=== STARTING PHASE 5 VERIFICATION TESTS ===")

    # -------------------------------------------------------------
    # 1. Zero CSS Verification across ALL template files
    # -------------------------------------------------------------
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    templates_dir = os.path.join(base_dir, "templates")
    html_files = glob.glob(os.path.join(templates_dir, "*.html"))
    assert len(html_files) > 0, "No template files found to check!"

    for fpath in html_files:
        fname = os.path.basename(fpath)
        with open(fpath, "r", encoding="utf-8") as f:
            content = f.read()

        # Check for <style> tags
        has_style_tag = bool(re.search(r"<\s*style\b", content, re.IGNORECASE))
        assert not has_style_tag, f"Found <style> tag in {fname}!"

        # Check for inline style="..." attributes
        has_inline_style = bool(re.search(r'\bstyle\s*=\s*["\']', content, re.IGNORECASE))
        assert not has_inline_style, f"Found inline style attribute in {fname}!"

        print(f"[PASS] {fname}: 0 <style> tags and 0 inline style attributes.")

    # -------------------------------------------------------------
    # 2. Register Test User & Admin Authentication
    # -------------------------------------------------------------
    ts = int(time.time())
    user_email = f"buyer_test_{ts}@example.com"
    pwd = "Password123!"

    status, tokens, body = http_request("POST", "/api/register", {
        "email": user_email,
        "password": pwd,
        "full_name": f"Tester {ts}",
        "dob": "1997-03-15",
        "gender": "Female",
        "region": "Ashanti",
        "phone": "+233241234567",
        "terms_agreed": True
    })
    assert status == 201, f"Failed to register user: {body}"
    user_token = tokens["access_token"]
    user_headers = {"Authorization": f"Bearer {user_token}"}
    print("[PASS] Test buyer registered with full E.164 phone & Terms agreement.")

    from models import db, User, UserRole, Product, SellerProfile, SavedItem, LogisticsType
    from app import app
    with app.app_context():
        admin_user = User.query.filter_by(role=UserRole.ADMIN).first()
        if not admin_user:
            from werkzeug.security import generate_password_hash
            admin_user = User(
                email=f"admin_{ts}@kfarmer.com",
                password_hash=generate_password_hash("AdminPass123!"),
                role=UserRole.ADMIN,
                full_name="God-Mode Admin",
                terms_agreed=True,
                terms_agreed_at=datetime.now(timezone.utc)
            )
            db.session.add(admin_user)
            db.session.commit()
        admin_email = admin_user.email

    from utils import generate_tokens
    with app.app_context():
        admin_user = User.query.filter_by(role=UserRole.ADMIN).first()
        admin_token, _ = generate_tokens(admin_user.id, admin_user.role)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    print("[PASS] Admin authentication ready.")

    # -------------------------------------------------------------
    # 3. Structured Reporting Feature Tests
    # -------------------------------------------------------------
    with app.app_context():
        prod = Product.query.filter_by(is_active=True).first()
        if not prod:
            # Seed a product if none exists
            seller_u = User.query.filter_by(email=user_email).first()
            sp = SellerProfile.query.filter_by(user_id=seller_u.id).first()
            if not sp:
                sp = SellerProfile(
                    user_id=seller_u.id,
                    business_name="Test Farm",
                    seller_type="farmer",
                    region="Ashanti",
                    is_approved=True,
                    is_verified=True
                )
                db.session.add(sp)
                db.session.flush()
            prod = Product(
                seller_id=sp.id,
                category_id=1,
                name=f"Report Test Produce {ts}",
                description="Test produce description",
                price_pesewas=4500,
                logistics_type=LogisticsType.PICKUP,
                is_active=True
            )
            db.session.add(prod)
            db.session.commit()
        prod_id = prod.id
        prod_name = prod.name

    # 3a. Report fails when category is missing
    status, res, body = http_request("POST", "/api/report", {
        "type": "product",
        "target_id": prod_id,
        "reason": "This produce was spoiled upon arrival."
    }, headers=user_headers)
    assert status == 400, f"Expected 400 when category omitted, got {status}: {body}"
    print("[PASS] Report without category correctly rejected with HTTP 400.")

    # 3b. Report fails when category is invalid
    status, res, body = http_request("POST", "/api/report", {
        "type": "product",
        "target_id": prod_id,
        "category": "not_a_real_category",
        "reason": "Something wrong"
    }, headers=user_headers)
    assert status == 400, f"Expected 400 for invalid category, got {status}: {body}"
    print("[PASS] Report with invalid category correctly rejected with HTTP 400.")

    # 3c. Report fails when details/reason is empty
    status, res, body = http_request("POST", "/api/report", {
        "type": "product",
        "target_id": prod_id,
        "category": "fake_produce",
        "reason": "   "
    }, headers=user_headers)
    assert status == 400, f"Expected 400 when reason is empty, got {status}: {body}"
    print("[PASS] Report with empty details correctly rejected with HTTP 400.")

    # 3d. Successful JSON report with valid category and details
    status, res, body = http_request("POST", "/api/report", {
        "type": "product",
        "target_id": prod_id,
        "category": "scam_fraud",
        "reason": "Seller demanded off-platform Western Union payment before harvest delivery."
    }, headers=user_headers)
    assert status == 201, f"Expected 201 on valid report, got {status}: {body}"
    flag_id = res.get("flag_id")
    print(f"[PASS] Structured report submitted successfully with flag_id={flag_id}.")

    # 3e. Multipart report with pictorial evidence file upload
    boundary = f"----WebKitFormBoundary{int(time.time())}"
    form_parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\nproduct\r\n'.encode("utf-8"),
        f'--{boundary}\r\nContent-Disposition: form-data; name="target_id"\r\n\r\n{prod_id}\r\n'.encode("utf-8"),
        f'--{boundary}\r\nContent-Disposition: form-data; name="category"\r\n\r\nspoiled_delivery\r\n'.encode("utf-8"),
        f'--{boundary}\r\nContent-Disposition: form-data; name="reason"\r\n\r\nInspection showed 40% rot inside cassava bags.\r\n'.encode("utf-8"),
        f'--{boundary}\r\nContent-Disposition: form-data; name="evidence"; filename="evidence_photo.jpg"\r\nContent-Type: image/jpeg\r\n\r\n[FAKE_JPEG_IMAGE_BYTES]\r\n'.encode("utf-8"),
        f'--{boundary}--\r\n'.encode("utf-8"),
    ]
    multipart_data = b"".join(form_parts)
    multipart_headers = {
        "Authorization": f"Bearer {user_token}",
        "Content-Type": f"multipart/form-data; boundary={boundary}"
    }
    status, res_multi, body_multi = http_request("POST", "/api/report", data=multipart_data, headers=multipart_headers, is_form=True)
    assert status == 201, f"Expected 201 on multipart report, got {status}: {body_multi}"
    multi_flag_id = res_multi.get("flag_id")
    print(f"[PASS] Multipart report with evidence upload created successfully (flag_id={multi_flag_id}).")

    # 3f. Verify flags in /api/admin/flags
    status, flags, body = http_request("GET", "/api/admin/flags", headers=admin_headers)
    assert status == 200, f"Failed to get admin flags: {body}"
    reported_flag = next((f for f in flags if f["id"] == multi_flag_id), None)
    assert reported_flag is not None, f"Flag {multi_flag_id} not found in admin list"
    assert reported_flag["category"] == "spoiled_delivery", f"Expected spoiled_delivery, got {reported_flag['category']}"
    assert reported_flag["evidence_file"] is not None and "evidence_photo.jpg" in reported_flag["evidence_file"]
    print("[PASS] Admin flags endpoint returns structured category and evidence file path.")

    # -------------------------------------------------------------
    # 4. Flash Deal Expiry on Saved Items Tests
    # -------------------------------------------------------------
    now_utc = datetime.now(timezone.utc)
    with app.app_context():
        seller = SellerProfile.query.filter_by(is_approved=True).first()
        category = prod.category_id

        active_prod = Product(
            seller_id=seller.id,
            category_id=category,
            name=f"Active Deal Harvest {ts}",
            description="Fresh produce with active discount",
            price_pesewas=5000,
            discount_price_pesewas=3500,
            discount_expires_at=now_utc + timedelta(hours=2),
            logistics_type=prod.logistics_type,
            is_active=True
        )
        db.session.add(active_prod)

        expired_prod = Product(
            seller_id=seller.id,
            category_id=category,
            name=f"Expired Deal Yams {ts}",
            description="Organic yams whose flash deal has ended",
            price_pesewas=8000,
            discount_price_pesewas=5500,
            discount_expires_at=now_utc - timedelta(minutes=15),
            logistics_type=prod.logistics_type,
            is_active=True
        )
        db.session.add(expired_prod)
        db.session.commit()
        active_prod_id = active_prod.id
        expired_prod_id = expired_prod.id

    status, res, _ = http_request("POST", "/api/saved_items", {"product_id": active_prod_id}, headers=user_headers)
    assert status == 201, f"Failed to save active deal: {res}"
    status, res, _ = http_request("POST", "/api/saved_items", {"product_id": expired_prod_id}, headers=user_headers)
    assert status == 201, f"Failed to save expired deal: {res}"
    print("[PASS] Both active deal and expired deal products saved to user's bookmarks.")

    status, saved_items, body = http_request("GET", "/api/saved_items", headers=user_headers)
    assert status == 200, f"Failed to fetch saved items: {body}"

    item_active = next((it for it in saved_items if it["id"] == active_prod_id), None)
    assert item_active is not None, "Active deal item not found in saved items."
    assert item_active["deal_expired"] is False, "Active deal should NOT be marked expired."
    assert item_active["price_pesewas"] == 5000
    assert item_active["discount_price_pesewas"] == 3500
    assert item_active["discount_price_ghs"] == 35.0
    print("[PASS] Active deal item retains discount pricing (GH₵ 35.00).")

    item_expired = next((it for it in saved_items if it["id"] == expired_prod_id), None)
    assert item_expired is not None, "Expired deal item not found in saved items."
    assert item_expired["deal_expired"] is True, "Expired deal item MUST be marked deal_expired=True!"
    assert item_expired["original_price_pesewas"] == 8000, "original_price_pesewas must match standard price!"
    assert item_expired["original_price_ghs"] == 80.0, "original_price_ghs must be 80.00!"
    assert item_expired["discount_price_pesewas"] is None, "Active discount must be None when expired!"
    assert item_expired["discount_price_ghs"] is None, "Active discount GHS must be None when expired!"
    print("[PASS] Expired deal item correctly flagged deal_expired=True and reverted to standard price of GH₵ 80.00.")

    # -------------------------------------------------------------
    # 5. Admin Batch Actions & Purge Tests
    # -------------------------------------------------------------
    # 5a. Register 2 separate users to test batch user operations
    b_u1_email = f"batch_u1_{ts}@kfarmer.com"
    b_u2_email = f"batch_u2_{ts}@kfarmer.com"

    status, _, _ = http_request("POST", "/api/register", {
        "email": b_u1_email, "password": pwd, "full_name": f"Batch User 1 {ts}",
        "dob": "1995-01-01", "gender": "Male", "region": "Ashanti", "phone": "+233241111111", "terms_agreed": True
    })
    assert status == 201
    status, _, _ = http_request("POST", "/api/register", {
        "email": b_u2_email, "password": pwd, "full_name": f"Batch User 2 {ts}",
        "dob": "1996-02-02", "gender": "Female", "region": "Greater Accra", "phone": "+233242222222", "terms_agreed": True
    })
    assert status == 201

    with app.app_context():
        u1 = User.query.filter_by(email=b_u1_email).first()
        u2 = User.query.filter_by(email=b_u2_email).first()
        target_uids = [u1.id, u2.id]

    # Batch Suspend
    status, res, body = http_request("POST", "/api/admin/users/batch", {
        "user_ids": target_uids,
        "action": "suspend"
    }, headers=admin_headers)
    assert status == 200, f"Batch suspend failed: {body}"
    with app.app_context():
        for uid in target_uids:
            usr = db.session.get(User, uid)
            assert usr.is_active is False, f"User {uid} should be suspended (is_active=False)"
    print("[PASS] Batch suspend users verified.")

    # Batch Activate
    status, res, body = http_request("POST", "/api/admin/users/batch", {
        "user_ids": target_uids,
        "action": "activate"
    }, headers=admin_headers)
    assert status == 200, f"Batch activate failed: {body}"
    with app.app_context():
        for uid in target_uids:
            usr = db.session.get(User, uid)
            assert usr.is_active is True, f"User {uid} should be active (is_active=True)"
    print("[PASS] Batch activate users verified.")

    # Batch Delete (soft delete)
    status, res, body = http_request("POST", "/api/admin/users/batch", {
        "user_ids": [target_uids[0]],
        "action": "delete"
    }, headers=admin_headers)
    assert status == 200, f"Batch delete failed: {body}"
    with app.app_context():
        usr = db.session.get(User, target_uids[0])
        assert usr.is_deleted is True, f"User {target_uids[0]} should be soft-deleted"
    print("[PASS] Batch soft delete user verified.")

    # Batch Purge (permanent delete with cascade)
    status, res, body = http_request("POST", "/api/admin/users/batch", {
        "user_ids": [target_uids[0]],
        "action": "purge"
    }, headers=admin_headers)
    assert status == 200, f"Batch purge failed: {body}"
    with app.app_context():
        usr = db.session.get(User, target_uids[0])
        assert usr is None, f"User {target_uids[0]} should be permanently purged"
    print("[PASS] Batch purge user permanently verified.")

    # 5b. Batch Seller Actions
    with app.app_context():
        # Setup seller profile for u2
        sp2 = SellerProfile(
            user_id=target_uids[1],
            business_name=f"Batch Farms {ts}",
            seller_type="farmer",
            region="Ashanti",
            is_approved=False,
            is_verified=False
        )
        db.session.add(sp2)
        db.session.commit()
        seller_id_2 = sp2.id

    # Batch Approve
    status, res, body = http_request("POST", "/api/admin/sellers/batch", {
        "seller_ids": [seller_id_2],
        "action": "approve"
    }, headers=admin_headers)
    assert status == 200, f"Batch seller approve failed: {body}"
    with app.app_context():
        sp = db.session.get(SellerProfile, seller_id_2)
        assert sp.is_approved is True
    print("[PASS] Batch seller approval verified.")

    # Batch Verify
    status, res, body = http_request("POST", "/api/admin/sellers/batch", {
        "seller_ids": [seller_id_2],
        "action": "verify"
    }, headers=admin_headers)
    assert status == 200, f"Batch seller verify failed: {body}"
    with app.app_context():
        sp = db.session.get(SellerProfile, seller_id_2)
        assert sp.is_verified is True
    print("[PASS] Batch seller verification badge grant verified.")

    # Batch Unverify
    status, res, body = http_request("POST", "/api/admin/sellers/batch", {
        "seller_ids": [seller_id_2],
        "action": "unverify"
    }, headers=admin_headers)
    assert status == 200, f"Batch seller unverify failed: {body}"
    with app.app_context():
        sp = db.session.get(SellerProfile, seller_id_2)
        assert sp.is_verified is False
    print("[PASS] Batch seller unverify verified.")

    # Batch Reject
    status, res, body = http_request("POST", "/api/admin/sellers/batch", {
        "seller_ids": [seller_id_2],
        "action": "reject"
    }, headers=admin_headers)
    assert status == 200, f"Batch seller reject failed: {body}"
    with app.app_context():
        sp = db.session.get(SellerProfile, seller_id_2)
        assert sp.is_approved is False
    print("[PASS] Batch seller rejection verified.")

    # 5c. Purge All Users endpoint confirmation validation
    status, res, body = http_request("POST", "/api/admin/users/purge-all", {
        "confirm": "WRONG_PHRASE"
    }, headers=admin_headers)
    assert status == 400, f"Expected 400 without PURGE_ALL_USERS confirmation, got {status}: {body}"
    print("[PASS] Purge all users requires exact PURGE_ALL_USERS confirmation phrase.")

    print("\n=== ALL PHASE 5 TESTS PASSED SUCCESSFULLY! (100% INVARIANTS SATISFIED) ===")

if __name__ == "__main__":
    run_tests()
