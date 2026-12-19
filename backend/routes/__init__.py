from routes.admin import admin_bp
from routes.auth import auth_bp
from routes.catalog import catalog_bp
from routes.chat import chat_bp
from routes.market import market_bp
from routes.orders import orders_bp
from routes.pages import pages_bp


def register_blueprints(app):
    """Register all modular route blueprints onto the Flask application."""
    app.register_blueprint(pages_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(catalog_bp)
    app.register_blueprint(orders_bp)
    app.register_blueprint(chat_bp)
    app.register_blueprint(market_bp)
    app.register_blueprint(admin_bp)
