import gzip
import os
import time

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from flask import Flask, request
from flask_socketio import SocketIO
from sqlalchemy import text
from werkzeug.middleware.proxy_fix import ProxyFix
from models import db
from routes import main_bp
from sockets import init_sockets
from utils import logger

# 1. Initialize Flask
base_dir = os.path.abspath(os.path.dirname(__file__))
app = Flask(
    __name__,
    template_folder=os.path.join(base_dir, "../templates"),
    static_folder=os.path.join(base_dir, "../static"),
)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

ASSET_VERSION = (os.environ.get("RENDER_GIT_COMMIT") or str(int(time.time())))[:12]


@app.url_defaults
def add_static_version(endpoint, values):
    if endpoint == "static" and "v" not in values:
        values["v"] = ASSET_VERSION

# 2. Database Config (PostgreSQL / DATABASE_URL in production, local SQL Server fallback)
SERVER_NAME = r"LIONOFJUDAH"
DATABASE_NAME = "kfarmer_db"
local_mssql_uri = (
    f"mssql+pyodbc://@{SERVER_NAME}/{DATABASE_NAME}"
    "?driver=ODBC+Driver+17+for+SQL+Server&Trusted_Connection=yes"
)
db_uri = os.environ.get("DATABASE_URL") or local_mssql_uri
if db_uri.startswith("postgres://"):
    db_uri = db_uri.replace("postgres://", "postgresql+psycopg://", 1)
elif db_uri.startswith("postgresql://"):
    db_uri = db_uri.replace("postgresql://", "postgresql+psycopg://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = db_uri
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 3600
# Invariant 5: Resource discipline & connection pool throttling for low-spec VPS
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_size": 5,
    "max_overflow": 10,
    "pool_timeout": 30,
    "pool_recycle": 1800,
    "pool_pre_ping": True,
}

# 3. Connect DB, Blueprints, & Sockets
db.init_app(app)
app.register_blueprint(main_bp)


@app.after_request
def set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(self), camera=()")

    if (response.mimetype or "") == "text/html":
        response.headers["Cache-Control"] = "no-cache, must-revalidate"

    if (
        not response.direct_passthrough
        and response.status_code == 200
        and "Content-Encoding" not in response.headers
        and "gzip" in request.headers.get("Accept-Encoding", "").lower()
    ):
        mimetype = response.mimetype or ""
        if mimetype.startswith("text/") or mimetype in ("application/json", "application/javascript"):
            raw_data = response.get_data()
            if len(raw_data) > 1024:
                compressed = gzip.compress(raw_data, compresslevel=5)
                response.set_data(compressed)
                response.headers["Content-Encoding"] = "gzip"
                response.headers["Content-Length"] = str(len(compressed))
                response.vary.add("Accept-Encoding")
    return response


cors_origins = os.environ.get("CORS_ORIGINS", "*")
socketio = SocketIO(app, cors_allowed_origins=cors_origins)
init_sockets(socketio)

# 4. Build Tables & Run Migrations
with app.app_context():
    db.create_all()
    if db_uri.startswith("mssql"):
        try:
            from migrate_v5 import run_migration
            run_migration(app)
        except Exception as e:
            logger.warning(f"Migration notice: {e}")
    elif db_uri.startswith("postgresql"):
        try:
            db.session.execute(
                text("ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT TRUE;")
            )
            db.session.execute(
                text("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS is_read BOOLEAN NOT NULL DEFAULT TRUE;")
            )
            db.session.execute(
                text("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS image_filename VARCHAR(255) NULL;")
            )
            db.session.execute(
                text("ALTER TABLE products ADD COLUMN IF NOT EXISTS image_filename VARCHAR(255) NULL;")
            )
            db.session.execute(
                text("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS attachment_type VARCHAR(20) NULL;")
            )
            db.session.execute(
                text("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS attachment_name VARCHAR(255) NULL;")
            )
            db.session.execute(
                text("ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_picture VARCHAR(255) NULL;")
            )
            db.session.execute(
                text("ALTER TABLE reviews ADD COLUMN IF NOT EXISTS seller_reply TEXT NULL;")
            )
            db.session.execute(
                text("ALTER TABLE reviews ADD COLUMN IF NOT EXISTS seller_replied_at TIMESTAMP NULL;")
            )
            db.session.execute(
                text("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS deleted_for_everyone BOOLEAN NOT NULL DEFAULT FALSE;")
            )
            db.session.execute(
                text("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS deleted_by_sender BOOLEAN NOT NULL DEFAULT FALSE;")
            )
            db.session.execute(
                text("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS deleted_by_recipient BOOLEAN NOT NULL DEFAULT FALSE;")
            )
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning(f"PostgreSQL column notice: {e}")

    try:
        from models import Category
        if Category.query.count() == 0:
            for cat_name in ["Tubers", "Grains", "Vegetables", "Fruits", "Livestock", "Poultry", "Fertilizers"]:
                db.session.add(Category(name=cat_name))
            db.session.commit()
    except Exception as e:
        logger.warning(f"Category seed notice: {e}")

    admin_email_env = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    admin_password_env = os.environ.get("ADMIN_PASSWORD", "").strip()
    if admin_email_env and admin_password_env:
        try:
            from models import User, UserRole
            from utils import normalize_unicode
            from werkzeug.security import generate_password_hash

            normalized_email = normalize_unicode(admin_email_env).lower()
            existing_admin = User.query.filter(db.func.lower(User.email) == normalized_email).first()
            pwd_hash = generate_password_hash(
                admin_password_env, method="pbkdf2:sha256", salt_length=16
            )
            if not existing_admin:
                admin_user = User(
                    email=normalized_email,
                    password_hash=pwd_hash,
                    full_name="Platform Administrator",
                    role=UserRole.ADMIN,
                    is_active=True,
                    is_deleted=False,
                    email_verified=True,
                    terms_agreed=True,
                )
                db.session.add(admin_user)
                db.session.commit()
                logger.info(f"Master Admin initialized for {normalized_email}")
            else:
                existing_admin.email = normalized_email
                existing_admin.password_hash = pwd_hash
                existing_admin.role = UserRole.ADMIN
                existing_admin.is_active = True
                existing_admin.is_deleted = False
                existing_admin.email_verified = True
                db.session.commit()
                logger.info(f"Master Admin credentials synced for {normalized_email}")
        except Exception as e:
            logger.warning(f"Admin bootstrap notice: {e}")

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    socketio.run(app, host="0.0.0.0", debug=debug, port=port, allow_unsafe_werkzeug=True)
