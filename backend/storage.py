import hashlib
import json
import os
import re
import time
import urllib.request
import uuid

from crypto import decrypt_bytes, encrypt_bytes
from models import UploadedDocument, db

_SAFE_LOCAL_PROD_RE = re.compile(r"^prod_(\d+)_[A-Za-z0-9_.-]+$")


def has_cloudinary_config():
    """Return True when Cloudinary credentials are configured in the environment."""
    return bool(
        os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
        and os.environ.get("CLOUDINARY_API_KEY", "").strip()
        and os.environ.get("CLOUDINARY_API_SECRET", "").strip()
    )


def resolve_media_url(ref):
    """Resolve either an allowed Cloudinary HTTPS URL or internal /api/media/ token."""
    val = (ref or "").strip()
    if not val:
        return None
    if val.startswith("https://res.cloudinary.com/") or val.startswith("/"):
        return val
    return f"/api/media/{val}"


def is_valid_product_image_ref(ref, seller_id=None):
    """Validate allowed product image references scoped to configured Cloudinary cloud or seller prefix."""
    val = (ref or "").strip()
    if not val:
        return False
    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
    if val.startswith("https://res.cloudinary.com/"):
        if cloud_name:
            return val.startswith(f"https://res.cloudinary.com/{cloud_name}/image/upload/")
        return False
    m = _SAFE_LOCAL_PROD_RE.fullmatch(val)
    if not m:
        return False
    if seller_id is not None and int(m.group(1)) != int(seller_id):
        return False
    return True


def upload_image_to_cloud(raw_bytes, filename, content_type="image/jpeg", folder="kfarmer/products"):
    """Upload sanitized binary image bytes to Cloudinary via signed HTTPS multipart POST."""
    if not has_cloudinary_config() or not raw_bytes:
        return None

    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
    api_key = os.environ.get("CLOUDINARY_API_KEY", "").strip()
    api_secret = os.environ.get("CLOUDINARY_API_SECRET", "").strip()
    timestamp = str(int(time.time()))

    params_to_sign = f"folder={folder}&timestamp={timestamp}{api_secret}"
    signature = hashlib.sha1(params_to_sign.encode("utf-8")).hexdigest()

    boundary = f"----KFarmerBoundary{uuid.uuid4().hex}"
    fields = {
        "api_key": api_key,
        "folder": folder,
        "timestamp": timestamp,
        "signature": signature,
    }

    body_parts = []
    for k, v in fields.items():
        body_parts.append(f"--{boundary}\r\n".encode("utf-8"))
        body_parts.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))

    safe_name = (filename or "upload.jpg").replace('"', "_")
    body_parts.append(f"--{boundary}\r\n".encode("utf-8"))
    body_parts.append(
        (
            f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    body_parts.append(raw_bytes)
    body_parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    payload = b"".join(body_parts)

    upload_url = f"https://api.cloudinary.com/v1_1/{cloud_name}/image/upload"
    req = urllib.request.Request(
        upload_url,
        data=payload,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
        secure_url = (parsed.get("secure_url") or "").strip()
        if secure_url.startswith(f"https://res.cloudinary.com/{cloud_name}/"):
            return {"url": secure_url, "provider": "cloudinary"}
    except Exception:
        return None
    return None


def store_document(filename, raw_bytes, content_type, owner_user_id=None, scope="public_product", encrypt=False, thread_id=None):
    """Store sanitized upload bytes in database (encrypted with AES-256-GCM for private scopes)."""
    payload = encrypt_bytes(raw_bytes, aad=f"doc:{scope}:{filename}") if encrypt else raw_bytes
    doc = UploadedDocument.query.filter_by(filename=filename).first()
    if doc:
        doc.data = payload
        doc.content_type = content_type
        doc.owner_user_id = owner_user_id
        doc.scope = scope
        doc.thread_id = thread_id
        doc.is_encrypted = bool(encrypt)
    else:
        doc = UploadedDocument(
            filename=filename,
            owner_user_id=owner_user_id,
            scope=scope,
            thread_id=thread_id,
            content_type=content_type,
            is_encrypted=bool(encrypt),
            data=payload,
        )
        db.session.add(doc)
    return doc


def read_document_bytes(doc):
    """Return plaintext bytes for an UploadedDocument, decrypting if AES-256-GCM encrypted."""
    if not doc:
        return None
    if doc.is_encrypted:
        return decrypt_bytes(doc.data, aad=f"doc:{doc.scope}:{doc.filename}")
    return doc.data
