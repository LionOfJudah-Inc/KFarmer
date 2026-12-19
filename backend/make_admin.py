import os
import sys

_BACKEND_DIR = os.path.abspath(os.path.dirname(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app import app
from models import User, UserRole, db
from observability import logger
from werkzeug.security import generate_password_hash


def make_admin(email, password=None):
    """Promote an existing user (or optionally set password in dev) to ADMIN."""
    clean_email = (email or "").strip().lower()
    if not clean_email:
        raise ValueError("Admin email is required.")
    with app.app_context():
        user = User.query.filter_by(email=clean_email).first()
        if not user:
            logger.error(f"User not found: {clean_email}")
            return False
        user.role = UserRole.ADMIN
        user.is_active = True
        user.is_deleted = False
        user.email_verified = True
        if password:
            user.password_hash = generate_password_hash(password)
        db.session.commit()
        logger.info(f"Promoted {clean_email} to ADMIN.")
        return True


if __name__ == "__main__":
    target_email = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("ADMIN_EMAIL", "")
    make_admin(target_email)
