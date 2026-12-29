"""Registry of saved multi-dialect database connections (data/connections.json)."""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.core.config import DATA_DIR, settings
from src.core.file_lock import LockMode, locked
from src.core.paths import contained_path
from src.sql.context import (
    DEFAULT_DB_ID,
    DatabaseContext,
    DatabasePolicy,
    schema_document_id_for,
)
from src.sql.dialects import SQLDialectProfile, get_dialect_profile
from src.sql.engine_factory import get_or_create_engine, run_engine_query
from src.sql.introspection import introspect_schema
from src.sql.secrets import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

DB_ID_RE = re.compile(r"^[a-z0-9_-]{1,64}$")

CONNECTIONS_FILE: Path = DATA_DIR / "connections.json"
DATABASES_DIR: Path = DATA_DIR / "databases"


class RegistryError(ValueError):
    """Validation or lookup error for saved database connections."""


class DatabaseNotFoundError(RegistryError):
    """Raised when a requested db_id is not registered."""


@dataclass(frozen=True)
class SavedConnection:
    """Stored metadata for one saved database connection."""

    db_id: str
    engine: str
    name: str
    params: dict[str, Any] = field(default_factory=dict)
    encrypted_password: str = ""
    allow_value_sampling: bool = False
    created_at: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize connection metadata with NO secrets."""
        safe_params = {k: v for k, v in self.params.items() if k != "password"}
        return {
            "db_id": self.db_id,
            "engine": self.engine,
            "name": self.name,
            "params": safe_params,
            "has_password": bool(self.encrypted_password),
            "allow_value_sampling": self.allow_value_sampling,
            "is_default": False,
            "created_at": self.created_at,
        }

    def to_storage_dict(self) -> dict[str, Any]:
        safe_params = {k: v for k, v in self.params.items() if k != "password"}
        return {
            "db_id": self.db_id,
            "engine": self.engine,
            "name": self.name,
            "params": safe_params,
            "encrypted_password": self.encrypted_password,
            "allow_value_sampling": self.allow_value_sampling,
            "created_at": self.created_at,
        }

    @classmethod
    def from_storage_dict(cls, data: dict[str, Any]) -> "SavedConnection":
        return cls(
            db_id=str(data["db_id"]),
            engine=str(data["engine"]),
            name=str(data.get("name") or data["db_id"]),
            params=dict(data.get("params") or {}),
            encrypted_password=str(data.get("encrypted_password") or ""),
            allow_value_sampling=bool(data.get("allow_value_sampling", False)),
            created_at=str(data.get("created_at") or ""),
        )


def validate_db_id(db_id: str) -> str:
    """Validate a saved db_id (lowercase slug, cannot be 'default')."""
    candidate = (db_id or "").strip()
    if candidate == DEFAULT_DB_ID:
        raise RegistryError(f"db_id '{DEFAULT_DB_ID}' is reserved for the .env database.")
    if not DB_ID_RE.match(candidate):
        raise RegistryError(
            "db_id must match ^[a-z0-9_-]{1,64}$ (lowercase letters, digits, '_' or '-')."
        )
    return candidate


def resolve_sqlite_path(raw_path: str) -> Path:
    """Resolve a caller-supplied SQLite file path strictly inside data/databases/."""
    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    cleaned = (raw_path or "").strip()
    if not cleaned:
        raise RegistryError("SQLite connection requires a database file path.")
    # Reject absolute paths or traversal escapes outright.
    if Path(cleaned).is_absolute():
        raise RegistryError("SQLite path must be relative to data/databases/.")
    resolved = contained_path(DATABASES_DIR, cleaned)
    if resolved is None or resolved == DATABASES_DIR.resolve():
        raise RegistryError("SQLite path must stay inside data/databases/.")
    return resolved


def knowledge_dir_for(db_id: str) -> Path:
    """Return the per-DB knowledge folder inside data/databases/<db_id>/."""
    return DATABASES_DIR / db_id


def _load_raw() -> dict[str, dict[str, Any]]:
    if not CONNECTIONS_FILE.exists():
        return {}
    with open(CONNECTIONS_FILE, "r", encoding="utf-8") as fh:
        with locked(fh, LockMode.SHARED):
            raw = fh.read().strip()
            if not raw:
                return {}
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}


def _save_raw(records: dict[str, dict[str, Any]]) -> None:
    CONNECTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock_path = CONNECTIONS_FILE.with_suffix(".json.lock")
    with open(lock_path, "a+", encoding="utf-8") as lock_fh:
        with locked(lock_fh, LockMode.EXCLUSIVE):
            fd, tmp_name = tempfile.mkstemp(
                dir=str(CONNECTIONS_FILE.parent),
                prefix=".connections-",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
                    json.dump(records, tmp_fh, indent=2, sort_keys=True)
                    tmp_fh.flush()
                    os.fsync(tmp_fh.fileno())
                os.replace(tmp_name, CONNECTIONS_FILE)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise


def list_connections() -> list[SavedConnection]:
    """Return all saved database connections."""
    records = _load_raw()
    return [SavedConnection.from_storage_dict(v) for v in records.values()]


def get_connection(db_id: str) -> SavedConnection:
    """Look up a single saved connection; raise DatabaseNotFoundError if absent."""
    records = _load_raw()
    raw = records.get(db_id)
    if raw is None:
        raise DatabaseNotFoundError(f"Unknown database id: {db_id!r}")
    return SavedConnection.from_storage_dict(raw)


def prepare_runtime_params(
    profile: SQLDialectProfile,
    params: dict[str, Any],
    *,
    password: str | None = None,
) -> dict[str, Any]:
    """Validate and resolve connection params for SQLAlchemy engine creation."""
    out: dict[str, Any] = {k: v for k, v in params.items() if k != "password"}
    if profile.key == "sqlite":
        resolved = resolve_sqlite_path(str(out.get("path") or ""))
        out["resolved_path"] = str(resolved)
        return out
    if password is not None:
        out["password"] = password
    return out


def save_connection(
    *,
    db_id: str,
    engine: str,
    name: str | None = None,
    params: dict[str, Any] | None = None,
    allow_value_sampling: bool = False,
) -> SavedConnection:
    """Validate, encrypt password, and persist a new saved database connection."""
    clean_id = validate_db_id(db_id)
    profile = get_dialect_profile(engine)
    if not profile.enabled:
        raise RegistryError(
            f"Engine {profile.key!r} is currently disabled until live-server tests pass."
        )

    raw_params = dict(params or {})
    password = str(raw_params.pop("password", "") or "")
    if profile.key == "sqlite":
        # Validate containment immediately before persisting.
        resolve_sqlite_path(str(raw_params.get("path") or ""))
        encrypted = ""
    else:
        encrypted = encrypt_secret(password) if password else ""

    records = _load_raw()
    if clean_id in records:
        raise RegistryError(f"Database id {clean_id!r} already exists.")

    conn = SavedConnection(
        db_id=clean_id,
        engine=profile.key,
        name=(name or clean_id).strip() or clean_id,
        params=raw_params,
        encrypted_password=encrypted,
        allow_value_sampling=bool(allow_value_sampling),
        created_at=datetime.datetime.now(datetime.UTC).isoformat(),
    )
    records[clean_id] = conn.to_storage_dict()
    _save_raw(records)
    return conn


def delete_connection(db_id: str) -> SavedConnection:
    """Remove a saved connection entry and its local knowledge folder."""
    if db_id == DEFAULT_DB_ID:
        raise RegistryError(f"Cannot delete the '{DEFAULT_DB_ID}' database.")
    records = _load_raw()
    raw = records.pop(db_id, None)
    if raw is None:
        raise DatabaseNotFoundError(f"Unknown database id: {db_id!r}")
    _save_raw(records)

    kdir = knowledge_dir_for(db_id)
    if kdir.exists() and kdir.is_dir():
        shutil.rmtree(kdir, ignore_errors=True)
    return SavedConnection.from_storage_dict(raw)


def build_saved_context(db_id: str) -> DatabaseContext:
    """Build a full DatabaseContext backed by SQLAlchemy for a saved db_id."""
    conn = get_connection(db_id)
    profile = get_dialect_profile(conn.engine)
    if not profile.enabled:
        raise RegistryError(
            f"Engine {profile.key!r} is disabled until live-server tests pass."
        )

    password = decrypt_secret(conn.encrypted_password) if conn.encrypted_password else ""
    runtime_params = prepare_runtime_params(profile, conn.params, password=password)
    schema_name = str(conn.params.get("schema") or "").strip() or None
    secrets_tuple = (password,) if password else ()

    async def _runner(
        sql: str,
        max_rows: int = 1000,
        timeout_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        eng = get_or_create_engine(
            conn.db_id,
            profile,
            runtime_params,
            timeout_seconds=timeout_seconds or settings.db_query_timeout_seconds,
        )
        return await run_engine_query(
            eng,
            profile,
            sql,
            max_rows=max_rows,
            timeout_seconds=timeout_seconds or settings.db_query_timeout_seconds,
            secrets_to_scrub=secrets_tuple,
        )

    async def _schema_fetcher() -> str:
        eng = get_or_create_engine(
            conn.db_id,
            profile,
            runtime_params,
            timeout_seconds=settings.db_schema_timeout_seconds,
        )
        snapshot = await introspect_schema(eng, schema=schema_name)
        return snapshot.format_prompt_text()

    async def _table_splitter() -> dict[str, str]:
        eng = get_or_create_engine(
            conn.db_id,
            profile,
            runtime_params,
            timeout_seconds=settings.db_schema_timeout_seconds,
        )
        snapshot = await introspect_schema(eng, schema=schema_name)
        return snapshot.to_table_texts()

    return DatabaseContext(
        db_id=conn.db_id,
        profile=profile,
        run=_runner,
        knowledge_dir=knowledge_dir_for(conn.db_id),
        policy=DatabasePolicy(
            allow_value_sampling=conn.allow_value_sampling,
            include_erp_rules=False,
            strict_functions=(profile.function_mode == "allowlist"),
        ),
        qdrant_document_id=schema_document_id_for(conn.db_id),
        schema_fetcher=_schema_fetcher,
        table_splitter=_table_splitter,
    )


def default_public_summary() -> dict[str, Any]:
    """Return non-secret summary dict representing the .env default database."""
    return {
        "db_id": DEFAULT_DB_ID,
        "engine": settings.db_engine,
        "name": "Default (.env)",
        "params": {},
        "has_password": bool(settings.db_readonly_password),
        "allow_value_sampling": True,
        "is_default": True,
        "created_at": "",
    }
