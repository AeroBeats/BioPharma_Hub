"""Database engine / session management."""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config import Config
from models import Base

_connect_args = {}
if Config.IS_SQLITE:
    _connect_args["check_same_thread"] = False

engine = create_engine(Config.DATABASE_URL, future=True, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def init_db() -> None:
    """Create all tables if they do not exist (idempotent)."""
    Base.metadata.create_all(engine)
    _migrate()


def _migrate() -> None:
    """Additive, idempotent migrations for pre-existing tables.

    create_all() never alters tables that already exist, so new columns on old
    tables are added here. Each statement runs in its own transaction and the
    "already exists" error is swallowed — safe to run on every startup.
    """
    from sqlalchemy import text

    if Config.IS_SQLITE:
        stmts = ["ALTER TABLE study_reports ADD COLUMN protocol_id INTEGER",
                 "ALTER TABLE inventory_items ADD COLUMN received VARCHAR(32) DEFAULT '' NOT NULL",
                 "ALTER TABLE inventory_items ADD COLUMN opened VARCHAR(32) DEFAULT '' NOT NULL",
                 "ALTER TABLE inventory_items ADD COLUMN storage VARCHAR(120) DEFAULT '' NOT NULL",
                 "ALTER TABLE studies ADD COLUMN archived_at DATETIME",
                 "ALTER TABLE studies ADD COLUMN archive_reason VARCHAR(2000) DEFAULT '' NOT NULL"]
    else:
        stmts = ["ALTER TABLE study_reports ADD COLUMN IF NOT EXISTS protocol_id INTEGER",
                 "ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS received VARCHAR(32) DEFAULT '' NOT NULL",
                 "ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS opened VARCHAR(32) DEFAULT '' NOT NULL",
                 "ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS storage VARCHAR(120) DEFAULT '' NOT NULL",
                 "ALTER TABLE studies ADD COLUMN IF NOT EXISTS archived_at TIMESTAMP WITH TIME ZONE",
                 "ALTER TABLE studies ADD COLUMN IF NOT EXISTS archive_reason VARCHAR(2000) DEFAULT '' NOT NULL"]
    for s in stmts:
        try:
            with engine.begin() as conn:
                conn.execute(text(s))
        except Exception:
            pass
