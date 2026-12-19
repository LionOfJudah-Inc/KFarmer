from datetime import datetime, timedelta, timezone
import os
import urllib.parse

from flask import Blueprint, jsonify, request

from ledger import get_or_create_wallet
from models import (
    BuyerRequest,
    BuyerRequestQuote,
    Category,
    ChatThread,
    FlagTarget,
    MarketPriceAlert,
    ModerationFlag,
    Order,
    OrderStatus,
    Product,
    PushSubscription,
    SavedItem,
    SavedSearchAlert,
    SellerProfile,
    User,
    UserRole,
    db,
)
from routes.helpers import is_product_featured, notify_user_from_admin
from webpush import (
    get_configured_vapid_public_key,
    is_web_push_configured,
    send_web_push_to_user,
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
)
from taxonomy import GHANA_REGIONS, is_indexable_commodity, normalize_region, validate_taxonomy

market_bp = Blueprint("market", __name__)


@market_bp.route("/api/rfq", methods=["GET"])
def list_buyer_requests():
    opt_user = get_current_user_optional()
    status_filter = normalize_unicode(request.args.get("status") or "open").lower()
    region_filter = normalize_unicode(request.args.get("region") or "")
    q_filter = normalize_unicode(request.args.get("q") or "")

    query = BuyerRequest.query
    if status_filter and status_filter != "all":
        query = query.filter(BuyerRequest.status == status_filter)
    if region_filter:
        query = query.filter(BuyerRequest.region.ilike(f"%{region_filter}%"))
    if q_filter:
        query = query.filter((BuyerRequest.crop_name.ilike(f"%{q_filter}%")) | (BuyerRequest.notes.ilike(f"%{q_filter}%")))

    page = paginate_keyset(query, BuyerRequest.id, request.args.get("cursor_id"), request.args.get("limit", 40))
    rfqs = page.items
    buyer_ids = list({r.buyer_id for r in rfqs})
    cat_ids = list({r.category_id for r in rfqs if r.category_id})
    rfq_ids = [r.id for r in rfqs]

    buyers_map = {u.id: u for u in User.query.filter(User.id.in_(buyer_ids)).all()} if buyer_ids else {}
    cats_map = {c.id: c.name for c in Category.query.filter(Category.id.in_(cat_ids)).all()} if cat_ids else {}
    all_quotes = (
        BuyerRequestQuote.query.filter(BuyerRequestQuote.request_id.in_(rfq_ids))
        .order_by(BuyerRequestQuote.id.desc())
        .all()
        if rfq_ids
        else []
    )
    quote_seller_ids = list({qt.seller_id for qt in all_quotes})
    sellers_map = {s.id: s for s in SellerProfile.query.filter(SellerProfile.id.in_(quote_seller_ids)).all()} if quote_seller_ids else {}
    quotes_by_req = {}
    for qt in all_quotes:
        quotes_by_req.setdefault(qt.request_id, []).append(qt)

    cur_uid = int(opt_user.id) if opt_user else None
    cur_seller_id = int(opt_user.seller_profile.id) if (opt_user and opt_user.seller_profile) else None
    is_admin = bool(opt_user and opt_user.role == UserRole.ADMIN)

    out = []
    for r in rfqs:
        buyer_u = buyers_map.get(r.buyer_id)
        is_owner = bool(cur_uid and int(r.buyer_id) == cur_uid)
        req_quotes = quotes_by_req.get(r.id, [])
        visible_quotes = []
        for qt in req_quotes:
            if not (is_owner or is_admin or (cur_seller_id and int(qt.seller_id) == cur_seller_id)):
                continue
            sp = sellers_map.get(qt.seller_id)
            visible_quotes.append({
                "id": qt.id,
                "request_id": qt.request_id,
                "seller_id": qt.seller_id,
                "seller_name": sp.business_name if sp else "Market Seller",
                "seller_region": sp.region if sp else "Ghana",
                "is_verified": bool(sp and sp.is_verified),
                "price_pesewas": int(qt.price_pesewas or 0),
                "price_ghs": round(int(qt.price_pesewas or 0) / 100.0, 2),
                "delivery_note": qt.delivery_note,
                "status": qt.status,
                "created_at": format_utc_iso(qt.created_at),
            })

        buyer_name = (buyer_u.full_name or "Verified Buyer") if buyer_u else "Verified Buyer"
        out.append({
            "id": r.id,
            "buyer_id": r.buyer_id,
            "buyer_name": buyer_name,
            "category_id": r.category_id,
            "category_name": cats_map.get(r.category_id, "Wholesale Produce"),
            "crop_name": r.crop_name,
            "commodity": r.commodity,
            "variety": r.variety,
            "quantity_needed": int(r.quantity_needed or 1),
            "unit_label": r.unit_label or "bags",
            "target_price_pesewas": r.target_price_pesewas,
            "target_price_ghs": round(r.target_price_pesewas / 100.0, 2) if r.target_price_pesewas else None,
            "region": r.region,
            "delivery_deadline": r.delivery_deadline,
            "notes": r.notes,
            "status": r.status,
            "is_owner": is_owner,
            "quote_count": len(req_quotes),
            "quotes": visible_quotes,
            "created_at": format_utc_iso(r.created_at),
        })

    return jsonify({"rfqs": out, "next_cursor": page.next_cursor, "has_more": page.has_more}), 200


@market_bp.route("/api/rfq", methods=["POST"])
@rate_limit(15, 900, "create_rfq")
@token_required
@require_idempotency
def create_buyer_request(current_user):
    data = request.get_json(silent=True) or {}
    crop_name = normalize_unicode(data.get("crop_name") or "")[:120]
    raw_region = normalize_unicode(data.get("region") or "")[:100]
    region = normalize_region(raw_region)
    unit_label = normalize_unicode(data.get("unit_label") or "bags")[:30] or "bags"
    delivery_deadline = normalize_unicode(data.get("delivery_deadline") or "")[:50] or None
    notes = normalize_unicode(data.get("notes") or "") or None

    if not crop_name and not data.get("commodity"):
        return jsonify({"error": "Crop or commodity selection is required."}), 400
    if not region:
        return jsonify({"error": f"Please select a valid Ghana region ({', '.join(GHANA_REGIONS[:4])}, ...)."}), 400
    try:
        quantity_needed = int(data.get("quantity_needed", 1))
    except Exception:
        return jsonify({"error": "Invalid quantity."}), 400
    if quantity_needed < 1:
        return jsonify({"error": "Quantity needed must be at least 1."}), 400

    target_pesewas = None
    if data.get("target_price_pesewas") not in (None, "") or data.get("target_price_ghs") not in (None, ""):
        try:
            target_pesewas = parse_money_pesewas(
                ghs=data.get("target_price_ghs"), pesewas=data.get("target_price_pesewas"), allow_zero=False
            )
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    cat_id, cat_obj = None, None
    if data.get("category_id"):
        try:
            cat_id = int(data["category_id"])
            cat_obj = db.session.get(Category, cat_id)
            if not cat_obj:
                cat_id = None
        except Exception:
            cat_id = None

    comm_norm, var_norm = None, None
    if data.get("commodity") and str(data.get("commodity")).strip():
        if not cat_obj:
            return jsonify({"error": "Valid category is required when selecting a commodity."}), 400
        comm_norm, var_norm, unit_norm, tax_err = validate_taxonomy(
            cat_obj.name, data.get("commodity"), data.get("variety"), unit_label
        )
        if tax_err:
            return jsonify({"error": tax_err}), 400
        unit_label = unit_norm[:30]
        if not crop_name:
            crop_name = f"{comm_norm} ({var_norm})" if var_norm and var_norm != "Standard" else comm_norm

    rfq = BuyerRequest(
        buyer_id=current_user.id,
        category_id=cat_id,
        crop_name=crop_name,
        commodity=comm_norm,
        variety=var_norm,
        quantity_needed=quantity_needed,
        unit_label=unit_label,
        target_price_pesewas=target_pesewas,
        region=region,
        delivery_deadline=delivery_deadline,
        notes=notes,
        status="open",
    )
    db.session.add(rfq)
    db.session.commit()
    return jsonify({"message": "Bulk purchase request published!", "rfq_id": rfq.id}), 201


@market_bp.route("/api/rfq/<int:rfq_id>/quotes", methods=["POST"])
@rate_limit(20, 900, "rfq_quote")
@token_required
@require_idempotency
def submit_rfq_quote(current_user, rfq_id):
    if not current_user.seller_profile or not current_user.seller_profile.is_approved:
        return jsonify({"error": "Only approved sellers can submit wholesale quotes."}), 403
    rfq = BuyerRequest.query.get_or_404(rfq_id)
    if int(rfq.buyer_id) == int(current_user.id):
        return jsonify({"error": "You cannot submit a quote on your own request."}), 400
    if rfq.status != "open":
        return jsonify({"error": f"This request is already {rfq.status}."}), 409

    data = request.get_json(silent=True) or {}
    try:
        price_pesewas = parse_money_pesewas(
            ghs=data.get("price_ghs"), pesewas=data.get("price_pesewas"), allow_zero=False
        )
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    delivery_note = normalize_unicode(data.get("delivery_note") or "") or None
    quote = BuyerRequestQuote(
        request_id=rfq.id,
        seller_id=current_user.seller_profile.id,
        price_pesewas=price_pesewas,
        delivery_note=delivery_note,
        status="pending",
    )
    db.session.add(quote)
    db.session.commit()

    buyer_user = db.session.get(User, rfq.buyer_id)
    if buyer_user:
        notify_user_from_admin(
            buyer_user,
            f"New Quote for {rfq.crop_name}",
            f"{current_user.seller_profile.business_name} quoted GH₵ {price_pesewas / 100.0:.2f} "
            f"on your bulk request ({rfq.quantity_needed} {rfq.unit_label}).",
        )
    return jsonify({"message": "Quote submitted to buyer!", "quote_id": quote.id}), 201


@market_bp.route("/api/rfq/<int:rfq_id>/quotes/<int:quote_id>/accept", methods=["POST"])
@token_required
@require_idempotency
def accept_rfq_quote(current_user, rfq_id, quote_id):
    rfq = BuyerRequest.query.filter_by(id=rfq_id).with_for_update().first()
    if not rfq:
        return jsonify({"error": "Request not found."}), 404
    if int(rfq.buyer_id) != int(current_user.id):
        return jsonify({"error": "Only the request owner can accept a quote."}), 403
    if rfq.status != "open":
        return jsonify({"error": f"Request is already {rfq.status}."}), 409

    quote = BuyerRequestQuote.query.filter_by(id=quote_id, request_id=rfq.id).with_for_update().first()
    if not quote:
        return jsonify({"error": "Quote not found for this request."}), 404
    quote.status = "accepted"
    BuyerRequestQuote.query.filter(
        BuyerRequestQuote.request_id == rfq.id, BuyerRequestQuote.id != quote.id
    ).update({"status": "declined"}, synchronize_session=False)
    rfq.status = "fulfilled"
    db.session.commit()

    seller_prof = db.session.get(SellerProfile, quote.seller_id)
    if seller_prof:
        seller_user = db.session.get(User, seller_prof.user_id)
        if seller_user:
            notify_user_from_admin(
                seller_user,
                f"Bulk Quote Accepted: {rfq.crop_name}",
                f"A buyer accepted your quote of GH₵ {int(quote.price_pesewas or 0) / 100.0:.2f} "
                f"for {rfq.quantity_needed} {rfq.unit_label} ({rfq.region}).",
            )
    return jsonify({
        "message": "Quote accepted and bulk request marked fulfilled!",
        "rfq_id": rfq.id,
        "accepted_quote_id": quote.id,
    }), 200


def _aggregate_price_buckets(buckets_dict, include_region=True):
    rows = []
    for b in buckets_dict.values():
        seller_avgs = []
        all_raw_prices = []
        for s_prices in b["seller_prices"].values():
            if s_prices:
                seller_avgs.append(sum(s_prices) // len(s_prices))
                all_raw_prices.extend(s_prices)
        if not seller_avgs:
            continue
        sorted_avgs = sorted(seller_avgs)
        n = len(sorted_avgs)
        mid = n // 2
        median_val = sorted_avgs[mid] if n % 2 == 1 else (sorted_avgs[mid - 1] + sorted_avgs[mid]) // 2

        if n >= 4 and median_val > 0:
            filtered = [v for v in sorted_avgs if (3 * median_val) <= (10 * v) <= (30 * median_val)]
            use_vals = filtered if filtered else sorted_avgs
        else:
            use_vals = sorted_avgs

        avg_p = sum(use_vals) // len(use_vals)
        min_p = min(use_vals)
        max_p = max(use_vals)
        item = {
            "category_id": b["category_id"],
            "category_name": b["category_name"],
            "commodity": b["commodity"],
            "variety": b["variety"],
            "unit_label": b["unit_label"],
            "seller_count": len(b["seller_prices"]),
            "listing_count": len(all_raw_prices),
            "min_price_pesewas": min_p,
            "avg_price_pesewas": avg_p,
            "median_price_pesewas": median_val,
            "max_price_pesewas": max_p,
            "min_price_ghs": round(min_p / 100.0, 2),
            "avg_price_ghs": round(avg_p / 100.0, 2),
            "median_price_ghs": round(median_val / 100.0, 2),
            "max_price_ghs": round(max_p / 100.0, 2),
            "total_stock": b["total_stock"],
            "confidence": "strong" if len(b["seller_prices"]) >= 3 else "early",
        }
        if include_region:
            item["region"] = b["region"]
        rows.append(item)
    return rows


@market_bp.route("/api/market/price-index", methods=["GET"])
def get_market_price_index():
    region_filter = normalize_unicode(request.args.get("region") or "")
    region_canon = normalize_region(region_filter) if region_filter else None
    cat_filter = (request.args.get("category_id") or "").strip()
    commodity_filter = normalize_unicode(request.args.get("commodity") or "")
    variety_filter = normalize_unicode(request.args.get("variety") or "")

    now_utc = datetime.now(timezone.utc)
    cutoff_utc = now_utc - timedelta(days=30)
    flagged_prod_ids = {
        r[0]
        for r in db.session.query(ModerationFlag.target_id)
        .filter(ModerationFlag.target_type == FlagTarget.PRODUCT, ModerationFlag.is_resolved == False)
        .all()
    }
    query = (
        db.session.query(Product, Category, SellerProfile, User)
        .join(Category, Product.category_id == Category.id)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .join(User, SellerProfile.user_id == User.id)
        .filter(
            Product.is_active == True,
            Product.stock_quantity > 0,
            Product.created_at >= cutoff_utc,
            SellerProfile.is_approved == True,
            User.is_active == True,
            User.is_deleted == False,
        )
    )
    if cat_filter and cat_filter.isdigit():
        query = query.filter(Product.category_id == int(cat_filter))

    reg_buckets, nat_buckets = {}, {}
    total_listings = 0
    categories_seen, regions_seen, commodities_seen = set(), set(), set()

    for p, c, s, u in query.limit(1000).all():
        if p.id in flagged_prod_ids:
            continue
        comm, var = p.commodity, p.variety or "Standard"
        if not is_indexable_commodity(comm, var):
            continue
        if commodity_filter and commodity_filter.lower() != comm.lower():
            continue
        if variety_filter and variety_filter.lower() != var.lower():
            continue
        unit_lbl = (p.unit_label or "Units").strip()
        raw_reg = s.region or u.region or ""
        reg_name = normalize_region(raw_reg) or (raw_reg.strip() or "All Regions")
        reg_price = int(p.price_pesewas or 0)
        if reg_price <= 0:
            continue

        nat_key = (c.id, c.name, comm, var, unit_lbl)
        nb = nat_buckets.setdefault(nat_key, {
            "category_id": c.id, "category_name": c.name, "commodity": comm, "variety": var,
            "unit_label": unit_lbl, "seller_prices": {}, "total_stock": 0,
        })
        nb["seller_prices"].setdefault(s.id, []).append(reg_price)
        nb["total_stock"] += int(p.stock_quantity or 0)

        if region_filter:
            cmp_target = (region_canon or region_filter).lower()
            if cmp_target not in reg_name.lower():
                continue

        reg_key = (c.id, c.name, comm, var, unit_lbl, reg_name)
        rb = reg_buckets.setdefault(reg_key, {
            "category_id": c.id, "category_name": c.name, "commodity": comm, "variety": var,
            "unit_label": unit_lbl, "region": reg_name, "seller_prices": {}, "total_stock": 0,
        })
        rb["seller_prices"].setdefault(s.id, []).append(reg_price)
        rb["total_stock"] += int(p.stock_quantity or 0)

        total_listings += 1
        categories_seen.add(c.id)
        regions_seen.add(reg_name)
        commodities_seen.add((comm, var))

    rows = _aggregate_price_buckets(reg_buckets, include_region=True)
    rows.sort(key=lambda r: (r["commodity"], r["variety"], r["region"], r["unit_label"]))
    nat_rows = _aggregate_price_buckets(nat_buckets, include_region=False)
    nat_rows.sort(key=lambda r: (r["commodity"], r["variety"], r["unit_label"]))

    return jsonify({
        "rows": rows,
        "national_benchmarks": nat_rows,
        "summary": {
            "total_listings": total_listings,
            "categories_tracked": len(categories_seen),
            "commodities_tracked": len(commodities_seen),
            "regions_tracked": len(regions_seen),
        },
    }), 200


@market_bp.route("/api/price-movements", methods=["GET"])
def list_price_movements():
    opt_user = get_current_user_optional()
    region_filter = normalize_unicode(request.args.get("region") or "")
    region_canon = normalize_region(region_filter) if region_filter else None
    direction_filter = normalize_unicode(request.args.get("direction") or "").lower()
    commodity_filter = normalize_unicode(request.args.get("commodity") or "")
    variety_filter = normalize_unicode(request.args.get("variety") or "")

    now_utc = datetime.now(timezone.utc)
    q = MarketPriceAlert.query.filter(
        MarketPriceAlert.status == "approved",
        db.or_(MarketPriceAlert.expires_at.is_(None), MarketPriceAlert.expires_at > now_utc),
    )
    if direction_filter in ("drop", "increment"):
        q = q.filter(MarketPriceAlert.direction == direction_filter)
    if region_filter:
        q = q.filter(MarketPriceAlert.region.ilike(f"%{region_canon or region_filter}%"))
    if commodity_filter:
        q = q.filter(db.func.lower(MarketPriceAlert.commodity) == commodity_filter.lower())
    if variety_filter:
        q = q.filter(db.func.lower(MarketPriceAlert.variety) == variety_filter.lower())

    page = paginate_keyset(q, MarketPriceAlert.id, request.args.get("cursor_id"), request.args.get("limit", 40))
    alerts = page.items
    submitter_ids = list({a.submitted_by_id for a in alerts})
    cat_ids = list({a.category_id for a in alerts})
    users_map = {u.id: u for u in User.query.filter(User.id.in_(submitter_ids)).all()} if submitter_ids else {}
    cats_map = {c.id: c.name for c in Category.query.filter(Category.id.in_(cat_ids)).all()} if cat_ids else {}

    approved_out = []
    for a in alerts:
        u = users_map.get(a.submitted_by_id)
        approved_out.append({
            "id": a.id,
            "submitted_by_name": (u.full_name or "Market Reporter") if u else "Market Reporter",
            "submitter_role": a.submitter_role,
            "category_id": a.category_id,
            "category_name": cats_map.get(a.category_id, "Produce"),
            "commodity": a.commodity,
            "variety": a.variety,
            "unit_label": a.unit_label,
            "region": a.region,
            "direction": a.direction,
            "previous_price_pesewas": int(a.previous_price_pesewas),
            "new_price_pesewas": int(a.new_price_pesewas),
            "previous_price_ghs": round(int(a.previous_price_pesewas) / 100.0, 2),
            "new_price_ghs": round(int(a.new_price_pesewas) / 100.0, 2),
            "percent_change": round(int(a.percent_change_bps) / 10.0, 1),
            "market_note": a.market_note,
            "status": a.status,
            "broadcast_ticker": bool(a.broadcast_announcement_id),
            "reviewed_at": format_utc_iso(a.reviewed_at),
            "created_at": format_utc_iso(a.created_at),
        })

    my_submissions = []
    if opt_user:
        mine = (
            MarketPriceAlert.query.filter_by(submitted_by_id=opt_user.id)
            .order_by(MarketPriceAlert.id.desc())
            .limit(20)
            .all()
        )
        for m in mine:
            my_submissions.append({
                "id": m.id,
                "commodity": m.commodity,
                "variety": m.variety,
                "unit_label": m.unit_label,
                "region": m.region,
                "direction": m.direction,
                "previous_price_ghs": round(int(m.previous_price_pesewas) / 100.0, 2),
                "new_price_ghs": round(int(m.new_price_pesewas) / 100.0, 2),
                "percent_change": round(int(m.percent_change_bps) / 10.0, 1),
                "status": m.status,
                "admin_note": m.admin_note,
                "created_at": format_utc_iso(m.created_at),
            })

    return jsonify({
        "movements": approved_out,
        "my_submissions": my_submissions,
        "next_cursor": page.next_cursor,
        "has_more": page.has_more,
    }), 200


@market_bp.route("/api/price-movements", methods=["POST"])
@rate_limit(15, 86400, "price_move")
@token_required
@require_idempotency
def submit_price_movement(current_user):
    data = request.get_json(silent=True) or {}
    region = normalize_region(normalize_unicode(data.get("region") or ""))
    if not region:
        return jsonify({"error": "Please select one of Ghana's 16 regions."}), 400
    try:
        cat_id = int(data.get("category_id"))
    except Exception:
        return jsonify({"error": "Valid category is required."}), 400
    cat_obj = db.session.get(Category, cat_id)
    if not cat_obj:
        return jsonify({"error": "Category not found."}), 404

    comm_norm, var_norm, unit_norm, tax_err = validate_taxonomy(
        cat_obj.name, data.get("commodity"), data.get("variety"), data.get("unit_label"), require_indexable=True
    )
    if tax_err:
        return jsonify({"error": tax_err}), 400

    direction = normalize_unicode(data.get("direction") or "").lower()
    if direction not in ("drop", "increment"):
        return jsonify({"error": "Direction must be 'drop' or 'increment'."}), 400

    try:
        prev_p = parse_money_pesewas(ghs=data.get("previous_price_ghs"), pesewas=data.get("previous_price_pesewas"))
        new_p = parse_money_pesewas(ghs=data.get("new_price_ghs"), pesewas=data.get("new_price_pesewas"))
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    if direction == "drop" and new_p >= prev_p:
        return jsonify({"error": "For a Price Drop, the new price must be lower than the previous price."}), 400
    if direction == "increment" and new_p <= prev_p:
        return jsonify({"error": "For a Price Increment, the new price must be higher than the previous price."}), 400

    # Store tenths of a percent as exact integer (e.g. -125 = -12.5%)
    pct_tenths = int(round(((new_p - prev_p) * 1000) / prev_p))
    market_note = normalize_unicode(data.get("market_note") or "")[:255] or None
    submitter_role = "seller" if (current_user.seller_profile and current_user.seller_profile.is_approved) else "buyer"

    alert = MarketPriceAlert(
        submitted_by_id=current_user.id,
        submitter_role=submitter_role,
        category_id=cat_obj.id,
        commodity=comm_norm,
        variety=var_norm,
        unit_label=unit_norm,
        region=region,
        direction=direction,
        previous_price_pesewas=prev_p,
        new_price_pesewas=new_p,
        percent_change_bps=pct_tenths,
        market_note=market_note,
        status="pending",
    )
    db.session.add(alert)
    db.session.commit()
    return jsonify({
        "message": "Price report submitted and awaiting Admin approval before going live.",
        "alert_id": alert.id,
        "status": alert.status,
    }), 201


@market_bp.route("/api/alerts", methods=["GET"])
@token_required
def list_saved_alerts(current_user):
    alerts = (
        SavedSearchAlert.query.filter_by(user_id=current_user.id, is_active=True)
        .order_by(SavedSearchAlert.id.desc())
        .limit(50)
        .all()
    )
    return jsonify({
        "alerts": [
            {
                "id": a.id,
                "query_text": a.query_text,
                "region": a.region,
                "max_price_pesewas": a.max_price_pesewas,
                "max_price_ghs": round(a.max_price_pesewas / 100.0, 2) if a.max_price_pesewas else None,
                "is_active": a.is_active,
                "created_at": format_utc_iso(a.created_at),
            }
            for a in alerts
        ]
    }), 200


@market_bp.route("/api/alerts", methods=["POST"])
@rate_limit(20, 900, "create_alert")
@token_required
@require_idempotency
def create_saved_alert(current_user):
    data = request.get_json(silent=True) or {}
    query_text = normalize_unicode(data.get("query_text") or "")[:120]
    region = normalize_unicode(data.get("region") or "")[:100] or None
    if not query_text:
        return jsonify({"error": "Keyword or produce name is required for an alert."}), 400

    max_price_pesewas = None
    if data.get("max_price_pesewas") not in (None, "") or data.get("max_price_ghs") not in (None, ""):
        try:
            max_price_pesewas = parse_money_pesewas(
                ghs=data.get("max_price_ghs"), pesewas=data.get("max_price_pesewas"), allow_zero=False
            )
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    alert = SavedSearchAlert(
        user_id=current_user.id,
        query_text=query_text,
        region=region,
        max_price_pesewas=max_price_pesewas,
        is_active=True,
    )
    db.session.add(alert)
    db.session.commit()
    return jsonify({"message": f"Price alert saved for '{query_text}'.", "alert_id": alert.id}), 201


@market_bp.route("/api/alerts/<int:alert_id>", methods=["DELETE"])
@token_required
def delete_saved_alert(current_user, alert_id):
    alert = SavedSearchAlert.query.get_or_404(alert_id)
    if int(alert.user_id) != int(current_user.id):
        return jsonify({"error": "Unauthorized"}), 403
    db.session.delete(alert)
    db.session.commit()
    return jsonify({"message": "Alert removed."}), 200


@market_bp.route("/api/seller/analytics", methods=["GET"])
@token_required
def get_seller_analytics(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "Seller profile required for analytics."}), 403
    seller_prof = current_user.seller_profile
    now_utc = datetime.now(timezone.utc)
    products = Product.query.filter_by(seller_id=seller_prof.id).order_by(Product.id.desc()).limit(200).all()
    product_ids = [p.id for p in products]
    saves_map = {}
    if product_ids:
        for pid, cnt in (
            db.session.query(SavedItem.product_id, db.func.count(SavedItem.id))
            .filter(SavedItem.product_id.in_(product_ids))
            .group_by(SavedItem.product_id)
            .all()
        ):
            saves_map[pid] = int(cnt)

    orders = Order.query.filter_by(seller_id=seller_prof.id).order_by(Order.id.desc()).limit(500).all()
    orders_per_prod = {}
    buyer_ids = list({o.buyer_id for o in orders})
    buyers_map = {u.id: u for u in User.query.filter(User.id.in_(buyer_ids)).all()} if buyer_ids else {}
    region_counts = {}
    gross_revenue, escrow_pending, completed_orders = 0, 0, 0

    for o in orders:
        orders_per_prod[o.product_id] = orders_per_prod.get(o.product_id, 0) + 1
        bu = buyers_map.get(o.buyer_id)
        if bu and bu.region:
            reg = bu.region.strip()
            region_counts[reg] = region_counts.get(reg, 0) + 1
        tot = int(o.total_pesewas or 0)
        if o.status == OrderStatus.COMPLETED:
            completed_orders += 1
            gross_revenue += tot
        if o.payment_status == "escrow_held":
            escrow_pending += tot

    total_views = sum(int(p.view_count or 0) for p in products)
    total_orders = len(orders)
    wallet = get_or_create_wallet(current_user.id, lock=False)
    db.session.commit()

    return jsonify({
        "total_views": total_views,
        "active_listings": sum(1 for p in products if p.is_active),
        "featured_listings": sum(1 for p in products if is_product_featured(p, now_utc)),
        "total_saves": sum(saves_map.values()),
        "total_chats": ChatThread.query.filter_by(seller_id=seller_prof.id).count(),
        "total_orders": total_orders,
        "completed_orders": completed_orders,
        "conversion_rate": round((total_orders / total_views) * 100.0, 1) if total_views > 0 else 0.0,
        "gross_revenue_pesewas": gross_revenue,
        "gross_revenue_ghs": round(gross_revenue / 100.0, 2),
        "escrow_pending_pesewas": escrow_pending,
        "escrow_pending_ghs": round(escrow_pending / 100.0, 2),
        "wallet_balance_pesewas": int(wallet.balance_pesewas or 0),
        "wallet_balance_ghs": round(int(wallet.balance_pesewas or 0) / 100.0, 2),
        "top_buyer_regions": [
            {"region": reg, "count": cnt}
            for reg, cnt in sorted(region_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
        ],
        "listings": [
            {
                "id": p.id,
                "name": p.name,
                "price_pesewas": p.price_pesewas,
                "price_ghs": round(int(p.price_pesewas or 0) / 100.0, 2),
                "stock_quantity": int(p.stock_quantity or 0),
                "unit_label": p.unit_label or "units",
                "view_count": int(p.view_count or 0),
                "saves": saves_map.get(p.id, 0),
                "orders": orders_per_prod.get(p.id, 0),
                "is_active": bool(p.is_active),
                "is_featured": is_product_featured(p, now_utc),
                "featured_until": format_utc_iso(p.featured_until),
            }
            for p in products
        ],
    }), 200


@market_bp.route("/api/push/public-key", methods=["GET"])
def get_push_public_key():
    key = get_configured_vapid_public_key()
    return jsonify({"public_key": key, "configured": bool(key)}), 200


@market_bp.route("/api/push/subscribe", methods=["POST"])
@token_required
def subscribe_web_push(current_user):
    data = request.get_json(silent=True) or {}
    endpoint = normalize_unicode(data.get("endpoint") or "")[:500]
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.netloc:
        return jsonify({"error": "Push subscription endpoint must be a valid HTTPS URL."}), 400
    keys = data.get("keys") or {}
    p256dh = normalize_unicode(keys.get("p256dh") or data.get("p256dh") or "")[:255] or None
    auth = normalize_unicode(keys.get("auth") or data.get("auth") or "")[:255] or None
    if not p256dh or not auth:
        return jsonify({"error": "Push encryption keys (p256dh and auth) are required."}), 400

    existing = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if existing:
        if int(existing.user_id) != int(current_user.id):
            return jsonify({"error": "Push endpoint belongs to another account."}), 403
        existing.p256dh = p256dh
        existing.auth = auth
        existing.is_active = True
    else:
        db.session.add(
            PushSubscription(
                user_id=current_user.id,
                endpoint=endpoint,
                p256dh=p256dh,
                auth=auth,
                is_active=True,
            )
        )
    db.session.commit()
    return jsonify({"message": "Push notification alerts enabled."}), 201


@market_bp.route("/api/push/test", methods=["POST"])
@rate_limit(10, 300, "push_test")
@token_required
def test_web_push(current_user):
    if not is_web_push_configured():
        return jsonify({"error": "Web Push VAPID keys are not configured on the server."}), 503
    active_sub = PushSubscription.query.filter_by(user_id=current_user.id, is_active=True).first()
    if not active_sub:
        return jsonify({"error": "No active push subscription found for this account."}), 400
    ok = send_web_push_to_user(
        current_user.id,
        "KFarmer Push Test",
        "Push notifications are active on this device!",
        url="/",
    )
    if not ok:
        return jsonify({"error": "Push delivery failed. Please re-enable push alerts."}), 502
    return jsonify({"message": "Test push notification sent."}), 200


@market_bp.route("/api/push/unsubscribe", methods=["POST"])
@token_required
def unsubscribe_web_push(current_user):
    data = request.get_json(silent=True) or {}
    endpoint = normalize_unicode(data.get("endpoint") or "")[:500]
    if endpoint:
        PushSubscription.query.filter_by(user_id=current_user.id, endpoint=endpoint).update(
            {"is_active": False}, synchronize_session=False
        )
    else:
        PushSubscription.query.filter_by(user_id=current_user.id, is_active=True).update(
            {"is_active": False}, synchronize_session=False
        )
    db.session.commit()
    return jsonify({"message": "Push notification alerts paused."}), 200
