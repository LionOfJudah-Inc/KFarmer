import os
import sys

_BACKEND_DIR = os.path.abspath(os.path.dirname(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app import DEFAULT_CATEGORIES, app
from models import Category, db
from observability import logger


def seed_categories():
    """Ensure default agricultural categories exist in the database."""
    with app.app_context():
        db.create_all()
        added = 0
        for name in DEFAULT_CATEGORIES:
            if not Category.query.filter_by(name=name).first():
                db.session.add(Category(name=name))
                added += 1
        if added:
            db.session.commit()
        logger.info(f"Category seed complete (added={added}).")


if __name__ == "__main__":
    seed_categories()
