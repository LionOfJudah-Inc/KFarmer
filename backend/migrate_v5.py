from app import app, db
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

IF NOT EXISTS (SELECT * FROM sys.columns WHERE object_id = OBJECT_ID('announcements') AND name = 'region')
    ALTER TABLE announcements ADD region NVARCHAR(100) DEFAULT 'All Regions' NOT NULL;
"""

def run_migration():
    with app.app_context():
        # Execute each statement
        for stmt in MIGRATION_SQL.strip().split(";"):
            clean_stmt = stmt.strip()
            if clean_stmt:
                db.session.execute(text(clean_stmt))
        db.session.commit()
        print("MIGRATION_V5_SUCCESS: Database columns added successfully!")

if __name__ == "__main__":
    run_migration()
