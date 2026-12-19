from datetime import datetime, timedelta, timezone
import os
import time
import uuid

from flask import Blueprint, Response, current_app, jsonify, request
from sqlalchemy import update

from ledger import record_ad_boost_charge
from models import (
    Announcement,
    Category,
    ChatThread,
    LogisticsType,
    Product,
    ProductImage,
    Review,
    ReviewComment,
    SavedItem,
    SavedSearchAlert,
    SellerProfile,
    SellerType,
    UploadedDocument,
    User,
    db,
)
from observability import logger
from presence import record_site_activity
from routes.helpers import (
    effective_product_price_pesewas,
    get_block_status,
    get_product_gallery_urls,
    is_product_featured,
    notify_user_from_admin,
    resolve_user_avatar,
)
from security import (
    format_utc_iso,
    get_current_user_optional,
    normalize_unicode,
    paginate_keyset,
    parse_money_pesewas,
    rate_limit,
    require_idempotency,
    token_required,
    validate_and_sanitize_upload,
)
from storage import (
    is_valid_product_image_ref,
    read_document_bytes,
    resolve_media_url,
    store_document,
    upload_image_to_cloud,
)
from taxonomy import COMMODITY_TAXONOMY, GHANA_REGIONS, normalize_region, validate_taxonomy

catalog_bp = Blueprint("catalog", __name__)


def _trigger_price_alerts_for_product(product):
    """Best-effort in-app notifications for buyers with matching SavedSearchAlert rules."""
    if not product or not product.is_active:
        return 0
    triggered = 0
    try:
        now = datetime.now(timezone.utc)
        seller_prof = db.session.get(SellerProfile, product.seller_id)
        seller_uid = seller_prof.user_id if seller_prof else None
        seller_region = (seller_prof.region if seller_prof and seller_prof.region else "").strip().lower()
        effective_price = effective_product_price_pesewas(product, now)
        haystack = f"{product.name or ''} {product.description or ''}".lower()

        alerts = SavedSearchAlert.query.filter_by(is_active=True).limit(500).all()
        notified_users = set()
        for alert in alerts:
            if seller_uid and int(alert.user_id) == int(seller_uid):
                continue
            if int(alert.user_id) in notified_users:
                continue
            kw = (alert.query_text or "").strip().lower()
            if not kw or kw not in haystack:
                continue
            al_region = (alert.region or "").strip().lower()
            if al_region and seller_region and al_region != seller_region:
                continue
            if alert.max_price_pesewas is not None and effective_price > int(alert.max_price_pesewas):
                continue
            buyer_user = db.session.get(User, alert.user_id)
            if not buyer_user or not buyer_user.is_active or buyer_user.is_deleted:
                continue
            price_ghs = round(effective_price / 100.0, 2)
            notify_user_from_admin(
                buyer_user,
                f"Price Alert Match: {product.name}",
                f"A listing matching '{alert.query_text}' is available for GH₵ {price_ghs:.2f} "
                f"in {seller_prof.region if seller_prof else 'Ghana'}. Check /ad/{product.id}.",
            )
            notified_users.add(int(alert.user_id))
            triggered += 1
    except Exception as exc:
        logger.warning(f"Price alert dispatch notice: {exc}")
    return triggered


def _estimate_logistics_fee(seller_region, buyer_region, weight_grams, delivery_method):
    method = (delivery_method or "pickup").strip().lower()
    if method == "pickup":
        return {
            "fee_pesewas": 0,
            "fee_ghs": 0.0,
            "same_region": True,
            "estimated_days": "Same day",
            "summary": "Buyer pickup directly from seller / warehouse (GH₵ 0.00)",
        }
    s_reg = (normalize_unicode(seller_region or "") or "").lower()
    b_reg = (normalize_unicode(buyer_region or "") or "").lower()
    same_region = bool(s_reg and b_reg and s_reg == b_reg)
    if method == "regional_transport":
        base_pesewas, per_10kg = (3000 if same_region else 6000), 200
        eta = "1-2 days" if same_region else "2-4 days"
    else:
        method = "seller_delivery"
        base_pesewas, per_10kg = (2000 if same_region else 4500), 150
        eta = "Same day - 1 day" if same_region else "1-3 days"

    kg = max(0.0, float(weight_grams or 0) / 1000.0)
    extra_blocks = max(0, int((kg - 10.0) // 10) + (1 if (kg - 10.0) > 0 else 0))
    fee_pesewas = int(base_pesewas + extra_blocks * per_10kg)
    route_label = "Within region" if same_region else "Inter-regional"
    return {
        "fee_pesewas": fee_pesewas,
        "fee_ghs": round(fee_pesewas / 100.0, 2),
        "same_region": same_region,
        "estimated_days": eta,
        "summary": f"{route_label} {method.replace('_', ' ')} • Est. {eta}",
    }


def _sync_product_images(product, image_refs, seller_id):
    clean_refs = []
    seen = set()
    for raw in image_refs or []:
        ref = normalize_unicode(raw or "")
        if not ref or ref in seen:
            continue
        if not is_valid_product_image_ref(ref, seller_id=seller_id):
            raise ValueError("Invalid product image reference.")
        seen.add(ref)
        clean_refs.append(ref)
        if len(clean_refs) >= 5:
            break
    ProductImage.query.filter_by(product_id=product.id).delete()
    for idx, ref in enumerate(clean_refs):
        db.session.add(ProductImage(product_id=product.id, image_ref=ref[:500], sort_order=idx))
    product.image_filename = clean_refs[0][:500] if clean_refs else None


@catalog_bp.route("/api/taxonomy", methods=["GET"])
def get_marketplace_taxonomy():
    return jsonify({"regions": GHANA_REGIONS, "taxonomy": COMMODITY_TAXONOMY}), 200


@catalog_bp.route("/api/logistics/estimate", methods=["GET"])
def estimate_logistics():
    seller_region = request.args.get("seller_region", "")
    buyer_region = request.args.get("buyer_region", "")
    delivery_method = request.args.get("delivery_method", "pickup")
    weight_grams = request.args.get("weight_grams")
    weight_kg = request.args.get("weight_kg")
    try:
        if weight_grams is not None and weight_grams != "":
            wg = max(0, int(float(weight_grams)))
        elif weight_kg is not None and weight_kg != "":
            wg = max(0, int(round(float(weight_kg) * 1000)))
        else:
            wg = 0
    except Exception:
        wg = 0
    return jsonify(_estimate_logistics_fee(seller_region, buyer_region, wg, delivery_method)), 200


@catalog_bp.route("/api/pulse/heartbeat", methods=["POST"])
@rate_limit(60, 60, "heartbeat")
def pulse_heartbeat():
    data = request.get_json(silent=True) or {}
    path = normalize_unicode(data.get("path") or "")[:120]
    opt_user = get_current_user_optional()
    if opt_user:
        record_site_activity(f"user:{opt_user.id}", user_id=opt_user.id, path=path)
    else:
        cid = normalize_unicode(data.get("client_id") or "")[:48] or (request.remote_addr or "anon")
        record_site_activity(f"guest:{cid}", user_id=None, path=path)
    return jsonify({"ok": True}), 200


@catalog_bp.route("/api/ticker", methods=["GET"])
def get_ticker_feed():
    opt_user = get_current_user_optional()
    is_authenticated = opt_user is not None
    now_utc = datetime.now(timezone.utc)
    user_region = normalize_unicode(request.args.get("region") or "")

    deal_products = (
        db.session.query(Product, SellerProfile)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .filter(
            Product.is_active == True,
            SellerProfile.is_approved == True,
            Product.discount_price_pesewas.isnot(None),
            Product.discount_expires_at > now_utc,
        )
        .order_by(Product.discount_expires_at.asc())
        .limit(10)
        .all()
    )

    if user_region and user_region.lower() not in ("all", "all regions"):
        announcements = (
            Announcement.query.filter(
                Announcement.is_active == True,
                (Announcement.region == "All Regions") | (Announcement.region.ilike(f"%{user_region}%")),
            )
            .order_by(Announcement.id.desc())
            .limit(6)
            .all()
        )
    else:
        announcements = Announcement.query.filter_by(is_active=True).order_by(Announcement.id.desc()).limit(6).all()

    feed_items = []
    for a in announcements:
        ann_region = a.region or "All Regions"
        badge_title = ann_region.upper() if ann_region != "All Regions" else "ANNOUNCEMENT"
        feed_items.append({
            "type": "announcement",
            "id": a.id,
            "badge": badge_title,
            "title": a.title,
            "region": ann_region,
            "short_text": f"{badge_title}: {a.title} - {a.message}",
            "full_text": a.message,
            "created_at": format_utc_iso(a.created_at),
            "link": None,
        })

    for p, s in deal_products:
        pct = round((1 - p.discount_price_pesewas / p.price_pesewas) * 100) if p.price_pesewas else 0
        exp = p.discount_expires_at
        if exp and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        diff = (exp - now_utc) if exp else timedelta(0)
        hours_left = max(0, int(diff.total_seconds() // 3600))
        mins_left = max(0, int((diff.total_seconds() % 3600) // 60))
        time_str = f"{hours_left}h {mins_left}m left" if hours_left > 0 else f"{mins_left}m left"

        if is_authenticated:
            feed_items.append({
                "type": "deal",
                "id": p.id,
                "badge": "FLASH DEAL",
                "title": f"{p.name} ({pct}% OFF)",
                "short_text": f"FLASH DEAL: {p.name} at {(p.discount_price_pesewas / 100):.2f} GH₵ ({pct}% OFF) • {time_str} • {s.business_name} ({s.region or 'Ghana'})",
                "full_text": (
                    f"Special Flash Deal on {p.name}!\n"
                    f"Regular Price: {(p.price_pesewas / 100):.2f} GH₵\n"
                    f"Flash Deal Price: {(p.discount_price_pesewas / 100):.2f} GH₵ ({pct}% OFF)\n"
                    f"Time Remaining: {time_str}\n"
                    f"Vendor: {s.business_name} ({s.region or 'Ghana'})"
                ),
                "pct": pct,
                "product_id": p.id,
                "seller_id": s.id,
                "link": f"/store/{s.id}?highlight={p.id}",
            })
        else:
            # Strip member-only discounted pricing & vendor contact when unauthenticated
            feed_items.append({
                "type": "deal",
                "id": p.id,
                "badge": "Member Deal",
                "title": f"{p.name} ({pct}% OFF)",
                "short_text": f"FLASH DEAL: {p.name} ({pct}% OFF) • Member Exclusive • Sign in to claim discount",
                "full_text": "Sign in or register a free account to unlock member flash deals and seller details.",
                "pct": pct,
                "product_id": p.id,
                "seller_id": None,
                "link": "/login?next=/?deals=true",
            })

    resp = jsonify({
        "items": feed_items,
        "deals": [p.id for p, _ in deal_products],
        "announcements": [a.id for a in announcements],
    })
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp, 200


@catalog_bp.route("/api/upgrade", methods=["POST"])
@catalog_bp.route("/api/upgrade-seller", methods=["POST"])
@rate_limit(10, 900, "upgrade_seller")
@token_required
@require_idempotency
def upgrade_seller(current_user):
    if current_user.seller_profile:
        return jsonify({"error": "Already a seller"}), 409
    data = request.get_json(silent=True) or {}
    biz_name = normalize_unicode(data.get("business_name"))[:120]
    if not biz_name:
        return jsonify({"error": "Business name is required."}), 400
    try:
        seller_type_enum = SellerType(normalize_unicode(data.get("seller_type") or "").lower())
    except Exception:
        return jsonify({"error": "Invalid seller_type. Choose farmer, warehouse, or shop."}), 400

    region_val = normalize_unicode(data.get("region") or "")
    town_val = normalize_unicode(data.get("town") or "")
    full_region = (
        f"{region_val} - {town_val}" if (region_val and town_val) else (region_val or None)
    )
    if full_region:
        full_region = full_region[:100]

    new_profile = SellerProfile(
        user_id=current_user.id,
        business_name=biz_name,
        seller_type=seller_type_enum,
        region=full_region,
        is_approved=False,
    )
    db.session.add(new_profile)
    db.session.commit()
    return jsonify({"message": "Profile created. Pending Admin approval."}), 201


@catalog_bp.route("/api/shop-settings", methods=["GET"])
@token_required
def get_shop_settings(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You do not have a seller profile yet.", "is_seller": False}), 404
    sp = current_user.seller_profile
    return jsonify({
        "is_seller": True,
        "id": sp.id,
        "business_name": sp.business_name,
        "seller_type": sp.seller_type.value if hasattr(sp.seller_type, "value") else str(sp.seller_type),
        "region": sp.region,
        "is_approved": sp.is_approved,
        "is_verified": sp.is_verified,
        "profile_picture": sp.profile_picture,
        "business_certificate": sp.business_certificate,
    }), 200


@catalog_bp.route("/api/shop-settings", methods=["PUT"])
@token_required
def update_shop_settings(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can update shop settings."}), 403
    sp = current_user.seller_profile
    data = request.get_json(silent=True) or {}
    if "business_name" in data:
        bn = normalize_unicode(data.get("business_name"))[:120]
        if not bn:
            return jsonify({"error": "Business name cannot be empty."}), 400
        sp.business_name = bn
    if "seller_type" in data and data.get("seller_type"):
        try:
            sp.seller_type = SellerType(normalize_unicode(data["seller_type"]).lower())
        except Exception:
            return jsonify({"error": "Invalid seller type"}), 400
    if "region" in data:
        sp.region = (normalize_unicode(data.get("region"))[:100] or None) if data["region"] else None
    db.session.commit()
    return jsonify({
        "message": "Shop settings updated successfully!",
        "business_name": sp.business_name,
        "seller_type": sp.seller_type.value if hasattr(sp.seller_type, "value") else str(sp.seller_type),
        "region": sp.region,
    }), 200


@catalog_bp.route("/api/media/<path:filename>", methods=["GET"])
def serve_public_media(filename):
    """Serve sanitized public product/avatar media with strict sandbox CSP (no inline script execution)."""
    safe_name = os.path.basename(filename or "").strip()
    if not safe_name:
        return jsonify({"error": "Forbidden media access."}), 403
    doc = UploadedDocument.query.filter(
        UploadedDocument.filename == safe_name,
        UploadedDocument.scope.in_(("public_product", "public_avatar")),
    ).first()
    if not doc:
        return jsonify({"error": "Media file not found."}), 404
    raw = read_document_bytes(doc)
    return Response(
        raw,
        mimetype=doc.content_type or "image/jpeg",
        headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@catalog_bp.route("/api/upload-picture", methods=["POST"])
@rate_limit(20, 900, "upload_pic")
@token_required
def upload_picture(current_user):
    file = request.files.get("file")
    try:
        sanitized = validate_and_sanitize_upload(file, "image", 3 * 1024 * 1024)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    ext = sanitized.filename.rsplit(".", 1)[-1].lower()
    filename = f"user_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:6]}.{ext}"
    cloud_res = upload_image_to_cloud(sanitized.data, filename, content_type=sanitized.content_type, folder="kfarmer/avatars")
    if cloud_res and cloud_res.get("url"):
        stored_ref = cloud_res["url"]
        provider = "cloudinary"
    else:
        store_document(
            filename,
            sanitized.data,
            sanitized.content_type,
            owner_user_id=current_user.id,
            scope="public_avatar",
            encrypt=False,
        )
        stored_ref = filename
        provider = "db"

    current_user.profile_picture = stored_ref
    if current_user.seller_profile:
        current_user.seller_profile.profile_picture = stored_ref
    db.session.commit()
    return jsonify({
        "message": "File uploaded successfully!",
        "filename": stored_ref,
        "url": resolve_media_url(stored_ref),
        "provider": provider,
    }), 200


@catalog_bp.route("/api/upload-certificate", methods=["POST"])
@rate_limit(10, 900, "upload_cert")
@token_required
def upload_certificate(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can upload certificates."}), 403
    file = request.files.get("file")
    try:
        sanitized = validate_and_sanitize_upload(file, "certificate", 5 * 1024 * 1024)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    filename = f"cert_{current_user.seller_profile.id}_{int(time.time())}_{uuid.uuid4().hex[:6]}_{sanitized.filename}"[:255]
    store_document(
        filename,
        sanitized.data,
        sanitized.content_type,
        owner_user_id=current_user.id,
        scope="private_cert",
        encrypt=True,
    )
    current_user.seller_profile.business_certificate = filename
    db.session.commit()
    return jsonify({"message": "Certificate uploaded! Pending Admin Verification.", "filename": filename}), 200


@catalog_bp.route("/api/products/upload-image", methods=["POST"])
@rate_limit(30, 900, "prod_image")
@token_required
def upload_product_image(current_user):
    if not current_user.seller_profile or not current_user.seller_profile.is_approved:
        return jsonify({"error": "Only approved sellers can upload produce photos."}), 403
    file_obj = request.files.get("image") or request.files.get("file")
    try:
        sanitized = validate_and_sanitize_upload(file_obj, "image", 3 * 1024 * 1024)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    unique_name = f"prod_{current_user.seller_profile.id}_{int(time.time())}_{uuid.uuid4().hex[:6]}_{sanitized.filename}"[:255]
    cloud_res = upload_image_to_cloud(sanitized.data, unique_name, content_type=sanitized.content_type, folder="kfarmer/products")
    if cloud_res and cloud_res.get("url"):
        return jsonify({"filename": cloud_res["url"], "url": cloud_res["url"], "provider": "cloudinary"}), 201

    store_document(
        unique_name,
        sanitized.data,
        sanitized.content_type,
        owner_user_id=current_user.id,
        scope="public_product",
        encrypt=False,
    )
    db.session.commit()
    return jsonify({
        "filename": unique_name,
        "url": resolve_media_url(unique_name),
        "provider": "db",
    }), 201


@catalog_bp.route("/api/search", methods=["GET"])
@rate_limit(60, 60, "search")
def global_search():
    q = normalize_unicode(request.args.get("q") or "")
    region_filter = normalize_unicode(request.args.get("region") or "")
    cursor_id = request.args.get("cursor_id")
    limit = request.args.get("limit", 20)
    if not q and not region_filter:
        return jsonify({"products": [], "sellers": []}), 200

    product_query = Product.query.join(SellerProfile, Product.seller_id == SellerProfile.id).filter(
        Product.is_active == True,
        SellerProfile.is_approved == True,
    )
    if q:
        product_query = product_query.filter(Product.name.ilike(f"%{q}%"))
    if region_filter:
        product_query = product_query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    prod_page = paginate_keyset(product_query, Product.id, cursor_id, limit)

    seller_query = SellerProfile.query.filter(SellerProfile.is_approved == True)
    if q:
        seller_query = seller_query.filter(SellerProfile.business_name.ilike(f"%{q}%"))
    if region_filter:
        seller_query = seller_query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    seller_page = paginate_keyset(seller_query, SellerProfile.id, None, 20)

    return jsonify({
        "products": [
            {
                "id": p.id,
                "name": p.name,
                "price_pesewas": p.price_pesewas,
                "discount_price_pesewas": p.discount_price_pesewas,
                "discount_expires_at": format_utc_iso(p.discount_expires_at),
            }
            for p in prod_page.items
        ],
        "sellers": [
            {
                "id": s.id,
                "business_name": s.business_name,
                "region": s.region,
                "is_verified": s.is_verified,
            }
            for s in seller_page.items
        ],
        "next_cursor": prod_page.next_cursor,
        "has_more": prod_page.has_more,
    }), 200


@catalog_bp.route("/api/products", methods=["GET"])
def get_products():
    region_filter = normalize_unicode(request.args.get("region") or "")
    category_filter = (request.args.get("category_id") or "").strip()
    q_filter = normalize_unicode(request.args.get("q") or "")
    cursor_id = request.args.get("cursor_id")
    try:
        lim = min(max(int(request.args.get("limit") or 40), 1), 100)
    except Exception:
        lim = 40

    current_user = get_current_user_optional()
    query = (
        db.session.query(Product, SellerProfile, Category)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .join(Category, Product.category_id == Category.id)
        .filter(Product.is_active == True, SellerProfile.is_approved == True)
    )
    if region_filter:
        query = query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    if category_filter and category_filter.isdigit():
        query = query.filter(Product.category_id == int(category_filter))
    if q_filter:
        query = query.filter((Product.name.ilike(f"%{q_filter}%")) | (Product.description.ilike(f"%{q_filter}%")))
    if cursor_id and cursor_id.isdigit():
        query = query.filter(Product.id < int(cursor_id))

    rows = query.order_by(Product.id.desc()).limit(lim).all()
    now_utc = datetime.now(timezone.utc)
    rows.sort(
        key=lambda row: (
            1 if is_product_featured(row[0], now_utc) else 0,
            1 if row[1].is_verified else 0,
            row[0].id,
        ),
        reverse=True,
    )

    seller_user_ids = list({row[1].user_id for row in rows if row[1]})
    seller_ratings = {}
    seller_review_counts = {}
    if seller_user_ids:
        agg = (
            db.session.query(Review.reviewee_id, db.func.avg(Review.rating), db.func.count(Review.id))
            .filter(Review.reviewee_id.in_(seller_user_ids))
            .group_by(Review.reviewee_id)
            .all()
        )
        seller_ratings = {r[0]: round(float(r[1]), 1) for r in agg}
        seller_review_counts = {r[0]: int(r[2]) for r in agg}

    saved_product_ids = set()
    if current_user:
        saved_product_ids = {s.product_id for s in SavedItem.query.filter_by(user_id=current_user.id).all()}

    result = []
    for p, s, c in rows:
        gallery = get_product_gallery_urls(p)
        result.append({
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
            "discount_expires_at": format_utc_iso(p.discount_expires_at),
            "weight_grams": p.weight_grams,
            "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
            "image_filename": p.image_filename,
            "image_url": gallery[0] if gallery else resolve_media_url(p.image_filename),
            "gallery_urls": gallery,
            "stock_quantity": int(p.stock_quantity or 0),
            "unit_label": p.unit_label or "units",
            "commodity": p.commodity,
            "variety": p.variety,
            "allow_cod": bool(p.allow_cod),
            "view_count": int(p.view_count or 0),
            "is_featured": is_product_featured(p, now_utc),
            "featured_until": format_utc_iso(p.featured_until),
            "description": p.description,
            "logistics": p.logistics_type.value,
            "is_saved": p.id in saved_product_ids,
        })
    return jsonify(result), 200


@catalog_bp.route("/api/products", methods=["POST"])
@rate_limit(30, 900, "create_product")
@token_required
@require_idempotency
def create_product(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must apply for a Seller account first."}), 403
    if not current_user.seller_profile.is_approved:
        return jsonify({"error": "Your seller account is pending Admin approval."}), 403

    data = request.get_json(silent=True) or {}
    name = normalize_unicode(data.get("name"))[:120]
    description = normalize_unicode(data.get("description") or "")
    if not name:
        return jsonify({"error": "Product name is required."}), 400

    try:
        price_pesewas = parse_money_pesewas(
            ghs=data.get("price_ghs"), pesewas=data.get("price_pesewas"), allow_zero=False
        )
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    discount_pesewas = None
    discount_expires = None
    if data.get("discount_price_pesewas") is not None or data.get("discount_price_ghs") is not None:
        raw_dp = data.get("discount_price_pesewas") if data.get("discount_price_pesewas") is not None else data.get("discount_price_ghs")
        if raw_dp not in ("", None):
            try:
                discount_pesewas = parse_money_pesewas(
                    ghs=data.get("discount_price_ghs"),
                    pesewas=data.get("discount_price_pesewas"),
                    allow_zero=False,
                )
            except ValueError as ve:
                return jsonify({"error": f"Invalid discount price: {ve}"}), 400
            if discount_pesewas >= price_pesewas:
                return jsonify({"error": "Discount price must be strictly lower than regular price."}), 400

    if discount_pesewas:
        durations = {
            "2h": timedelta(hours=2),
            "6h": timedelta(hours=6),
            "12h": timedelta(hours=12),
            "24h": timedelta(hours=24),
            "48h": timedelta(hours=48),
            "1w": timedelta(days=7),
            "1m": timedelta(days=30),
        }
        dur_key = normalize_unicode(data.get("discount_duration") or "")
        if dur_key in durations:
            discount_expires = datetime.now(timezone.utc) + durations[dur_key]
        elif data.get("discount_expires_at"):
            try:
                discount_expires = datetime.fromisoformat(str(data["discount_expires_at"]).replace("Z", "+00:00"))
                if discount_expires.tzinfo is None:
                    discount_expires = discount_expires.replace(tzinfo=timezone.utc)
            except ValueError:
                return jsonify({"error": "Invalid discount_expires_at ISO timestamp."}), 400

    weight_grams = None
    try:
        if data.get("weight_grams") is not None and str(data.get("weight_grams")).strip() != "":
            weight_grams = int(data["weight_grams"])
        elif data.get("weight_kg") is not None and str(data.get("weight_kg")).strip() != "":
            weight_grams = int(round(float(data["weight_kg"]) * 1000))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid product weight."}), 400
    if weight_grams is not None and weight_grams < 0:
        return jsonify({"error": "Weight cannot be negative."}), 400

    try:
        stock_qty = int(data.get("stock_quantity", 1))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid stock quantity."}), 400
    if stock_qty < 1:
        return jsonify({"error": "Stock quantity must be at least 1."}), 400

    try:
        cat_id = int(data.get("category_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid category_id is required."}), 400
    cat_obj = db.session.get(Category, cat_id)
    if not cat_obj:
        return jsonify({"error": "Invalid category."}), 400

    try:
        logistics_enum = LogisticsType(normalize_unicode(data.get("logistics_type") or "seller_delivery").lower())
    except Exception:
        return jsonify({"error": "Invalid logistics_type."}), 400

    unit_label = normalize_unicode(data.get("unit_label") or "units")[:30] or "units"
    comm_norm = None
    var_norm = None
    if data.get("commodity") and str(data.get("commodity")).strip():
        comm_norm, var_norm, unit_norm, tax_err = validate_taxonomy(
            cat_obj.name, data.get("commodity"), data.get("variety"), unit_label
        )
        if tax_err:
            return jsonify({"error": tax_err}), 400
        unit_label = unit_norm[:30]

    raw_refs = data.get("image_refs")
    if not raw_refs and data.get("image_filename"):
        raw_refs = [data.get("image_filename")]
    clean_refs = []
    seen_refs = set()
    for raw in raw_refs or []:
        ref = normalize_unicode(raw or "")
        if not ref or ref in seen_refs:
            continue
        if not is_valid_product_image_ref(ref, seller_id=current_user.seller_profile.id):
            return jsonify({"error": "Invalid product image reference."}), 400
        seen_refs.add(ref)
        clean_refs.append(ref)
        if len(clean_refs) >= 5:
            break

    new_product = Product(
        seller_id=current_user.seller_profile.id,
        category_id=cat_obj.id,
        name=name,
        description=description,
        price_pesewas=price_pesewas,
        currency="GHS",
        discount_price_pesewas=discount_pesewas,
        discount_expires_at=discount_expires,
        weight_grams=weight_grams,
        image_filename=clean_refs[0][:500] if clean_refs else None,
        stock_quantity=stock_qty,
        unit_label=unit_label,
        commodity=comm_norm,
        variety=var_norm,
        allow_cod=bool(data.get("allow_cod", True)),
        logistics_type=logistics_enum,
    )
    db.session.add(new_product)
    db.session.flush()
    for idx, ref in enumerate(clean_refs):
        db.session.add(ProductImage(product_id=new_product.id, image_ref=ref[:500], sort_order=idx))
    db.session.commit()
    _trigger_price_alerts_for_product(new_product)
    return jsonify({"message": "Product listed!", "product_id": new_product.id}), 201


@catalog_bp.route("/api/products/<int:product_id>", methods=["GET"])
def get_product_detail(product_id):
    product = Product.query.filter_by(id=product_id, is_active=True).first()
    if not product:
        return jsonify({"error": "Produce listing not found."}), 404
    seller_prof = db.session.get(SellerProfile, product.seller_id)
    cat = db.session.get(Category, product.category_id)
    opt_user = get_current_user_optional()
    current_user_id = opt_user.id if opt_user else None

    now = datetime.now(timezone.utc)
    expires = product.discount_expires_at
    if expires and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    is_deal_active = bool(product.discount_price_pesewas and (not expires or expires > now))
    is_saved = bool(current_user_id and SavedItem.query.filter_by(user_id=current_user_id, product_id=product.id).first())
    is_owner = bool(current_user_id and seller_prof and seller_prof.user_id == current_user_id)

    if not is_owner:
        db.session.execute(
            update(Product).where(Product.id == product.id).values(view_count=Product.view_count + 1)
        )
        db.session.commit()
        db.session.refresh(product)

    avg_rating = None
    review_count = 0
    if seller_prof:
        agg = (
            db.session.query(db.func.avg(Review.rating), db.func.count(Review.id))
            .filter(Review.reviewee_id == seller_prof.user_id)
            .first()
        )
        if agg and agg[1]:
            review_count = int(agg[1])
            avg_rating = round(float(agg[0]), 1)

    gallery = get_product_gallery_urls(product)
    return jsonify({
        "id": product.id,
        "name": product.name,
        "description": product.description,
        "category_id": product.category_id,
        "category_name": cat.name if cat else "Produce",
        "logistics": product.logistics_type.value if hasattr(product.logistics_type, "value") else "pickup",
        "price_pesewas": product.price_pesewas,
        "price_ghs": round(product.price_pesewas / 100, 2) if product.price_pesewas else 0.0,
        "discount_price_pesewas": product.discount_price_pesewas if is_deal_active else None,
        "discount_price_ghs": round(product.discount_price_pesewas / 100, 2) if (is_deal_active and product.discount_price_pesewas) else None,
        "discount_expires_at": format_utc_iso(expires) if (is_deal_active and expires) else None,
        "is_deal_active": is_deal_active,
        "weight_grams": product.weight_grams,
        "weight_kg": round(product.weight_grams / 1000, 2) if product.weight_grams else None,
        "image_filename": product.image_filename,
        "image_url": gallery[0] if gallery else resolve_media_url(product.image_filename),
        "gallery_urls": gallery,
        "stock_quantity": int(product.stock_quantity or 0),
        "unit_label": product.unit_label or "units",
        "commodity": product.commodity,
        "variety": product.variety,
        "allow_cod": bool(product.allow_cod),
        "view_count": int(product.view_count or 0),
        "is_featured": is_product_featured(product, now),
        "featured_until": format_utc_iso(product.featured_until),
        "seller_id": product.seller_id,
        "seller_name": seller_prof.business_name if seller_prof else "Market Seller",
        "seller_type": (seller_prof.seller_type.value if (seller_prof and hasattr(seller_prof.seller_type, "value")) else "Seller").title(),
        "is_verified": bool(seller_prof and seller_prof.is_verified),
        "region": seller_prof.region if (seller_prof and seller_prof.region) else "Ghana",
        "rating": avg_rating,
        "review_count": review_count,
        "is_saved": is_saved,
        "is_owner": is_owner,
        "created_at": format_utc_iso(product.created_at),
    }), 200


@catalog_bp.route("/api/products/<int:product_id>", methods=["PUT"])
@token_required
def update_product(current_user, product_id):
    product = Product.query.get_or_404(product_id)
    if (
        not current_user.seller_profile
        or not current_user.seller_profile.is_approved
        or product.seller_id != current_user.seller_profile.id
    ):
        return jsonify({"error": "Unauthorized"}), 403

    data = request.get_json(silent=True) or {}
    if data.get("price_ghs") is not None or data.get("price_pesewas") is not None:
        try:
            product.price_pesewas = parse_money_pesewas(
                ghs=data.get("price_ghs"), pesewas=data.get("price_pesewas"), allow_zero=False
            )
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    if "discount_price_ghs" in data or "discount_price_pesewas" in data:
        raw_dp = data.get("discount_price_pesewas") if "discount_price_pesewas" in data else data.get("discount_price_ghs")
        if raw_dp in (None, ""):
            product.discount_price_pesewas = None
        else:
            try:
                dp = parse_money_pesewas(
                    ghs=data.get("discount_price_ghs"), pesewas=data.get("discount_price_pesewas"), allow_zero=False
                )
            except ValueError as ve:
                return jsonify({"error": f"Invalid discount price: {ve}"}), 400
            if dp >= int(product.price_pesewas):
                return jsonify({"error": "Discount price must be lower than regular price."}), 400
            product.discount_price_pesewas = dp

    if "weight_kg" in data or "weight_grams" in data:
        try:
            if data.get("weight_kg") is not None and str(data.get("weight_kg")).strip() != "":
                wg = int(round(float(data["weight_kg"]) * 1000))
            elif data.get("weight_grams") is not None and str(data.get("weight_grams")).strip() != "":
                wg = int(data["weight_grams"])
            else:
                wg = None
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid weight."}), 400
        if wg is not None and wg < 0:
            return jsonify({"error": "Weight cannot be negative."}), 400
        product.weight_grams = wg

    if "discount_duration" in data:
        dur_key = normalize_unicode(data.get("discount_duration") or "")
        durations = {
            "2h": timedelta(hours=2),
            "6h": timedelta(hours=6),
            "12h": timedelta(hours=12),
            "24h": timedelta(hours=24),
            "48h": timedelta(hours=48),
            "1w": timedelta(days=7),
            "1m": timedelta(days=30),
        }
        product.discount_expires_at = (datetime.now(timezone.utc) + durations[dur_key]) if dur_key in durations else None
    elif "discount_expires_at" in data:
        if data["discount_expires_at"]:
            try:
                dt = datetime.fromisoformat(str(data["discount_expires_at"]).replace("Z", "+00:00"))
                product.discount_expires_at = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                return jsonify({"error": "Invalid discount_expires_at timestamp."}), 400
        else:
            product.discount_expires_at = None

    if not product.discount_price_pesewas:
        product.discount_expires_at = None
    if "name" in data:
        nm = normalize_unicode(data["name"])[:120]
        if not nm:
            return jsonify({"error": "Product name cannot be empty."}), 400
        product.name = nm
    if "description" in data:
        product.description = normalize_unicode(data["description"] or "")
    if "stock_quantity" in data and data["stock_quantity"] is not None:
        try:
            new_stock = int(data["stock_quantity"])
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid stock_quantity."}), 400
        if new_stock < 0:
            return jsonify({"error": "Stock quantity cannot be negative."}), 400
        product.stock_quantity = new_stock
        if new_stock > 0 and (data.get("restock") or data.get("is_active") is True):
            product.is_active = True
        elif new_stock == 0:
            product.is_active = False
    if "unit_label" in data and data["unit_label"]:
        product.unit_label = normalize_unicode(data["unit_label"])[:30] or "units"
    if any(k in data for k in ("commodity", "variety")) or ("unit_label" in data and product.commodity):
        cat_obj = db.session.get(Category, product.category_id)
        comm_in = data.get("commodity", product.commodity)
        if comm_in is not None and str(comm_in).strip() != "":
            var_in = data.get("variety", product.variety)
            unit_in = data.get("unit_label", product.unit_label)
            c_norm, v_norm, u_norm, tax_err = validate_taxonomy(
                cat_obj.name if cat_obj else "", comm_in, var_in, unit_in
            )
            if tax_err:
                return jsonify({"error": tax_err}), 400
            product.commodity = c_norm
            product.variety = v_norm
            product.unit_label = u_norm[:30]
        elif "commodity" in data:
            product.commodity = None
            product.variety = None
    if "allow_cod" in data:
        product.allow_cod = bool(data.get("allow_cod"))

    if "image_refs" in data:
        try:
            _sync_product_images(product, data.get("image_refs") or [], current_user.seller_profile.id)
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400
    elif "image_filename" in data:
        img_fn = normalize_unicode(data.get("image_filename") or "") or None
        try:
            _sync_product_images(product, [img_fn] if img_fn else [], current_user.seller_profile.id)
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    db.session.commit()
    _trigger_price_alerts_for_product(product)
    return jsonify({"message": "Product updated"}), 200


@catalog_bp.route("/api/my-products", methods=["GET"])
@token_required
def get_my_products(current_user):
    if not current_user.seller_profile:
        return jsonify({"products": [], "next_cursor": None, "has_more": False}), 200
    now_utc = datetime.now(timezone.utc)
    page = paginate_keyset(
        Product.query.filter_by(seller_id=current_user.seller_profile.id),
        Product.id,
        request.args.get("cursor_id"),
        request.args.get("limit", 40),
    )
    return jsonify({
        "products": [
            {
                "id": p.id,
                "category_id": p.category_id,
                "name": p.name,
                "description": p.description,
                "price_pesewas": p.price_pesewas,
                "discount_price_pesewas": p.discount_price_pesewas,
                "discount_expires_at": format_utc_iso(p.discount_expires_at),
                "is_active": p.is_active,
                "weight_grams": p.weight_grams,
                "image_filename": p.image_filename,
                "image_url": (get_product_gallery_urls(p)[0] if get_product_gallery_urls(p) else resolve_media_url(p.image_filename)),
                "gallery_urls": get_product_gallery_urls(p),
                "stock_quantity": int(p.stock_quantity or 0),
                "unit_label": p.unit_label or "units",
                "commodity": p.commodity,
                "variety": p.variety,
                "allow_cod": bool(p.allow_cod),
                "view_count": int(p.view_count or 0),
                "is_featured": is_product_featured(p, now_utc),
                "featured_until": format_utc_iso(p.featured_until),
                "logistics_type": p.logistics_type.value if hasattr(p.logistics_type, "value") else str(p.logistics_type),
            }
            for p in page.items
        ],
        "next_cursor": page.next_cursor,
        "has_more": page.has_more,
    }), 200


@catalog_bp.route("/api/products/<int:product_id>", methods=["DELETE"])
@token_required
def delete_product(current_user, product_id):
    from models import ModerationFlag, Order, ProductInquiry, FlagTarget

    if not current_user.seller_profile and current_user.role.value != "admin":
        return jsonify({"error": "Unauthorized"}), 403
    product = Product.query.get_or_404(product_id)
    if current_user.role.value != "admin" and product.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "You can only delete products from your own storefront."}), 403

    prod_name = product.name
    has_orders = Order.query.filter_by(product_id=product.id).first() is not None
    SavedItem.query.filter_by(product_id=product.id).delete()
    ProductInquiry.query.filter_by(product_id=product.id).delete()
    ModerationFlag.query.filter_by(target_type=FlagTarget.PRODUCT, target_id=product.id).delete()

    if has_orders:
        product.is_active = False
        product.stock_quantity = 0
        db.session.commit()
        return jsonify({"message": f"Product '{prod_name}' archived from marketplace (order history preserved)."}), 200

    for t in ChatThread.query.filter_by(product_id=product.id).all():
        from models import ChatMessage
        ChatMessage.query.filter_by(thread_id=t.id).delete()
        db.session.delete(t)
    db.session.delete(product)
    db.session.commit()
    return jsonify({"message": f"Product '{prod_name}' has been deleted from the marketplace."}), 200


@catalog_bp.route("/api/products/<int:product_id>/boost", methods=["POST"])
@rate_limit(20, 900, "boost_product")
@token_required
@require_idempotency
def boost_product_ad(current_user, product_id):
    if not current_app.config.get("ENABLE_PAYMENTS", False):
        return jsonify({"error": "Ad boosts via wallet are disabled while online payments are turned off."}), 503
    if not current_user.seller_profile or not current_user.seller_profile.is_approved:
        return jsonify({"error": "Approved seller profile required to boost ads."}), 403

    product = Product.query.filter_by(id=product_id).with_for_update().first()
    if not product:
        return jsonify({"error": "Produce listing not found."}), 404
    if int(product.seller_id) != int(current_user.seller_profile.id):
        return jsonify({"error": "You can only boost listings in your own store."}), 403
    if not product.is_active:
        return jsonify({"error": "Only active in-stock listings can be boosted."}), 400

    data = request.get_json(silent=True) or {}
    tier = normalize_unicode(data.get("tier") or "").lower()
    tiers = {"24h": (1500, 24), "72h": (3500, 72), "7d": (7000, 168)}
    if tier not in tiers:
        return jsonify({"error": "Invalid boost tier. Choose 24h, 72h, or 7d."}), 400

    cost_pesewas, hours = tiers[tier]
    try:
        wallet = record_ad_boost_charge(
            current_user.id, product.id, product.name, tier, cost_pesewas, currency=product.currency or "GHS"
        )
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    now_utc = datetime.now(timezone.utc)
    existing_feat = product.featured_until
    if existing_feat and existing_feat.tzinfo is None:
        existing_feat = existing_feat.replace(tzinfo=timezone.utc)
    base_dt = existing_feat if (existing_feat and existing_feat > now_utc) else now_utc
    product.featured_until = base_dt + timedelta(hours=hours)
    db.session.commit()

    return jsonify({
        "message": f"'{product.name}' is now Featured for {tier}!",
        "product_id": product.id,
        "tier": tier,
        "cost_pesewas": cost_pesewas,
        "featured_until": format_utc_iso(product.featured_until),
        "wallet_balance_pesewas": int(wallet.balance_pesewas or 0),
        "wallet_balance_ghs": round(int(wallet.balance_pesewas or 0) / 100.0, 2),
    }), 200


@catalog_bp.route("/api/saved_items", methods=["GET"])
@token_required
def get_saved_items(current_user):
    query = (
        db.session.query(Product, SellerProfile, Category, SavedItem)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .join(Category, Product.category_id == Category.id)
        .join(SavedItem, Product.id == SavedItem.product_id)
        .filter(SavedItem.user_id == current_user.id, Product.is_active == True)
        .order_by(SavedItem.id.desc())
        .limit(100)
    )
    now_utc = datetime.now(timezone.utc)
    result = []
    for p, s, c, saved in query.all():
        deal_expired = False
        exp_at = p.discount_expires_at
        if exp_at and exp_at.tzinfo is None:
            exp_at = exp_at.replace(tzinfo=timezone.utc)
        if exp_at and exp_at <= now_utc:
            deal_expired = True
        if saved.saved_at_discount and (p.discount_price_pesewas is None or deal_expired):
            deal_expired = True
        active_disc = None if deal_expired else p.discount_price_pesewas
        gallery = get_product_gallery_urls(p)
        result.append({
            "id": p.id,
            "seller_id": s.id,
            "seller_user_id": s.user_id,
            "seller": s.business_name,
            "seller_type": s.seller_type.value if hasattr(s.seller_type, "value") else str(s.seller_type),
            "is_verified": s.is_verified,
            "region": s.region,
            "category": c.name,
            "name": p.name,
            "description": p.description,
            "price_pesewas": p.price_pesewas,
            "price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
            "original_price_pesewas": p.price_pesewas,
            "original_price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
            "discount_price_pesewas": active_disc,
            "discount_price_ghs": round(active_disc / 100, 2) if active_disc else None,
            "discount_expires_at": format_utc_iso(exp_at),
            "deal_expired": deal_expired,
            "weight_grams": p.weight_grams,
            "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
            "image_filename": p.image_filename,
            "image_url": gallery[0] if gallery else resolve_media_url(p.image_filename),
            "gallery_urls": gallery,
            "stock_quantity": int(p.stock_quantity or 0),
            "unit_label": p.unit_label or "units",
            "logistics": p.logistics_type.value if hasattr(p.logistics_type, "value") else str(p.logistics_type),
            "is_saved": True,
        })
    return jsonify(result), 200


@catalog_bp.route("/api/saved_items/count", methods=["GET"])
@token_required
def get_saved_items_count(current_user):
    return jsonify({"count": SavedItem.query.filter_by(user_id=current_user.id).count()}), 200


@catalog_bp.route("/api/saved_items", methods=["POST"])
@token_required
def toggle_saved_item(current_user):
    data = request.get_json(silent=True) or {}
    try:
        product_id = int(data.get("product_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid product_id required"}), 400
    existing = SavedItem.query.filter_by(user_id=current_user.id, product_id=product_id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
        count = SavedItem.query.filter_by(user_id=current_user.id).count()
        return jsonify({"message": "Product unsaved", "is_saved": False, "count": count}), 200

    product = db.session.get(Product, product_id)
    if not product:
        return jsonify({"error": "Product not found"}), 404
    now_utc = datetime.now(timezone.utc)
    exp = product.discount_expires_at
    if exp and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    has_deal = bool(product.discount_price_pesewas and (not exp or exp > now_utc))
    db.session.add(SavedItem(user_id=current_user.id, product_id=product_id, saved_at_discount=has_deal))
    db.session.commit()
    count = SavedItem.query.filter_by(user_id=current_user.id).count()
    return jsonify({"message": "Product saved", "is_saved": True, "count": count}), 201


@catalog_bp.route("/api/sellers/<int:seller_id>", methods=["GET"])
def get_seller(seller_id):
    from models import Order

    seller = SellerProfile.query.get_or_404(seller_id)
    current_user = get_current_user_optional()
    blocked_by_me, blocked_by_partner = (False, False)
    if current_user and int(current_user.id) != int(seller.user_id):
        blocked_by_me, blocked_by_partner = get_block_status(current_user.id, seller.user_id)
    seller_pic = resolve_user_avatar(seller.user, seller)
    products = Product.query.filter_by(seller_id=seller_id, is_active=True).order_by(Product.id.desc()).limit(100).all()

    seller_reviews = Review.query.filter_by(reviewee_id=seller.user_id).order_by(Review.id.desc()).limit(100).all()
    reviewer_ids = list({r.reviewer_id for r in seller_reviews if r.reviewer_id})
    rev_order_ids = list({r.order_id for r in seller_reviews if r.order_id})
    reviewers_map = {u.id: u for u in User.query.filter(User.id.in_(reviewer_ids)).all()} if reviewer_ids else {}
    orders_map = {o.id: o for o in Order.query.filter(Order.id.in_(rev_order_ids)).all()} if rev_order_ids else {}
    ord_prod_ids = list({o.product_id for o in orders_map.values() if o.product_id})
    ord_prods_map = {p.id: p for p in Product.query.filter(Product.id.in_(ord_prod_ids)).all()} if ord_prod_ids else {}

    review_ids = [r.id for r in seller_reviews]
    raw_comments = (
        ReviewComment.query.filter(ReviewComment.review_id.in_(review_ids)).order_by(ReviewComment.id.asc()).all()
        if review_ids
        else []
    )
    comment_author_ids = list({c.author_id for c in raw_comments if c.author_id})
    comment_authors_map = {u.id: u for u in User.query.filter(User.id.in_(comment_author_ids)).all()} if comment_author_ids else {}
    comments_by_review = {}
    for c in raw_comments:
        au = comment_authors_map.get(c.author_id)
        is_seller_author = int(c.author_id) == int(seller.user_id)
        comments_by_review.setdefault(c.review_id, []).append({
            "id": c.id,
            "author_id": c.author_id,
            "author_name": (seller.business_name if is_seller_author else ((au.full_name or "Verified Buyer") if au else "Verified Buyer")),
            "author_role": "Seller" if is_seller_author else "Verified Buyer",
            "body": c.body,
            "created_at": format_utc_iso(c.created_at),
        })

    from routes.helpers import format_order_code
    breakdown = {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0}
    review_items = []
    for r in seller_reviews:
        r_score = max(1, min(5, int(r.rating or 5)))
        breakdown[str(r_score)] += 1
        ru = reviewers_map.get(r.reviewer_id)
        ro = orders_map.get(r.order_id)
        rp = ord_prods_map.get(ro.product_id) if ro else None
        review_items.append({
            "id": r.id,
            "reviewer_id": r.reviewer_id,
            "reviewee_id": r.reviewee_id,
            "order_code": format_order_code(r.order_id),
            "product_name": rp.name if rp else "Produce Order",
            "reviewer_name": (ru.full_name or "Verified Buyer") if ru else "Verified Buyer",
            "rating": r_score,
            "comment": r.comment or "",
            "created_at": format_utc_iso(r.created_at),
            "comments": comments_by_review.get(r.id, []),
        })

    review_count = len(review_items)
    avg_rating = round(sum(r["rating"] for r in review_items) / review_count, 1) if review_count else None
    return jsonify({
        "id": seller.id,
        "user_id": seller.user_id,
        "business_name": seller.business_name,
        "is_verified": seller.is_verified,
        "profile_picture": seller_pic,
        "profile_picture_url": resolve_media_url(seller_pic),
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
                "discount_expires_at": format_utc_iso(p.discount_expires_at),
                "weight_grams": p.weight_grams,
                "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
                "image_filename": p.image_filename,
                "image_url": (get_product_gallery_urls(p)[0] if get_product_gallery_urls(p) else resolve_media_url(p.image_filename)),
                "gallery_urls": get_product_gallery_urls(p),
                "stock_quantity": int(p.stock_quantity or 0),
                "unit_label": p.unit_label or "units",
                "allow_cod": bool(p.allow_cod),
                "logistics": p.logistics_type.value,
            }
            for p in products
        ],
    }), 200


@catalog_bp.route("/api/users/<int:user_id>/public-profile", methods=["GET"])
@token_required
def get_public_user_profile(current_user, user_id):
    u = User.query.get_or_404(user_id)
    if u.is_deleted or not u.is_active:
        return jsonify({"error": "User not found."}), 404
    sp = u.seller_profile
    pic = resolve_user_avatar(u, sp)
    avg_rating = None
    review_count = 0
    if sp:
        agg = db.session.query(db.func.avg(Review.rating), db.func.count(Review.id)).filter(Review.reviewee_id == u.id).first()
        if agg and agg[1]:
            review_count = int(agg[1])
            avg_rating = round(float(agg[0]), 1)
    # Intentionally omit `role` so callers cannot enumerate Admin user IDs
    return jsonify({
        "id": u.id,
        "full_name": u.full_name or "KFarmer Member",
        "region": (sp.region if sp and sp.region else u.region) or "Ghana",
        "profile_picture_url": resolve_media_url(pic),
        "is_seller": sp is not None,
        "seller_id": sp.id if sp else None,
        "business_name": sp.business_name if sp else None,
        "is_verified": bool(sp and sp.is_verified),
        "avg_rating": avg_rating,
        "review_count": review_count,
        "joined_at": format_utc_iso(u.created_at),
    }), 200


@catalog_bp.route("/api/products/<int:product_id>/buyers", methods=["GET"])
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
        .limit(100)
        .all()
    )
    seen = set()
    ordered = []
    for t in threads:
        if t.buyer_id and int(t.buyer_id) != int(current_user.id) and int(t.buyer_id) not in seen:
            seen.add(int(t.buyer_id))
            ordered.append((int(t.buyer_id), t.id, t.updated_at))

    buyer_ids = [item[0] for item in ordered]
    users_map = {u.id: u for u in User.query.filter(User.id.in_(buyer_ids)).all()} if buyer_ids else {}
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
            "last_active": format_utc_iso(upd),
        })

    return jsonify({
        "product_id": product.id,
        "product_name": product.name,
        "is_active": bool(product.is_active),
        "buyers": buyers_out,
    }), 200
