"""All financial data access is confined to one authenticated workspace transaction."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from aeai_os.payments.domain import Conflict, ReviewError, key
from aeai_os.security.auth import AuthenticatedUser
from aeai_os.storage import payment_schema_v1 as db


def now() -> str:
    return datetime.now(UTC).isoformat()


def local_engine(root: Path | None) -> sa.Engine:
    path = Path(
        os.getenv("AEAI_PAYMENT_DB_PATH", str((root or Path(".aeai-private")) / "payments.db"))
    )
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("The payment database must be a regular file.")
    path.touch(mode=0o600, exist_ok=True)
    if os.name == "posix":
        path.chmod(0o600)
    engine = sa.create_engine(
        sa.URL.create("sqlite", database=str(path)),
        connect_args={"timeout": 30},
        hide_parameters=True,
    )
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        db.metadata.create_all(conn)
    return engine


class Ledger:
    def __init__(self, conn: sa.Connection, actor: AuthenticatedUser):
        self.conn = conn
        self.actor = actor
        self.scope = key(actor.organization_id, actor.workspace_id)
        self.insert = pg_insert if conn.dialect.name == "postgresql" else sqlite_insert

    def lock(self) -> None:
        w = db.workspaces
        self.conn.execute(
            self.insert(w)
            .values(
                id=self.scope,
                organization_id=self.actor.organization_id,
                workspace_id=self.actor.workspace_id,
                sequence=0,
            )
            # First imports can race on either the primary key or the separate
            # (organization_id, workspace_id) unique constraint in PostgreSQL.
            .on_conflict_do_nothing()
        )
        # PostgreSQL takes a row lock only for this tenant. SQLite begins IMMEDIATE.
        self.conn.execute(
            sa.select(w.c.id)
            .where(
                w.c.id == self.scope,
                w.c.organization_id == self.actor.organization_id,
                w.c.workspace_id == self.actor.workspace_id,
            )
            .with_for_update()
        ).scalar_one()

    def workspace(self) -> dict:
        return dict(
            self.conn.execute(sa.select(db.workspaces).where(db.workspaces.c.id == self.scope))
            .mappings()
            .first()
            or {}
        )

    def update_settings(self, **values: Any) -> None:
        self.conn.execute(
            db.workspaces.update().where(db.workspaces.c.id == self.scope).values(**values)
        )

    def query(self, table: sa.Table) -> sa.Select:
        return sa.select(table).where(table.c.scope_id == self.scope)

    def rows(
        self, table: sa.Table, *filters: Any, order: Any = None, limit: int | None = None
    ) -> list[dict]:
        stmt = self.query(table).where(*filters)
        if order is not None:
            stmt = stmt.order_by(order)
        if limit is not None:
            stmt = stmt.limit(limit)
        return [dict(row) for row in self.conn.execute(stmt).mappings()]

    def get(self, table: sa.Table, ident: str) -> dict:
        row = self.conn.execute(self.query(table).where(table.c.id == ident)).mappings().first()
        if not row:
            raise KeyError("Record not found")
        return dict(row)

    def add(self, table: sa.Table, **values: Any) -> None:
        self.conn.execute(table.insert().values(**values, scope_id=self.scope))

    def bulk(self, table: sa.Table, values: list[dict], *, unique: bool = False) -> None:
        if not values:
            return
        stmt = self.insert(table)
        if unique:
            stmt = stmt.on_conflict_do_nothing(index_elements=["scope_id", "id"])
        self.conn.execute(stmt, [{**row, "scope_id": self.scope} for row in values])

    def update(self, table: sa.Table, ident: str, **values: Any) -> None:
        result = self.conn.execute(
            table.update()
            .where(table.c.scope_id == self.scope, table.c.id == ident)
            .values(**values)
        )
        if result.rowcount != 1:
            raise Conflict("Record changed during review. Refresh the queue.")

    def event(self, case_id: str | None, action: str, **detail: Any) -> None:
        self.add(
            db.events,
            id=uuid4().hex,
            case_id=case_id,
            action=action,
            at=now(),
            actor=self.actor.id,
            detail=detail,
        )

    def retention(self) -> dict:
        days = self.workspace().get("retention_days")
        last = self.conn.scalar(
            sa.select(sa.func.max(db.events.c.at)).where(
                db.events.c.scope_id == self.scope,
                db.events.c.action.not_in(["retention", "purge"]),
            )
        )
        due = (
            (datetime.fromisoformat(last) + timedelta(days=days)).isoformat()
            if last and days
            else None
        )
        return {
            "retention_days": days,
            "last_activity": last,
            "eligible_at": due,
            "eligible": bool(due and due <= now()),
        }

    def purge(self, confirmation: str, *, expired_only: bool = False) -> None:
        if confirmation != f"DELETE {self.actor.organization_id}/{self.actor.workspace_id}":
            raise ReviewError("Type the full workspace confirmation to erase its payment ledger.")
        if expired_only and not self.retention()["eligible"]:
            raise Conflict("The retention period has not elapsed.")
        for table in reversed(db.metadata.sorted_tables):
            if table is not db.workspaces:
                self.conn.execute(table.delete().where(table.c.scope_id == self.scope))
        self.update_settings(sequence=0)
        self.event(None, "purge", expired_only=expired_only)


@contextmanager
def transaction(
    engine: sa.Engine, actor: AuthenticatedUser, *, write: bool = False
) -> Iterator[Ledger]:
    with engine.connect() as conn:
        if conn.dialect.name == "postgresql" and not write:
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin():
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
                conn.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
            scope = Ledger(conn, actor)
            if write:
                scope.lock()
            yield scope
