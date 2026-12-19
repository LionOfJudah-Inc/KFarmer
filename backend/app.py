from datetime import datetime, timezone
import os
import sys

from flask import Flask, jsonify, request
from sqlalchemy import inspect, text
from werkzeug.security import generate_password_hash

_BACKEND_DIR = os.path.abspath(os.path.dirname(__file__))
_ROOT_DIR = os.path.abspath(os.path.join(_BACKEND_DIR, ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from config import is_production, load_runtime_config
from crypto import blind_index, encrypt_text
from models import Category, User, UserRole, db
from observability import init_observability, logger
from outbox_worker import start_outbox_worker
from rls import apply_postgres_security_policies
from routes import register_blueprints
from taxonomy import COMMODITY_TAXONOMY, GHANA_REGIONS

DEFAULT_CATEGORIES = [
    "Tubers",
    "Grains",
    "Vegetables",
    "Fruits",
    "Livestock",
    "Poultry",
    "Fertilizers",
]


def _seed_default_categories():
    """Ensure the seven canonical agricultural product categories exist."""
    existing = {c.name for c in Category.query.all()}
    added = 0
    for cat_name in DEFAULT_CATEGORIES:
        if cat_name not in existing:
            db.session.add(Category(name=cat_name))
            added += 1
    if added:
        db.session.commit()
        logger.info(f"Seeded {added} default categories.")


def _sync_schema_columns(engine):
    """Idempotently add any missing hardened columns across existing SQL tables."""
    dialect = (engine.dialect.name or "").lower()
    is_mssql = dialect.startswith("mssql")
    is_pg = dialect.startswith("postgres")

    text_type = "NVARCHAR(MAX)" if is_mssql else "TEXT"
    str3_type = "NVARCHAR(3)" if is_mssql else "VARCHAR(3)"
    str10_type = "NVARCHAR(10)" if is_mssql else "VARCHAR(10)"
    str20_type = "NVARCHAR(20)" if is_mssql else "VARCHAR(20)"
    str30_type = "NVARCHAR(30)" if is_mssql else "VARCHAR(30)"
    str40_type = "NVARCHAR(40)" if is_mssql else "VARCHAR(40)"
    str64_type = "NVARCHAR(64)" if is_mssql else "VARCHAR(64)"
    str80_type = "NVARCHAR(80)" if is_mssql else "VARCHAR(80)"
    str120_type = "NVARCHAR(120)" if is_mssql else "VARCHAR(120)"
    str255_type = "NVARCHAR(255)" if is_mssql else "VARCHAR(255)"
    dt_type = "DATETIME" if is_mssql else "TIMESTAMP"
    int_type = "INT" if is_mssql else "INTEGER"
    bool_false = "BIT NOT NULL DEFAULT 0" if is_mssql else "BOOLEAN NOT NULL DEFAULT FALSE"
    bool_true = "BIT NOT NULL DEFAULT 1" if is_mssql else "BOOLEAN NOT NULL DEFAULT TRUE"

    column_specs = {
        "users": [
            ("dob_enc", f"{text_type} NULL"),
            ("phone_enc", f"{text_type} NULL"),
            ("phone_hash", f"{str64_type} NULL"),
            ("token_version", f"{int_type} NOT NULL DEFAULT 1"),
        ],
        "products": [
            ("stock_quantity", f"{int_type} NOT NULL DEFAULT 1"),
            ("unit_label", f"{str30_type} NOT NULL DEFAULT 'units'"),
            ("commodity", f"{str80_type} NULL"),
            ("variety", f"{str80_type} NULL"),
            ("allow_cod", bool_true),
            ("view_count", f"{int_type} NOT NULL DEFAULT 0"),
            ("featured_until", f"{dt_type} NULL"),
        ],
        "orders": [
            ("quantity", f"{int_type} NOT NULL DEFAULT 1"),
            ("unit_price_pesewas", "BIGINT NULL"),
            ("delivery_fee_pesewas", "BIGINT NOT NULL DEFAULT 0"),
            ("total_pesewas", "BIGINT NULL"),
            ("currency", f"{str3_type} NOT NULL DEFAULT 'GHS'"),
            ("delivery_method", f"{str40_type} NULL"),
            ("delivery_address_enc", f"{text_type} NULL"),
            ("transport_note", f"{str255_type} NULL"),
            ("packed_at", f"{dt_type} NULL"),
            ("dispatched_at", f"{dt_type} NULL"),
            ("delivered_at", f"{dt_type} NULL"),
            ("completed_at", f"{dt_type} NULL"),
            ("payment_method", f"{str30_type} NOT NULL DEFAULT 'cod'"),
            ("payment_status", f"{str30_type} NOT NULL DEFAULT 'cod_pending'"),
            ("payment_reference", f"{str120_type} NULL"),
            ("payment_phone_enc", f"{text_type} NULL"),
            ("delivery_code", f"{str10_type} NULL"),
            ("delivery_code_attempts", f"{int_type} NOT NULL DEFAULT 0"),
            ("platform_fee_pesewas", "BIGINT NOT NULL DEFAULT 0"),
            ("escrow_released_at", f"{dt_type} NULL"),
        ],
        "buyer_requests": [
            ("commodity", f"{str80_type} NULL"),
            ("variety", f"{str80_type} NULL"),
        ],
        "wallet_transactions": [
            ("phone_enc", f"{text_type} NULL"),
        ],
        "token_blocklist": [
            ("expires_at", f"{dt_type} NULL"),
        ],
        "transactional_outbox": [
            ("attempts", f"{int_type} NOT NULL DEFAULT 0"),
            ("last_error", f"{str255_type} NULL"),
            ("next_retry_at", f"{dt_type} NULL"),
            ("dispatched_at", f"{dt_type} NULL"),
        ],
        "uploaded_documents": [
            ("owner_user_id", f"{int_type} NULL"),
            ("scope", f"{str30_type} NOT NULL DEFAULT 'public_product'"),
            ("thread_id", f"{int_type} NULL"),
            ("is_encrypted", bool_false),
        ],
        "market_price_alerts": [
            ("percent_change_bps", f"{int_type} NOT NULL DEFAULT 0"),
        ],
        "idempotency_records": [
            ("user_scope", f"{str80_type} NOT NULL DEFAULT 'anon'"),
            ("method", f"{str10_type} NOT NULL DEFAULT 'POST'"),
            ("request_hash", f"{str64_type} NOT NULL DEFAULT ''"),
            ("state", f"{str20_type} NOT NULL DEFAULT 'completed'"),
        ],
        "support_tickets": [
            ("is_read_by_user", bool_false),
        ],
    }

    insp = inspect(engine)
    existing_tables = set(insp.get_table_names())
    needed = []
    for tbl, cols in column_specs.items():
        if tbl not in existing_tables:
            continue
        existing_cols = {c["name"] for c in insp.get_columns(tbl)}
        for col_name, col_def in cols:
            if col_name not in existing_cols:
                needed.append((tbl, col_name, col_def))

    if not needed and "market_price_alerts" not in existing_tables:
        return

    with engine.begin() as conn:
        for tbl, col_name, col_def in needed:
            try:
                if is_pg:
                    conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                else:
                    conn.execute(text(f"ALTER TABLE {tbl} ADD {col_name} {col_def}"))
            except Exception as exc:
                logger.warning(f"Schema sync notice on {tbl}.{col_name}: {exc}")

        if "market_price_alerts" in existing_tables:
            mpa_cols = {c["name"]: c for c in insp.get_columns("market_price_alerts")}
            legacy_pc = mpa_cols.get("percent_change")
            if legacy_pc and legacy_pc.get("nullable") is False:
                try:
                    if is_mssql:
                        conn.execute(text("ALTER TABLE market_price_alerts ALTER COLUMN percent_change FLOAT NULL"))
                    elif is_pg:
                        conn.execute(text("ALTER TABLE market_price_alerts ALTER COLUMN percent_change DROP NOT NULL"))
                except Exception as exc:
                    logger.warning(f"Legacy column nullability notice on market_price_alerts.percent_change: {exc}")


def _sync_master_admin(app):
    """Ensure the configured master admin account exists and matches credentials."""
    admin_email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    admin_password = os.environ.get("ADMIN_PASSWORD") or ""
    if not admin_email or not admin_password:
        return
    user = User.query.filter_by(email=admin_email).first()
    if not user:
        user = User(
            full_name="System Administrator",
            email=admin_email,
            password_hash=generate_password_hash(admin_password),
            dob_enc=encrypt_text("1990-01-01", aad=f"user_dob:{admin_email}"),
            gender="Prefer not to say",
            region="Greater Accra",
            phone_enc=encrypt_text("+233200000000", aad=f"user_phone:{admin_email}"),
            phone_hash=blind_index("+233200000000", purpose="phone"),
            terms_agreed=True,
            terms_agreed_at=datetime.now(timezone.utc),
            role=UserRole.ADMIN,
            is_active=True,
            is_deleted=False,
            email_verified=True,
        )
        db.session.add(user)
        db.session.commit()
        logger.info("Provisioned Master Admin account from environment.")
        return

    changed = False
    if user.role != UserRole.ADMIN:
        user.role = UserRole.ADMIN
        changed = True
    if not user.is_active or user.is_deleted or not user.email_verified:
        user.is_active = True
        user.is_deleted = False
        user.email_verified = True
        changed = True
    user.password_hash = generate_password_hash(admin_password)
    changed = True
    if changed:
        db.session.commit()


def create_app(test_config=None):
    """Build and configure the hardened KFarmer Flask application."""
    runtime_cfg = load_runtime_config(test_config)
    app = Flask(
        __name__,
        template_folder=os.path.join(_ROOT_DIR, "templates"),
        static_folder=os.path.join(_ROOT_DIR, "static"),
    )
    app.config.update(runtime_cfg)

    db.init_app(app)
    init_observability(app)
    register_blueprints(app)

    @app.context_processor
    def inject_platform_globals():
        return {
            "ghana_regions": GHANA_REGIONS,
            "commodity_taxonomy": COMMODITY_TAXONOMY,
            "app_version": "2.0.0",
            "payments_enabled": bool(app.config.get("ENABLE_PAYMENTS", False)),
            "guide_video_url": (os.environ.get("GUIDE_VIDEO_URL") or "").strip(),
        }

    @app.after_request
    def apply_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(self), camera=()"
        is_admin_page = request.path == "/admin" or request.path.startswith("/admin/")
        script_src = (
            "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com; "
            if is_admin_page
            else "script-src 'self' 'unsafe-inline'; "
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            + script_src
            + "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' https://res.cloudinary.com data: blob:; "
            "media-src 'self' blob:; "
            "connect-src 'self'; "
            "frame-ancestors 'self'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "object-src 'none'"
        )
        if app.config.get("IS_PRODUCTION"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            if (
                request.path.startswith("/static/js/")
                or request.path.startswith("/static/css/")
                or "text/html" in (response.content_type or "")
            ):
                response.headers["Cache-Control"] = "no-cache"
        else:
            if request.path.startswith("/static/") or "text/html" in (response.content_type or ""):
                response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(404)
    def handle_not_found(err):
        if request.path.startswith("/api/"):
            return jsonify({"message": "Resource not found"}), 404
        return jsonify({"message": "Page not found"}), 404

    @app.errorhandler(413)
    def handle_payload_too_large(err):
        return jsonify({"message": "Uploaded file exceeds 10MB limit"}), 413

    @app.errorhandler(500)
    def handle_server_error(err):
        logger.error(f"Unhandled application error: {err}", exc_info=True)
        return jsonify({"message": "Internal server error"}), 500

    with app.app_context():
        db.create_all()
        _sync_schema_columns(db.engine)
        apply_postgres_security_policies(db.session)
        _seed_default_categories()
        if not app.config.get("TESTING"):
            _sync_master_admin(app)

    if app.config.get("ENABLE_OUTBOX_WORKER"):
        start_outbox_worker(app)

    return app


app = None if os.environ.get("KFARMER_NO_AUTO_APP") == "1" else create_app()

if __name__ == "__main__":
    if app is None:
        app = create_app()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    debug_flag = (not is_production()) and (os.environ.get("FLASK_DEBUG", "1") == "1")
    logger.info(f"Starting KFarmer server on http://{host}:{port}")
    app.run(host=host, port=port, debug=debug_flag)
