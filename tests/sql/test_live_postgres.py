"""Opt-in PostgreSQL live-server tests (engine remains disabled until these pass)."""

from __future__ import annotations

import os

import pytest

from src.sql.dialects import get_dialect_profile
from src.sql.engine_factory import build_engine, probe_engine_connection, run_engine_query
from src.sql.introspection import introspect_schema
from src.sql.safety.guard import is_safe_read_query

HOST = os.environ.get("POSTGRES_TEST_HOST")
requires_postgres = pytest.mark.skipif(
    not HOST,
    reason="Set POSTGRES_TEST_HOST (and USER/PASSWORD/DB) to verify live PostgreSQL.",
)


def _pg_params() -> dict:
    return {
        "host": HOST,
        "port": int(os.environ.get("POSTGRES_TEST_PORT", "5432")),
        "database": os.environ.get("POSTGRES_TEST_DB", "postgres"),
        "username": os.environ.get("POSTGRES_TEST_USER", "postgres"),
        "password": os.environ.get("POSTGRES_TEST_PASSWORD", ""),
    }


def test_postgres_profile_disabled_by_default() -> None:
    profile = get_dialect_profile("postgres")
    assert profile.enabled is False
    assert profile.function_mode == "allowlist"
    assert profile.default_port == 5432


@requires_postgres
@pytest.mark.asyncio
async def test_postgres_live_connect_introspect_and_readonly() -> None:
    profile = get_dialect_profile("postgres")
    params = _pg_params()
    ok, err = await probe_engine_connection(profile, params)
    assert ok is True, err

    engine = build_engine(profile, params)
    try:
        snapshot = await introspect_schema(engine, schema="public")
        assert snapshot is not None
        rows = await run_engine_query(engine, profile, "SELECT 1 AS ok", max_rows=1)
        assert rows == [{"ok": 1}]
        with pytest.raises(Exception):
            await run_engine_query(engine, profile, "CREATE TABLE should_fail (id INT)")
    finally:
        await engine.dispose()

    for attack in (
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT pg_terminate_backend(1)",
        "WITH d AS (DELETE FROM items RETURNING *) SELECT * FROM d",
    ):
        assert is_safe_read_query(attack, profile.sqlglot_dialect, profile=profile) is False
