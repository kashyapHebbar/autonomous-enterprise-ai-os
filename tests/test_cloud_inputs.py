import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from aeai_os.api.app import create_app
from aeai_os.data import cloud
from aeai_os.monitoring.engine import execute_claim
from aeai_os.runs.repository import InMemoryRunRepository

ROOTS = ["s3://team/reports/", "gs://dept/exports/", "az://store123/csv/sales/"]
CSV = Path("examples/sales_demo.csv").read_bytes()


@pytest.fixture
def cloud_access(monkeypatch, tmp_path):
    monkeypatch.setenv("AEAI_CLOUD_ROOTS", json.dumps({"local-org": {"default": ROOTS}}))
    monkeypatch.setenv("AEAI_LOCAL_SOURCE_CATALOG_PATH", str(tmp_path / "sources.json"))
    monkeypatch.setenv("AEAI_MONITOR_DB_PATH", str(tmp_path / "monitors.db"))
    monkeypatch.setenv("AEAI_LLM_ENABLED", "false")


@pytest.mark.parametrize("prefix", ROOTS)
def test_cloud_inputs_end_to_end(prefix, cloud_access, monkeypatch, tmp_path):
    # Replace just the network read. Source registry, artifact store and agents are real.
    monkeypatch.setattr(cloud, "_read", lambda ref: CSV)
    repo = InMemoryRunRepository()
    uri = prefix + "actual.csv"
    source = dict(
        id="cloud-test", name="Cloud sales", dataset_uri=uri, owner="test", source_type="cloud"
    )
    with TestClient(create_app(repository=repo, artifact_root=tmp_path)) as client:
        assert client.post("/data-sources", json=source).status_code == 201
        assert client.get("/data-sources/cloud/providers").status_code == 200
    with TestClient(create_app(repository=repo, artifact_root=tmp_path)) as client:
        assert client.get("/data-sources").json()[0]["dataset_uri"] == uri
        task = "Analyze regional sales trends"
        run = client.post("/runs", json={"task": task, "data_source_id": source["id"]})
        assert run.status_code == 201, run.text
        dataset = run.json()["artifacts"][0]
        assert Path(dataset["uri"]).read_bytes() == CSV
        assert dataset["metadata"]["cloud_uri"] == uri
        run_id = run.json()["id"]
        result = client.post(f"/runs/{run_id}/execute")
        assert result.status_code == 200, result.text
        assert client.get("/runs/" + run_id).json()["status"] == "completed"
        direct = client.post("/runs", json={"task": task, "dataset_uri": uri})
        assert direct.status_code == 201
        monitor = client.post(
            "/monitoring/monitors",
            json={"task": task, "name": "Cloud watch", "source_id": source["id"]},
        )
        assert monitor.status_code == 201, monitor.text
        store = client.app.state.monitoring_store
        monitor_id = monitor.json()["id"]
        client.patch(f"/monitoring/monitors/{monitor_id}/enabled", json={"enabled": True})
        client.post(f"/monitoring/monitors/{monitor_id}/run-now")
        claim = store.claim()[0]
        result = execute_claim(
            claim,
            store=store,
            registry=client.app.state.data_source_registry,
            repository=repo,
            artifact_store=client.app.state.artifact_store,
            artifact_root=tmp_path,
        )
        assert result["status"] == "completed", result


def test_cloud_import_denied_before_read(cloud_access, monkeypatch, tmp_path):
    reader = MagicMock(return_value=CSV)
    monkeypatch.setattr(cloud, "_read", reader)
    with TestClient(create_app(artifact_root=tmp_path)) as client:
        for uri in [
            "s3://team/reports-other/a.csv",
            "s3://team/reports/../a.csv",
            "s3://team/reports/a.csv?key=test",
            "az://store123/csv/sales/.%2e/a.csv",
            "gs://dept/exports/a.parquet",
        ]:
            response = client.post("/runs", json={"task": "Analyze data", "dataset_uri": uri})
            assert response.status_code == 422
        with pytest.raises(cloud.CloudError):
            cloud.read_csv(ROOTS[0] + "a.csv", "private", "default")
        reader.assert_not_called()
        monkeypatch.setattr(cloud, "MAX_BYTES", 10)
        response = client.post(
            "/runs", json={"task": "Analyze data", "dataset_uri": ROOTS[0] + "a.csv"}
        )
        assert response.status_code == 422
        reader.side_effect = RuntimeError("sensitive identity error")
        response = client.post(
            "/runs", json={"task": "Analyze data", "dataset_uri": ROOTS[1] + "a.csv"}
        )
        assert response.status_code == 422
        assert "sensitive identity" not in response.text
        assert client.get("/runs").json() == []


@pytest.mark.connector_sdks
def test_provider_read_arguments(monkeypatch, cloud_access):
    boto = pytest.importorskip("boto3")
    google = pytest.importorskip("google.cloud.storage")
    azure = pytest.importorskip("azure.storage.blob")
    identity = pytest.importorskip("azure.identity")
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": io.BytesIO(CSV)}
    monkeypatch.setattr(boto, "client", MagicMock(return_value=s3))
    gcs = MagicMock()
    obj = gcs.bucket.return_value.blob.return_value
    obj.download_as_bytes.return_value = CSV
    monkeypatch.setattr(google, "Client", MagicMock(return_value=gcs))
    monkeypatch.setattr(identity, "DefaultAzureCredential", MagicMock())
    blob = MagicMock()
    blob.return_value.__enter__.return_value.download_blob.return_value.readall.return_value = CSV
    monkeypatch.setattr(azure, "BlobClient", blob)
    for root in ROOTS:
        assert cloud.read_csv(root + "file.csv", "local-org", "default") == CSV
    s3.get_object.assert_called_once_with(
        Bucket="team", Key="reports/file.csv", Range=f"bytes=0-{cloud.MAX_BYTES}"
    )
    gcs.bucket.assert_called_once_with("dept")
    gcs.bucket.return_value.blob.assert_called_once_with("exports/file.csv")
    assert blob.call_args.kwargs["blob_name"] == "sales/file.csv"
    assert blob.call_args.kwargs["account_url"] == "https://store123.blob.core.windows.net"
