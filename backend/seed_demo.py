from datetime import datetime, timedelta, timezone
import os
import sys

from werkzeug.security import generate_password_hash

_BACKEND_DIR = os.path.abspath(os.path.dirname(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app import DEFAULT_CATEGORIES, app
from config import is_production
from crypto import blind_index, encrypt_text
from ledger import get_or_create_wallet, record_escrow_hold_from_wallet, record_wallet_topup_confirmed
from models import (
    Announcement,
    BuyerRequest,
    BuyerRequestQuote,
    Category,
    ChatMessage,
    ChatThread,
    LogisticsType,
    MarketPriceAlert,
    Order,
    OrderStatus,
    Product,
    Review,
    SellerProfile,
    SellerType,
    User,
    UserRole,
    db,
)
from observability import logger

DEMO_PASSWORD = "DemoPass123!"

SELLERS_SPEC = [
    {
        "full_name": "Kwame Mensah",
        "email": "seller1@kfarmer.demo",
        "phone": "+233244100101",
        "dob": "1986-04-12",
        "gender": "Male",
        "region": "Ashanti",
        "business_name": "Mensah Golden Harvest Farms",
        "seller_type": SellerType.FARMER,
        "verified": True,
    },
    {
        "full_name": "Abena Osei",
        "email": "seller2@kfarmer.demo",
        "phone": "+233244100102",
        "dob": "1990-08-21",
        "gender": "Female",
        "region": "Northern",
        "business_name": "Tamale Grain Hub Ltd",
        "seller_type": SellerType.WAREHOUSE,
        "verified": True,
    },
    {
        "full_name": "Kofi Boateng",
        "email": "seller3@kfarmer.demo",
        "phone": "+233244100103",
        "dob": "1984-11-03",
        "gender": "Male",
        "region": "Eastern",
        "business_name": "Volta Green Agro Supply",
        "seller_type": SellerType.SHOP,
        "verified": False,
    },
]

BUYERS_SPEC = [
    {
        "full_name": "Akosua Serwaa",
        "email": "buyer1@kfarmer.demo",
        "phone": "+233201200201",
        "dob": "1993-02-15",
        "gender": "Female",
        "region": "Greater Accra",
    },
    {
        "full_name": "Yaw Frimpong",
        "email": "buyer2@kfarmer.demo",
        "phone": "+233201200202",
        "dob": "1989-06-29",
        "gender": "Male",
        "region": "Central",
    },
]


def _get_or_create_user(spec):
    """Idempotently create a local demo user account with encrypted PII."""
    user = User.query.filter_by(email=spec["email"]).first()
    if user:
        return user
    now_utc = datetime.now(timezone.utc)
    user = User(
        full_name=spec["full_name"],
        email=spec["email"],
        password_hash=generate_password_hash(DEMO_PASSWORD),
        dob_enc=encrypt_text(spec["dob"], aad=f"user_dob:{spec['email']}"),
        gender=spec["gender"],
        region=spec["region"],
        phone_enc=encrypt_text(spec["phone"], aad=f"user_phone:{spec['email']}"),
        phone_hash=blind_index(spec["phone"], purpose="phone"),
        terms_agreed=True,
        terms_agreed_at=now_utc,
        role=UserRole.BUYER,
        is_active=True,
        is_deleted=False,
        email_verified=True,
    )
    db.session.add(user)
    db.session.flush()
    return user


def run_seed():
    """Populate realistic Ghana agricultural demo data strictly outside production."""
    if is_production():
        raise RuntimeError("Demo seeding with test credentials is strictly forbidden in production.")

    with app.app_context():
        db.create_all()
        now_utc = datetime.now(timezone.utc)

        categories = {}
        for name in DEFAULT_CATEGORIES:
            cat = Category.query.filter_by(name=name).first()
            if not cat:
                cat = Category(name=name)
                db.session.add(cat)
                db.session.flush()
            categories[name] = cat

        seller_profiles = []
        for s_spec in SELLERS_SPEC:
            u = _get_or_create_user(s_spec)
            sp = SellerProfile.query.filter_by(user_id=u.id).first()
            if not sp:
                sp = SellerProfile(
                    user_id=u.id,
                    business_name=s_spec["business_name"],
                    seller_type=s_spec["seller_type"],
                    region=s_spec["region"],
                    is_approved=True,
                    is_verified=s_spec["verified"],
                )
                db.session.add(sp)
                db.session.flush()
            get_or_create_wallet(u.id, lock=False)
            seller_profiles.append((u, sp))

        buyers = []
        for b_spec in BUYERS_SPEC:
            bu = _get_or_create_user(b_spec)
            wallet = get_or_create_wallet(bu.id, lock=False)
            if wallet.balance_pesewas == 0:
                record_wallet_topup_confirmed(
                    bu.id,
                    500000,
                    "sandbox",
                    "sandbox",
                    None,
                    f"SEED-TOPUP-{bu.id}",
                )
            buyers.append(bu)

        products_spec = [
            {
                "seller": seller_profiles[0][1],
                "category": categories["Tubers"],
                "name": "Pona White Yam (100 Tubers)",
                "commodity": "Yam",
                "variety": "Pona",
                "price_pesewas": 185000,
                "discount_price_pesewas": 170000,
                "stock_quantity": 40,
                "unit_label": "100 tubers",
                "weight_grams": 120000,
                "logistics_type": LogisticsType.SELLER_DELIVERY,
                "description": "Freshly harvested Ashanti Pona yams sorted for wholesale and market retailers.",
            },
            {
                "seller": seller_profiles[1][1],
                "category": categories["Grains"],
                "name": "Obatanpa White Maize (100kg Bag)",
                "commodity": "Maize",
                "variety": "White Obatanpa",
                "price_pesewas": 68000,
                "discount_price_pesewas": None,
                "stock_quantity": 150,
                "unit_label": "100kg bag",
                "weight_grams": 100000,
                "logistics_type": LogisticsType.PICKUP,
                "description": "Moisture-tested Grade A white maize stored in hermetic PICS bags in Tamale.",
            },
            {
                "seller": seller_profiles[1][1],
                "category": categories["Grains"],
                "name": "Jasmine Local Perfumed Rice (50kg)",
                "commodity": "Rice",
                "variety": "Jasmine Local",
                "price_pesewas": 79000,
                "discount_price_pesewas": 74500,
                "stock_quantity": 85,
                "unit_label": "50kg bag",
                "weight_grams": 50000,
                "logistics_type": LogisticsType.NEGOTIATE,
                "description": "Stone-free milled Northern Jasmine rice ready for urban wholesale dispatch.",
            },
            {
                "seller": seller_profiles[0][1],
                "category": categories["Vegetables"],
                "name": "Fresh Roma Tomatoes (Large Crate)",
                "commodity": "Tomato",
                "variety": "Roma",
                "price_pesewas": 95000,
                "discount_price_pesewas": None,
                "stock_quantity": 22,
                "unit_label": "crate",
                "weight_grams": 52000,
                "logistics_type": LogisticsType.SELLER_DELIVERY,
                "description": "Firm red Roma tomatoes packed in ventilated wooden crates at dawn.",
            },
            {
                "seller": seller_profiles[2][1],
                "category": categories["Fertilizers"],
                "name": "NPK 15-15-15 Granular Fertilizer (50kg)",
                "commodity": "Fertilizer",
                "variety": "NPK 15-15-15",
                "price_pesewas": 41000,
                "discount_price_pesewas": None,
                "stock_quantity": 120,
                "unit_label": "50kg bag",
                "weight_grams": 50000,
                "logistics_type": LogisticsType.PICKUP,
                "description": "Balanced crop nutrient granules sealed in factory-authenticated bags.",
            },
            {
                "seller": seller_profiles[2][1],
                "category": categories["Fruits"],
                "name": "Apem Plantain Bunch Lot (20 Bunches)",
                "commodity": "Plantain",
                "variety": "Apem",
                "price_pesewas": 88000,
                "discount_price_pesewas": 82000,
                "stock_quantity": 30,
                "unit_label": "20 bunches",
                "weight_grams": 70000,
                "logistics_type": LogisticsType.NEGOTIATE,
                "description": "Mature green Eastern Region Apem plantains ready for direct dispatch.",
            },
        ]

        created_products = []
        for p_spec in products_spec:
            prod = Product.query.filter_by(
                seller_id=p_spec["seller"].id,
                name=p_spec["name"],
            ).first()
            if not prod:
                prod = Product(
                    seller_id=p_spec["seller"].id,
                    category_id=p_spec["category"].id,
                    name=p_spec["name"],
                    description=p_spec["description"],
                    price_pesewas=p_spec["price_pesewas"],
                    discount_price_pesewas=p_spec["discount_price_pesewas"],
                    currency="GHS",
                    discount_expires_at=(now_utc + timedelta(days=14)) if p_spec["discount_price_pesewas"] else None,
                    weight_grams=p_spec["weight_grams"],
                    stock_quantity=p_spec["stock_quantity"],
                    unit_label=p_spec["unit_label"],
                    commodity=p_spec["commodity"],
                    variety=p_spec["variety"],
                    allow_cod=True,
                    featured_until=now_utc + timedelta(days=7) if p_spec["seller"].is_verified else None,
                    logistics_type=p_spec["logistics_type"],
                    is_active=True,
                )
                db.session.add(prod)
                db.session.flush()
            created_products.append(prod)

        if not BuyerRequest.query.first():
            rfq = BuyerRequest(
                buyer_id=buyers[0].id,
                category_id=categories["Grains"].id,
                crop_name="White Obatanpa Maize",
                commodity="Maize",
                variety="White Obatanpa",
                quantity_needed=25,
                unit_label="100kg bag",
                target_price_pesewas=66000,
                region="Greater Accra",
                delivery_deadline="Within 5 days",
                notes="Need clean dried maize delivered to Makola wholesale depot.",
                status="open",
            )
            db.session.add(rfq)
            db.session.flush()
            db.session.add(
                BuyerRequestQuote(
                    request_id=rfq.id,
                    seller_id=seller_profiles[1][1].id,
                    price_pesewas=67000,
                    delivery_note="Can dispatch via Tamale-Accra haulage within 72 hours.",
                    status="pending",
                )
            )

        if not Order.query.first():
            first_prod = created_products[0]
            unit_p = first_prod.discount_price_pesewas or first_prod.price_pesewas
            demo_order = Order(
                buyer_id=buyers[0].id,
                seller_id=seller_profiles[0][1].id,
                product_id=first_prod.id,
                status=OrderStatus.DISPATCHED,
                quantity=1,
                unit_price_pesewas=unit_p,
                delivery_fee_pesewas=5000,
                total_pesewas=unit_p + 5000,
                currency="GHS",
                delivery_method="seller_delivery",
                delivery_address_enc=encrypt_text("Makola Depot Gate 4, Accra", aad=f"ord_addr:{buyers[0].id}"),
                payment_method="kfarmer_credit",
                payment_status="escrow_held",
                payment_reference="SEED-ORD-ESCROW-1",
                delivery_code="482910",
                packed_at=now_utc - timedelta(hours=6),
                dispatched_at=now_utc - timedelta(hours=2),
            )
            db.session.add(demo_order)
            db.session.flush()
            record_escrow_hold_from_wallet(
                buyers[0].id,
                demo_order.id,
                demo_order.total_pesewas,
                "SEED-ESCROW-HOLD-1",
            )

            done_order = Order(
                buyer_id=buyers[1].id,
                seller_id=seller_profiles[1][1].id,
                product_id=created_products[1].id,
                status=OrderStatus.COMPLETED,
                quantity=2,
                unit_price_pesewas=created_products[1].price_pesewas,
                delivery_fee_pesewas=0,
                total_pesewas=created_products[1].price_pesewas * 2,
                currency="GHS",
                delivery_method="pickup",
                payment_method="cod",
                payment_status="cod_paid",
                completed_at=now_utc - timedelta(days=2),
            )
            db.session.add(done_order)
            db.session.flush()
            db.session.add(
                Review(
                    order_id=done_order.id,
                    reviewer_id=buyers[1].id,
                    reviewee_id=seller_profiles[1][0].id,
                    rating=5,
                    comment="Clean sorted grains with zero weevil damage.",
                )
            )

        if not ChatThread.query.first():
            thread = ChatThread(
                product_id=created_products[0].id,
                buyer_id=buyers[0].id,
                seller_id=seller_profiles[0][1].id,
            )
            db.session.add(thread)
            db.session.flush()
            db.session.add(
                ChatMessage(
                    thread_id=thread.id,
                    sender_id=buyers[0].id,
                    message="Hello, are the 100 Pona yam tubers ready for Accra dispatch tomorrow?",
                    is_read=True,
                )
            )
            db.session.add(
                ChatMessage(
                    thread_id=thread.id,
                    sender_id=seller_profiles[0][0].id,
                    message="Yes, freshly sorted from Ejura farm. Delivery reaches Circle by 9am.",
                    is_read=False,
                )
            )

        if not MarketPriceAlert.query.first():
            db.session.add(
                MarketPriceAlert(
                    submitted_by_id=seller_profiles[0][0].id,
                    submitter_role="seller",
                    category_id=categories["Tubers"].id,
                    commodity="Yam",
                    variety="Pona",
                    unit_label="100 tubers",
                    region="Ashanti",
                    direction="down",
                    previous_price_pesewas=200000,
                    new_price_pesewas=185000,
                    percent_change_bps=-750,
                    market_note="Peak Ejura harvest arrivals easing wholesale yam prices.",
                    status="approved",
                    expires_at=now_utc + timedelta(days=7),
                )
            )

        if not Announcement.query.first():
            db.session.add(
                Announcement(
                    title="Welcome to KFarmer v2.0",
                    message="All orders paid via KFarmer Wallet or Paystack are protected in escrow until delivery code verification.",
                    region="All Regions",
                    is_active=True,
                )
            )

        db.session.commit()
        logger.info("KFarmer localhost demo dataset seeded successfully.")


if __name__ == "__main__":
    run_seed()
