"""Guardrail: the Alembic baseline must build exactly the schema models.py declares.

Each side gets its own temporary SQLite file, so the comparison never reads the
developer's local dev.db or a production database.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from models import Base

SERVER_DIR = Path(__file__).resolve().parents[1]


def _snapshot(url: str) -> dict:
    insp = inspect(create_engine(url))
    snap = {}
    for table in insp.get_table_names():
        if table == "alembic_version":
            continue
        snap[table] = sorted(
            (c["name"], str(c["type"]), bool(c["nullable"])) for c in insp.get_columns(table))
        snap[table + " #indexes"] = sorted(
            (i["name"], tuple(i["column_names"]), bool(i["unique"]))
            for i in insp.get_indexes(table))
    return snap


@pytest.fixture()
def alembic_env(tmp_path: Path):
    """Alembic config pointed at a throwaway SQLite file, upgraded to head."""
    cfg = AlembicConfig(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{(tmp_path / 'migrated.db').as_posix()}")
    command.upgrade(cfg, "head")
    return cfg, cfg.get_main_option("sqlalchemy.url")


def test_baseline_migration_matches_models(alembic_env, tmp_path: Path) -> None:
    _cfg, migrated_url = alembic_env
    model_url = f"sqlite:///{(tmp_path / 'models.db').as_posix()}"
    engine = create_engine(model_url)
    Base.metadata.create_all(engine)
    engine.dispose()

    migrated, declared = _snapshot(migrated_url), _snapshot(model_url)
    assert set(migrated) == set(declared), (
        f"table drift: only-in-migration={set(migrated) - set(declared)}, "
        f"only-in-models={set(declared) - set(migrated)}")
    drifted = [k for k in declared if migrated[k] != declared[k]]
    assert not drifted, f"column/index drift in: {drifted}"


def test_head_revision_applied(alembic_env) -> None:
    cfg, migrated_url = alembic_env
    engine = create_engine(migrated_url)
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    engine.dispose()
    assert current == ScriptDirectory.from_config(cfg).get_current_head()
