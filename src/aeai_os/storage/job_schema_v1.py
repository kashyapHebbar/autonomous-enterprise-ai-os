"""Frozen schema shared by migration 0005 and local worker databases."""

import sqlalchemy as sa

metadata = sa.MetaData()


def text(name: str, *, optional=False, default=None):
    return sa.Column(name, sa.Text, nullable=optional, server_default=default)


def number(name: str, default="0"):
    return sa.Column(name, sa.BigInteger, nullable=False, server_default=default)


def tenant():
    return text("organization_id"), text("workspace_id")


def monitor_fk():
    return sa.ForeignKeyConstraint(
        ["organization_id", "workspace_id", "monitor_id"],
        ["monitors.organization_id", "monitors.workspace_id", "monitors.id"],
    )


monitors = sa.Table(
    "monitors",
    metadata,
    text("id"),
    *tenant(),
    text("name"),
    text("task"),
    text("source_id"),
    text("interval"),
    number("enabled"),
    number("only_on_change", "1"),
    number("ai_escalation"),
    number("anomaly_limit", "1"),
    sa.Column("spend_change_pct", sa.Float, nullable=False, server_default="20"),
    sa.Column("minimum_completeness", sa.Float, nullable=False, server_default="0.95"),
    text("last_fingerprint", optional=True),
    text("last_checked_at", optional=True),
    text("last_run_id", optional=True),
    text("next_due_at"),
    number("force_once"),
    text("created_at"),
    text("updated_at"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("organization_id", "workspace_id", "id"),
    sa.Index("idx_monitors_due", "enabled", "next_due_at"),
)

monitor_runs = sa.Table(
    "monitor_runs",
    metadata,
    text("id"),
    text("monitor_id"),
    *tenant(),
    text("started_at"),
    text("finished_at", optional=True),
    text("status"),
    text("fingerprint", optional=True),
    text("run_id", optional=True),
    text("metrics_json", default="{}"),
    text("ai_review_json", default="{}"),
    text("error", optional=True),
    sa.PrimaryKeyConstraint("id"),
    monitor_fk(),
    sa.UniqueConstraint("organization_id", "workspace_id", "monitor_id", "id"),
    sa.Index("idx_monitor_runs", "monitor_id", "started_at"),
)

alerts = sa.Table(
    "monitoring_alerts",
    metadata,
    text("id"),
    text("monitor_id"),
    *tenant(),
    text("dispatch_id"),
    text("run_id", optional=True),
    text("rule"),
    text("severity"),
    text("title"),
    text("description"),
    text("evidence_json", default="{}"),
    text("status", default="open"),
    text("created_at"),
    text("updated_at"),
    sa.PrimaryKeyConstraint("id"),
    sa.ForeignKeyConstraint(
        ["organization_id", "workspace_id", "monitor_id", "dispatch_id"],
        [
            "monitor_runs.organization_id",
            "monitor_runs.workspace_id",
            "monitor_runs.monitor_id",
            "monitor_runs.id",
        ],
    ),
    sa.UniqueConstraint("monitor_id", "dispatch_id", "rule"),
    sa.Index("idx_alerts_tenant", "organization_id", "workspace_id", "status"),
)

workers = sa.Table(
    "monitor_worker",
    metadata,
    text("worker_id"),
    text("heartbeat_at"),
    sa.PrimaryKeyConstraint("worker_id"),
)

scans = sa.Table(
    "scans",
    metadata,
    text("id"),
    text("run_id"),
    text("org"),
    text("workspace"),
    text("source_path"),
    text("source_signature"),
    text("status"),
    number("scanned"),
    number("valid"),
    number("invalid"),
    number("sum_units"),
    number("size_bytes"),
    number("bytes_read"),
    number("invoice_column"),
    text("worker_id", optional=True),
    sa.Column("updated_at", sa.Float, nullable=False),
    sa.Column("created_at", sa.Float, nullable=False),
    text("result", optional=True),
    text("error", optional=True),
    sa.PrimaryKeyConstraint("id"),
    sa.Index("scans_pending_idx", "status", "updated_at"),
    sa.Index("scans_run_idx", "run_id", "created_at"),
)

risk_rows = sa.Table(
    "risk_rows",
    metadata,
    sa.Column("scan_id", sa.Text, sa.ForeignKey("scans.id", ondelete="CASCADE"), nullable=False),
    number("ordinal"),
    text("supplier_hash"),
    text("category_hash"),
    text("day"),
    text("invoice_hash"),
    number("amount_units"),
    sa.PrimaryKeyConstraint("scan_id", "ordinal"),
    sa.Index("risk_amount_idx", "scan_id", "amount_units"),
    sa.Index(
        "risk_fingerprint_idx", "scan_id", "supplier_hash", "category_hash", "day", "amount_units"
    ),
    sa.Index("risk_invoice_idx", "scan_id", "invoice_hash"),
)

sources = sa.Table(
    "registered_sources",
    metadata,
    *tenant(),
    text("id"),
    sa.Column("document", sa.JSON, nullable=False),
    sa.PrimaryKeyConstraint("organization_id", "workspace_id", "id"),
)

MONITOR_TABLES = [monitors, monitor_runs, alerts, workers]
RISK_TABLES = [scans, risk_rows]
