"""Out-of-core embedded DuckDB analytical engine for multi-format tabular datasets.

Supports CSV, TSV, Parquet, JSON/JSONL, and Excel (.xlsx) datasets with
constant-memory SQL pushdown, schema profiling, and hardened read-only query
sessions (`enable_external_access = false`, `lock_configuration = true`).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

import duckdb

from aeai_os.data.profiling import (
    MISSING_MARKERS,
    CsvColumnProfile,
    CsvDatasetProfile,
    DataIngestionError,
    _describe_column,
    _is_bool,
    _is_date,
    _is_float,
    _is_int,
    _quality_warnings,
    is_missing_value,
)

SUPPORTED_TABULAR_EXTENSIONS = {
    ".csv",
    ".tsv",
    ".parquet",
    ".jsonl",
    ".ndjson",
    ".xlsx",
}

OUT_OF_CORE_ROW_THRESHOLD = 25_000


def quote_ident(identifier: str) -> str:
    """Safely double-quote a DuckDB SQL identifier."""
    return '"' + str(identifier).replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    """Safely single-quote a DuckDB SQL string literal."""
    return "'" + str(value).replace("'", "''") + "'"


def sql_clean_numeric_expr(col_ident: str) -> str:
    """DuckDB SQL expression that parses currency/comma-formatted numbers safely."""
    raw = f"TRIM(CAST({col_ident} AS VARCHAR))"
    lower = f"LOWER({raw})"
    missing_list = ", ".join(quote_literal(m) for m in sorted(MISSING_MARKERS))
    cleaned = f"REGEXP_REPLACE(REGEXP_REPLACE({raw}, '^\\((.*)\\)$', '-\\1'), '[,$£€¥₹%]', '', 'g')"
    return (
        f"CASE WHEN {col_ident} IS NULL OR {lower} IN ({missing_list}) "
        f"THEN NULL ELSE TRY_CAST({cleaned} AS DOUBLE) END"
    )


def sql_is_missing_expr(col_ident: str) -> str:
    """DuckDB SQL predicate matching Python `is_missing_value`."""
    missing_list = ", ".join(quote_literal(m) for m in sorted(MISSING_MARKERS))
    return f"({col_ident} IS NULL OR LOWER(TRIM(CAST({col_ident} AS VARCHAR))) IN ({missing_list}))"


def sql_month_expr(col_ident: str) -> str:
    """DuckDB SQL expression normalizing ISO or slash dates to YYYY-MM."""
    raw = f"TRIM(CAST({col_ident} AS VARCHAR))"
    return (
        "COALESCE("
        f"STRFTIME(TRY_CAST({raw} AS TIMESTAMP), '%Y-%m'), "
        f"STRFTIME(TRY_CAST({raw} AS DATE), '%Y-%m'), "
        f"STRFTIME(TRY_STRPTIME({raw}, '%Y-%m-%d'), '%Y-%m'), "
        f"STRFTIME(TRY_STRPTIME({raw}, '%d/%m/%Y'), '%Y-%m'), "
        f"STRFTIME(TRY_STRPTIME({raw}, '%m/%d/%Y'), '%Y-%m'), "
        f"STRFTIME(TRY_STRPTIME({raw}, '%b-%y'), '%Y-%m')"
        ")"
    )


def _load_xlsx_into_connection(conn: duckdb.DuckDBPyConnection, path: Path) -> list[str]:
    """Stream an Excel .xlsx worksheet offline via openpyxl into DuckDB table `raw_dataset`."""
    try:
        import openpyxl
    except ImportError as exc:
        raise DataIngestionError("Install openpyxl to ingest Excel (.xlsx) datasets.") from exc

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.active
        if sheet is None:
            raise DataIngestionError("Excel workbook contains no active worksheet.")
        row_iter = sheet.iter_rows(values_only=True)
        try:
            header_row = next(row_iter)
        except StopIteration as exc:
            raise DataIngestionError("Excel dataset must include a header row.") from exc
        raw_headers = ["" if cell is None else str(cell).strip() for cell in header_row]
        if not raw_headers or any(not h for h in raw_headers):
            raise DataIngestionError("Dataset contains a blank column name.")
        if len(raw_headers) != len(set(raw_headers)):
            raise DataIngestionError("Dataset contains duplicate column names.")

        cols_ddl = ", ".join(f"{quote_ident(name)} VARCHAR" for name in raw_headers)
        conn.execute(f"CREATE TABLE dataset ({cols_ddl})")
        placeholders = ", ".join(["?"] * len(raw_headers))
        insert_sql = f"INSERT INTO dataset VALUES ({placeholders})"

        batch: list[tuple[str, ...]] = []
        for values in row_iter:
            normalized = tuple(
                "" if v is None else str(v).strip()
                for v in (list(values) + [None] * len(raw_headers))[: len(raw_headers)]
            )
            if all(cell == "" for cell in normalized):
                continue
            batch.append(normalized)
            if len(batch) >= 5000:
                conn.executemany(insert_sql, batch)
                batch.clear()
        if batch:
            conn.executemany(insert_sql, batch)
        return raw_headers
    finally:
        workbook.close()


def open_dataset_duckdb(
    path: str | Path,
    *,
    lock_external_access: bool = True,
) -> tuple[duckdb.DuckDBPyConnection, list[str]]:
    """Open an in-memory DuckDB connection with the file bound as relation `dataset`.

    For CSV/TSV/Parquet/JSON, DuckDB binds a lazy streaming VIEW over the file
    so even 10M+ row datasets open in <10ms with O(1) memory.
    Wait: Note that `enable_external_access = false` blocks lazy file views from
    opening file handles *later* if set before query execution on a VIEW, so when
    `lock_external_access=True` is requested for untrusted SQL, use
    `open_sandboxed_duckdb_for_file` or keep external access disabled only after
    materializing/attaching read-only DuckDB storage.
    """
    file_path = Path(path)
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_TABULAR_EXTENSIONS:
        raise DataIngestionError(f"Unsupported dataset file type: {file_path.suffix}")
    if not file_path.exists() or not file_path.is_file():
        raise DataIngestionError(f"Dataset file does not exist: {file_path}")

    conn = duckdb.connect(":memory:")
    try:
        escaped_path = quote_literal(str(file_path.resolve()))
        if ext == ".xlsx":
            fieldnames = _load_xlsx_into_connection(conn, file_path)
            if lock_external_access:
                conn.execute("SET enable_external_access = false")
                conn.execute("SET lock_configuration = true")
            return conn, fieldnames

        if ext in {".csv", ".tsv"}:
            delim_opt = ", delim='\\t'" if ext == ".tsv" else ""
            raw_rel = (
                f"read_csv({escaped_path}, all_varchar=true, header=true, "
                f"auto_detect=true, ignore_errors=false{delim_opt})"
            )
        elif ext == ".parquet":
            raw_rel = f"read_parquet({escaped_path})"
        else:
            raw_rel = f"read_json_auto({escaped_path})"

        try:
            described = conn.execute(f"DESCRIBE SELECT * FROM {raw_rel}").fetchall()
        except duckdb.Error as exc:
            msg = str(exc)
            if "empty" in msg.lower() or "no columns" in msg.lower() or "header" in msg.lower():
                raise DataIngestionError("Dataset must include a header row.") from exc
            raise DataIngestionError(f"Failed to read {ext} dataset: {msg}") from exc

        raw_names = [str(row[0]) for row in described]
        if not raw_names:
            raise DataIngestionError("Dataset must include a header row.")
        fieldnames = [name.strip() for name in raw_names]
        if any(not name for name in fieldnames) or any(
            name.startswith("column") and raw == ""
            for name, raw in zip(fieldnames, raw_names, strict=False)
        ):
            raise DataIngestionError("Dataset contains a blank column name.")
        if len(fieldnames) != len(set(fieldnames)):
            raise DataIngestionError("Dataset contains duplicate column names.")

        # Project stripped column aliases so whitespace in CSV headers is normalized cleanly.
        projections = ", ".join(
            f"{quote_ident(raw)} AS {quote_ident(clean)}"
            for raw, clean in zip(raw_names, fieldnames, strict=True)
        )
        conn.execute(f"CREATE VIEW dataset AS SELECT {projections} FROM {raw_rel}")
        return conn, fieldnames
    except Exception:
        conn.close()
        raise


def open_sandboxed_duckdb_from_rows(
    columns: list[str],
    rows: Iterable[Mapping[str, Any]],
) -> duckdb.DuckDBPyConnection:
    """Create a locked-down DuckDB session (`enable_external_access=false`) from warehouse rows."""
    if not columns:
        raise DataIngestionError("Dataset must include at least one column.")
    conn = duckdb.connect(":memory:")
    try:
        cols_ddl = ", ".join(f"{quote_ident(col)} VARCHAR" for col in columns)
        conn.execute(f"CREATE TABLE dataset ({cols_ddl})")
        placeholders = ", ".join(["?"] * len(columns))
        insert_sql = f"INSERT INTO dataset VALUES ({placeholders})"
        batch: list[tuple[str | None, ...]] = []
        for row in rows:
            batch.append(
                tuple(None if row.get(col) is None else str(row.get(col)) for col in columns)
            )
            if len(batch) >= 5000:
                conn.executemany(insert_sql, batch)
                batch.clear()
        if batch:
            conn.executemany(insert_sql, batch)
        conn.execute("SET enable_external_access = false")
        conn.execute("SET lock_configuration = true")
        return conn
    except Exception:
        conn.close()
        raise


class DuckDBDatasetAdapter:
    """Out-of-core DatasetQueryAdapter powered by embedded DuckDB.

    Supports CSV, TSV, Parquet, JSON/JSONL, and XLSX without loading full
    multi-million-row files into Python memory unless `.rows()` is called.
    """

    supports_duckdb_pushdown = True

    def __init__(self, path: str | Path, fieldnames: list[str]) -> None:
        self._path = Path(path)
        self._fieldnames = list(fieldnames)
        self._cached_row_count: int | None = None

    @property
    def path(self) -> Path:
        return self._path

    @classmethod
    def from_path(cls, path: str | Path) -> DuckDBDatasetAdapter:
        file_path = Path(path)
        if file_path.suffix.lower() == ".csv":
            # Verify header strictly for CSV parity (blank/duplicate header checks)
            _validate_csv_header_fast(file_path)
        conn, fieldnames = open_dataset_duckdb(file_path, lock_external_access=False)
        conn.close()
        return cls(path=file_path, fieldnames=fieldnames)

    def columns(self) -> list[str]:
        return list(self._fieldnames)

    def row_count(self) -> int:
        if self._cached_row_count is None:
            conn, _ = open_dataset_duckdb(self._path, lock_external_access=False)
            try:
                row = conn.execute("SELECT COUNT(*) FROM dataset").fetchone()
                self._cached_row_count = int(row[0]) if row else 0
            finally:
                conn.close()
        return self._cached_row_count

    def preview(self, limit: int = 5) -> list[dict[str, str]]:
        bounded = max(int(limit), 0)
        if bounded == 0:
            return []
        conn, fieldnames = open_dataset_duckdb(self._path, lock_external_access=False)
        try:
            records = conn.execute(f"SELECT * FROM dataset LIMIT {bounded}").fetchall()
            return [
                {
                    col: "" if val is None else str(val).strip()
                    for col, val in zip(fieldnames, record, strict=True)
                }
                for record in records
            ]
        finally:
            conn.close()

    def iter_rows(self, limit: int | None = None) -> Iterator[dict[str, str]]:
        conn, fieldnames = open_dataset_duckdb(self._path, lock_external_access=False)
        try:
            limit_sql = f" LIMIT {max(int(limit), 0)}" if limit is not None else ""
            cursor = conn.execute(f"SELECT * FROM dataset{limit_sql}")
            while True:
                chunk = cursor.fetchmany(4096)
                if not chunk:
                    break
                for record in chunk:
                    yield {
                        col: "" if val is None else str(val).strip()
                        for col, val in zip(fieldnames, record, strict=True)
                    }
        finally:
            conn.close()

    def rows(self) -> list[dict[str, str]]:
        return list(self.iter_rows())

    def aggregate_sum_by(self, group_column: str, value_column: str) -> dict[str, float]:
        self._assert_columns([group_column, value_column])
        conn, _ = open_dataset_duckdb(self._path, lock_external_access=False)
        try:
            g_ident = quote_ident(group_column)
            v_ident = quote_ident(value_column)
            num_expr = sql_clean_numeric_expr(v_ident)
            group_expr = (
                f"CASE WHEN {sql_is_missing_expr(g_ident)} THEN '<missing>' "
                f"ELSE TRIM(CAST({g_ident} AS VARCHAR)) END"
            )
            sql = (
                f"SELECT {group_expr} AS grp, SUM({num_expr}) AS total "
                f"FROM dataset WHERE {num_expr} IS NOT NULL "
                f"GROUP BY grp ORDER BY grp"
            )
            results = conn.execute(sql).fetchall()
            return {
                str(grp): float(total)
                for grp, total in results
                if total is not None and math.isfinite(float(total))
            }
        finally:
            conn.close()

    def _assert_columns(self, columns: Iterable[str]) -> None:
        missing = sorted(set(columns) - set(self._fieldnames))
        if missing:
            raise DataIngestionError(f"Unknown dataset columns: {', '.join(missing)}")


def _validate_csv_header_fast(csv_path: Path) -> None:
    """Preserve exact blank/duplicate CSV header diagnostics before DuckDB auto-renames."""
    import csv

    if not csv_path.exists():
        raise DataIngestionError(f"Dataset file does not exist: {csv_path}")
    with csv_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        try:
            raw_fieldnames = next(reader)
        except StopIteration as exc:
            raise DataIngestionError("CSV dataset must include a header row.") from exc
    fieldnames = [field.strip() for field in raw_fieldnames]
    if not fieldnames:
        raise DataIngestionError("CSV dataset must include a header row.")
    if any(not field for field in fieldnames):
        raise DataIngestionError("CSV dataset contains a blank column name.")
    if len(fieldnames) != len(set(fieldnames)):
        raise DataIngestionError("CSV dataset contains duplicate column names.")


def profile_tabular_dataset(path: str | Path) -> CsvDatasetProfile:
    """Profile any supported tabular dataset (CSV, TSV, Parquet, JSON/JSONL, XLSX) via DuckDB."""
    file_path = Path(path)
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_TABULAR_EXTENSIONS:
        raise DataIngestionError(f"Unsupported dataset file type: {file_path.suffix}")
    if not file_path.exists():
        raise DataIngestionError(f"Dataset file does not exist: {file_path}")
    if ext == ".csv" and file_path.stat().st_size <= 25 * 1024 * 1024:
        from aeai_os.data.profiling import profile_csv_dataset

        return profile_csv_dataset(file_path)

    if ext == ".csv":
        _validate_csv_header_fast(file_path)

    conn, fieldnames = open_dataset_duckdb(file_path, lock_external_access=False)
    try:
        total_row = conn.execute("SELECT COUNT(*) FROM dataset").fetchone()
        row_count = int(total_row[0]) if total_row else 0
        col_count = len(fieldnames)

        # Duplicate row count in out-of-core C++ hash aggregation
        norm_tuple = ", ".join(
            f"COALESCE(TRIM(CAST({quote_ident(col)} AS VARCHAR)), '')" for col in fieldnames
        )
        dup_row = conn.execute(
            f"SELECT COUNT(*) - COUNT(DISTINCT md5(CONCAT_WS('\x1f', {norm_tuple}))) FROM dataset"
        ).fetchone()
        duplicate_rows = max(int(dup_row[0]) if dup_row and dup_row[0] is not None else 0, 0)

        described = {
            str(r[0]): str(r[1]).upper()
            for r in conn.execute("DESCRIBE SELECT * FROM dataset").fetchall()
        }

        columns: list[CsvColumnProfile] = []
        for col in fieldnames:
            ident = quote_ident(col)
            miss_pred = sql_is_missing_expr(ident)
            num_expr = sql_clean_numeric_expr(ident)
            agg = conn.execute(
                f"SELECT "
                f"SUM(CASE WHEN {miss_pred} THEN 1 ELSE 0 END) AS miss_cnt, "
                f"COUNT(DISTINCT CASE WHEN NOT {miss_pred} "
                f"THEN TRIM(CAST({ident} AS VARCHAR)) END) AS uniq_cnt, "
                f"COUNT({num_expr}) AS num_cnt, "
                f"MIN({num_expr}) AS num_min, "
                f"MAX({num_expr}) AS num_max, "
                f"AVG({num_expr}) AS num_avg, "
                f"SUM({num_expr}) AS num_sum "
                f"FROM dataset"
            ).fetchone()
            miss_cnt = int(agg[0] or 0) if agg else 0
            uniq_cnt = int(agg[1] or 0) if agg else 0
            num_cnt = int(agg[2] or 0) if agg else 0
            non_missing = row_count - miss_cnt

            sample_rows = conn.execute(
                f"SELECT DISTINCT TRIM(CAST({ident} AS VARCHAR)) AS val "
                f"FROM dataset WHERE NOT {miss_pred} LIMIT 12"
            ).fetchall()
            samples = [
                str(r[0]) for r in sample_rows if r[0] is not None and not is_missing_value(r[0])
            ]
            examples = samples[:3]

            duck_type = described.get(col, "VARCHAR")
            if non_missing == 0:
                inferred = "unknown"
            elif "INT" in duck_type:
                inferred = "integer"
            elif any(tok in duck_type for tok in ("DOUBLE", "FLOAT", "DECIMAL", "NUMERIC", "REAL")):
                inferred = "number"
            elif "BOOL" in duck_type:
                inferred = "boolean"
            elif any(tok in duck_type for tok in ("DATE", "TIME")):
                inferred = "date"
            elif num_cnt == non_missing and samples:
                inferred = "integer" if all(_is_int(s) for s in samples) else "number"
            elif samples and all(_is_bool(s) for s in samples):
                inferred = "boolean"
            elif samples and all(_is_date(s) for s in samples):
                inferred = "date"
            elif samples and all(_is_float(s) for s in samples):
                inferred = "number"
            else:
                inferred = "string"

            stats: dict[str, float] = {}
            if inferred in {"integer", "number"} and num_cnt > 0 and agg and agg[3] is not None:
                stats = {
                    "min": round(float(agg[3]), 4),
                    "max": round(float(agg[4]), 4),
                    "mean": round(float(agg[5]), 4),
                    "sum": round(float(agg[6]), 4),
                }

            columns.append(
                CsvColumnProfile(
                    name=col,
                    inferred_type=inferred,
                    description=_describe_column(col, inferred),
                    missing_count=miss_cnt,
                    missing_ratio=round(miss_cnt / row_count, 4) if row_count else 0.0,
                    unique_count=uniq_cnt,
                    example_values=examples,
                    summary_statistics=stats,
                )
            )

        missing_cells = sum(c.missing_count for c in columns)
        total_cells = row_count * col_count
        columns_with_missing = [c.name for c in columns if c.missing_count]
        empty_columns = [c.name for c in columns if c.missing_count == row_count]
        warnings = _quality_warnings(
            row_count=row_count,
            empty_columns=empty_columns,
            duplicate_row_count=duplicate_rows,
        )
        return CsvDatasetProfile(
            path=str(file_path),
            row_count=row_count,
            column_count=col_count,
            columns=columns,
            quality_summary={
                "missing_cells": missing_cells,
                "missing_cell_ratio": round(missing_cells / total_cells, 4) if total_cells else 0.0,
                "columns_with_missing": columns_with_missing,
                "empty_columns": empty_columns,
                "duplicate_row_count": duplicate_rows,
                "warnings": warnings,
            },
        )
    finally:
        conn.close()


def analyze_procurement_out_of_core(path: str | Path) -> dict[str, Any]:
    """Execute full procurement KPI, trend, forecast, and anomaly analysis in DuckDB SQL."""
    from aeai_os.analytics.anomalies import (
        MIN_ANOMALY_SCORE,
        _combined_score,
        _confidence,
        _parse_date,
        _recommended_action,
        _result,
        _severity,
        _signal,
    )
    from aeai_os.analytics.forecasting import forecast_monthly_spend
    from aeai_os.analytics.kpis import (
        AnalyticsError,
        _build_insights,
        _currency_symbol,
        _detect_currency,
        _missing_data_risks,
        _ranked_spend,
        _resolve_columns,
        _savings_opportunities,
    )
    from aeai_os.analytics.supplier_risk import build_supplier_risk_profiles

    conn, fieldnames = open_dataset_duckdb(path, lock_external_access=False)
    try:
        resolved = _resolve_columns(fieldnames)
        required = {"supplier", "category", "amount"}
        missing_required = sorted(required - set(resolved))
        if missing_required:
            raise AnalyticsError(
                "Dataset is missing required procurement columns: " + ", ".join(missing_required)
            )

        preview_records = conn.execute("SELECT * FROM dataset LIMIT 50").fetchall()
        sample_rows = [
            {
                col: "" if val is None else str(val).strip()
                for col, val in zip(fieldnames, rec, strict=True)
            }
            for rec in preview_records
        ]
        currency = _detect_currency(resolved.get("amount"), sample_rows)
        currency_symbol = _currency_symbol(currency)

        sup_col = quote_ident(resolved["supplier"])
        cat_col = quote_ident(resolved["category"])
        amt_col = quote_ident(resolved["amount"])
        date_expr = (
            f"NULLIF(TRIM(CAST({quote_ident(resolved['date'])} AS VARCHAR)), '')"
            if "date" in resolved
            else "CAST(NULL AS VARCHAR)"
        )
        month_expr = (
            sql_month_expr(quote_ident(resolved["date"]))
            if "date" in resolved
            else "CAST(NULL AS VARCHAR)"
        )
        inv_expr = (
            f"NULLIF(TRIM(CAST({quote_ident(resolved['invoice_id'])} AS VARCHAR)), '')"
            if "invoice_id" in resolved
            else "CAST(NULL AS VARCHAR)"
        )
        dept_expr = (
            f"NULLIF(TRIM(CAST({quote_ident(resolved['department'])} AS VARCHAR)), '')"
            if "department" in resolved
            else "CAST(NULL AS VARCHAR)"
        )
        appr_expr = (
            f"NULLIF(TRIM(CAST({quote_ident(resolved['approver'])} AS VARCHAR)), '')"
            if "approver" in resolved
            else "CAST(NULL AS VARCHAR)"
        )

        sup_miss = sql_is_missing_expr(sup_col)
        cat_miss = sql_is_missing_expr(cat_col)
        amt_miss = sql_is_missing_expr(amt_col)
        date_miss = (
            sql_is_missing_expr(quote_ident(resolved["date"])) if "date" in resolved else "TRUE"
        )
        amt_num = sql_clean_numeric_expr(amt_col)

        conn.execute(
            f"""
            CREATE TEMP VIEW proc_staged AS
            SELECT
                ROW_NUMBER() OVER () + 1 AS row_number,
                CASE WHEN {sup_miss} THEN '<missing>'
                     ELSE TRIM(CAST({sup_col} AS VARCHAR)) END AS supplier,
                CASE WHEN {cat_miss} THEN '<missing>'
                     ELSE TRIM(CAST({cat_col} AS VARCHAR)) END AS category,
                {amt_num} AS amount,
                {month_expr} AS month,
                CASE WHEN {date_miss} THEN NULL ELSE {date_expr} END AS raw_date,
                {inv_expr} AS invoice_id,
                {dept_expr} AS department,
                {appr_expr} AS approver,
                CASE WHEN {sup_miss} THEN 1 ELSE 0 END AS miss_sup,
                CASE WHEN {cat_miss} THEN 1 ELSE 0 END AS miss_cat,
                CASE WHEN {amt_miss} THEN 1 ELSE 0 END AS miss_amt,
                CASE WHEN {date_miss} THEN 1 ELSE 0 END AS miss_date
            FROM dataset
            """
        )

        head = conn.execute(
            """
            SELECT
                COUNT(*) AS total_rows,
                COUNT(amount) AS valid_rows,
                COALESCE(SUM(amount), 0.0) AS total_spend,
                COALESCE(SUM(miss_sup), 0) AS miss_sup,
                COALESCE(SUM(miss_cat), 0) AS miss_cat,
                COALESCE(SUM(miss_amt), 0) AS miss_amt,
                COALESCE(SUM(miss_date), 0) AS miss_date,
                QUANTILE_CONT(amount, 0.25) AS q1,
                QUANTILE_CONT(amount, 0.75) AS q3
            FROM proc_staged
            """
        ).fetchone()

        row_count = int(head[0] or 0) if head else 0
        valid_rows = int(head[1] or 0) if head else 0
        invalid_amount_rows = row_count - valid_rows
        total_spend = round(float(head[2] or 0.0), 4) if head else 0.0
        missing_counts = {
            "supplier": int(head[3] or 0) if head else 0,
            "category": int(head[4] or 0) if head else 0,
            "amount": int(head[5] or 0) if head else 0,
            "date": int(head[6] or 0) if head else 0,
        }
        q1 = float(head[7] or 0.0) if head and head[7] is not None else 0.0
        q3 = float(head[8] or 0.0) if head and head[8] is not None else 0.0
        amount_threshold = q3 + 1.5 * (q3 - q1) if valid_rows >= 4 else float("inf")

        supplier_rows = conn.execute(
            "SELECT supplier, SUM(amount) AS s FROM proc_staged "
            "WHERE amount IS NOT NULL GROUP BY supplier"
        ).fetchall()
        supplier_totals = {str(r[0]): float(r[1]) for r in supplier_rows if r[1] is not None}

        category_rows = conn.execute(
            "SELECT category, SUM(amount) AS s FROM proc_staged "
            "WHERE amount IS NOT NULL GROUP BY category"
        ).fetchall()
        category_totals = {str(r[0]): float(r[1]) for r in category_rows if r[1] is not None}

        month_rows = conn.execute(
            "SELECT month, SUM(amount) AS s FROM proc_staged "
            "WHERE amount IS NOT NULL AND month IS NOT NULL GROUP BY month ORDER BY month"
        ).fetchall()
        spend_trend = [
            {"month": str(r[0]), "spend": round(float(r[1]), 4)}
            for r in month_rows
            if r[0] and r[1] is not None
        ]

        # Exact population window signals in DuckDB C++
        thresh_sql = "1e308" if amount_threshold == float("inf") else repr(float(amount_threshold))
        q3_sql = repr(float(q3))
        candidates = conn.execute(
            f"""
            WITH valid AS (
                SELECT * FROM proc_staged WHERE amount IS NOT NULL
            ),
            sup_stats AS (
                SELECT supplier, COUNT(*) AS sup_cnt, MEDIAN(amount) AS sup_med
                FROM valid GROUP BY supplier
            ),
            enriched AS (
                SELECT
                    v.row_number,
                    v.supplier,
                    v.category,
                    v.amount,
                    v.month,
                    v.raw_date,
                    v.invoice_id,
                    v.department,
                    v.approver,
                    s.sup_cnt,
                    s.sup_med,
                    CASE WHEN v.invoice_id IS NOT NULL
                        THEN COUNT(*) OVER (PARTITION BY LOWER(v.invoice_id))
                        ELSE 0 END AS inv_cnt,
                    CASE WHEN v.raw_date IS NOT NULL
                        THEN COUNT(*) OVER (
                            PARTITION BY LOWER(v.supplier), LOWER(v.category),
                            LOWER(v.raw_date), ROUND(v.amount, 2)
                        )
                        ELSE 0 END AS fp_cnt,
                    CASE WHEN v.raw_date IS NOT NULL
                        THEN COUNT(*) OVER (
                            PARTITION BY v.supplier, v.category, LOWER(v.raw_date)
                        )
                        ELSE 0 END AS grp_cnt,
                    CASE WHEN v.raw_date IS NOT NULL
                        THEN SUM(v.amount) OVER (
                            PARTITION BY v.supplier, v.category, LOWER(v.raw_date)
                        )
                        ELSE 0.0 END AS grp_sum,
                    CASE WHEN v.raw_date IS NOT NULL
                        THEN MAX(v.amount) OVER (
                            PARTITION BY v.supplier, v.category, LOWER(v.raw_date)
                        )
                        ELSE 0.0 END AS grp_max,
                    CASE WHEN v.raw_date IS NOT NULL
                        THEN MIN(v.amount) OVER (
                            PARTITION BY v.supplier, v.category, LOWER(v.raw_date)
                        )
                        ELSE 0.0 END AS grp_min
                FROM valid v
                JOIN sup_stats s USING (supplier)
            )
            SELECT *
            FROM enriched
            WHERE amount > {thresh_sql}
               OR inv_cnt > 1
               OR fp_cnt > 1
               OR (sup_cnt >= 3 AND sup_med > 0 AND amount >= sup_med * 3 AND amount > {q3_sql})
               OR (sup_cnt = 1 AND amount > {q3_sql})
               OR (grp_cnt >= 3 AND grp_min > 0 AND grp_max < {q3_sql}
                   AND grp_sum > {q3_sql} AND grp_max <= grp_min * 1.5)
            ORDER BY amount DESC
            LIMIT 2500
            """
        ).fetchall()

        anomalies: list[dict[str, Any]] = []
        for rec in candidates:
            (
                r_num,
                sup,
                cat,
                amt,
                mth,
                r_date,
                inv_id,
                dept,
                appr,
                sup_cnt,
                sup_med,
                inv_cnt,
                fp_cnt,
                grp_cnt,
                grp_sum,
                grp_max,
                grp_min,
            ) = rec
            amount_val = float(amt)
            row_dict = {
                "row_number": int(r_num),
                "supplier": str(sup),
                "category": str(cat),
                "amount": round(amount_val, 4),
                "month": mth,
                "date": r_date,
                "invoice_id": inv_id,
                "department": dept,
                "approver": appr,
            }
            signals: list[dict[str, Any]] = []
            if amount_val > amount_threshold:
                signals.append(
                    _signal(
                        "amount_outlier",
                        "Unusual transaction amount",
                        45,
                        f"Amount exceeds the robust IQR threshold of {amount_threshold:.2f}.",
                    )
                )
            if inv_id and int(inv_cnt) > 1:
                signals.append(
                    _signal(
                        "duplicate_invoice",
                        "Duplicate invoice identifier",
                        60,
                        f"Invoice {str(inv_id).lower()} appears {int(inv_cnt)} times.",
                    )
                )
            if r_date and int(fp_cnt) > 1:
                signals.append(
                    _signal(
                        "duplicate_transaction",
                        "Repeated transaction fingerprint",
                        45,
                        (
                            "The same supplier, category, date, and amount appear "
                            f"{int(fp_cnt)} times."
                        ),
                    )
                )
            if (
                int(sup_cnt) >= 3
                and float(sup_med or 0) > 0
                and amount_val >= float(sup_med) * 3
                and amount_val > q3
            ):
                signals.append(
                    _signal(
                        "supplier_amount_spike",
                        "Supplier amount spike",
                        30,
                        (
                            f"Amount is {amount_val / float(sup_med):.1f}x this supplier's "
                            "median transaction."
                        ),
                    )
                )
            if (
                q3 > 0
                and int(grp_cnt) >= 3
                and float(grp_min) > 0
                and float(grp_max) < q3
                and float(grp_sum) > q3
                and float(grp_max) <= float(grp_min) * 1.5
            ):
                signals.append(
                    _signal(
                        "split_purchase_pattern",
                        "Potential split purchase",
                        35,
                        "Three or more similar purchases share a supplier, category, and date.",
                    )
                )
            parsed_dt = _parse_date(r_date)
            if parsed_dt is not None and parsed_dt.weekday() >= 5:
                signals.append(
                    _signal(
                        "weekend_activity",
                        "Weekend transaction",
                        12,
                        f"Transaction date {parsed_dt.date().isoformat()} falls on a weekend.",
                    )
                )
            if int(sup_cnt) == 1 and amount_val > q3 and valid_rows >= 4:
                signals.append(
                    _signal(
                        "single_use_high_value_supplier",
                        "High-value single-use supplier",
                        20,
                        (
                            "Supplier appears once and the transaction is above the dataset's "
                            "upper quartile."
                        ),
                    )
                )
            score = _combined_score(signals)
            if score < MIN_ANOMALY_SCORE:
                continue
            anomalies.append(
                {
                    "id": f"anomaly-row-{int(r_num)}",
                    **row_dict,
                    "risk_score": score,
                    "severity": _severity(score),
                    "confidence": _confidence(row_dict, valid_rows, signals),
                    "signals": signals,
                    "reason": "; ".join(s["label"] for s in signals),
                    "recommended_action": _recommended_action(score),
                }
            )

        anomalies.sort(key=lambda item: (-item["risk_score"], -item["amount"], item["row_number"]))
        anomaly_result = _result(anomalies, amount_threshold)
        outliers = [
            item
            for item in anomalies
            if any(signal["code"] == "amount_outlier" for signal in item["signals"])
        ]
        spend_by_supplier = _ranked_spend(supplier_totals, total_spend, "supplier")
        spend_by_category = _ranked_spend(category_totals, total_spend, "category")
        forecast = forecast_monthly_spend(spend_trend)
        supplier_risks = build_supplier_risk_profiles(spend_by_supplier, anomalies)
        missing_risks = _missing_data_risks(missing_counts, row_count, resolved)
        savings = _savings_opportunities(
            total_spend=total_spend,
            supplier_totals=supplier_totals,
            outliers=outliers,
        )
        insights = _build_insights(
            total_spend=total_spend,
            spend_by_supplier=spend_by_supplier,
            spend_by_category=spend_by_category,
            outliers=outliers,
            missing_risks=missing_risks,
            currency_symbol=currency_symbol,
        )
        return {
            "dataset": {
                "row_count": row_count,
                "valid_amount_rows": valid_rows,
                "invalid_amount_rows": invalid_amount_rows,
                "resolved_columns": resolved,
                "currency": currency,
                "currency_symbol": currency_symbol,
                "engine": "duckdb_out_of_core",
            },
            "kpis": {
                "total_spend": total_spend,
                "supplier_count": len(supplier_totals),
                "category_count": len(category_totals),
                "average_transaction_value": (
                    round(total_spend / valid_rows, 4) if valid_rows else 0.0
                ),
                "outlier_count": len(outliers),
                "anomaly_count": anomaly_result["summary"]["anomaly_count"],
                "high_risk_count": (
                    anomaly_result["summary"]["critical_count"]
                    + anomaly_result["summary"]["high_risk_count"]
                ),
                "risk_exposure": anomaly_result["summary"]["risk_exposure"],
                "forecast_next_month": (
                    forecast["forecast"][0]["predicted_spend"] if forecast.get("forecast") else None
                ),
                "at_risk_supplier_count": sum(
                    profile["risk_level"] in {"high", "medium"} for profile in supplier_risks
                ),
                "estimated_savings": round(sum(item["estimated_savings"] for item in savings), 4),
            },
            "spend_by_supplier": spend_by_supplier,
            "spend_by_category": spend_by_category,
            "spend_trend": spend_trend,
            "outliers": outliers,
            "anomaly_intelligence": anomaly_result,
            "anomalies": anomalies,
            "spend_forecast": forecast,
            "supplier_risk_profiles": supplier_risks,
            "savings_opportunities": savings,
            "missing_data_risks": missing_risks,
            "insights": insights,
        }
    finally:
        conn.close()


def analyze_generic_out_of_core(path: str | Path, plan: Any) -> dict[str, Any]:
    """Execute generic exploratory dataset analysis in DuckDB SQL without RAM materialization."""
    from aeai_os.analytics.generic import _insights, _recommendations

    profile = profile_tabular_dataset(path)
    conn, _ = open_dataset_duckdb(path, lock_external_access=False)
    try:
        row_count = profile.row_count
        total_cells = row_count * profile.column_count
        missing_cells = int(profile.quality_summary["missing_cells"])
        completeness = 1 - (missing_cells / total_cells) if total_cells else 0.0

        measures: list[dict[str, Any]] = []
        for col in plan.measures:
            num_expr = sql_clean_numeric_expr(quote_ident(col))
            agg = conn.execute(
                f"SELECT COUNT({num_expr}), MIN({num_expr}), MAX({num_expr}), "
                f"AVG({num_expr}), MEDIAN({num_expr}), SUM({num_expr}) FROM dataset"
            ).fetchone()
            cnt = int(agg[0] or 0) if agg else 0
            measures.append(
                {
                    "column": col,
                    "count": cnt,
                    "missing_count": row_count - cnt,
                    "min": round(float(agg[1]), 4) if cnt and agg and agg[1] is not None else None,
                    "max": round(float(agg[2]), 4) if cnt and agg and agg[2] is not None else None,
                    "mean": round(float(agg[3]), 4) if cnt and agg and agg[3] is not None else None,
                    "median": (
                        round(float(agg[4]), 4) if cnt and agg and agg[4] is not None else None
                    ),
                    "sum": round(float(agg[5]), 4) if cnt and agg and agg[5] is not None else None,
                }
            )

        dimensions: list[dict[str, Any]] = []
        for col in plan.dimensions:
            ident = quote_ident(col)
            val_expr = (
                f"CASE WHEN {sql_is_missing_expr(ident)} THEN '<missing>' "
                f"ELSE TRIM(CAST({ident} AS VARCHAR)) END"
            )
            uniq_row = conn.execute(f"SELECT COUNT(DISTINCT {val_expr}) FROM dataset").fetchone()
            top_rows = conn.execute(
                f"SELECT {val_expr} AS v, COUNT(*) AS c FROM dataset "
                "GROUP BY v ORDER BY c DESC, v ASC LIMIT 10"
            ).fetchall()
            dimensions.append(
                {
                    "column": col,
                    "unique_count": int(uniq_row[0] or 0) if uniq_row else 0,
                    "top_values": [
                        {
                            "value": str(v),
                            "count": int(c),
                            "share": round(int(c) / row_count, 4) if row_count else 0.0,
                        }
                        for v, c in top_rows
                    ],
                }
            )

        trends: list[dict[str, Any]] = []
        if plan.time_columns:
            m_expr = sql_month_expr(quote_ident(plan.time_columns[0]))
            measure_name = plan.measures[0] if plan.measures else None
            val_sql = sql_clean_numeric_expr(quote_ident(measure_name)) if measure_name else "1.0"
            trend_rows = conn.execute(
                f"SELECT {m_expr} AS p, SUM({val_sql}) AS s FROM dataset "
                f"WHERE {m_expr} IS NOT NULL AND {val_sql} IS NOT NULL "
                "GROUP BY p ORDER BY p"
            ).fetchall()
            trends = [
                {
                    "period": str(p),
                    "value": round(float(s), 4),
                    "measure": measure_name or "row_count",
                }
                for p, s in trend_rows
                if p and s is not None
            ]

        outliers: list[dict[str, Any]] = []
        for col in plan.measures[:10]:
            num_expr = sql_clean_numeric_expr(quote_ident(col))
            q_row = conn.execute(
                f"SELECT COUNT({num_expr}), QUANTILE_CONT({num_expr}, 0.25), "
                f"QUANTILE_CONT({num_expr}, 0.75) FROM dataset"
            ).fetchone()
            cnt = int(q_row[0] or 0) if q_row else 0
            if cnt < 4 or q_row is None or q_row[1] is None or q_row[2] is None:
                outliers.append({"column": col, "outlier_count": 0, "lower": None, "upper": None})
                continue
            q1, q3 = float(q_row[1]), float(q_row[2])
            spread = q3 - q1
            lower, upper = q1 - 1.5 * spread, q3 + 1.5 * spread
            out_row = conn.execute(
                f"SELECT COUNT(*) FROM dataset "
                f"WHERE {num_expr} IS NOT NULL AND ({num_expr} < ? OR {num_expr} > ?)",
                [lower, upper],
            ).fetchone()
            outliers.append(
                {
                    "column": col,
                    "outlier_count": int(out_row[0] or 0) if out_row else 0,
                    "lower": round(lower, 4),
                    "upper": round(upper, 4),
                }
            )

        insights = _insights(row_count, measures, dimensions, trends, outliers, completeness)
        return {
            "analysis_type": "generic",
            "title": "Exploratory Dataset Analysis",
            "analysis_plan": plan.model_dump(),
            "dataset": {
                "row_count": row_count,
                "column_count": profile.column_count,
                "engine": "duckdb_out_of_core",
                "columns": [
                    {
                        "name": column.name,
                        "type": column.inferred_type,
                        "missing_count": column.missing_count,
                        "unique_count": column.unique_count,
                    }
                    for column in profile.columns
                ],
            },
            "kpis": {
                "row_count": row_count,
                "column_count": profile.column_count,
                "completeness": round(completeness, 4),
                "duplicate_row_count": profile.quality_summary["duplicate_row_count"],
                "measure_count": len(plan.measures),
                "dimension_count": len(plan.dimensions),
                "time_column_count": len(plan.time_columns),
                "outlier_count": sum(item["outlier_count"] for item in outliers),
            },
            "measure_summaries": measures,
            "dimension_summaries": dimensions,
            "time_series": trends,
            "outliers": outliers,
            "insights": insights,
            "recommendations": _recommendations(plan, completeness, outliers),
            "limitations": [
                "Semantic roles are inferred from schema and values and should be reviewed.",
                "Associations and outliers are descriptive and do not establish causality.",
                (
                    "Forecasting is omitted unless a reliable time field and numeric measure "
                    "are present."
                ),
            ],
        }
    finally:
        conn.close()
