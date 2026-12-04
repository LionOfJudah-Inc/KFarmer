import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from flask import Flask
from flask_socketio import SocketIO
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
# Invariant 5: Resource discipline & connection pool throttling for low-spec VPS
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_size": 5,
    "max_overflow": 10,
    "pool_timeout": 30,
    "pool_recycle": 1800,
}

# 3. Connect DB, Blueprints, & Sockets
db.init_app(app)
app.register_blueprint(main_bp)

cors_origins = os.environ.get("CORS_ORIGINS", "*")
socketio = SocketIO(app, cors_allowed_origins=cors_origins)
init_sockets(socketio)

# 4. Build Tables & Run MSSQL Migrations Only When Using SQL Server
with app.app_context():
    db.create_all()
    if db_uri.startswith("mssql"):
        try:
            from migrate_v5 import run_migration
            run_migration(app)
        except Exception as e:
            logger.warning(f"Migration notice: {e}")

    try:
        from models import Category
        if Category.query.count() == 0:
            for cat_name in ["Tubers", "Grains", "Vegetables", "Fruits", "Livestock", "Poultry", "Fertilizers"]:
                db.session.add(Category(name=cat_name))
            db.session.commit()
    except Exception as e:
        logger.warning(f"Category seed notice: {e}")

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    socketio.run(app, host="0.0.0.0", debug=debug, port=port, allow_unsafe_werkzeug=True)
