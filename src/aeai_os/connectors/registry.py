from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from importlib.util import find_spec
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit
from uuid import uuid4

from aeai_os.security.redaction import redact_text, redact_value
from aeai_os.settings import AppSettings, get_env_secret

ConnectorStatus = Literal["ok", "not_configured", "error"]
InstallationStatus = Literal["ready", "setup_required"]


class ConnectorInstallationError(ValueError):
    pass


class ConnectorInstallationNotFoundError(KeyError):
    pass


@dataclass(frozen=True)
class ConnectorConfigurationField:
    key: str
    label: str
    required: bool = False
    secret: bool = False
    placeholder: str = ""
    description: str = ""
    env_key: str | None = None

    def public_summary(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "required": self.required,
            "secret": self.secret,
            "placeholder": self.placeholder,
            "description": self.description,
        }


@dataclass(frozen=True)
class CredentialProfile:
    id: str
    provider: str
    credential_type: str
    env_keys: tuple[str, ...]
    secret_env_keys: tuple[str, ...] = ()
    alternative_env_groups: tuple[tuple[str, ...], ...] = ()
    description: str = ""

    def public_summary(self, env: Mapping[str, str]) -> dict[str, Any]:
        configured = tuple(key for key in self.env_keys if _has_env_value(env, key))
        missing = tuple(key for key in self.env_keys if not _has_env_value(env, key))
        missing_groups = [
            " or ".join(group)
            for group in self.alternative_env_groups
            if not any(_has_env_value(env, key) for key in group)
        ]
        return {
            "id": self.id,
            "provider": self.provider,
            "credential_type": self.credential_type,
            "description": self.description,
            "configured": not missing and not missing_groups,
            "configured_env_keys": list(configured),
            "missing_env_keys": [*missing, *missing_groups],
            "secret_env_keys": list(self.secret_env_keys),
        }


@dataclass(frozen=True)
class ConnectorHealth:
    connector_id: str
    status: ConnectorStatus
    message: str
    checked_at: datetime
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ConnectorDefinition:
    id: str
    name: str
    provider: str
    kind: str
    credential_profile_id: str | None
    capabilities: tuple[str, ...]
    required_env_keys: tuple[str, ...] = ()
    optional_env_keys: tuple[str, ...] = ()
    configuration_fields: tuple[ConnectorConfigurationField, ...] = ()
    credential_required: bool = False
    auth_methods: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def health(self, env: Mapping[str, str]) -> ConnectorHealth:
        missing = [key for key in self.required_env_keys if not _has_env_value(env, key)]
        status: ConnectorStatus = "not_configured" if missing else "ok"
        message = (
            f"Missing required configuration: {', '.join(missing)}."
            if missing
            else "Connector profile is configured."
        )
        return ConnectorHealth(
            connector_id=self.id,
            status=status,
            message=message,
            checked_at=datetime.now().astimezone(),
            details={
                "provider": self.provider,
                "kind": self.kind,
                "credential_profile_id": self.credential_profile_id,
                "missing_env_keys": missing,
                "configured_env_keys": [
                    key for key in self.required_env_keys if _has_env_value(env, key)
                ],
            },
        )


@dataclass(frozen=True)
class ConnectorInstallation:
    id: str
    connector_id: str
    name: str
    organization_id: str
    workspace_id: str | None
    credential_reference: str | None
    configuration: dict[str, str]
    status: InstallationStatus
    created_by: str
    created_at: datetime
    updated_at: datetime


class ConnectorInstallationStore(Protocol):
    def save(self, installation: ConnectorInstallation) -> ConnectorInstallation: ...

    def list(self, organization_id: str) -> list[ConnectorInstallation]: ...

    def get(self, installation_id: str, organization_id: str) -> ConnectorInstallation: ...


class CredentialResolver(Protocol):
    def resolve(self, reference: str) -> dict[str, str]: ...


class ConnectorRegistry:
    def __init__(
        self,
        connectors: list[ConnectorDefinition],
        credential_profiles: list[CredentialProfile],
        *,
        env: Mapping[str, str] | None = None,
        installation_store: ConnectorInstallationStore | None = None,
        credential_resolver: CredentialResolver | None = None,
        shared_deployment: bool = False,
    ) -> None:
        self._connectors = {connector.id: connector for connector in connectors}
        self._credential_profiles = {profile.id: profile for profile in credential_profiles}
        if installation_store is None:
            from aeai_os.connectors.installations import InMemoryConnectorInstallationRepository

            installation_store = InMemoryConnectorInstallationRepository()
        self._installation_store = installation_store
        self._credential_resolver = credential_resolver
        self._env = os.environ if env is None else env
        self._shared = shared_deployment

    def _authorize(self, installation: ConnectorInstallation) -> None:
        reference = installation.credential_reference
        if reference:
            try:
                uri = urlsplit(reference)
                valid = (
                    uri.scheme in {"env", "aws-secrets", "azure-key-vault", "vault"}
                    and (uri.netloc or uri.path.strip("/"))
                    and not (uri.username or uri.password or uri.query or uri.fragment)
                )
            except ValueError:
                valid = False
            if not valid or redact_text(reference) != reference:
                raise ConnectorInstallationError("Provide a valid credential provider reference.")
        if redact_value(installation.configuration) != installation.configuration:
            raise ConnectorInstallationError("Remove secrets from the connector configuration.")
        if not self._shared:
            return
        # Bind credentials and destination together. Recheck at use time so revocation
        # is effective for installations already in the catalog.
        try:
            grants = json.loads(get_env_secret("AEAI_CONNECTOR_GRANTS", env=self._env) or "[]")
        except ValueError:
            grants = []
        expected = {
            "organization_id": installation.organization_id,
            "workspace_id": installation.workspace_id,
            "connector_id": installation.connector_id,
            "credential_reference": reference,
            "configuration": installation.configuration,
        }
        if not isinstance(grants, list) or expected not in grants:
            raise ConnectorInstallationError("This connection is not enabled for this workspace.")

    def list_connectors(self) -> list[ConnectorDefinition]:
        return sorted(self._connectors.values(), key=lambda connector: connector.id)

    def get_connector(self, connector_id: str) -> ConnectorDefinition:
        try:
            return self._connectors[connector_id]
        except KeyError as exc:
            raise KeyError(f"Connector not found: {connector_id}") from exc

    def list_credential_profiles(self) -> list[dict[str, Any]]:
        return [
            profile.public_summary(self._env)
            for profile in sorted(
                self._credential_profiles.values(),
                key=lambda profile: profile.id,
            )
        ]

    def health(self, connector_id: str) -> ConnectorHealth:
        return self.get_connector(connector_id).health(self._env)

    def create_installation(
        self,
        *,
        connector_id: str,
        name: str,
        organization_id: str,
        workspace_id: str | None,
        credential_reference: str | None,
        configuration: Mapping[str, str],
        created_by: str,
    ) -> ConnectorInstallation:
        connector = self.get_connector(connector_id)
        normalized_configuration = self._validate_installation_configuration(
            connector, configuration
        )
        normalized_credential = _normalize_optional(credential_reference)
        if connector.credential_required and normalized_credential is None:
            raise ConnectorInstallationError(
                f"Connector '{connector_id}' requires a credential reference."
            )
        now = datetime.now().astimezone()
        installation = ConnectorInstallation(
            id=f"conn_{uuid4().hex}",
            connector_id=connector.id,
            name=_normalize_required(name, "Installation name"),
            organization_id=_normalize_required(organization_id, "Organization id"),
            workspace_id=_normalize_optional(workspace_id),
            credential_reference=normalized_credential,
            configuration=normalized_configuration,
            status="ready" if connector.health(self._env).status == "ok" else "setup_required",
            created_by=_normalize_required(created_by, "Creator id"),
            created_at=now,
            updated_at=now,
        )
        self._authorize(installation)
        return self._installation_store.save(installation)

    def list_installations(self, organization_id: str) -> list[ConnectorInstallation]:
        normalized_organization = _normalize_required(organization_id, "Organization id")
        return self._installation_store.list(normalized_organization)

    def get_installation(self, installation_id: str, organization_id: str) -> ConnectorInstallation:
        return self._installation_store.get(installation_id, organization_id)

    def test_installation(self, installation_id: str, organization_id: str) -> ConnectorHealth:
        installation = self.get_installation(installation_id, organization_id)
        connector = self.get_connector(installation.connector_id)
        try:
            effective_env = self.resolve_installation_environment(installation)
        except ConnectorInstallationError as exc:
            return self._record_installation_health(
                installation,
                _credential_error_health(connector, str(exc)),
            )
        return self._record_installation_health(
            installation,
            connector.health(effective_env),
        )

    def resolve_installation_environment(
        self, installation: ConnectorInstallation
    ) -> dict[str, str]:
        self._authorize(installation)
        connector = self.get_connector(installation.connector_id)
        effective_env = {} if self._shared else dict(self._env)
        for config_field in connector.configuration_fields:
            if config_field.env_key and config_field.key in installation.configuration:
                effective_env[config_field.env_key] = installation.configuration[config_field.key]
        if installation.credential_reference:
            if self._credential_resolver is None:
                raise ConnectorInstallationError("No credential provider registry is configured.")
            try:
                effective_env.update(
                    self._credential_resolver.resolve(installation.credential_reference)
                )
            except ValueError as exc:
                raise ConnectorInstallationError(str(exc)) from exc
        if connector.id == "artifact-store":
            if effective_env.get("AWS_ACCESS_KEY_ID"):
                effective_env.setdefault(
                    "AEAI_ARTIFACT_S3_ACCESS_KEY_ID",
                    effective_env["AWS_ACCESS_KEY_ID"],
                )
            if effective_env.get("AWS_SECRET_ACCESS_KEY"):
                effective_env.setdefault(
                    "AEAI_ARTIFACT_S3_SECRET_ACCESS_KEY",
                    effective_env["AWS_SECRET_ACCESS_KEY"],
                )
        return effective_env

    def _record_installation_health(
        self,
        installation: ConnectorInstallation,
        health: ConnectorHealth,
    ) -> ConnectorHealth:
        status: InstallationStatus = "ready" if health.status == "ok" else "setup_required"
        self._installation_store.save(
            replace(
                installation,
                status=status,
                updated_at=datetime.now().astimezone(),
            )
        )
        return health

    def connector_summary(self, connector: ConnectorDefinition) -> dict[str, Any]:
        health = connector.health(self._env)
        return {
            "id": connector.id,
            "name": connector.name,
            "provider": connector.provider,
            "kind": connector.kind,
            "credential_profile_id": connector.credential_profile_id,
            "capabilities": list(connector.capabilities),
            "configuration_fields": [
                field.public_summary() for field in connector.configuration_fields
            ],
            "credential_required": connector.credential_required,
            "auth_methods": list(connector.auth_methods),
            "status": health.status,
            "metadata": connector.metadata,
        }

    @staticmethod
    def _validate_installation_configuration(
        connector: ConnectorDefinition, configuration: Mapping[str, str]
    ) -> dict[str, str]:
        fields = {field.key: field for field in connector.configuration_fields}
        unknown = sorted(set(configuration) - set(fields))
        if unknown:
            raise ConnectorInstallationError(
                "Unknown connector configuration fields: " + ", ".join(unknown)
            )
        secret_fields = sorted(key for key in configuration if fields[key].secret)
        if secret_fields:
            raise ConnectorInstallationError(
                "Secret values must use a credential reference, not connector configuration: "
                + ", ".join(secret_fields)
            )
        normalized = {
            key: str(value).strip() for key, value in configuration.items() if str(value).strip()
        }
        missing = sorted(
            field.key
            for field in connector.configuration_fields
            if field.required and field.key not in normalized
        )
        if missing:
            raise ConnectorInstallationError(
                "Missing required connector configuration: " + ", ".join(missing)
            )
        return normalized


def build_default_connector_registry(
    settings: AppSettings,
    env: Mapping[str, str] | None = None,
    installation_store: ConnectorInstallationStore | None = None,
    credential_resolver: CredentialResolver | None = None,
) -> ConnectorRegistry:
    values = os.environ if env is None else env
    artifact_backend = settings.artifact_storage_backend.strip().lower()
    artifact_profile = (
        "artifact-s3-default"
        if artifact_backend in {"s3", "minio", "object", "object_storage"}
        else "local-filesystem"
    )
    connectors = [
        ConnectorDefinition(
            id="local-file",
            name="Local file datasets",
            provider="local",
            kind="file",
            credential_profile_id="local-filesystem",
            capabilities=("preview", "profile", "read_dataset"),
            configuration_fields=(
                ConnectorConfigurationField(
                    key="dataset_root",
                    label="Dataset root",
                    placeholder="/data",
                    description="Optional mounted directory available to workflow workers.",
                ),
            ),
            metadata={
                "configuration": "dataset_uri",
                **_sdk_meta("duckdb", "duckdb"),
                "supported_formats": ["csv", "tsv", "parquet", "jsonl", "xlsx"],
            },
        ),
        ConnectorDefinition(
            id="duckdb-local",
            name="DuckDB analytical warehouse",
            provider="duckdb",
            kind="warehouse",
            credential_profile_id="local-filesystem",
            capabilities=("preview", "describe", "query", "aggregate"),
            configuration_fields=(
                ConnectorConfigurationField(
                    key="database_path",
                    label="DuckDB file path",
                    required=True,
                    placeholder="/data/analytics.duckdb",
                    description="Path to a local .duckdb analytical database file.",
                ),
            ),
            metadata={"configuration": "dataset_uri", **_sdk_meta("duckdb", "duckdb")},
        ),
        ConnectorDefinition(
            id="sqlite-local",
            name="SQLite warehouse references",
            provider="sqlite",
            kind="warehouse",
            credential_profile_id="local-filesystem",
            capabilities=("preview", "describe", "query", "aggregate"),
            configuration_fields=(
                ConnectorConfigurationField(
                    key="database_path",
                    label="Database path",
                    required=True,
                    placeholder="/data/warehouse.db",
                ),
            ),
            metadata={"configuration": "dataset_uri", **_sdk_meta("sqlite3", "sqlite3 (stdlib)")},
        ),
        ConnectorDefinition(
            id="postgres-default",
            name="PostgreSQL (RDS / Supabase / Neon / Cloud SQL)",
            provider="postgresql",
            kind="warehouse",
            credential_profile_id="postgres-default",
            capabilities=("preview", "describe", "query", "aggregate"),
            required_env_keys=_postgres_required_keys(values),
            optional_env_keys=("POSTGRES_PORT", "POSTGRES_SCHEMA", "POSTGRES_SSLMODE"),
            configuration_fields=(
                ConnectorConfigurationField(
                    "host",
                    "Host",
                    placeholder="db.internal.company.com",
                    env_key="POSTGRES_HOST",
                ),
                ConnectorConfigurationField(
                    "port",
                    "Port",
                    placeholder="5432",
                    env_key="POSTGRES_PORT",
                ),
                ConnectorConfigurationField(
                    "database",
                    "Database",
                    required=True,
                    placeholder="analytics",
                    env_key="POSTGRES_DATABASE",
                ),
                ConnectorConfigurationField(
                    "schema",
                    "Schema",
                    placeholder="public",
                    env_key="POSTGRES_SCHEMA",
                ),
                ConnectorConfigurationField(
                    "sslmode",
                    "SSL Mode",
                    placeholder="prefer",
                    env_key="POSTGRES_SSLMODE",
                ),
            ),
            auth_methods=("password", "dsn", "iam"),
            metadata=_sdk_meta("psycopg", "psycopg[binary]"),
        ),
        ConnectorDefinition(
            id="mysql-default",
            name="MySQL (Aurora / Cloud SQL / PlanetScale)",
            provider="mysql",
            kind="warehouse",
            credential_profile_id="mysql-default",
            capabilities=("preview", "describe", "query", "aggregate"),
            required_env_keys=_mysql_required_keys(values),
            optional_env_keys=("MYSQL_PORT",),
            configuration_fields=(
                ConnectorConfigurationField(
                    "host",
                    "Host",
                    placeholder="mysql.internal.company.com",
                    env_key="MYSQL_HOST",
                ),
                ConnectorConfigurationField(
                    "port",
                    "Port",
                    placeholder="3306",
                    env_key="MYSQL_PORT",
                ),
                ConnectorConfigurationField(
                    "database",
                    "Database",
                    required=True,
                    placeholder="analytics",
                    env_key="MYSQL_DATABASE",
                ),
            ),
            auth_methods=("password", "dsn"),
            metadata=_sdk_meta("pymysql", "pymysql"),
        ),
        ConnectorDefinition(
            id="bigquery-default",
            name="Google BigQuery",
            provider="bigquery",
            kind="warehouse",
            credential_profile_id="bigquery-default",
            capabilities=("preview", "describe", "query", "aggregate"),
            required_env_keys=_bigquery_required_keys(values),
            optional_env_keys=("BIGQUERY_LOCATION", "GOOGLE_APPLICATION_CREDENTIALS"),
            configuration_fields=(
                ConnectorConfigurationField(
                    "project_id",
                    "GCP Project ID",
                    required=True,
                    placeholder="enterprise-analytics-prod",
                    env_key="BIGQUERY_PROJECT",
                ),
                ConnectorConfigurationField(
                    "dataset",
                    "BigQuery Dataset",
                    required=True,
                    placeholder="procurement_mart",
                    env_key="BIGQUERY_DATASET",
                ),
                ConnectorConfigurationField(
                    "location",
                    "Location",
                    placeholder="US",
                    env_key="BIGQUERY_LOCATION",
                ),
            ),
            auth_methods=("adc", "service_account_json", "workload_identity"),
            metadata=_sdk_meta("google.cloud.bigquery", "google-cloud-bigquery"),
        ),
        ConnectorDefinition(
            id="databricks-default",
            name="Databricks Lakehouse SQL",
            provider="databricks",
            kind="warehouse",
            credential_profile_id="databricks-default",
            capabilities=("preview", "describe", "query", "aggregate"),
            required_env_keys=(
                "DATABRICKS_SERVER_HOSTNAME",
                "DATABRICKS_HTTP_PATH",
                "DATABRICKS_TOKEN",
            ),
            optional_env_keys=("DATABRICKS_CATALOG", "DATABRICKS_SCHEMA"),
            configuration_fields=(
                ConnectorConfigurationField(
                    "server_hostname",
                    "Server Hostname",
                    required=True,
                    placeholder="adb-123456789.7.azuredatabricks.net",
                    env_key="DATABRICKS_SERVER_HOSTNAME",
                ),
                ConnectorConfigurationField(
                    "http_path",
                    "SQL Warehouse HTTP Path",
                    required=True,
                    placeholder="/sql/1.0/warehouses/abcdef012345",
                    env_key="DATABRICKS_HTTP_PATH",
                ),
                ConnectorConfigurationField(
                    "catalog",
                    "Unity Catalog",
                    placeholder="main",
                    env_key="DATABRICKS_CATALOG",
                ),
                ConnectorConfigurationField(
                    "schema",
                    "Schema",
                    placeholder="default",
                    env_key="DATABRICKS_SCHEMA",
                ),
            ),
            auth_methods=("pat_token", "oauth_m2m"),
            metadata=_sdk_meta("databricks.sql", "databricks-sql-connector"),
        ),
        ConnectorDefinition(
            id="snowflake-default",
            name="Snowflake warehouse",
            provider="snowflake",
            kind="warehouse",
            credential_profile_id="snowflake-default",
            capabilities=("preview", "describe", "query", "aggregate"),
            required_env_keys=(
                "SNOWFLAKE_ACCOUNT",
                "SNOWFLAKE_USER",
                "SNOWFLAKE_PASSWORD",
                "SNOWFLAKE_WAREHOUSE",
                "SNOWFLAKE_DATABASE",
                "SNOWFLAKE_SCHEMA",
            ),
            optional_env_keys=(
                "SNOWFLAKE_ROLE",
                "SNOWFLAKE_CONNECT_TIMEOUT_SECONDS",
                "SNOWFLAKE_QUERY_TIMEOUT_SECONDS",
                "SNOWFLAKE_ROW_LIMIT",
                "SNOWFLAKE_APPLICATION",
            ),
            configuration_fields=(
                ConnectorConfigurationField(
                    "account", "Account", required=True, env_key="SNOWFLAKE_ACCOUNT"
                ),
                ConnectorConfigurationField(
                    "warehouse", "Warehouse", required=True, env_key="SNOWFLAKE_WAREHOUSE"
                ),
                ConnectorConfigurationField(
                    "database", "Database", required=True, env_key="SNOWFLAKE_DATABASE"
                ),
                ConnectorConfigurationField(
                    "schema", "Schema", required=True, env_key="SNOWFLAKE_SCHEMA"
                ),
                ConnectorConfigurationField("role", "Role", env_key="SNOWFLAKE_ROLE"),
            ),
            credential_required=True,
            auth_methods=("key_pair", "oauth", "password"),
            metadata=_sdk_meta("snowflake.connector", "snowflake-connector-python"),
        ),
        ConnectorDefinition(
            id="s3-storage",
            name="Amazon S3 Data Lake",
            provider="aws",
            kind="object_storage",
            credential_profile_id="aws-s3-default",
            capabilities=("browse_objects", "preview", "read_dataset"),
            required_env_keys=_aws_s3_required_keys(values),
            optional_env_keys=("AWS_SESSION_TOKEN", "AWS_DEFAULT_REGION", "AWS_S3_ENDPOINT_URL"),
            configuration_fields=(
                ConnectorConfigurationField(
                    "bucket",
                    "S3 Bucket",
                    required=True,
                    placeholder="enterprise-datalake-prod",
                    env_key="AWS_S3_BUCKET",
                ),
                ConnectorConfigurationField(
                    "region",
                    "AWS Region",
                    placeholder="us-east-1",
                    env_key="AWS_DEFAULT_REGION",
                ),
                ConnectorConfigurationField(
                    "prefix",
                    "Object Prefix",
                    placeholder="curated/procurement",
                ),
                ConnectorConfigurationField(
                    "endpoint_url",
                    "Custom Endpoint URL (MinIO / R2)",
                    placeholder="https://s3.amazonaws.com",
                    env_key="AWS_S3_ENDPOINT_URL",
                ),
            ),
            auth_methods=("iam_role", "access_key"),
            metadata={
                **_sdk_meta("boto3", "boto3"),
                "supported_formats": ["csv", "tsv", "parquet", "jsonl", "xlsx"],
            },
        ),
        ConnectorDefinition(
            id="gcs-storage",
            name="Google Cloud Storage",
            provider="gcp",
            kind="object_storage",
            credential_profile_id="gcp-storage-default",
            capabilities=("browse_objects", "preview", "read_dataset"),
            required_env_keys=(),
            optional_env_keys=(
                "GCP_PROJECT_ID",
                "GOOGLE_APPLICATION_CREDENTIALS",
                "GCP_SERVICE_ACCOUNT_JSON",
            ),
            configuration_fields=(
                ConnectorConfigurationField(
                    "bucket",
                    "GCS Bucket",
                    required=True,
                    placeholder="gcp-analytics-lake",
                    env_key="GCS_BUCKET",
                ),
                ConnectorConfigurationField(
                    "project_id",
                    "GCP Project ID",
                    placeholder="enterprise-analytics-prod",
                    env_key="GCP_PROJECT_ID",
                ),
                ConnectorConfigurationField(
                    "prefix",
                    "Object Prefix",
                    placeholder="exports/finance",
                ),
            ),
            auth_methods=("adc", "service_account_json", "workload_identity"),
            metadata={
                **_sdk_meta("google.cloud.storage", "google-cloud-storage"),
                "supported_formats": ["csv", "tsv", "parquet", "jsonl", "xlsx"],
            },
        ),
        ConnectorDefinition(
            id="azure-blob",
            name="Azure Blob Storage / ADLS Gen2",
            provider="azure",
            kind="object_storage",
            credential_profile_id="azure-blob-default",
            capabilities=("browse_objects", "preview", "read_dataset"),
            required_env_keys=(),
            optional_env_keys=(
                "AZURE_STORAGE_CONNECTION_STRING",
                "AZURE_STORAGE_ACCOUNT_KEY",
                "AZURE_CLIENT_ID",
                "AZURE_TENANT_ID",
            ),
            configuration_fields=(
                ConnectorConfigurationField(
                    "account_name",
                    "Storage Account Name",
                    required=True,
                    placeholder="contosodatalake",
                    env_key="AZURE_STORAGE_ACCOUNT",
                ),
                ConnectorConfigurationField(
                    "container",
                    "Container Name",
                    required=True,
                    placeholder="analytics",
                    env_key="AZURE_STORAGE_CONTAINER",
                ),
                ConnectorConfigurationField(
                    "prefix",
                    "Blob Prefix",
                    placeholder="curated/spend",
                ),
            ),
            auth_methods=("managed_identity", "connection_string", "account_key"),
            metadata={
                **_sdk_meta("azure.storage.blob", "azure-storage-blob"),
                "supported_formats": ["csv", "tsv", "parquet", "jsonl", "xlsx"],
            },
        ),
        ConnectorDefinition(
            id="artifact-store",
            name="Artifact object storage",
            provider=artifact_backend or "local",
            kind="object_storage",
            credential_profile_id=artifact_profile,
            capabilities=(
                "write_artifact",
                "read_artifact",
                "cache_artifact",
                "browse_objects",
                "preview",
            ),
            required_env_keys=_artifact_required_env_keys(artifact_backend),
            optional_env_keys=(
                "AEAI_ARTIFACT_S3_PREFIX",
                "AEAI_ARTIFACT_S3_ENDPOINT_URL",
                "AEAI_ARTIFACT_S3_REGION",
            ),
            configuration_fields=(
                ConnectorConfigurationField(
                    "bucket",
                    "Bucket",
                    required=True,
                    env_key="AEAI_ARTIFACT_S3_BUCKET",
                ),
                ConnectorConfigurationField(
                    "region",
                    "Region",
                    required=True,
                    env_key="AEAI_ARTIFACT_S3_REGION",
                ),
                ConnectorConfigurationField("prefix", "Prefix", env_key="AEAI_ARTIFACT_S3_PREFIX"),
                ConnectorConfigurationField(
                    "endpoint_url",
                    "Endpoint URL",
                    env_key="AEAI_ARTIFACT_S3_ENDPOINT_URL",
                ),
            ),
            credential_required=True,
            auth_methods=("iam_role", "access_key"),
            metadata={"backend": artifact_backend or "local", **_sdk_meta("boto3", "boto3")},
        ),
        ConnectorDefinition(
            id="github-default",
            name="GitHub source control",
            provider="github",
            kind="source_control",
            credential_profile_id="github-default",
            capabilities=("repository_metadata", "issues", "pull_requests"),
            required_env_keys=_github_token_keys(values),
            configuration_fields=(ConnectorConfigurationField("organization", "Organization"),),
            credential_required=True,
            auth_methods=("github_app", "token"),
            metadata={
                "token_env_options": ["GITHUB_TOKEN", "GH_TOKEN"],
                **_sdk_meta("httpx", "httpx"),
            },
        ),
    ]
    profiles = [
        CredentialProfile(
            id="local-filesystem",
            provider="local",
            credential_type="filesystem",
            env_keys=(),
            description="Local development profile for filesystem-backed datasets.",
        ),
        CredentialProfile(
            id="postgres-default",
            provider="postgresql",
            credential_type="password",
            env_keys=(),
            secret_env_keys=("POSTGRES_PASSWORD", "POSTGRES_DSN"),
            alternative_env_groups=(("POSTGRES_DSN", "POSTGRES_PASSWORD"),),
            description=(
                "PostgreSQL credentials via POSTGRES_DSN or POSTGRES_USER/POSTGRES_PASSWORD."
            ),
        ),
        CredentialProfile(
            id="mysql-default",
            provider="mysql",
            credential_type="password",
            env_keys=(),
            secret_env_keys=("MYSQL_PASSWORD", "MYSQL_DSN"),
            alternative_env_groups=(("MYSQL_DSN", "MYSQL_PASSWORD"),),
            description="MySQL credentials via MYSQL_DSN or MYSQL_USER/MYSQL_PASSWORD.",
        ),
        CredentialProfile(
            id="bigquery-default",
            provider="bigquery",
            credential_type="service_account_or_adc",
            env_keys=("BIGQUERY_PROJECT",),
            secret_env_keys=("GCP_SERVICE_ACCOUNT_JSON",),
            description="Google BigQuery ADC or service account profile.",
        ),
        CredentialProfile(
            id="databricks-default",
            provider="databricks",
            credential_type="token",
            env_keys=("DATABRICKS_SERVER_HOSTNAME", "DATABRICKS_HTTP_PATH", "DATABRICKS_TOKEN"),
            secret_env_keys=("DATABRICKS_TOKEN",),
            description="Databricks SQL Warehouse PAT or OAuth token profile.",
        ),
        CredentialProfile(
            id="aws-s3-default",
            provider="aws",
            credential_type="iam_or_access_key",
            env_keys=(),
            secret_env_keys=("AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"),
            description="Amazon S3 IAM role or AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY profile.",
        ),
        CredentialProfile(
            id="gcp-storage-default",
            provider="gcp",
            credential_type="adc_or_service_account",
            env_keys=(),
            secret_env_keys=("GCP_SERVICE_ACCOUNT_JSON",),
            description="Google Cloud Storage Application Default Credentials or service account.",
        ),
        CredentialProfile(
            id="azure-blob-default",
            provider="azure",
            credential_type="identity_or_key",
            env_keys=(),
            secret_env_keys=("AZURE_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_ACCOUNT_KEY"),
            description="Azure Blob DefaultAzureCredential, connection string, or account key.",
        ),
        CredentialProfile(
            id="snowflake-default",
            provider="snowflake",
            credential_type="password",
            env_keys=(
                "SNOWFLAKE_ACCOUNT",
                "SNOWFLAKE_USER",
                "SNOWFLAKE_PASSWORD",
                "SNOWFLAKE_WAREHOUSE",
                "SNOWFLAKE_DATABASE",
                "SNOWFLAKE_SCHEMA",
            ),
            secret_env_keys=("SNOWFLAKE_PASSWORD",),
            description="Default Snowflake password profile from environment variables.",
        ),
        CredentialProfile(
            id="artifact-s3-default",
            provider="s3",
            credential_type="access_key",
            env_keys=(
                "AEAI_ARTIFACT_S3_BUCKET",
                "AEAI_ARTIFACT_S3_ACCESS_KEY_ID",
                "AEAI_ARTIFACT_S3_SECRET_ACCESS_KEY",
            ),
            secret_env_keys=("AEAI_ARTIFACT_S3_SECRET_ACCESS_KEY",),
            description="S3-compatible artifact storage profile.",
        ),
        CredentialProfile(
            id="github-default",
            provider="github",
            credential_type="token",
            env_keys=(),
            secret_env_keys=("GITHUB_TOKEN", "GH_TOKEN"),
            alternative_env_groups=(("GITHUB_TOKEN", "GH_TOKEN"),),
            description="GitHub token profile. Either token variable can satisfy the profile.",
        ),
    ]
    return ConnectorRegistry(
        connectors,
        profiles,
        env=values,
        installation_store=installation_store,
        credential_resolver=credential_resolver,
        shared_deployment=settings.environment.strip().lower() in {"prod", "production", "staging"},
    )


def _artifact_required_env_keys(backend: str) -> tuple[str, ...]:
    if backend in {"s3", "minio", "object", "object_storage"}:
        return (
            "AEAI_ARTIFACT_S3_BUCKET",
            "AEAI_ARTIFACT_S3_ACCESS_KEY_ID",
            "AEAI_ARTIFACT_S3_SECRET_ACCESS_KEY",
        )
    return ()


def _github_token_keys(env: Mapping[str, str]) -> tuple[str, ...]:
    if _has_env_value(env, "GITHUB_TOKEN") or _has_env_value(env, "GH_TOKEN"):
        return ()
    return ("GITHUB_TOKEN or GH_TOKEN",)


def _postgres_required_keys(env: Mapping[str, str]) -> tuple[str, ...]:
    if _has_env_value(env, "POSTGRES_DSN"):
        return ()
    return ("POSTGRES_HOST", "POSTGRES_DATABASE", "POSTGRES_USER", "POSTGRES_PASSWORD")


def _mysql_required_keys(env: Mapping[str, str]) -> tuple[str, ...]:
    if _has_env_value(env, "MYSQL_DSN"):
        return ()
    return ("MYSQL_HOST", "MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD")


def _bigquery_required_keys(env: Mapping[str, str]) -> tuple[str, ...]:
    has_proj = any(
        _has_env_value(env, k)
        for k in ("BIGQUERY_PROJECT", "GCP_PROJECT_ID", "GOOGLE_CLOUD_PROJECT")
    )
    missing: list[str] = []
    if not has_proj:
        missing.append("BIGQUERY_PROJECT")
    if not _has_env_value(env, "BIGQUERY_DATASET"):
        missing.append("BIGQUERY_DATASET")
    return tuple(missing)


def _aws_s3_required_keys(env: Mapping[str, str]) -> tuple[str, ...]:
    if _has_env_value(env, "AWS_S3_BUCKET"):
        return ()
    return ()


def _sdk_meta(module_name: str, package_label: str) -> dict[str, Any]:
    try:
        installed = find_spec(module_name) is not None
    except (ImportError, ValueError):
        installed = False
    return {"sdk_installed": installed, "sdk_package": package_label}


def _has_env_value(env: Mapping[str, str], key: str) -> bool:
    if " or " in key:
        return any(_has_env_value(env, part.strip()) for part in key.split(" or "))
    return bool(get_env_secret(key, env=env))


def _normalize_required(value: str, label: str) -> str:
    normalized = str(value).strip()
    if not normalized:
        raise ConnectorInstallationError(f"{label} is required.")
    return normalized


def _normalize_optional(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    return normalized or None


def _credential_error_health(connector: ConnectorDefinition, message: str) -> ConnectorHealth:
    return ConnectorHealth(
        connector_id=connector.id,
        status="error",
        message=message,
        checked_at=datetime.now().astimezone(),
        details={
            "provider": connector.provider,
            "kind": connector.kind,
            "credential_profile_id": connector.credential_profile_id,
        },
    )
