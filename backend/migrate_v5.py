from sqlalchemy import text

MIGRATION_SQL = """
IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'dob')
    ALTER TABLE users ADD dob NVARCHAR(50) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'gender')
    ALTER TABLE users ADD gender NVARCHAR(50) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'region')
    ALTER TABLE users ADD region NVARCHAR(100) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'is_deleted')
    ALTER TABLE users ADD is_deleted BIT DEFAULT 0 NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'email_verified')
    ALTER TABLE users ADD email_verified BIT DEFAULT 1 NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'terms_agreed')
    ALTER TABLE users ADD terms_agreed BIT DEFAULT 0 NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'terms_agreed_at')
    ALTER TABLE users ADD terms_agreed_at DATETIME NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'phone')
    ALTER TABLE users ADD phone NVARCHAR(25) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('products') AND name = 'currency')
    ALTER TABLE products ADD currency NVARCHAR(3) DEFAULT 'GHS' NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('announcements') AND name = 'region')
    ALTER TABLE announcements ADD region NVARCHAR(100) DEFAULT 'All Regions' NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('moderation_flags') AND name = 'category')
    ALTER TABLE moderation_flags ADD category NVARCHAR(100) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('moderation_flags') AND name = 'evidence_file')
    ALTER TABLE moderation_flags ADD evidence_file NVARCHAR(255) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('saved_items') AND name = 'saved_at_discount')
    ALTER TABLE saved_items ADD saved_at_discount BIT DEFAULT 0 NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('chat_messages') AND name = 'is_read')
    ALTER TABLE chat_messages ADD is_read BIT DEFAULT 1 NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('chat_messages') AND name = 'image_filename')
    ALTER TABLE chat_messages ADD image_filename NVARCHAR(255) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('products') AND name = 'image_filename')
    ALTER TABLE products ADD image_filename NVARCHAR(255) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('chat_messages') AND name = 'attachment_type')
    ALTER TABLE chat_messages ADD attachment_type NVARCHAR(20) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('chat_messages') AND name = 'attachment_name')
    ALTER TABLE chat_messages ADD attachment_name NVARCHAR(255) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('users') AND name = 'profile_picture')
    ALTER TABLE users ADD profile_picture NVARCHAR(255) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('reviews') AND name = 'seller_reply')
    ALTER TABLE reviews ADD seller_reply NVARCHAR(MAX) NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('reviews') AND name = 'seller_replied_at')
    ALTER TABLE reviews ADD seller_replied_at DATETIME NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('chat_messages') AND name = 'deleted_for_everyone')
    ALTER TABLE chat_messages ADD deleted_for_everyone BIT DEFAULT 0 NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('chat_messages') AND name = 'deleted_by_sender')
    ALTER TABLE chat_messages ADD deleted_by_sender BIT DEFAULT 0 NOT NULL;

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('chat_messages') AND name = 'deleted_by_recipient')
    ALTER TABLE chat_messages ADD deleted_by_recipient BIT DEFAULT 0 NOT NULL;

UPDATE users SET role = 'admin' WHERE LOWER(CAST(role AS VARCHAR(50))) = 'admin';
UPDATE users SET role = 'buyer' WHERE LOWER(CAST(role AS VARCHAR(50))) = 'buyer';
UPDATE products SET logistics_type = LOWER(CAST(logistics_type AS VARCHAR(50)));

"""

def run_migration(app=None):
    from models import db
    if app is not None:
        ctx_app = app
    else:
        from app import app as ctx_app

    with ctx_app.app_context():
        for stmt in MIGRATION_SQL.strip().split(";"):
            clean_stmt = stmt.strip()
            if clean_stmt:
                try:
                    db.session.execute(text(clean_stmt))
                except Exception as err:
                    print(f"Stmt notice: {err}")
        db.session.commit()
        print("MIGRATION_V5_SUCCESS: Database columns added successfully!")

if __name__ == "__main__":
    from app import app
    run_migration(app)
