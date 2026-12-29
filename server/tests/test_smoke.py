"""Pytest entry point for the end-to-end smoke flow.

smoke_test.py creates its own throwaway SQLite database at import time (temp dir,
tmp env vars), so this test never touches server/dev.db or a production database.
"""
from __future__ import annotations

import smoke_test


def test_end_to_end_smoke() -> None:
    failures = smoke_test.run_checks()
    assert failures == [], f"failed checks: {failures}"
