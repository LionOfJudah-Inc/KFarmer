from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone
from enum import Enum

db = SQLAlchemy()


# --- ENUMS ---
class UserRole(Enum):
    BUYER = "buyer"
    ADMIN = "admin"


class SellerType(Enum):
    FARMER = "farmer"
    WAREHOUSE = "warehouse"
    SHOP = "shop"


class LogisticsType(Enum):
    PICKUP = "pickup"
    SELLER_DELIVERY = "seller_delivery"
    NEGOTIATE = "negotiate"


class OrderStatus(Enum):
    NEGOTIATING = "negotiating"
    AGREED = "agreed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class FlagTarget(Enum):
    PRODUCT = "product"
    SELLER = "seller"
    USER = "user"


class SmartEnum(db.TypeDecorator):
    """Case-insensitive Enum binding and loading to survive heterogeneous DB column states."""
    impl = db.String(50)
    cache_ok = True

    def __init__(self, enum_cls, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.enum_cls = enum_cls

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, self.enum_cls):
            return value.value
        val_str = str(value).strip().lower()
        for member in self.enum_cls:
            if member.name.lower() == val_str or member.value.lower() == val_str:
                return member.value
        return val_str

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        val_str = str(value).strip().lower()
        for member in self.enum_cls:
            if member.name.lower() == val_str or member.value.lower() == val_str:
                return member
        return None


# --- CORE MODELS ---
class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(100), nullable=True)  # Phase 3
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    dob = db.Column(db.String(50), nullable=True)  # Date of Birth
    gender = db.Column(db.String(50), nullable=True)  # Male / Female / Other
    region = db.Column(db.String(100), nullable=True)  # Ghana Administrative Region
    phone = db.Column(db.String(25), nullable=True, index=True)  # Strict E.164 (+233...)
    terms_agreed = db.Column(db.Boolean, default=False, nullable=True)
    terms_agreed_at = db.Column(db.DateTime, nullable=True)
    role = db.Column(SmartEnum(UserRole), default=UserRole.BUYER, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_deleted = db.Column(db.Boolean, default=False, nullable=False)
    email_verified = db.Column(db.Boolean, default=True, nullable=False)
    profile_picture = db.Column(db.String(255), nullable=True)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )
    seller_profile = db.relationship(
        "SellerProfile", backref="user", uselist=False, cascade="all, delete-orphan"
    )


class SellerProfile(db.Model):
    __tablename__ = "seller_profiles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, unique=True
    )
    business_name = db.Column(db.String(100), nullable=False)
    seller_type = db.Column(SmartEnum(SellerType), default=SellerType.FARMER, nullable=False)
    region = db.Column(db.String(100), nullable=True)
    is_approved = db.Column(db.Boolean, default=False, nullable=False)
    is_verified = db.Column(db.Boolean, default=False, nullable=False)  # Phase 3 Badges
    profile_picture = db.Column(db.String(255), nullable=True)  # Phase 3 File Uploads
    business_certificate = db.Column(
        db.String(255), nullable=True
    )  # Phase 3 File Uploads


class Category(db.Model):
    __tablename__ = "categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)


class Product(db.Model):
    __tablename__ = "products"
    id = db.Column(db.Integer, primary_key=True)
    seller_id = db.Column(
        db.Integer, db.ForeignKey("seller_profiles.id"), nullable=False
    )
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price_pesewas = db.Column(db.BigInteger, nullable=False)
    discount_price_pesewas = db.Column(db.BigInteger, nullable=True)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    discount_expires_at = db.Column(db.DateTime, nullable=True)
    weight_grams = db.Column(db.Integer, nullable=True)
    image_filename = db.Column(db.String(255), nullable=True)
    logistics_type = db.Column(SmartEnum(LogisticsType), default=LogisticsType.PICKUP, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class SavedItem(db.Model):
    __tablename__ = "saved_items"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    saved_at_discount = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class ProductInquiry(db.Model):
    __tablename__ = "product_inquiries"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


# --- PHASE 3: THE CHAT ENGINE ---
class ChatThread(db.Model):
    __tablename__ = "chat_threads"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    seller_id = db.Column(
        db.Integer, db.ForeignKey("seller_profiles.id"), nullable=False
    )
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class ChatMessage(db.Model):
    __tablename__ = "chat_messages"
    id = db.Column(db.Integer, primary_key=True)
    thread_id = db.Column(db.Integer, db.ForeignKey("chat_threads.id"), nullable=False)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    image_filename = db.Column(db.String(255), nullable=True)
    attachment_type = db.Column(db.String(20), nullable=True)
    attachment_name = db.Column(db.String(255), nullable=True)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


# --- PHASE 3: CONTACT SUPPORT TICKETS ---
class SupportTicket(db.Model):
    __tablename__ = "support_tickets"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    subject = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_resolved = db.Column(db.Boolean, default=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


# --- TRANSACTION & MODERATION ---
class Order(db.Model):
    __tablename__ = "orders"
    id = db.Column(db.Integer, primary_key=True)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    seller_id = db.Column(
        db.Integer, db.ForeignKey("seller_profiles.id"), nullable=False
    )
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    status = db.Column(
        SmartEnum(OrderStatus), default=OrderStatus.NEGOTIATING, nullable=False
    )
    cancellation_reason = db.Column(db.String(255), nullable=True)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class Review(db.Model):
    __tablename__ = "reviews"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(
        db.Integer, db.ForeignKey("orders.id"), nullable=False, unique=True
    )
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    reviewee_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text, nullable=True)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class ModerationFlag(db.Model):
    __tablename__ = "moderation_flags"
    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    target_type = db.Column(SmartEnum(FlagTarget), nullable=False)
    target_id = db.Column(db.Integer, nullable=False)
    category = db.Column(db.String(100), nullable=True)
    reason = db.Column(db.Text, nullable=False)
    evidence_file = db.Column(db.String(255), nullable=True)
    is_resolved = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class UserBlock(db.Model):
    __tablename__ = "user_blocks"
    id = db.Column(db.Integer, primary_key=True)
    blocker_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    blocked_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class TokenBlocklist(db.Model):
    __tablename__ = "token_blocklist"
    id = db.Column(db.Integer, primary_key=True)
    jti = db.Column(db.String(50), nullable=False, index=True)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class PasswordResetOTP(db.Model):
    __tablename__ = "password_reset_otps"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    otp_hash = db.Column(db.String(255), nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    is_used = db.Column(db.Boolean, default=False, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class EmailVerificationOTP(db.Model):
    __tablename__ = "email_verification_otps"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    otp_hash = db.Column(db.String(255), nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    is_used = db.Column(db.Boolean, default=False, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class UploadedDocument(db.Model):
    __tablename__ = "uploaded_documents"
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), unique=True, nullable=False, index=True)
    content_type = db.Column(db.String(100), nullable=False, default="application/octet-stream")
    data = db.Column(db.LargeBinary, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class Announcement(db.Model):
    __tablename__ = "announcements"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    region = db.Column(db.String(100), default="All Regions", nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


# --- ARCHITECTURAL INVARIANT MODELS ---

class IdempotencyRecord(db.Model):
    __tablename__ = "idempotency_records"
    id = db.Column(db.Integer, primary_key=True)
    idempotency_key = db.Column(db.String(128), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    endpoint = db.Column(db.String(200), nullable=False)
    status_code = db.Column(db.Integer, nullable=False)
    response_body = db.Column(db.Text, nullable=False)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class FinancialLedgerEntry(db.Model):
    """Immutable, write-only financial accounting ledger (BIGINT minor units)."""
    __tablename__ = "financial_ledger"
    id = db.Column(db.BigInteger, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, index=True)
    payer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    payee_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    amount_pesewas = db.Column(db.BigInteger, nullable=False)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    entry_type = db.Column(db.String(50), nullable=False)  # ESCROW_LOCK, SETTLEMENT, REFUND
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


class OutboxMessage(db.Model):
    """Transactional Outbox to decouple external HTTP calls from open DB locks."""
    __tablename__ = "transactional_outbox"
    id = db.Column(db.BigInteger, primary_key=True)
    event_type = db.Column(db.String(100), nullable=False)
    payload = db.Column(db.Text, nullable=False)
    is_dispatched = db.Column(db.Boolean, default=False, nullable=False, index=True)
    created_at = db.Column(
        db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )


# --- HIGH-VOLUME DATA TRANSFER OBJECTS (__slots__ memory discipline) ---

class ProductDTO:
    __slots__ = (
        "id", "seller_id", "category_id", "name", "price_pesewas",
        "currency", "discount_price_pesewas", "weight_grams", "logistics_type"
    )

    def __init__(self, id, seller_id, category_id, name, price_pesewas,
                 currency="GHS", discount_price_pesewas=None, weight_grams=None, logistics_type="pickup"):
        self.id = id
        self.seller_id = seller_id
        self.category_id = category_id
        self.name = name
        self.price_pesewas = price_pesewas
        self.currency = currency
        self.discount_price_pesewas = discount_price_pesewas
        self.weight_grams = weight_grams
        self.logistics_type = logistics_type


class ChatMessageDTO:
    __slots__ = ("id", "thread_id", "sender_id", "message", "created_at")

    def __init__(self, id, thread_id, sender_id, message, created_at):
        self.id = id
        self.thread_id = thread_id
        self.sender_id = sender_id
        self.message = message
        self.created_at = created_at

