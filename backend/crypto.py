import base64
import hashlib
import hmac
import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app, has_app_context

from config import DEV_PII_KEK

_TEXT_PREFIX = "enc:v1:"
_BLOB_MAGIC = b"KFENC1"


def _get_kek():
    """Return the active 32-byte Key Encryption Key from app config or dev fallback."""
    if has_app_context():
        kek = current_app.config.get("PII_MASTER_KEY")
        if kek:
            return kek
    return DEV_PII_KEK


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _b64d(txt):
    return base64.urlsafe_b64decode(txt.encode("ascii"))


def encrypt_text(plaintext, aad="pii"):
    """Encrypt sensitive text using AES-256-GCM envelope encryption (per-value random DEK)."""
    if plaintext is None:
        return None
    raw = str(plaintext).encode("utf-8")
    kek = _get_kek()
    dek = AESGCM.generate_key(bit_length=256)
    wrap_nonce = os.urandom(12)
    data_nonce = os.urandom(12)
    aad_bytes = str(aad or "pii").encode("utf-8")

    wrapped_dek = AESGCM(kek).encrypt(wrap_nonce, dek, b"dek:" + aad_bytes)
    ciphertext = AESGCM(dek).encrypt(data_nonce, raw, aad_bytes)
    return (
        f"{_TEXT_PREFIX}{_b64e(wrap_nonce)}:{_b64e(wrapped_dek)}:"
        f"{_b64e(data_nonce)}:{_b64e(ciphertext)}"
    )


def decrypt_text(token, aad="pii"):
    """Decrypt an AES-256-GCM envelope-encrypted text token and verify AAD."""
    if token is None:
        return None
    txt = str(token)
    if not txt.startswith(_TEXT_PREFIX):
        return txt
    parts = txt[len(_TEXT_PREFIX):].split(":")
    if len(parts) != 4:
        raise ValueError("Malformed encrypted text envelope.")
    wrap_nonce = _b64d(parts[0])
    wrapped_dek = _b64d(parts[1])
    data_nonce = _b64d(parts[2])
    ciphertext = _b64d(parts[3])

    kek = _get_kek()
    aad_bytes = str(aad or "pii").encode("utf-8")
    dek = AESGCM(kek).decrypt(wrap_nonce, wrapped_dek, b"dek:" + aad_bytes)
    plaintext = AESGCM(dek).decrypt(data_nonce, ciphertext, aad_bytes)
    return plaintext.decode("utf-8")


def encrypt_bytes(raw_bytes, aad="blob"):
    """Encrypt binary payload using AES-256-GCM envelope encryption."""
    if raw_bytes is None:
        return None
    kek = _get_kek()
    dek = AESGCM.generate_key(bit_length=256)
    wrap_nonce = os.urandom(12)
    data_nonce = os.urandom(12)
    aad_bytes = str(aad or "blob").encode("utf-8")

    wrapped_dek = AESGCM(kek).encrypt(wrap_nonce, dek, b"dek:" + aad_bytes)
    ciphertext = AESGCM(dek).encrypt(data_nonce, raw_bytes, aad_bytes)
    header = struct.pack(">6sB12sH12s", _BLOB_MAGIC, 1, wrap_nonce, len(wrapped_dek), data_nonce)
    return header + wrapped_dek + ciphertext


def decrypt_bytes(blob, aad="blob"):
    """Decrypt an AES-256-GCM envelope-encrypted binary payload."""
    if blob is None:
        return None
    if not blob.startswith(_BLOB_MAGIC):
        return blob
    fixed_len = struct.calcsize(">6sB12sH12s")
    if len(blob) < fixed_len:
        raise ValueError("Malformed encrypted binary envelope.")
    magic, version, wrap_nonce, wrapped_len, data_nonce = struct.unpack(">6sB12sH12s", blob[:fixed_len])
    if magic != _BLOB_MAGIC or version != 1:
        raise ValueError("Unsupported encrypted binary envelope version.")
    wrapped_dek = blob[fixed_len : fixed_len + wrapped_len]
    ciphertext = blob[fixed_len + wrapped_len :]

    kek = _get_kek()
    aad_bytes = str(aad or "blob").encode("utf-8")
    dek = AESGCM(kek).decrypt(wrap_nonce, wrapped_dek, b"dek:" + aad_bytes)
    return AESGCM(dek).decrypt(data_nonce, ciphertext, aad_bytes)


def blind_index(value, purpose="phone"):
    """Compute a deterministic HMAC-SHA256 blind index for exact lookup of encrypted PII."""
    if value is None or str(value) == "":
        return None
    kek = _get_kek()
    index_key = hashlib.sha256(kek + b"|blind_index|" + str(purpose).encode("utf-8")).digest()
    return hmac.new(index_key, str(value).encode("utf-8"), hashlib.sha256).hexdigest()
