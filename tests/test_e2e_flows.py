import os

import pytest

from models import UserRole, db


def test_full_e2e_marketplace_lifecycle(client, app, factories):
    with app.app_context():
        buyer = factories["create_user"](email="e2e_buyer@kfarmer.test")
        seller_u = factories["create_user"](email="e2e_seller@kfarmer.test")
        admin_u = factories["create_user"](email="e2e_admin@kfarmer.test", role=UserRole.ADMIN)

    # 1. Seller upgrades storefront and Admin approves + verifies
    upg = client.post(
        "/api/upgrade-seller",
        json={"business_name": "Ejura Yam Co-op", "seller_type": "farmer", "region": "Ashanti", "town": "Ejura"},
        headers=factories["bearer_headers"](seller_u),
    )
    assert upg.status_code == 201

    sellers_list = client.get("/api/admin/sellers", headers=factories["bearer_headers"](admin_u, with_idem=False)).get_json()
    sid = sellers_list[0]["id"]
    assert client.post(f"/api/admin/sellers/{sid}/approve", json={}, headers=factories["bearer_headers"](admin_u)).status_code == 200
    assert client.post(f"/api/admin/verify/{sid}", json={}, headers=factories["bearer_headers"](admin_u)).status_code == 200

    # 2. Seller creates produce listing + searches catalog
    prod_resp = client.post(
        "/api/products",
        json={
            "name": "Pona White Yam Bundle",
            "category_id": 1,
            "commodity": "Yam",
            "variety": "Pona",
            "price_ghs": "120.00",
            "stock_quantity": 20,
            "unit_label": "3-Tuber Bundle",
            "weight_kg": 40,
            "description": "Fresh Ejura harvest ready for delivery.",
        },
        headers=factories["bearer_headers"](seller_u),
    )
    assert prod_resp.status_code == 201
    prod_id = prod_resp.get_json()["product_id"]

    catalog = client.get("/api/products?q=Pona").get_json()
    assert len(catalog) == 1 and catalog[0]["id"] == prod_id

    # 3. Buyer tops up wallet in sandbox -> approves -> places escrow order
    top_resp = client.post(
        "/api/wallet/topup",
        json={"amount_ghs": "300.00", "provider": "mtn_momo", "phone": "0244112233"},
        headers=factories["bearer_headers"](buyer),
    )
    assert top_resp.status_code == 201
    top_ref = top_resp.get_json()["reference"]

    app_resp = client.post(
        "/api/payments/sandbox/approve",
        json={"reference": top_ref},
        headers=factories["bearer_headers"](buyer),
    )
    assert app_resp.status_code == 200
    assert app_resp.get_json()["balance_ghs"] == 300.0

    ord_resp = client.post(
        "/api/orders",
        json={"product_id": prod_id, "quantity": 1, "payment_method": "kfarmer_credit"},
        headers=factories["bearer_headers"](buyer),
    )
    assert ord_resp.status_code == 201
    order_id = ord_resp.get_json()["order_id"]
    delivery_code = ord_resp.get_json()["delivery_code"]

    # 4. Seller packs, dispatches, verifies 6-digit buyer handover code -> releases escrow
    assert client.post(f"/api/orders/{order_id}/status", json={"status": "packed"}, headers=factories["bearer_headers"](seller_u)).status_code == 200
    assert client.post(f"/api/orders/{order_id}/status", json={"status": "dispatched"}, headers=factories["bearer_headers"](seller_u)).status_code == 200
    hand_resp = client.post(
        f"/api/orders/{order_id}/confirm-handover",
        json={"delivery_code": delivery_code},
        headers=factories["bearer_headers"](seller_u),
    )
    assert hand_resp.status_code == 200
    assert hand_resp.get_json()["payment_status"] == "released"

    # 5. Buyer leaves verified review & boosts/checks price index
    rev_resp = client.post(
        "/api/reviews",
        json={"order_id": order_id, "rating": 5, "comment": "Top quality yams!"},
        headers=factories["bearer_headers"](buyer),
    )
    assert rev_resp.status_code == 201

    idx_resp = client.get("/api/market/price-index?commodity=Yam")
    assert idx_resp.status_code == 200
    assert idx_resp.get_json()["summary"]["total_listings"] >= 1


def test_chat_polling_and_rfq_quote_workflow(client, app, factories):
    with app.app_context():
        buyer = factories["create_user"](email="chat_buyer@kfarmer.test")
        seller_u, seller_p = factories["create_seller"](approved=True)
        from models import Category, Product

        cat = Category.query.first()
        prod = Product(
            seller_id=seller_p.id,
            category_id=cat.id,
            name="Obatanpa Maize",
            description="Clean grains",
            price_pesewas=65000,
            stock_quantity=50,
            unit_label="100kg bag",
        )
        db.session.add(prod)
        db.session.commit()
        pid = prod.id

    th_resp = client.post("/api/chat/thread", json={"product_id": pid}, headers=factories["bearer_headers"](buyer))
    assert th_resp.status_code in (200, 201)
    tid = th_resp.get_json()["thread_id"]

    msg1 = client.post(
        f"/api/chat/messages/{tid}/send",
        json={"message": "Can you deliver 10 bags?"},
        headers=factories["bearer_headers"](buyer),
    )
    assert msg1.status_code == 201
    m1_id = msg1.get_json()["id"]

    msg2 = client.post(
        f"/api/chat/messages/{tid}/send",
        json={"message": "Yes, tomorrow morning."},
        headers=factories["bearer_headers"](seller_u),
    )
    assert msg2.status_code == 201

    poll = client.get(
        f"/api/chat/messages/{tid}?after_id={m1_id}",
        headers=factories["bearer_headers"](buyer, with_idem=False),
    )
    assert poll.status_code == 200
    polled_msgs = poll.get_json()
    assert len(polled_msgs) == 1 and polled_msgs[0]["message"] == "Yes, tomorrow morning."

    # Wholesale RFQ flow
    rfq = client.post(
        "/api/rfq",
        json={"crop_name": "White Maize", "quantity_needed": 30, "unit_label": "100kg bag", "region": "Greater Accra"},
        headers=factories["bearer_headers"](buyer),
    )
    assert rfq.status_code == 201
    rfq_id = rfq.get_json()["rfq_id"]

    qt = client.post(
        f"/api/rfq/{rfq_id}/quotes",
        json={"price_ghs": "640.00", "delivery_note": "Direct truck delivery"},
        headers=factories["bearer_headers"](seller_u),
    )
    assert qt.status_code == 201
    qid = qt.get_json()["quote_id"]

    acc = client.post(
        f"/api/rfq/{rfq_id}/quotes/{qid}/accept",
        json={},
        headers=factories["bearer_headers"](buyer),
    )
    assert acc.status_code == 200


def test_html_pages_render_and_admin_access_control(client, app, factories):
    public_paths = [
        "/",
        "/login",
        "/register",
        "/terms",
        "/about",
        "/dashboard",
        "/inbox",
        "/upgrade",
        "/orders",
        "/wallet",
        "/review",
        "/saved",
        "/settings",
        "/chat",
        "/market-hub",
        "/prices",
        "/sw.js",
    ]
    for path in public_paths:
        res = client.get(path)
        assert res.status_code == 200, f"Failed {path}: {res.status_code}"

    # /admin must redirect anon -> 302, reject buyer -> 403, allow admin -> 200
    assert client.get("/admin").status_code == 302
    with app.app_context():
        buyer = factories["create_user"](email="page_buyer@kfarmer.test")
        admin_u = factories["create_user"](email="page_admin@kfarmer.test", role=UserRole.ADMIN)

    assert client.get("/admin", headers=factories["bearer_headers"](buyer, with_idem=False)).status_code == 403
    assert client.get("/admin", headers=factories["bearer_headers"](admin_u, with_idem=False)).status_code == 200


def test_seed_demo_blocked_in_production(monkeypatch):
    import seed_demo

    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError):
        seed_demo.run_seed()
