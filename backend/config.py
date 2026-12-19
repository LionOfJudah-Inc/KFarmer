import base64
import hashlib
import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_DIR, ".."))

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT_DIR, ".env"))
except ImportError:
    _env_path = os.path.join(ROOT_DIR, ".env")
    if os.path.isfile(_env_path):
        with open(_env_path, "r", encoding="utf-8") as _ef:
            for _raw_line in _ef:
                _line = _raw_line.strip()
                if not _line or _line.startswith("#") or "=" not in _line:
                    continue
                _k, _v = _line.split("=", 1)
                _k = _k.strip()
                _v = _v.strip().strip('"').strip("'")
                if _k:
                    os.environ.setdefault(_k, _v)
PRIVATE_UPLOAD_DIR = os.path.abspath(os.path.join(ROOT_DIR, "private_uploads"))
os.makedirs(PRIVATE_UPLOAD_DIR, exist_ok=True)

DEV_JWT_FALLBACK = "kfarmer_local_dev_only_jwt_secret_key_change_in_prod_32bytes"
DEV_PII_KEK = hashlib.sha256(b"kfarmer_local_dev_only_pii_kek_v1").digest()


def is_production(overrides=None):
    """Return True when running in a production deployment environment."""
    cfg = overrides or {}
    app_env = str(cfg.get("APP_ENV", os.environ.get("APP_ENV", "development"))).strip().lower()
    render_flag = str(cfg.get("RENDER", os.environ.get("RENDER", ""))).strip().lower()
    return app_env == "production" or render_flag in ("1", "true", "yes")


def _decode_master_key(raw_key):
    """Parse a 32-byte master key from raw hex, urlsafe/standard base64, or utf-8."""
    cleaned = (raw_key or "").strip()
    if not cleaned:
        return None
    if len(cleaned) == 64:
        try:
            raw = bytes.fromhex(cleaned)
            if len(raw) == 32:
                return raw
        except ValueError:
            pass
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            padded = cleaned + "=" * (-len(cleaned) % 4)
            raw = decoder(padded.encode("ascii"))
            if len(raw) == 32:
                return raw
        except Exception:
            pass
    raw_bytes = cleaned.encode("utf-8")
    if len(raw_bytes) >= 32:
        return hashlib.sha256(raw_bytes).digest()
    return None


def resolve_database_uri(overrides=None):
    """Resolve production PostgreSQL URI or local SQL Server / SQLite fallback."""
    cfg = overrides or {}
    if cfg.get("SQLALCHEMY_DATABASE_URI"):
        return cfg["SQLALCHEMY_DATABASE_URI"]
    if str(cfg.get("KFARMER_LOCAL_SQLITE", os.environ.get("KFARMER_LOCAL_SQLITE", ""))).strip() == "1":
        sqlite_path = os.path.join(ROOT_DIR, "kfarmer_local.db")
        return f"sqlite:///{sqlite_path}"

    raw_uri = (os.environ.get("DATABASE_URL") or "").strip()
    if raw_uri:
        if raw_uri.startswith("postgres://"):
            return raw_uri.replace("postgres://", "postgresql+psycopg://", 1)
        if raw_uri.startswith("postgresql://"):
            return raw_uri.replace("postgresql://", "postgresql+psycopg://", 1)
        return raw_uri

    server_name = r"LIONOFJUDAH"
    database_name = "kfarmer_db"
    return (
        f"mssql+pyodbc://@{server_name}/{database_name}"
        "?driver=ODBC+Driver+17+for+SQL+Server&Trusted_Connection=yes"
    )


def load_runtime_config(overrides=None):
    """Build validated runtime settings with fail-closed production secret enforcement."""
    cfg = dict(overrides or {})
    prod = is_production(cfg)

    jwt_secret = str(cfg.get("JWT_SECRET_KEY", os.environ.get("JWT_SECRET_KEY", ""))).strip()
    if prod:
        if not jwt_secret or len(jwt_secret) < 32 or jwt_secret == DEV_JWT_FALLBACK:
            raise RuntimeError("JWT_SECRET_KEY must be configured (>= 32 chars) in production.")
    elif not jwt_secret:
        jwt_secret = DEV_JWT_FALLBACK

    raw_pii_key = str(cfg.get("PII_MASTER_KEY", os.environ.get("PII_MASTER_KEY", ""))).strip()
    pii_kek = _decode_master_key(raw_pii_key)
    if prod:
        if not pii_kek:
            raise RuntimeError("PII_MASTER_KEY (32-byte base64 or 64-hex) must be configured in production.")
    elif not pii_kek:
        pii_kek = DEV_PII_KEK

    paystack_key = str(cfg.get("PAYSTACK_SECRET_KEY", os.environ.get("PAYSTACK_SECRET_KEY", ""))).strip()
    enable_payments = str(
        cfg.get("ENABLE_PAYMENTS", os.environ.get("ENABLE_PAYMENTS", "0"))
    ).strip().lower() in ("1", "true", "yes")
    if prod or not enable_payments:
        allow_sandbox = False
    else:
        allow_sandbox = (not paystack_key) and (
            str(cfg.get("ALLOW_SANDBOX_PAYMENTS", os.environ.get("ALLOW_SANDBOX_PAYMENTS", "1"))).strip() == "1"
        )

    allowed_origins_raw = str(cfg.get("ALLOWED_ORIGINS", os.environ.get("ALLOWED_ORIGINS", ""))).strip()
    allowed_origins = [o.strip().rstrip("/") for o in allowed_origins_raw.split(",") if o.strip()]

    db_uri = resolve_database_uri(cfg)
    engine_opts = {}
    if not db_uri.startswith("sqlite"):
        engine_opts = {
            "pool_size": 5,
            "max_overflow": 10,
            "pool_timeout": 30,
            "pool_recycle": 1800,
            "pool_pre_ping": True,
        }

    return {
        "IS_PRODUCTION": prod,
        "JWT_SECRET_KEY": jwt_secret,
        "PII_MASTER_KEY": pii_kek,
        "PAYSTACK_SECRET_KEY": paystack_key,
        "ENABLE_PAYMENTS": enable_payments,
        "ALLOW_SANDBOX_PAYMENTS": allow_sandbox,
        "REDIS_URL": str(cfg.get("REDIS_URL", os.environ.get("REDIS_URL", ""))).strip(),
        "ALLOWED_ORIGINS": allowed_origins,
        "MAX_CONTENT_LENGTH": int(cfg.get("MAX_CONTENT_LENGTH", 10 * 1024 * 1024)),
        "PRIVATE_UPLOAD_DIR": cfg.get("PRIVATE_UPLOAD_DIR", PRIVATE_UPLOAD_DIR),
        "SQLALCHEMY_DATABASE_URI": db_uri,
        "SQLALCHEMY_TRACK_MODIFICATIONS": False,
        "SQLALCHEMY_ENGINE_OPTIONS": engine_opts,
        "SEND_FILE_MAX_AGE_DEFAULT": 3600 if prod else 0,
        "TEMPLATES_AUTO_RELOAD": not prod,
        "TESTING": bool(cfg.get("TESTING", False)),
        "DISABLE_RATE_LIMIT": str(cfg.get("DISABLE_RATE_LIMIT", os.environ.get("DISABLE_RATE_LIMIT", "0"))).strip() == "1",
        "ENABLE_OUTBOX_WORKER": bool(cfg.get("ENABLE_OUTBOX_WORKER", not bool(cfg.get("TESTING", False)))),
        "OTP_TEST_MODE": (not prod) and (
            str(cfg.get("OTP_TEST_MODE", os.environ.get("OTP_TEST_MODE", "0"))).strip() == "1"
        ),
    }
