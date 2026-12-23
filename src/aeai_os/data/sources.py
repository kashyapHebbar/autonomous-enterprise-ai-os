from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Any, Literal
from uuid import uuid4

import sqlalchemy as sa

from aeai_os.connectors import ConnectorRegistry
from aeai_os.data.cloud import CloudError, parse_ref
from aeai_os.data.warehouse import (
    SnowflakeWarehouseConnector,
    WarehouseConnectorError,
    default_warehouse_registry,
    warehouse_reference_from_metadata,
)
from aeai_os.observability.tracing import start_span
from aeai_os.security.redaction import redact_uri, redact_value
from aeai_os.security.workspaces import allowed_file, deployed
from aeai_os.storage.job_schema_v1 import sources as catalog

DataSourceType = Literal[
    "local_file",
    "sqlite",
    "duckdb",
    "snowflake",
    "postgres",
    "mysql",
    "bigquery",
    "databricks",
    "cloud",
    "s3_object",
    "gcs_object",
    "azure_blob",
]
ValidationStatus = Literal["ok", "invalid"]
ALLOWED_LOCAL_DATASET_EXTENSIONS = {
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".ndjson",
    ".parquet",
    ".xlsx",
}
WAREHOUSE_DATA_SOURCE_TYPES = {
    "sqlite",
    "duckdb",
    "snowflake",
    "postgres",
    "mysql",
    "bigquery",
    "databricks",
}
OBJECT_INSTALLATION_SOURCE_TYPES = {"s3_object", "gcs_object", "azure_blob"}


@dataclass(frozen=True)
class DataSourceValidationResult:
    status: ValidationStatus
    message: str
    checked_at: datetime
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DataSourceRecord:
    id: str
    name: str
    source_type: DataSourceType
    connector_id: str
    credential_profile_id: str | None
    dataset_uri: str
    owner: str
    organization_id: str
    workspace_id: str
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    latest_validation: DataSourceValidationResult | None = None

    def dataset_metadata(self) -> dict[str, Any]:
        base_metadata = dict(self.metadata)
        source = "warehouse" if self.source_type in WAREHOUSE_DATA_SOURCE_TYPES else "reference"
        dataset_format = (
            self.source_type
            if self.source_type in WAREHOUSE_DATA_SOURCE_TYPES
            else _local_format(self.dataset_uri)
        )
        return {
            **base_metadata,
            "source": source,
            "format": dataset_format,
            "data_source_id": self.id,
            "data_source_name": self.name,
            "data_source_type": self.source_type,
            "connector_id": self.connector_id,
            "credential_profile_id": self.credential_profile_id,
            "owner": self.owner,
            "organization_id": self.organization_id,
            "workspace_id": self.workspace_id,
        }


class DataSourceNotFoundError(KeyError):
    pass


class DataSourceAlreadyExistsError(ValueError):
    pass


class DataSourceValidationError(ValueError):
    def __init__(self, result: DataSourceValidationResult) -> None:
        super().__init__(result.message)
        self.result = result


class DataSourceRegistry:
    def __init__(
        self,
        *,
        connector_registry: ConnectorRegistry,
        env: Mapping[str, str] | None = None,
        engine: sa.Engine | None = None,
    ) -> None:
        self._connector_registry = connector_registry
        self._env = env
        self._sources: dict[tuple[str, str, str], DataSourceRecord] = {}
        self._engine = (
            engine if engine is not None and engine.dialect.name == "postgresql" else None
        )
        self._lock = RLock()
        # Upgrade 11: opt-in local-file catalog. Never persist warehouse secrets.
        catalog_env = env if env is not None else os.environ
        catalog_setting = catalog_env.get("AEAI_LOCAL_SOURCE_CATALOG_PATH", "").strip()
        self._local_catalog_path = (
            Path(catalog_setting).expanduser() if catalog_setting and self._engine is None else None
        )
        self._load_local_catalog()

    def _persist(self, record: DataSourceRecord, *, create: bool = False) -> None:
        key = _source_key(record.id, record.organization_id, record.workspace_id)
        if self._engine is None:
            if create and key in self._sources:
                raise DataSourceAlreadyExistsError(f"Data source already exists: {record.id}")
            self._sources[key] = record
            self._save_local_catalog()
            return
        if (
            redact_uri(record.dataset_uri) != record.dataset_uri
            or redact_value(record.metadata) != record.metadata
        ):
            raise ValueError("Register only a credential-free source and a connector reference.")
        identity = dict(
            id=record.id, organization_id=record.organization_id, workspace_id=record.workspace_id
        )
        document = asdict(record)
        for field_name in identity:
            document.pop(field_name)
        document["created_at"] = record.created_at.isoformat()
        document["updated_at"] = record.updated_at.isoformat()
        if record.latest_validation:
            document["latest_validation"] = redact_value(document["latest_validation"])
            document["latest_validation"]["checked_at"] = (
                record.latest_validation.checked_at.isoformat()
            )
        try:
            with self._engine.begin() as db:
                stmt = (
                    catalog.insert().values(**identity)
                    if create
                    else catalog.update().filter_by(**identity)
                )
                db.execute(stmt.values(document=document))
        except sa.exc.IntegrityError as exc:
            raise DataSourceAlreadyExistsError(f"Data source already exists: {record.id}") from exc

    @staticmethod
    def _decode(row) -> DataSourceRecord:
        fields = dict(row["document"])
        for key in ("created_at", "updated_at"):
            fields[key] = datetime.fromisoformat(fields[key])
        validation = fields.get("latest_validation")
        if validation:
            validation["checked_at"] = datetime.fromisoformat(validation["checked_at"])
            fields["latest_validation"] = DataSourceValidationResult(**validation)
        return DataSourceRecord(
            id=row["id"],
            organization_id=row["organization_id"],
            workspace_id=row["workspace_id"],
            **fields,
        )

    def _load_local_catalog(self) -> None:
        path = self._local_catalog_path
        if path is None or not path.exists():
            return
        if path.is_symlink() or path.stat().st_size > 1024 * 1024:
            raise ValueError("Local source catalog must be a small regular file.")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("version") != 1:
                raise ValueError("Unsupported local source catalog format.")
            records = payload.get("sources")
            if not isinstance(records, list) or len(records) > 500:
                raise ValueError("Local source catalog contains invalid records.")
            for raw in records:
                if not isinstance(raw, dict) or raw.get("source_type") not in {
                    "local_file",
                    "cloud",
                }:
                    continue
                record = DataSourceRecord(
                    id=str(raw["id"]),
                    name=str(raw["name"]),
                    source_type=raw["source_type"],
                    connector_id=_default_connector_id(raw["source_type"]),
                    credential_profile_id=None,
                    dataset_uri=str(raw["dataset_uri"]),
                    owner=str(raw["owner"]),
                    organization_id=str(raw["organization_id"]),
                    workspace_id=str(raw["workspace_id"]),
                    metadata={},
                    created_at=datetime.fromisoformat(raw["created_at"]),
                    updated_at=datetime.fromisoformat(raw["updated_at"]),
                )
                self._sources[
                    _source_key(record.id, record.organization_id, record.workspace_id)
                ] = record
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError("Local source catalog could not be loaded safely.") from exc

    def _save_local_catalog(self) -> None:
        path = self._local_catalog_path
        if path is None:
            return
        if path.is_symlink():
            raise ValueError("Refusing to write through a local catalog symlink.")
        items = [
            {
                "id": x.id,
                "name": x.name,
                "source_type": x.source_type,
                "dataset_uri": x.dataset_uri,
                "owner": x.owner,
                "organization_id": x.organization_id,
                "workspace_id": x.workspace_id,
                "created_at": x.created_at.isoformat(),
                "updated_at": x.updated_at.isoformat(),
            }
            for x in self._sources.values()
            if x.source_type in {"local_file", "cloud"}
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        if len(items) > 500:
            raise ValueError("Local source catalog has reached its configured limit.")
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        content = json.dumps({"version": 1, "sources": items}, ensure_ascii=False)
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            os.chmod(path, 0o600)
        finally:
            temporary.unlink(missing_ok=True)

    def register(
        self,
        *,
        data_source_id: str,
        name: str,
        source_type: DataSourceType,
        dataset_uri: str,
        owner: str,
        organization_id: str = "local-org",
        workspace_id: str = "default",
        connector_id: str | None = None,
        credential_profile_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> DataSourceRecord:
        normalized_id = _normalize_id(data_source_id)
        normalized_name = _normalize_required(name, "Data source name")
        normalized_owner = _normalize_required(owner, "Data source owner")
        normalized_uri = _normalize_required(dataset_uri, "Dataset URI")
        normalized_metadata = dict(metadata or {})
        normalized_organization = _normalize_required(organization_id, "Organization id")
        normalized_workspace = _normalize_required(workspace_id, "Workspace id")
        source_key = _source_key(normalized_id, normalized_organization, normalized_workspace)
        resolved_connector_id = connector_id or _default_connector_id(source_type)
        resolved_profile_id = credential_profile_id or _default_credential_profile_id(source_type)
        with self._lock:
            if source_key in self._sources:
                raise DataSourceAlreadyExistsError(f"Data source already exists: {normalized_id}")
        now = _now()
        record = DataSourceRecord(
            id=normalized_id,
            name=normalized_name,
            source_type=source_type,
            connector_id=resolved_connector_id,
            credential_profile_id=resolved_profile_id,
            dataset_uri=normalized_uri,
            owner=normalized_owner,
            organization_id=normalized_organization,
            workspace_id=normalized_workspace,
            metadata=normalized_metadata,
            created_at=now,
            updated_at=now,
        )
        validation = self.validate_record(record)
        if validation.status != "ok":
            raise DataSourceValidationError(validation)
        stored = replace(record, latest_validation=validation)
        with self._lock:
            self._persist(stored, create=True)
            return stored

    def list_sources(
        self, organization_id: str | None = None, workspace_id: str | None = None
    ) -> list[DataSourceRecord]:
        if self._engine is not None:
            if not organization_id or not workspace_id:
                raise ValueError("Shared source catalog requires a workspace.")
            stmt = sa.select(catalog).filter_by(
                organization_id=organization_id, workspace_id=workspace_id
            )
            with self._engine.connect() as db:
                records = [self._decode(row) for row in db.execute(stmt).mappings()]
                return sorted(records, key=lambda source: source.created_at)
        with self._lock:
            sources = self._sources.values()
            if organization_id is not None:
                sources = (
                    source for source in sources if source.organization_id == organization_id
                )
            if workspace_id is not None:
                sources = (source for source in sources if source.workspace_id == workspace_id)
            return sorted(sources, key=lambda source: source.created_at)

    def get(
        self,
        data_source_id: str,
        organization_id: str = "local-org",
        workspace_id: str = "default",
    ) -> DataSourceRecord:
        normalized_id = _normalize_id(data_source_id)
        if self._engine is not None:
            stmt = sa.select(catalog).filter_by(
                organization_id=organization_id, workspace_id=workspace_id, id=normalized_id
            )
            with self._engine.connect() as db:
                row = db.execute(stmt).mappings().first()
                if row is None:
                    raise DataSourceNotFoundError(f"Data source not found: {data_source_id}")
                return self._decode(row)
        with self._lock:
            try:
                return self._sources[_source_key(normalized_id, organization_id, workspace_id)]
            except KeyError as exc:
                raise DataSourceNotFoundError(f"Data source not found: {data_source_id}") from exc

    def validate(
        self,
        data_source_id: str,
        organization_id: str = "local-org",
        workspace_id: str = "default",
    ) -> DataSourceValidationResult:
        with self._lock:
            source = self.get(data_source_id, organization_id, workspace_id)
            validation = self.validate_record(source)
            self._persist(
                replace(
                    source,
                    latest_validation=validation,
                    updated_at=_now(),
                )
            )
            return validation

    def validate_for_execution(
        self,
        data_source_id: str,
        organization_id: str = "local-org",
        workspace_id: str = "default",
    ) -> DataSourceRecord:
        source = self.get(data_source_id, organization_id, workspace_id)
        validation = self.validate_record(source)
        if validation.status != "ok":
            raise DataSourceValidationError(validation)
        with self._lock:
            updated = replace(source, latest_validation=validation, updated_at=_now())
            self._persist(updated)
            return updated

    def validate_record(
        self,
        source: DataSourceRecord,
    ) -> DataSourceValidationResult:
        with start_span(
            "connector.data_source.validate",
            {
                "data_source.id": source.id,
                "data_source.type": source.source_type,
                "connector.id": source.connector_id,
                "credential_profile.id": source.credential_profile_id,
            },
        ) as span:
            if source.source_type == "local_file":
                if deployed() and not allowed_file(
                    source.dataset_uri, source.organization_id, source.workspace_id
                ):
                    return _invalid("Source is outside this workspace.", {})
                result = _validate_local_file_source(source)
            elif source.source_type == "cloud":
                try:
                    ref = parse_ref(source.dataset_uri, source.organization_id, source.workspace_id)
                    result = _ok(
                        "Location allowed. Object access checked at run creation.",
                        {"provider": ref.scheme},
                    )
                except CloudError as exc:
                    result = _invalid(str(exc), {})
            elif source.source_type in {"sqlite", "duckdb"}:
                result = _validate_local_warehouse_source(source)
            elif source.source_type == "snowflake":
                result = self._validate_snowflake_source(source)
            elif source.source_type in {"postgres", "mysql", "bigquery", "databricks"}:
                result = self._validate_enterprise_warehouse_source(source)
            elif source.source_type in OBJECT_INSTALLATION_SOURCE_TYPES:
                result = self._validate_object_installation_source(source)
            else:
                result = _invalid(
                    f"Unsupported data source type: {source.source_type}.",
                    {"source_type": source.source_type},
                )
            span.set_attribute("validation.status", result.status)
            span.set_attribute("validation.message", result.message)
            if result.status == "invalid":
                span.set_attribute("error", True)
            return result

    def _validate_snowflake_source(
        self,
        source: DataSourceRecord,
    ) -> DataSourceValidationResult:
        installation_id = str(source.metadata.get("installation_id") or "").strip()
        if installation_id:
            return self._validate_installed_snowflake_source(source, installation_id)
        try:
            health = self._connector_registry.health(source.connector_id)
        except KeyError as exc:
            return _invalid(str(exc), {"connector_id": source.connector_id})
        if health.status != "ok":
            return _invalid(
                "Snowflake source is not configured. " + health.message,
                {"connector_id": source.connector_id, **health.details},
            )
        try:
            reference = warehouse_reference_from_metadata(
                source.dataset_uri,
                _warehouse_metadata(source),
            )
        except WarehouseConnectorError as exc:
            return _invalid(str(exc), {"connector_id": source.connector_id})
        relation = reference.qualified_table if reference.table else "query"
        return _ok(
            "Snowflake source configuration is valid.",
            {
                "connector_id": source.connector_id,
                "credential_profile_id": source.credential_profile_id,
                "relation": relation,
            },
        )

    def _validate_installed_snowflake_source(
        self,
        source: DataSourceRecord,
        installation_id: str,
    ) -> DataSourceValidationResult:
        try:
            installation = self._connector_registry.get_installation(
                installation_id, source.organization_id
            )
            if installation.workspace_id not in {None, source.workspace_id}:
                raise ValueError("Connector installation is not available in this workspace.")
            effective_env = self._connector_registry.resolve_installation_environment(installation)
            reference = warehouse_reference_from_metadata(
                source.dataset_uri,
                _warehouse_metadata(source),
            )
            columns = SnowflakeWarehouseConnector.from_env(effective_env).describe(reference)
        except (KeyError, ValueError, WarehouseConnectorError) as exc:
            return _invalid(
                "Snowflake source could not be reached through the saved connection. " + str(exc),
                {"connector_id": source.connector_id, "installation_id": installation_id},
            )
        return _ok(
            "Snowflake source is reachable through the saved connection.",
            {
                "connector_id": source.connector_id,
                "installation_id": installation_id,
                "column_count": len(columns),
                "columns": [column.name for column in columns],
            },
        )

    def _validate_enterprise_warehouse_source(
        self,
        source: DataSourceRecord,
    ) -> DataSourceValidationResult:
        label = {
            "postgres": "PostgreSQL",
            "mysql": "MySQL",
            "bigquery": "BigQuery",
            "databricks": "Databricks",
        }.get(source.source_type, source.source_type.title())
        installation_id = str(source.metadata.get("installation_id") or "").strip()
        if installation_id:
            try:
                from aeai_os.connectors.explorer import ConnectorExplorer

                installation = self._connector_registry.get_installation(
                    installation_id, source.organization_id
                )
                if installation.workspace_id not in {None, source.workspace_id}:
                    raise ValueError("Connector installation is not available in this workspace.")
                reference = warehouse_reference_from_metadata(
                    source.dataset_uri,
                    _warehouse_metadata(source),
                )
                connector = ConnectorExplorer(self._connector_registry).warehouse_connector(
                    installation
                )
                columns = connector.describe(reference)
            except (KeyError, ValueError, WarehouseConnectorError) as exc:
                return _invalid(
                    f"{label} source could not be reached through the saved connection. {exc}",
                    {"connector_id": source.connector_id, "installation_id": installation_id},
                )
            return _ok(
                f"{label} source is reachable through the saved connection.",
                {
                    "connector_id": source.connector_id,
                    "installation_id": installation_id,
                    "column_count": len(columns),
                    "columns": [column.name for column in columns],
                },
            )

        try:
            health = self._connector_registry.health(source.connector_id)
        except KeyError as exc:
            return _invalid(str(exc), {"connector_id": source.connector_id})
        if health.status != "ok":
            return _invalid(
                f"{label} source is not configured. " + health.message,
                {"connector_id": source.connector_id, **health.details},
            )
        try:
            reference = warehouse_reference_from_metadata(
                source.dataset_uri,
                _warehouse_metadata(source),
            )
        except WarehouseConnectorError as exc:
            return _invalid(str(exc), {"connector_id": source.connector_id})
        relation = reference.qualified_table if reference.table else "query"
        return _ok(
            f"{label} source configuration is valid.",
            {
                "connector_id": source.connector_id,
                "credential_profile_id": source.credential_profile_id,
                "relation": relation,
            },
        )

    def _validate_object_installation_source(
        self,
        source: DataSourceRecord,
    ) -> DataSourceValidationResult:
        installation_id = str(source.metadata.get("installation_id") or "").strip()
        asset_id = str(source.metadata.get("asset_id") or source.metadata.get("key") or "").strip()
        if not installation_id or not asset_id:
            return _invalid(
                "Cloud object source requires an authorized connector installation and asset key.",
                {"source_type": source.source_type},
            )
        try:
            installation = self._connector_registry.get_installation(
                installation_id, source.organization_id
            )
            if installation.workspace_id not in {None, source.workspace_id}:
                raise ValueError("Connector installation is not available in this workspace.")
        except (KeyError, ValueError) as exc:
            return _invalid(
                f"Cloud object installation is unavailable: {exc}",
                {"installation_id": installation_id},
            )
        return _ok(
            "Cloud object dataset is bound to an authorized connector installation.",
            {
                "connector_id": source.connector_id,
                "installation_id": installation_id,
                "asset_id": asset_id,
            },
        )


def _validate_local_file_source(source: DataSourceRecord) -> DataSourceValidationResult:
    path = Path(source.dataset_uri).expanduser()
    extension = path.suffix.lower()
    if extension not in ALLOWED_LOCAL_DATASET_EXTENSIONS:
        return _invalid(
            "Local dataset must be one of: csv, tsv, json, jsonl, parquet, xlsx.",
            {"dataset_uri": source.dataset_uri, "extension": extension},
        )
    if not path.exists():
        return _invalid(
            "Local dataset does not exist: "
            f"{path}. Upload or mount the file before registering it.",
            {"dataset_uri": source.dataset_uri},
        )
    if not path.is_file():
        return _invalid(
            f"Local dataset path is not a file: {path}.",
            {"dataset_uri": source.dataset_uri},
        )
    return _ok(
        "Local dataset is reachable.",
        {
            "dataset_uri": str(path),
            "format": _local_format(str(path)),
            "size_bytes": path.stat().st_size,
        },
    )


def _validate_local_warehouse_source(source: DataSourceRecord) -> DataSourceValidationResult:
    label = "DuckDB" if source.source_type == "duckdb" else "SQLite"
    try:
        reference = warehouse_reference_from_metadata(
            source.dataset_uri,
            _warehouse_metadata(source),
        )
        connector = default_warehouse_registry().connector_for_reference(reference)
        columns = connector.describe(reference)
    except WarehouseConnectorError as exc:
        return _invalid(str(exc), {"connector_id": source.connector_id})
    return _ok(
        f"{label} source is reachable.",
        {
            "connector_id": source.connector_id,
            "credential_profile_id": source.credential_profile_id,
            "column_count": len(columns),
            "columns": [column.name for column in columns],
        },
    )


def _warehouse_metadata(source: DataSourceRecord) -> dict[str, Any]:
    warehouse_source = (
        source.source_type if source.source_type in WAREHOUSE_DATA_SOURCE_TYPES else "sqlite"
    )
    return {
        **source.metadata,
        "source": "warehouse",
        "warehouse_source": warehouse_source,
        "credential_profile_id": source.credential_profile_id,
    }


def _default_connector_id(source_type: DataSourceType) -> str:
    defaults = {
        "snowflake": "snowflake-default",
        "sqlite": "sqlite-local",
        "duckdb": "duckdb-local",
        "postgres": "postgres-default",
        "mysql": "mysql-default",
        "bigquery": "bigquery-default",
        "databricks": "databricks-default",
        "cloud": "cloud-object",
        "s3_object": "s3-storage",
        "gcs_object": "gcs-storage",
        "azure_blob": "azure-blob",
    }
    return defaults.get(source_type, "local-file")


def _default_credential_profile_id(source_type: DataSourceType) -> str:
    defaults = {
        "snowflake": "snowflake-default",
        "postgres": "postgres-default",
        "mysql": "mysql-default",
        "bigquery": "bigquery-default",
        "databricks": "databricks-default",
        "cloud": "server-identity",
        "s3_object": "aws-s3-default",
        "gcs_object": "gcp-storage-default",
        "azure_blob": "azure-blob-default",
    }
    return defaults.get(source_type, "local-filesystem")


def _normalize_id(value: str) -> str:
    normalized = value.strip().lower().replace(" ", "-").replace("_", "-")
    if len(normalized) < 3:
        raise ValueError("Data source ID must contain at least 3 characters.")
    allowed = set("abcdefghijklmnopqrstuvwxyz0123456789-")
    if any(character not in allowed for character in normalized):
        raise ValueError("Data source ID can only contain letters, numbers, and hyphens.")
    return normalized


def _source_key(
    data_source_id: str, organization_id: str, workspace_id: str
) -> tuple[str, str, str]:
    return organization_id, workspace_id, data_source_id


def _normalize_required(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label} is required.")
    return normalized


def _local_format(uri: str) -> str:
    return Path(uri).suffix.lower().lstrip(".") or "file"


def _ok(message: str, details: dict[str, Any]) -> DataSourceValidationResult:
    return DataSourceValidationResult(
        status="ok",
        message=message,
        checked_at=_now(),
        details=details,
    )


def _invalid(message: str, details: dict[str, Any]) -> DataSourceValidationResult:
    return DataSourceValidationResult(
        status="invalid",
        message=message,
        checked_at=_now(),
        details=details,
    )


def _now() -> datetime:
    return datetime.now().astimezone()
