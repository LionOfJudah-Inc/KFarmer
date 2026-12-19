from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
import hashlib
import io
import json
import os
import re
import threading
import time
import unicodedata
import uuid

from flask import current_app, g, jsonify, request
import jwt
from PIL import Image, ImageOps
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from models import IdempotencyRecord, TokenBlocklist, User, UserRole, db
from observability import logger
from rls import set_rls_context

try:
    import redis as redis_lib
except ImportError:
    redis_lib = None


# --- HIGH-VOLUME DATA CLASSES WITH __slots__ (Invariant 5) ---
class AuthContext:
    __slots__ = ("user_id", "role", "token_jti", "token_version")

    def __init__(self, user_id, role, token_jti, token_version):
        self.user_id = int(user_id)
        self.role = role
        self.token_jti = token_jti
        self.token_version = int(token_version)


class MoneyValue:
    __slots__ = ("pesewas", "currency")

    def __init__(self, pesewas, currency="GHS"):
        self.pesewas = int(pesewas)
        self.currency = str(currency or "GHS").upper()


class SanitizedUpload:
    __slots__ = ("filename", "content_type", "data", "attachment_type", "size_bytes")

    def __init__(self, filename, content_type, data, attachment_type="file"):
        self.filename = filename
        self.content_type = content_type
        self.data = data
        self.attachment_type = attachment_type
        self.size_bytes = len(data)


class RateDecision:
    __slots__ = ("allowed", "retry_after", "remaining")

    def __init__(self, allowed, retry_after=0, remaining=0):
        self.allowed = bool(allowed)
        self.retry_after = int(retry_after)
        self.remaining = int(remaining)


class CursorPage:
    __slots__ = ("items", "next_cursor", "has_more")

    def __init__(self, items, next_cursor, has_more):
        self.items = items
        self.next_cursor = next_cursor
        self.has_more = bool(has_more)


# --- INPUT SANITIZATION & E.164 PHONE NORMALIZATION (Invariants 2 & 7) ---
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_E164_INTL_RE = re.compile(r"^\+[1-9]\d{7,14}$")
_IDEM_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def normalize_unicode(text):
    """Normalize text with NFKC and strip NUL/control characters to neutralize homographs."""
    if text is None:
        return None
    cleaned = unicodedata.normalize("NFKC", str(text))
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    return cleaned.strip()


def normalize_phone_e164(phone_str):
    """Normalize Ghanaian and international phone numbers strictly into E.164 (+233...)."""
    if phone_str is None or str(phone_str).strip() == "":
        return None
    raw = normalize_unicode(phone_str)
    if re.search(r"[A-Za-z]", raw):
        raise ValueError("Invalid telephone number. Letters are not allowed.")
    has_plus = raw.startswith("+")
    digits_only = re.sub(r"[^\d]", "", raw)
    if "+" in raw[1:]:
        raise ValueError("Invalid telephone number format.")

    if not has_plus and digits_only.startswith("0") and len(digits_only) == 10:
        return "+233" + digits_only[1:]
    if not has_plus and digits_only.startswith("233") and len(digits_only) == 12:
        return "+" + digits_only
    if has_plus and digits_only.startswith("233") and len(digits_only) == 12:
        return "+" + digits_only
    if has_plus and _E164_INTL_RE.fullmatch("+" + digits_only):
        return "+" + digits_only
    raise ValueError(f"Invalid telephone number '{phone_str}'. Must be valid E.164 (+233...).")


def parse_money_pesewas(ghs=None, pesewas=None, allow_zero=False, max_pesewas=100_000_000_000):
    """Parse monetary inputs strictly with Decimal into integer pesewas (rejecting NaN/Inf/floats<=0)."""
    if pesewas is not None and str(pesewas).strip() != "":
        if isinstance(pesewas, bool):
            raise ValueError("Invalid monetary amount.")
        try:
            d_val = Decimal(str(pesewas).strip())
        except (InvalidOperation, ValueError):
            raise ValueError("Invalid monetary amount in pesewas.")
        if not d_val.is_finite() or d_val != d_val.to_integral_value():
            raise ValueError("Pesewas amount must be a finite whole integer.")
        val_p = int(d_val)
    elif ghs is not None and str(ghs).strip() != "":
        if isinstance(ghs, bool):
            raise ValueError("Invalid monetary amount.")
        try:
            d_ghs = Decimal(str(ghs).strip())
        except (InvalidOperation, ValueError):
            raise ValueError("Invalid monetary amount in GHS.")
        if not d_ghs.is_finite():
            raise ValueError("Monetary amount must be finite.")
        if d_ghs.as_tuple().exponent < -2:
            raise ValueError("Monetary amount cannot exceed 2 decimal places (pesewas).")
        val_p = int((d_ghs * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    else:
        raise ValueError("Monetary amount is required.")

    if allow_zero:
        if val_p < 0 or val_p > max_pesewas:
            raise ValueError("Monetary amount is out of allowed range.")
    elif val_p <= 0 or val_p > max_pesewas:
        raise ValueError("Monetary amount must be greater than zero.")
    return val_p


# --- UPLOAD MAGIC-BYTE & PILLOW SANITIZATION (Zero Client MIME Trust) ---
_IMAGE_FORMATS = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpg", "image/jpeg"),
    "WEBP": ("webp", "image/webp"),
}


def _reencode_raster_image(raw_bytes, max_dim=1800):
    """Verify and re-encode raster image via Pillow to strip EXIF & neutralize polyglot payloads."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in _IMAGE_FORMATS:
                raise ValueError("Unsupported image format. Allowed: PNG, JPEG, WEBP.")
            img = ImageOps.exif_transpose(img)
            if img.width > max_dim or img.height > max_dim:
                img.thumbnail((max_dim, max_dim))
            ext, mime = _IMAGE_FORMATS[fmt]
            out = io.BytesIO()
            if fmt == "JPEG":
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.save(out, format="JPEG", quality=88, optimize=True)
            elif fmt == "PNG":
                if img.mode not in ("RGB", "RGBA", "L", "LA"):
                    img = img.convert("RGBA")
                img.save(out, format="PNG", optimize=True)
            else:
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")
                img.save(out, format="WEBP", quality=86)
            return ext, mime, out.getvalue()
    except ValueError:
        raise
    except Exception:
        raise ValueError("Uploaded image file is corrupt or not a valid PNG/JPEG/WEBP image.")


def _detect_non_image_magic(raw_bytes, ext):
    """Verify file magic bytes for PDF/audio/video/text documents without trusting client MIME."""
    if ext == "pdf":
        if raw_bytes.startswith(b"%PDF-"):
            return "pdf", "application/pdf", "file"
        raise ValueError("Invalid PDF file header.")
    if ext == "ogg" and raw_bytes.startswith(b"OggS"):
        return "ogg", "audio/ogg", "audio"
    if ext == "wav" and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        return "wav", "audio/wav", "audio"
    if ext == "mp3" and (raw_bytes.startswith(b"ID3") or (len(raw_bytes) >= 2 and raw_bytes[0] == 0xFF and (raw_bytes[1] & 0xE0) == 0xE0)):
        return "mp3", "audio/mpeg", "audio"
    if ext in ("mp4", "m4a", "mov") and len(raw_bytes) >= 12 and raw_bytes[4:8] == b"ftyp":
        if ext == "m4a":
            return "m4a", "audio/mp4", "audio"
        mime = "video/quicktime" if ext == "mov" else "video/mp4"
        return ext, mime, "video"
    if ext == "webm" and raw_bytes.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm", "video/webm", "video"
    if ext in ("txt", "csv"):
        if b"\x00" in raw_bytes:
            raise ValueError("Binary NUL bytes are not allowed in text files.")
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("Text/CSV files must be valid UTF-8.")
        mime = "text/csv" if ext == "csv" else "text/plain"
        return ext, mime, "file"
    if ext in ("docx", "xlsx") and raw_bytes.startswith(b"PK\x03\x04"):
        mime = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if ext == "docx"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        return ext, mime, "file"
    raise ValueError(f"Unsupported or mismatched file content for '.{ext}'.")


def validate_and_sanitize_upload(file_storage, allowed_kind, max_bytes):
    """Read bounded upload bytes, validate magic/Pillow contents, and derive safe server MIME."""
    if not file_storage or not file_storage.filename:
        raise ValueError("File upload is required.")
    clean_orig = secure_filename(normalize_unicode(file_storage.filename) or "upload")
    ext = clean_orig.rsplit(".", 1)[-1].lower() if "." in clean_orig else ""
    raw_bytes = file_storage.read(max_bytes + 1)
    if not raw_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Uploaded file exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).")

    if allowed_kind == "image":
        if ext not in ("png", "jpg", "jpeg", "webp"):
            raise ValueError("Allowed image types: png, jpg, jpeg, webp.")
        norm_ext, mime, clean_bytes = _reencode_raster_image(raw_bytes)
        base = clean_orig.rsplit(".", 1)[0] if "." in clean_orig else "image"
        return SanitizedUpload(f"{base}.{norm_ext}", mime, clean_bytes, "image")

    if allowed_kind in ("certificate", "evidence"):
        if ext in ("png", "jpg", "jpeg", "webp"):
            norm_ext, mime, clean_bytes = _reencode_raster_image(raw_bytes)
            base = clean_orig.rsplit(".", 1)[0] if "." in clean_orig else "doc"
            return SanitizedUpload(f"{base}.{norm_ext}", mime, clean_bytes, "image")
        if ext == "pdf":
            norm_ext, mime, att = _detect_non_image_magic(raw_bytes, "pdf")
            return SanitizedUpload(clean_orig, mime, raw_bytes, att)
        raise ValueError("Allowed document types: png, jpg, jpeg, webp, pdf.")

    if allowed_kind == "chat":
        if ext in ("png", "jpg", "jpeg", "webp"):
            norm_ext, mime, clean_bytes = _reencode_raster_image(raw_bytes)
            base = clean_orig.rsplit(".", 1)[0] if "." in clean_orig else "photo"
            return SanitizedUpload(f"{base}.{norm_ext}", mime, clean_bytes, "image")
        if ext in ("ogg", "wav", "mp3", "m4a", "mp4", "mov", "webm", "pdf", "txt", "csv", "docx", "xlsx"):
            norm_ext, mime, att = _detect_non_image_magic(raw_bytes, ext)
            if ext == "webm" and b"Opus" in raw_bytes[:512] and b"VP8" not in raw_bytes[:512] and b"VP9" not in raw_bytes[:512]:
                mime = "audio/webm"
                att = "audio"
            return SanitizedUpload(clean_orig, mime, raw_bytes, att)
        raise ValueError("Unsupported chat attachment format.")

    raise ValueError("Invalid upload policy kind.")


# --- RATE LIMITER (Redis Sliding Window + Bounded LRU Memory Fallback) ---
class SlidingWindowRateLimiter:
    """Thread-safe bounded sliding-window limiter with Redis backend support."""

    def __init__(self, max_keys=10000):
        self._lock = threading.Lock()
        self._buckets = OrderedDict()
        self._max_keys = int(max_keys)
        self._redis_clients = {}

    def _get_redis(self, redis_url):
        if not redis_url or redis_lib is None:
            return None
        client = self._redis_clients.get(redis_url)
        if client is None:
            client = redis_lib.Redis.from_url(redis_url, socket_timeout=1.5, decode_responses=True)
            self._redis_clients[redis_url] = client
        return client

    def check(self, scope, identity, max_requests, window_seconds, redis_url=""):
        r_client = self._get_redis(redis_url)
        if r_client is not None:
            try:
                now_ms = int(time.time() * 1000)
                win_ms = int(window_seconds * 1000)
                cutoff_ms = now_ms - win_ms
                rkey = f"kf:rl:{scope}:{identity}"
                pipe = r_client.pipeline()
                pipe.zremrangebyscore(rkey, 0, cutoff_ms)
                pipe.zcard(rkey)
                _, current_count = pipe.execute()
                if int(current_count) >= max_requests:
                    oldest = r_client.zrange(rkey, 0, 0, withscores=True)
                    retry = max(1, int(((oldest[0][1] + win_ms) - now_ms) // 1000) + 1) if oldest else window_seconds
                    return RateDecision(False, retry_after=retry, remaining=0)
                member = f"{now_ms}:{uuid.uuid4().hex[:8]}"
                pipe = r_client.pipeline()
                pipe.zadd(rkey, {member: now_ms})
                pipe.pexpire(rkey, win_ms + 1000)
                pipe.execute()
                return RateDecision(True, remaining=max(0, max_requests - int(current_count) - 1))
            except Exception as exc:
                logger.warning(f"Redis rate limiter fallback activated: {exc}")

        now = time.monotonic()
        cutoff = now - window_seconds
        key = (scope, identity)
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    self._buckets.popitem(last=False)
                bucket = deque()
                self._buckets[key] = bucket
            else:
                self._buckets.move_to_end(key)

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
                return RateDecision(False, retry_after=retry_after, remaining=0)
            bucket.append(now)
            return RateDecision(True, remaining=max(0, max_requests - len(bucket)))


_RATE_LIMITER = SlidingWindowRateLimiter()


def rate_limit(max_requests, window_seconds, scope="default"):
    """Enforce per-user/IP sliding-window rate limits."""

    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if current_app.config.get("DISABLE_RATE_LIMIT"):
                return f(*args, **kwargs)
            auth_ctx = getattr(g, "auth_ctx", None)
            if auth_ctx is not None:
                identity = f"u:{auth_ctx.user_id}"
            else:
                identity = f"ip:{request.remote_addr or 'unknown'}"
            decision = _RATE_LIMITER.check(
                scope,
                identity,
                max_requests,
                window_seconds,
                redis_url=current_app.config.get("REDIS_URL", ""),
            )
            if not decision.allowed:
                logger.warning(f"Rate limit exceeded scope={scope} identity={identity}")
                resp = jsonify({"error": "Too many requests. Please wait before trying again."})
                resp.headers["Retry-After"] = str(decision.retry_after)
                return resp, 429
            return f(*args, **kwargs)

        return wrapped

    return decorator


# --- JWT LIFECYCLE, HTTPONLY COOKIES & CSRF DEFENSE ---
def generate_tokens(user):
    """Mint signed HS256 access (2h) and refresh (14d) JWTs bound to user.token_version."""
    secret = current_app.config["JWT_SECRET_KEY"]
    now_utc = datetime.now(timezone.utc)
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    tv = int(getattr(user, "token_version", 1) or 1)
    access_token = jwt.encode(
        {
            "exp": now_utc + timedelta(hours=2),
            "iat": now_utc,
            "sub": str(user.id),
            "role": role_val,
            "tv": tv,
            "type": "access",
            "jti": f"acc_{uuid.uuid4().hex}",
        },
        secret,
        algorithm="HS256",
    )
    refresh_token = jwt.encode(
        {
            "exp": now_utc + timedelta(days=14),
            "iat": now_utc,
            "sub": str(user.id),
            "role": role_val,
            "tv": tv,
            "type": "refresh",
            "jti": f"ref_{uuid.uuid4().hex}",
        },
        secret,
        algorithm="HS256",
    )
    return access_token, refresh_token


def set_auth_cookies(response, access_token, refresh_token=None):
    """Set HttpOnly, SameSite=Lax authentication cookies on HTTP response."""
    secure_flag = bool(current_app.config.get("IS_PRODUCTION"))
    response.set_cookie(
        "kf_access",
        access_token,
        max_age=2 * 3600,
        httponly=True,
        secure=secure_flag,
        samesite="Lax",
        path="/",
    )
    if refresh_token:
        response.set_cookie(
            "kf_refresh",
            refresh_token,
            max_age=14 * 86400,
            httponly=True,
            secure=secure_flag,
            samesite="Lax",
            path="/api/auth",
        )
    return response


def clear_auth_cookies(response):
    """Clear authentication cookies on logout or account deletion."""
    secure_flag = bool(current_app.config.get("IS_PRODUCTION"))
    response.delete_cookie("kf_access", path="/", samesite="Lax", secure=secure_flag)
    response.delete_cookie("kf_refresh", path="/api/auth", samesite="Lax", secure=secure_flag)
    return response


def _verify_cookie_csrf():
    """Verify Origin/Referer and custom fetch header on state-changing cookie-authenticated requests."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return True
    if (request.headers.get("X-Requested-With") or "").strip().lower() != "fetch":
        return False
    origin = (request.headers.get("Origin") or "").strip().rstrip("/")
    referer = (request.headers.get("Referer") or "").strip()
    allowed = set(current_app.config.get("ALLOWED_ORIGINS") or [])
    allowed.add(request.host_url.rstrip("/"))
    if origin:
        return origin in allowed
    if referer:
        return any(referer.startswith(a + "/") or referer == a for a in allowed)
    return not current_app.config.get("IS_PRODUCTION")


def decode_active_user(token, expected_type="access"):
    """Decode JWT, check blocklist & token_version, and return (User, AuthContext) or (None, None)."""
    if not token:
        return None, None
    secret = current_app.config["JWT_SECRET_KEY"]
    try:
        data = jwt.decode(token, secret, algorithms=["HS256"])
        if data.get("type") != expected_type:
            return None, None
        jti = data.get("jti")
        if not jti or TokenBlocklist.query.filter_by(jti=jti).first():
            return None, None
        uid = int(data["sub"])
        tv = int(data.get("tv", 0))
    except Exception:
        return None, None

    user = db.session.get(User, uid)
    if not user or not user.is_active or user.is_deleted:
        return None, None
    if int(getattr(user, "token_version", 1) or 1) != tv:
        return None, None
    ctx = AuthContext(user.id, user.role, jti, tv)
    return user, ctx


def extract_access_token_and_source():
    """Return (token, used_cookie) preferring explicit Bearer header over HttpOnly cookie."""
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.startswith("Bearer "):
        tok = auth_header.split(" ", 1)[1].strip()
        if tok:
            return tok, False
    cookie_tok = (request.cookies.get("kf_access") or "").strip()
    if cookie_tok:
        return cookie_tok, True
    return None, False


def get_current_user_optional():
    """Return authenticated active User when valid Bearer or Cookie JWT is present, else None."""
    token, _ = extract_access_token_and_source()
    user, ctx = decode_active_user(token, expected_type="access")
    if user and ctx:
        g.auth_ctx = ctx
        set_rls_context(db.session, user_id=user.id, is_admin=(user.role == UserRole.ADMIN))
    return user


def token_required(f):
    """Require valid access JWT (Bearer or HttpOnly cookie + CSRF check) and bind RLS context."""

    @wraps(f)
    def decorated(*args, **kwargs):
        token, used_cookie = extract_access_token_and_source()
        if not token:
            return jsonify({"error": "Authorization token required"}), 401
        if used_cookie and not _verify_cookie_csrf():
            return jsonify({"error": "CSRF verification failed."}), 403
        user, ctx = decode_active_user(token, expected_type="access")
        if not user or not ctx:
            return jsonify({"error": "Invalid, revoked, or expired token"}), 401
        g.auth_ctx = ctx
        set_rls_context(db.session, user_id=user.id, is_admin=(user.role == UserRole.ADMIN))
        return f(user, *args, **kwargs)

    return decorated


def admin_required(f):
    """Require authenticated ADMIN user."""

    @wraps(f)
    @token_required
    def decorated(current_user, *args, **kwargs):
        if current_user.role != UserRole.ADMIN:
            return jsonify({"error": "Admin privileges required."}), 403
        return f(current_user, *args, **kwargs)

    return decorated


def revoke_jti(jti, expires_at=None):
    """Insert a JWT JTI into TokenBlocklist idempotently."""
    if not jti:
        return
    if not TokenBlocklist.query.filter_by(jti=jti).first():
        db.session.add(TokenBlocklist(jti=str(jti)[:80], expires_at=expires_at))


# --- STRICT ATOMIC IDEMPOTENCY (Invariant 6) ---
def require_idempotency(f):
    """Require unique Idempotency-Key per user/method/path, lock atomically, and replay 2xx responses."""

    @wraps(f)
    def decorated(*args, **kwargs):
        raw_key = request.headers.get("Idempotency-Key")
        idem_key = normalize_unicode(raw_key) if raw_key else ""
        if not idem_key or not _IDEM_KEY_RE.fullmatch(idem_key):
            return jsonify({"error": "Valid Idempotency-Key header (8-128 chars) is required."}), 400

        auth_ctx = getattr(g, "auth_ctx", None)
        if auth_ctx is not None:
            user_scope = f"u:{auth_ctx.user_id}"
        else:
            user_scope = f"ip:{request.remote_addr or 'unknown'}"

        method = request.method.upper()
        endpoint = request.path[:200]
        req_hash = hashlib.sha256(request.get_data() or b"").hexdigest()

        lock_row = IdempotencyRecord(
            user_scope=user_scope,
            method=method,
            endpoint=endpoint,
            idempotency_key=idem_key,
            request_hash=req_hash,
            state="in_progress",
            status_code=0,
            response_body="",
        )
        try:
            db.session.add(lock_row)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            existing = IdempotencyRecord.query.filter_by(
                user_scope=user_scope,
                method=method,
                endpoint=endpoint,
                idempotency_key=idem_key,
            ).first()
            if existing:
                if existing.request_hash != req_hash:
                    return jsonify({"error": "Idempotency-Key reused with different request payload."}), 422
                if existing.state == "in_progress":
                    return jsonify({"error": "A request with this Idempotency-Key is already in progress."}), 409
                try:
                    cached = json.loads(existing.response_body)
                    return jsonify(cached), existing.status_code
                except Exception:
                    return existing.response_body, existing.status_code
            return jsonify({"error": "Idempotency conflict, please retry."}), 409

        try:
            result = f(*args, **kwargs)
        except Exception:
            db.session.rollback()
            IdempotencyRecord.query.filter_by(id=lock_row.id).delete()
            db.session.commit()
            raise

        if isinstance(result, tuple) and len(result) >= 2:
            resp_obj, status_code = result[0], int(result[1])
        else:
            resp_obj, status_code = result, getattr(result, "status_code", 200)

        fresh_row = db.session.get(IdempotencyRecord, lock_row.id)
        if 200 <= status_code < 300:
            body_str = resp_obj.get_data(as_text=True) if hasattr(resp_obj, "get_data") else json.dumps(resp_obj)
            if fresh_row:
                fresh_row.state = "completed"
                fresh_row.status_code = status_code
                fresh_row.response_body = body_str
                db.session.commit()
        else:
            if fresh_row:
                db.session.delete(fresh_row)
                db.session.commit()
        return result

    return decorated


# --- KEYSET (CURSOR) PAGINATION (Invariant 8) ---
def paginate_keyset(query, id_column, last_id=None, limit=20):
    """Execute keyset cursor pagination strictly without LIMIT ... OFFSET."""
    try:
        lim = min(max(int(limit or 20), 1), 100)
    except (TypeError, ValueError):
        lim = 20
    if last_id is not None and str(last_id).strip() != "":
        try:
            cid = int(last_id)
            if cid > 0:
                query = query.filter(id_column < cid)
        except (TypeError, ValueError):
            pass
    rows = query.order_by(id_column.desc()).limit(lim + 1).all()
    has_more = len(rows) > lim
    items = rows[:lim]
    next_cursor = getattr(items[-1], "id", None) if (has_more and items) else None
    return CursorPage(items, next_cursor, has_more)


def format_utc_iso(dt):
    """Format a datetime as strict UTC ISO-8601 ending in Z."""
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
