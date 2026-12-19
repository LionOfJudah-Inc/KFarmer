import os
import sys
import uuid

import pytest
from werkzeug.security import generate_password_hash

os.environ["KFARMER_NO_AUTO_APP"] = "1"
os.environ.setdefault("TESTING", "1")

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_BACKEND = os.path.join(_ROOT, "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from app import create_app
from crypto import blind_index, encrypt_text
from models import SellerProfile, SellerType, User, UserRole, db
from security import generate_tokens


@pytest.fixture()
def app(tmp_path):
    """Create an isolated Flask test app backed by in-memory SQLite."""
    test_cfg = {
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "ENABLE_OUTBOX_WORKER": False,
        "ENABLE_PAYMENTS": True,
        "ALLOW_SANDBOX_PAYMENTS": "1",
        "OTP_TEST_MODE": "1",
        "DISABLE_RATE_LIMIT": "1",
        "PRIVATE_UPLOAD_DIR": str(tmp_path / "private_uploads"),
        "JWT_SECRET_KEY": "pytest_isolated_jwt_secret_key_over_32_bytes_long",
    }
    application = create_app(test_cfg)
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    """Return a Flask test client."""
    return app.test_client()


@pytest.fixture()
def factories(app):
    """Provide helper factory functions for creating users, sellers, and auth headers."""

    def create_user(email=None, role=UserRole.BUYER, full_name="Test User", region="Greater Accra", verified=True):
        addr = (email or f"user_{uuid.uuid4().hex[:8]}@kfarmer.test").lower()
        u = User(
            full_name=full_name,
            email=addr,
            password_hash=generate_password_hash("TestPass123!", method="pbkdf2:sha256", salt_length=16),
            dob_enc=encrypt_text("1992-05-10", aad=f"user_dob:{addr}"),
            gender="Female",
            region=region,
            phone_enc=encrypt_text("+233244123456", aad=f"user_phone:{addr}"),
            phone_hash=blind_index("+233244123456", purpose="phone"),
            terms_agreed=True,
            role=role,
            is_active=True,
            is_deleted=False,
            email_verified=verified,
        )
        db.session.add(u)
        db.session.commit()
        db.session.refresh(u)
        db.session.expunge(u)
        return u

    def create_seller(user=None, approved=True, verified=False, business_name="KFarmer Farm", region="Ashanti"):
        owner = db.session.merge(user) if user is not None else create_user(region=region)
        owner = db.session.merge(owner)
        owner_id = owner.id
        sp = SellerProfile(
            user_id=owner_id,
            business_name=business_name,
            seller_type=SellerType.FARMER,
            region=region,
            is_approved=approved,
            is_verified=verified,
        )
        db.session.add(sp)
        db.session.commit()
        db.session.refresh(sp)
        db.session.expunge(sp)
        owner_out = db.session.get(User, owner_id)
        db.session.expunge(owner_out)
        return owner_out, sp

    def bearer_headers(user, with_idem=True):
        uid = int(user.id) if hasattr(user, "id") else int(user)
        with app.app_context():
            u = db.session.get(User, uid)
            access, _ = generate_tokens(u)
        hdrs = {
            "Authorization": f"Bearer {access}",
            "X-Requested-With": "fetch",
        }
        if with_idem:
            hdrs["Idempotency-Key"] = f"idem-{uuid.uuid4().hex}"
        return hdrs

    return {
        "create_user": create_user,
        "create_seller": create_seller,
        "bearer_headers": bearer_headers,
    }
