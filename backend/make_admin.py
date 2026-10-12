from app import app
from models import db, User, UserRole
from werkzeug.security import generate_password_hash

with app.app_context():
    email = "admin@kfarmer.com"
    user = User.query.filter_by(email=email).first()

    if not user:
        # 1. If it doesn't exist, create a fresh Master Admin
        master = User(
            email=email,
            password_hash=generate_password_hash(
                "admin123", method="pbkdf2:sha256", salt_length=16
            ),
            role=UserRole.ADMIN,
        )
        db.session.add(master)
        print(f"SUCCESS: Created new Admin account -> {email} / admin123")
    else:
        # 2. If you already registered that email, just forcefully promote it
        user.role = UserRole.ADMIN
        print(f"SUCCESS: Elevated {email} to ADMIN status.")

    db.session.commit()
