"""Opt-in SQL Server (T-SQL) live-server tests (engine remains disabled until these pass)."""

from __future__ import annotations

import os

import pytest

from src.sql.dialects import get_dialect_profile
from src.sql.engine_factory import build_engine, probe_engine_connection, run_engine_query
from src.sql.introspection import introspect_schema
from src.sql.safety.guard import is_safe_read_query

HOST = os.environ.get("MSSQL_TEST_HOST")
requires_mssql = pytest.mark.skipif(
    not HOST,
    reason="Set MSSQL_TEST_HOST (and USER/PASSWORD/DB) to verify live SQL Server.",
)


def _mssql_params() -> dict:
    return {
        "host": HOST,
        "port": int(os.environ.get("MSSQL_TEST_PORT", "1433")),
        "database": os.environ.get("MSSQL_TEST_DB", "master"),
        "username": os.environ.get("MSSQL_TEST_USER", "sa"),
        "password": os.environ.get("MSSQL_TEST_PASSWORD", ""),
        "encrypt": True,
        "trust_server_certificate": os.environ.get("MSSQL_TEST_TRUST_CERT", "").lower() == "true",
    }


def test_mssql_profile_disabled_and_tls_safe_defaults() -> None:
    profile = get_dialect_profile("mssql")
    assert profile.enabled is False
    assert profile.function_mode == "allowlist"
    assert profile.default_port == 1433
    assert profile.readonly_setup["encrypt"] == "yes"
    assert profile.readonly_setup["trust_server_certificate"] is False


@requires_mssql
@pytest.mark.asyncio
async def test_mssql_live_connect_introspect_and_union_top() -> None:
    profile = get_dialect_profile("mssql")
    params = _mssql_params()
    ok, err = await probe_engine_connection(profile, params)
    assert ok is True, err

    engine = build_engine(profile, params)
    try:
        snapshot = await introspect_schema(engine, schema="dbo")
        assert snapshot is not None
        rows = await run_engine_query(
            engine,
            profile,
            "SELECT TOP 1 1 AS ok UNION SELECT TOP 1 2 AS ok",
            max_rows=1,
        )
        assert len(rows) == 1
    finally:
        await engine.dispose()

    for attack in (
        "SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'SELECT 1')",
        "SELECT * FROM OPENQUERY(srv, 'SELECT 1')",
        "SELECT * FROM otherdb.dbo.users",
    ):
        assert is_safe_read_query(attack, profile.sqlglot_dialect, profile=profile) is False
