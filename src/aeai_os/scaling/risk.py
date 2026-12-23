"""Checkpointed, disk-backed *screening* for potential procurement patterns.

No raw supplier names, invoice numbers, or transaction rows are returned to clients
or passed to LLMs. This is a bounded second-pass risk *screening*, not a fraud
verdict and not the in-memory six-agent anomaly engine.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import sqlalchemy as sa

from aeai_os.analytics.kpis import _resolve_columns
from aeai_os.data.currencies import SingleCurrency
from aeai_os.scaling.summary import ScalingError, _integer_setting, _money
from aeai_os.storage.job_database import job_engine, write
from aeai_os.storage.job_schema_v1 import risk_rows as rows
from aeai_os.storage.job_schema_v1 import scans

SCALE = Decimal("10000")
CHECKPOINT = 500


def _now() -> float:
    return time.time()


def _fingerprint(path: Path) -> str:
    stat = path.stat()
    h = hashlib.sha256()
    h.update(f"{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ino}".encode())
    with path.open("rb") as src:
        h.update(src.read(65536))
        if stat.st_size > 65536:
            src.seek(max(0, stat.st_size - 65536))
            h.update(src.read(65536))
    return h.hexdigest()


def _hash(value: str, salt: str) -> str:
    return hashlib.sha256((salt + "\x00" + value.strip().casefold()).encode()).hexdigest()


def _amount_units(raw: object) -> int | None:
    amount = _money(raw)
    if amount is None or abs(amount) > Decimal("10000000"):
        return None
    return int((amount * SCALE).quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))


def _public(record: sa.RowMapping | dict) -> dict:
    r = dict(record)
    return {
        "id": r["id"],
        "run_id": r["run_id"],
        "status": r["status"],
        "rows_scanned": r["scanned"],
        "valid_amount_rows": r["valid"],
        "invalid_amount_rows": r["invalid"],
        "progress_percent": min(99, round(r["bytes_read"] * 100 / max(1, r["size_bytes"]), 1))
        if r["status"] not in ("completed",)
        else 100,
        "started_at": datetime.fromtimestamp(r["created_at"], UTC).isoformat(),
        "updated_at": datetime.fromtimestamp(r["updated_at"], UTC).isoformat(),
        "result": json.loads(r["result"]) if r["result"] else None,
        "error": r["error"],
    }


def _engine(db_path: Path | None) -> sa.Engine:
    return job_engine("risk", db_path)


def _scope(run_id: str, org: str, workspace: str):
    return sa.and_(scans.c.run_id == run_id, scans.c.org == org, scans.c.workspace == workspace)


_ACTIVE = ("queued", "running", "cancel_requested")


def start_scan(
    run_id: str, path: Path, org: str, workspace: str, *, db_path: Path | None = None
) -> dict:
    p = Path(path).resolve()
    if not p.is_file() or p.suffix.lower() != ".csv":
        raise ScalingError("Select a local CSV investigation to run screening.")
    info = p.stat()
    max_mib = _integer_setting("AEAI_RISK_MAX_MIB", 512, 1, 4096)
    if info.st_size > max_mib * 1024 * 1024:
        raise ScalingError("CSV exceeds AEAI_RISK_MAX_MIB. Select a smaller snapshot.")
    signature = _fingerprint(p)
    ts = _now()
    key = "risk_" + uuid.uuid4().hex
    with write(_engine(db_path), "risk", org, workspace, run_id) as con:
        existing = (
            con.execute(
                sa.select(scans)
                .where(_scope(run_id, org, workspace), scans.c.status.in_(_ACTIVE))
                .order_by(scans.c.created_at.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        if existing:
            return _public(existing)
        row = (
            con.execute(
                scans.insert()
                .values(
                    id=key,
                    run_id=run_id,
                    org=org,
                    workspace=workspace,
                    source_path=str(p),
                    source_signature=signature,
                    status="queued",
                    size_bytes=info.st_size,
                    updated_at=ts,
                    created_at=ts,
                )
                .returning(scans)
            )
            .mappings()
            .one()
        )
        return _public(row)


def latest_scan(
    run_id: str, org: str, workspace: str, *, db_path: Path | None = None
) -> dict | None:
    with _engine(db_path).connect() as con:
        row = (
            con.execute(
                sa.select(scans)
                .where(_scope(run_id, org, workspace))
                .order_by(scans.c.created_at.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        return _public(row) if row else None


def set_scan_action(
    run_id: str, scan_id: str, org: str, workspace: str, action: str, *, db_path: Path | None = None
) -> dict:
    if action not in ("cancel", "resume"):
        raise ScalingError("Unsupported screening action.")
    with write(_engine(db_path), "risk", org, workspace, run_id) as con:
        scope = _scope(run_id, org, workspace)
        row = (
            con.execute(sa.select(scans).where(scope, scans.c.id == scan_id).with_for_update())
            .mappings()
            .first()
        )
        if row is None:
            raise KeyError("Risk scan not found")
        if action == "cancel":
            if row["status"] not in _ACTIVE:
                raise ScalingError("Only waiting or running scans can be cancelled.")
            next_status = "cancelled" if row["status"] == "queued" else "cancel_requested"
        else:
            if row["status"] not in ("cancelled", "failed", "interrupted"):
                raise ScalingError("Only cancelled or interrupted scans can be resumed.")
            if con.scalar(sa.select(scans.c.id).where(scope, scans.c.status.in_(_ACTIVE)).limit(1)):
                raise ScalingError("Another scan for this investigation is already active.")
            if _fingerprint(Path(row["source_path"])) != row["source_signature"]:
                raise ScalingError(
                    "The source CSV has changed; start a new scan rather than resuming."
                )
            next_status = "queued"
        updated = (
            con.execute(
                scans.update()
                .where(scope, scans.c.id == scan_id)
                .values(status=next_status, error=None, updated_at=_now())
                .returning(scans)
            )
            .mappings()
            .one()
        )
        return _public(updated)


def _claim(engine: sa.Engine, worker_id: str) -> dict | None:
    with write(engine) as con:
        stale = _now() - 120
        for status, next_status in (("running", "queued"), ("cancel_requested", "cancelled")):
            con.execute(
                scans.update()
                .where(scans.c.status == status, scans.c.updated_at < stale)
                .values(status=next_status, worker_id=None)
            )
        ident = con.scalar(
            sa.select(scans.c.id)
            .where(scans.c.status == "queued")
            .order_by(scans.c.created_at, scans.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not ident:
            return None
        row = (
            con.execute(
                scans.update()
                .where(scans.c.id == ident, scans.c.status == "queued")
                .values(status="running", worker_id=worker_id, updated_at=_now())
                .returning(scans)
            )
            .mappings()
            .one()
        )
        return dict(row)


def _percentile(con: sa.Connection, scan_id: str, n: int, p: float) -> int:
    pos = (n - 1) * p
    lo, hi = math.floor(pos), math.ceil(pos)
    values = con.scalars(
        sa.select(rows.c.amount_units)
        .where(rows.c.scan_id == scan_id)
        .order_by(rows.c.amount_units)
        .limit(hi - lo + 1)
        .offset(lo)
    ).all()
    return round(values[0] + (values[-1] - values[0]) * (pos - lo))


def _groups(con: sa.Connection, scan_id: str, columns, condition, having):
    grouped = (
        sa.select(sa.func.count().label("n"))
        .select_from(rows)
        .where(rows.c.scan_id == scan_id, condition)
        .group_by(*columns)
        .having(having)
        .subquery()
    )
    count, total = con.execute(sa.select(sa.func.count(), sa.func.sum(grouped.c.n))).one()
    return int(count), int(total or 0)


def _finalize(con: sa.Connection, job: dict) -> dict:
    scan_id = job["id"]
    n = int(job["valid"])
    units = rows.c.amount_units
    stored = con.execute(
        sa.select(sa.func.count(), sa.func.coalesce(sa.func.sum(units), 0)).where(
            rows.c.scan_id == scan_id
        )
    ).one()
    if stored[0] != n or stored[1] != job["sum_units"]:
        raise ScalingError("Stored transaction ledger did not reconcile. Results discarded.")
    q1 = _percentile(con, scan_id, n, 0.25) if n >= 4 else None
    q3 = _percentile(con, scan_id, n, 0.75) if n >= 4 else None
    limit = int(q3 + 1.5 * (q3 - q1)) if q1 is not None and q3 is not None else None
    high = (
        con.scalar(
            sa.select(sa.func.count())
            .select_from(rows)
            .where(rows.c.scan_id == scan_id, units > limit)
        )
        if limit is not None
        else 0
    )
    group = [rows.c.supplier_hash, rows.c.category_hash, rows.c.day]
    duplicate = _groups(con, scan_id, [*group, units], rows.c.day != "", sa.func.count() > 1)
    invoice = vendor_invoice = (0, 0)
    if job["invoice_column"]:
        # Keep the raw identifier count separate from supplier matches.
        invoice = _groups(
            con, scan_id, [rows.c.invoice_hash], rows.c.invoice_hash != "", sa.func.count() > 1
        )
        vendor_invoice = _groups(
            con,
            scan_id,
            [rows.c.supplier_hash, rows.c.invoice_hash],
            rows.c.invoice_hash != "",
            sa.func.count() > 1,
        )
    split = _groups(
        con,
        scan_id,
        group,
        sa.and_(rows.c.day != "", units > 0),
        sa.and_(
            sa.func.count() >= 3,
            sa.func.max(units) * 100 <= sa.func.min(units) * 115,
            sa.func.sum(units) >= max(0, (q3 or 0) * 2),
        ),
    )
    return {
        "analysis_type": "disk_backed_pattern_screening",
        "coverage": "full_source_rule_based_screening_not_fraud_determination",
        "metrics": {
            "rows_scanned": job["scanned"],
            "valid_amount_rows": n,
            "invalid_amount_rows": job["invalid"],
            "total_amount_source_units": round(job["sum_units"] / 10000, 4),
        },
        "signals": {
            "unusually_high_amount_transactions": high,
            "repeated_transaction_pattern_groups": duplicate[0],
            "transactions_in_repeated_patterns": duplicate[1],
            "repeated_invoice_identifier_groups": invoice[0],
            "repeated_supplier_invoice_groups": vendor_invoice[0],
            "transactions_in_repeated_supplier_invoice_groups": vendor_invoice[1],
            "transactions_in_repeated_invoice_groups": invoice[1],
            "possible_split_pattern_groups": split[0],
            "transactions_in_split_patterns": split[1],
        },
        "thresholds": {
            "amount_iqr_upper_source_units": round(limit / 10000, 4) if limit is not None else None
        },
        "invoice_identifier_available": bool(job["invoice_column"]),
        "verification": "Exact fixed-point amount total and row count reconciled with the checkpoint ledger.",  # noqa: E501
        "limitations": [
            "Flags are potential patterns, not evidence of fraud or policy violation.",
            "Repeated supplier/category/day/amount values do not prove duplicate invoices.",
            "The split-purchase signal is heuristic and requires manual investigation.",
            "Without a true invoice field, invoice duplication is not assessed.",
            "Only the supported read-only CSV screening rules were executed; no AI model was called.",  # noqa: E501
        ],
        "hugging_face_requests": 0,
    }


def _spool_bytes(con: sa.Connection) -> int:
    if con.dialect.name == "postgresql":
        return int(con.scalar(sa.text("SELECT pg_total_relation_size('risk_rows')")))
    return (
        con.exec_driver_sql("PRAGMA page_count").scalar_one()
        * con.exec_driver_sql("PRAGMA page_size").scalar_one()
    )


def _run_job(engine: sa.Engine, job: dict, stop: Callable[[], bool]):
    scan_id = job["id"]
    path = Path(job["source_path"])
    if not path.is_file() or _fingerprint(path) != job["source_signature"]:
        raise ScalingError("Source data changed or disappeared. Create a new scan.")
    max_rows = _integer_setting("AEAI_RISK_MAX_ROWS", 2_000_000, 1, 10_000_000)
    max_seconds = _integer_setting("AEAI_RISK_MAX_SECONDS", 1800, 10, 86400)
    max_db_mib = _integer_setting("AEAI_RISK_MAX_DB_MIB", 1024, 10, 16384)
    started = time.monotonic()
    processed = int(job["scanned"])
    valid = int(job["valid"])
    invalid = int(job["invalid"])
    total = int(job["sum_units"])
    batch = []
    lease = sa.and_(
        scans.c.id == scan_id,
        scans.c.worker_id == job["worker_id"],
        scans.c.status.in_(("running", "cancel_requested")),
    )

    def checkpoint(interrupt=False):
        with write(engine) as con:
            status = con.scalar(sa.select(scans.c.status).where(lease).with_for_update())
            if status is None:
                raise ScalingError("Worker lease was lost. Partial progress is preserved.")
            if batch:
                con.execute(rows.insert(), batch)
                batch.clear()
            if _spool_bytes(con) > max_db_mib * 1024 * 1024:
                raise ScalingError("Risk screening spool reached its storage limit.")
            next_status = (
                "cancelled"
                if status == "cancel_requested"
                else "interrupted"
                if interrupt
                else "running"
            )
            con.execute(
                scans.update()
                .where(lease)
                .values(
                    scanned=processed,
                    valid=valid,
                    invalid=invalid,
                    sum_units=total,
                    bytes_read=min(job["size_bytes"], stream.buffer.tell()),
                    invoice_column=int("invoice_id" in roles),
                    updated_at=_now(),
                    status=next_status,
                    worker_id=job["worker_id"] if next_status == "running" else None,
                )
            )
            return next_status == "running"

    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames or []
        fields = [f.strip() for f in headers]
        if not fields or any(not f for f in fields) or len(set(fields)) != len(fields):
            raise ScalingError("CSV headers contain duplicates or missing values.")
        roles = _resolve_columns(fields)
        if not {"supplier", "category", "amount"}.issubset(roles):
            raise ScalingError("Risk screening requires supplier, category and amount columns.")
        raw = dict(zip(fields, headers, strict=True))
        columns = {role: raw[field] for role, field in roles.items()}
        currency = SingleCurrency(roles["amount"], "currency" in roles, ScalingError)

        def amount_field(row):
            value = row.get(columns["amount"])
            currency.add(value, row.get(columns["currency"]) if "currency" in columns else None)
            return value

        # Re-read the currency markers in the checkpointed prefix, too.
        for _ in range(processed):
            previous = next(reader, None)
            if previous is None:
                raise ScalingError("Saved checkpoint extends beyond the CSV. Cannot resume.")
            amount_field(previous)
        for row in reader:
            if stop() or (processed % CHECKPOINT == 0 and time.monotonic() - started > max_seconds):
                checkpoint(interrupt=True)
                return
            processed += 1
            if processed > max_rows:
                raise ScalingError("Maximum risk scan rows reached. Partial progress retained.")
            amount = _amount_units(amount_field(row))
            if amount is None:
                invalid += 1
            else:
                valid += 1
                total += amount
                supplier = str(row.get(columns["supplier"]) or "")
                entity = str(row.get(columns["entity"]) or "") if "entity" in columns else ""
                category = str(row.get(columns["category"]) or "")
                day = str(row.get(columns["date"]) or "").strip()[:10] if "date" in roles else ""
                inv = (
                    str(row.get(columns["invoice_id"]) or "").strip()
                    if "invoice_id" in roles
                    else ""
                )
                batch.append(
                    dict(
                        scan_id=scan_id,
                        ordinal=processed,
                        supplier_hash=_hash(supplier, scan_id + "\x00" + entity),
                        category_hash=_hash(category, scan_id),
                        day=day,
                        invoice_hash=_hash(inv, scan_id) if inv else "",
                        amount_units=amount,
                    )
                )
            if processed % CHECKPOINT == 0 and not checkpoint():
                return
        if not checkpoint():
            return
    if _fingerprint(path) != job["source_signature"]:
        raise ScalingError("Source changed during screening. Result not published.")
    with write(engine) as con:
        current = con.execute(sa.select(scans).where(lease).with_for_update()).mappings().first()
        if current is None:
            return
        if current["status"] == "cancel_requested":
            con.execute(
                scans.update()
                .where(lease)
                .values(status="cancelled", worker_id=None, updated_at=_now())
            )
            return
        result = _finalize(con, dict(current))
        result["currency"] = currency.code or None
        con.execute(
            scans.update()
            .where(lease)
            .values(
                status="completed",
                worker_id=None,
                result=json.dumps(result),
                error=None,
                bytes_read=scans.c.size_bytes,
                updated_at=_now(),
            )
        )


def process_next(
    *,
    db_path: Path | None = None,
    worker_id: str | None = None,
    stop: Callable[[], bool] = lambda: False,
) -> str | None:
    engine = _engine(db_path)
    # A restarted process can reuse a worker name or PID. Lease identity must be unique per claim.
    lease = f"{worker_id or 'risk-worker'}-{uuid.uuid4().hex}"
    job = _claim(engine, lease)
    if not job:
        return None
    try:
        _run_job(engine, job, stop)
    except (
        ScalingError,
        sa.exc.SQLAlchemyError,
        OSError,
        csv.Error,
        OverflowError,
        ValueError,
    ) as exc:
        error = (
            str(exc)[:300]
            if isinstance(exc, ScalingError)
            else "Screening failed. Check worker logs."
        )
        with write(engine) as con:
            con.execute(
                scans.update()
                .where(scans.c.id == job["id"], scans.c.worker_id == lease)
                .values(
                    status=sa.case(
                        (scans.c.status == "cancel_requested", "cancelled"), else_="failed"
                    ),
                    worker_id=None,
                    error=error,
                    updated_at=_now(),
                )
            )
    return job["id"]
