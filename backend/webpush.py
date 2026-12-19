"""Standards-compliant Web Push (RFC 8291 aes128gcm + RFC 8292 VAPID ES256).

Uses only already-installed ``cryptography``, ``PyJWT``, and Python stdlib.
"""

import base64
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
import jwt

from models import OutboxMessage, PushSubscription, db
from observability import logger

_DEFAULT_VAPID_SUBJECT = "mailto:supportkfarmer@gmail.com"
_RECORD_SIZE = 4096


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(val: str) -> bytes:
    cleaned = (val or "").strip()
    if not cleaned:
        raise ValueError("Empty base64url value")
    padding = "=" * (-len(cleaned) % 4)
    return base64.urlsafe_b64decode(cleaned + padding)


def _public_key_to_uncompressed_bytes(pub_key) -> bytes:
    return pub_key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )


def generate_vapid_keys():
    """Generate a fresh ECDSA P-256 VAPID keypair as (public_b64url, private_b64url)."""
    priv = ec.generate_private_key(ec.SECP256R1())
    priv_num = priv.private_numbers().private_value
    priv_raw = priv_num.to_bytes(32, byteorder="big")
    pub_raw = _public_key_to_uncompressed_bytes(priv.public_key())
    return _b64url_encode(pub_raw), _b64url_encode(priv_raw)


def _parse_private_key(raw_priv: str):
    cleaned = (raw_priv or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("-----BEGIN"):
        normalized = cleaned.replace("\\n", "\n")
        return serialization.load_pem_private_key(normalized.encode("utf-8"), password=None)
    # 64-char hex scalar
    if len(cleaned) == 64:
        try:
            raw_bytes = bytes.fromhex(cleaned)
            if len(raw_bytes) == 32:
                return ec.derive_private_key(
                    int.from_bytes(raw_bytes, "big"), ec.SECP256R1()
                )
        except ValueError:
            pass
    # Base64url / standard base64 32-byte scalar or DER key
    for decoder in (_b64url_decode, base64.b64decode):
        try:
            raw_bytes = decoder(cleaned if decoder is _b64url_decode else cleaned + "=" * (-len(cleaned) % 4))
            if len(raw_bytes) == 32:
                return ec.derive_private_key(
                    int.from_bytes(raw_bytes, "big"), ec.SECP256R1()
                )
            return serialization.load_der_private_key(raw_bytes, password=None)
        except Exception:
            continue
    return None


def load_vapid_keys():
    """Return (private_key_obj, public_b64url, subject) or (None, None, None)."""
    raw_priv = (os.environ.get("VAPID_PRIVATE_KEY") or "").strip()
    if not raw_priv:
        return None, None, None
    try:
        priv_key = _parse_private_key(raw_priv)
    except Exception as exc:
        logger.warning(f"Invalid VAPID_PRIVATE_KEY configuration: {exc}")
        return None, None, None
    if not isinstance(priv_key, ec.EllipticCurvePrivateKey):
        return None, None, None

    derived_pub_b64 = _b64url_encode(_public_key_to_uncompressed_bytes(priv_key.public_key()))
    env_pub = (os.environ.get("VAPID_PUBLIC_KEY") or "").strip()
    if env_pub:
        try:
            env_pub_bytes = _b64url_decode(env_pub)
            if len(env_pub_bytes) != 65 or env_pub_bytes[0] != 4:
                return None, None, None
            pub_b64 = _b64url_encode(env_pub_bytes)
        except Exception:
            return None, None, None
    else:
        pub_b64 = derived_pub_b64

    subject = (os.environ.get("VAPID_SUBJECT") or _DEFAULT_VAPID_SUBJECT).strip() or _DEFAULT_VAPID_SUBJECT
    if not (subject.startswith("mailto:") or subject.startswith("https://")):
        subject = _DEFAULT_VAPID_SUBJECT
    return priv_key, pub_b64, subject


def get_configured_vapid_public_key() -> str:
    """Return the configured VAPID public key (base64url) only when both keys are valid."""
    _, pub_b64, _ = load_vapid_keys()
    return pub_b64 or ""


def is_web_push_configured() -> bool:
    """Return True when valid VAPID keys are configured for Web Push delivery."""
    return bool(get_configured_vapid_public_key())


def encrypt_web_push_payload(payload_bytes: bytes, p256dh_b64: str, auth_b64: str) -> bytes:
    """Encrypt a Web Push payload per RFC 8291 (aes128gcm content encoding)."""
    ua_pub_bytes = _b64url_decode(p256dh_b64)
    if len(ua_pub_bytes) != 65 or ua_pub_bytes[0] != 4:
        raise ValueError("Subscriber p256dh key must be a 65-byte uncompressed P-256 point.")
    auth_secret = _b64url_decode(auth_b64)
    if len(auth_secret) < 16:
        raise ValueError("Subscriber auth secret must be at least 16 bytes.")

    ua_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_bytes)
    as_private = ec.generate_private_key(ec.SECP256R1())
    as_pub_bytes = _public_key_to_uncompressed_bytes(as_private.public_key())
    ecdh_secret = as_private.exchange(ec.ECDH(), ua_public)

    salt = os.urandom(16)

    # RFC 8291 Section 3.3 / 3.4 key derivation
    key_info = b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_secret,
        info=key_info,
    ).derive(ecdh_secret)

    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)

    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)

    # Single final record with delimiter byte 0x02 (RFC 8188)
    padded_plaintext = bytes(payload_bytes) + b"\x02"
    ciphertext = AESGCM(cek).encrypt(nonce, padded_plaintext, None)

    header = salt + struct.pack(">I", _RECORD_SIZE) + struct.pack("B", len(as_pub_bytes)) + as_pub_bytes
    return header + ciphertext


def build_vapid_authorization(endpoint: str, private_key, public_b64url: str, subject: str) -> str:
    """Build RFC 8292 Authorization header: ``vapid t=<jwt>, k=<public_key>``."""
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Push endpoint must use HTTPS.")
    audience = f"{parsed.scheme}://{parsed.netloc}"
    claims = {
        "aud": audience,
        "exp": int(time.time()) + (12 * 3600),
        "sub": subject,
    }
    pem_priv = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    token = jwt.encode(claims, pem_priv, algorithm="ES256")
    if isinstance(token, bytes):
        token = token.decode("ascii")
    return f"vapid t={token}, k={public_b64url}"


def send_web_push_to_subscription(sub, title: str, body: str, url: str = "/"):
    """Send an encrypted Web Push message to one PushSubscription row.

    Returns a tuple ``(status_label, http_code)`` where ``status_label`` is one of
    ``"ok"``, ``"gone"`` (404/410), or ``"error"``.
    """
    priv_key, pub_b64, subject = load_vapid_keys()
    if not priv_key or not pub_b64:
        return "error", 0
    if not sub or not sub.endpoint or not sub.p256dh or not sub.auth:
        return "gone", 410

    payload_dict = {
        "title": str(title or "KFarmer Alert")[:120],
        "body": str(body or "")[:240],
        "url": str(url or "/")[:240],
    }
    payload_bytes = json.dumps(payload_dict).encode("utf-8")
    encrypted = encrypt_web_push_payload(payload_bytes, sub.p256dh, sub.auth)
    auth_header = build_vapid_authorization(sub.endpoint, priv_key, pub_b64, subject)

    req = urllib.request.Request(
        sub.endpoint,
        data=encrypted,
        headers={
            "Authorization": auth_header,
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(encrypted)),
            "TTL": "86400",
            "Urgency": "high",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            code = int(getattr(resp, "status", 200))
            if 200 <= code < 300:
                return "ok", code
            if code in (404, 410):
                return "gone", code
            return "error", code
    except urllib.error.HTTPError as exc:
        code = int(exc.code or 0)
        if code in (404, 410):
            return "gone", code
        logger.warning(f"Web Push HTTP error status={code} sub_id={getattr(sub, 'id', None)}")
        return "error", code
    except Exception as exc:
        logger.warning(f"Web Push send failed sub_id={getattr(sub, 'id', None)}: {exc}")
        return "error", 0


def send_web_push_to_user(user_id: int, title: str, body: str, url: str = "/") -> bool:
    """Deliver a Web Push alert to all active subscriptions of ``user_id``."""
    subs = PushSubscription.query.filter_by(user_id=int(user_id), is_active=True).all()
    if not subs:
        return True
    if not is_web_push_configured():
        return False

    any_ok = False
    deactivated = 0
    for sub in subs:
        if not sub.p256dh or not sub.auth:
            sub.is_active = False
            deactivated += 1
            continue
        try:
            status, _ = send_web_push_to_subscription(sub, title, body, url=url)
        except Exception as exc:
            logger.warning(f"Web Push crypto/error sub_id={sub.id}: {exc}")
            status = "error"
        if status == "ok":
            any_ok = True
        elif status == "gone":
            sub.is_active = False
            deactivated += 1

    if deactivated:
        db.session.commit()
    return any_ok or (deactivated == len(subs))


def enqueue_web_push(user_id, title: str, body: str, url: str = "/"):
    """Queue a SEND_PUSH outbox message when VAPID keys and an active subscription exist."""
    if not user_id or not is_web_push_configured():
        return None
    uid = int(user_id)
    has_active_sub = PushSubscription.query.filter_by(user_id=uid, is_active=True).first()
    if not has_active_sub:
        return None
    payload = {
        "user_id": uid,
        "title": str(title or "KFarmer Alert")[:120],
        "body": str(body or "")[:240],
        "url": str(url or "/")[:240],
    }
    msg = OutboxMessage(
        event_type="SEND_PUSH",
        payload=json.dumps(payload),
        is_dispatched=False,
    )
    db.session.add(msg)
    return msg


if __name__ == "__main__":
    if "--generate-keys" in sys.argv:
        pub_key, priv_key = generate_vapid_keys()
        sys.stdout.write(f"VAPID_PUBLIC_KEY={pub_key}\n")
        sys.stdout.write(f"VAPID_PRIVATE_KEY={priv_key}\n")
        sys.stdout.write(f"VAPID_SUBJECT={_DEFAULT_VAPID_SUBJECT}\n")
    else:
        sys.stdout.write("Usage: python webpush.py --generate-keys\n")
