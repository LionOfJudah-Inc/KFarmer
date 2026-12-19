import hashlib
import hmac
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app, has_app_context

_REF_RE = re.compile(r"^[A-Za-z0-9_-]{6,100}$")


def get_platform_fee_bps():
    """Return platform fee in basis points (clamped 0..2000)."""
    raw = os.environ.get("PLATFORM_FEE_BPS", "0").strip()
    try:
        bps = int(raw)
    except Exception:
        bps = 0
    return max(0, min(2000, bps))


def compute_platform_fee(amount_pesewas):
    """Calculate platform fee in integer pesewas using PLATFORM_FEE_BPS."""
    amt = max(0, int(amount_pesewas or 0))
    bps = get_platform_fee_bps()
    if bps <= 0 or amt <= 0:
        return 0
    return int((amt * bps) // 10000)


def _paystack_secret():
    if has_app_context():
        return (current_app.config.get("PAYSTACK_SECRET_KEY") or "").strip()
    return os.environ.get("PAYSTACK_SECRET_KEY", "").strip()


def has_paystack_config():
    return bool(_paystack_secret())


def is_sandbox_allowed():
    if has_app_context():
        return bool(current_app.config.get("ALLOW_SANDBOX_PAYMENTS"))
    return False


def get_payment_mode():
    if has_paystack_config():
        return "live"
    return "sandbox" if is_sandbox_allowed() else "unconfigured"


def generate_delivery_code():
    """Generate a cryptographically secure 6-digit handover confirmation code."""
    return f"{secrets.randbelow(900000) + 100000}"


def is_valid_payment_reference(reference):
    return bool(reference and _REF_RE.fullmatch(str(reference).strip()))


def initialize_mobile_money_charge(email, amount_pesewas, reference, phone, provider, callback_url=None):
    """Initialize Mobile Money collection via Paystack or local dev Sandbox."""
    prov_norm = (provider or "mtn_momo").strip().lower()
    if prov_norm not in ("mtn_momo", "telecel_cash"):
        prov_norm = "mtn_momo"
    amt = int(amount_pesewas)
    if amt <= 0:
        raise ValueError("Charge amount must be positive.")

    secret_key = _paystack_secret()
    if not secret_key:
        if not is_sandbox_allowed():
            raise RuntimeError("Payment gateway is not configured in this environment.")
        label = "MTN MoMo" if prov_norm == "mtn_momo" else "Telecel Cash"
        return {
            "mode": "sandbox",
            "reference": reference,
            "authorization_url": None,
            "status": "pending",
            "provider": prov_norm,
            "prompt_message": (
                f"Sandbox {label} prompt ready for {phone} (GH₵ {amt / 100:.2f}). "
                "Tap 'Approve Sandbox Payment' to simulate confirmation."
            ),
        }

    telco_code = "mtn" if prov_norm == "mtn_momo" else "vod"
    payload = {
        "email": email,
        "amount": amt,
        "currency": "GHS",
        "reference": reference,
        "channels": ["mobile_money"],
        "metadata": {
            "provider": prov_norm,
            "telco_code": telco_code,
            "phone": phone,
        },
    }
    if callback_url:
        payload["callback_url"] = callback_url

    req = urllib.request.Request(
        "https://api.paystack.co/transaction/initialize",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {secret_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    if not parsed.get("status"):
        raise ValueError(parsed.get("message") or "Paystack initialization failed.")
    data = parsed.get("data") or {}
    return {
        "mode": "live",
        "reference": data.get("reference") or reference,
        "authorization_url": data.get("authorization_url"),
        "status": "pending",
        "provider": prov_norm,
        "prompt_message": "Complete the Mobile Money checkout via Paystack.",
    }


def verify_paystack_transaction(reference):
    """Verify a Paystack transaction reference strictly and return paid/amount/currency."""
    ref = str(reference or "").strip()
    if not is_valid_payment_reference(ref):
        return {"paid": False, "amount_pesewas": 0, "currency": "", "status": "invalid_reference"}
    secret_key = _paystack_secret()
    if not secret_key:
        return {"paid": False, "amount_pesewas": 0, "currency": "", "status": "unconfigured"}
    encoded_ref = urllib.parse.quote(ref, safe="")
    req = urllib.request.Request(
        f"https://api.paystack.co/transaction/verify/{encoded_ref}",
        headers={"Authorization": f"Bearer {secret_key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
        data = parsed.get("data") or {}
        paid = bool(parsed.get("status") and data.get("status") == "success")
        return {
            "paid": paid,
            "amount_pesewas": int(data.get("amount") or 0),
            "currency": str(data.get("currency") or "").upper(),
            "status": data.get("status") or "unknown",
        }
    except Exception:
        return {"paid": False, "amount_pesewas": 0, "currency": "", "status": "error"}


def verify_paystack_webhook_signature(raw_body, signature_header):
    """Verify HMAC-SHA512 signature sent by Paystack in X-Paystack-Signature."""
    secret_key = _paystack_secret()
    if not secret_key or not signature_header:
        return False
    digest = hmac.new(secret_key.encode("utf-8"), raw_body or b"", hashlib.sha512).hexdigest()
    return hmac.compare_digest(digest, str(signature_header).strip())
