from datetime import datetime, timezone
import hmac
import time
import uuid

from flask import Blueprint, current_app, jsonify, request

from crypto import decrypt_text, encrypt_text
from ledger import (
    get_or_create_wallet,
    record_escrow_hold_external,
    record_escrow_hold_from_wallet,
    record_escrow_refund,
    record_escrow_release,
    record_wallet_topup_confirmed,
    record_wallet_withdrawal,
)
from mailer import enqueue_outbox_event
from webpush import enqueue_web_push
from models import (
    ChatThread,
    Order,
    OrderDispute,
    OrderStatus,
    Product,
    Review,
    ReviewComment,
    SellerProfile,
    User,
    WalletTransaction,
    db,
)
from observability import logger
from payments import (
    compute_platform_fee,
    generate_delivery_code,
    get_payment_mode,
    get_platform_fee_bps,
    has_paystack_config,
    initialize_mobile_money_charge,
    is_sandbox_allowed,
    is_valid_payment_reference,
    verify_paystack_transaction,
    verify_paystack_webhook_signature,
)
from routes.catalog import _estimate_logistics_fee
from routes.helpers import format_order_code, notify_user_from_admin, resolve_order_by_ref
from security import (
    format_utc_iso,
    normalize_phone_e164,
    normalize_unicode,
    paginate_keyset,
    parse_money_pesewas,
    rate_limit,
    require_idempotency,
    token_required,
)

orders_bp = Blueprint("orders", __name__)


def _has_open_dispute(order_id):
    return OrderDispute.query.filter_by(order_id=order_id, status="open").first() is not None


def _approve_pending_payment_reference(
    reference, provider_label="sandbox", expected_user_id=None, paid_amount_pesewas=None, paid_currency=None
):
    """Confirm a pending wallet top-up or mobile money order with strict amount & currency verification."""
    ref = normalize_unicode(reference or "")
    if not is_valid_payment_reference(ref):
        raise ValueError("Invalid payment reference.")

    tx = WalletTransaction.query.filter_by(reference=ref, tx_type="TOP_UP_PENDING").with_for_update().first()
    if tx:
        if expected_user_id is not None and int(tx.user_id) != int(expected_user_id):
            raise PermissionError("Unauthorized payment reference.")
        if paid_amount_pesewas is not None and int(paid_amount_pesewas) != int(tx.amount_pesewas):
            raise ValueError("Payment amount mismatch.")
        if paid_currency and paid_currency.upper() != (tx.currency or "GHS").upper():
            raise ValueError("Payment currency mismatch.")

        phone_plain = decrypt_text(tx.phone_enc, aad=f"wtx:{tx.user_id}") if tx.phone_enc else None
        wallet, already = record_wallet_topup_confirmed(
            tx.user_id, tx.amount_pesewas, provider_label, tx.payment_channel, phone_plain, ref
        )
        db.session.commit()
        return {
            "kind": "topup",
            "already_processed": already,
            "reference": ref,
            "balance_pesewas": int(wallet.balance_pesewas or 0),
            "balance_ghs": round(int(wallet.balance_pesewas or 0) / 100.0, 2),
        }

    order = Order.query.filter_by(payment_reference=ref).with_for_update().first()
    if not order:
        raise LookupError("Payment reference not found.")
    if expected_user_id is not None and int(order.buyer_id) != int(expected_user_id):
        raise PermissionError("Unauthorized order payment reference.")

    order_code = format_order_code(order.id)
    if order.payment_status in ("escrow_held", "released"):
        return {
            "kind": "order",
            "already_processed": True,
            "order_id": order.id,
            "order_code": order_code,
            "payment_status": order.payment_status,
            "delivery_code": order.delivery_code,
        }
    if order.status == OrderStatus.CANCELLED:
        raise ValueError("Cancelled order cannot be paid.")
    if paid_amount_pesewas is not None and int(paid_amount_pesewas) != int(order.total_pesewas):
        raise ValueError("Payment amount mismatch.")
    if paid_currency and paid_currency.upper() != (order.currency or "GHS").upper():
        raise ValueError("Payment currency mismatch.")

    phone_plain = decrypt_text(order.payment_phone_enc, aad=f"ord_phone:{order.buyer_id}") if order.payment_phone_enc else None
    record_escrow_hold_external(
        order.buyer_id,
        order.id,
        order.total_pesewas,
        provider_label,
        order.payment_method,
        phone_plain,
        currency=order.currency or "GHS",
    )
    order.delivery_code = order.delivery_code or generate_delivery_code()
    order.payment_status = "escrow_held"
    db.session.commit()

    buyer = db.session.get(User, order.buyer_id)
    seller_prof = db.session.get(SellerProfile, order.seller_id)
    seller_u = db.session.get(User, seller_prof.user_id) if seller_prof else None
    product = db.session.get(Product, order.product_id)
    prod_name = product.name if product else "Produce Order"
    if buyer:
        notify_user_from_admin(
            buyer,
            f"Escrow Funded - {order_code}",
            (
                f"Your {order.payment_method.replace('_', ' ').title()} payment of "
                f"GH₵ {order.total_pesewas / 100:.2f} for '{prod_name}' ({order_code}) is held in Escrow. "
                f"Share Delivery Code ({order.delivery_code}) with the seller only after receiving your produce."
            ),
            email_subject=f"KFarmer {order_code} Escrow Funded",
        )
    if seller_u:
        notify_user_from_admin(
            seller_u,
            f"Escrow Payment Confirmed - {order_code}",
            f"Payment for '{prod_name}' ({order_code}) is funded in Escrow. You may pack and dispatch.",
            email_subject=f"KFarmer {order_code} Ready to Pack",
        )

    return {
        "kind": "order",
        "already_processed": False,
        "order_id": order.id,
        "order_code": order_code,
        "payment_status": order.payment_status,
        "delivery_code": order.delivery_code,
    }


def _payments_enabled():
    return bool(current_app.config.get("ENABLE_PAYMENTS", False))


def _payments_disabled_resp(status_code=503):
    return jsonify({
        "error": "Online payments and Escrow are currently disabled. Please use Cash on Delivery."
    }), status_code


@orders_bp.route("/api/wallet", methods=["GET"])
@token_required
def get_my_wallet(current_user):
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    wallet = get_or_create_wallet(current_user.id, lock=False)
    db.session.commit()
    page = paginate_keyset(
        WalletTransaction.query.filter_by(user_id=current_user.id),
        WalletTransaction.id,
        request.args.get("cursor_id"),
        request.args.get("limit", 50),
    )
    return jsonify({
        "balance_pesewas": int(wallet.balance_pesewas or 0),
        "balance_ghs": round(int(wallet.balance_pesewas or 0) / 100.0, 2),
        "escrow_held_pesewas": int(wallet.escrow_held_pesewas or 0),
        "escrow_held_ghs": round(int(wallet.escrow_held_pesewas or 0) / 100.0, 2),
        "currency": wallet.currency or "GHS",
        "payment_mode": get_payment_mode(),
        "platform_fee_bps": get_platform_fee_bps(),
        "next_cursor": page.next_cursor,
        "has_more": page.has_more,
        "transactions": [
            {
                "id": t.id,
                "tx_type": t.tx_type,
                "amount_pesewas": int(t.amount_pesewas or 0),
                "amount_ghs": round(int(t.amount_pesewas or 0) / 100.0, 2),
                "balance_after_ghs": round(int(t.balance_after_pesewas or 0) / 100.0, 2),
                "provider": t.provider,
                "payment_channel": t.payment_channel,
                "phone": decrypt_text(t.phone_enc, aad=f"wtx:{t.user_id}") if t.phone_enc else None,
                "reference": t.reference,
                "status": t.status,
                "note": t.note,
                "order_code": format_order_code(t.order_id) if t.order_id else None,
                "created_at": format_utc_iso(t.created_at),
            }
            for t in page.items
        ],
    }), 200


@orders_bp.route("/api/wallet/topup", methods=["POST"])
@rate_limit(15, 900, "wallet_topup")
@token_required
@require_idempotency
def wallet_topup(current_user):
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    data = request.get_json(silent=True) or {}
    try:
        amount_pesewas = parse_money_pesewas(
            ghs=data.get("amount_ghs"), pesewas=data.get("amount_pesewas"), allow_zero=False, max_pesewas=5_000_000
        )
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    if amount_pesewas < 100:
        return jsonify({"error": "Top-up amount must be between GH₵ 1.00 and GH₵ 50,000.00."}), 400

    provider = normalize_unicode(data.get("provider") or "mtn_momo").lower()
    if provider not in ("mtn_momo", "telecel_cash"):
        return jsonify({"error": "Top-up provider must be 'mtn_momo' or 'telecel_cash'."}), 400

    existing_phone = (
        decrypt_text(current_user.phone_enc, aad=f"user_phone:{current_user.email}")
        if current_user.phone_enc
        else ""
    )
    raw_phone = normalize_unicode(data.get("phone") or existing_phone or "")
    if not raw_phone:
        return jsonify({"error": "Mobile Money phone number (+233...) is required."}), 400
    try:
        norm_phone = normalize_phone_e164(raw_phone)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    # Commit pending row first so NO DB row lock is held during external Paystack HTTP call
    wallet = get_or_create_wallet(current_user.id, lock=False)
    ref = f"KF_TOP_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:6].upper()}"
    tx = WalletTransaction(
        wallet_id=wallet.id,
        user_id=current_user.id,
        order_id=None,
        tx_type="TOP_UP_PENDING",
        amount_pesewas=amount_pesewas,
        balance_after_pesewas=int(wallet.balance_pesewas or 0),
        currency="GHS",
        provider=get_payment_mode(),
        payment_channel=provider,
        phone_enc=encrypt_text(norm_phone, aad=f"wtx:{current_user.id}"),
        reference=ref,
        status="pending",
        note=f"{provider.replace('_', ' ').title()} top-up ({norm_phone})",
    )
    db.session.add(tx)
    db.session.commit()

    try:
        init_res = initialize_mobile_money_charge(
            current_user.email, amount_pesewas, ref, norm_phone, provider
        )
    except Exception:
        logger.warning(f"Paystack top-up initialization error ref={ref}")
        return jsonify({"error": "Payment gateway temporarily unavailable. Please try again."}), 502

    return jsonify({
        "message": init_res.get("prompt_message"),
        "reference": ref,
        "mode": init_res.get("mode"),
        "authorization_url": init_res.get("authorization_url"),
        "amount_ghs": round(amount_pesewas / 100.0, 2),
        "provider": provider,
        "status": "pending",
    }), 201


@orders_bp.route("/api/wallet/withdraw", methods=["POST"])
@rate_limit(10, 900, "wallet_withdraw")
@token_required
@require_idempotency
def wallet_withdraw(current_user):
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    data = request.get_json(silent=True) or {}
    try:
        amount_pesewas = parse_money_pesewas(
            ghs=data.get("amount_ghs"), pesewas=data.get("amount_pesewas"), allow_zero=False, max_pesewas=5_000_000
        )
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    if amount_pesewas < 500:
        return jsonify({"error": "Minimum withdrawal is GH₵ 5.00."}), 400

    provider = normalize_unicode(data.get("provider") or "mtn_momo").lower()
    if provider not in ("mtn_momo", "telecel_cash"):
        return jsonify({"error": "Payout channel must be 'mtn_momo' or 'telecel_cash'."}), 400

    existing_phone = (
        decrypt_text(current_user.phone_enc, aad=f"user_phone:{current_user.email}")
        if current_user.phone_enc
        else ""
    )
    raw_phone = normalize_unicode(data.get("phone") or existing_phone or "")
    if not raw_phone:
        return jsonify({"error": "Payout mobile number (+233...) is required."}), 400
    try:
        norm_phone = normalize_phone_e164(raw_phone)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    account_name = normalize_unicode(data.get("account_name") or current_user.full_name or "")[:100]
    ref = f"KF_WDR_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:6].upper()}"
    note = f"Payout to {provider.replace('_', ' ').title()} ({norm_phone})" + (f" - {account_name}" if account_name else "")

    try:
        wallet, _ = record_wallet_withdrawal(
            current_user.id, amount_pesewas, get_payment_mode(), provider, norm_phone, ref, note
        )
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400

    enqueue_outbox_event(
        "PAYOUT_DISBURSE",
        {"user_id": current_user.id, "reference": ref, "amount_pesewas": amount_pesewas, "channel": provider},
    )
    db.session.commit()
    return jsonify({
        "message": f"GH₵ {amount_pesewas / 100:.2f} withdrawal processed to {norm_phone}.",
        "reference": ref,
        "balance_pesewas": int(wallet.balance_pesewas),
        "balance_ghs": round(int(wallet.balance_pesewas) / 100.0, 2),
    }), 200


@orders_bp.route("/api/payments/sandbox/approve", methods=["POST"])
@rate_limit(20, 900, "sandbox_approve")
@token_required
@require_idempotency
def approve_sandbox_payment(current_user):
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    if not is_sandbox_allowed():
        return jsonify({"error": "Sandbox payment approval is disabled in this environment."}), 403
    data = request.get_json(silent=True) or {}
    ref = normalize_unicode(data.get("reference") or "")
    if not is_valid_payment_reference(ref):
        return jsonify({"error": "Valid payment reference is required."}), 400
    try:
        res = _approve_pending_payment_reference(ref, provider_label="sandbox", expected_user_id=current_user.id)
        return jsonify({"message": "Sandbox payment confirmed!", **res}), 200
    except PermissionError as pe:
        return jsonify({"error": str(pe)}), 403
    except LookupError as le:
        return jsonify({"error": str(le)}), 404
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400


@orders_bp.route("/api/payments/verify/<reference>", methods=["POST"])
@rate_limit(20, 900, "verify_payment")
@token_required
@require_idempotency
def verify_payment_ref(current_user, reference):
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    ref = normalize_unicode(reference or "")
    if not is_valid_payment_reference(ref):
        return jsonify({"error": "Invalid payment reference format."}), 400
    if not has_paystack_config():
        return jsonify({"error": "Paystack verification is only active in live payment mode."}), 400

    # Verify caller owns this payment reference before calling upstream
    tx = WalletTransaction.query.filter_by(reference=ref, tx_type="TOP_UP_PENDING").first()
    ord_row = Order.query.filter_by(payment_reference=ref).first() if not tx else None
    if not tx and not ord_row:
        return jsonify({"error": "Payment reference not found."}), 404
    if tx and int(tx.user_id) != int(current_user.id):
        return jsonify({"error": "Unauthorized payment reference."}), 403
    if ord_row and int(ord_row.buyer_id) != int(current_user.id):
        return jsonify({"error": "Unauthorized payment reference."}), 403

    v_res = verify_paystack_transaction(ref)
    if not v_res.get("paid"):
        return jsonify({"error": f"Payment status is '{v_res.get('status')}', not paid yet."}), 402
    try:
        res = _approve_pending_payment_reference(
            ref,
            provider_label="paystack",
            expected_user_id=current_user.id,
            paid_amount_pesewas=v_res.get("amount_pesewas"),
            paid_currency=v_res.get("currency"),
        )
        return jsonify({"message": "Payment verified!", **res}), 200
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400


@orders_bp.route("/api/payments/webhook/paystack", methods=["POST"])
def paystack_webhook():
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    raw_body = request.get_data()
    sig = request.headers.get("X-Paystack-Signature", "")
    if not verify_paystack_webhook_signature(raw_body, sig):
        return jsonify({"error": "Invalid webhook signature."}), 401
    event = request.get_json(silent=True) or {}
    if event.get("event") == "charge.success":
        evt_data = event.get("data") or {}
        ref = normalize_unicode(evt_data.get("reference") or "")
        amt = evt_data.get("amount")
        curr = str(evt_data.get("currency") or "").upper()
        if ref and is_valid_payment_reference(ref) and amt is not None:
            try:
                _approve_pending_payment_reference(
                    ref,
                    provider_label="paystack",
                    paid_amount_pesewas=int(amt),
                    paid_currency=curr,
                )
            except (LookupError, ValueError, PermissionError) as exc:
                logger.warning(f"Paystack webhook ignored ref={ref}: {exc}")
    return jsonify({"received": True}), 200


@orders_bp.route("/api/orders", methods=["POST"])
@rate_limit(20, 900, "place_order")
@token_required
@require_idempotency
def place_order(current_user):
    data = request.get_json(silent=True) or {}
    try:
        product_id = int(data.get("product_id"))
        quantity = int(data.get("quantity", 1))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid product_id and integer quantity are required."}), 400
    if quantity < 1:
        return jsonify({"error": "Quantity must be at least 1."}), 400

    delivery_method = normalize_unicode(data.get("delivery_method") or "pickup").lower()
    if delivery_method not in {"pickup", "seller_delivery", "regional_transport"}:
        delivery_method = "pickup"

    payment_method = normalize_unicode(data.get("payment_method") or "cod").lower()
    if payment_method not in {"kfarmer_credit", "mtn_momo", "telecel_cash", "cod"}:
        return jsonify({"error": "Invalid payment method selected."}), 400
    if not _payments_enabled() and payment_method != "cod":
        return _payments_disabled_resp(400)

    delivery_address = normalize_unicode(data.get("delivery_address") or "")[:255] or None
    buyer_region = normalize_unicode(data.get("buyer_region") or current_user.region or "")

    product = Product.query.filter_by(id=product_id).with_for_update().first()
    if not product or not product.is_active:
        return jsonify({"error": "This listing is no longer active."}), 409
    if _payments_enabled() and payment_method == "cod" and not bool(product.allow_cod):
        return jsonify({"error": "Cash on Delivery is not enabled for this listing."}), 400

    available_stock = int(product.stock_quantity or 0)
    if available_stock < quantity:
        return jsonify({"error": f"Only {available_stock} {product.unit_label or 'units'} left in stock."}), 409

    seller_prof = db.session.get(SellerProfile, product.seller_id)
    if not seller_prof or not seller_prof.is_approved:
        return jsonify({"error": "This seller storefront is not currently approved for orders."}), 403
    seller_user = db.session.get(User, seller_prof.user_id)
    if not seller_user or not seller_user.is_active or seller_user.is_deleted:
        return jsonify({"error": "Seller account is currently unavailable."}), 403
    if int(seller_prof.user_id) == int(current_user.id):
        return jsonify({"error": "You cannot place an order on your own product."}), 400

    norm_pay_phone = None
    if payment_method in ("mtn_momo", "telecel_cash"):
        existing_phone = (
            decrypt_text(current_user.phone_enc, aad=f"user_phone:{current_user.email}")
            if current_user.phone_enc
            else ""
        )
        raw_phone = normalize_unicode(data.get("payment_phone") or existing_phone or "")
        if not raw_phone:
            return jsonify({"error": "Mobile Money phone number (+233...) is required."}), 400
        try:
            norm_pay_phone = normalize_phone_e164(raw_phone)
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    now_utc = datetime.now(timezone.utc)
    exp_at = product.discount_expires_at
    if exp_at and exp_at.tzinfo is None:
        exp_at = exp_at.replace(tzinfo=timezone.utc)
    if product.discount_price_pesewas and exp_at and exp_at > now_utc:
        unit_price = int(product.discount_price_pesewas)
    else:
        unit_price = int(product.price_pesewas or 0)
    if unit_price <= 0:
        return jsonify({"error": "Invalid listing price."}), 409

    total_weight_grams = max(0, int(product.weight_grams or 0)) * quantity
    logistics_est = _estimate_logistics_fee(seller_prof.region, buyer_region, total_weight_grams, delivery_method)
    delivery_fee = max(0, int(logistics_est["fee_pesewas"]))
    total_pesewas = (unit_price * quantity) + delivery_fee
    if total_pesewas <= 0:
        return jsonify({"error": "Order total must be positive."}), 400
    fee_pesewas = compute_platform_fee(total_pesewas) if payment_method != "cod" else 0
    handover_code = generate_delivery_code()

    pay_ref = None
    pay_mode = get_payment_mode()
    if payment_method == "kfarmer_credit":
        pay_status = "escrow_held"
        pay_ref = f"KF_CRD_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:6].upper()}"
    elif payment_method in ("mtn_momo", "telecel_cash"):
        pay_status = "pending_payment"
        pay_ref = f"KF_ORD_{current_user.id}_{int(time.time())}_{uuid.uuid4().hex[:6].upper()}"
    else:
        pay_status = "cod_pending"

    new_order = Order(
        buyer_id=current_user.id,
        seller_id=seller_prof.id,
        product_id=product.id,
        status=OrderStatus.AGREED,
        quantity=quantity,
        unit_price_pesewas=unit_price,
        delivery_fee_pesewas=delivery_fee,
        total_pesewas=total_pesewas,
        currency=product.currency or "GHS",
        delivery_method=delivery_method,
        delivery_address_enc=encrypt_text(delivery_address, aad=f"ord_addr:{current_user.id}") if delivery_address else None,
        payment_method=payment_method,
        payment_status=pay_status,
        payment_reference=pay_ref,
        payment_phone_enc=encrypt_text(norm_pay_phone, aad=f"ord_phone:{current_user.id}") if norm_pay_phone else None,
        delivery_code=handover_code,
        platform_fee_pesewas=fee_pesewas,
    )
    db.session.add(new_order)
    db.session.flush()

    if payment_method == "kfarmer_credit":
        try:
            record_escrow_hold_from_wallet(
                current_user.id, new_order.id, total_pesewas, pay_ref, currency=product.currency or "GHS"
            )
        except ValueError as ve:
            db.session.rollback()
            return jsonify({"error": str(ve)}), 402

    remaining_stock = max(0, available_stock - quantity)
    product.stock_quantity = remaining_stock
    if remaining_stock == 0:
        product.is_active = False

    # Commit DB state and release locks BEFORE any external Paystack HTTP call
    db.session.commit()

    auth_url = None
    prompt_msg = None
    if payment_method in ("mtn_momo", "telecel_cash"):
        try:
            init_res = initialize_mobile_money_charge(
                current_user.email, total_pesewas, pay_ref, norm_pay_phone, payment_method
            )
            pay_mode = init_res.get("mode", pay_mode)
            auth_url = init_res.get("authorization_url")
            prompt_msg = init_res.get("prompt_message")
        except Exception:
            logger.warning(f"Paystack order init failed ref={pay_ref}")
            return jsonify({"error": "Payment gateway temporarily unavailable."}), 502

    order_code = format_order_code(new_order.id)
    buyer_label = current_user.full_name or current_user.email
    notify_user_from_admin(
        seller_user,
        f"New Order Received - {order_code}",
        (
            f"{buyer_label} ordered {quantity} {product.unit_label or 'units'} of '{product.name}' "
            f"({order_code}) for GH₵ {total_pesewas / 100:.2f}."
        ),
        email_subject=f"KFarmer {order_code} - New Order Placed",
    )

    return jsonify({
        "message": prompt_msg or f"Order {order_code} placed!",
        "order_id": new_order.id,
        "order_code": order_code,
        "status": new_order.status.value,
        "payment_method": payment_method,
        "payment_status": pay_status,
        "payment_reference": pay_ref,
        "payment_mode": pay_mode,
        "authorization_url": auth_url,
        "delivery_code": handover_code if pay_status in ("escrow_held", "cod_pending") else None,
        "quantity": quantity,
        "unit_price_ghs": round(unit_price / 100.0, 2),
        "delivery_fee_ghs": round(delivery_fee / 100.0, 2),
        "total_ghs": round(total_pesewas / 100.0, 2),
        "remaining_stock": remaining_stock,
        "is_product_active": product.is_active,
    }), 201


@orders_bp.route("/api/orders/accept-deal", methods=["POST"])
@rate_limit(20, 900, "accept_deal")
@token_required
@require_idempotency
def accept_deal(current_user):
    if not current_user.seller_profile or not current_user.seller_profile.is_approved:
        return jsonify({"error": "Only approved sellers can record deals."}), 403

    data = request.get_json(silent=True) or {}
    product_id = data.get("product_id")
    buyer_id = data.get("buyer_id")
    buyer_email = normalize_unicode(data.get("buyer_email") or "").lower()
    complete_now = bool(data.get("complete_now", False))
    if not product_id or (not buyer_id and not buyer_email):
        return jsonify({"error": "product_id and either buyer_id or buyer_email are required"}), 400

    product = Product.query.filter_by(id=int(product_id)).with_for_update().first()
    if not product or not product.is_active or int(product.seller_id) != int(current_user.seller_profile.id):
        return jsonify({"error": "Product is unavailable, sold, or unauthorized"}), 409

    available_stock = int(product.stock_quantity or 1)
    if data.get("quantity") is not None:
        try:
            sold_qty = int(data["quantity"])
        except Exception:
            return jsonify({"error": "Invalid quantity."}), 400
        if sold_qty < 1 or sold_qty > available_stock:
            return jsonify({"error": f"Quantity must be between 1 and {available_stock}."}), 400
    else:
        sold_qty = available_stock

    if buyer_id:
        buyer = db.session.get(User, int(buyer_id))
    else:
        buyer = User.query.filter(db.func.lower(User.email) == buyer_email, User.is_deleted == False).first()
    if not buyer or buyer.is_deleted or not buyer.is_active:
        return jsonify({"error": "Buyer account not found."}), 404
    if int(buyer.id) == int(current_user.id):
        return jsonify({"error": "You cannot mark a product as sold to yourself."}), 400

    # Require an active chat thread between buyer and seller before closing a deal
    has_thread = ChatThread.query.filter_by(buyer_id=buyer.id, seller_id=current_user.seller_profile.id).first()
    if not has_thread and current_app.config.get("IS_PRODUCTION"):
        return jsonify({"error": "Buyer must have an inquiry chat thread before recording an offline deal."}), 403

    now_utc = datetime.now(timezone.utc)
    exp_at = product.discount_expires_at
    if exp_at and exp_at.tzinfo is None:
        exp_at = exp_at.replace(tzinfo=timezone.utc)
    effective_price = int(product.discount_price_pesewas) if (product.discount_price_pesewas and exp_at and exp_at > now_utc) else int(product.price_pesewas)
    total_pesewas = effective_price * sold_qty

    order_status = OrderStatus.COMPLETED if complete_now else OrderStatus.AGREED
    new_order = Order(
        buyer_id=buyer.id,
        seller_id=current_user.seller_profile.id,
        product_id=product.id,
        status=order_status,
        quantity=sold_qty,
        unit_price_pesewas=effective_price,
        delivery_fee_pesewas=0,
        total_pesewas=total_pesewas,
        currency=product.currency or "GHS",
        delivery_method=product.logistics_type.value if hasattr(product.logistics_type, "value") else "pickup",
        payment_method="cod",
        payment_status="paid_cod" if complete_now else "cod_pending",
        delivered_at=now_utc if complete_now else None,
        completed_at=now_utc if complete_now else None,
    )
    db.session.add(new_order)
    db.session.flush()

    order_code = format_order_code(new_order.id)
    if complete_now:
        record_escrow_release(new_order, current_user.id, order_code, now_utc)

    remaining_stock = max(0, available_stock - sold_qty)
    product.stock_quantity = remaining_stock
    if remaining_stock == 0:
        product.is_active = False
    db.session.commit()

    if complete_now:
        seller_name = current_user.seller_profile.business_name or "Seller"
        notify_user_from_admin(
            buyer,
            f"Purchase Completed - Review {seller_name}",
            f"{seller_name} marked '{product.name}' ({order_code}) as sold to you. Leave a review under Orders.",
            email_subject=f"KFarmer {order_code} Completed - Leave a Review",
        )

    return jsonify({
        "message": "Product marked as sold and tracked to buyer." if complete_now else "Deal accepted.",
        "order_id": new_order.id,
        "order_code": order_code,
        "status": order_status.value,
        "remaining_stock": remaining_stock,
    }), 200


@orders_bp.route("/api/orders", methods=["GET"])
@token_required
def get_orders(current_user):
    last_id = request.args.get("cursor_id")
    limit = request.args.get("limit", 20)
    buyer_page = paginate_keyset(Order.query.filter_by(buyer_id=current_user.id), Order.id, last_id, limit)
    if current_user.seller_profile:
        seller_page = paginate_keyset(
            Order.query.filter_by(seller_id=current_user.seller_profile.id), Order.id, last_id, limit
        )
    else:
        seller_page = None

    purchases = buyer_page.items
    sales = seller_page.items if seller_page else []
    purchase_ids = [o.id for o in purchases]
    all_order_ids = list({o.id for o in purchases} | {o.id for o in sales})
    disputes_by_order = {
        d.order_id: d for d in OrderDispute.query.filter(OrderDispute.order_id.in_(all_order_ids)).all()
    } if all_order_ids else {}
    reviewed_order_ids = {
        r[0] for r in db.session.query(Review.order_id).filter(Review.order_id.in_(purchase_ids)).all()
    } if purchase_ids else set()

    def format_order(order, is_sale):
        product = db.session.get(Product, order.product_id)
        buyer_email, buyer_name = None, None
        if is_sale:
            buyer = db.session.get(User, order.buyer_id)
            buyer_email = buyer.email if buyer else None
            buyer_name = f"{buyer.full_name} ({buyer.email})" if (buyer and buyer.full_name) else (buyer.email if buyer else "Unknown")
            partner_name = buyer_name
        else:
            seller_prof = db.session.get(SellerProfile, order.seller_id)
            partner_name = seller_prof.business_name if seller_prof else "Unknown"

        qty = int(order.quantity or 1)
        unit_p = int(order.unit_price_pesewas or (product.price_pesewas if product else 0))
        deliv_p = int(order.delivery_fee_pesewas or 0)
        tot_p = int(order.total_pesewas or ((unit_p * qty) + deliv_p))
        addr = decrypt_text(order.delivery_address_enc, aad=f"ord_addr:{order.buyer_id}") if order.delivery_address_enc else None

        return {
            "product_id": order.product_id,
            "product_name": product.name if product else "Unknown",
            "order_id": order.id,
            "order_code": format_order_code(order.id),
            "seller_id": order.seller_id,
            "seller_name": partner_name,
            "buyer_email": buyer_email,
            "buyer_name": buyer_name,
            "quantity": qty,
            "unit_label": (product.unit_label if product else None) or "units",
            "unit_price_ghs": round(unit_p / 100.0, 2),
            "delivery_fee_ghs": round(deliv_p / 100.0, 2),
            "total_ghs": round(tot_p / 100.0, 2),
            "delivery_method": order.delivery_method or "pickup",
            "delivery_address": addr,
            "transport_note": order.transport_note,
            "payment_method": order.payment_method or "cod",
            "payment_status": order.payment_status or "cod_pending",
            "payment_reference": order.payment_reference,
            "payment_mode": get_payment_mode(),
            "platform_fee_ghs": round(int(order.platform_fee_pesewas or 0) / 100.0, 2),
            "delivery_code": (
                order.delivery_code if (not is_sale and order.payment_status in ("escrow_held", "cod_pending")) else None
            ),
            "created_at": format_utc_iso(order.created_at),
            "packed_at": format_utc_iso(order.packed_at),
            "dispatched_at": format_utc_iso(order.dispatched_at),
            "delivered_at": format_utc_iso(order.delivered_at),
            "completed_at": format_utc_iso(order.completed_at),
            "has_reviewed": bool(order.id in reviewed_order_ids) if not is_sale else False,
            "has_open_dispute": bool(order.id in disputes_by_order and disputes_by_order[order.id].status == "open"),
            "dispute": (
                {
                    "id": disputes_by_order[order.id].id,
                    "status": disputes_by_order[order.id].status,
                    "reason": disputes_by_order[order.id].reason,
                    "admin_note": disputes_by_order[order.id].admin_note,
                    "created_at": format_utc_iso(disputes_by_order[order.id].created_at),
                }
                if order.id in disputes_by_order
                else None
            ),
            "status": order.status.value,
        }

    return jsonify({
        "purchases": [format_order(o, False) for o in purchases],
        "sales": [format_order(o, True) for o in sales],
        "next_cursor": buyer_page.next_cursor,
        "has_more": buyer_page.has_more,
    }), 200


@orders_bp.route("/api/orders/<int:order_id>/status", methods=["POST"])
@token_required
@require_idempotency
def update_order_status(current_user, order_id):
    data = request.get_json(silent=True) or {}
    target_str = normalize_unicode(data.get("status") or "").lower()
    transport_note = normalize_unicode(data.get("transport_note") or "")[:255] or None
    if target_str not in {"packed", "dispatched", "delivered", "completed"}:
        return jsonify({"error": "Invalid target status."}), 400

    order = Order.query.filter_by(id=order_id).with_for_update().first()
    if not order:
        return jsonify({"error": "Order not found."}), 404
    seller_prof = db.session.get(SellerProfile, order.seller_id)
    is_seller = bool(seller_prof and int(seller_prof.user_id) == int(current_user.id))
    is_buyer = int(order.buyer_id) == int(current_user.id)
    if not is_seller and not is_buyer:
        return jsonify({"error": "Unauthorized"}), 403
    if _has_open_dispute(order.id):
        return jsonify({"error": "Order is frozen while an Escrow dispute is open for Admin review."}), 409

    cur_status = order.status
    if cur_status in (OrderStatus.CANCELLED, OrderStatus.COMPLETED):
        return jsonify({"error": f"Order is already {cur_status.value}."}), 409

    now_utc = datetime.now(timezone.utc)
    if is_buyer and not is_seller:
        if target_str != "completed" or cur_status != OrderStatus.DELIVERED:
            return jsonify({"error": "Buyers can only confirm delivery once an order is marked delivered."}), 403
        order.status = OrderStatus.COMPLETED
        order.completed_at = now_utc
    else:
        allowed_from = {
            "packed": {OrderStatus.NEGOTIATING, OrderStatus.AGREED},
            "dispatched": {OrderStatus.NEGOTIATING, OrderStatus.AGREED, OrderStatus.PACKED},
            "delivered": {OrderStatus.NEGOTIATING, OrderStatus.AGREED, OrderStatus.PACKED, OrderStatus.DISPATCHED},
            "completed": {OrderStatus.NEGOTIATING, OrderStatus.AGREED, OrderStatus.PACKED, OrderStatus.DISPATCHED, OrderStatus.DELIVERED},
        }
        if cur_status not in allowed_from[target_str]:
            return jsonify({"error": f"Cannot transition order from {cur_status.value} to {target_str}."}), 409
        if target_str == "packed":
            order.status = OrderStatus.PACKED
            order.packed_at = order.packed_at or now_utc
        elif target_str == "dispatched":
            order.status = OrderStatus.DISPATCHED
            order.packed_at = order.packed_at or now_utc
            order.dispatched_at = order.dispatched_at or now_utc
        elif target_str == "delivered":
            order.status = OrderStatus.DELIVERED
            order.packed_at = order.packed_at or now_utc
            order.dispatched_at = order.dispatched_at or now_utc
            order.delivered_at = order.delivered_at or now_utc
        elif target_str == "completed":
            if order.payment_status == "escrow_held":
                return jsonify({"error": "Escrow orders require the buyer's 6-digit Delivery Code or buyer confirmation."}), 403
            order.status = OrderStatus.COMPLETED
            order.delivered_at = order.delivered_at or now_utc
            order.completed_at = now_utc
        if transport_note:
            order.transport_note = transport_note

    order_code = format_order_code(order.id)
    if order.status == OrderStatus.COMPLETED:
        record_escrow_release(order, seller_prof.user_id if seller_prof else None, order_code, now_utc)
    recipient_uid = seller_prof.user_id if (is_buyer and not is_seller and seller_prof) else order.buyer_id
    if recipient_uid:
        status_label = order.status.value.title()
        enqueue_web_push(
            recipient_uid,
            f"Order {order_code} {status_label}",
            f"Your order status has been updated to {status_label}."
            + (f" Note: {transport_note}" if transport_note else ""),
            url="/orders",
        )
    db.session.commit()

    return jsonify({
        "message": f"Order updated to {order.status.value.upper()}.",
        "order_code": order_code,
        "status": order.status.value,
        "transport_note": order.transport_note,
    }), 200


@orders_bp.route("/api/orders/<int:order_id>/confirm-handover", methods=["POST"])
@rate_limit(10, 900, "handover")
@token_required
@require_idempotency
def confirm_order_handover(current_user, order_id):
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can submit a handover delivery code."}), 403
    data = request.get_json(silent=True) or {}
    code_input = normalize_unicode(data.get("delivery_code") or "")
    if not code_input:
        return jsonify({"error": "6-digit Delivery Code is required."}), 400

    order = Order.query.filter_by(id=order_id).with_for_update().first()
    if not order or int(order.seller_id) != int(current_user.seller_profile.id):
        return jsonify({"error": "Unauthorized or order not found."}), 403
    if _has_open_dispute(order.id):
        return jsonify({"error": "Order is frozen while an Escrow dispute is open for Admin review."}), 409
    if order.status == OrderStatus.CANCELLED:
        return jsonify({"error": "Cancelled orders cannot be confirmed."}), 409
    if order.status == OrderStatus.COMPLETED:
        return jsonify({"message": "Order already completed.", "order_code": format_order_code(order.id)}), 200
    if int(order.delivery_code_attempts or 0) >= 5:
        return jsonify({"error": "Too many failed delivery code attempts. Ask the buyer to confirm delivery in Orders."}), 429

    expected_code = (order.delivery_code or "").strip()
    if not expected_code or not hmac.compare_digest(code_input, expected_code):
        order.delivery_code_attempts = int(order.delivery_code_attempts or 0) + 1
        db.session.commit()
        return jsonify({"error": "Incorrect 6-digit Delivery Code."}), 400

    now_utc = datetime.now(timezone.utc)
    order.status = OrderStatus.COMPLETED
    order.packed_at = order.packed_at or now_utc
    order.dispatched_at = order.dispatched_at or now_utc
    order.delivered_at = order.delivered_at or now_utc
    order.completed_at = now_utc
    order_code = format_order_code(order.id)
    record_escrow_release(order, current_user.id, order_code, now_utc)
    db.session.commit()

    return jsonify({
        "message": f"Handover verified! {order_code} completed and funds settled.",
        "order_code": order_code,
        "status": order.status.value,
        "payment_status": order.payment_status,
    }), 200


@orders_bp.route("/api/orders/<int:order_id>/finalize", methods=["POST"])
@token_required
@require_idempotency
def finalize_order(current_user, order_id):
    if not current_user.seller_profile:
        return jsonify({"error": "Unauthorized"}), 403
    order = Order.query.filter_by(id=order_id).with_for_update().first()
    if not order or int(order.seller_id) != int(current_user.seller_profile.id):
        return jsonify({"error": "Unauthorized or order not found"}), 403
    if _has_open_dispute(order.id):
        return jsonify({"error": "Order is frozen while an Escrow dispute is open."}), 409
    if order.status == OrderStatus.CANCELLED:
        return jsonify({"error": "Cancelled orders cannot be finalized."}), 409
    if order.status == OrderStatus.COMPLETED:
        return jsonify({"message": "Order already finalized."}), 200
    if order.payment_status == "escrow_held":
        return jsonify({"error": "Escrow orders require the buyer's 6-digit Delivery Code or buyer delivery confirmation."}), 403

    now_utc = datetime.now(timezone.utc)
    order.status = OrderStatus.COMPLETED
    order.delivered_at = order.delivered_at or now_utc
    order.completed_at = now_utc
    order_code = format_order_code(order.id)
    record_escrow_release(order, current_user.id, order_code, now_utc)
    db.session.commit()
    return jsonify({"message": "Order finalized.", "order_code": order_code}), 200


@orders_bp.route("/api/orders/<int:order_id>/cancel", methods=["POST"])
@token_required
@require_idempotency
def cancel_order(current_user, order_id):
    if not current_user.seller_profile:
        return jsonify({"error": "Unauthorized"}), 403
    data = request.get_json(silent=True) or {}
    reason = normalize_unicode(data.get("reason") or "Cancelled by seller")[:255]

    order = Order.query.filter_by(id=order_id).with_for_update().first()
    if not order or int(order.seller_id) != int(current_user.seller_profile.id):
        return jsonify({"error": "Unauthorized or order not found"}), 403
    if _has_open_dispute(order.id):
        return jsonify({"error": "Order cannot be cancelled while an Escrow dispute is open."}), 409
    if order.status == OrderStatus.CANCELLED:
        return jsonify({"message": "Order already cancelled."}), 200
    if order.status == OrderStatus.COMPLETED:
        return jsonify({"error": "Completed orders cannot be cancelled."}), 409

    order.status = OrderStatus.CANCELLED
    order.cancellation_reason = reason
    order_code = format_order_code(order.id)
    refunded = record_escrow_refund(order, order_code, reason)

    product = Product.query.filter_by(id=order.product_id).with_for_update().first()
    if product:
        product.stock_quantity = max(1, int(product.stock_quantity or 0) + int(order.quantity or 1))
        product.is_active = True
    db.session.commit()

    if refunded:
        buyer = db.session.get(User, order.buyer_id)
        if buyer:
            notify_user_from_admin(
                buyer,
                f"Escrow Refunded - {order_code}",
                f"Order {order_code} was cancelled ({reason}). GH₵ {(order.total_pesewas or 0) / 100:.2f} refunded to your Wallet.",
                email_subject=f"KFarmer {order_code} Escrow Refunded",
            )
    return jsonify({"message": "Order cancelled and escrow refunded." if refunded else "Order cancelled."}), 200


@orders_bp.route("/api/orders/<int:order_id>/dispute", methods=["POST"])
@rate_limit(10, 900, "open_dispute")
@token_required
@require_idempotency
def open_order_dispute(current_user, order_id):
    if not _payments_enabled():
        return _payments_disabled_resp(503)
    order = Order.query.filter_by(id=order_id).with_for_update().first()
    if not order:
        return jsonify({"error": "Order not found."}), 404
    seller_prof = db.session.get(SellerProfile, order.seller_id)
    is_buyer = int(order.buyer_id) == int(current_user.id)
    is_seller = bool(seller_prof and int(seller_prof.user_id) == int(current_user.id))
    if not is_buyer and not is_seller:
        return jsonify({"error": "Only the buyer or seller on this order can open a dispute."}), 403
    if order.payment_status != "escrow_held":
        return jsonify({"error": "Disputes are only available while Escrow funds are held."}), 400
    if order.status in (OrderStatus.CANCELLED, OrderStatus.COMPLETED):
        return jsonify({"error": f"Cannot dispute a {order.status.value} order."}), 409
    if OrderDispute.query.filter_by(order_id=order.id).first():
        return jsonify({"error": "A dispute already exists for this order."}), 409

    data = request.get_json(silent=True) or {}
    reason = normalize_unicode(data.get("reason") or "")[:120]
    details = normalize_unicode(data.get("details") or "") or None
    if not reason:
        return jsonify({"error": "Please select or enter a dispute reason."}), 400

    dispute = OrderDispute(
        order_id=order.id,
        opened_by_id=current_user.id,
        reason=reason,
        details=details,
        status="open",
    )
    db.session.add(dispute)
    db.session.commit()

    counterparty_id = seller_prof.user_id if (is_buyer and seller_prof) else order.buyer_id
    counterparty = db.session.get(User, counterparty_id)
    if counterparty:
        order_code = format_order_code(order.id)
        notify_user_from_admin(
            counterparty,
            f"Escrow Dispute Opened: {order_code}",
            f"A dispute was opened on {order_code} ({reason}). Escrow is frozen until Admin review.",
        )

    return jsonify({"message": "Escrow dispute opened and escalated to Administration.", "dispute_id": dispute.id}), 201


@orders_bp.route("/api/reviews", methods=["POST"])
@rate_limit(10, 900, "reviews")
@token_required
@require_idempotency
def create_review(current_user):
    data = request.get_json(silent=True) or {}
    order_ref_raw = data.get("order_code") or data.get("order_id")
    comment = normalize_unicode(data.get("comment") or "") or None
    try:
        rating = int(data.get("rating"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid integer rating (1-5) is required."}), 400
    if rating < 1 or rating > 5:
        return jsonify({"error": "Rating must be between 1 and 5."}), 400

    order = resolve_order_by_ref(order_ref_raw)
    if not order:
        return jsonify({"error": "Order not found."}), 404
    if int(order.buyer_id) != int(current_user.id):
        return jsonify({"error": "Only the buyer of this order can leave a review."}), 403
    if order.status != OrderStatus.COMPLETED:
        return jsonify({"error": "You can only review completed orders."}), 400
    if Review.query.filter_by(order_id=order.id).first():
        return jsonify({"error": "A review has already been submitted for this order."}), 409

    seller_prof = db.session.get(SellerProfile, order.seller_id)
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
        "order_code": format_order_code(order.id),
    }), 201


@orders_bp.route("/api/reviews/<int:review_id>/reply", methods=["POST"])
@rate_limit(20, 900, "review_reply")
@token_required
@require_idempotency
def reply_to_review(current_user, review_id):
    review = Review.query.get_or_404(review_id)
    is_seller_owner = int(review.reviewee_id) == int(current_user.id)
    is_verified_buyer = int(review.reviewer_id) == int(current_user.id)
    if not (is_seller_owner or is_verified_buyer):
        return jsonify({"error": "Only the reviewed seller or verified buyer can comment on this review."}), 403

    data = request.get_json(silent=True) or {}
    reply_text = normalize_unicode(data.get("reply") or data.get("body") or "")
    if not reply_text:
        return jsonify({"error": "Comment text is required."}), 400
    if len(reply_text) > 1500:
        return jsonify({"error": "Comment cannot exceed 1500 characters."}), 400

    now_utc = datetime.now(timezone.utc)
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

    author_name = (
        current_user.seller_profile.business_name
        if is_seller_owner and current_user.seller_profile and current_user.seller_profile.business_name
        else (current_user.full_name or "Verified Buyer")
    )
    return jsonify({
        "message": "Public comment posted.",
        "review_id": review.id,
        "comment": {
            "id": new_comment.id,
            "author_id": current_user.id,
            "author_name": author_name,
            "author_role": "Seller" if is_seller_owner else "Verified Buyer",
            "body": new_comment.body,
            "created_at": format_utc_iso(new_comment.created_at),
        },
    }), 200
