import uuid
from datetime import datetime, timezone

from crypto import encrypt_text
from models import (
    LedgerEntry,
    LedgerTransaction,
    WalletAccount,
    WalletTransaction,
    db,
)


def get_or_create_wallet(user_id, lock=False):
    """Fetch or initialize a user's wallet account, optionally acquiring a FOR UPDATE row lock."""
    q = WalletAccount.query.filter_by(user_id=int(user_id))
    if lock:
        q = q.with_for_update()
    wallet = q.first()
    if wallet:
        return wallet
    wallet = WalletAccount(
        user_id=int(user_id),
        balance_pesewas=0,
        escrow_held_pesewas=0,
        currency="GHS",
    )
    db.session.add(wallet)
    db.session.flush()
    if lock:
        wallet = WalletAccount.query.filter_by(id=wallet.id).with_for_update().first()
    return wallet


def lock_wallets_ordered(user_ids):
    """Lock multiple user wallets in ascending user_id order to prevent AB-BA deadlocks."""
    ordered_ids = sorted({int(uid) for uid in user_ids if uid is not None})
    return {uid: get_or_create_wallet(uid, lock=True) for uid in ordered_ids}


def post_double_entry(event_type, reference, legs, currency="GHS", order_id=None, note=None):
    """
    Create an immutable balanced double-entry LedgerTransaction + LedgerEntry legs.
    Raises ValueError if debits != credits or any amount <= 0.
    """
    if not legs or len(legs) < 2:
        raise ValueError("Double-entry ledger transaction requires at least two legs.")

    debit_sum = 0
    credit_sum = 0
    clean_legs = []
    for account_code, direction, amount_pesewas in legs:
        amt = int(amount_pesewas)
        if amt <= 0:
            raise ValueError(f"Ledger leg amount must be positive, got {amt}.")
        dir_norm = str(direction).strip().upper()
        if dir_norm not in ("DEBIT", "CREDIT"):
            raise ValueError(f"Invalid ledger direction: {direction}")
        if dir_norm == "DEBIT":
            debit_sum += amt
        else:
            credit_sum += amt
        clean_legs.append((str(account_code)[:80], dir_norm, amt))

    if debit_sum != credit_sum or debit_sum <= 0:
        raise ValueError(f"Unbalanced double-entry transaction: debits={debit_sum} credits={credit_sum}")

    now_utc = datetime.now(timezone.utc)
    tx = LedgerTransaction(
        reference=str(reference)[:120],
        event_type=str(event_type)[:50],
        order_id=order_id,
        currency=currency,
        note=(note or "")[:255] or None,
        created_at=now_utc,
    )
    db.session.add(tx)
    db.session.flush()

    for account_code, dir_norm, amt in clean_legs:
        db.session.add(
            LedgerEntry(
                transaction_id=tx.id,
                account_code=account_code,
                direction=dir_norm,
                amount_pesewas=amt,
                currency=currency,
                created_at=now_utc,
            )
        )
    return tx


def record_wallet_topup_confirmed(user_id, amount_pesewas, provider_label, channel, phone_e164, orig_ref):
    """Credit user wallet after confirmed top-up with balanced double-entry ledger & append-only log."""
    amt = int(amount_pesewas)
    if amt <= 0:
        raise ValueError("Top-up amount must be positive.")
    conf_ref = f"CNF_{orig_ref}"[:120]
    existing = WalletTransaction.query.filter_by(reference=conf_ref).first()
    if existing:
        wallet = get_or_create_wallet(user_id, lock=False)
        return wallet, True

    wallet = get_or_create_wallet(user_id, lock=True)
    wallet.balance_pesewas = int(wallet.balance_pesewas or 0) + amt

    post_double_entry(
        event_type="TOP_UP",
        reference=f"LDG_{conf_ref}",
        legs=[
            (f"EXTERNAL_COLLECTION:{provider_label}", "DEBIT", amt),
            (f"USER_WALLET:{user_id}", "CREDIT", amt),
        ],
        currency=wallet.currency,
        note=f"Confirmed top-up {orig_ref}",
    )

    db.session.add(
        WalletTransaction(
            wallet_id=wallet.id,
            user_id=user_id,
            order_id=None,
            tx_type="TOP_UP_CONFIRMED",
            amount_pesewas=amt,
            balance_after_pesewas=wallet.balance_pesewas,
            currency=wallet.currency,
            provider=provider_label,
            payment_channel=channel,
            phone_enc=encrypt_text(phone_e164, aad=f"wtx:{user_id}") if phone_e164 else None,
            reference=conf_ref,
            status="completed",
            note=f"Confirmed {channel} top-up ({orig_ref})",
        )
    )
    return wallet, False


def record_wallet_withdrawal(user_id, amount_pesewas, mode_label, channel, phone_e164, ref, note):
    """Debit user wallet for withdrawal with balanced double-entry ledger."""
    amt = int(amount_pesewas)
    if amt <= 0:
        raise ValueError("Withdrawal amount must be positive.")
    wallet = get_or_create_wallet(user_id, lock=True)
    if int(wallet.balance_pesewas or 0) < amt:
        raise ValueError("Insufficient KFarmer Credit balance for this withdrawal.")
    wallet.balance_pesewas = int(wallet.balance_pesewas or 0) - amt

    post_double_entry(
        event_type="WITHDRAWAL",
        reference=f"LDG_{ref}",
        legs=[
            (f"USER_WALLET:{user_id}", "DEBIT", amt),
            (f"EXTERNAL_PAYOUT:{channel}", "CREDIT", amt),
        ],
        currency=wallet.currency,
        note=note,
    )

    tx = WalletTransaction(
        wallet_id=wallet.id,
        user_id=user_id,
        order_id=None,
        tx_type="WITHDRAWAL",
        amount_pesewas=-amt,
        balance_after_pesewas=wallet.balance_pesewas,
        currency=wallet.currency,
        provider=mode_label,
        payment_channel=channel,
        phone_enc=encrypt_text(phone_e164, aad=f"wtx:{user_id}") if phone_e164 else None,
        reference=ref,
        status="completed",
        note=note[:255],
    )
    db.session.add(tx)
    return wallet, tx


def record_escrow_hold_from_wallet(buyer_id, order_id, total_pesewas, pay_ref, currency="GHS"):
    """Move funds from buyer available balance to escrow_held with double-entry ledger."""
    amt = int(total_pesewas)
    if amt <= 0:
        raise ValueError("Escrow amount must be positive.")
    wallet = get_or_create_wallet(buyer_id, lock=True)
    if int(wallet.balance_pesewas or 0) < amt:
        raise ValueError("Insufficient KFarmer Credit balance.")
    wallet.balance_pesewas = int(wallet.balance_pesewas or 0) - amt
    wallet.escrow_held_pesewas = int(wallet.escrow_held_pesewas or 0) + amt

    post_double_entry(
        event_type="ESCROW_HOLD",
        reference=f"LDG_HOLD_{order_id}_{pay_ref}",
        order_id=order_id,
        currency=currency,
        legs=[
            (f"USER_WALLET:{buyer_id}", "DEBIT", amt),
            (f"ESCROW_POOL:{order_id}", "CREDIT", amt),
        ],
        note=f"Wallet escrow hold for Order #{order_id}",
    )

    db.session.add(
        WalletTransaction(
            wallet_id=wallet.id,
            user_id=buyer_id,
            order_id=order_id,
            tx_type="ESCROW_HOLD",
            amount_pesewas=-amt,
            balance_after_pesewas=wallet.balance_pesewas,
            currency=currency,
            provider="kfarmer_credit",
            payment_channel="kfarmer_credit",
            reference=pay_ref,
            status="completed",
            note=f"Escrow funded for Order #{order_id}",
        )
    )
    return wallet


def record_escrow_hold_external(buyer_id, order_id, total_pesewas, provider_label, channel, phone_e164, currency="GHS"):
    """Record confirmed external MoMo/Paystack payment into Escrow Pool."""
    amt = int(total_pesewas)
    if amt <= 0:
        raise ValueError("Escrow amount must be positive.")
    wallet = get_or_create_wallet(buyer_id, lock=True)
    wallet.escrow_held_pesewas = int(wallet.escrow_held_pesewas or 0) + amt
    ref = f"ESC_{order_id}_{uuid.uuid4().hex[:8]}"

    post_double_entry(
        event_type="ESCROW_HOLD",
        reference=f"LDG_{ref}",
        order_id=order_id,
        currency=currency,
        legs=[
            (f"EXTERNAL_COLLECTION:{provider_label}", "DEBIT", amt),
            (f"ESCROW_POOL:{order_id}", "CREDIT", amt),
        ],
        note=f"External escrow hold ({channel}) for Order #{order_id}",
    )

    db.session.add(
        WalletTransaction(
            wallet_id=wallet.id,
            user_id=buyer_id,
            order_id=order_id,
            tx_type="ESCROW_HOLD",
            amount_pesewas=amt,
            balance_after_pesewas=int(wallet.balance_pesewas or 0),
            currency=currency,
            provider=provider_label,
            payment_channel=channel,
            phone_enc=encrypt_text(phone_e164, aad=f"wtx:{buyer_id}") if phone_e164 else None,
            reference=ref,
            status="completed",
            note=f"Escrow held ({channel}) for Order #{order_id}",
        )
    )
    return wallet


def record_escrow_release(order, seller_uid, order_code, now_utc):
    """Release escrow funds in deadlock-free wallet lock order with double-entry settlement."""
    if order.payment_status in ("released", "paid_cod"):
        return
    total = int(order.total_pesewas or 0)
    fee = max(0, min(total, int(order.platform_fee_pesewas or 0)))
    net = max(0, total - fee)
    currency = getattr(order, "currency", "GHS") or "GHS"

    if order.payment_status == "escrow_held" and seller_uid:
        wallets = lock_wallets_ordered([order.buyer_id, seller_uid])
        buyer_wallet = wallets[int(order.buyer_id)]
        seller_wallet = wallets[int(seller_uid)]

        buyer_wallet.escrow_held_pesewas = max(0, int(buyer_wallet.escrow_held_pesewas or 0) - total)
        seller_wallet.balance_pesewas = int(seller_wallet.balance_pesewas or 0) + net

        legs = [(f"ESCROW_POOL:{order.id}", "DEBIT", total)]
        if net > 0:
            legs.append((f"USER_WALLET:{seller_uid}", "CREDIT", net))
        if fee > 0:
            legs.append(("PLATFORM_REVENUE", "CREDIT", fee))

        post_double_entry(
            event_type="ESCROW_RELEASE",
            reference=f"LDG_REL_{order.id}_{uuid.uuid4().hex[:8]}",
            order_id=order.id,
            currency=currency,
            legs=legs,
            note=f"Escrow release for {order_code}",
        )

        db.session.add(
            WalletTransaction(
                wallet_id=seller_wallet.id,
                user_id=seller_uid,
                order_id=order.id,
                tx_type="ESCROW_RELEASE",
                amount_pesewas=net,
                balance_after_pesewas=seller_wallet.balance_pesewas,
                currency=currency,
                provider=order.payment_method or "kfarmer_credit",
                payment_channel="kfarmer_credit",
                reference=f"REL_{order.id}_{uuid.uuid4().hex[:8]}",
                status="completed",
                note=f"Escrow released for {order_code}",
            )
        )
        if fee > 0:
            db.session.add(
                WalletTransaction(
                    wallet_id=seller_wallet.id,
                    user_id=seller_uid,
                    order_id=order.id,
                    tx_type="PLATFORM_FEE",
                    amount_pesewas=-fee,
                    balance_after_pesewas=seller_wallet.balance_pesewas,
                    currency=currency,
                    provider="kfarmer",
                    payment_channel="platform_fee",
                    reference=f"FEE_{order.id}_{uuid.uuid4().hex[:8]}",
                    status="completed",
                    note=f"Platform fee for {order_code}",
                )
            )
        order.payment_status = "released"
        order.escrow_released_at = now_utc
    else:
        method = order.payment_method or "cod"
        order.payment_status = "paid_cod" if method == "cod" else "released"
        if method != "cod":
            order.escrow_released_at = now_utc
        if seller_uid and total > 0 and not LedgerTransaction.query.filter_by(order_id=order.id, event_type="COD_SETTLEMENT").first():
            post_double_entry(
                event_type="COD_SETTLEMENT",
                reference=f"LDG_COD_{order.id}_{uuid.uuid4().hex[:8]}",
                order_id=order.id,
                currency=currency,
                legs=[
                    (f"COD_BUYER:{order.buyer_id}", "DEBIT", total),
                    (f"COD_SELLER:{seller_uid}", "CREDIT", total),
                ],
                note=f"COD settlement for {order_code}",
            )


def record_escrow_refund(order, order_code, reason):
    """Refund escrow funds to buyer wallet with balanced double-entry ledger."""
    if order.payment_status != "escrow_held":
        return False
    total = int(order.total_pesewas or 0)
    currency = getattr(order, "currency", "GHS") or "GHS"
    buyer_wallet = get_or_create_wallet(order.buyer_id, lock=True)
    buyer_wallet.escrow_held_pesewas = max(0, int(buyer_wallet.escrow_held_pesewas or 0) - total)
    buyer_wallet.balance_pesewas = int(buyer_wallet.balance_pesewas or 0) + total

    post_double_entry(
        event_type="REFUND",
        reference=f"LDG_RFD_{order.id}_{uuid.uuid4().hex[:8]}",
        order_id=order.id,
        currency=currency,
        legs=[
            (f"ESCROW_POOL:{order.id}", "DEBIT", total),
            (f"USER_WALLET:{order.buyer_id}", "CREDIT", total),
        ],
        note=f"Escrow refund for {order_code}: {reason}",
    )

    db.session.add(
        WalletTransaction(
            wallet_id=buyer_wallet.id,
            user_id=order.buyer_id,
            order_id=order.id,
            tx_type="REFUND",
            amount_pesewas=total,
            balance_after_pesewas=buyer_wallet.balance_pesewas,
            currency=currency,
            provider=order.payment_method or "kfarmer_credit",
            payment_channel="kfarmer_credit",
            reference=f"RFD_{order.id}_{uuid.uuid4().hex[:8]}",
            status="completed",
            note=f"Escrow refund for {order_code}: {reason}"[:255],
        )
    )
    order.payment_status = "refunded"
    return True


def record_ad_boost_charge(user_id, product_id, product_name, tier, cost_pesewas, currency="GHS"):
    """Charge user wallet for ad boost with double-entry ledger."""
    amt = int(cost_pesewas)
    if amt <= 0:
        raise ValueError("Boost cost must be positive.")
    wallet = get_or_create_wallet(user_id, lock=True)
    if int(wallet.balance_pesewas or 0) < amt:
        raise ValueError("Insufficient KFarmer Credit balance.")
    wallet.balance_pesewas = int(wallet.balance_pesewas or 0) - amt
    ref = f"BST_{product_id}_{uuid.uuid4().hex[:8]}"

    post_double_entry(
        event_type="AD_BOOST",
        reference=f"LDG_{ref}",
        currency=currency,
        legs=[
            (f"USER_WALLET:{user_id}", "DEBIT", amt),
            ("PLATFORM_REVENUE", "CREDIT", amt),
        ],
        note=f"Featured boost ({tier}) for {product_name}",
    )

    db.session.add(
        WalletTransaction(
            wallet_id=wallet.id,
            user_id=user_id,
            order_id=None,
            tx_type="AD_BOOST",
            amount_pesewas=-amt,
            balance_after_pesewas=wallet.balance_pesewas,
            currency=currency,
            provider="kfarmer_credit",
            payment_channel="kfarmer_credit",
            reference=ref,
            status="completed",
            note=f"Featured boost ({tier}) for {product_name}"[:255],
        )
    )
    return wallet
