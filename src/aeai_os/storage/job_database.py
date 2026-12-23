"""API and workers share PostgreSQL. Local development retains the two SQLite files."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from aeai_os.settings import get_settings
from aeai_os.storage.job_schema_v1 import MONITOR_TABLES, RISK_TABLES, metadata

Kind = Literal["monitor", "risk"]
_init_lock = Lock()


@lru_cache(maxsize=4)
def _postgres(url: str) -> sa.Engine:
    return sa.create_engine(url, pool_pre_ping=True, hide_parameters=True)


@lru_cache(maxsize=16)
def _local(path: Path, kind: Kind) -> sa.Engine:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("A job database cannot be a symbolic link.")
    path.touch(mode=0o600, exist_ok=True)
    if os.name == "posix":
        path.chmod(0o600)
    engine = sa.create_engine(
        sa.URL.create("sqlite", database=str(path)),
        connect_args={"timeout": 30},
        poolclass=sa.pool.NullPool,
        hide_parameters=True,
    )

    @sa.event.listens_for(engine, "connect")
    def configure(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")

    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")
    with write(engine) as conn:
        metadata.create_all(conn, tables=MONITOR_TABLES if kind == "monitor" else RISK_TABLES)
    return engine


def job_engine(
    kind: Kind, path: str | Path | None = None, *, shared: sa.Engine | None = None
) -> sa.Engine:
    if shared is not None and shared.dialect.name == "postgresql":
        return shared
    settings = get_settings()
    deployed = settings.environment.lower() in {"prod", "production", "staging"}
    if (
        deployed or (path is None and shared is None)
    ) and settings.run_repository_backend.lower() == "sqlalchemy":
        if sa.engine.make_url(settings.database_url).get_backend_name() == "postgresql":
            return _postgres(settings.database_url)
    if deployed:
        raise ValueError("Production job coordination requires PostgreSQL.")
    default = (
        os.getenv("AEAI_MONITOR_DB_PATH", "artifacts/aeai-monitoring.db")
        if kind == "monitor"
        else os.getenv("AEAI_RISK_DB_PATH", "artifacts/aeai-risk-scans.db")
    )
    with _init_lock:
        return _local(Path(path or default).expanduser().absolute(), kind)


@contextmanager
def write(engine: sa.Engine, *resource: str) -> Iterator[sa.Connection]:
    """Serialize admission per resource, including the first insert when there is no row to lock."""
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        elif resource:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:resource, 0))"),
                {"resource": json.dumps(resource)},
            )
        yield conn


def upsert(engine: sa.Engine, table: sa.Table):
    insert = postgres_insert if engine.dialect.name == "postgresql" else sqlite_insert
    return insert(table)
