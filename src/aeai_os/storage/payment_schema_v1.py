"""Frozen schema shared by Alembic 0004 and new local databases."""

import sqlalchemy as sa
from sqlalchemy.schema import SchemaItem

metadata = sa.MetaData()
C = sa.Column
TEXT = sa.Text
BIG = sa.BigInteger

workspaces = sa.Table(
    "payment_workspaces",
    metadata,
    C("id", sa.String(64), primary_key=True),
    C("organization_id", TEXT, nullable=False),
    C("workspace_id", TEXT, nullable=False),
    C("retention_days", sa.Integer),
    C("sequence", BIG, nullable=False, default=0),
    sa.UniqueConstraint("organization_id", "workspace_id"),
)


def scoped(name: str, *columns: SchemaItem) -> sa.Table:
    return sa.Table(
        "payment_" + name,
        metadata,
        C("scope_id", sa.String(64), sa.ForeignKey("payment_workspaces.id"), primary_key=True),
        C("id", sa.String(64), primary_key=True),
        *columns,
    )


def parent(column: str, table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["scope_id", column], [f"payment_{table}.scope_id", f"payment_{table}.id"]
    )


imports = scoped(
    "imports",
    C("digest", sa.String(64), nullable=False),
    C("at", TEXT, nullable=False),
    C("actor", TEXT, nullable=False),
    C("source", TEXT, nullable=False),
    C("run_id", TEXT),
    C("report", sa.JSON, nullable=False),
    sa.Index("ix_payment_imports_digest", "scope_id", "digest"),
    sa.Index("ix_payment_imports_recent", "scope_id", "at"),
)
suppliers = scoped("suppliers", C("name", TEXT, nullable=False), C("entity", TEXT, nullable=False))
contracts = scoped(
    "contracts",
    C("ref", TEXT, nullable=False),
    C("supplier_ref", sa.String(64), nullable=False),
    parent("supplier_ref", "suppliers"),
)
invoices = scoped(
    "invoices",
    C("supplier_ref", sa.String(64), nullable=False),
    C("ref", TEXT, nullable=False),
    C("invoice_date", TEXT, nullable=False),
    C("currency", sa.String(3), nullable=False),
    C("contract_ref", sa.String(64)),
    C("total_minor", BIG),
    parent("supplier_ref", "suppliers"),
    parent("contract_ref", "contracts"),
)
postings = scoped(
    "postings",
    C("invoice_ref", sa.String(64), nullable=False),
    C("import_id", sa.String(64), nullable=False),
    C("position", BIG, nullable=False),
    C("entity", TEXT, nullable=False),
    C("source", TEXT, nullable=False),
    C("posting_id", TEXT, nullable=False),
    C("currency", sa.String(3), nullable=False),
    C("amount_minor", BIG, nullable=False),
    C("status", TEXT, nullable=False),
    C("document", sa.JSON, nullable=False),
    C("evidence_key", sa.String(64)),
    C("related_id", sa.String(64)),
    parent("invoice_ref", "invoices"),
    parent("import_id", "imports"),
    sa.UniqueConstraint("scope_id", "entity", "source", "posting_id"),
    sa.UniqueConstraint("scope_id", "evidence_key"),
    sa.Index("ix_payment_postings_ledger", "scope_id", "entity", "currency", "position"),
)
findings = scoped(
    "findings",
    C("original", sa.String(64), nullable=False),
    C("extra", sa.String(64), nullable=False),
    C("score", sa.Integer, nullable=False),
    C("reasons", sa.JSON, nullable=False),
    C("excess_minor", BIG, nullable=False),
    C("signature", sa.String(64), nullable=False),
    C("rule_version", TEXT, nullable=False),
    parent("original", "postings"),
    parent("extra", "postings"),
    sa.UniqueConstraint("scope_id", "extra"),
)
cases = scoped(
    "cases",
    C("state", TEXT, nullable=False),
    C("assignee", TEXT, nullable=False),
    C("version", sa.Integer, nullable=False),
    C("created_at", TEXT, nullable=False),
    C("updated_at", TEXT, nullable=False),
    sa.ForeignKeyConstraint(
        ["scope_id", "id"], ["payment_findings.scope_id", "payment_findings.id"]
    ),
    sa.Index("ix_payment_cases_status", "scope_id", "state", "updated_at"),
)
outcomes = scoped(
    "outcomes",
    C("case_id", sa.String(64), nullable=False),
    C("kind", TEXT, nullable=False),
    C("amount_minor", BIG, nullable=False),
    C("currency", sa.String(3), nullable=False),
    C("reference", TEXT, nullable=False),
    C("submitted_by", TEXT, nullable=False),
    C("verified_by", TEXT),
    C("at", TEXT, nullable=False),
    C("verified_at", TEXT),
    C("state", TEXT, nullable=False),
    sa.ForeignKeyConstraint(
        ["scope_id", "id"], ["payment_postings.scope_id", "payment_postings.id"]
    ),
    parent("case_id", "cases"),
    sa.Index("ix_payment_outcomes_cases", "scope_id", "case_id"),
)
events = scoped(
    "events",
    C("case_id", sa.String(64)),
    C("action", TEXT, nullable=False),
    C("actor", TEXT, nullable=False),
    C("at", TEXT, nullable=False),
    C("detail", sa.JSON, nullable=False),
    parent("case_id", "cases"),
    sa.Index("ix_payment_events_case", "scope_id", "case_id", "at"),
    sa.Index("ix_payment_events_chronological", "scope_id", "at", "id"),
)
