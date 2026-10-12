import os
from flask import Flask
from flask_socketio import SocketIO
from models import db
from routes import main_bp
from sockets import init_sockets

# 1. Initialize Flask
base_dir = os.path.abspath(os.path.dirname(__file__))
app = Flask(
    __name__,
    template_folder=os.path.join(base_dir, "../templates"),
    static_folder=os.path.join(base_dir, "../static"),
)

# 2. Database Config
SERVER_NAME = r"LIONOFJUDAH"
DATABASE_NAME = "kfarmer_db"
app.config["SQLALCHEMY_DATABASE_URI"] = (
    f"mssql+pyodbc://@{SERVER_NAME}/{DATABASE_NAME}?driver=ODBC+Driver+17+for+SQL+Server&Trusted_Connection=yes"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

# 3. Connect DB, Blueprints, & Sockets
db.init_app(app)
app.register_blueprint(main_bp)

socketio = SocketIO(app, cors_allowed_origins="*")
init_sockets(socketio)

# 4. Build Phase 3 & 4 Tables & Migrations
with app.app_context():
    db.create_all()
    try:
        from migrate_v5 import run_migration
        run_migration()
    except Exception as e:
        print(f"Migration notice: {e}")

if __name__ == "__main__":
    socketio.run(app, debug=True, port=5000, allow_unsafe_werkzeug=True)
