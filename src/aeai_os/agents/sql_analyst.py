"""Governed Text-to-SQL & DuckDB Analytical Studio over any completed run dataset.

Combines:
1. `sqlglot` AST security gate (single read-only SELECT/WITH over virtual relation
   `dataset`, zero DDL/DML/PRAGMA/ATTACH/COPY/external file or system functions,
   clamped LIMIT <= 100).
2. Out-of-core DuckDB execution over CSV, TSV, Parquet, JSONL, XLSX, cloud
   snapshots, and warehouse datasets.
3. Optional LLM Text-to-SQL generation + evidence-grounded commentary, plus
   direct governed SQL execution when `sql` is supplied explicitly.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp

from aeai_os.connectors import ConnectorRegistry
from aeai_os.connectors.explorer import ConnectorExplorer
from aeai_os.data import (
    WarehouseDatasetAdapter,
    dataset_reference_from_metadata,
    default_warehouse_registry,
    open_dataset_duckdb,
    open_sandboxed_duckdb_from_rows,
)
from aeai_os.data.duckdb_engine import SUPPORTED_TABULAR_EXTENSIONS, quote_ident
from aeai_os.llm.budget import (
    BudgetPolicy,
    UsageTracker,
    iter_with_usage_tracker,
    llm_usage_scope,
)
from aeai_os.llm.gateway import LLMError, StructuredLLMGateway
from aeai_os.security.redaction import redact_value

MAX_RESULT_ROWS = 100

FORBIDDEN_FUNCTIONS = {
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_ndjson",
    "read_ndjson_auto",
    "read_ndjson_objects",
    "read_json_objects",
    "read_text",
    "read_blob",
    "parquet_scan",
    "parquet_metadata",
    "parquet_schema",
    "parquet_kv_metadata",
    "csv_sniffer",
    "sniff_csv",
    "glob",
    "sqlite_scan",
    "sqlite_attach",
    "postgres_scan",
    "postgres_attach",
    "mysql_scan",
    "mysql_attach",
    "iceberg_scan",
    "delta_scan",
    "getenv",
    "current_setting",
    "duckdb_settings",
    "duckdb_databases",
    "duckdb_tables",
    "duckdb_columns",
    "duckdb_views",
    "duckdb_extensions",
    "duckdb_secrets",
    "duckdb_memory",
    "duckdb_temporary_files",
    "pragma_database_list",
    "pragma_table_info",
    "pragma_version",
    "http_get",
}

FORBIDDEN_AST_TYPES = tuple(
    node_type
    for name in (
        "Insert",
        "Update",
        "Delete",
        "Drop",
        "Create",
        "Alter",
        "Command",
        "Pragma",
        "Copy",
        "Set",
        "Use",
        "LoadData",
        "Transaction",
        "Commit",
        "Rollback",
        "Attach",
        "Detach",
        "Install",
        "Merge",
        "Grant",
        "Revoke",
    )
    if (node_type := getattr(exp, name, None)) is not None
)

SQL_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "sql": {"type": "string"},
        "chart_kind": {"type": "string", "enum": ["bar", "line", "area", "table"]},
        "chart_title": {"type": "string"},
        "label_column": {"type": ["string", "null"]},
        "value_column": {"type": ["string", "null"]},
        "rationale": {"type": "string"},
    },
    "required": [
        "sql",
        "chart_kind",
        "chart_title",
        "label_column",
        "value_column",
        "rationale",
    ],
}

SQL_COMMENTARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "answer": {"type": "string"},
        "limitations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer", "limitations"],
}


class GovernedSqlValidationError(ValueError):
    """Raised when a candidate SQL query violates read-only AST governance."""


class SqlAnalystRequest(BaseModel):
    question: str = Field(default="", max_length=600)
    sql: str | None = Field(default=None, max_length=4000)
    chart_kind: Literal["bar", "line", "area", "table"] | None = None
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)


class SqlChartPoint(BaseModel):
    label: str
    value: float


class SqlAnalystResponse(BaseModel):
    id: str
    mode: Literal["nl_to_sql", "direct_sql"]
    question: str
    sql: str
    rationale: str
    answer: str
    chart_kind: Literal["bar", "line", "area", "table"]
    chart_title: str
    columns: list[str]
    rows: list[dict[str, Any]]
    points: list[SqlChartPoint]
    row_count_returned: int
    dataset_row_count: int
    execution_ms: float
    engine: str
    limitations: list[str]
    model: str | None = None
    estimated_cost_usd: float = 0.0
    model_calls: int = 0
    created_at: str


def validate_governed_sql(
    raw_sql: str,
    *,
    allowed_table: str = "dataset",
    max_limit: int = MAX_RESULT_ROWS,
) -> str:
    """Parse and rewrite SQL via `sqlglot` so only a single read-only SELECT on `dataset` runs."""
    if not isinstance(raw_sql, str) or not raw_sql.strip():
        raise GovernedSqlValidationError("SQL query cannot be empty.")
    cleaned = raw_sql.strip().rstrip(";").strip()
    if ";" in cleaned:
        raise GovernedSqlValidationError("Multiple SQL statements are prohibited.")
    try:
        statements = sqlglot.parse(cleaned, read="duckdb")
    except sqlglot.errors.ParseError as exc:
        raise GovernedSqlValidationError(f"Invalid DuckDB SQL syntax: {exc}") from exc

    if len(statements) != 1 or statements[0] is None:
        raise GovernedSqlValidationError("Expected exactly one read-only SELECT query.")

    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union)):
        raise GovernedSqlValidationError(
            "Only read-only SELECT or WITH ... SELECT queries are allowed."
        )

    for node in tree.walk():
        if FORBIDDEN_AST_TYPES and isinstance(node, FORBIDDEN_AST_TYPES):
            raise GovernedSqlValidationError(
                f"Disallowed SQL operation in governed query: {type(node).__name__}."
            )
        if isinstance(node, exp.Anonymous):
            fn_name = str(node.name or "").strip().lower()
            if fn_name in FORBIDDEN_FUNCTIONS or fn_name.startswith(
                ("read_", "duckdb_", "pragma_", "sqlite_", "postgres_", "mysql_")
            ):
                raise GovernedSqlValidationError(
                    f"Function '{fn_name}' is blocked by the data governance policy."
                )
        elif isinstance(node, exp.Func):
            fn_name = str(node.sql_name() or "").strip().lower()
            raw_fn = str(getattr(node, "name", "") or "").strip().lower()
            for candidate in (fn_name, raw_fn):
                if candidate in FORBIDDEN_FUNCTIONS or candidate.startswith(
                    ("read_", "duckdb_", "pragma_", "sqlite_", "postgres_", "mysql_")
                ):
                    raise GovernedSqlValidationError(
                        f"Function '{candidate}' is blocked by the data governance policy."
                    )

    cte_names = {
        str(cte.alias_or_name).strip().lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias_or_name
    }
    allowed_relations = {allowed_table.lower(), *cte_names}

    for table in tree.find_all(exp.Table):
        if table.catalog or table.db:
            raise GovernedSqlValidationError(
                "Cross-schema or external catalog references are prohibited."
            )
        t_name = str(table.name or "").strip().lower()
        if not t_name or t_name not in allowed_relations:
            raise GovernedSqlValidationError(
                f"Query may only reference the authorized table '{allowed_table}' "
                f"(found '{table.name}')."
            )

    # Clamp or inject top-level LIMIT <= max_limit
    clamped_limit = max(1, min(int(max_limit), MAX_RESULT_ROWS))
    existing_limit = tree.args.get("limit")
    if isinstance(existing_limit, exp.Limit) and existing_limit.expression is not None:
        try:
            requested = int(str(existing_limit.expression.name))
            target_limit = max(1, min(requested, clamped_limit))
        except ValueError:
            target_limit = clamped_limit
        tree.set("limit", exp.Limit(expression=exp.Literal.number(target_limit)))
    else:
        tree = tree.limit(clamped_limit)

    return tree.sql(dialect="duckdb")


def _open_authorized_run_duckdb(
    *,
    dataset_uri: str,
    dataset_metadata: dict[str, Any],
    organization_id: str,
    artifact_root: Path,
    connector_registry: ConnectorRegistry | None = None,
) -> tuple[Any, list[str], str]:
    """Open an authorized DuckDB connection (`dataset` relation) for local or warehouse runs."""
    reference = dataset_reference_from_metadata(dataset_uri, dataset_metadata)
    if reference.kind == "warehouse" and reference.warehouse is not None:
        installation_id = str(dataset_metadata.get("installation_id") or "").strip()
        if installation_id and connector_registry is not None:
            installation = connector_registry.get_installation(installation_id, organization_id)
            connector = ConnectorExplorer(connector_registry).warehouse_connector(installation)
        else:
            connector = default_warehouse_registry().connector_for_reference(reference.warehouse)
        adapter = WarehouseDatasetAdapter(connector, reference.warehouse, row_limit=50_000)
        cols = adapter.columns()
        conn = open_sandboxed_duckdb_from_rows(cols, adapter.rows())
        return conn, cols, f"duckdb_over_{reference.warehouse.normalized_source}"

    path = Path(
        dataset_uri[len("file://") :] if dataset_uri.startswith("file://") else dataset_uri
    ).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValueError("Dataset file is unavailable for governed SQL execution.")
    if path.suffix.lower() not in SUPPORTED_TABULAR_EXTENSIONS:
        raise ValueError(f"Unsupported dataset format for SQL Studio: {path.suffix}")
    resolved = path.resolve()
    project = Path.cwd().resolve()
    allowed_roots = [
        (project / "examples").resolve(),
        (project / "data" / organization_id).resolve(),
        artifact_root.resolve(),
    ]
    if not any(resolved.is_relative_to(root) for root in allowed_roots):
        raise ValueError("Dataset path is outside authorized workspace storage.")
    conn, cols = open_dataset_duckdb(resolved, lock_external_access=False)
    return conn, cols, "duckdb_out_of_core"


def _schema_prompt_context(conn: Any, fieldnames: list[str]) -> dict[str, Any]:
    """Build a compact, PII-free schema descriptor for LLM Text-to-SQL generation."""
    total_row = conn.execute("SELECT COUNT(*) FROM dataset").fetchone()
    row_count = int(total_row[0] or 0) if total_row else 0
    described = {
        str(r[0]): str(r[1]) for r in conn.execute("DESCRIBE SELECT * FROM dataset").fetchall()
    }
    columns_info: list[dict[str, Any]] = []
    for col in fieldnames[:40]:
        ident = quote_ident(col)
        col_type = described.get(col, "VARCHAR")
        entry: dict[str, Any] = {"name": col, "duckdb_type": col_type}
        lowered = col.lower()
        # Only expose sample category labels for non-ID/non-PII dimension columns
        is_sensitive_or_id = any(
            tok in lowered
            for tok in ("id", "email", "phone", "ssn", "token", "secret", "name_full", "address")
        )
        if not is_sensitive_or_id:
            uniq_row = conn.execute(
                f"SELECT COUNT(DISTINCT {ident}) FROM dataset WHERE {ident} IS NOT NULL"
            ).fetchone()
            uniq_cnt = int(uniq_row[0] or 0) if uniq_row else 0
            entry["distinct_count"] = uniq_cnt
            if 1 <= uniq_cnt <= 25:
                vals = conn.execute(
                    f"SELECT DISTINCT TRIM(CAST({ident} AS VARCHAR)) FROM dataset "
                    f"WHERE {ident} IS NOT NULL LIMIT 12"
                ).fetchall()
                entry["sample_categories"] = [str(v[0])[:60] for v in vals if v[0]]
        columns_info.append(entry)
    return {
        "table": "dataset",
        "row_count": row_count,
        "columns": columns_info,
        "sql_notes": (
            "All CSV/TSV columns may be stored as VARCHAR; wrap monetary or numeric columns with "
            "TRY_CAST(REGEXP_REPLACE(TRIM(CAST(col AS VARCHAR)), '[,$£€¥₹]', '', 'g') AS DOUBLE) "
            "before SUM/AVG/MIN/MAX."
        ),
    }


def _extract_chart_points(
    rows: list[dict[str, Any]],
    columns: list[str],
    label_column: str | None,
    value_column: str | None,
) -> list[dict[str, Any]]:
    if not rows or not columns:
        return []
    l_col = label_column if label_column in columns else columns[0]
    v_col = value_column if value_column in columns else None
    if v_col is None:
        for candidate in columns:
            if candidate == l_col:
                continue
            if any(_to_finite_float(r.get(candidate)) is not None for r in rows[:10]):
                v_col = candidate
                break
    if v_col is None:
        return []
    points: list[dict[str, Any]] = []
    for row in rows[:25]:
        num = _to_finite_float(row.get(v_col))
        if num is None:
            continue
        label = str(row.get(l_col) if row.get(l_col) is not None else "<null>")[:80]
        points.append({"label": label, "value": round(num, 4)})
    return points


def _to_finite_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    text = str(value).strip().replace(",", "")
    for sym in ("$", "£", "€", "¥", "₹"):
        text = text.replace(sym, "")
    try:
        parsed = float(text)
        return parsed if math.isfinite(parsed) else None
    except ValueError:
        return None


def execute_governed_sql_analysis(
    *,
    question: str,
    explicit_sql: str | None,
    preferred_chart_kind: Literal["bar", "line", "area", "table"] | None,
    dataset_uri: str,
    dataset_metadata: dict[str, Any],
    organization_id: str,
    artifact_root: Path,
    gateway: StructuredLLMGateway | None,
    settings: Any,
    query_id: str,
    connector_registry: ConnectorRegistry | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run either Direct Governed SQL or LLM Text-to-SQL with AST verification on DuckDB."""
    conn, fieldnames, engine_name = _open_authorized_run_duckdb(
        dataset_uri=dataset_uri,
        dataset_metadata=dataset_metadata,
        organization_id=organization_id,
        artifact_root=artifact_root,
        connector_registry=connector_registry,
    )
    try:
        total_row = conn.execute("SELECT COUNT(*) FROM dataset").fetchone()
        dataset_row_count = int(total_row[0] or 0) if total_row else 0

        if explicit_sql and explicit_sql.strip():
            governed_sql = validate_governed_sql(explicit_sql)
            t0 = time.perf_counter()
            cursor = conn.execute(governed_sql)
            exec_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            out_cols = [str(d[0]) for d in (cursor.description or [])]
            fetched = cursor.fetchall()
            raw_rows = [
                {
                    col: (
                        round(float(val), 4)
                        if isinstance(val, float) and math.isfinite(val)
                        else val
                        if isinstance(val, (int, str, bool)) or val is None
                        else str(val)
                    )
                    for col, val in zip(out_cols, rec, strict=False)
                }
                for rec in fetched
            ]
            safe_rows = redact_value(raw_rows)
            points = _extract_chart_points(safe_rows, out_cols, None, None)
            chosen_chart: Literal["bar", "line", "area", "table"] = (
                preferred_chart_kind
                if preferred_chart_kind is not None
                else ("bar" if points else "table")
            )
            return (
                {
                    "mode": "direct_sql",
                    "question": question.strip() or "Direct governed DuckDB SQL query",
                    "sql": governed_sql,
                    "rationale": "Operator-supplied SQL verified by sqlglot AST read-only gate.",
                    "answer": (
                        f"Executed governed DuckDB query across {dataset_row_count:,} source rows "
                        f"in {exec_ms} ms ({len(safe_rows)} result rows)."
                    ),
                    "chart_kind": chosen_chart,
                    "chart_title": question.strip() or "Governed DuckDB Query Result",
                    "columns": out_cols,
                    "rows": safe_rows,
                    "points": points,
                    "row_count_returned": len(safe_rows),
                    "dataset_row_count": dataset_row_count,
                    "execution_ms": exec_ms,
                    "engine": engine_name,
                    "limitations": [
                        "AST policy enforces single read-only SELECT against authorized dataset.",
                        f"Results are bounded to at most {MAX_RESULT_ROWS} rows and PII-redacted.",
                    ],
                },
                {"model_calls": 0, "estimated_cost_usd": 0.0},
            )

        if not question.strip():
            raise ValueError("Provide a natural-language question or an explicit SQL query.")
        if gateway is None:
            raise LLMError(
                "Natural-language Text-to-SQL requires an enabled LLM gateway, "
                "or switch to Direct SQL mode to execute governed DuckDB SQL offline."
            )

        schema_ctx = _schema_prompt_context(conn, fieldnames)
        policy = replace(BudgetPolicy.from_settings(settings), max_calls=2)
        with llm_usage_scope(query_id, policy) as usage:
            plan = gateway.generate(
                instructions=(
                    "You are an enterprise DuckDB SQL planner. Write ONE read-only DuckDB SELECT "
                    "query against table `dataset` to answer the user's analytical question. "
                    "Prefer aggregate GROUP BY queries with clear column aliases and ORDER BY. "
                    "Never use DDL, DML, PRAGMA, ATTACH, COPY, or file functions like read_csv. "
                    "If numeric columns are VARCHAR, clean currency/commas using "
                    "TRY_CAST(REGEXP_REPLACE(TRIM(CAST(col AS VARCHAR)), '[,$£€¥₹]', '', 'g') "
                    "AS DOUBLE). Set label_column and value_column to match your SELECT aliases "
                    "when chart_kind is bar, line, or area."
                ),
                input_text=json.dumps(
                    {"question": question.strip(), "schema": schema_ctx},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )[:12000],
                schema=SQL_PLAN_SCHEMA,
                schema_name="enterprise_governed_sql_plan",
                max_output_tokens=700,
            )
            governed_sql = validate_governed_sql(str(plan.get("sql") or ""))
            t0 = time.perf_counter()
            cursor = conn.execute(governed_sql)
            exec_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            out_cols = [str(d[0]) for d in (cursor.description or [])]
            fetched = cursor.fetchall()
            raw_rows = [
                {
                    col: (
                        round(float(val), 4)
                        if isinstance(val, float) and math.isfinite(val)
                        else val
                        if isinstance(val, (int, str, bool)) or val is None
                        else str(val)
                    )
                    for col, val in zip(out_cols, rec, strict=False)
                }
                for rec in fetched
            ]
            safe_rows = redact_value(raw_rows)
            points = _extract_chart_points(
                safe_rows,
                out_cols,
                plan.get("label_column"),
                plan.get("value_column"),
            )
            raw_chart_kind = preferred_chart_kind or plan.get("chart_kind") or "table"
            chart_kind: Literal["bar", "line", "area", "table"] = (
                raw_chart_kind if raw_chart_kind in {"bar", "line", "area"} and points else "table"
            )
            answer = (
                f"Executed AST-verified DuckDB query over {dataset_row_count:,} rows in "
                f"{exec_ms} ms and returned {len(safe_rows)} rows."
            )
            limitations = [
                "Query was validated by sqlglot AST read-only governance before execution.",
                f"Result set is capped at {MAX_RESULT_ROWS} rows with automatic PII redaction.",
            ]
            if getattr(settings, "analyst_commentary_enabled", True) and safe_rows:
                try:
                    commentary = gateway.generate(
                        instructions=(
                            "Summarize the verified SQL query result concisely for an enterprise "
                            "decision-maker. Cite only figures present in result_rows; do not "
                            "invent causes or extrapolate beyond the returned data."
                        ),
                        input_text=json.dumps(
                            {
                                "question": question.strip(),
                                "sql": governed_sql,
                                "result_rows": safe_rows[:25],
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )[:9000],
                        schema=SQL_COMMENTARY_SCHEMA,
                        schema_name="enterprise_sql_commentary",
                        max_output_tokens=500,
                    )
                    if isinstance(commentary.get("answer"), str) and commentary["answer"].strip():
                        answer = commentary["answer"].strip()
                    for note in commentary.get("limitations") or []:
                        if isinstance(note, str) and note.strip() and len(limitations) < 4:
                            limitations.append(note.strip()[:220])
                except (LLMError, ValueError, TypeError, KeyError):
                    limitations.append(
                        "LLM narrative unavailable; verified DuckDB query output remains exact."
                    )

            return (
                {
                    "mode": "nl_to_sql",
                    "question": question.strip(),
                    "sql": governed_sql,
                    "rationale": str(plan.get("rationale") or "")[:400],
                    "answer": answer,
                    "chart_kind": chart_kind,
                    "chart_title": str(plan.get("chart_title") or question.strip())[:140],
                    "columns": out_cols,
                    "rows": safe_rows,
                    "points": points,
                    "row_count_returned": len(safe_rows),
                    "dataset_row_count": dataset_row_count,
                    "execution_ms": exec_ms,
                    "engine": engine_name,
                    "limitations": limitations,
                },
                usage.snapshot(),
            )
    finally:
        conn.close()


def stream_governed_sql_analysis(
    *,
    question: str,
    explicit_sql: str | None,
    preferred_chart_kind: Literal["bar", "line", "area", "table"] | None,
    dataset_uri: str,
    dataset_metadata: dict[str, Any],
    organization_id: str,
    artifact_root: Path,
    gateway: Any | None,
    settings: Any,
    query_id: str,
    connector_registry: ConnectorRegistry | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield live SSE events (`stage`, `delta`, `result`) for Direct SQL and AI Text-to-SQL."""
    yield {
        "type": "stage",
        "stage": "inspecting_schema",
        "message": "Binding authorized dataset in DuckDB & inspecting schema…",
    }
    conn, fieldnames, engine_name = _open_authorized_run_duckdb(
        dataset_uri=dataset_uri,
        dataset_metadata=dataset_metadata,
        organization_id=organization_id,
        artifact_root=artifact_root,
        connector_registry=connector_registry,
    )
    try:
        total_row = conn.execute("SELECT COUNT(*) FROM dataset").fetchone()
        dataset_row_count = int(total_row[0] or 0) if total_row else 0

        if explicit_sql and explicit_sql.strip():
            yield {
                "type": "stage",
                "stage": "ast_governance_check",
                "message": "Validating query via sqlglot read-only AST gate…",
            }
            governed_sql = validate_governed_sql(explicit_sql)
            yield {"type": "delta", "text": governed_sql}
            yield {
                "type": "stage",
                "stage": "executing_duckdb",
                "message": f"Executing out-of-core DuckDB query over {dataset_row_count:,} rows…",
            }
            t0 = time.perf_counter()
            cursor = conn.execute(governed_sql)
            exec_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            out_cols = [str(d[0]) for d in (cursor.description or [])]
            fetched = cursor.fetchall()
            raw_rows = [
                {
                    col: (
                        round(float(val), 4)
                        if isinstance(val, float) and math.isfinite(val)
                        else val
                        if isinstance(val, (int, str, bool)) or val is None
                        else str(val)
                    )
                    for col, val in zip(out_cols, rec, strict=False)
                }
                for rec in fetched
            ]
            safe_rows = redact_value(raw_rows)
            points = _extract_chart_points(safe_rows, out_cols, None, None)
            chosen_chart: Literal["bar", "line", "area", "table"] = (
                preferred_chart_kind
                if preferred_chart_kind is not None
                else ("bar" if points else "table")
            )
            yield {
                "type": "result",
                "result": {
                    "mode": "direct_sql",
                    "question": question.strip() or "Direct governed DuckDB SQL query",
                    "sql": governed_sql,
                    "rationale": "Operator-supplied SQL verified by sqlglot AST read-only gate.",
                    "answer": (
                        f"Executed governed DuckDB query across {dataset_row_count:,} source rows "
                        f"in {exec_ms} ms ({len(safe_rows)} result rows)."
                    ),
                    "chart_kind": chosen_chart,
                    "chart_title": question.strip() or "Governed DuckDB Query Result",
                    "columns": out_cols,
                    "rows": safe_rows,
                    "points": points,
                    "row_count_returned": len(safe_rows),
                    "dataset_row_count": dataset_row_count,
                    "execution_ms": exec_ms,
                    "engine": engine_name,
                    "limitations": [
                        "AST policy enforces single read-only SELECT against authorized dataset.",
                        f"Results are bounded to at most {MAX_RESULT_ROWS} rows and PII-redacted.",
                    ],
                },
                "usage": {"model_calls": 0, "estimated_cost_usd": 0.0},
            }
            return

        if not question.strip():
            raise ValueError("Provide a natural-language question or an explicit SQL query.")
        if gateway is None:
            raise LLMError(
                "Natural-language Text-to-SQL requires an enabled LLM gateway, "
                "or switch to Direct SQL mode to execute governed DuckDB SQL offline."
            )

        schema_ctx = _schema_prompt_context(conn, fieldnames)
        policy = replace(BudgetPolicy.from_settings(settings), max_calls=2)
        usage = UsageTracker(run_id=query_id, policy=policy)
        yield {
            "type": "stage",
            "stage": "synthesizing_sql",
            "message": (
                f"Synthesizing DuckDB SQL via "
                f"{getattr(gateway, 'provider', 'llm')}:{gateway.model}…"
            ),
        }
        plan_instructions = (
            "You are an enterprise DuckDB SQL planner. Write ONE read-only DuckDB SELECT "
            "query against table `dataset` to answer the user's analytical question. "
            "Prefer aggregate GROUP BY queries with clear column aliases and ORDER BY. "
            "Never use DDL, DML, PRAGMA, ATTACH, COPY, or file functions like read_csv. "
            "If numeric columns are VARCHAR, clean currency/commas using "
            "TRY_CAST(REGEXP_REPLACE(TRIM(CAST(col AS VARCHAR)), '[,$£€¥₹]', '', 'g') "
            "AS DOUBLE). Set label_column and value_column to match your SELECT aliases "
            "when chart_kind is bar, line, or area."
        )
        plan_input = json.dumps(
            {"question": question.strip(), "schema": schema_ctx},
            ensure_ascii=False,
            separators=(",", ":"),
        )[:12000]
        stream_fn = getattr(gateway, "generate_stream", None)
        plan: dict[str, Any] | None = None
        if callable(stream_fn):
            raw_plan = stream_fn(
                instructions=plan_instructions,
                input_text=plan_input,
                schema=SQL_PLAN_SCHEMA,
                schema_name="enterprise_governed_sql_plan",
                max_output_tokens=700,
            )
            for pkt in iter_with_usage_tracker(iter(raw_plan), usage):
                if pkt.get("type") == "delta":
                    yield {"type": "delta", "text": pkt["text"]}
                elif pkt.get("type") == "result":
                    plan = pkt["data"]
        else:
            for pkt in iter_with_usage_tracker(
                iter(
                    [
                        gateway.generate(
                            instructions=plan_instructions,
                            input_text=plan_input,
                            schema=SQL_PLAN_SCHEMA,
                            schema_name="enterprise_governed_sql_plan",
                            max_output_tokens=700,
                        )
                    ]
                ),
                usage,
            ):
                plan = pkt

        if plan is None:
            raise LLMError("SQL planner stream finished without a valid query plan.")

        yield {
            "type": "stage",
            "stage": "ast_governance_check",
            "message": "Verifying generated SQL against sqlglot read-only AST policy…",
        }
        governed_sql = validate_governed_sql(str(plan.get("sql") or ""))
        yield {
            "type": "stage",
            "stage": "executing_duckdb",
            "message": f"Running verified SQL on {dataset_row_count:,} rows in DuckDB…",
        }
        t0 = time.perf_counter()
        cursor = conn.execute(governed_sql)
        exec_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        out_cols = [str(d[0]) for d in (cursor.description or [])]
        fetched = cursor.fetchall()
        raw_rows = [
            {
                col: (
                    round(float(val), 4)
                    if isinstance(val, float) and math.isfinite(val)
                    else val
                    if isinstance(val, (int, str, bool)) or val is None
                    else str(val)
                )
                for col, val in zip(out_cols, rec, strict=False)
            }
            for rec in fetched
        ]
        safe_rows = redact_value(raw_rows)
        points = _extract_chart_points(
            safe_rows,
            out_cols,
            plan.get("label_column"),
            plan.get("value_column"),
        )
        raw_chart_kind = preferred_chart_kind or plan.get("chart_kind") or "table"
        chart_kind: Literal["bar", "line", "area", "table"] = (
            raw_chart_kind if raw_chart_kind in {"bar", "line", "area"} and points else "table"
        )
        answer = (
            f"Executed AST-verified DuckDB query over {dataset_row_count:,} rows in "
            f"{exec_ms} ms and returned {len(safe_rows)} rows."
        )
        limitations = [
            "Query was validated by sqlglot AST read-only governance before execution.",
            f"Result set is capped at {MAX_RESULT_ROWS} rows with automatic PII redaction.",
        ]
        if getattr(settings, "analyst_commentary_enabled", True) and safe_rows:
            yield {
                "type": "stage",
                "stage": "commentary",
                "message": "Synthesizing grounded analytical summary…",
            }
            try:
                comm_instructions = (
                    "Summarize the verified SQL query result concisely for an enterprise "
                    "decision-maker. Cite only figures present in result_rows; do not "
                    "invent causes or extrapolate beyond the returned data."
                )
                comm_input = json.dumps(
                    {
                        "question": question.strip(),
                        "sql": governed_sql,
                        "result_rows": safe_rows[:25],
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )[:9000]
                commentary = None
                if callable(stream_fn):
                    raw_comm = stream_fn(
                        instructions=comm_instructions,
                        input_text=comm_input,
                        schema=SQL_COMMENTARY_SCHEMA,
                        schema_name="enterprise_sql_commentary",
                        max_output_tokens=500,
                    )
                    for pkt in iter_with_usage_tracker(iter(raw_comm), usage):
                        if pkt.get("type") == "delta":
                            yield {"type": "delta", "text": pkt["text"]}
                        elif pkt.get("type") == "result":
                            commentary = pkt["data"]
                else:
                    for pkt in iter_with_usage_tracker(
                        iter(
                            [
                                gateway.generate(
                                    instructions=comm_instructions,
                                    input_text=comm_input,
                                    schema=SQL_COMMENTARY_SCHEMA,
                                    schema_name="enterprise_sql_commentary",
                                    max_output_tokens=500,
                                )
                            ]
                        ),
                        usage,
                    ):
                        commentary = pkt
                if isinstance(commentary, dict) and str(commentary.get("answer") or "").strip():
                    answer = str(commentary["answer"]).strip()
                for note in (commentary or {}).get("limitations") or []:
                    if isinstance(note, str) and note.strip() and len(limitations) < 4:
                        limitations.append(note.strip()[:220])
            except (LLMError, ValueError, TypeError, KeyError):
                limitations.append(
                    "LLM narrative unavailable; verified DuckDB query output remains exact."
                )

        yield {
            "type": "result",
            "result": {
                "mode": "nl_to_sql",
                "question": question.strip(),
                "sql": governed_sql,
                "rationale": str(plan.get("rationale") or "")[:400],
                "answer": answer,
                "chart_kind": chart_kind,
                "chart_title": str(plan.get("chart_title") or question.strip())[:140],
                "columns": out_cols,
                "rows": safe_rows,
                "points": points,
                "row_count_returned": len(safe_rows),
                "dataset_row_count": dataset_row_count,
                "execution_ms": exec_ms,
                "engine": engine_name,
                "limitations": limitations,
            },
            "usage": usage.snapshot(),
        }
    finally:
        conn.close()
