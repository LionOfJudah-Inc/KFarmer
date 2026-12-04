import getpass
import os
from app import app
from models import db, User, UserRole
from utils import normalize_unicode
from werkzeug.security import generate_password_hash


def promote_or_create_admin():
    raw_email = os.environ.get("ADMIN_EMAIL") or input("Admin email: ")
    email = normalize_unicode(raw_email)
    if not email:
        raise ValueError("Admin email is required.")
    email = email.lower()

    with app.app_context():
        user = User.query.filter_by(email=email).first()
        if not user:
            password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
            if not password or len(password) < 8:
                raise ValueError("Admin password must be at least 8 characters.")
            master = User(
                email=email,
                password_hash=generate_password_hash(
                    password, method="pbkdf2:sha256", salt_length=16
                ),
                role=UserRole.ADMIN,
                is_active=True,
                is_deleted=False,
                terms_agreed=True,
            )
            db.session.add(master)
            db.session.commit()
            print(f"SUCCESS: Created new Admin account -> {email}")
        else:
            user.role = UserRole.ADMIN
            user.is_active = True
            user.is_deleted = False
            db.session.commit()
            print(f"SUCCESS: Elevated {email} to ADMIN status.")


if __name__ == "__main__":
    promote_or_create_admin()
