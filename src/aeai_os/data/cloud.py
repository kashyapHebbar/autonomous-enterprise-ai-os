"""Read-only CSV snapshots, authorized by workspace and object prefix."""

from __future__ import annotations

import json
import os
import re
from contextlib import closing
from dataclasses import dataclass
from importlib.util import find_spec
from urllib.parse import urlsplit

MAX_BYTES = 50 * 1024 * 1024
PROVIDERS = {
    "s3": ("Amazon S3", "boto3"),
    "gs": ("Google Cloud Storage", "google.cloud.storage"),
    "az": ("Azure Blob Storage", "azure.storage.blob"),
}


class CloudError(ValueError):
    pass


@dataclass(frozen=True)
class ObjectRef:
    scheme: str
    account: str
    container: str
    key: str


def workspace_roots(org: str, workspace: str) -> list[str]:
    try:
        roots = json.loads(os.getenv("AEAI_CLOUD_ROOTS", "{}"))[org][workspace]
    except (ValueError, KeyError, TypeError):
        return []
    if not isinstance(roots, list):
        return []
    return [
        r
        for r in roots
        if isinstance(r, str) and r.endswith("/") and not any(c in r for c in "?#@")
    ]


def providers(org: str, workspace: str) -> list[dict]:
    result = []
    for scheme, (name, module) in PROVIDERS.items():
        try:
            installed = find_spec(module) is not None
            if scheme == "az":
                installed = installed and find_spec("azure.identity") is not None
        except (ImportError, ValueError):
            installed = False
        roots = [r for r in workspace_roots(org, workspace) if r.startswith(scheme + "://")]
        result.append(dict(scheme=scheme, name=name, roots=roots, installed=installed))
    return result


def parse_ref(uri: str, org: str, workspace: str) -> ObjectRef:
    try:
        parts = urlsplit(uri)
    except ValueError:
        raise CloudError("Invalid cloud object reference.") from None
    scheme = parts.scheme
    if (
        scheme not in PROVIDERS
        or not uri.startswith(scheme + "://")
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,220}[a-z0-9]", parts.netloc)
        or ".." in parts.netloc
        or not re.fullmatch(r"[a-zA-Z0-9._ /+=,@-]+", parts.path)
        or any(ord(ch) < 32 or ch in "?#" for ch in uri)
        or len(uri) > 2048
        or not parts.path.lower().endswith(".csv")
    ):
        raise CloudError("Use a direct CSV object URI without credentials or query parameters.")
    segments = parts.path[1:].split("/")
    if any(s in {"", ".", ".."} for s in segments):
        raise CloudError("Invalid cloud object path.")
    if not any(uri.startswith(prefix) for prefix in workspace_roots(org, workspace)):
        raise CloudError("This storage location is not enabled for this workspace.")
    if scheme == "az":
        if (
            not re.fullmatch("[a-z0-9]{3,24}", parts.netloc)
            or len(segments) < 2
            or not re.fullmatch("[a-z0-9-]{3,63}", segments[0])
        ):
            raise CloudError("Use az://account/container/path.csv.")
        return ObjectRef(scheme, parts.netloc, segments[0], "/".join(segments[1:]))
    return ObjectRef(scheme, "", parts.netloc, "/".join(segments))


def _read(ref: ObjectRef) -> bytes:
    if ref.scheme == "s3":
        import boto3
        from botocore.config import Config

        with closing(
            boto3.client(
                "s3", config=Config(connect_timeout=5, read_timeout=30, retries={"max_attempts": 2})
            )
        ) as client:
            response = client.get_object(
                Bucket=ref.container, Key=ref.key, Range=f"bytes=0-{MAX_BYTES}"
            )
            with closing(response["Body"]) as stream:
                return stream.read(MAX_BYTES + 1)
    if ref.scheme == "gs":
        from google.cloud import storage

        with closing(storage.Client()) as client:
            blob = client.bucket(ref.container).blob(ref.key)
            return blob.download_as_bytes(start=0, end=MAX_BYTES, raw_download=True, timeout=30)
    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import BlobClient

    with (
        DefaultAzureCredential() as identity,
        BlobClient(
            account_url=f"https://{ref.account}.blob.core.windows.net",
            container_name=ref.container,
            blob_name=ref.key,
            credential=identity,
        ) as blob,
    ):
        return blob.download_blob(offset=0, length=MAX_BYTES + 1, timeout=30).readall()


def read_csv(uri: str, org: str, workspace: str) -> bytes:
    ref = parse_ref(uri, org, workspace)
    try:
        data = _read(ref)
    except ImportError:
        raise CloudError("Install the cloud input dependencies on the API server.") from None
    except Exception:
        raise CloudError(
            "Cannot read this object. Check the path and server read permissions."
        ) from None
    if not data or len(data) > MAX_BYTES or b"\x00" in data:
        raise CloudError("Expected a nonempty CSV of at most 50 MiB.")
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CloudError("CSV files must use UTF-8 encoding.") from None
    return data


def save_snapshot(store, run_id: str, uri: str, data: bytes):
    return store.write_bytes(
        run_id=run_id,
        node_id="datasets",
        filename="cloud-input.csv",
        payload=data,
        content_type="text/csv",
        metadata={"cloud_uri": uri, "filename": uri.rsplit("/", 1)[-1]},
    )
