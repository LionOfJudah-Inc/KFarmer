from flask import Blueprint, request, jsonify, render_template, redirect
from werkzeug.security import generate_password_hash, check_password_hash
from models import (
    db,
    User,
    UserRole,
    SellerProfile,
    SellerType,
    TokenBlocklist,
    Product,
    Category,
    LogisticsType,
    ProductInquiry,
    Order,
    OrderStatus,
    Review,
    ModerationFlag,
    FlagTarget,
    UserBlock,
    ChatThread,
    ChatMessage,
    SupportTicket,
    Announcement,
)
from utils import token_required, generate_tokens

main_bp = Blueprint("main", __name__)

import os
from werkzeug.utils import secure_filename

# File Upload Engine Settings
UPLOAD_FOLDER = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../static/uploads")
)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


# --- AUTHENTICATION ---
@main_bp.route("/api/register", methods=["POST"])
def register():
    data = request.get_json()
    if (
        not data
        or not data.get("email")
        or not data.get("password")
        or len(data["password"]) < 8
    ):
        return jsonify({"error": "Valid email and 8+ char password required"}), 400
    if User.query.filter_by(email=data["email"]).first():
        return jsonify({"error": "Email already registered"}), 409
    new_user = User(
        email=data["email"],
        full_name=data.get("full_name"),
        dob=data.get("dob"),
        gender=data.get("gender"),
        region=data.get("region"),
        password_hash=generate_password_hash(
            data["password"], method="pbkdf2:sha256", salt_length=16
        ),
        role=UserRole.BUYER,
    )
    db.session.add(new_user)
    db.session.commit()
    access_token, refresh_token = generate_tokens(new_user.id, new_user.role)
    return (
        jsonify(
            {
                "message": "Registered successfully",
                "access_token": access_token,
                "refresh_token": refresh_token,
            }
        ),
        201,
    )


@main_bp.route("/api/login", methods=["POST"])
def login():
    data = request.get_json()
    if not data or not data.get("email") or not data.get("password"):
        return jsonify({"error": "Email and password required"}), 400
    user = User.query.filter_by(email=data["email"]).first()
    if not user or not check_password_hash(user.password_hash, data["password"]):
        return jsonify({"error": "Invalid credentials"}), 401
    if getattr(user, 'is_deleted', False):
        return jsonify({"error": "This account has been deleted. Please contact support."}), 403
    if not user.is_active:
        return jsonify({"error": "This account has been deactivated or suspended. Please contact support to reactivate."}), 403
    access_token, refresh_token = generate_tokens(user.id, user.role)
    return (
        jsonify(
            {
                "message": "Login successful",
                "access_token": access_token,
                "refresh_token": refresh_token,
            }
        ),
        200,
    )


@main_bp.route("/api/logout", methods=["POST"])
@token_required
def logout(current_user):
    auth_header = request.headers.get("Authorization")
    import jwt
    from utils import SECRET_KEY

    db.session.add(
        TokenBlocklist(
            jti=jwt.decode(auth_header.split(" ")[1], SECRET_KEY, algorithms=["HS256"])[
                "jti"
            ]
        )
    )
    db.session.commit()
    return jsonify({"message": "Logged out."}), 200


@main_bp.route("/api/me", methods=["GET"])
@token_required
def get_me(current_user):
    sp = current_user.seller_profile
    return jsonify({
        "id": current_user.id,
        "email": current_user.email,
        "role": current_user.role.value,
        "full_name": current_user.full_name,
        "dob": getattr(current_user, 'dob', None),
        "gender": getattr(current_user, 'gender', None),
        "region": (sp.region if sp and sp.region else getattr(current_user, 'region', None)) or "Ghana",
        "is_active": current_user.is_active,
        "is_seller": sp is not None,
        "seller_id": sp.id if sp else None,
        "seller_type": sp.seller_type.value if sp else None,
        "business_name": sp.business_name if sp else None,
        "is_approved": sp.is_approved if sp else False,
        "is_verified": sp.is_verified if sp else False,
        "profile_picture": sp.profile_picture if sp else None,
        "business_certificate": sp.business_certificate if sp else None
    }), 200


@main_bp.route("/api/account/deactivate", methods=["POST"])
@token_required
def deactivate_account(current_user):
    current_user.is_active = False
    if current_user.seller_profile:
        for p in Product.query.filter_by(seller_id=current_user.seller_profile.id).all():
            p.is_active = False
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        import jwt
        from utils import SECRET_KEY
        token_str = auth_header.split(" ")[1]
        try:
            payload = jwt.decode(token_str, SECRET_KEY, algorithms=["HS256"])
            db.session.add(TokenBlocklist(jti=payload["jti"]))
        except:
            pass
    db.session.commit()
    return jsonify({"message": "Account successfully deactivated. All product listings have been hidden."}), 200


@main_bp.route("/api/account", methods=["DELETE"])
@token_required
def delete_account(current_user):
    from models import (
        SavedItem, ModerationFlag, UserBlock, ChatMessage, ChatThread,
        Order, Review, ProductInquiry, SupportTicket
    )
    user_id = current_user.id
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        import jwt
        from utils import SECRET_KEY
        token_str = auth_header.split(" ")[1]
        try:
            payload = jwt.decode(token_str, SECRET_KEY, algorithms=["HS256"])
            db.session.add(TokenBlocklist(jti=payload["jti"]))
        except:
            pass

    SavedItem.query.filter_by(user_id=user_id).delete()
    ChatMessage.query.filter_by(sender_id=user_id).delete()
    UserBlock.query.filter((UserBlock.blocker_id == user_id) | (UserBlock.blocked_id == user_id)).delete()
    ModerationFlag.query.filter_by(reporter_id=user_id).delete()
    SupportTicket.query.filter_by(user_id=user_id).delete()
    ProductInquiry.query.filter_by(buyer_id=user_id).delete()
    Review.query.filter((Review.reviewer_id == user_id) | (Review.reviewee_id == user_id)).delete()

    if current_user.seller_profile:
        seller_id = current_user.seller_profile.id
        orders_seller = Order.query.filter_by(seller_id=seller_id).all()
        for o in orders_seller:
            Review.query.filter_by(order_id=o.id).delete()
            db.session.delete(o)

        prods = Product.query.filter_by(seller_id=seller_id).all()
        for p in prods:
            SavedItem.query.filter_by(product_id=p.id).delete()
            ProductInquiry.query.filter_by(product_id=p.id).delete()
            ChatThread.query.filter_by(product_id=p.id).delete()
            db.session.delete(p)

        ChatThread.query.filter_by(seller_id=seller_id).delete()
        db.session.delete(current_user.seller_profile)

    orders_buyer = Order.query.filter_by(buyer_id=user_id).all()
    for o in orders_buyer:
        Review.query.filter_by(order_id=o.id).delete()
        db.session.delete(o)

    ChatThread.query.filter_by(buyer_id=user_id).delete()
    db.session.delete(current_user)
    db.session.commit()
    return jsonify({"message": "Account permanently deleted."}), 200


@main_bp.route("/api/profile", methods=["PUT"])
@token_required
def update_profile(current_user):
    data = request.get_json()
    if "full_name" in data:
        current_user.full_name = data["full_name"]
        db.session.commit()
    return jsonify({"message": "Profile updated successfully."}), 200

@main_bp.route("/api/upgrade", methods=["POST"])
@main_bp.route("/api/upgrade-seller", methods=["POST"])
@token_required
def upgrade_seller(current_user):
    if current_user.seller_profile:
        return jsonify({"error": "Already a seller"}), 409
    data = request.get_json()
    try:
        seller_type_enum = SellerType(data["seller_type"].lower())
    except:
        return jsonify({"error": "Invalid type"}), 400
    region_val = data.get("region")
    town_val = data.get("town")
    full_region = f"{region_val.strip()} - {town_val.strip()}" if (region_val and town_val) else (region_val.strip() if region_val else None)

    new_profile = SellerProfile(
        user_id=current_user.id,
        business_name=data["business_name"].strip(),
        seller_type=seller_type_enum,
        region=full_region,
        is_approved=False,
    )
    db.session.add(new_profile)
    db.session.commit()
    return jsonify({"message": "Profile created. Pending Admin approval."}), 201


# --- PHASE 3 FILE UPLOAD ENGINE ---
@main_bp.route("/api/upload-picture", methods=["POST"])
@token_required
def upload_picture(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can upload pictures."}), 403
    if "file" not in request.files:
        return jsonify({"error": "No file part"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No selected file"}), 400

    if file and allowed_file(file.filename):
        filename = secure_filename(
            f"seller_{current_user.seller_profile.id}_{file.filename}"
        )
        file.save(os.path.join(UPLOAD_FOLDER, filename))
        current_user.seller_profile.profile_picture = filename
        db.session.commit()
        return (
            jsonify({"message": "File uploaded successfully!", "filename": filename}),
            200,
        )
    return jsonify({"error": "Invalid file format. Allowed: png, jpg, jpeg, pdf"}), 400


# --- SEARCH & CATALOG ---
@main_bp.route("/api/upload-certificate", methods=["POST"])
@token_required
def upload_certificate(current_user):
    if not current_user.seller_profile: return jsonify({"error": "Only sellers can upload certificates."}), 403
    if "file" not in request.files: return jsonify({"error": "No file part"}), 400
    file = request.files["file"]
    if file.filename == "": return jsonify({"error": "No selected file"}), 400
    if file and allowed_file(file.filename):
        filename = secure_filename(f"cert_{current_user.seller_profile.id}_{file.filename}")
        file.save(os.path.join(UPLOAD_FOLDER, filename))
        current_user.seller_profile.business_certificate = filename
        db.session.commit()
        return jsonify({"message": "Certificate uploaded! Pending Admin Verification.", "filename": filename}), 200
    return jsonify({"error": "Invalid file format."}), 400

@main_bp.route("/api/search", methods=["GET"])
def global_search():
    q = request.args.get("q", "").strip()
    region_filter = request.args.get("region")
    if not q and not region_filter:
        return jsonify({"products": [], "sellers": []}), 200
        
    product_query = Product.query.join(SellerProfile, Product.seller_id == SellerProfile.id).filter(Product.is_active == True)
    if q:
        product_query = product_query.filter(Product.name.ilike(f"%{q}%"))
    if region_filter:
        product_query = product_query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    products = product_query.all()
    
    seller_query = SellerProfile.query.filter(SellerProfile.is_approved == True)
    if q:
        seller_query = seller_query.filter(SellerProfile.business_name.ilike(f"%{q}%"))
    if region_filter:
        seller_query = seller_query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    sellers = seller_query.order_by(SellerProfile.is_verified.desc()).all()
    
    return (
        jsonify(
            {
                "products": [
                    {
                        "id": p.id, 
                        "name": p.name, 
                        "price_pesewas": p.price_pesewas,
                        "discount_price_pesewas": p.discount_price_pesewas,
                        "discount_expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None
                    }
                    for p in products
                ],
                "sellers": [
                    {
                        "id": s.id,
                        "business_name": s.business_name,
                        "region": s.region,
                        "is_verified": s.is_verified,
                    }
                    for s in sellers
                ],
            }
        ),
        200,
    )


def get_current_user_optional():
    from utils import SECRET_KEY
    import jwt
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
        try:
            data = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
            if data.get("type") == "access" and not TokenBlocklist.query.filter_by(jti=data["jti"]).first():
                return User.query.get(data["sub"])
        except:
            pass
    return None

@main_bp.route("/api/products", methods=["GET"])
def get_products():
    from models import SavedItem
    region_filter = request.args.get("region")
    category_filter = request.args.get("category_id")
    current_user = get_current_user_optional()
    
    query = (
        db.session.query(Product, SellerProfile, Category)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .join(Category, Product.category_id == Category.id)
        .filter(Product.is_active == True)
        .filter(SellerProfile.is_approved == True)
    )
    if region_filter:
        query = query.filter(SellerProfile.region.ilike(f"%{region_filter}%"))
    if category_filter:
        query = query.filter(Product.category_id == category_filter)
    query = query.order_by(SellerProfile.is_verified.desc())
    
    # Calculate average rating per seller
    reviews_agg = db.session.query(Review.reviewee_id, db.func.avg(Review.rating)).group_by(Review.reviewee_id).all()
    seller_ratings = {r[0]: float(r[1]) for r in reviews_agg}
    
    saved_product_ids = set()
    if current_user:
        saved = SavedItem.query.filter_by(user_id=current_user.id).all()
        saved_product_ids = {s.product_id for s in saved}

    result = [
        {
            "id": p.id,
            "seller_id": s.id,
            "seller_user_id": s.user_id,
            "seller": s.business_name,
            "is_verified": s.is_verified,
            "seller_rating": seller_ratings.get(s.user_id),
            "seller_type": s.seller_type.value,
            "region": s.region,
            "category": c.name,
            "name": p.name,
            "price_pesewas": p.price_pesewas,
            "price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
            "discount_price_pesewas": p.discount_price_pesewas,
            "discount_price_ghs": round(p.discount_price_pesewas / 100, 2) if p.discount_price_pesewas else None,
            "discount_expires_at": (p.discount_expires_at.strftime('%Y-%m-%dT%H:%M:%SZ') if p.discount_expires_at else None),
            "weight_grams": p.weight_grams,
            "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
            "description": p.description,
            "logistics": p.logistics_type.value,
            "is_saved": p.id in saved_product_ids
        }
        for p, s, c in query.all()
    ]
    return jsonify(result), 200

@main_bp.route("/api/products/<int:id>", methods=["PUT"])
@token_required
def update_product(current_user, id):
    product = Product.query.get_or_404(id)
    if not current_user.seller_profile or not current_user.seller_profile.is_approved or product.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "Unauthorized"}), 403
    
    data = request.get_json() or {}
    if "price_ghs" in data and data["price_ghs"] is not None:
        product.price_pesewas = int(round(float(data["price_ghs"]) * 100))
    elif "price_pesewas" in data and data["price_pesewas"] is not None:
        product.price_pesewas = int(data["price_pesewas"])
        
    if "discount_price_ghs" in data:
        product.discount_price_pesewas = int(round(float(data["discount_price_ghs"]) * 100)) if data["discount_price_ghs"] else None
    elif "discount_price_pesewas" in data:
        product.discount_price_pesewas = int(data["discount_price_pesewas"]) if data["discount_price_pesewas"] else None
        
    if "weight_kg" in data:
        product.weight_grams = int(round(float(data["weight_kg"]) * 1000)) if data["weight_kg"] is not None else None
    elif "weight_grams" in data:
        product.weight_grams = int(data["weight_grams"]) if data["weight_grams"] is not None else None
        
    # Handle discount duration presets or explicit expiry
    if "discount_duration" in data and data["discount_duration"]:
        from datetime import datetime, timezone, timedelta
        durations = {
            "2h": timedelta(hours=2),
            "6h": timedelta(hours=6),
            "12h": timedelta(hours=12),
            "24h": timedelta(hours=24),
            "48h": timedelta(hours=48),
            "1w": timedelta(days=7),
            "1m": timedelta(days=30),
        }
        dur = durations.get(data["discount_duration"])
        if dur:
            product.discount_expires_at = datetime.now(timezone.utc) + dur
    elif "discount_expires_at" in data:
        if data["discount_expires_at"]:
            from datetime import datetime
            product.discount_expires_at = datetime.fromisoformat(data["discount_expires_at"].replace("Z", "+00:00"))
        else:
            product.discount_expires_at = None
    elif "discount_duration" in data and not data["discount_duration"]:
        product.discount_expires_at = None

    if not product.discount_price_pesewas:
        product.discount_expires_at = None

    if "name" in data:
        product.name = data["name"]
    if "description" in data:
        product.description = data["description"]
        
    db.session.commit()
    return jsonify({"message": "Product updated"}), 200


@main_bp.route("/api/my-products", methods=["GET"])
@token_required
def get_my_products(current_user):
    if not current_user.seller_profile:
        return jsonify({"products": []}), 200
    products = Product.query.filter_by(
        seller_id=current_user.seller_profile.id
    ).order_by(Product.id.desc()).all()
    return jsonify({
        "products": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "price_pesewas": p.price_pesewas,
                "discount_price_pesewas": p.discount_price_pesewas,
                "discount_expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None,
                "is_active": p.is_active,
                "weight_grams": p.weight_grams,
                "logistics_type": p.logistics_type.value if hasattr(p.logistics_type, 'value') else str(p.logistics_type)
            }
            for p in products
        ]
    }), 200


@main_bp.route("/api/products/<int:product_id>", methods=["DELETE"])
@token_required
def delete_product(current_user, product_id):
    if not current_user.seller_profile and current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Unauthorized"}), 403
    
    product = Product.query.get_or_404(product_id)
    
    # Ownership verification
    if current_user.role != UserRole.ADMIN and product.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "You can only delete products from your own storefront."}), 403

    from models import SavedItem

    # Clean up associated records safely
    SavedItem.query.filter_by(product_id=product.id).delete()
    ProductInquiry.query.filter_by(product_id=product.id).delete()
    ModerationFlag.query.filter_by(target_type=FlagTarget.PRODUCT, target_id=product.id).delete()

    threads = ChatThread.query.filter_by(product_id=product.id).all()
    for t in threads:
        ChatMessage.query.filter_by(thread_id=t.id).delete()
        db.session.delete(t)

    orders = Order.query.filter_by(product_id=product.id).all()
    for o in orders:
        Review.query.filter_by(order_id=o.id).delete()
        db.session.delete(o)

    prod_name = product.name
    db.session.delete(product)
    db.session.commit()
    return jsonify({"message": f"Product '{prod_name}' has been deleted from the marketplace."}), 200

@main_bp.route("/saved")
def saved_page():
    return render_template("saved.html")

@main_bp.route("/shop-settings")
def shop_settings_page():
    return redirect("/settings?tab=store")

@main_bp.route("/api/saved_items", methods=["GET"])
@token_required
def get_saved_items(current_user):
    from models import SavedItem
    query = (
        db.session.query(Product, SellerProfile, Category)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .join(Category, Product.category_id == Category.id)
        .join(SavedItem, Product.id == SavedItem.product_id)
        .filter(SavedItem.user_id == current_user.id)
        .filter(Product.is_active == True)
    )
    
    # Calculate average rating per seller
    reviews_agg = db.session.query(Review.reviewee_id, db.func.avg(Review.rating)).group_by(Review.reviewee_id).all()
    seller_ratings = {r[0]: float(r[1]) for r in reviews_agg}
    
    result = []
    for p, s, c in query.all():
        res = {
            "id": p.id,
            "seller_id": s.id,
            "seller_user_id": s.user_id,
            "seller": s.business_name,
            "seller_type": s.seller_type.value if hasattr(s.seller_type, 'value') else str(s.seller_type),
            "is_verified": s.is_verified,
            "region": s.region,
            "category": c.name,
            "name": p.name,
            "description": p.description,
            "price_pesewas": p.price_pesewas,
            "price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
            "discount_price_pesewas": p.discount_price_pesewas,
            "discount_price_ghs": round(p.discount_price_pesewas / 100, 2) if p.discount_price_pesewas else None,
            "discount_expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None,
            "weight_grams": p.weight_grams,
            "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
            "logistics": p.logistics_type.value if hasattr(p.logistics_type, 'value') else str(p.logistics_type),
            "is_saved": True,
            "rating": seller_ratings.get(s.id)
        }
        result.append(res)
    return jsonify(result), 200

@main_bp.route("/api/saved_items/count", methods=["GET"])
@token_required
def get_saved_items_count(current_user):
    from models import SavedItem
    count = SavedItem.query.filter_by(user_id=current_user.id).count()
    return jsonify({"count": count}), 200

@main_bp.route("/api/saved_items", methods=["POST"])
@token_required
def toggle_saved_item(current_user):
    from models import SavedItem
    data = request.get_json() or {}
    product_id = data.get("product_id")
    if not product_id:
        return jsonify({"error": "product_id required"}), 400
        
    existing = SavedItem.query.filter_by(user_id=current_user.id, product_id=product_id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
        count = SavedItem.query.filter_by(user_id=current_user.id).count()
        return jsonify({"message": "Product unsaved", "is_saved": False, "count": count}), 200
    else:
        new_saved = SavedItem(user_id=current_user.id, product_id=product_id)
        db.session.add(new_saved)
        db.session.commit()
        count = SavedItem.query.filter_by(user_id=current_user.id).count()
        return jsonify({"message": "Product saved", "is_saved": True, "count": count}), 201

@main_bp.route("/api/shop-settings", methods=["GET"])
@token_required
def get_shop_settings(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You do not have a seller profile yet.", "is_seller": False}), 404
    sp = current_user.seller_profile
    return jsonify({
        "is_seller": True,
        "id": sp.id,
        "business_name": sp.business_name,
        "seller_type": sp.seller_type.value if hasattr(sp.seller_type, 'value') else str(sp.seller_type),
        "region": sp.region,
        "is_approved": sp.is_approved,
        "is_verified": sp.is_verified,
        "profile_picture": sp.profile_picture,
        "business_certificate": sp.business_certificate
    }), 200

@main_bp.route("/api/shop-settings", methods=["PUT"])
@token_required
def update_shop_settings(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "Only sellers can update shop settings."}), 403
    sp = current_user.seller_profile
    data = request.get_json() or {}
    
    if "business_name" in data and data["business_name"]:
        sp.business_name = data["business_name"].strip()
    if "seller_type" in data and data["seller_type"]:
        try:
            sp.seller_type = SellerType(data["seller_type"].lower())
        except:
            return jsonify({"error": "Invalid seller type"}), 400
    if "region" in data:
        sp.region = data["region"].strip() if data["region"] else None
        
    db.session.commit()
    return jsonify({
        "message": "Shop settings updated successfully!",
        "business_name": sp.business_name,
        "seller_type": sp.seller_type.value if hasattr(sp.seller_type, 'value') else str(sp.seller_type),
        "region": sp.region
    }), 200

@main_bp.route("/api/products", methods=["POST"])
@token_required
def create_product(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must apply for a Seller account first."}), 403
    if not current_user.seller_profile.is_approved:
        return jsonify({"error": "Your seller account is pending Admin approval. You cannot list products until approved."}), 403
    
    data = request.get_json() or {}
    
    # Natural GHS to pesewas conversion support
    price_pesewas = None
    if "price_pesewas" in data and data["price_pesewas"] is not None:
        price_pesewas = int(data["price_pesewas"])
    elif "price_ghs" in data and data["price_ghs"] is not None:
        price_pesewas = int(round(float(data["price_ghs"]) * 100))
    else:
        return jsonify({"error": "Product price is required"}), 400
        
    # Natural KG to grams conversion support
    weight_grams = None
    if "weight_grams" in data and data["weight_grams"] is not None:
        weight_grams = int(data["weight_grams"])
    elif "weight_kg" in data and data["weight_kg"] is not None:
        weight_grams = int(round(float(data["weight_kg"]) * 1000))
        
    # Discount in GHS or pesewas
    discount_pesewas = None
    discount_expires = None
    if "discount_price_pesewas" in data and data["discount_price_pesewas"] is not None:
        discount_pesewas = int(data["discount_price_pesewas"])
    elif "discount_price_ghs" in data and data["discount_price_ghs"] is not None:
        discount_pesewas = int(round(float(data["discount_price_ghs"]) * 100))

    if discount_pesewas and "discount_duration" in data and data["discount_duration"]:
        from datetime import datetime, timezone, timedelta
        durations = {
            "2h": timedelta(hours=2),
            "6h": timedelta(hours=6),
            "12h": timedelta(hours=12),
            "24h": timedelta(hours=24),
            "48h": timedelta(hours=48),
            "1w": timedelta(days=7),
            "1m": timedelta(days=30),
        }
        dur = durations.get(data["discount_duration"])
        if dur:
            discount_expires = datetime.now(timezone.utc) + dur
    elif discount_pesewas and "discount_expires_at" in data and data["discount_expires_at"]:
        from datetime import datetime
        discount_expires = datetime.fromisoformat(data["discount_expires_at"].replace("Z", "+00:00"))

    new_product = Product(
        seller_id=current_user.seller_profile.id,
        category_id=int(data["category_id"]),
        name=data["name"].strip(),
        description=data.get("description", "").strip(),
        price_pesewas=price_pesewas,
        discount_price_pesewas=discount_pesewas,
        discount_expires_at=discount_expires,
        weight_grams=weight_grams,
        logistics_type=LogisticsType(data.get("logistics_type", "seller_delivery").lower()),
    )
    db.session.add(new_product)
    db.session.commit()
    return jsonify({"message": "Product listed!", "product_id": new_product.id}), 201


@main_bp.route("/api/sellers/<int:seller_id>", methods=["GET"])
def get_seller(seller_id):
    seller = SellerProfile.query.get_or_404(seller_id)
    products = Product.query.filter_by(seller_id=seller_id, is_active=True).all()
    return (
        jsonify(
            {
                "id": seller.id,
                "user_id": seller.user_id,
                "business_name": seller.business_name,
                "is_verified": seller.is_verified,
                "profile_picture": seller.profile_picture,
                "region": seller.region,
                "products": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "description": p.description,
                        "price_pesewas": p.price_pesewas,
                        "price_ghs": round(p.price_pesewas / 100, 2) if p.price_pesewas else 0,
                        "discount_price_pesewas": p.discount_price_pesewas,
                        "discount_price_ghs": round(p.discount_price_pesewas / 100, 2) if p.discount_price_pesewas else None,
                        "discount_expires_at": (p.discount_expires_at.strftime('%Y-%m-%dT%H:%M:%SZ') if p.discount_expires_at else None),
                        "weight_grams": p.weight_grams,
                        "weight_kg": round(p.weight_grams / 1000, 2) if p.weight_grams else None,
                        "logistics": p.logistics_type.value
                    }
                    for p in products
                ],
            }
        ),
        200,
    )


# --- PHASE 3 SOCIAL & MODERATION ---
@main_bp.route("/api/chat/thread", methods=["POST"])
@token_required
def create_thread(current_user):
    data = request.get_json()
    product = Product.query.get_or_404(data["product_id"])
    thread = ChatThread.query.filter_by(
        buyer_id=current_user.id, seller_id=product.seller_id, product_id=product.id
    ).first()
    if not thread:
        thread = ChatThread(
            buyer_id=current_user.id, seller_id=product.seller_id, product_id=product.id
        )
        db.session.add(thread)
        db.session.commit()
    return jsonify({"thread_id": thread.id}), 200


@main_bp.route("/api/chat/threads", methods=["GET"])
@token_required
def get_threads(current_user):
    seller_prof_id = (
        current_user.seller_profile.id if current_user.seller_profile else -1
    )
    threads = ChatThread.query.filter(
        (ChatThread.buyer_id == current_user.id)
        | (ChatThread.seller_id == seller_prof_id)
    ).order_by(ChatThread.updated_at.desc()).all()
    result = []
    for t in threads:
        p = Product.query.get(t.product_id)
        product_name = p.name if p else "Deleted Product"
        product_price_ghs = round(p.price_pesewas / 100, 2) if (p and p.price_pesewas) else 0
        seller_prof = SellerProfile.query.get(t.seller_id)
        partner = (
            seller_prof.business_name
            if seller_prof and current_user.id == t.buyer_id
            else (User.query.get(t.buyer_id).full_name or User.query.get(t.buyer_id).email if User.query.get(t.buyer_id) else "User")
        )
        result.append(
            {
                "thread_id": t.id,
                "product_id": t.product_id,
                "product_name": product_name,
                "product_price_ghs": product_price_ghs,
                "partner_name": partner,
                "is_seller": current_user.id != t.buyer_id
            }
        )
    return jsonify(result), 200

@main_bp.route("/api/chat/thread/<int:thread_id>", methods=["GET"])
@token_required
def get_thread_detail(current_user, thread_id):
    t = ChatThread.query.get_or_404(thread_id)
    p = Product.query.get(t.product_id)
    seller_prof = SellerProfile.query.get(t.seller_id)
    partner = (
        seller_prof.business_name
        if seller_prof and current_user.id == t.buyer_id
        else (User.query.get(t.buyer_id).full_name or User.query.get(t.buyer_id).email if User.query.get(t.buyer_id) else "User")
    )
    return jsonify({
        "thread_id": t.id,
        "product_id": t.product_id,
        "seller_id": t.seller_id,
        "product_name": p.name if p else "Market Product",
        "product_price_ghs": round(p.price_pesewas / 100, 2) if (p and p.price_pesewas) else 0,
        "weight_kg": round(p.weight_grams / 1000, 2) if (p and p.weight_grams) else None,
        "seller_name": seller_prof.business_name if seller_prof else "Seller",
        "partner_name": partner,
        "region": seller_prof.region if seller_prof else "Ghana"
    }), 200

@main_bp.route("/api/chat/messages/<int:thread_id>", methods=["GET"])
@token_required
def get_messages(current_user, thread_id):
    messages = (
        ChatMessage.query.filter_by(thread_id=thread_id)
        .order_by(ChatMessage.created_at.asc())
        .all()
    )
    return (
        jsonify([{"sender_id": m.sender_id, "message": m.message} for m in messages]),
        200,
    )


@main_bp.route("/api/report", methods=["POST"])
@token_required
def report_target(current_user):
    data = request.get_json()
    new_flag = ModerationFlag(
        reporter_id=current_user.id,
        target_type=FlagTarget(data["type"]),
        target_id=data["target_id"],
        reason=data["reason"],
    )
    db.session.add(new_flag)
    db.session.commit()
    return jsonify({"message": "Report submitted."}), 200


@main_bp.route("/api/block", methods=["POST"])
@token_required
def block_user(current_user):
    data = request.get_json() or {}
    target_user_id = data.get("user_id")
    if not target_user_id:
        return jsonify({"error": "user_id required"}), 400
    if current_user.id == target_user_id:
        return jsonify({"error": "You cannot block yourself."}), 400
    if not UserBlock.query.filter_by(
        blocker_id=current_user.id, blocked_id=target_user_id
    ).first():
        db.session.add(
            UserBlock(blocker_id=current_user.id, blocked_id=target_user_id)
        )
        db.session.commit()
    return jsonify({"message": "User blocked."}), 200


@main_bp.route("/api/unblock", methods=["POST"])
@token_required
def unblock_user(current_user):
    data = request.get_json() or {}
    target_user_id = data.get("user_id")
    if not target_user_id:
        return jsonify({"error": "user_id required"}), 400
    block = UserBlock.query.filter_by(
        blocker_id=current_user.id, blocked_id=target_user_id
    ).first()
    if block:
        db.session.delete(block)
        db.session.commit()
    return jsonify({"message": "User unblocked."}), 200


# --- PHASE 3 GOD-MODE ADMIN ENGINES ---
@main_bp.route("/api/admin/sellers", methods=["GET"])
@token_required
def admin_get_sellers(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    sellers = SellerProfile.query.order_by(SellerProfile.id.desc()).all()
    return (
        jsonify(
            [
                {
                    "id": s.id,
                    "user_id": s.user_id,
                    "name": s.business_name,
                    "business_name": s.business_name,
                    "seller_type": s.seller_type.value if hasattr(s.seller_type, 'value') else str(s.seller_type),
                    "region": s.region or "Unknown",
                    "approved": s.is_approved,
                    "is_approved": s.is_approved,
                    "verified": s.is_verified,
                    "is_verified": s.is_verified,
                    "business_certificate": s.business_certificate,
                    "profile_picture": s.profile_picture,
                    "user_email": s.user.email if s.user else "Unknown",
                    "user_name": s.user.full_name if s.user else "Unknown",
                }
                for s in sellers
            ]
        ),
        200,
    )


@main_bp.route("/api/admin/sellers/<int:seller_id>/approve", methods=["POST"])
@token_required
def admin_approve_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_approved = True
    db.session.commit()
    return jsonify({"message": f"Seller '{seller.business_name}' approved successfully."}), 200


@main_bp.route("/api/admin/sellers/<int:seller_id>/reject", methods=["POST"])
@token_required
def admin_reject_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get_or_404(seller_id)
    seller.is_approved = False
    for p in Product.query.filter_by(seller_id=seller.id).all():
        p.is_active = False
    db.session.commit()
    return jsonify({"message": f"Seller '{seller.business_name}' approval revoked."}), 200


@main_bp.route("/api/admin/verify/<int:seller_id>", methods=["POST"])
@token_required
def admin_verify_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get(seller_id)
    seller.is_verified = True
    seller.is_approved = True
    db.session.commit()
    return jsonify({"message": f"Seller '{seller.business_name}' granted Verification Badge."}), 200


@main_bp.route("/api/admin/unverify/<int:seller_id>", methods=["POST"])
@token_required
def admin_unverify_seller(current_user, seller_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    seller = SellerProfile.query.get(seller_id)
    seller.is_verified = False
    db.session.commit()
    return jsonify({"message": f"Verification Badge removed from '{seller.business_name}'."}), 200


@main_bp.route("/api/admin/reviews", methods=["GET"])
@token_required
def admin_get_reviews(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    reviews = Review.query.all()
    return (
        jsonify(
            [{"id": r.id, "rating": r.rating, "comment": r.comment} for r in reviews]
        ),
        200,
    )


@main_bp.route("/api/admin/reviews/<int:review_id>", methods=["DELETE"])
@token_required
def admin_delete_review(current_user, review_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    review = Review.query.get(review_id)
    db.session.delete(review)
    db.session.commit()
    return jsonify({"message": "Review deleted."}), 200


@main_bp.route("/api/admin/flags", methods=["GET"])
@token_required
def admin_get_flags(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    flags = ModerationFlag.query.all()
    return (
        jsonify(
            [
                {
                    "id": f.id,
                    "target": f.target_type.value,
                    "reason": f.reason,
                    "resolved": f.is_resolved,
                }
                for f in flags
            ]
        ),
        200,
    )


@main_bp.route("/api/support", methods=["POST"])
@token_required
def create_support_ticket(current_user):
    data = request.get_json()
    if not data or not data.get("subject") or not data.get("message"): return jsonify({"error": "Subject and Message required"}), 400
    ticket = SupportTicket(user_id=current_user.id, subject=data["subject"], message=data["message"])
    db.session.add(ticket)
    db.session.commit()
    return jsonify({"message": "Ticket securely transmitted to Admin HQ."}), 201

@main_bp.route("/api/admin/support", methods=["GET"])
@token_required
def admin_get_support(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    tickets = SupportTicket.query.all()
    from models import User
    res = []
    for t in tickets:
        u = User.query.get(t.user_id)
        res.append({
            "id": t.id,
            "subject": t.subject,
            "message": t.message,
            "resolved": t.is_resolved,
            "email": u.email if u else "Unknown"
        })
    return jsonify(res), 200


@main_bp.route("/api/admin/chats", methods=["GET"])
@token_required
def admin_get_chats(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    threads = ChatThread.query.all()
    result = []
    for t in threads:
        p = Product.query.get(t.product_id)
        product_name = p.name if p else "Unknown Product"
        buyer = User.query.get(t.buyer_id)
        seller = SellerProfile.query.get(t.seller_id)
        seller_user = User.query.get(seller.user_id) if seller else None
        
        messages = ChatMessage.query.filter_by(thread_id=t.id).order_by(ChatMessage.created_at.asc()).all()
        msg_list = [{"sender_id": m.sender_id, "content": m.message, "created_at": m.created_at.isoformat()} for m in messages]
        
        result.append({
            "thread_id": t.id,
            "product_name": product_name,
            "buyer_email": buyer.email if buyer else "Unknown",
            "seller_email": seller_user.email if seller_user else "Unknown",
            "messages": msg_list
        })
    return jsonify(result), 200

@main_bp.route("/api/admin/support/<int:ticket_id>/reply", methods=["POST"])
@token_required
def admin_reply_support(current_user, ticket_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    ticket = SupportTicket.query.get_or_404(ticket_id)
    ticket.is_resolved = True
    db.session.commit()
    return jsonify({"message": "Reply sent securely and ticket marked resolved."}), 200


@main_bp.route("/api/admin/users", methods=["GET"])
@token_required
def admin_get_users(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    users = User.query.order_by(User.id.desc()).all()
    result = []
    for u in users:
        sp = u.seller_profile
        p_count = Product.query.filter_by(seller_id=sp.id).count() if sp else 0
        is_del = getattr(u, 'is_deleted', False)
        if is_del:
            status = "deleted"
        elif not u.is_active:
            status = "suspended"
        else:
            status = "active"

        user_region = (sp.region if sp and sp.region else getattr(u, 'region', None)) or "Ghana"

        result.append({
            "id": u.id,
            "email": u.email,
            "full_name": u.full_name or "",
            "dob": getattr(u, 'dob', None) or "Not set",
            "gender": getattr(u, 'gender', None) or "Not specified",
            "region": user_region,
            "role": u.role.value,
            "is_active": u.is_active,
            "is_deleted": is_del,
            "status": status,
            "created_at": u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else "",
            "is_seller": sp is not None,
            "business_name": sp.business_name if sp else None,
            "seller_type": sp.seller_type.value if sp else None,
            "is_verified": sp.is_verified if sp else False,
            "product_count": p_count
        })
    return jsonify(result), 200


@main_bp.route("/api/admin/users/<int:user_id>", methods=["DELETE"])
@token_required
def admin_delete_user(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    if current_user.id == user_id:
        return jsonify({"error": "You cannot delete your own admin account."}), 400
    
    target_user = User.query.get(user_id)
    if not target_user:
        return jsonify({"error": "User not found."}), 404

    permanent = request.args.get("permanent", "false").lower() == "true"

    if not permanent:
        # Soft delete: mark deleted and inactive, deactivate seller listings, keep history
        target_user.is_deleted = True
        target_user.is_active = False
        if target_user.seller_profile:
            for p in Product.query.filter_by(seller_id=target_user.seller_profile.id).all():
                p.is_active = False
        db.session.commit()
        return jsonify({
            "message": f"User {target_user.email} moved to Deleted Users archive. You can restore or permanently wipe them anytime.",
            "is_deleted": True
        }), 200

    # Permanent Wipe from Database
    from models import (
        SavedItem, ModerationFlag, UserBlock, ChatMessage, ChatThread,
        Order, Review, ProductInquiry, SupportTicket
    )

    SavedItem.query.filter_by(user_id=user_id).delete()
    ChatMessage.query.filter_by(sender_id=user_id).delete()
    UserBlock.query.filter((UserBlock.blocker_id == user_id) | (UserBlock.blocked_id == user_id)).delete()
    ModerationFlag.query.filter_by(reporter_id=user_id).delete()
    SupportTicket.query.filter_by(user_id=user_id).delete()
    ProductInquiry.query.filter_by(buyer_id=user_id).delete()
    Review.query.filter((Review.reviewer_id == user_id) | (Review.reviewee_id == user_id)).delete()

    if target_user.seller_profile:
        seller_id = target_user.seller_profile.id
        orders_seller = Order.query.filter_by(seller_id=seller_id).all()
        for o in orders_seller:
            Review.query.filter_by(order_id=o.id).delete()
            db.session.delete(o)

        prods = Product.query.filter_by(seller_id=seller_id).all()
        for p in prods:
            SavedItem.query.filter_by(product_id=p.id).delete()
            ProductInquiry.query.filter_by(product_id=p.id).delete()
            ChatThread.query.filter_by(product_id=p.id).delete()
            db.session.delete(p)

        ChatThread.query.filter_by(seller_id=seller_id).delete()
        db.session.delete(target_user.seller_profile)

    orders_buyer = Order.query.filter_by(buyer_id=user_id).all()
    for o in orders_buyer:
        Review.query.filter_by(order_id=o.id).delete()
        db.session.delete(o)

    ChatThread.query.filter_by(buyer_id=user_id).delete()
    email_deleted = target_user.email
    db.session.delete(target_user)
    db.session.commit()
    return jsonify({"message": f"User {email_deleted} permanently wiped from platform database."}), 200


@main_bp.route("/api/admin/users/<int:user_id>/restore", methods=["POST"])
@token_required
def admin_restore_user(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    target_user = User.query.get_or_404(user_id)
    target_user.is_deleted = False
    target_user.is_active = True
    if target_user.seller_profile:
        for p in Product.query.filter_by(seller_id=target_user.seller_profile.id).all():
            p.is_active = True
    db.session.commit()
    return jsonify({"message": f"User {target_user.email} successfully restored to Active Users."}), 200


@main_bp.route("/api/admin/users/<int:user_id>/toggle-status", methods=["POST"])
@token_required
def admin_toggle_user_status(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    if current_user.id == user_id:
        return jsonify({"error": "You cannot deactivate your own admin account."}), 400
    target = User.query.get_or_404(user_id)
    target.is_active = not target.is_active
    if not target.is_active and target.seller_profile:
        for p in Product.query.filter_by(seller_id=target.seller_profile.id).all():
            p.is_active = False
    db.session.commit()
    status_label = "activated" if target.is_active else "suspended / deactivated"
    return jsonify({"message": f"User {target.email} is now {status_label}.", "is_active": target.is_active}), 200


@main_bp.route("/api/admin/users/<int:user_id>/message", methods=["POST"])
@token_required
def admin_message_user(current_user, user_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    target = User.query.get_or_404(user_id)
    data = request.get_json() or {}
    subject = data.get("subject", "Official Message from Administration")
    message = data.get("message")
    if not message:
        return jsonify({"error": "Message content is required."}), 400
    ticket = SupportTicket(
        user_id=target.id,
        subject=subject,
        message=f"[ADMIN MESSAGE]: {message}",
        is_resolved=False
    )
    db.session.add(ticket)
    db.session.commit()
    return jsonify({"message": f"Direct message sent to {target.email}."}), 200


@main_bp.route("/api/admin/announcements", methods=["POST"])
@token_required
def admin_broadcast_announcement(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    data = request.get_json() or {}
    message = data.get("message")
    title = data.get("title", "Platform Official Notice")
    region = (data.get("region") or "All Regions").strip()
    if not message:
        return jsonify({"error": "Announcement message is required."}), 400
    
    # Save persistent Announcement with target region
    new_announcement = Announcement(title=title, message=message, region=region, is_active=True)
    db.session.add(new_announcement)

    # If targeted to specific region, notify matching users; otherwise notify all
    if region and region.lower() not in ["all", "all regions"]:
        users = User.query.filter(
            (User.region.ilike(f"%{region}%")) |
            (User.seller_profile.has(SellerProfile.region.ilike(f"%{region}%")))
        ).all()
        if not users:
            users = User.query.all()
    else:
        users = User.query.all()

    for u in users:
        ticket = SupportTicket(
            user_id=u.id,
            subject=f"[ANNOUNCEMENT: {region}] {title}",
            message=message,
            is_resolved=False
        )
        db.session.add(ticket)
    db.session.commit()
    target_desc = f"{region} region" if region.lower() not in ["all", "all regions"] else "Nationwide (All Regions)"
    return jsonify({
        "message": f"Broadcast successfully published to ticker for {target_desc} and sent to {len(users)} users.",
        "announcement_id": new_announcement.id,
        "region": region
    }), 200


@main_bp.route("/api/admin/announcements", methods=["GET"])
@token_required
def admin_get_announcements(current_user):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    anns = Announcement.query.order_by(Announcement.id.desc()).all()
    return jsonify([
        {
            "id": a.id,
            "title": a.title,
            "message": a.message,
            "region": getattr(a, 'region', 'All Regions') or 'All Regions',
            "is_active": a.is_active,
            "created_at": a.created_at.strftime("%Y-%m-%d %H:%M") if a.created_at else ""
        }
        for a in anns
    ]), 200


@main_bp.route("/api/admin/announcements/<int:ann_id>", methods=["DELETE"])
@token_required
def admin_delete_announcement(current_user, ann_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    ann = Announcement.query.get_or_404(ann_id)
    db.session.delete(ann)
    db.session.commit()
    return jsonify({"message": "Announcement removed from ticker."}), 200


@main_bp.route("/api/ticker", methods=["GET"])
def get_ticker_feed():
    from datetime import datetime, timezone
    now_utc_naive = datetime.utcnow()
    user_region = request.args.get("region", "").strip()

    # 1. Fetch active Flash Deals
    deal_products = (
        db.session.query(Product, SellerProfile)
        .join(SellerProfile, Product.seller_id == SellerProfile.id)
        .filter(
            Product.is_active == True,
            SellerProfile.is_approved == True,
            Product.discount_price_pesewas.isnot(None),
            Product.discount_expires_at > now_utc_naive
        )
        .order_by(Product.discount_expires_at.asc())
        .limit(10)
        .all()
    )

    # 2. Fetch active Platform Announcements (Filtered by region if specified)
    if user_region and user_region.lower() not in ["all", "all regions"]:
        announcements = (
            Announcement.query.filter(
                Announcement.is_active == True,
                (Announcement.region == "All Regions") | (Announcement.region.ilike(f"%{user_region}%"))
            )
            .order_by(Announcement.id.desc())
            .limit(6)
            .all()
        )
    else:
        announcements = (
            Announcement.query.filter_by(is_active=True)
            .order_by(Announcement.id.desc())
            .limit(6)
            .all()
        )

    feed_items = []

    # Populate active ticker announcements without childish emojis
    for a in announcements:
        ann_region = getattr(a, 'region', 'All Regions') or 'All Regions'
        badge_title = ann_region.upper() if ann_region != 'All Regions' else "ANNOUNCEMENT"
        feed_items.append({
            "type": "announcement",
            "id": a.id,
            "badge": badge_title,
            "title": a.title,
            "region": ann_region,
            "short_text": f"{badge_title}: {a.title} – {a.message}",
            "full_text": a.message,
            "created_at": a.created_at.strftime("%b %d, %Y %H:%M") if a.created_at else "",
            "link": None
        })

    # Add active flash deals
    for p, s in deal_products:
        pct = round((1 - p.discount_price_pesewas / p.price_pesewas) * 100) if p.price_pesewas else 0
        exp = p.discount_expires_at
        if exp:
            if exp.tzinfo is not None:
                diff = exp - datetime.now(timezone.utc)
            else:
                diff = exp - now_utc_naive
            hours_left = max(0, int(diff.total_seconds() // 3600))
            mins_left = max(0, int((diff.total_seconds() % 3600) // 60))
            time_str = f"{hours_left}h {mins_left}m left" if hours_left > 0 else f"{mins_left}m left"
        else:
            time_str = "Limited time"

        feed_items.append({
            "type": "deal",
            "id": p.id,
            "badge": "FLASH DEAL",
            "title": f"{p.name} ({pct}% OFF)",
            "short_text": f"FLASH DEAL: {p.name} at {(p.discount_price_pesewas/100):.2f} GH₵ ({pct}% OFF) • {time_str} • {s.business_name} ({s.region or 'Ghana'})",
            "full_text": f"Special Flash Deal on {p.name}!\n\n• Regular Price: {(p.price_pesewas/100):.2f} GH₵\n• Flash Deal Price: {(p.discount_price_pesewas/100):.2f} GH₵ ({pct}% OFF)\n• Time Remaining: {time_str}\n• Vendor: {s.business_name} ({s.region or 'Ghana'})\n• Details: {p.description or 'Quality produce available for purchase.'}",
            "teaser_text": f"FLASH DEAL: {p.name} ({pct}% OFF) • Member Exclusive • Sign in to claim discount",
            "teaser_full": f"Flash Deal on {p.name} ({pct}% OFF)\n\nThis promotional pricing and supplier contact are reserved for registered KFarmer members.\n\nSign in or register a free account to unlock member discounts, view pickup details, and complete your order before expiry.",
            "pct": pct,
            "product_name": p.name,
            "expires_at": p.discount_expires_at.isoformat() if p.discount_expires_at else None,
            "product_id": p.id,
            "seller_id": s.id,
            "link": f"/store/{s.id}?highlight={p.id}"
        })

    response = jsonify({
        "items": feed_items,
        "deals": [p.id for p, _ in deal_products],
        "announcements": [a.id for a in announcements]
    })
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response, 200


@main_bp.route("/api/admin/flags/<int:flag_id>/resolve", methods=["POST"])
@token_required
def admin_resolve_flag(current_user, flag_id):
    if current_user.role != UserRole.ADMIN:
        return jsonify({"error": "Admin only."}), 403
    flag = ModerationFlag.query.get_or_404(flag_id)
    flag.is_resolved = True
    db.session.commit()
    return jsonify({"message": "Report marked resolved."}), 200

# --- NEW API ROUTES ---
@main_bp.route("/api/inbox", methods=["GET"])
@token_required
def get_inbox(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must be a seller."}), 403
    
    threads = ChatThread.query.filter_by(seller_id=current_user.seller_profile.id).all()
    result = []
    for thread in threads:
        product = Product.query.get(thread.product_id)
        buyer = User.query.get(thread.buyer_id)
        if not product or not buyer:
            continue
        
        latest_message = ChatMessage.query.filter_by(thread_id=thread.id).order_by(ChatMessage.created_at.desc()).first()
        latest_message_text = latest_message.message if latest_message else "Started a negotiation chat."
        
        date_str = thread.updated_at.strftime("%Y-%m-%d") if hasattr(thread, 'updated_at') and thread.updated_at else datetime.utcnow().strftime("%Y-%m-%d")

        result.append({
            "is_product_active": product.is_active,
            "product_id": product.id,
            "product_name": product.name,
            "buyer_id": buyer.id,
            "buyer_email": buyer.email,
            "date": date_str,
            "message": latest_message_text
        })
    return jsonify(result), 200

@main_bp.route("/api/orders/accept-deal", methods=["POST"])
@token_required
def accept_deal(current_user):
    if not current_user.seller_profile:
        return jsonify({"error": "You must be a seller."}), 403
    
    data = request.get_json()
    product_id = data.get("product_id")
    buyer_id = data.get("buyer_id")
    
    product = Product.query.get(product_id)
    if not product or product.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "Unauthorized"}), 403
        
    new_order = Order(
        buyer_id=buyer_id,
        seller_id=current_user.seller_profile.id,
        product_id=product_id,
        status=OrderStatus.AGREED
    )
    db.session.add(new_order)
    product.is_active = False
    db.session.commit()
    
    return jsonify({"message": "Deal accepted."}), 200

@main_bp.route("/api/orders", methods=["GET"])
@token_required
def get_orders(current_user):
    purchases = Order.query.filter_by(buyer_id=current_user.id).all()
    sales = Order.query.filter_by(seller_id=current_user.seller_profile.id).all() if current_user.seller_profile else []
    
    def format_order(order, is_sale):
        product = Product.query.get(order.product_id)
        if is_sale:
            buyer = User.query.get(order.buyer_id)
            partner_name = buyer.email if buyer else "Unknown"
        else:
            seller_prof = SellerProfile.query.get(order.seller_id)
            partner_name = seller_prof.business_name if seller_prof else "Unknown"
            
        return {
            "product_name": product.name if product else "Unknown",
            "order_id": order.id,
            "seller_name": partner_name,
            "status": order.status.value
        }

    return jsonify({
        "purchases": [format_order(o, False) for o in purchases],
        "sales": [format_order(o, True) for o in sales]
    }), 200

@main_bp.route("/api/orders/<int:order_id>/finalize", methods=["POST"])
@token_required
def finalize_order(current_user, order_id):
    if not current_user.seller_profile:
        return jsonify({"error": "Unauthorized"}), 403
        
    order = Order.query.get(order_id)
    if not order or order.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "Unauthorized"}), 403
        
    order.status = OrderStatus.COMPLETED
    db.session.commit()
    return jsonify({"message": "Order finalized."}), 200

@main_bp.route("/api/orders/<int:order_id>/cancel", methods=["POST"])
@token_required
def cancel_order(current_user, order_id):
    if not current_user.seller_profile:
        return jsonify({"error": "Unauthorized"}), 403
        
    data = request.get_json()
    reason = data.get("reason", "")
    
    order = Order.query.get(order_id)
    if not order or order.seller_id != current_user.seller_profile.id:
        return jsonify({"error": "Unauthorized"}), 403
        
    order.status = OrderStatus.CANCELLED
    order.cancellation_reason = reason
    
    product = Product.query.get(order.product_id)
    if product:
        product.is_active = True
        
    db.session.commit()
    return jsonify({"message": "Order cancelled."}), 200


# --- HTML WEB ROUTES ---
@main_bp.route("/")
def home():
    return render_template("index.html")


@main_bp.route("/login")
def login_page():
    return render_template("login.html")


@main_bp.route("/register")
def register_page():
    return render_template("register.html")


@main_bp.route("/dashboard")
def dashboard_page():
    categories = Category.query.all()
    return render_template("dashboard.html", categories=categories)


@main_bp.route("/inbox")
def inbox_page():
    return render_template("inbox.html")


@main_bp.route("/upgrade")
def upgrade_page():
    return render_template("upgrade.html")


@main_bp.route("/orders")
def orders_page():
    return render_template("orders.html")


@main_bp.route("/settings")
def settings_page():
    return render_template("settings.html")


@main_bp.route("/admin")
def admin_page():
    return render_template("admin.html")


@main_bp.route("/chat")
def chat_page():
    return render_template("chats.html")


@main_bp.route("/store/<int:seller_id>")
def store_page(seller_id):
    return render_template("store.html", seller_id=seller_id)


@main_bp.route("/product/<int:product_id>")
def product_page(product_id):
    product = Product.query.get_or_404(product_id)
    return redirect(f"/store/{product.seller_id}?highlight={product.id}")

