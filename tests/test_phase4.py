import os
import urllib.request
import urllib.error
import json
import time

BASE_URL = os.environ.get("TEST_BASE_URL", "http://127.0.0.1:5000")

def request(method, path, data=None, headers=None, follow_redirects=True):
    url = f"{BASE_URL}{path}"
    req_headers = headers.copy() if headers else {}
    req_data = None
    if data is not None:
        req_data = json.dumps(data).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    if not follow_redirects:
        opener = urllib.request.build_opener(NoRedirect)
    else:
        opener = urllib.request.build_opener()

    req = urllib.request.Request(url, data=req_data, headers=req_headers, method=method)
    try:
        with opener.open(req) as resp:
            body = resp.read().decode("utf-8")
            status = resp.status
            resp_headers = dict(resp.headers)
            try:
                parsed_json = json.loads(body)
            except:
                parsed_json = None
            return status, parsed_json, body, resp_headers
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8")
        try:
            parsed_json = json.loads(err_body)
        except:
            parsed_json = None
        return e.code, parsed_json, err_body, dict(e.headers)

def run_tests():
    print("=== STARTING PHASE 4 INTEGRATION TESTS ===")
    
    # 1. Test template rendering
    pages = ["/", "/login", "/register", "/terms", "/settings", "/shop-settings", "/saved", "/dashboard", "/chat", "/orders", "/inbox", "/upgrade"]
    for p in pages:
        status, _, _, _ = request("GET", p)
        assert status == 200, f"Page {p} returned {status}"
        print(f"[PASS] Page {p} rendered 200 OK")

    # 1b. Test Registration requires Terms and Conditions agreement
    ts_pre = int(time.time())
    fail_email = f"terms_fail_{ts_pre}@example.com"
    status, fail_res, fail_body, _ = request("POST", "/api/register", {
        "email": fail_email,
        "password": "password123",
        "full_name": "Terms Tester",
        "dob": "1998-01-01",
        "gender": "Male",
        "region": "Greater Accra"
        # terms_agreed omitted
    })
    assert status == 400, f"Expected 400 when terms_agreed omitted, got {status}: {fail_body}"
    assert "terms" in (fail_res.get("error") or "").lower(), f"Expected terms error message, got: {fail_body}"
    print("[PASS] Registration without Terms & Conditions agreement correctly rejected with HTTP 400")

    # Also test terms_agreed explicitly False
    status, fail_res, fail_body, _ = request("POST", "/api/register", {
        "email": fail_email,
        "password": "password123",
        "full_name": "Terms Tester",
        "dob": "1998-01-01",
        "gender": "Male",
        "region": "Greater Accra",
        "terms_agreed": False
    })
    assert status == 400, f"Expected 400 when terms_agreed is False, got {status}: {fail_body}"
    print("[PASS] Registration with terms_agreed: False correctly rejected with HTTP 400")

    # 2. Register/login a test seller with terms_agreed: True
    ts = int(time.time())
    email = f"seller_test_{ts}@example.com"
    pwd = "password123"
    
    status, tokens, body, _ = request("POST", "/api/register", {
        "email": email,
        "password": pwd,
        "full_name": f"Tester {ts}",
        "dob": "1995-05-20",
        "gender": "Female",
        "region": "Ashanti",
        "terms_agreed": True
    })
    assert status == 201, f"Register failed: {body}"
    token = tokens["access_token"]
    auth_headers = {"Authorization": f"Bearer {token}"}
    print("[PASS] User registered successfully with FullName, DOB, Gender, Region, and Terms Agreement")

    # 3. Upgrade to seller
    status, upg_res, body, _ = request("POST", "/api/upgrade-seller", {
        "business_name": f"Warehouse Alpha {ts}",
        "seller_type": "warehouse",
        "region": "Ashanti",
        "town": "Kumasi"
    }, headers=auth_headers)
    assert status in [200, 201], f"Upgrade failed: {body}"
    print("[PASS] User upgraded to Warehouse Seller (Starts as Unapproved)")

    # 4. Check /api/me has seller & personal fields, and is_approved == False
    status, me, _, _ = request("GET", "/api/me", headers=auth_headers)
    assert status == 200
    assert me["is_seller"] == True
    assert me["seller_type"] == "warehouse"
    assert me["dob"] == "1995-05-20"
    assert me["gender"] == "Female"
    assert me["business_name"] == f"Warehouse Alpha {ts}"
    assert me["is_approved"] == False, "New seller should start as unapproved!"
    seller_id = me["seller_id"]
    print(f"[PASS] /api/me verified: {me['business_name']} (is_approved: {me['is_approved']})")

    # 5. Check /api/shop-settings
    status, shop_data, _, _ = request("GET", "/api/shop-settings", headers=auth_headers)
    assert status == 200
    assert shop_data["business_name"] == f"Warehouse Alpha {ts}"
    assert shop_data["is_approved"] == False
    print("[PASS] GET /api/shop-settings verified (is_approved: False)")

    # 5b. Verify listing product BEFORE admin approval returns HTTP 403 Forbidden
    status, fail_prod, fail_body, _ = request("POST", "/api/products", {
        "name": f"Unauthorized Maize {ts}",
        "category_id": 2,
        "price_ghs": 100.00,
        "description": "Should be blocked"
    }, headers=auth_headers)
    assert status == 403, f"Expected 403 before admin approval, got {status}: {fail_body}"
    assert "pending admin approval" in (fail_prod.get("error") or "").lower()
    print("[PASS] Listing produce before Admin approval correctly rejected with HTTP 403")

    # 5c. Admin logs in and approves the seller
    status, adm_toks, _, _ = request("POST", "/api/login", {"email": "admin@kfarmer.com", "password": "admin123"})
    assert status == 200, "Admin login failed"
    adm_headers = {"Authorization": f"Bearer {adm_toks['access_token']}"}

    status, app_res, app_body, _ = request("POST", f"/api/admin/sellers/{seller_id}/approve", headers=adm_headers)
    assert status == 200, f"Admin approve seller failed: {app_body}"
    print(f"[PASS] Admin approved seller #{seller_id} successfully")

    # Verify seller is now approved in /api/me
    status, me_after_app, _, _ = request("GET", "/api/me", headers=auth_headers)
    assert status == 200
    assert me_after_app["is_approved"] == True, "Seller should now be approved!"
    print("[PASS] Verified seller is now approved (is_approved: True)")

    # Update shop settings
    status, upd_shop, _, _ = request("PUT", "/api/shop-settings", {
        "business_name": f"Mega Warehouse {ts}",
        "seller_type": "warehouse",
        "region": "Greater Accra - Tema"
    }, headers=auth_headers)
    assert status == 200
    assert upd_shop["business_name"] == f"Mega Warehouse {ts}"
    print("[PASS] PUT /api/shop-settings verified")

    # 6. Create product with flash deal (now that seller is approved, succeeds with 201)
    status, prod_data, body, _ = request("POST", "/api/products", {
        "name": f"Premium Maize {ts}",
        "category_id": 2,
        "price_ghs": 100.00,
        "weight_kg": 50.0,
        "description": "Top quality harvest wholesale bag",
        "discount_price_ghs": 75.00,
        "discount_duration": "24h"
    }, headers=auth_headers)
    assert status == 201, f"Product create failed: {body}"
    prod_id = prod_data["product_id"]
    print(f"[PASS] Product #{prod_id} created with 24h flash deal discount")

    # 7. Check GET /api/products returns product with discount and UTC expiry
    status, prods_res, _, _ = request("GET", "/api/products")
    assert status == 200
    all_prods = prods_res.get("products", []) if isinstance(prods_res, dict) else prods_res
    created_prod = next((p for p in all_prods if p["id"] == prod_id), None)
    assert created_prod is not None, "Created product not found in /api/products"
    assert created_prod["discount_price_pesewas"] == 7500
    assert created_prod["price_pesewas"] == 10000
    assert created_prod["discount_expires_at"] is not None
    print(f"[PASS] /api/products returned flash deal with discount_expires_at = {created_prod['discount_expires_at']}")

    # 8. Test update product flash deal duration
    status, _, body, _ = request("PUT", f"/api/products/{prod_id}", {
        "name": f"Premium Maize {ts}",
        "category_id": 2,
        "price_ghs": 100.00,
        "weight_kg": 50.0,
        "description": "Updated wholesale bag",
        "discount_price_ghs": 65.00,
        "discount_duration": "48h"
    }, headers=auth_headers)
    assert status == 200, f"Update product failed: {body}"
    print("[PASS] Product updated with 48h flash deal preset")

    # 9. Test toggle saved items & immediate count
    status, save_data, body, _ = request("POST", "/api/saved_items", {"product_id": prod_id}, headers=auth_headers)
    assert status == 201, f"Save item failed: {body}"
    assert save_data["is_saved"] == True
    assert "count" in save_data and save_data["count"] >= 1
    print(f"[PASS] Save item toggle returned count = {save_data['count']}")

    # Test count endpoint
    status, count_data, _, _ = request("GET", "/api/saved_items/count", headers=auth_headers)
    assert status == 200
    assert count_data["count"] == save_data["count"]
    print("[PASS] /api/saved_items/count verified")

    # Test GET /api/saved_items
    status, saved_items, _, _ = request("GET", "/api/saved_items", headers=auth_headers)
    assert status == 200
    assert any(item["id"] == prod_id for item in saved_items)
    print("[PASS] GET /api/saved_items returned saved produce")

    # Unsave item
    status, unsave_data, _, _ = request("POST", "/api/saved_items", {"product_id": prod_id}, headers=auth_headers)
    assert status == 200
    assert unsave_data["is_saved"] == False
    assert unsave_data["count"] == save_data["count"] - 1
    print(f"[PASS] Unsave item toggle returned decremented count = {unsave_data['count']}")

    # 10. Test /product/<id> redirect to store with highlight
    status, _, _, resp_h = request("GET", f"/product/{prod_id}", follow_redirects=False)
    assert status in [301, 302]
    loc = resp_h.get("Location") or resp_h.get("location")
    assert f"/store/{seller_id}?highlight={prod_id}" in loc
    print(f"[PASS] /product/{prod_id} successfully redirects to {loc}")

    # 11. Test account deactivation
    deact_email = f"deact_{ts}@example.com"
    status, d_tok, _, _ = request("POST", "/api/register", {"email": deact_email, "password": pwd, "full_name": "Deact User", "terms_agreed": True})
    assert status == 201
    deact_headers = {"Authorization": f"Bearer {d_tok['access_token']}"}

    status, deact_res, _, _ = request("POST", "/api/account/deactivate", headers=deact_headers)
    assert status == 200
    print("[PASS] POST /api/account/deactivate succeeded")

    # Attempt login with deactivated account -> should return 403
    status, err_login, _, _ = request("POST", "/api/login", {"email": deact_email, "password": pwd})
    assert status == 403, f"Expected 403 for deactivated account, got {status}"
    print("[PASS] Login for deactivated account rejected with 403")

    # 12. Test account permanent deletion
    del_email = f"del_{ts}@example.com"
    status, del_tok, _, _ = request("POST", "/api/register", {"email": del_email, "password": pwd, "full_name": "Delete User", "terms_agreed": True})
    assert status == 201
    del_headers = {"Authorization": f"Bearer {del_tok['access_token']}"}

    status, del_res, _, _ = request("DELETE", "/api/account", headers=del_headers)
    assert status == 200
    print("[PASS] DELETE /api/account succeeded")

    # Verify user cannot log in
    status, _, _, _ = request("POST", "/api/login", {"email": del_email, "password": pwd})
    assert status == 401
    print("[PASS] Deleted user is completely wiped and cannot log in")

    # 13. Test Self-Blocking Prevention
    status, me_data, _, _ = request("GET", "/api/me", headers=auth_headers)
    my_id = me_data["id"]
    status, block_res, _, _ = request("POST", "/api/block", {"user_id": my_id}, headers=auth_headers)
    assert status == 400, f"Expected 400 for self-blocking, got {status}"
    assert "cannot block yourself" in (block_res.get("error") or "").lower()
    print("[PASS] Self-block correctly rejected with HTTP 400")

    # 14. Test Admin Directory & Controls (if admin exists)
    # Check /admin page renders
    status, _, _, _ = request("GET", "/admin")
    assert status == 200
    print("[PASS] Page /admin rendered 200 OK")

    # 15. Test Running Marquee Ticker Feed
    status, ticker_data, body, _ = request("GET", "/api/ticker")
    assert status == 200, f"Ticker endpoint failed: {body}"
    assert "deals" in ticker_data, "Deals missing from ticker response"
    assert "announcements" in ticker_data, "Announcements missing from ticker response"
    print(f"[PASS] GET /api/ticker verified (Found {len(ticker_data['deals'])} flash deals, {len(ticker_data['announcements'])} announcements)")

    # 16. Test Product Deletion by Seller
    # Verify owner can delete product
    status, del_prod_res, body, _ = request("DELETE", f"/api/products/{prod_id}", headers=auth_headers)
    assert status == 200, f"Delete product failed: {body}"
    print(f"[PASS] DELETE /api/products/{prod_id} succeeded")

    # Verify product is removed from marketplace
    status, prods_after, _, _ = request("GET", "/api/products")
    after_list = prods_after.get("products", []) if isinstance(prods_after, dict) else prods_after
    assert not any(p["id"] == prod_id for p in after_list), "Deleted product still in /api/products!"
    print(f"[PASS] Verified product #{prod_id} successfully removed from live marketplace")

    # 17. Verify deleting non-existent product returns 404
    status, _, _, _ = request("DELETE", f"/api/products/{prod_id}", headers=auth_headers)
    assert status == 404
    print("[PASS] Deleting deleted product correctly returns 404")

    # 18. Test Admin Login and User Segmentation (Active, Suspended, Deleted)
    status, adm_tokens, body, _ = request("POST", "/api/login", {"email": "admin@kfarmer.com", "password": "admin123"})
    if status == 200:
        adm_headers = {"Authorization": f"Bearer {adm_tokens['access_token']}"}
        status, users_dir, _, _ = request("GET", "/api/admin/users", headers=adm_headers)
        assert status == 200
        assert isinstance(users_dir, list)
        assert all("status" in u and "is_deleted" in u for u in users_dir)
        print(f"[PASS] GET /api/admin/users returned {len(users_dir)} users with segmented statuses")

        # Create a user specifically to test soft-delete, restore, and permanent wipe
        test_u_email = f"archive_test_{ts}@example.com"
        status, u_toks, _, _ = request("POST", "/api/register", {
            "email": test_u_email,
            "password": pwd,
            "full_name": "Archive Test",
            "region": "Eastern",
            "terms_agreed": True
        })
        assert status == 201
        u_id = next(u["id"] for u in (request("GET", "/api/admin/users", headers=adm_headers)[1]) if u["email"] == test_u_email)

        # Test Soft Delete (Move to Deleted Archive)
        status, soft_del_res, _, _ = request("DELETE", f"/api/admin/users/{u_id}", headers=adm_headers)
        assert status == 200
        assert soft_del_res.get("is_deleted") == True
        print("[PASS] Admin soft-delete moved user to Deleted archive")

        # Soft-deleted user cannot log in
        status, _, _, _ = request("POST", "/api/login", {"email": test_u_email, "password": pwd})
        assert status == 403
        print("[PASS] Soft-deleted user correctly blocked from login with 403")

        # Test Restore Account
        status, rest_res, _, _ = request("POST", f"/api/admin/users/{u_id}/restore", headers=adm_headers)
        assert status == 200
        print("[PASS] Admin restored user back to Active status")

        # Restored user CAN log in
        status, _, _, _ = request("POST", "/api/login", {"email": test_u_email, "password": pwd})
        assert status == 200
        print("[PASS] Restored user can now log in successfully")

        # Test Permanent Wipe
        status, wipe_res, _, _ = request("DELETE", f"/api/admin/users/{u_id}?permanent=true", headers=adm_headers)
        assert status == 200
        print("[PASS] Admin permanent wipe successfully purged user from database")

        # 19. Test Regional Announcement Targeting
        status, ann_res, body, _ = request("POST", "/api/admin/announcements", {
            "title": f"Kumasi Seed Program {ts}",
            "message": "Special seed distribution for Ashanti farmers only.",
            "region": "Ashanti"
        }, headers=adm_headers)
        assert status == 200, f"Post announcement failed: {body}"
        ann_id = ann_res["announcement_id"]
        print("[PASS] Admin published regional announcement targeted to Ashanti")

        # Verify ticker with region=Ashanti returns the announcement
        status, ash_ticker, _, _ = request("GET", "/api/ticker?region=Ashanti")
        assert status == 200
        ash_items = ash_ticker.get("items", [])
        assert any(it.get("id") == ann_id for it in ash_items), "Ashanti announcement not in Ashanti ticker feed!"
        print("[PASS] GET /api/ticker?region=Ashanti successfully included regional announcement")

        # Verify ticker with region=Volta does NOT return the Ashanti announcement
        status, volta_ticker, _, _ = request("GET", "/api/ticker?region=Volta")
        assert status == 200
        volta_items = volta_ticker.get("items", [])
        assert not any(it.get("id") == ann_id for it in volta_items), "Ashanti announcement leaked into Volta ticker feed!"
        print("[PASS] GET /api/ticker?region=Volta correctly excluded Ashanti-specific announcement")

        # Clean up test announcement
        request("DELETE", f"/api/admin/announcements/{ann_id}", headers=adm_headers)
        print("[PASS] Cleaned up test announcement")

    print("\n==========================================")
    print("SUCCESS: ALL PHASE 4 & 5 INTEGRATION TESTS PASSED 100%!")
    print("==========================================")

if __name__ == "__main__":
    run_tests()
