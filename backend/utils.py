import os
import re
import json
import time
import uuid
import logging
import threading
import unicodedata
import jwt
from collections import deque
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import request, jsonify
from models import db, User, TokenBlocklist, IdempotencyRecord

SECRET_KEY = os.environ.get("JWT_SECRET_KEY", "kfarmer_super_secret_phase3_v2")

# --- OBSERVABILITY & STRUCTURED JSON LOGGING (Invariant 9) ---
class JsonLogFormatter(logging.Formatter):
    def format(self, record):
        log_obj = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", request.headers.get("X-Trace-Id", str(uuid.uuid4())) if request else None)
        }
        if record.exc_info:
            log_obj["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_obj)

logger = logging.getLogger("kfarmer_backend")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

if (os.environ.get("APP_ENV") == "production" or os.environ.get("RENDER")) and SECRET_KEY == "kfarmer_super_secret_phase3_v2":
    logger.warning("SECURITY WARNING: Using default fallback JWT_SECRET_KEY in production. Configure JWT_SECRET_KEY in environment.")


# --- UNICODE HOMOGRAPH ATTACK DEFENSE (Invariant 2) ---
def normalize_unicode(text):
    """Normalize strings to NFKC to neutralize visually identical homograph spoofing."""
    if text is None:
        return None
    return unicodedata.normalize("NFKC", str(text).strip())


# --- E.164 GLOBAL TELEPHONE IDENTITY NORMALIZATION (Invariant 7) ---
def normalize_phone_e164(phone_str):
    """
    Normalizes Ghanaian and international phone numbers into strict E.164 (+233...).
    Rejects invalid lengths and non-numeric garbage.
    """
    if not phone_str:
        return None
    cleaned = re.sub(r"[^\d+]", "", str(phone_str).strip())
    # Handle Ghana domestic prefixes (024, 055, etc.)
    if cleaned.startswith("0") and len(cleaned) == 10:
        return "+233" + cleaned[1:]
    elif cleaned.startswith("233") and len(cleaned) == 12:
        return "+" + cleaned
    elif cleaned.startswith("+233") and len(cleaned) == 13:
        return cleaned
    elif cleaned.startswith("+") and len(cleaned) >= 8:
        return cleaned
    raise ValueError(f"Invalid telephone number: '{phone_str}'. Must be valid E.164 format (+233...).")


# --- TOKEN LIFECYCLE (Cryptographic UUID jti) ---
def generate_tokens(user_id, role):
    now_utc = datetime.now(timezone.utc)
    access_token = jwt.encode(
        {
            "exp": now_utc + timedelta(hours=24),
            "iat": now_utc,
            "sub": str(user_id),
            "role": role.value if hasattr(role, "value") else str(role),
            "type": "access",
            "jti": f"acc_{uuid.uuid4().hex}",
        },
        SECRET_KEY,
        algorithm="HS256",
    )
    refresh_token = jwt.encode(
        {
            "exp": now_utc + timedelta(days=14),
            "iat": now_utc,
            "sub": str(user_id),
            "type": "refresh",
            "jti": f"ref_{uuid.uuid4().hex}",
        },
        SECRET_KEY,
        algorithm="HS256",
    )
    return access_token, refresh_token


def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
        if not token:
            return jsonify({"error": "Authorization token required"}), 401
        try:
            data = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
            if (
                data.get("type") != "access"
                or TokenBlocklist.query.filter_by(jti=data.get("jti")).first()
            ):
                return jsonify({"error": "Token has been revoked or is invalid"}), 401
            current_user = User.query.get(int(data["sub"]))
            if not current_user or not current_user.is_active or getattr(current_user, "is_deleted", False):
                return jsonify({"error": "Account is inactive or deleted"}), 403
        except Exception:
            return jsonify({"error": "Invalid or expired token"}), 401
        return f(current_user, *args, **kwargs)
    return decorated


# --- NETWORK RESILIENCE & IDEMPOTENCY KEY (Invariant 6) ---
def require_idempotency(f):
    """
    Enforces Idempotency-Key header on critical mutating endpoints.
    Caches successful status and body to replay on mobile retries without duplicate side effects.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        idem_key = request.headers.get("Idempotency-Key")
        if idem_key:
            idem_key = normalize_unicode(idem_key)
            existing = IdempotencyRecord.query.filter_by(idempotency_key=idem_key).first()
            if existing:
                try:
                    cached_data = json.loads(existing.response_body)
                    return jsonify(cached_data), existing.status_code
                except Exception:
                    return existing.response_body, existing.status_code

        response = f(*args, **kwargs)

        if idem_key and isinstance(response, tuple) and len(response) >= 2:
            resp_obj, status_code = response[0], response[1]
            if 200 <= status_code < 300:
                try:
                    body_str = resp_obj.get_data(as_text=True) if hasattr(resp_obj, "get_data") else json.dumps(resp_obj)
                    rec = IdempotencyRecord(
                        idempotency_key=idem_key,
                        endpoint=request.path,
                        status_code=status_code,
                        response_body=body_str
                    )
                    db.session.add(rec)
                    db.session.commit()
                except Exception as ex:
                    logger.warning(f"Failed to record idempotency: {ex}")
        return response
    return decorated


# --- KEYSET (CURSOR) PAGINATION PHYSICS (Invariant 8) ---
def paginate_keyset(query, id_column, last_id=None, limit=20):
    """
    Executes Keyset (Cursor) Pagination strictly banning LIMIT ... OFFSET.
    WHERE id < :last_id ORDER BY id DESC LIMIT :limit
    """
    limit = min(max(int(limit or 20), 1), 100)
    if last_id is not None and int(last_id) > 0:
        query = query.filter(id_column < int(last_id))
    return query.order_by(id_column.desc()).limit(limit).all()


# --- THREAD-SAFE BOUNDED SLIDING-WINDOW RATE LIMITER (Invariant 1 & 5) ---
_RATE_BUCKETS = {}
_RATE_LOCK = threading.Lock()
_MAX_RATE_KEYS = 10000


def rate_limit(max_requests, window_seconds, scope="default"):
    """Enforce per-IP sliding-window rate limits with bounded memory."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if os.environ.get("DISABLE_RATE_LIMIT") == "1":
                return f(*args, **kwargs)

            client_ip = request.remote_addr or "unknown"
            key = (scope, client_ip)
            now = time.monotonic()
            cutoff = now - window_seconds

            with _RATE_LOCK:
                if len(_RATE_BUCKETS) >= _MAX_RATE_KEYS:
                    _RATE_BUCKETS.clear()

                bucket = _RATE_BUCKETS.get(key)
                if bucket is None:
                    bucket = deque()
                    _RATE_BUCKETS[key] = bucket

                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()

                if len(bucket) >= max_requests:
                    retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
                    logger.warning(f"Rate limit exceeded for scope={scope} ip={client_ip}")
                    resp = jsonify({"error": "Too many requests. Please wait before trying again."})
                    resp.headers["Retry-After"] = str(retry_after)
                    return resp, 429

                bucket.append(now)

            return f(*args, **kwargs)
        return wrapped
    return decorator
