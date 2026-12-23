"""Enterprise database and cloud warehouse connectors with SQL pushdown.

Implements governed read-only connectors for:
- DuckDB (`duckdb`)
- PostgreSQL / RDS / Supabase / Neon / Cloud SQL (`postgres`)
- MySQL / Aurora / Cloud SQL (`mysql`)
- Google BigQuery (`bigquery`)
- Databricks Lakehouse SQL (`databricks`)
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine

from aeai_os.data.warehouse import (
    ParameterSet,
    WarehouseColumn,
    WarehouseConfigurationError,
    WarehouseConnectorError,
    WarehouseDatasetReference,
    WarehouseQueryResult,
    _close_resource,
    _merge_parameters,
    _parameter_count,
    _parse_positive_int,
    _row_total,
    _select_query,
    _sql_identifier,
    _starts_with_sql_keyword,
)
from aeai_os.observability.tracing import start_span
from aeai_os.settings import get_env_secret

_LIMIT_PARAM = "_aeai_limit"
_SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


def _assert_readonly_statement(query: str, provider: str, *extra_keywords: str) -> str:
    if not query or not query.strip():
        raise WarehouseConnectorError(f"{provider} query cannot be empty.")
    statement = query.strip()
    normalized = statement.lower()
    allowed = ("select", "with", *extra_keywords)
    if ";" in normalized or not _starts_with_sql_keyword(normalized, *allowed):
        allowed_label = ", ".join(k.upper() for k in allowed)
        raise WarehouseConnectorError(
            f"{provider} query must be a single {allowed_label} statement."
        )
    return statement


def _assert_matching_source(reference: WarehouseDatasetReference, *expected: str) -> None:
    if reference.normalized_source not in set(expected):
        raise WarehouseConnectorError(
            f"{expected[0]} connector cannot query {reference.source} warehouse references."
        )


# ---------------------------------------------------------------------------
# 1. DuckDB Warehouse Connector
# ---------------------------------------------------------------------------


class DuckDBWarehouseConnector:
    source = "duckdb"

    def __init__(self, database_path: str | Path, row_limit: int = 50_000) -> None:
        if not str(database_path).strip():
            raise WarehouseConfigurationError(
                "DuckDB warehouse connector requires a database path."
            )
        self.database_path = Path(str(database_path).strip()).expanduser()
        self.row_limit = max(int(row_limit), 1)

    @classmethod
    def from_reference(cls, reference: WarehouseDatasetReference) -> DuckDBWarehouseConnector:
        if not reference.database_path:
            raise WarehouseConfigurationError(
                "DuckDB warehouse reference requires database_path metadata or a duckdb:// URI."
            )
        return cls(reference.database_path)

    def preview_rows(
        self, reference: WarehouseDatasetReference, limit: int = 10
    ) -> list[dict[str, Any]]:
        return self.fetch_rows(reference, limit=max(limit, 0))

    def fetch_rows(
        self, reference: WarehouseDatasetReference, limit: int | None = None
    ) -> list[dict[str, Any]]:
        effective_limit = min(self.row_limit if limit is None else max(limit, 0), self.row_limit)
        query = f"SELECT * FROM {self._source_sql(reference)} LIMIT {int(effective_limit)}"
        return self.execute_query(query, dict(reference.parameters) or None).rows

    def describe(self, reference: WarehouseDatasetReference) -> list[WarehouseColumn]:
        rows = self.execute_query(
            f"DESCRIBE SELECT * FROM {self._source_sql(reference)}",
            dict(reference.parameters) or None,
        ).rows
        return [
            WarehouseColumn(
                name=str(row.get("column_name") or row.get("name") or ""),
                data_type=str(row.get("column_type") or row.get("type") or "unknown"),
                nullable=str(row.get("null", "YES")).upper() != "NO",
            )
            for row in rows
            if row.get("column_name") or row.get("name")
        ]

    def aggregate_sum_by(
        self,
        reference: WarehouseDatasetReference,
        group_column: str,
        value_column: str,
        limit: int | None = None,
    ) -> dict[str, float]:
        g_sql = _sql_identifier(group_column, allow_dotted=False)
        v_sql = _sql_identifier(value_column, allow_dotted=False)
        limit_sql = f" LIMIT {int(max(limit, 0))}" if limit is not None else ""
        cleaned = (
            f"TRY_CAST(REGEXP_REPLACE(CAST({v_sql} AS VARCHAR), '[,$£€¥₹]', '', 'g') AS DOUBLE)"
        )
        query = (
            f"SELECT COALESCE(CAST({g_sql} AS VARCHAR), '<missing>') AS group_key, "
            f"SUM({cleaned}) AS total "
            f"FROM {self._source_sql(reference)} "
            f"WHERE {cleaned} IS NOT NULL "
            f"GROUP BY group_key ORDER BY group_key{limit_sql}"
        )
        rows = self.execute_query(query, dict(reference.parameters) or None).rows
        return {str(row["group_key"]): _row_total(row) for row in rows}

    def execute_query(self, query: str, parameters: ParameterSet = None) -> WarehouseQueryResult:
        statement = _assert_readonly_statement(query, "DuckDB", "describe", "show")
        with start_span(
            "connector.duckdb.query",
            {"connector.provider": "duckdb", "db.system": "duckdb"},
        ) as span:
            if not self.database_path.exists():
                span.set_attribute("error", True)
                raise WarehouseConnectorError(
                    f"DuckDB database does not exist: {self.database_path}"
                )
            conn = duckdb.connect(str(self.database_path), read_only=True)
            try:
                cursor = (
                    conn.execute(statement, parameters) if parameters else conn.execute(statement)
                )
                col_meta = cursor.description or []
                col_names = [str(col[0]) for col in col_meta]
                fetched = cursor.fetchall()
                rows = [dict(zip(col_names, record, strict=False)) for record in fetched]
                columns = [
                    WarehouseColumn(name=str(col[0]), data_type=str(col[1] or "unknown"))
                    for col in col_meta
                ]
                span.set_attribute("db.rows_returned", len(rows))
                return WarehouseQueryResult(rows=rows, columns=columns)
            except Exception as exc:
                span.set_attribute("error", True)
                raise WarehouseConnectorError(f"DuckDB query execution failed: {exc}") from exc
            finally:
                conn.close()

    def _source_sql(self, reference: WarehouseDatasetReference) -> str:
        _assert_matching_source(reference, "duckdb")
        if reference.table:
            return _sql_identifier(reference.qualified_table)
        return f"({_select_query(reference.query)}) AS warehouse_source"


# ---------------------------------------------------------------------------
# 2. PostgreSQL Warehouse Connector
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PostgresSettings:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    schema: str = "public"
    sslmode: str = "prefer"
    dsn: str | None = field(default=None, repr=False)
    connect_timeout_seconds: int = 15
    row_limit: int = 25_000

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PostgresSettings:
        values = os.environ if env is None else env
        dsn = get_env_secret("POSTGRES_DSN", env=values).strip() or None
        schema = values.get("POSTGRES_SCHEMA", "").strip() or "public"
        sslmode = values.get("POSTGRES_SSLMODE", "").strip() or "prefer"
        timeout = _parse_positive_int(values, "POSTGRES_CONNECT_TIMEOUT_SECONDS", 15)
        row_limit = _parse_positive_int(values, "POSTGRES_ROW_LIMIT", 25_000)
        if dsn:
            return cls(
                host="dsn",
                port=5432,
                database=values.get("POSTGRES_DATABASE", "").strip() or "postgres",
                user=values.get("POSTGRES_USER", "").strip() or "dsn",
                password="",
                schema=_sql_identifier(schema, allow_dotted=False),
                sslmode=sslmode,
                dsn=dsn,
                connect_timeout_seconds=timeout,
                row_limit=row_limit,
            )

        required = {
            "POSTGRES_HOST": values.get("POSTGRES_HOST", "").strip(),
            "POSTGRES_DATABASE": values.get("POSTGRES_DATABASE", "").strip(),
            "POSTGRES_USER": get_env_secret("POSTGRES_USER", env=values).strip(),
            "POSTGRES_PASSWORD": get_env_secret("POSTGRES_PASSWORD", env=values),
        }
        missing = [k for k, v in required.items() if not v]
        if missing:
            raise WarehouseConfigurationError(
                "Missing PostgreSQL connector configuration: " + ", ".join(missing)
            )
        port = _parse_positive_int(values, "POSTGRES_PORT", 5432)
        return cls(
            host=required["POSTGRES_HOST"],
            port=port,
            database=required["POSTGRES_DATABASE"],
            user=required["POSTGRES_USER"],
            password=required["POSTGRES_PASSWORD"],
            schema=_sql_identifier(schema, allow_dotted=False),
            sslmode=sslmode,
            connect_timeout_seconds=timeout,
            row_limit=row_limit,
        )

    def sqlalchemy_url(self) -> str | URL:
        if self.dsn:
            if self.dsn.startswith("postgres://"):
                return "postgresql+psycopg://" + self.dsn[len("postgres://") :]
            if self.dsn.startswith("postgresql://"):
                return "postgresql+psycopg://" + self.dsn[len("postgresql://") :]
            return self.dsn
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.database,
            query={"sslmode": self.sslmode},
        )


class PostgresWarehouseConnector:
    source = "postgres"

    def __init__(
        self,
        settings: PostgresSettings,
        engine_factory: Callable[..., Engine] | None = None,
    ) -> None:
        self.settings = settings
        self._engine_factory = engine_factory

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        engine_factory: Callable[..., Engine] | None = None,
    ) -> PostgresWarehouseConnector:
        return cls(PostgresSettings.from_env(env), engine_factory=engine_factory)

    def preview_rows(
        self, reference: WarehouseDatasetReference, limit: int = 10
    ) -> list[dict[str, Any]]:
        return self.fetch_rows(reference, limit=max(limit, 0))

    def fetch_rows(
        self, reference: WarehouseDatasetReference, limit: int | None = None
    ) -> list[dict[str, Any]]:
        effective_limit = min(
            self.settings.row_limit if limit is None else max(limit, 0),
            self.settings.row_limit,
        )
        params = _merge_parameters(reference.parameters, {_LIMIT_PARAM: effective_limit})
        query = f"SELECT * FROM {self._source_sql(reference)} LIMIT :{_LIMIT_PARAM}"
        return self.execute_query(query, params).rows

    def describe(self, reference: WarehouseDatasetReference) -> list[WarehouseColumn]:
        if reference.table:
            schema = reference.schema or self.settings.schema
            table = reference.table.split(".")[-1]
            rows = self.execute_query(
                "SELECT column_name, data_type, is_nullable "
                "FROM information_schema.columns "
                "WHERE table_schema = :schema AND table_name = :table "
                "ORDER BY ordinal_position",
                {"schema": schema, "table": table},
            ).rows
            if rows:
                return [
                    WarehouseColumn(
                        name=str(r["column_name"]),
                        data_type=str(r.get("data_type") or "unknown"),
                        nullable=str(r.get("is_nullable", "YES")).upper() == "YES",
                    )
                    for r in rows
                ]
        return self.execute_query(
            f"SELECT * FROM {self._source_sql(reference)} LIMIT 0",
            dict(reference.parameters) or None,
        ).columns

    def aggregate_sum_by(
        self,
        reference: WarehouseDatasetReference,
        group_column: str,
        value_column: str,
        limit: int | None = None,
    ) -> dict[str, float]:
        g_sql = _sql_identifier(group_column, allow_dotted=False)
        v_sql = _sql_identifier(value_column, allow_dotted=False)
        limit_clause = f" LIMIT :{_LIMIT_PARAM}" if limit is not None else ""
        params = (
            _merge_parameters(reference.parameters, {_LIMIT_PARAM: max(limit or 0, 0)})
            if limit is not None
            else dict(reference.parameters)
        )
        query = (
            f"SELECT COALESCE(CAST({g_sql} AS TEXT), '<missing>') AS group_key, "
            f"SUM(CAST({v_sql} AS DOUBLE PRECISION)) AS total "
            f"FROM {self._source_sql(reference)} "
            f"WHERE {v_sql} IS NOT NULL "
            f"GROUP BY {g_sql} ORDER BY group_key{limit_clause}"
        )
        rows = self.execute_query(query, params or None).rows
        return {str(r["group_key"]): _row_total(r) for r in rows}

    def execute_query(self, query: str, parameters: ParameterSet = None) -> WarehouseQueryResult:
        statement = _assert_readonly_statement(query, "PostgreSQL")
        with start_span(
            "connector.postgres.query",
            {
                "connector.provider": "postgresql",
                "db.system": "postgresql",
                "db.name": self.settings.database,
                "db.parameters.count": _parameter_count(parameters),
            },
        ) as span:
            engine = None
            try:
                if self._engine_factory is not None:
                    engine = self._engine_factory(self.settings)
                else:
                    engine = create_engine(
                        self.settings.sqlalchemy_url(),
                        connect_args={"connect_timeout": self.settings.connect_timeout_seconds},
                        pool_pre_ping=True,
                    )
                with engine.connect() as conn:
                    result = conn.execute(text(statement), dict(parameters or {}))
                    col_names = list(result.keys())
                    rows = [dict(row) for row in result.mappings().all()]
                    columns = [
                        WarehouseColumn(name=str(name), data_type="unknown") for name in col_names
                    ]
                    span.set_attribute("db.rows_returned", len(rows))
                    return WarehouseQueryResult(rows=rows, columns=columns)
            except WarehouseConnectorError:
                span.set_attribute("error", True)
                raise
            except Exception as exc:
                span.set_attribute("error", True)
                raise WarehouseConnectorError(f"PostgreSQL query execution failed: {exc}") from exc
            finally:
                if engine is not None and self._engine_factory is None:
                    engine.dispose()

    def _source_sql(self, reference: WarehouseDatasetReference) -> str:
        _assert_matching_source(reference, "postgres", "postgresql")
        if reference.table:
            if "." in reference.table:
                return _sql_identifier(reference.table)
            schema = reference.schema or self.settings.schema
            return _sql_identifier(f"{schema}.{reference.table}")
        return f"({_select_query(reference.query)}) AS warehouse_source"


# ---------------------------------------------------------------------------
# 3. MySQL Warehouse Connector
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MySQLSettings:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    dsn: str | None = field(default=None, repr=False)
    connect_timeout_seconds: int = 15
    row_limit: int = 25_000

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> MySQLSettings:
        values = os.environ if env is None else env
        dsn = get_env_secret("MYSQL_DSN", env=values).strip() or None
        timeout = _parse_positive_int(values, "MYSQL_CONNECT_TIMEOUT_SECONDS", 15)
        row_limit = _parse_positive_int(values, "MYSQL_ROW_LIMIT", 25_000)
        if dsn:
            return cls(
                host="dsn",
                port=3306,
                database=values.get("MYSQL_DATABASE", "").strip() or "mysql",
                user=values.get("MYSQL_USER", "").strip() or "dsn",
                password="",
                dsn=dsn,
                connect_timeout_seconds=timeout,
                row_limit=row_limit,
            )
        required = {
            "MYSQL_HOST": values.get("MYSQL_HOST", "").strip(),
            "MYSQL_DATABASE": values.get("MYSQL_DATABASE", "").strip(),
            "MYSQL_USER": get_env_secret("MYSQL_USER", env=values).strip(),
            "MYSQL_PASSWORD": get_env_secret("MYSQL_PASSWORD", env=values),
        }
        missing = [k for k, v in required.items() if not v]
        if missing:
            raise WarehouseConfigurationError(
                "Missing MySQL connector configuration: " + ", ".join(missing)
            )
        port = _parse_positive_int(values, "MYSQL_PORT", 3306)
        return cls(
            host=required["MYSQL_HOST"],
            port=port,
            database=required["MYSQL_DATABASE"],
            user=required["MYSQL_USER"],
            password=required["MYSQL_PASSWORD"],
            connect_timeout_seconds=timeout,
            row_limit=row_limit,
        )

    def sqlalchemy_url(self) -> str | URL:
        if self.dsn:
            if self.dsn.startswith("mysql://"):
                return "mysql+pymysql://" + self.dsn[len("mysql://") :]
            return self.dsn
        return URL.create(
            drivername="mysql+pymysql",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.database,
        )


class MySQLWarehouseConnector:
    source = "mysql"

    def __init__(
        self,
        settings: MySQLSettings,
        engine_factory: Callable[..., Engine] | None = None,
    ) -> None:
        self.settings = settings
        self._engine_factory = engine_factory

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        engine_factory: Callable[..., Engine] | None = None,
    ) -> MySQLWarehouseConnector:
        return cls(MySQLSettings.from_env(env), engine_factory=engine_factory)

    def preview_rows(
        self, reference: WarehouseDatasetReference, limit: int = 10
    ) -> list[dict[str, Any]]:
        return self.fetch_rows(reference, limit=max(limit, 0))

    def fetch_rows(
        self, reference: WarehouseDatasetReference, limit: int | None = None
    ) -> list[dict[str, Any]]:
        effective_limit = min(
            self.settings.row_limit if limit is None else max(limit, 0),
            self.settings.row_limit,
        )
        params = _merge_parameters(reference.parameters, {_LIMIT_PARAM: effective_limit})
        query = f"SELECT * FROM {self._source_sql(reference)} LIMIT :{_LIMIT_PARAM}"
        return self.execute_query(query, params).rows

    def describe(self, reference: WarehouseDatasetReference) -> list[WarehouseColumn]:
        if reference.table:
            db = reference.database or self.settings.database
            table = reference.table.split(".")[-1]
            rows = self.execute_query(
                "SELECT COLUMN_NAME AS column_name, DATA_TYPE AS data_type, "
                "IS_NULLABLE AS is_nullable "
                "FROM information_schema.columns "
                "WHERE table_schema = :db AND table_name = :table "
                "ORDER BY ordinal_position",
                {"db": db, "table": table},
            ).rows
            if rows:
                return [
                    WarehouseColumn(
                        name=str(r.get("column_name") or r.get("COLUMN_NAME")),
                        data_type=str(r.get("data_type") or r.get("DATA_TYPE") or "unknown"),
                        nullable=str(r.get("is_nullable") or r.get("IS_NULLABLE") or "YES").upper()
                        == "YES",
                    )
                    for r in rows
                ]
        return self.execute_query(
            f"SELECT * FROM {self._source_sql(reference)} LIMIT 0",
            dict(reference.parameters) or None,
        ).columns

    def aggregate_sum_by(
        self,
        reference: WarehouseDatasetReference,
        group_column: str,
        value_column: str,
        limit: int | None = None,
    ) -> dict[str, float]:
        g_sql = _sql_identifier(group_column, allow_dotted=False)
        v_sql = _sql_identifier(value_column, allow_dotted=False)
        limit_clause = f" LIMIT :{_LIMIT_PARAM}" if limit is not None else ""
        params = (
            _merge_parameters(reference.parameters, {_LIMIT_PARAM: max(limit or 0, 0)})
            if limit is not None
            else dict(reference.parameters)
        )
        query = (
            f"SELECT COALESCE(CAST({g_sql} AS CHAR), '<missing>') AS group_key, "
            f"SUM(CAST({v_sql} AS DECIMAL(24, 6))) AS total "
            f"FROM {self._source_sql(reference)} "
            f"WHERE {v_sql} IS NOT NULL "
            f"GROUP BY {g_sql} ORDER BY group_key{limit_clause}"
        )
        rows = self.execute_query(query, params or None).rows
        return {str(r.get("group_key") or r.get("GROUP_KEY")): _row_total(r) for r in rows}

    def execute_query(self, query: str, parameters: ParameterSet = None) -> WarehouseQueryResult:
        statement = _assert_readonly_statement(query, "MySQL", "show", "describe")
        with start_span(
            "connector.mysql.query",
            {
                "connector.provider": "mysql",
                "db.system": "mysql",
                "db.name": self.settings.database,
            },
        ) as span:
            engine = None
            try:
                if self._engine_factory is not None:
                    engine = self._engine_factory(self.settings)
                else:
                    engine = create_engine(
                        self.settings.sqlalchemy_url(),
                        connect_args={"connect_timeout": self.settings.connect_timeout_seconds},
                        pool_pre_ping=True,
                    )
                with engine.connect() as conn:
                    result = conn.execute(text(statement), dict(parameters or {}))
                    col_names = list(result.keys())
                    rows = [dict(row) for row in result.mappings().all()]
                    columns = [
                        WarehouseColumn(name=str(name), data_type="unknown") for name in col_names
                    ]
                    span.set_attribute("db.rows_returned", len(rows))
                    return WarehouseQueryResult(rows=rows, columns=columns)
            except WarehouseConnectorError:
                span.set_attribute("error", True)
                raise
            except Exception as exc:
                span.set_attribute("error", True)
                raise WarehouseConnectorError(f"MySQL query execution failed: {exc}") from exc
            finally:
                if engine is not None and self._engine_factory is None:
                    engine.dispose()

    def _source_sql(self, reference: WarehouseDatasetReference) -> str:
        _assert_matching_source(reference, "mysql")
        if reference.table:
            if "." in reference.table:
                return _sql_identifier(reference.table)
            db = reference.database or self.settings.database
            return _sql_identifier(f"{db}.{reference.table}")
        return f"({_select_query(reference.query)}) AS warehouse_source"


# ---------------------------------------------------------------------------
# 4. Google BigQuery Warehouse Connector
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BigQuerySettings:
    project_id: str
    dataset: str
    location: str | None = None
    credentials_path: str | None = None
    credentials_json: str | None = field(default=None, repr=False)
    row_limit: int = 25_000

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BigQuerySettings:
        values = os.environ if env is None else env
        project_id = (
            values.get("BIGQUERY_PROJECT", "").strip()
            or values.get("GCP_PROJECT_ID", "").strip()
            or values.get("GOOGLE_CLOUD_PROJECT", "").strip()
        )
        dataset = values.get("BIGQUERY_DATASET", "").strip()
        missing = []
        if not project_id:
            missing.append("BIGQUERY_PROJECT")
        if not dataset:
            missing.append("BIGQUERY_DATASET")
        if missing:
            raise WarehouseConfigurationError(
                "Missing BigQuery connector configuration: " + ", ".join(missing)
            )
        if not _SAFE_IDENT.fullmatch(project_id) or not _SAFE_IDENT.fullmatch(dataset):
            raise WarehouseConfigurationError(
                "BigQuery project and dataset must be safe identifiers."
            )
        return cls(
            project_id=project_id,
            dataset=dataset,
            location=values.get("BIGQUERY_LOCATION", "").strip() or None,
            credentials_path=values.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip() or None,
            credentials_json=get_env_secret("GCP_SERVICE_ACCOUNT_JSON", env=values).strip() or None,
            row_limit=_parse_positive_int(values, "BIGQUERY_ROW_LIMIT", 25_000),
        )


class BigQueryWarehouseConnector:
    source = "bigquery"

    def __init__(
        self,
        settings: BigQuerySettings,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self._client_factory = client_factory

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> BigQueryWarehouseConnector:
        return cls(BigQuerySettings.from_env(env), client_factory=client_factory)

    def _build_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory(self.settings)
        try:
            from google.cloud import bigquery
            from google.oauth2 import service_account
        except ImportError as exc:
            raise WarehouseConfigurationError(
                "Install google-cloud-bigquery to query BigQuery datasets."
            ) from exc
        credentials = None
        if self.settings.credentials_json:
            info = json.loads(self.settings.credentials_json)
            credentials = service_account.Credentials.from_service_account_info(info)
        elif self.settings.credentials_path:
            cred_file = Path(self.settings.credentials_path).expanduser()
            if not cred_file.is_file():
                raise WarehouseConfigurationError(
                    f"GOOGLE_APPLICATION_CREDENTIALS file not found: {cred_file}"
                )
            credentials = service_account.Credentials.from_service_account_file(str(cred_file))
        return bigquery.Client(
            project=self.settings.project_id,
            credentials=credentials,
            location=self.settings.location,
        )

    def preview_rows(
        self, reference: WarehouseDatasetReference, limit: int = 10
    ) -> list[dict[str, Any]]:
        return self.fetch_rows(reference, limit=max(limit, 0))

    def fetch_rows(
        self, reference: WarehouseDatasetReference, limit: int | None = None
    ) -> list[dict[str, Any]]:
        effective_limit = min(
            self.settings.row_limit if limit is None else max(limit, 0),
            self.settings.row_limit,
        )
        query = f"SELECT * FROM {self._source_sql(reference)} LIMIT {int(effective_limit)}"
        return self.execute_query(query).rows

    def describe(self, reference: WarehouseDatasetReference) -> list[WarehouseColumn]:
        client = self._build_client()
        try:
            if reference.table:
                project = reference.database or self.settings.project_id
                dataset = reference.schema or self.settings.dataset
                table_name = reference.table.split(".")[-1]
                table_obj = client.get_table(f"{project}.{dataset}.{table_name}")
                return [
                    WarehouseColumn(
                        name=str(field_obj.name),
                        data_type=str(field_obj.field_type),
                        nullable=(str(field_obj.mode or "NULLABLE").upper() != "REQUIRED"),
                    )
                    for field_obj in table_obj.schema
                ]
        except Exception:
            pass
        finally:
            _close_resource(client)
        return self.execute_query(f"SELECT * FROM {self._source_sql(reference)} LIMIT 0").columns

    def aggregate_sum_by(
        self,
        reference: WarehouseDatasetReference,
        group_column: str,
        value_column: str,
        limit: int | None = None,
    ) -> dict[str, float]:
        g_sql = _sql_identifier(group_column, allow_dotted=False)
        v_sql = _sql_identifier(value_column, allow_dotted=False)
        limit_sql = f" LIMIT {int(max(limit, 0))}" if limit is not None else ""
        query = (
            f"SELECT COALESCE(CAST({g_sql} AS STRING), '<missing>') AS group_key, "
            f"SUM(SAFE_CAST({v_sql} AS FLOAT64)) AS total "
            f"FROM {self._source_sql(reference)} "
            f"WHERE {v_sql} IS NOT NULL "
            f"GROUP BY group_key ORDER BY group_key{limit_sql}"
        )
        rows = self.execute_query(query).rows
        return {str(r["group_key"]): _row_total(r) for r in rows}

    def execute_query(self, query: str, parameters: ParameterSet = None) -> WarehouseQueryResult:
        statement = _assert_readonly_statement(query, "BigQuery")
        with start_span(
            "connector.bigquery.query",
            {
                "connector.provider": "bigquery",
                "db.system": "bigquery",
                "db.name": self.settings.project_id,
            },
        ) as span:
            client = None
            try:
                client = self._build_client()
                job = client.query(statement)
                result = job.result()
                schema = getattr(result, "schema", None) or getattr(job, "schema", None) or []
                rows = [dict(row.items()) for row in result]
                columns = [
                    WarehouseColumn(
                        name=str(f.name),
                        data_type=str(getattr(f, "field_type", "unknown")),
                    )
                    for f in schema
                ]
                if not columns and rows:
                    columns = [WarehouseColumn(name=str(k), data_type="unknown") for k in rows[0]]
                span.set_attribute("db.rows_returned", len(rows))
                return WarehouseQueryResult(rows=rows, columns=columns)
            except WarehouseConnectorError:
                span.set_attribute("error", True)
                raise
            except Exception as exc:
                span.set_attribute("error", True)
                raise WarehouseConnectorError(f"BigQuery query execution failed: {exc}") from exc
            finally:
                _close_resource(client)

    def _source_sql(self, reference: WarehouseDatasetReference) -> str:
        _assert_matching_source(reference, "bigquery")
        if reference.table:
            project = reference.database or self.settings.project_id
            dataset = reference.schema or self.settings.dataset
            table = reference.table.split(".")[-1]
            for part in (project, dataset, table):
                if not _SAFE_IDENT.fullmatch(part):
                    raise WarehouseConnectorError(f"Unsafe BigQuery identifier: {part}")
            return f"`{project}.{dataset}.{table}`"
        return f"({_select_query(reference.query)}) AS warehouse_source"


# ---------------------------------------------------------------------------
# 5. Databricks Lakehouse SQL Connector
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DatabricksSettings:
    server_hostname: str
    http_path: str
    access_token: str = field(repr=False)
    catalog: str = "main"
    schema: str = "default"
    row_limit: int = 25_000

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> DatabricksSettings:
        values = os.environ if env is None else env
        required = {
            "DATABRICKS_SERVER_HOSTNAME": values.get("DATABRICKS_SERVER_HOSTNAME", "").strip(),
            "DATABRICKS_HTTP_PATH": values.get("DATABRICKS_HTTP_PATH", "").strip(),
            "DATABRICKS_TOKEN": get_env_secret("DATABRICKS_TOKEN", env=values).strip(),
        }
        missing = [k for k, v in required.items() if not v]
        if missing:
            raise WarehouseConfigurationError(
                "Missing Databricks connector configuration: " + ", ".join(missing)
            )
        catalog = values.get("DATABRICKS_CATALOG", "").strip() or "main"
        schema = values.get("DATABRICKS_SCHEMA", "").strip() or "default"
        return cls(
            server_hostname=required["DATABRICKS_SERVER_HOSTNAME"],
            http_path=required["DATABRICKS_HTTP_PATH"],
            access_token=required["DATABRICKS_TOKEN"],
            catalog=_sql_identifier(catalog, allow_dotted=False),
            schema=_sql_identifier(schema, allow_dotted=False),
            row_limit=_parse_positive_int(values, "DATABRICKS_ROW_LIMIT", 25_000),
        )


class DatabricksWarehouseConnector:
    source = "databricks"

    def __init__(
        self,
        settings: DatabricksSettings,
        connection_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self._connection_factory = connection_factory

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        connection_factory: Callable[..., Any] | None = None,
    ) -> DatabricksWarehouseConnector:
        return cls(DatabricksSettings.from_env(env), connection_factory=connection_factory)

    def preview_rows(
        self, reference: WarehouseDatasetReference, limit: int = 10
    ) -> list[dict[str, Any]]:
        return self.fetch_rows(reference, limit=max(limit, 0))

    def fetch_rows(
        self, reference: WarehouseDatasetReference, limit: int | None = None
    ) -> list[dict[str, Any]]:
        effective_limit = min(
            self.settings.row_limit if limit is None else max(limit, 0),
            self.settings.row_limit,
        )
        query = f"SELECT * FROM {self._source_sql(reference)} LIMIT {int(effective_limit)}"
        return self.execute_query(query).rows

    def describe(self, reference: WarehouseDatasetReference) -> list[WarehouseColumn]:
        if reference.table:
            rows = self.execute_query(f"DESCRIBE TABLE {self._source_sql(reference)}").rows
            cols = [
                WarehouseColumn(
                    name=str(r.get("col_name") or r.get("name") or ""),
                    data_type=str(r.get("data_type") or r.get("type") or "unknown"),
                )
                for r in rows
                if (r.get("col_name") or r.get("name"))
                and not str(r.get("col_name") or r.get("name")).startswith("#")
            ]
            if cols:
                return cols
        return self.execute_query(f"SELECT * FROM {self._source_sql(reference)} LIMIT 0").columns

    def aggregate_sum_by(
        self,
        reference: WarehouseDatasetReference,
        group_column: str,
        value_column: str,
        limit: int | None = None,
    ) -> dict[str, float]:
        g_sql = _sql_identifier(group_column, allow_dotted=False)
        v_sql = _sql_identifier(value_column, allow_dotted=False)
        limit_sql = f" LIMIT {int(max(limit, 0))}" if limit is not None else ""
        query = (
            f"SELECT COALESCE(CAST({g_sql} AS STRING), '<missing>') AS group_key, "
            f"SUM(TRY_CAST({v_sql} AS DOUBLE)) AS total "
            f"FROM {self._source_sql(reference)} "
            f"WHERE {v_sql} IS NOT NULL "
            f"GROUP BY {g_sql} ORDER BY group_key{limit_sql}"
        )
        rows = self.execute_query(query).rows
        return {str(r.get("group_key") or r.get("GROUP_KEY")): _row_total(r) for r in rows}

    def execute_query(self, query: str, parameters: ParameterSet = None) -> WarehouseQueryResult:
        statement = _assert_readonly_statement(query, "Databricks", "show", "describe")
        with start_span(
            "connector.databricks.query",
            {
                "connector.provider": "databricks",
                "db.system": "databricks",
                "db.name": self.settings.catalog,
            },
        ) as span:
            conn = None
            cursor = None
            try:
                if self._connection_factory is not None:
                    conn = self._connection_factory(
                        server_hostname=self.settings.server_hostname,
                        http_path=self.settings.http_path,
                        access_token=self.settings.access_token,
                        catalog=self.settings.catalog,
                        schema=self.settings.schema,
                    )
                else:
                    try:
                        from databricks import sql as databricks_sql
                    except ImportError as exc:
                        raise WarehouseConfigurationError(
                            "Install databricks-sql-connector to query Databricks datasets."
                        ) from exc
                    conn = databricks_sql.connect(
                        server_hostname=self.settings.server_hostname,
                        http_path=self.settings.http_path,
                        access_token=self.settings.access_token,
                        catalog=self.settings.catalog,
                        schema=self.settings.schema,
                    )
                cursor = conn.cursor()
                cursor.execute(statement)
                desc = cursor.description or []
                col_names = [str(col[0]) for col in desc]
                raw_rows = cursor.fetchall()
                rows = [
                    dict(row.asDict())
                    if hasattr(row, "asDict")
                    else dict(row)
                    if isinstance(row, Mapping)
                    else dict(zip(col_names, row, strict=False))
                    for row in raw_rows
                ]
                columns = [
                    WarehouseColumn(name=str(col[0]), data_type=str(col[1] or "unknown"))
                    for col in desc
                ]
                span.set_attribute("db.rows_returned", len(rows))
                return WarehouseQueryResult(rows=rows, columns=columns)
            except WarehouseConnectorError:
                span.set_attribute("error", True)
                raise
            except Exception as exc:
                span.set_attribute("error", True)
                raise WarehouseConnectorError(f"Databricks query execution failed: {exc}") from exc
            finally:
                _close_resource(cursor)
                _close_resource(conn)

    def _source_sql(self, reference: WarehouseDatasetReference) -> str:
        _assert_matching_source(reference, "databricks")
        if reference.table:
            if "." in reference.table:
                return _sql_identifier(reference.table)
            catalog = reference.database or self.settings.catalog
            schema = reference.schema or self.settings.schema
            return _sql_identifier(f"{catalog}.{schema}.{reference.table}")
        return f"({_select_query(reference.query)}) AS warehouse_source"
