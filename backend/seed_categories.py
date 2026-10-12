# backend/seed_categories.py
from app import app
from models import db, Category

with app.app_context():
    categories = [
        "Tubers",
        "Grains",
        "Vegetables",
        "Fruits",
        "Livestock",
        "Poultry",
    ]
    for cat_name in categories:
        if not Category.query.filter_by(name=cat_name).first():
            db.session.add(Category(name=cat_name))
    db.session.commit()
    print("Database Seeded: Master Categories successfully injected!")
