from __future__ import annotations

import csv
import io
import json
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from aeai_os.connectors.registry import (
    ConnectorHealth,
    ConnectorInstallation,
    ConnectorInstallationError,
    ConnectorRegistry,
)
from aeai_os.data.duckdb_engine import SUPPORTED_TABULAR_EXTENSIONS, DuckDBDatasetAdapter
from aeai_os.data.enterprise_warehouses import (
    BigQueryWarehouseConnector,
    DatabricksWarehouseConnector,
    DuckDBWarehouseConnector,
    MySQLWarehouseConnector,
    PostgresWarehouseConnector,
)
from aeai_os.data.warehouse import (
    SnowflakeWarehouseConnector,
    SqliteWarehouseConnector,
    WarehouseColumn,
    WarehouseConnector,
    WarehouseConnectorError,
    WarehouseDatasetReference,
)

AssetKind = Literal["folder", "file", "database", "schema", "table", "view", "object"]
RegistrationSourceType = Literal[
    "local_file",
    "sqlite",
    "duckdb",
    "snowflake",
    "postgres",
    "mysql",
    "bigquery",
    "databricks",
    "s3_object",
    "gcs_object",
    "azure_blob",
]

MAX_OBJECT_SNAPSHOT_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class ConnectorAsset:
    id: str
    name: str
    kind: AssetKind
    path: str
    can_browse: bool = False
    can_preview: bool = False
    can_select: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ConnectorBrowseResult:
    installation_id: str
    connector_id: str
    path: str
    assets: list[ConnectorAsset]


@dataclass(frozen=True)
class ConnectorPreview:
    installation_id: str
    connector_id: str
    asset_id: str
    asset_name: str
    columns: list[WarehouseColumn]
    rows: list[dict[str, Any]]
    truncated: bool


@dataclass(frozen=True)
class DatasetRegistrationSpec:
    source_type: RegistrationSourceType
    dataset_uri: str
    connector_id: str
    credential_profile_id: str | None
    metadata: dict[str, Any]


class ConnectorExplorer:
    def __init__(self, registry: ConnectorRegistry) -> None:
        self._registry = registry

    def test(self, installation: ConnectorInstallation) -> ConnectorHealth:
        cid = installation.connector_id
        try:
            if cid == "local-file":
                root = self._local_root(installation)
                if not root.is_dir():
                    raise ConnectorInstallationError(
                        f"Dataset root is not a readable directory: {root}."
                    )
                message = "Dataset directory is reachable."
                details = {"provider": "local", "kind": "file"}
            elif cid == "sqlite-local":
                self._sqlite_connector(installation).execute_query("SELECT 1 AS connection_check")
                message = "SQLite database is reachable."
                details = {"provider": "sqlite", "kind": "warehouse"}
            elif cid == "duckdb-local":
                self._duckdb_connector(installation).execute_query("SELECT 1 AS connection_check")
                message = "DuckDB analytical database is reachable."
                details = {"provider": "duckdb", "kind": "warehouse"}
            elif cid == "snowflake-default":
                self._snowflake_connector(installation).execute_query(
                    "SELECT CURRENT_VERSION() AS VERSION"
                )
                message = "Snowflake connection succeeded."
                details = {"provider": "snowflake", "kind": "warehouse"}
            elif cid == "postgres-default":
                self._postgres_connector(installation).execute_query("SELECT 1 AS connection_check")
                message = "PostgreSQL connection succeeded."
                details = {"provider": "postgresql", "kind": "warehouse"}
            elif cid == "mysql-default":
                self._mysql_connector(installation).execute_query("SELECT 1 AS connection_check")
                message = "MySQL connection succeeded."
                details = {"provider": "mysql", "kind": "warehouse"}
            elif cid == "bigquery-default":
                self._bigquery_connector(installation).execute_query("SELECT 1 AS connection_check")
                message = "Google BigQuery connection succeeded."
                details = {"provider": "bigquery", "kind": "warehouse"}
            elif cid == "databricks-default":
                self._databricks_connector(installation).execute_query(
                    "SELECT 1 AS connection_check"
                )
                message = "Databricks SQL Warehouse connection succeeded."
                details = {"provider": "databricks", "kind": "warehouse"}
            elif cid in {"artifact-store", "s3-storage"}:
                client, bucket = self._s3_client(installation)
                try:
                    client.head_bucket(Bucket=bucket)
                except Exception as exc:
                    raise ConnectorInstallationError(
                        "Object storage could not reach the configured S3 bucket."
                    ) from exc
                message = "Object storage bucket is reachable."
                details = {"provider": "s3", "kind": "object_storage"}
            elif cid == "gcs-storage":
                client, bucket_name = self._gcs_client(installation)
                try:
                    bucket_obj = client.bucket(bucket_name)
                    if hasattr(bucket_obj, "reload"):
                        bucket_obj.reload()
                except Exception as exc:
                    raise ConnectorInstallationError(
                        "Google Cloud Storage could not reach the configured bucket."
                    ) from exc
                message = "Google Cloud Storage bucket is reachable."
                details = {"provider": "gcp", "kind": "object_storage"}
            elif cid == "azure-blob":
                container_client, _account, _container = self._azure_container_client(installation)
                try:
                    container_client.get_container_properties()
                except Exception as exc:
                    raise ConnectorInstallationError(
                        "Azure Blob Storage could not reach the configured container."
                    ) from exc
                message = "Azure Blob container is reachable."
                details = {"provider": "azure", "kind": "object_storage"}
            else:
                raise ConnectorInstallationError(
                    "Deep connection testing is not available for this connector yet."
                )
        except (OSError, WarehouseConnectorError, ConnectorInstallationError) as exc:
            return ConnectorHealth(
                connector_id=cid,
                status="error",
                message=str(exc),
                checked_at=_now(),
                details={"probe": "live"},
            )
        return ConnectorHealth(
            connector_id=cid,
            status="ok",
            message=message,
            checked_at=_now(),
            details={**details, "probe": "live"},
        )

    def browse(self, installation: ConnectorInstallation, path: str = "") -> ConnectorBrowseResult:
        normalized_path = path.strip().strip("/")
        cid = installation.connector_id
        if cid == "local-file":
            assets = self._browse_local(installation, normalized_path)
        elif cid == "sqlite-local":
            assets = self._browse_sqlite(installation, normalized_path)
        elif cid == "duckdb-local":
            assets = self._browse_duckdb(installation, normalized_path)
        elif cid == "snowflake-default":
            assets = self._browse_snowflake(installation, normalized_path)
        elif cid == "postgres-default":
            assets = self._browse_postgres(installation, normalized_path)
        elif cid == "mysql-default":
            assets = self._browse_mysql(installation, normalized_path)
        elif cid == "bigquery-default":
            assets = self._browse_bigquery(installation, normalized_path)
        elif cid == "databricks-default":
            assets = self._browse_databricks(installation, normalized_path)
        elif cid in {"artifact-store", "s3-storage"}:
            assets = self._browse_s3_objects(installation, normalized_path)
        elif cid == "gcs-storage":
            assets = self._browse_gcs_objects(installation, normalized_path)
        elif cid == "azure-blob":
            assets = self._browse_azure_blobs(installation, normalized_path)
        else:
            raise ConnectorInstallationError(
                "Data browsing is not supported for this connector type."
            )
        return ConnectorBrowseResult(
            installation_id=installation.id,
            connector_id=cid,
            path=normalized_path,
            assets=assets,
        )

    def preview(
        self,
        installation: ConnectorInstallation,
        asset_id: str,
        *,
        limit: int = 25,
    ) -> ConnectorPreview:
        bounded_limit = min(max(limit, 1), 100)
        cid = installation.connector_id
        if cid == "local-file":
            path = self._local_asset(installation, asset_id)
            columns, rows = _preview_tabular_file(path, bounded_limit + 1)
        elif cid in {
            "sqlite-local",
            "duckdb-local",
            "snowflake-default",
            "postgres-default",
            "mysql-default",
            "bigquery-default",
            "databricks-default",
        }:
            connector = self.warehouse_connector(installation)
            reference = self._warehouse_reference(installation, asset_id)
            columns = connector.describe(reference)
            rows = connector.preview_rows(reference, bounded_limit + 1)
        elif cid in {"artifact-store", "s3-storage"}:
            columns, rows = self._preview_s3_object(installation, asset_id, bounded_limit + 1)
        elif cid == "gcs-storage":
            columns, rows = self._preview_gcs_object(installation, asset_id, bounded_limit + 1)
        elif cid == "azure-blob":
            columns, rows = self._preview_azure_blob(installation, asset_id, bounded_limit + 1)
        else:
            raise ConnectorInstallationError("Dataset preview is not available for this connector.")
        return ConnectorPreview(
            installation_id=installation.id,
            connector_id=cid,
            asset_id=asset_id,
            asset_name=asset_id.rsplit("/", 1)[-1],
            columns=columns,
            rows=rows[:bounded_limit],
            truncated=len(rows) > bounded_limit,
        )

    def registration_spec(
        self, installation: ConnectorInstallation, asset_id: str
    ) -> DatasetRegistrationSpec:
        connector = self._registry.get_connector(installation.connector_id)
        cid = installation.connector_id
        if cid == "local-file":
            path = self._local_asset(installation, asset_id)
            return DatasetRegistrationSpec(
                source_type="local_file",
                dataset_uri=str(path),
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={"installation_id": installation.id, "asset_id": asset_id},
            )
        if cid == "sqlite-local":
            reference = self._sqlite_reference(installation, asset_id)
            encoded_path = quote(str(Path(reference.database_path or "").resolve()), safe="/")
            return DatasetRegistrationSpec(
                source_type="sqlite",
                dataset_uri=f"sqlite://{encoded_path}#{quote(asset_id)}",
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": asset_id,
                    "table": asset_id,
                    "database_path": reference.database_path,
                },
            )
        if cid == "duckdb-local":
            reference = self._duckdb_reference(installation, asset_id)
            encoded_path = quote(str(Path(reference.database_path or "").resolve()), safe="/")
            return DatasetRegistrationSpec(
                source_type="duckdb",
                dataset_uri=f"duckdb://{encoded_path}#{quote(asset_id)}",
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": asset_id,
                    "table": asset_id,
                    "database_path": reference.database_path,
                },
            )
        if cid == "snowflake-default":
            reference = self._snowflake_reference(installation, asset_id)
            return DatasetRegistrationSpec(
                source_type="snowflake",
                dataset_uri=(
                    f"snowflake://{reference.database}/{reference.schema}/{reference.table}"
                ),
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": asset_id,
                    "database": reference.database,
                    "schema": reference.schema,
                    "table": reference.table,
                },
            )
        if cid == "postgres-default":
            reference = self._postgres_reference(installation, asset_id)
            return DatasetRegistrationSpec(
                source_type="postgres",
                dataset_uri=(
                    f"postgresql://{reference.database}/{reference.schema}/{reference.table}"
                ),
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": asset_id,
                    "database": reference.database,
                    "schema": reference.schema,
                    "table": reference.table,
                },
            )
        if cid == "mysql-default":
            reference = self._mysql_reference(installation, asset_id)
            return DatasetRegistrationSpec(
                source_type="mysql",
                dataset_uri=f"mysql://{reference.database}/{reference.table}",
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": asset_id,
                    "database": reference.database,
                    "table": reference.table,
                },
            )
        if cid == "bigquery-default":
            reference = self._bigquery_reference(installation, asset_id)
            return DatasetRegistrationSpec(
                source_type="bigquery",
                dataset_uri=(
                    f"bigquery://{reference.database}/{reference.schema}/{reference.table}"
                ),
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": asset_id,
                    "database": reference.database,
                    "schema": reference.schema,
                    "table": reference.table,
                },
            )
        if cid == "databricks-default":
            reference = self._databricks_reference(installation, asset_id)
            return DatasetRegistrationSpec(
                source_type="databricks",
                dataset_uri=(
                    f"databricks://{reference.database}/{reference.schema}/{reference.table}"
                ),
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": asset_id,
                    "database": reference.database,
                    "schema": reference.schema,
                    "table": reference.table,
                },
            )
        if cid in {"s3-storage", "artifact-store"}:
            key = self._validated_object_key(installation, asset_id)
            bucket = installation.configuration.get("bucket", "").strip()
            return DatasetRegistrationSpec(
                source_type="s3_object",
                dataset_uri=f"s3://{bucket}/{key}",
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": key,
                    "bucket": bucket,
                    "key": key,
                },
            )
        if cid == "gcs-storage":
            key = self._validated_object_key(installation, asset_id)
            bucket = installation.configuration.get("bucket", "").strip()
            return DatasetRegistrationSpec(
                source_type="gcs_object",
                dataset_uri=f"gs://{bucket}/{key}",
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": key,
                    "bucket": bucket,
                    "key": key,
                },
            )
        if cid == "azure-blob":
            key = self._validated_object_key(installation, asset_id)
            account = installation.configuration.get("account_name", "").strip()
            container = installation.configuration.get("container", "").strip()
            return DatasetRegistrationSpec(
                source_type="azure_blob",
                dataset_uri=f"az://{account}/{container}/{key}",
                connector_id=connector.id,
                credential_profile_id=connector.credential_profile_id,
                metadata={
                    "installation_id": installation.id,
                    "asset_id": key,
                    "account_name": account,
                    "container": container,
                    "key": key,
                },
            )
        raise ConnectorInstallationError(
            "This connector does not expose workflow-selectable datasets."
        )

    def download_object_bytes(
        self,
        installation: ConnectorInstallation,
        asset_id: str,
        *,
        max_bytes: int = MAX_OBJECT_SNAPSHOT_BYTES,
    ) -> bytes:
        """Download a bounded object snapshot from S3, GCS, or Azure Blob via saved installation."""
        key = self._validated_object_key(installation, asset_id)
        cid = installation.connector_id
        if cid in {"s3-storage", "artifact-store"}:
            client, bucket = self._s3_client(installation)
            try:
                resp = client.get_object(Bucket=bucket, Key=key)
                body = resp["Body"]
                data = body.read(max_bytes + 1) if hasattr(body, "read") else bytes(body)
            except Exception as exc:
                raise ConnectorInstallationError(f"Could not download S3 object: {exc}") from exc
        elif cid == "gcs-storage":
            client, bucket_name = self._gcs_client(installation)
            try:
                blob = client.bucket(bucket_name).blob(key)
                data = blob.download_as_bytes(timeout=60)
            except Exception as exc:
                raise ConnectorInstallationError(f"Could not download GCS object: {exc}") from exc
        elif cid == "azure-blob":
            container_client, _account, _container = self._azure_container_client(installation)
            try:
                blob_client = container_client.get_blob_client(key)
                data = blob_client.download_blob(
                    offset=0, length=max_bytes + 1, timeout=60
                ).readall()
            except Exception as exc:
                raise ConnectorInstallationError(f"Could not download Azure blob: {exc}") from exc
        else:
            raise ConnectorInstallationError("Installation does not support object downloads.")

        if not data:
            raise ConnectorInstallationError("Remote cloud object is empty.")
        if len(data) > max_bytes:
            raise ConnectorInstallationError(
                f"Remote cloud object exceeds the {max_bytes // (1024 * 1024)} MiB snapshot limit."
            )
        return data

    def warehouse_connector(self, installation: ConnectorInstallation) -> WarehouseConnector:
        cid = installation.connector_id
        if cid == "sqlite-local":
            return self._sqlite_connector(installation)
        if cid == "duckdb-local":
            return self._duckdb_connector(installation)
        if cid == "snowflake-default":
            return self._snowflake_connector(installation)
        if cid == "postgres-default":
            return self._postgres_connector(installation)
        if cid == "mysql-default":
            return self._mysql_connector(installation)
        if cid == "bigquery-default":
            return self._bigquery_connector(installation)
        if cid == "databricks-default":
            return self._databricks_connector(installation)
        raise ConnectorInstallationError("The saved installation is not a warehouse connector.")

    def _warehouse_reference(
        self, installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        cid = installation.connector_id
        if cid == "sqlite-local":
            return self._sqlite_reference(installation, asset_id)
        if cid == "duckdb-local":
            return self._duckdb_reference(installation, asset_id)
        if cid == "snowflake-default":
            return self._snowflake_reference(installation, asset_id)
        if cid == "postgres-default":
            return self._postgres_reference(installation, asset_id)
        if cid == "mysql-default":
            return self._mysql_reference(installation, asset_id)
        if cid == "bigquery-default":
            return self._bigquery_reference(installation, asset_id)
        if cid == "databricks-default":
            return self._databricks_reference(installation, asset_id)
        raise ConnectorInstallationError("Unsupported warehouse connector.")

    # -----------------------------------------------------------------------
    # Catalog browsers
    # -----------------------------------------------------------------------

    def _browse_local(self, installation: ConnectorInstallation, path: str) -> list[ConnectorAsset]:
        root = self._local_root(installation)
        directory = self._safe_child(root, path)
        if not directory.is_dir():
            raise ConnectorInstallationError(f"Dataset folder does not exist: {path or '/'}.")
        assets = []
        children = sorted(
            directory.iterdir(),
            key=lambda item: (not item.is_dir(), item.name.lower()),
        )
        for child in children:
            relative = child.relative_to(root).as_posix()
            if child.is_dir():
                assets.append(
                    ConnectorAsset(
                        id=relative,
                        name=child.name,
                        kind="folder",
                        path=relative,
                        can_browse=True,
                    )
                )
            elif child.suffix.lower() in (*SUPPORTED_TABULAR_EXTENSIONS, ".json"):
                previewable = child.suffix.lower() in SUPPORTED_TABULAR_EXTENSIONS
                assets.append(
                    ConnectorAsset(
                        id=relative,
                        name=child.name,
                        kind="file",
                        path=relative,
                        can_preview=previewable,
                        can_select=True,
                        metadata={
                            "format": child.suffix.lower().lstrip("."),
                            "size_bytes": child.stat().st_size,
                        },
                    )
                )
        return assets

    def _browse_sqlite(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        if path:
            raise ConnectorInstallationError("SQLite tables are available at the database root.")
        rows = (
            self._sqlite_connector(installation)
            .execute_query(
                "SELECT name, type FROM sqlite_master "
                "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
            .rows
        )
        return [
            ConnectorAsset(
                id=str(row["name"]),
                name=str(row["name"]),
                kind="view" if row["type"] == "view" else "table",
                path=str(row["name"]),
                can_preview=True,
                can_select=True,
            )
            for row in rows
            if _SAFE_IDENTIFIER.fullmatch(str(row["name"]))
        ]

    def _browse_duckdb(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        if path:
            raise ConnectorInstallationError("DuckDB tables are available at the database root.")
        rows = (
            self._duckdb_connector(installation)
            .execute_query(
                "SELECT table_name, table_type FROM information_schema.tables "
                "WHERE table_schema = 'main' ORDER BY table_name"
            )
            .rows
        )
        return [
            ConnectorAsset(
                id=str(row["table_name"]),
                name=str(row["table_name"]),
                kind="view" if "VIEW" in str(row.get("table_type", "")).upper() else "table",
                path=str(row["table_name"]),
                can_preview=True,
                can_select=True,
            )
            for row in rows
            if _SAFE_IDENTIFIER.fullmatch(str(row["table_name"]))
        ]

    def _browse_snowflake(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        configuration = installation.configuration
        database = configuration.get("database", "")
        schema = configuration.get("schema", "")
        if not path:
            return [ConnectorAsset(database, database, "database", database, can_browse=True)]
        if path == database:
            return [
                ConnectorAsset(
                    f"{database}/{schema}",
                    schema,
                    "schema",
                    f"{database}/{schema}",
                    can_browse=True,
                )
            ]
        if path != f"{database}/{schema}":
            raise ConnectorInstallationError(
                "The requested Snowflake catalog path is not permitted."
            )
        connector = self._snowflake_connector(installation)
        rows = connector.execute_query(f"SHOW TERSE TABLES IN SCHEMA {database}.{schema}").rows
        assets = []
        for row in rows:
            name = str(row.get("name") or row.get("NAME") or "")
            if _SAFE_IDENTIFIER.fullmatch(name):
                asset_id = f"{database}/{schema}/{name}"
                assets.append(
                    ConnectorAsset(
                        asset_id,
                        name,
                        "table",
                        asset_id,
                        can_preview=True,
                        can_select=True,
                    )
                )
        return assets

    def _browse_postgres(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        connector = self._postgres_connector(installation)
        schema = installation.configuration.get("schema", "").strip() or connector.settings.schema
        database = connector.settings.database
        if path and path not in {database, schema, f"{database}/{schema}"}:
            raise ConnectorInstallationError("Requested PostgreSQL schema path is not permitted.")
        rows = connector.execute_query(
            "SELECT table_name, table_type FROM information_schema.tables "
            "WHERE table_schema = :schema ORDER BY table_name",
            {"schema": schema},
        ).rows
        return [
            ConnectorAsset(
                id=f"{database}/{schema}/{row['table_name']}",
                name=str(row["table_name"]),
                kind="view" if "VIEW" in str(row.get("table_type", "")).upper() else "table",
                path=f"{database}/{schema}/{row['table_name']}",
                can_preview=True,
                can_select=True,
            )
            for row in rows
            if _SAFE_IDENTIFIER.fullmatch(str(row["table_name"]))
        ]

    def _browse_mysql(self, installation: ConnectorInstallation, path: str) -> list[ConnectorAsset]:
        connector = self._mysql_connector(installation)
        database = connector.settings.database
        if path and path != database:
            raise ConnectorInstallationError("Requested MySQL database path is not permitted.")
        rows = connector.execute_query(
            "SELECT TABLE_NAME AS table_name, TABLE_TYPE AS table_type "
            "FROM information_schema.tables WHERE table_schema = :db ORDER BY TABLE_NAME",
            {"db": database},
        ).rows
        return [
            ConnectorAsset(
                id=f"{database}/{row.get('table_name') or row.get('TABLE_NAME')}",
                name=str(row.get("table_name") or row.get("TABLE_NAME")),
                kind=(
                    "view"
                    if "VIEW" in str(row.get("table_type") or row.get("TABLE_TYPE") or "").upper()
                    else "table"
                ),
                path=f"{database}/{row.get('table_name') or row.get('TABLE_NAME')}",
                can_preview=True,
                can_select=True,
            )
            for row in rows
            if _SAFE_IDENTIFIER.fullmatch(str(row.get("table_name") or row.get("TABLE_NAME") or ""))
        ]

    def _browse_bigquery(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        connector = self._bigquery_connector(installation)
        project = connector.settings.project_id
        dataset = connector.settings.dataset
        if path and path not in {project, dataset, f"{project}/{dataset}"}:
            raise ConnectorInstallationError("Requested BigQuery dataset path is not permitted.")
        rows = connector.execute_query(
            f"SELECT table_name, table_type FROM `{project}.{dataset}.INFORMATION_SCHEMA.TABLES` "
            "ORDER BY table_name"
        ).rows
        return [
            ConnectorAsset(
                id=f"{project}/{dataset}/{row['table_name']}",
                name=str(row["table_name"]),
                kind="view" if "VIEW" in str(row.get("table_type", "")).upper() else "table",
                path=f"{project}/{dataset}/{row['table_name']}",
                can_preview=True,
                can_select=True,
            )
            for row in rows
            if _SAFE_IDENTIFIER.fullmatch(str(row.get("table_name") or ""))
        ]

    def _browse_databricks(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        connector = self._databricks_connector(installation)
        catalog = connector.settings.catalog
        schema = connector.settings.schema
        if path and path not in {catalog, f"{catalog}/{schema}"}:
            raise ConnectorInstallationError("Requested Databricks catalog path is not permitted.")
        rows = connector.execute_query(f"SHOW TABLES IN {catalog}.{schema}").rows
        assets = []
        for row in rows:
            name = str(row.get("tableName") or row.get("table_name") or row.get("name") or "")
            if _SAFE_IDENTIFIER.fullmatch(name):
                asset_id = f"{catalog}/{schema}/{name}"
                assets.append(
                    ConnectorAsset(
                        id=asset_id,
                        name=name,
                        kind="table",
                        path=asset_id,
                        can_preview=True,
                        can_select=True,
                    )
                )
        return assets

    def _browse_s3_objects(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        client, bucket = self._s3_client(installation)
        prefix = self._object_browse_prefix(installation, path)
        try:
            response = client.list_objects_v2(
                Bucket=bucket,
                Prefix=prefix,
                Delimiter="/",
                MaxKeys=200,
            )
        except Exception as exc:
            raise ConnectorInstallationError(
                "Object catalog could not be listed. Verify bucket access and prefix permissions."
            ) from exc
        assets = [
            ConnectorAsset(
                id=str(item.get("Prefix") or "").strip("/"),
                name=str(item.get("Prefix") or "").strip("/").rsplit("/", 1)[-1],
                kind="folder",
                path=str(item.get("Prefix") or "").strip("/"),
                can_browse=True,
            )
            for item in response.get("CommonPrefixes", [])
            if item.get("Prefix")
        ]
        selectable_connector = installation.connector_id == "s3-storage"
        for item in response.get("Contents", []):
            key = str(item.get("Key") or "")
            if not key or key == prefix:
                continue
            ext = Path(key).suffix.lower()
            previewable = ext in SUPPORTED_TABULAR_EXTENSIONS
            assets.append(
                ConnectorAsset(
                    id=key,
                    name=key.rsplit("/", 1)[-1],
                    kind="object",
                    path=key,
                    can_preview=previewable,
                    can_select=selectable_connector and previewable,
                    metadata={
                        "size_bytes": int(item.get("Size") or 0),
                        "format": ext.lstrip("."),
                    },
                )
            )
        return assets

    def _browse_gcs_objects(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        client, bucket_name = self._gcs_client(installation)
        prefix = self._object_browse_prefix(installation, path)
        try:
            iterator = client.list_blobs(bucket_name, prefix=prefix, delimiter="/", max_results=200)
            blobs = list(iterator)
            prefixes = list(getattr(iterator, "prefixes", ()) or ())
        except Exception as exc:
            raise ConnectorInstallationError(
                "GCS bucket could not be listed. Verify bucket permissions."
            ) from exc
        assets = [
            ConnectorAsset(
                id=str(p).strip("/"),
                name=str(p).strip("/").rsplit("/", 1)[-1],
                kind="folder",
                path=str(p).strip("/"),
                can_browse=True,
            )
            for p in prefixes
            if p
        ]
        for blob in blobs:
            key = str(getattr(blob, "name", "") or "")
            if not key or key == prefix:
                continue
            ext = Path(key).suffix.lower()
            previewable = ext in SUPPORTED_TABULAR_EXTENSIONS
            assets.append(
                ConnectorAsset(
                    id=key,
                    name=key.rsplit("/", 1)[-1],
                    kind="object",
                    path=key,
                    can_preview=previewable,
                    can_select=previewable,
                    metadata={
                        "size_bytes": int(getattr(blob, "size", 0) or 0),
                        "format": ext.lstrip("."),
                    },
                )
            )
        return assets

    def _browse_azure_blobs(
        self, installation: ConnectorInstallation, path: str
    ) -> list[ConnectorAsset]:
        container_client, _account, _container = self._azure_container_client(installation)
        prefix = self._object_browse_prefix(installation, path)
        try:
            items = list(container_client.walk_blobs(name_starts_with=prefix, delimiter="/"))[:200]
        except Exception as exc:
            raise ConnectorInstallationError(
                "Azure Blob container could not be listed. Verify container permissions."
            ) from exc
        assets: list[ConnectorAsset] = []
        for item in items:
            name = str(getattr(item, "name", "") or "")
            if not name or name == prefix:
                continue
            if name.endswith("/"):
                clean = name.strip("/")
                assets.append(
                    ConnectorAsset(
                        id=clean,
                        name=clean.rsplit("/", 1)[-1],
                        kind="folder",
                        path=clean,
                        can_browse=True,
                    )
                )
            else:
                ext = Path(name).suffix.lower()
                previewable = ext in SUPPORTED_TABULAR_EXTENSIONS
                assets.append(
                    ConnectorAsset(
                        id=name,
                        name=name.rsplit("/", 1)[-1],
                        kind="object",
                        path=name,
                        can_preview=previewable,
                        can_select=previewable,
                        metadata={
                            "size_bytes": int(getattr(item, "size", 0) or 0),
                            "format": ext.lstrip("."),
                        },
                    )
                )
        return assets

    # -----------------------------------------------------------------------
    # Object storage previews & clients
    # -----------------------------------------------------------------------

    def _object_browse_prefix(self, installation: ConnectorInstallation, path: str) -> str:
        base_prefix = installation.configuration.get("prefix", "").strip("/")
        requested = path.strip("/")
        if (
            requested
            and base_prefix
            and not (requested == base_prefix or requested.startswith(f"{base_prefix}/"))
        ):
            raise ConnectorInstallationError(
                "The requested object path is outside the configured prefix."
            )
        current = requested or base_prefix
        return f"{current}/" if current else ""

    def _validated_object_key(self, installation: ConnectorInstallation, asset_id: str) -> str:
        key = asset_id.strip("/")
        base_prefix = installation.configuration.get("prefix", "").strip("/")
        if base_prefix and not key.startswith(f"{base_prefix}/"):
            raise ConnectorInstallationError(
                "The selected object is outside the configured prefix."
            )
        if not key or ".." in Path(key).parts:
            raise ConnectorInstallationError("Invalid cloud object key.")
        return key

    def _preview_s3_object(
        self,
        installation: ConnectorInstallation,
        asset_id: str,
        limit: int,
    ) -> tuple[list[WarehouseColumn], list[dict[str, Any]]]:
        key = self._validated_object_key(installation, asset_id)
        suffix = Path(key).suffix.lower()
        if suffix not in SUPPORTED_TABULAR_EXTENSIONS:
            raise ConnectorInstallationError(
                "Object preview supports CSV, TSV, Parquet, JSONL, and XLSX files."
            )
        client, bucket = self._s3_client(installation)
        try:
            if suffix in {".csv", ".tsv"}:
                response = client.get_object(Bucket=bucket, Key=key, Range="bytes=0-1048575")
            else:
                response = client.get_object(Bucket=bucket, Key=key)
            body = response["Body"]
            payload = body.read() if hasattr(body, "read") else bytes(body)
        except Exception as exc:
            raise ConnectorInstallationError(
                "The selected object could not be read. Verify object permissions."
            ) from exc
        return _preview_object_bytes(payload, suffix, limit)

    def _preview_gcs_object(
        self,
        installation: ConnectorInstallation,
        asset_id: str,
        limit: int,
    ) -> tuple[list[WarehouseColumn], list[dict[str, Any]]]:
        key = self._validated_object_key(installation, asset_id)
        suffix = Path(key).suffix.lower()
        if suffix not in SUPPORTED_TABULAR_EXTENSIONS:
            raise ConnectorInstallationError(
                "Object preview supports CSV, TSV, Parquet, JSONL, and XLSX files."
            )
        client, bucket_name = self._gcs_client(installation)
        try:
            blob = client.bucket(bucket_name).blob(key)
            if suffix in {".csv", ".tsv"}:
                payload = blob.download_as_bytes(start=0, end=1048575, raw_download=True)
            else:
                payload = blob.download_as_bytes()
        except Exception as exc:
            raise ConnectorInstallationError(
                "The selected GCS object could not be read. Verify object permissions."
            ) from exc
        return _preview_object_bytes(payload, suffix, limit)

    def _preview_azure_blob(
        self,
        installation: ConnectorInstallation,
        asset_id: str,
        limit: int,
    ) -> tuple[list[WarehouseColumn], list[dict[str, Any]]]:
        key = self._validated_object_key(installation, asset_id)
        suffix = Path(key).suffix.lower()
        if suffix not in SUPPORTED_TABULAR_EXTENSIONS:
            raise ConnectorInstallationError(
                "Blob preview supports CSV, TSV, Parquet, JSONL, and XLSX files."
            )
        container_client, _account, _container = self._azure_container_client(installation)
        try:
            blob_client = container_client.get_blob_client(key)
            if suffix in {".csv", ".tsv"}:
                payload = blob_client.download_blob(offset=0, length=1048576).readall()
            else:
                payload = blob_client.download_blob(offset=0, length=32 * 1024 * 1024).readall()
        except Exception as exc:
            raise ConnectorInstallationError(
                "The selected Azure blob could not be read. Verify blob permissions."
            ) from exc
        return _preview_object_bytes(payload, suffix, limit)

    def _s3_client(self, installation: ConnectorInstallation):
        try:
            import boto3
        except ImportError as exc:
            raise ConnectorInstallationError(
                "Object browsing requires boto3 (install cloud-inputs extra)."
            ) from exc
        configuration = installation.configuration
        bucket = configuration.get("bucket", "").strip()
        if not bucket:
            raise ConnectorInstallationError("Object storage requires a bucket.")
        effective_env = self._registry.resolve_installation_environment(installation)
        options: dict[str, Any] = {}
        endpoint = (
            configuration.get("endpoint_url", "").strip()
            or effective_env.get("AWS_S3_ENDPOINT_URL", "").strip()
        )
        region = (
            configuration.get("region", "").strip()
            or effective_env.get("AWS_DEFAULT_REGION", "").strip()
        )
        access_key = effective_env.get("AWS_ACCESS_KEY_ID") or effective_env.get(
            "AEAI_ARTIFACT_S3_ACCESS_KEY_ID"
        )
        secret_key = effective_env.get("AWS_SECRET_ACCESS_KEY") or effective_env.get(
            "AEAI_ARTIFACT_S3_SECRET_ACCESS_KEY"
        )
        session_token = effective_env.get("AWS_SESSION_TOKEN")
        if endpoint:
            options["endpoint_url"] = endpoint
        if region:
            options["region_name"] = region
        if access_key:
            options["aws_access_key_id"] = access_key
        if secret_key:
            options["aws_secret_access_key"] = secret_key
        if session_token:
            options["aws_session_token"] = session_token
        return boto3.client("s3", **options), bucket

    def _gcs_client(self, installation: ConnectorInstallation):
        try:
            from google.cloud import storage
        except ImportError as exc:
            raise ConnectorInstallationError("GCS browsing requires google-cloud-storage.") from exc
        bucket = installation.configuration.get("bucket", "").strip()
        if not bucket:
            raise ConnectorInstallationError("GCS connector requires a bucket name.")
        effective_env = self._registry.resolve_installation_environment(installation)
        project = (
            installation.configuration.get("project_id", "").strip()
            or effective_env.get("GCP_PROJECT_ID", "").strip()
            or None
        )
        sa_json = effective_env.get("GCP_SERVICE_ACCOUNT_JSON", "").strip()
        sa_path = effective_env.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        credentials = None
        if sa_json:
            from google.oauth2 import service_account

            credentials = service_account.Credentials.from_service_account_info(json.loads(sa_json))
        elif sa_path:
            from google.oauth2 import service_account

            credentials = service_account.Credentials.from_service_account_file(sa_path)
        return storage.Client(project=project, credentials=credentials), bucket

    def _azure_container_client(self, installation: ConnectorInstallation):
        try:
            from azure.storage.blob import BlobServiceClient
        except ImportError as exc:
            raise ConnectorInstallationError(
                "Azure Blob browsing requires azure-storage-blob."
            ) from exc
        account = installation.configuration.get("account_name", "").strip()
        container = installation.configuration.get("container", "").strip()
        if not account or not container:
            raise ConnectorInstallationError(
                "Azure Blob connector requires account_name and container."
            )
        effective_env = self._registry.resolve_installation_environment(installation)
        conn_str = effective_env.get("AZURE_STORAGE_CONNECTION_STRING", "").strip()
        account_key = effective_env.get("AZURE_STORAGE_ACCOUNT_KEY", "").strip()
        if conn_str:
            service = BlobServiceClient.from_connection_string(conn_str)
        elif account_key:
            service = BlobServiceClient(
                account_url=f"https://{account}.blob.core.windows.net",
                credential=account_key,
            )
        else:
            from azure.identity import DefaultAzureCredential

            service = BlobServiceClient(
                account_url=f"https://{account}.blob.core.windows.net",
                credential=DefaultAzureCredential(),
            )
        return service.get_container_client(container), account, container

    # -----------------------------------------------------------------------
    # Local & Warehouse references
    # -----------------------------------------------------------------------

    def _local_root(self, installation: ConnectorInstallation) -> Path:
        value = installation.configuration.get("dataset_root", "").strip()
        if not value:
            raise ConnectorInstallationError(
                "Set a dataset root on this installation before browsing local files."
            )
        return Path(value).expanduser().resolve()

    def _local_asset(self, installation: ConnectorInstallation, asset_id: str) -> Path:
        path = self._safe_child(self._local_root(installation), asset_id)
        if not path.is_file():
            raise ConnectorInstallationError("Selected dataset file is not reachable.")
        return path

    @staticmethod
    def _safe_child(root: Path, relative: str) -> Path:
        candidate = (root / relative).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ConnectorInstallationError("Dataset path escapes the configured root.") from exc
        return candidate

    @staticmethod
    def _sqlite_connector(installation: ConnectorInstallation) -> SqliteWarehouseConnector:
        return SqliteWarehouseConnector(installation.configuration.get("database_path", ""))

    @staticmethod
    def _duckdb_connector(installation: ConnectorInstallation) -> DuckDBWarehouseConnector:
        return DuckDBWarehouseConnector(installation.configuration.get("database_path", ""))

    def _snowflake_connector(
        self, installation: ConnectorInstallation
    ) -> SnowflakeWarehouseConnector:
        return SnowflakeWarehouseConnector.from_env(
            self._registry.resolve_installation_environment(installation)
        )

    def _postgres_connector(
        self, installation: ConnectorInstallation
    ) -> PostgresWarehouseConnector:
        return PostgresWarehouseConnector.from_env(
            self._registry.resolve_installation_environment(installation)
        )

    def _mysql_connector(self, installation: ConnectorInstallation) -> MySQLWarehouseConnector:
        return MySQLWarehouseConnector.from_env(
            self._registry.resolve_installation_environment(installation)
        )

    def _bigquery_connector(
        self, installation: ConnectorInstallation
    ) -> BigQueryWarehouseConnector:
        return BigQueryWarehouseConnector.from_env(
            self._registry.resolve_installation_environment(installation)
        )

    def _databricks_connector(
        self, installation: ConnectorInstallation
    ) -> DatabricksWarehouseConnector:
        return DatabricksWarehouseConnector.from_env(
            self._registry.resolve_installation_environment(installation)
        )

    @staticmethod
    def _sqlite_reference(
        installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        if not _SAFE_IDENTIFIER.fullmatch(asset_id):
            raise ConnectorInstallationError("Selected SQLite table name is not supported.")
        return WarehouseDatasetReference(
            source="sqlite",
            table=asset_id,
            database_path=installation.configuration.get("database_path"),
        )

    @staticmethod
    def _duckdb_reference(
        installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        if not _SAFE_IDENTIFIER.fullmatch(asset_id):
            raise ConnectorInstallationError("Selected DuckDB table name is not supported.")
        return WarehouseDatasetReference(
            source="duckdb",
            table=asset_id,
            database_path=installation.configuration.get("database_path"),
        )

    @staticmethod
    def _snowflake_reference(
        installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        parts = asset_id.split("/")
        if len(parts) != 3 or any(not _SAFE_IDENTIFIER.fullmatch(part) for part in parts):
            raise ConnectorInstallationError("Select a valid Snowflake table from the catalog.")
        database, schema, table = parts
        allowed = installation.configuration
        if database != allowed.get("database") or schema != allowed.get("schema"):
            raise ConnectorInstallationError(
                "The selected Snowflake table is outside this installation."
            )
        return WarehouseDatasetReference(
            source="snowflake",
            database=database,
            schema=schema,
            table=table,
            credential_profile_id="snowflake-default",
        )

    def _postgres_reference(
        self, installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        parts = [p for p in asset_id.split("/") if p]
        table = parts[-1] if parts else ""
        if not _SAFE_IDENTIFIER.fullmatch(table):
            raise ConnectorInstallationError("Select a valid PostgreSQL table from the catalog.")
        connector = self._postgres_connector(installation)
        schema = parts[-2] if len(parts) >= 2 else connector.settings.schema
        database = parts[-3] if len(parts) >= 3 else connector.settings.database
        return WarehouseDatasetReference(
            source="postgres",
            database=database,
            schema=schema,
            table=table,
            credential_profile_id="postgres-default",
        )

    def _mysql_reference(
        self, installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        parts = [p for p in asset_id.split("/") if p]
        table = parts[-1] if parts else ""
        if not _SAFE_IDENTIFIER.fullmatch(table):
            raise ConnectorInstallationError("Select a valid MySQL table from the catalog.")
        connector = self._mysql_connector(installation)
        database = parts[-2] if len(parts) >= 2 else connector.settings.database
        return WarehouseDatasetReference(
            source="mysql",
            database=database,
            table=table,
            credential_profile_id="mysql-default",
        )

    def _bigquery_reference(
        self, installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        parts = [p for p in asset_id.split("/") if p]
        table = parts[-1] if parts else ""
        if not _SAFE_HYPHEN_IDENTIFIER.fullmatch(table):
            raise ConnectorInstallationError("Select a valid BigQuery table from the catalog.")
        connector = self._bigquery_connector(installation)
        dataset = parts[-2] if len(parts) >= 2 else connector.settings.dataset
        project = parts[-3] if len(parts) >= 3 else connector.settings.project_id
        return WarehouseDatasetReference(
            source="bigquery",
            database=project,
            schema=dataset,
            table=table,
            credential_profile_id="bigquery-default",
        )

    def _databricks_reference(
        self, installation: ConnectorInstallation, asset_id: str
    ) -> WarehouseDatasetReference:
        parts = [p for p in asset_id.split("/") if p]
        table = parts[-1] if parts else ""
        if not _SAFE_IDENTIFIER.fullmatch(table):
            raise ConnectorInstallationError("Select a valid Databricks table from the catalog.")
        connector = self._databricks_connector(installation)
        schema = parts[-2] if len(parts) >= 2 else connector.settings.schema
        catalog = parts[-3] if len(parts) >= 3 else connector.settings.catalog
        return WarehouseDatasetReference(
            source="databricks",
            database=catalog,
            schema=schema,
            table=table,
            credential_profile_id="databricks-default",
        )


def _preview_tabular_file(
    path: Path, limit: int
) -> tuple[list[WarehouseColumn], list[dict[str, Any]]]:
    ext = path.suffix.lower()
    if ext not in SUPPORTED_TABULAR_EXTENSIONS:
        raise ConnectorInstallationError(
            "Preview supports CSV, TSV, Parquet, JSONL, and XLSX files."
        )
    if ext in {".csv", ".tsv"}:
        delimiter = "\t" if ext == ".tsv" else ","
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=delimiter)
            rows = [dict(row) for _, row in zip(range(limit), reader, strict=False)]
        names = list(rows[0]) if rows else list(reader.fieldnames or [])
        columns = [WarehouseColumn(name=name, data_type="unknown") for name in names]
        return columns, rows

    adapter = DuckDBDatasetAdapter.from_path(path)
    rows = adapter.preview(limit=limit)
    columns = [WarehouseColumn(name=col, data_type="unknown") for col in adapter.columns()]
    return columns, rows


def _preview_object_bytes(
    payload: bytes, suffix: str, limit: int
) -> tuple[list[WarehouseColumn], list[dict[str, Any]]]:
    if suffix in {".csv", ".tsv"}:
        reader = csv.DictReader(
            io.StringIO(payload.decode("utf-8-sig", errors="replace")),
            delimiter="\t" if suffix == ".tsv" else ",",
        )
        rows = [dict(row) for _, row in zip(range(limit), reader, strict=False)]
        columns = [
            WarehouseColumn(name=name, data_type="unknown") for name in (reader.fieldnames or [])
        ]
        return columns, rows

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
        tmp.write(payload)
        tmp.flush()
        return _preview_tabular_file(Path(tmp.name), limit)


def _now() -> datetime:
    return datetime.now().astimezone()


_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SAFE_HYPHEN_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
