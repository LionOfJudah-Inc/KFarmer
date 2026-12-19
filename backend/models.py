from datetime import datetime, timezone
from enum import Enum
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

BIGINT_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


class UTCDateTime(db.TypeDecorator):
    """Store timestamps strictly as UTC (TIMESTAMP WITH TIME ZONE) and return aware UTC datetimes."""

    impl = db.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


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
    PACKED = "packed"
    DISPATCHED = "dispatched"
    DELIVERED = "delivered"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class FlagTarget(Enum):
    PRODUCT = "product"
    SELLER = "seller"
    USER = "user"


class SmartEnum(db.TypeDecorator):
    """Case-insensitive Enum binding and loading across DB dialects."""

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


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=True)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    dob_enc = db.Column(db.Text, nullable=True)
    gender = db.Column(db.String(50), nullable=True)
    region = db.Column(db.String(100), nullable=True)
    phone_enc = db.Column(db.Text, nullable=True)
    phone_hash = db.Column(db.String(64), nullable=True, index=True)
    terms_agreed = db.Column(db.Boolean, default=False, nullable=False)
    terms_agreed_at = db.Column(UTCDateTime(), nullable=True)
    role = db.Column(SmartEnum(UserRole), default=UserRole.BUYER, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_deleted = db.Column(db.Boolean, default=False, nullable=False)
    email_verified = db.Column(db.Boolean, default=True, nullable=False)
    token_version = db.Column(db.Integer, default=1, nullable=False)
    profile_picture = db.Column(db.String(255), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)
    seller_profile = db.relationship(
        "SellerProfile", backref="user", uselist=False, cascade="all, delete-orphan"
    )


class SellerProfile(db.Model):
    __tablename__ = "seller_profiles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, unique=True)
    business_name = db.Column(db.String(120), nullable=False)
    seller_type = db.Column(SmartEnum(SellerType), default=SellerType.FARMER, nullable=False)
    region = db.Column(db.String(100), nullable=True)
    is_approved = db.Column(db.Boolean, default=False, nullable=False)
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    profile_picture = db.Column(db.String(255), nullable=True)
    business_certificate = db.Column(db.String(255), nullable=True)


class Category(db.Model):
    __tablename__ = "categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)


class Product(db.Model):
    __tablename__ = "products"
    __table_args__ = (
        db.CheckConstraint("price_pesewas > 0", name="ck_products_price_pos"),
        db.CheckConstraint(
            "discount_price_pesewas IS NULL OR discount_price_pesewas > 0",
            name="ck_products_discount_pos",
        ),
        db.CheckConstraint("stock_quantity >= 0", name="ck_products_stock_nonneg"),
        db.CheckConstraint(
            "weight_grams IS NULL OR weight_grams >= 0", name="ck_products_weight_nonneg"
        ),
    )
    id = db.Column(db.Integer, primary_key=True)
    seller_id = db.Column(db.Integer, db.ForeignKey("seller_profiles.id"), nullable=False, index=True)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price_pesewas = db.Column(db.BigInteger, nullable=False)
    discount_price_pesewas = db.Column(db.BigInteger, nullable=True)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    discount_expires_at = db.Column(UTCDateTime(), nullable=True)
    weight_grams = db.Column(db.Integer, nullable=True)
    image_filename = db.Column(db.String(500), nullable=True)
    stock_quantity = db.Column(db.Integer, default=1, nullable=False)
    unit_label = db.Column(db.String(30), default="units", nullable=False)
    commodity = db.Column(db.String(80), nullable=True, index=True)
    variety = db.Column(db.String(80), nullable=True, index=True)
    allow_cod = db.Column(db.Boolean, default=True, nullable=False)
    view_count = db.Column(db.Integer, default=0, nullable=False)
    featured_until = db.Column(UTCDateTime(), nullable=True)
    logistics_type = db.Column(SmartEnum(LogisticsType), default=LogisticsType.PICKUP, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)
    images = db.relationship(
        "ProductImage",
        backref="product",
        order_by="ProductImage.sort_order.asc()",
        cascade="all, delete-orphan",
    )


class ProductImage(db.Model):
    __tablename__ = "product_images"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    image_ref = db.Column(db.String(500), nullable=False)
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class SavedItem(db.Model):
    __tablename__ = "saved_items"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    saved_at_discount = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class ProductInquiry(db.Model):
    __tablename__ = "product_inquiries"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class ChatThread(db.Model):
    __tablename__ = "chat_threads"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    seller_id = db.Column(db.Integer, db.ForeignKey("seller_profiles.id"), nullable=False, index=True)
    updated_at = db.Column(
        UTCDateTime(),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class ChatMessage(db.Model):
    __tablename__ = "chat_messages"
    id = db.Column(db.Integer, primary_key=True)
    thread_id = db.Column(db.Integer, db.ForeignKey("chat_threads.id"), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    image_filename = db.Column(db.String(255), nullable=True)
    attachment_type = db.Column(db.String(20), nullable=True)
    attachment_name = db.Column(db.String(255), nullable=True)
    deleted_for_everyone = db.Column(db.Boolean, default=False, nullable=False)
    deleted_by_sender = db.Column(db.Boolean, default=False, nullable=False)
    deleted_by_recipient = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class SupportTicket(db.Model):
    __tablename__ = "support_tickets"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    subject = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_resolved = db.Column(db.Boolean, default=False, nullable=False)
    is_read_by_user = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class Order(db.Model):
    __tablename__ = "orders"
    __table_args__ = (
        db.CheckConstraint("quantity >= 1", name="ck_orders_qty_pos"),
        db.CheckConstraint("total_pesewas > 0", name="ck_orders_total_pos"),
        db.CheckConstraint("delivery_fee_pesewas >= 0", name="ck_orders_deliv_nonneg"),
    )
    id = db.Column(db.Integer, primary_key=True)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    seller_id = db.Column(db.Integer, db.ForeignKey("seller_profiles.id"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    status = db.Column(SmartEnum(OrderStatus), default=OrderStatus.NEGOTIATING, nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    unit_price_pesewas = db.Column(db.BigInteger, nullable=False)
    delivery_fee_pesewas = db.Column(db.BigInteger, default=0, nullable=False)
    total_pesewas = db.Column(db.BigInteger, nullable=False)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    delivery_method = db.Column(db.String(40), nullable=True)
    delivery_address_enc = db.Column(db.Text, nullable=True)
    transport_note = db.Column(db.String(255), nullable=True)
    packed_at = db.Column(UTCDateTime(), nullable=True)
    dispatched_at = db.Column(UTCDateTime(), nullable=True)
    delivered_at = db.Column(UTCDateTime(), nullable=True)
    completed_at = db.Column(UTCDateTime(), nullable=True)
    payment_method = db.Column(db.String(30), default="cod", nullable=False)
    payment_status = db.Column(db.String(30), default="cod_pending", nullable=False)
    payment_reference = db.Column(db.String(120), nullable=True, index=True)
    payment_phone_enc = db.Column(db.Text, nullable=True)
    delivery_code = db.Column(db.String(10), nullable=True)
    delivery_code_attempts = db.Column(db.Integer, default=0, nullable=False)
    platform_fee_pesewas = db.Column(db.BigInteger, default=0, nullable=False)
    escrow_released_at = db.Column(UTCDateTime(), nullable=True)
    cancellation_reason = db.Column(db.String(255), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class Review(db.Model):
    __tablename__ = "reviews"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, unique=True)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    reviewee_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text, nullable=True)
    seller_reply = db.Column(db.Text, nullable=True)
    seller_replied_at = db.Column(UTCDateTime(), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class ReviewComment(db.Model):
    __tablename__ = "review_comments"
    id = db.Column(db.Integer, primary_key=True)
    review_id = db.Column(db.Integer, db.ForeignKey("reviews.id"), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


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
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class UserBlock(db.Model):
    __tablename__ = "user_blocks"
    id = db.Column(db.Integer, primary_key=True)
    blocker_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    blocked_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class TokenBlocklist(db.Model):
    __tablename__ = "token_blocklist"
    id = db.Column(db.Integer, primary_key=True)
    jti = db.Column(db.String(80), unique=True, nullable=False, index=True)
    expires_at = db.Column(UTCDateTime(), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class PasswordResetOTP(db.Model):
    __tablename__ = "password_reset_otps"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    otp_hash = db.Column(db.String(255), nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    is_used = db.Column(db.Boolean, default=False, nullable=False)
    expires_at = db.Column(UTCDateTime(), nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class EmailVerificationOTP(db.Model):
    __tablename__ = "email_verification_otps"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    otp_hash = db.Column(db.String(255), nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    is_used = db.Column(db.Boolean, default=False, nullable=False)
    expires_at = db.Column(UTCDateTime(), nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class UploadedDocument(db.Model):
    __tablename__ = "uploaded_documents"
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), unique=True, nullable=False, index=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    scope = db.Column(db.String(30), nullable=False, default="public_product", index=True)
    thread_id = db.Column(db.Integer, db.ForeignKey("chat_threads.id"), nullable=True, index=True)
    content_type = db.Column(db.String(100), nullable=False, default="application/octet-stream")
    is_encrypted = db.Column(db.Boolean, default=False, nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class Announcement(db.Model):
    __tablename__ = "announcements"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    region = db.Column(db.String(100), default="All Regions", nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class IdempotencyRecord(db.Model):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        db.UniqueConstraint(
            "user_scope", "method", "endpoint", "idempotency_key", name="uq_idem_scope_key"
        ),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_scope = db.Column(db.String(80), nullable=False, index=True)
    method = db.Column(db.String(10), nullable=False)
    endpoint = db.Column(db.String(200), nullable=False)
    idempotency_key = db.Column(db.String(128), nullable=False, index=True)
    request_hash = db.Column(db.String(64), nullable=False)
    state = db.Column(db.String(20), nullable=False, default="in_progress")
    status_code = db.Column(db.Integer, nullable=False, default=0)
    response_body = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class LedgerTransaction(db.Model):
    """Immutable, write-only double-entry accounting header."""

    __tablename__ = "ledger_transactions"
    id = db.Column(BIGINT_PK, primary_key=True)
    reference = db.Column(db.String(120), unique=True, nullable=False, index=True)
    event_type = db.Column(db.String(50), nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=True, index=True)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class LedgerEntry(db.Model):
    """Immutable, write-only double-entry debit/credit leg (BIGINT pesewas)."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        db.CheckConstraint("amount_pesewas > 0", name="ck_ledger_entry_pos"),
        db.CheckConstraint("direction IN ('DEBIT', 'CREDIT')", name="ck_ledger_entry_dir"),
    )
    id = db.Column(BIGINT_PK, primary_key=True)
    transaction_id = db.Column(
        BIGINT_PK, db.ForeignKey("ledger_transactions.id"), nullable=False, index=True
    )
    account_code = db.Column(db.String(80), nullable=False, index=True)
    direction = db.Column(db.String(10), nullable=False)
    amount_pesewas = db.Column(db.BigInteger, nullable=False)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class OutboxMessage(db.Model):
    """Transactional Outbox decoupling external HTTP calls from active DB locks."""

    __tablename__ = "transactional_outbox"
    id = db.Column(BIGINT_PK, primary_key=True)
    event_type = db.Column(db.String(100), nullable=False)
    payload = db.Column(db.Text, nullable=False)
    is_dispatched = db.Column(db.Boolean, default=False, nullable=False, index=True)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    last_error = db.Column(db.String(255), nullable=True)
    next_retry_at = db.Column(UTCDateTime(), nullable=True)
    dispatched_at = db.Column(UTCDateTime(), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class WalletAccount(db.Model):
    __tablename__ = "wallet_accounts"
    __table_args__ = (
        db.CheckConstraint("balance_pesewas >= 0", name="ck_wallet_bal_nonneg"),
        db.CheckConstraint("escrow_held_pesewas >= 0", name="ck_wallet_escrow_nonneg"),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, unique=True, index=True)
    balance_pesewas = db.Column(db.BigInteger, default=0, nullable=False)
    escrow_held_pesewas = db.Column(db.BigInteger, default=0, nullable=False)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    updated_at = db.Column(
        UTCDateTime(),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class WalletTransaction(db.Model):
    """Strictly append-only wallet movement log."""

    __tablename__ = "wallet_transactions"
    id = db.Column(BIGINT_PK, primary_key=True)
    wallet_id = db.Column(db.Integer, db.ForeignKey("wallet_accounts.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=True, index=True)
    tx_type = db.Column(db.String(30), nullable=False)
    amount_pesewas = db.Column(db.BigInteger, nullable=False)
    balance_after_pesewas = db.Column(db.BigInteger, nullable=False)
    currency = db.Column(db.String(3), default="GHS", nullable=False)
    provider = db.Column(db.String(30), nullable=False, default="sandbox")
    payment_channel = db.Column(db.String(30), nullable=False, default="kfarmer_credit")
    phone_enc = db.Column(db.Text, nullable=True)
    reference = db.Column(db.String(120), unique=True, nullable=False, index=True)
    status = db.Column(db.String(20), default="completed", nullable=False)
    note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class BuyerRequest(db.Model):
    __tablename__ = "buyer_requests"
    __table_args__ = (
        db.CheckConstraint("quantity_needed >= 1", name="ck_rfq_qty_pos"),
        db.CheckConstraint(
            "target_price_pesewas IS NULL OR target_price_pesewas > 0",
            name="ck_rfq_target_pos",
        ),
    )
    id = db.Column(db.Integer, primary_key=True)
    buyer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=True)
    crop_name = db.Column(db.String(120), nullable=False)
    commodity = db.Column(db.String(80), nullable=True)
    variety = db.Column(db.String(80), nullable=True)
    quantity_needed = db.Column(db.Integer, default=1, nullable=False)
    unit_label = db.Column(db.String(30), default="bags", nullable=False)
    target_price_pesewas = db.Column(db.BigInteger, nullable=True)
    region = db.Column(db.String(100), nullable=False)
    delivery_deadline = db.Column(db.String(50), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), default="open", nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class BuyerRequestQuote(db.Model):
    __tablename__ = "buyer_request_quotes"
    __table_args__ = (
        db.CheckConstraint("price_pesewas > 0", name="ck_rfq_quote_price_pos"),
    )
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey("buyer_requests.id"), nullable=False, index=True)
    seller_id = db.Column(db.Integer, db.ForeignKey("seller_profiles.id"), nullable=False, index=True)
    price_pesewas = db.Column(db.BigInteger, nullable=False)
    delivery_note = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), default="pending", nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class SavedSearchAlert(db.Model):
    __tablename__ = "saved_search_alerts"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    query_text = db.Column(db.String(120), nullable=False)
    region = db.Column(db.String(100), nullable=True)
    max_price_pesewas = db.Column(db.BigInteger, nullable=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class OrderDispute(db.Model):
    __tablename__ = "order_disputes"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False, unique=True)
    opened_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    reason = db.Column(db.String(120), nullable=False)
    details = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), default="open", nullable=False)
    admin_note = db.Column(db.Text, nullable=True)
    resolved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    resolved_at = db.Column(UTCDateTime(), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class PushSubscription(db.Model):
    __tablename__ = "push_subscriptions"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    endpoint = db.Column(db.String(500), nullable=False, unique=True)
    p256dh = db.Column(db.String(255), nullable=True)
    auth = db.Column(db.String(255), nullable=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)


class MarketPriceAlert(db.Model):
    __tablename__ = "market_price_alerts"
    __table_args__ = (
        db.CheckConstraint("previous_price_pesewas > 0", name="ck_mpa_prev_pos"),
        db.CheckConstraint("new_price_pesewas > 0", name="ck_mpa_new_pos"),
    )
    id = db.Column(db.Integer, primary_key=True)
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    submitter_role = db.Column(db.String(20), default="buyer", nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=False)
    commodity = db.Column(db.String(80), nullable=False, index=True)
    variety = db.Column(db.String(80), default="Standard", nullable=False)
    unit_label = db.Column(db.String(60), nullable=False)
    region = db.Column(db.String(100), nullable=False, index=True)
    direction = db.Column(db.String(20), nullable=False)
    previous_price_pesewas = db.Column(db.BigInteger, nullable=False)
    new_price_pesewas = db.Column(db.BigInteger, nullable=False)
    percent_change_bps = db.Column(db.Integer, nullable=False)
    market_note = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)
    admin_note = db.Column(db.String(255), nullable=True)
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_at = db.Column(UTCDateTime(), nullable=True)
    broadcast_announcement_id = db.Column(db.Integer, nullable=True)
    expires_at = db.Column(UTCDateTime(), nullable=True)
    created_at = db.Column(UTCDateTime(), default=lambda: datetime.now(timezone.utc), nullable=False)
