"""Input policy for invited accounts, separate from trusted operator access."""

from pathlib import Path

from fastapi import HTTPException

from aeai_os.data.cloud import PROVIDERS
from aeai_os.data.duckdb_engine import SUPPORTED_TABULAR_EXTENSIONS
from aeai_os.security.auth import AuthenticatedUser, AuthPermission
from aeai_os.security.workspaces import allowed_file, deployed
from aeai_os.settings import get_settings


def private_member(actor: AuthenticatedUser) -> bool:
    return (
        deployed()
        or get_settings().auth_mode == "session"
        and not actor.has_permission(AuthPermission.ADMINISTER)
    )


def check_input(
    actor: AuthenticatedUser, uri: str, source_type: str | None = None, *, installed: bool = False
) -> None:
    if not private_member(actor):
        return
    if uri.partition(":")[0] in PROVIDERS and source_type in {None, "cloud"}:
        return  # The cloud reader checks workspace prefixes before any SDK access.
    if installed and source_type in {
        "s3_object",
        "gcs_object",
        "azure_blob",
        "postgres",
        "mysql",
        "snowflake",
        "bigquery",
        "databricks",
    }:
        return
    if "\x00" in uri:
        raise HTTPException(422, "Invalid local filename.")
    if source_type in {None, "local_file"} and (
        allowed_file(
            uri, actor.organization_id, actor.workspace_id, organization_only=not deployed()
        )
        and Path(uri).suffix.lower() in SUPPORTED_TABULAR_EXTENSIONS
    ):
        return
    raise HTTPException(
        403, "Use a demo, a dataset in your private data folder or an approved cloud location."
    )
