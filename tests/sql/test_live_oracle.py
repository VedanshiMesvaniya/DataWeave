"""Opt-in Oracle live-server tests (engine remains disabled until these pass)."""

from __future__ import annotations

import os

import pytest

from src.sql.dialects import get_dialect_profile
from src.sql.engine_factory import build_engine, probe_engine_connection, run_engine_query
from src.sql.introspection import introspect_schema
from src.sql.safety.guard import is_safe_read_query

HOST = os.environ.get("ORACLE_TEST_HOST")
requires_oracle = pytest.mark.skipif(
    not HOST,
    reason="Set ORACLE_TEST_HOST (and USER/PASSWORD/SERVICE) to verify live Oracle.",
)


def _oracle_params() -> dict:
    return {
        "host": HOST,
        "port": int(os.environ.get("ORACLE_TEST_PORT", "1521")),
        "database": os.environ.get("ORACLE_TEST_SERVICE", "FREEPDB1"),
        "username": os.environ.get("ORACLE_TEST_USER", "system"),
        "password": os.environ.get("ORACLE_TEST_PASSWORD", ""),
    }


def test_oracle_profile_disabled_by_default() -> None:
    profile = get_dialect_profile("oracle")
    assert profile.enabled is False
    assert profile.function_mode == "allowlist"
    assert profile.default_port == 1521


@requires_oracle
@pytest.mark.asyncio
async def test_oracle_live_connect_introspect_and_fetch_first() -> None:
    profile = get_dialect_profile("oracle")
    params = _oracle_params()
    ok, err = await probe_engine_connection(profile, params)
    assert ok is True, err

    engine = build_engine(profile, params)
    try:
        snapshot = await introspect_schema(engine)
        assert snapshot is not None
        rows = await run_engine_query(
            engine,
            profile,
            "SELECT 1 AS ok FROM dual FETCH FIRST 1 ROWS ONLY",
            max_rows=1,
        )
        assert len(rows) == 1
    finally:
        await engine.dispose()

    for attack in (
        "SELECT UTL_HTTP.REQUEST('http://example.com') FROM dual",
        "SELECT seq.NEXTVAL FROM dual",
        "SELECT * FROM users@remote_db",
    ):
        assert is_safe_read_query(attack, profile.sqlglot_dialect, profile=profile) is False
