"""Input policy for invited accounts, separate from trusted operator access."""

from pathlib import Path

from fastapi import HTTPException

from aeai_os.data.cloud import PROVIDERS
from aeai_os.data.duckdb_engine import SUPPORTED_TABULAR_EXTENSIONS
from aeai_os.security.auth import AuthenticatedUser, AuthPermission
from aeai_os.settings import get_settings


def private_member(actor: AuthenticatedUser) -> bool:
    return get_settings().auth_mode == "session" and not actor.has_permission(
        AuthPermission.ADMINISTER
    )


def check_input(actor: AuthenticatedUser, uri: str, source_type: str | None = None) -> None:
    if not private_member(actor):
        return
    if uri.partition(":")[0] in PROVIDERS and source_type in {None, "cloud"}:
        return  # The cloud reader checks workspace prefixes before any SDK access.
    if source_type in {"s3_object", "gcs_object", "azure_blob"}:
        return
    if "\x00" in uri:
        raise HTTPException(422, "Invalid local filename.")
    folder = Path("data") / actor.organization_id
    path = Path(uri).resolve()
    if source_type in {None, "local_file"} and (
        uri in {"examples/procurement_demo.csv", "examples/sales_demo.csv"}
        or (
            path.is_relative_to(folder.resolve())
            and path.suffix.lower() in SUPPORTED_TABULAR_EXTENSIONS
        )
    ):
        return
    raise HTTPException(
        403, "Use a demo, a dataset in your private data folder or an approved cloud location."
    )
