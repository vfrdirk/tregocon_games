"""Database engine + session setup (Postgres via DATABASE_URL)."""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from .models import Base

import os

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://tregocon:tregocon_dev@127.0.0.1:5432/tregocon",
)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Idempotent in-place upgrades for databases created before a column/enum value
# existed (create_all never alters existing tables). Safe to run on every start.
_PG_UPGRADES = [
    "ALTER TABLE rooms ADD COLUMN IF NOT EXISTS kind VARCHAR NOT NULL DEFAULT 'private'",
    "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS bunk_room_id INTEGER REFERENCES rooms(id)",
    "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS bunk_companions VARCHAR DEFAULT '[]'",
]
_PG_ENUM_VALUES = ("queen", "double_twin", "bunk", "pullout")


def upgrade_schema():
    if engine.dialect.name != "postgresql":
        return
    from sqlalchemy import text
    # ALTER TYPE ... ADD VALUE can't run inside a transaction block on older PG.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if conn.execute(text("SELECT 1 FROM pg_type WHERE typname = 'bedconfig'")).first():
            for v in _PG_ENUM_VALUES:
                conn.execute(text(f"ALTER TYPE bedconfig ADD VALUE IF NOT EXISTS '{v}'"))
        for stmt in _PG_UPGRADES:
            conn.execute(text(stmt))


def init_db():
    """Create all tables, then apply idempotent in-place upgrades."""
    Base.metadata.create_all(bind=engine)
    upgrade_schema()
