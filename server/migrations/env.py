"""Alembic environment for BioPharma Hub.

The database URL is taken from config.py (same rules as the app: DATABASE_URL /
DB_BACKEND / server/.env, SQLite by default), so migrations always target the
database the app itself would use — no duplicated connection strings.

This file lives in server/migrations/, one level below server/; that parent
directory is added to sys.path so `config` and `models` resolve no matter which
working directory alembic was invoked from.
"""
from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

SERVER_DIR = Path(__file__).resolve().parent.parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from config import Config  # noqa: E402
from models import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# URL precedence: explicit override (alembic -x db_url=... / sqlalchemy.url set by
# a caller) > config.py resolution (DATABASE_URL / DB_BACKEND / server/.env).
_override = (context.get_x_argument(as_dictionary=True).get("db_url")
             or config.get_main_option("sqlalchemy.url"))
DATABASE_URL = _override or Config.DATABASE_URL
IS_SQLITE = DATABASE_URL.startswith("sqlite")

# Offline mode (--sql) and run_migrations_offline() read the URL from the ini.
config.set_main_option("sqlalchemy.url", DATABASE_URL.replace("%", "%%"))


def _configure(**kwargs) -> None:
    """Shared context options. SQLite cannot ALTER in place, so autogenerate
    emits batch operations (copy table) for it; PostgreSQL uses plain ALTERs."""
    context.configure(
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        render_as_batch=IS_SQLITE,
        **kwargs,
    )


def run_migrations_offline() -> None:
    _configure(
        url=DATABASE_URL,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connect_args = {"check_same_thread": False} if IS_SQLITE else {}
    connectable = create_engine(DATABASE_URL, poolclass=pool.NullPool,
                                future=True, connect_args=connect_args)
    with connectable.connect() as connection:
        _configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
