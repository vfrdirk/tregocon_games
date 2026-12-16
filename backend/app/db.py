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
# Each change is checked in the catalog first, so an up-to-date database takes
# no locks at all; when an ALTER is needed it gives up after lock_timeout
# instead of queueing every other query behind it.
_PG_COLUMNS = [
    ("rooms", "kind", "ALTER TABLE rooms ADD COLUMN kind VARCHAR NOT NULL DEFAULT 'private'"),
    ("reservations", "bunk_room_id", "ALTER TABLE reservations ADD COLUMN bunk_room_id INTEGER REFERENCES rooms(id)"),
    ("reservations", "bunk_companions", "ALTER TABLE reservations ADD COLUMN bunk_companions VARCHAR DEFAULT '[]'"),
]
_PG_ENUM_VALUES = ("queen", "double_twin", "bunk", "pullout")


def upgrade_schema():
    if engine.dialect.name != "postgresql":
        return
    from sqlalchemy import text
    # ALTER TYPE ... ADD VALUE can't run inside a transaction block on older PG.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("SET lock_timeout = '5s'"))
        have_type = conn.execute(text("SELECT 1 FROM pg_type WHERE typname = 'bedconfig'")).first()
        if have_type:
            existing = {r[0] for r in conn.execute(text(
                "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = 'bedconfig'"))}
            for v in _PG_ENUM_VALUES:
                if v not in existing:
                    conn.execute(text(f"ALTER TYPE bedconfig ADD VALUE IF NOT EXISTS '{v}'"))
        # SMS was dropped: don't keep phone numbers nobody uses any more. Only
        # touches rows that still have one, so it's a no-op after the first run.
        cols = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"))}
        if {"phone", "sms_opt_in"} <= cols:
            conn.execute(text("UPDATE users SET phone = NULL, sms_opt_in = FALSE "
                              "WHERE phone IS NOT NULL OR sms_opt_in"))
        for table, column, stmt in _PG_COLUMNS:
            if not conn.execute(text(
                    "SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = :c"),
                    {"t": table, "c": column}).first():
                conn.execute(text(stmt))


def init_db():
    """Create all tables, then apply idempotent in-place upgrades."""
    Base.metadata.create_all(bind=engine)
    upgrade_schema()
