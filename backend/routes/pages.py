import os
from flask import Blueprint, current_app, jsonify, redirect, render_template, send_file

from models import Category, Product, UserRole, db
from security import get_current_user_optional

pages_bp = Blueprint("pages", __name__)


@pages_bp.route("/")
def home():
    return render_template("index.html")


@pages_bp.route("/login")
def login_page():
    return render_template("login.html")


@pages_bp.route("/register")
def register_page():
    return render_template("register.html")


@pages_bp.route("/terms")
def terms_page():
    return render_template("terms.html")


@pages_bp.route("/about")
def about_page():
    return render_template("about.html")


@pages_bp.route("/dashboard")
def dashboard_page():
    categories = Category.query.order_by(Category.id.asc()).all()
    return render_template("dashboard.html", categories=categories)


@pages_bp.route("/inbox")
def inbox_page():
    return render_template("inbox.html")


@pages_bp.route("/upgrade")
def upgrade_page():
    return render_template("upgrade.html")


@pages_bp.route("/orders")
def orders_page():
    return render_template("orders.html")


@pages_bp.route("/wallet")
def wallet_page():
    if not current_app.config.get("ENABLE_PAYMENTS", False):
        return redirect("/orders")
    return render_template("wallet.html")


@pages_bp.route("/review")
def review_page():
    return render_template("review.html")


@pages_bp.route("/saved")
def saved_page():
    return render_template("saved.html")


@pages_bp.route("/settings")
def settings_page():
    return render_template("settings.html")


@pages_bp.route("/shop-settings")
def shop_settings_page():
    return redirect("/settings?tab=store")


@pages_bp.route("/admin")
def admin_page():
    user = get_current_user_optional()
    if not user:
        return redirect("/login?next=/admin")
    if user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin privileges required."}), 403
    return render_template("admin.html")


@pages_bp.route("/chat")
def chat_page():
    return render_template("chats.html")


@pages_bp.route("/store/<int:seller_id>")
def store_page(seller_id):
    return render_template("store.html", seller_id=seller_id)


@pages_bp.route("/ad/<int:product_id>")
def ad_detail_page(product_id):
    return render_template("ad.html", product_id=product_id)


@pages_bp.route("/product/<int:product_id>")
def product_page(product_id):
    product = db.session.get(Product, product_id)
    if not product:
        return render_template("index.html"), 404
    return redirect(f"/store/{product.seller_id}?highlight={product.id}")


@pages_bp.route("/market-hub")
def market_hub_page():
    categories = Category.query.order_by(Category.name.asc()).all()
    return render_template("market_hub.html", categories=categories)


@pages_bp.route("/prices")
def prices_page():
    categories = Category.query.order_by(Category.name.asc()).all()
    return render_template("prices.html", categories=categories)


@pages_bp.route("/sw.js", methods=["GET"])
def serve_service_worker():
    sw_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../static/sw.js"))
    resp = send_file(sw_path, mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp
