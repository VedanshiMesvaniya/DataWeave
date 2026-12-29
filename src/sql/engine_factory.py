"""SQLAlchemy async engine factory for saved multi-dialect database connections.

NOTE: The .env ``default`` database continues to use ``src/sql/executor.py``
unchanged. This module is exclusively for saved connections managed through
``src/sql/registry.py`` and ``/api/databases``.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any, Iterable

import aiosqlite
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from src.sql.dialects import SQLDialectProfile
from src.sql.safety.rewrite import enforce_row_limit

logger = logging.getLogger(__name__)

_URI_CREDS_RE = re.compile(r"(://[^:/\s@]+:)[^@\s]+(@)")
_PWD_RE = re.compile(r"(?i)\b(pwd|password)\s*=\s*[^;,\s]+")

_engines: dict[str, AsyncEngine] = {}


def scrub_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Strip credentials, passwords, and URI auth tokens from error strings."""
    cleaned = str(text or "")
    cleaned = _URI_CREDS_RE.sub(r"\1***\2", cleaned)
    cleaned = _PWD_RE.sub(r"\1=***", cleaned)
    for secret in extra_secrets:
        if secret and len(secret) >= 3:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def is_non_retryable_db_error(exc: BaseException) -> bool:
    """Return True for auth, permission, network, or connection errors.

    Retrying these with an LLM SQL-repair prompt wastes tokens and masks real
    infrastructure failures.
    """
    msg = str(exc).lower()
    markers = (
        "access denied",
        "authentication failed",
        "invalid username/password",
        "login failed",
        "password authentication",
        "permission denied",
        "operationalerror",
        "can't connect",
        "cannot connect",
        "connection refused",
        "connection reset",
        "connection timed out",
        "could not connect",
        "name or service not known",
        "getaddrinfo failed",
        "network is unreachable",
        "no route to host",
        "server closed the connection",
        "unable to open database file",
        "no such file",
        "timed out",
        "timeout",
    )
    if any(m in msg for m in markers):
        return True
    exc_name = type(exc).__name__.lower()
    return exc_name in {
        "timeouterror",
        "connectionerror",
        "connectionrefusederror",
        "connectionreseterror",
        "brokenpipeerror",
        "permissionerror",
        "interfaceerror",
        "disconnectionerror",
    }


def build_engine(
    profile: SQLDialectProfile,
    params: dict[str, Any],
    *,
    timeout_seconds: float = 25.0,
) -> AsyncEngine:
    """Construct an AsyncEngine for one saved database without string URL joining."""
    driver = profile.sqlalchemy_driver
    if not driver:
        raise ValueError(f"Dialect {profile.key!r} does not define sqlalchemy_driver")

    if profile.key == "sqlite":
        raw_path = params.get("resolved_path") or params.get("path")
        if not raw_path:
            raise ValueError("SQLite connection requires a database file path")
        db_path = Path(raw_path).resolve()
        if not db_path.exists():
            raise FileNotFoundError(f"SQLite database file not found: {db_path.name}")
        # Open strictly via URI mode=ro inside async_creator so filenames
        # containing '#' or '?' never open a wrong/new file.
        db_uri = db_path.as_uri() + "?mode=ro"

        async def _creator() -> aiosqlite.Connection:
            return await aiosqlite.connect(db_uri, uri=True, timeout=timeout_seconds)

        return create_async_engine(
            URL.create(drivername=driver),
            async_creator=_creator,
            pool_pre_ping=True,
        )

    host = str(params.get("host") or "").strip()
    port = int(params.get("port") or profile.default_port or 0) or None
    database = str(params.get("database") or "").strip()
    username = str(params.get("username") or "").strip() or None
    password = str(params.get("password") or "") or None

    query: dict[str, str] = {}
    connect_args: dict[str, Any] = {}

    if profile.key == "mysql":
        connect_args["connect_timeout"] = max(1, int(timeout_seconds))
    elif profile.key == "postgres":
        connect_args["timeout"] = max(1.0, float(timeout_seconds))
        connect_args["command_timeout"] = max(1.0, float(timeout_seconds))
    elif profile.key == "mssql":
        odbc_driver = str(profile.readonly_setup.get("driver") or "ODBC Driver 18 for SQL Server")
        encrypt = "yes" if params.get("encrypt", True) else "no"
        trust_cert = "yes" if params.get("trust_server_certificate", False) else "no"
        query["driver"] = odbc_driver
        query["Encrypt"] = encrypt
        query["TrustServerCertificate"] = trust_cert
        connect_args["timeout"] = max(1, int(timeout_seconds))
    elif profile.key == "oracle":
        connect_args["tcp_connect_timeout"] = max(1.0, float(timeout_seconds))

    url = URL.create(
        drivername=driver,
        username=username,
        password=password,
        host=host or None,
        port=port,
        database=database or None,
        query=query,
    )
    return create_async_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=2,
    )


def get_or_create_engine(
    db_id: str,
    profile: SQLDialectProfile,
    params: dict[str, Any],
    *,
    timeout_seconds: float = 25.0,
) -> AsyncEngine:
    """Return the cached AsyncEngine pool for db_id, creating it if needed."""
    engine = _engines.get(db_id)
    if engine is None:
        engine = build_engine(profile, params, timeout_seconds=timeout_seconds)
        _engines[db_id] = engine
    return engine


async def dispose_engine(db_id: str) -> None:
    """Dispose and remove the pooled AsyncEngine for a single db_id."""
    engine = _engines.pop(db_id, None)
    if engine is not None:
        await engine.dispose()
        logger.info("Disposed SQLAlchemy engine pool for db_id=%s", db_id)


async def dispose_all_engines() -> None:
    """Dispose all pooled AsyncEngines (shutdown / tests)."""
    ids = list(_engines.keys())
    for db_id in ids:
        await dispose_engine(db_id)


async def _apply_readonly_and_timeout(
    conn: Any,
    profile: SQLDialectProfile,
    timeout_seconds: float,
) -> None:
    timeout_ms = max(1000, int(timeout_seconds * 1000))
    if profile.key == "mysql":
        await conn.exec_driver_sql(
            "SET SESSION TRANSACTION READ ONLY",
            execution_options={"no_parameters": True},
        )
        await conn.exec_driver_sql(
            f"SET SESSION max_execution_time = {timeout_ms}",
            execution_options={"no_parameters": True},
        )
    elif profile.key == "postgres":
        await conn.execution_options(postgresql_readonly=True)
        await conn.exec_driver_sql(
            f"SET LOCAL statement_timeout = {timeout_ms}",
            execution_options={"no_parameters": True},
        )
    elif profile.key == "oracle":
        await conn.exec_driver_sql(
            "SET TRANSACTION READ ONLY",
            execution_options={"no_parameters": True},
        )


async def run_engine_query(
    engine: AsyncEngine,
    profile: SQLDialectProfile,
    sql: str,
    *,
    max_rows: int = 1000,
    timeout_seconds: float = 25.0,
    secrets_to_scrub: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Execute a read-only SQL query safely via SQLAlchemy exec_driver_sql.

    Uses ``no_parameters=True`` so colons or percent signs inside string
    literals are never interpreted as bind parameters, and reads rows with
    ``mappings().fetchmany(max_rows)`` as a hard memory backstop.
    """
    rewritten_sql = enforce_row_limit(sql, profile.sqlglot_dialect, max_rows)

    try:
        async with asyncio.timeout(timeout_seconds):
            async with engine.connect() as conn:
                await _apply_readonly_and_timeout(conn, profile, timeout_seconds)
                result = await conn.exec_driver_sql(
                    rewritten_sql,
                    execution_options={"no_parameters": True},
                )
                if not result.returns_rows:
                    return []
                rows = result.mappings().fetchmany(max_rows)
                return [dict(row) for row in rows]
    except Exception as exc:
        safe_msg = scrub_secrets(str(exc), secrets_to_scrub)
        raise type(exc)(safe_msg) if safe_msg == str(exc) else RuntimeError(safe_msg) from None


def ping_sql_for(profile: SQLDialectProfile) -> str:
    """Return a minimal dialect-appropriate connectivity test query."""
    if profile.key == "oracle":
        return "SELECT 1 FROM dual"
    return "SELECT 1"


async def probe_engine_connection(
    profile: SQLDialectProfile,
    params: dict[str, Any],
    *,
    timeout_seconds: float = 10.0,
) -> tuple[bool, str | None]:
    """Connect, execute a minimal ping query, close, and report {ok, error}."""
    secret = str(params.get("password") or "")
    engine: AsyncEngine | None = None
    try:
        engine = build_engine(profile, params, timeout_seconds=timeout_seconds)
        await run_engine_query(
            engine,
            profile,
            ping_sql_for(profile),
            max_rows=1,
            timeout_seconds=timeout_seconds,
            secrets_to_scrub=(secret,) if secret else (),
        )
        return True, None
    except Exception as exc:
        return False, scrub_secrets(str(exc), (secret,) if secret else ())
    finally:
        if engine is not None:
            await engine.dispose()
