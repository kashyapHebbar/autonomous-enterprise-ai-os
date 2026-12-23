"""Filesystem boundaries for shared deployments and private workspace members."""

from pathlib import Path

from aeai_os.settings import get_settings


def deployed() -> bool:
    return get_settings().environment.strip().lower() in {"production", "prod", "staging"}


def allowed_file(uri: str, org: str, workspace: str, *, organization_only=False) -> bool:
    if not uri or "\x00" in uri:
        return False
    if uri in {"examples/procurement_demo.csv", "examples/sales_demo.csv"}:
        return not Path(uri).is_symlink()
    segments = (org,) if organization_only else (org, workspace)
    if any(not item or item in {".", ".."} or "/" in item or "\\" in item for item in segments):
        return False
    try:
        root = Path("data").resolve().joinpath(*segments)
        # Reject redirected tenant directories as well as files escaping the workspace.
        path = Path(uri).resolve()
        return root.resolve() == root and path.is_relative_to(root) and path != root
    except (RuntimeError, OSError, ValueError):
        return False
