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
    ("meal_options", "description", "ALTER TABLE meal_options ADD COLUMN description VARCHAR"),
    ("meal_options", "hosts", "ALTER TABLE meal_options ADD COLUMN hosts VARCHAR NOT NULL DEFAULT '[]'"),
    ("meal_options", "after_service", "ALTER TABLE meal_options ADD COLUMN after_service VARCHAR"),
    ("meal_options", "adults_only", "ALTER TABLE meal_options ADD COLUMN adults_only BOOLEAN NOT NULL DEFAULT FALSE"),
    ("reservations", "dietary_notes", "ALTER TABLE reservations ADD COLUMN dietary_notes VARCHAR"),
    ("reservations", "arrival", "ALTER TABLE reservations ADD COLUMN arrival VARCHAR"),
    ("events", "payment_instructions", "ALTER TABLE events ADD COLUMN payment_instructions VARCHAR"),
    ("events", "payment_due", "ALTER TABLE events ADD COLUMN payment_due TIMESTAMP"),
    ("events", "last_headcount_post", "ALTER TABLE events ADD COLUMN last_headcount_post VARCHAR"),
    ("game_sessions", "bgg_id", "ALTER TABLE game_sessions ADD COLUMN bgg_id INTEGER"),
    ("meal_rsvps", "include_self", "ALTER TABLE meal_rsvps ADD COLUMN include_self BOOLEAN NOT NULL DEFAULT TRUE"),
    ("rooms", "kind", "ALTER TABLE rooms ADD COLUMN kind VARCHAR NOT NULL DEFAULT 'private'"),
    ("reservations", "bunk_room_id", "ALTER TABLE reservations ADD COLUMN bunk_room_id INTEGER REFERENCES rooms(id)"),
    ("reservations", "bunk_companions", "ALTER TABLE reservations ADD COLUMN bunk_companions VARCHAR DEFAULT '[]'"),
    ("users", "last_login_at", "ALTER TABLE users ADD COLUMN last_login_at TIMESTAMP"),
    ("users", "approval_emailed_at", "ALTER TABLE users ADD COLUMN approval_emailed_at TIMESTAMP"),
]
# Run once, right after the column is added.
_PG_BACKFILL = {
    # Keep what was typed in the old "who's bringing what" box, one "Name: dish" per line.
    ("meal_options", "description"): (
        "UPDATE meal_options SET description = (SELECT NULLIF(string_agg("
        "concat_ws(': ', NULLIF(v->>'name', ''), NULLIF(v->>'dish', '')), chr(10)), '')"
        " FROM json_array_elements(volunteers::json) v)"
        " WHERE COALESCE(volunteers, '') NOT IN ('', '[]')"),
    # Anyone with a session or any activity has signed in at some point, even
    # though logins weren't recorded.
    ("users", "last_login_at"): (
        "UPDATE users SET last_login_at = now() WHERE last_login_at IS NULL AND ("
        " id IN (SELECT user_id FROM sessions) OR id IN (SELECT user_id FROM reservations)"
        " OR id IN (SELECT user_id FROM meal_rsvps) OR id IN (SELECT user_id FROM game_signups)"
        " OR id IN (SELECT uploaded_by FROM photos WHERE uploaded_by IS NOT NULL))"),
}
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
        # SMS was dropped: the old texting opt-in means nothing now. Phone
        # numbers are kept as organizer-only contact info.
        cols = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"))}
        if "sms_opt_in" in cols:
            conn.execute(text("UPDATE users SET sms_opt_in = FALSE WHERE sms_opt_in"))
        for table, column, stmt in _PG_COLUMNS:
            if not conn.execute(text(
                    "SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = :c"),
                    {"t": table, "c": column}).first():
                conn.execute(text(stmt))
                if (table, column) in _PG_BACKFILL:
                    conn.execute(text(_PG_BACKFILL[(table, column)]))


def init_db():
    """Create all tables, then apply idempotent in-place upgrades."""
    Base.metadata.create_all(bind=engine)
    upgrade_schema()
