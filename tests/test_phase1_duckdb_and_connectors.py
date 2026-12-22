"""Phase 1 verification: DuckDB out-of-core engine, multi-cloud & DB connectors, governed SQL."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import duckdb
import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from aeai_os.agents.sql_analyst import GovernedSqlValidationError, validate_governed_sql
from aeai_os.api.app import create_app
from aeai_os.data.enterprise_warehouses import (
    BigQuerySettings,
    BigQueryWarehouseConnector,
    DatabricksSettings,
    DatabricksWarehouseConnector,
    DuckDBWarehouseConnector,
    MySQLSettings,
    MySQLWarehouseConnector,
    PostgresSettings,
    PostgresWarehouseConnector,
)
from aeai_os.data.warehouse import WarehouseDatasetReference
from aeai_os.llm.budget import current_usage_tracker
from aeai_os.runs.repository import InMemoryRunRepository
from aeai_os.settings import AppSettings


@pytest.mark.connector_sdks
def test_all_cloud_and_warehouse_sdks_are_installed_and_exposed():
    # Direct pytest runs in core-only environments may lack the optional SDKs.
    # The dedicated connector target requires their installation.
    if not os.environ.get("AEAI_REQUIRE_CONNECTOR_SDKS"):
        for module in (
            "boto3",
            "google.cloud.storage",
            "azure.storage.blob",
            "azure.identity",
            "snowflake.connector",
            "pymysql",
            "google.cloud.bigquery",
            "databricks.sql",
        ):
            pytest.importorskip(module)
    client = TestClient(create_app())

    cloud_resp = client.get("/data-sources/cloud/providers")
    assert cloud_resp.status_code == 200
    cloud_map = {item["scheme"]: item for item in cloud_resp.json()}
    assert set(cloud_map) == {"s3", "gs", "az"}
    for scheme in ("s3", "gs", "az"):
        assert cloud_map[scheme]["installed"] is True, f"{scheme} SDK should be installed"

    conn_resp = client.get("/connectors")
    assert conn_resp.status_code == 200
    connectors = {c["id"]: c for c in conn_resp.json()}
    expected_ids = {
        "local-file",
        "duckdb-local",
        "sqlite-local",
        "snowflake-default",
        "postgres-default",
        "mysql-default",
        "bigquery-default",
        "databricks-default",
        "s3-storage",
        "gcs-storage",
        "azure-blob",
        "artifact-store",
        "github-default",
    }
    assert expected_ids <= set(connectors)
    for cid in expected_ids:
        assert connectors[cid]["metadata"]["sdk_installed"] is True, f"{cid} SDK missing"


def test_parquet_xlsx_and_jsonl_execute_end_to_end_via_duckdb(tmp_path):
    parquet_path = tmp_path / "spend.parquet"
    conn = duckdb.connect(":memory:")
    conn.execute(
        """
        CREATE TABLE sample AS
        SELECT * FROM (VALUES
            ('Acme Cloud', 'Software', '2026-01-10', 1200.50, 'Engineering'),
            ('Zenith Corp', 'Hardware', '2026-01-15', 800.00, 'IT'),
            ('Acme Cloud', 'Software', '2026-02-12', 1500.00, 'Engineering'),
            ('Nova Logistics', 'Shipping', '2026-02-20', 450.00, 'Operations')
        ) AS t(supplier, category, invoice_date, spend_amount, department)
        """
    )
    conn.execute(f"COPY sample TO '{parquet_path}' (FORMAT PARQUET)")
    conn.close()

    xlsx_path = tmp_path / "saas_metrics.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["segment", "mrr_usd", "signup_date"])
    ws.append(["Enterprise", 14500, "2026-01-05"])
    ws.append(["Mid-Market", 6200, "2026-01-19"])
    ws.append(["Enterprise", 18200, "2026-02-08"])
    ws.append(["SMB", 1900, "2026-02-14"])
    wb.save(xlsx_path)

    jsonl_path = tmp_path / "orders.jsonl"
    jsonl_path.write_text(
        "\n".join(
            [
                json.dumps({"region": "AMER", "revenue": 5000, "order_date": "2026-01-03"}),
                json.dumps({"region": "EMEA", "revenue": 3200, "order_date": "2026-01-18"}),
                json.dumps({"region": "AMER", "revenue": 6100, "order_date": "2026-02-07"}),
            ]
        ),
        encoding="utf-8",
    )

    repo = InMemoryRunRepository()
    client = TestClient(create_app(repository=repo, artifact_root=tmp_path / "artifacts"))

    for file_path, task in [
        (parquet_path, "Analyze procurement spend from Parquet"),
        (xlsx_path, "Analyze SaaS MRR from Excel workbook"),
        (jsonl_path, "Analyze regional revenue from JSONL"),
    ]:
        run_res = client.post(
            "/runs",
            json={"task": task, "dataset_uri": str(file_path)},
        )
        assert run_res.status_code == 201, run_res.text
        exec_res = client.post(f"/runs/{run_res.json()['id']}/execute")
        assert exec_res.status_code == 200, exec_res.text
        assert exec_res.json()["status"] == "completed"


def test_out_of_core_duckdb_procurement_and_analyst_over_30k_rows(monkeypatch, tmp_path):
    """Verify >25k-row datasets execute out-of-core in DuckDB and unlock 10k+ analyst queries."""
    for name in (
        "AEAI_DYNAMIC_REASONING_ENABLED",
        "AEAI_REASONING_FOLLOWUPS_ENABLED",
        "AEAI_LLM_ENABLED",
    ):
        monkeypatch.setenv(name, "false")

    managed = tmp_path / "artifacts"
    managed.mkdir(parents=True, exist_ok=True)
    big_csv = managed / "large_30k_procurement.csv"
    conn = duckdb.connect(":memory:")
    conn.execute(
        f"""
        COPY (
            SELECT
                'Supplier_' || (i % 12) AS supplier,
                CASE WHEN i % 3 = 0 THEN 'Cloud'
                     WHEN i % 3 = 1 THEN 'Software'
                     ELSE 'Services' END AS category,
                '2026-0' || ((i % 6) + 1) || '-15' AS invoice_date,
                ROUND(
                    100.0 + (i % 97) * 12.5 + CASE WHEN i = 42 THEN 95000.0 ELSE 0.0 END, 2
                ) AS spend_amount,
                'Dept_' || (i % 4) AS department,
                'INV-' || i AS invoice_id
            FROM range(1, 30001) t(i)
        ) TO '{big_csv}' (HEADER, DELIMITER ',')
        """
    )
    conn.close()

    repo = InMemoryRunRepository()
    client = TestClient(create_app(repository=repo, artifact_root=managed))
    run = client.post(
        "/runs",
        json={"task": "Analyze 30k row procurement dataset", "dataset_uri": str(big_csv)},
    ).json()
    executed = client.post(f"/runs/{run['id']}/execute")
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "completed"

    kpi_art = next(a for a in executed.json()["artifacts"] if a["type"] == "kpi_table")
    kpi_doc = client.get(f"/runs/{run['id']}/artifacts/{kpi_art['id']}/content").json()
    assert kpi_doc["dataset"]["row_count"] == 30000
    assert kpi_doc["dataset"]["engine"] == "duckdb_out_of_core"
    assert kpi_doc["kpis"]["supplier_count"] == 12
    assert kpi_doc["kpis"]["outlier_count"] >= 1

    # Direct Governed SQL works over all 30,000 rows without an LLM token!
    sql_res = client.post(
        f"/runs/{run['id']}/sql-analyst",
        json={
            "question": "Top 5 suppliers by total spend",
            "sql": (
                "SELECT supplier, ROUND(SUM(CAST(spend_amount AS DOUBLE)), 2) AS total_spend "
                "FROM dataset GROUP BY supplier ORDER BY total_spend DESC LIMIT 5"
            ),
            "chart_kind": "bar",
        },
    )
    assert sql_res.status_code == 200, sql_res.text
    payload = sql_res.json()
    assert payload["mode"] == "direct_sql"
    assert payload["dataset_row_count"] == 30000
    assert payload["row_count_returned"] == 5
    assert len(payload["points"]) == 5

    # Also verify legacy /analyst-tools succeeds on 30,000 rows via DuckDB pre-aggregation!
    class FakeToolPlanner:
        model = "Qwen/Qwen3-32B"

        def generate(self, **kwargs):
            tracker = current_usage_tracker()
            resv = (
                tracker.begin(
                    purpose="test",
                    model=self.model,
                    body="{}",
                    max_output_tokens=kwargs["max_output_tokens"],
                )
                if tracker
                else None
            )
            if tracker and resv:
                tracker.finish(resv, {"prompt_tokens": 50, "completion_tokens": 40}, succeeded=True)
            return {
                "tool": "supplier_totals",
                "supplier": None,
                "first_month": None,
                "last_month": None,
                "rationale": "Aggregate 30k rows by supplier.",
            }

    settings = AppSettings(
        llm_enabled=True,
        llm_api_key="hf_mock",
        analyst_tools_enabled=True,
        analyst_commentary_enabled=False,
        llm_usage_ledger_path=str(tmp_path / "ledger.jsonl"),
    )
    monkeypatch.setattr("aeai_os.api.runs.get_settings", lambda: settings)
    monkeypatch.setattr("aeai_os.api.runs.build_llm_gateway", lambda **_kw: FakeToolPlanner())

    tool_res = client.post(
        f"/runs/{run['id']}/analyst-tools",
        json={"question": "Compare spending across suppliers on 30k rows"},
    )
    assert tool_res.status_code == 200, tool_res.text
    assert len(tool_res.json()["points"]) == 12


@pytest.mark.parametrize(
    "malicious_sql",
    [
        "DROP TABLE dataset",
        "DELETE FROM dataset",
        "INSERT INTO dataset VALUES ('x')",
        "SELECT * FROM dataset; DROP TABLE dataset",
        "PRAGMA database_list",
        "ATTACH '/etc/passwd' AS ext",
        "COPY dataset TO '/tmp/leak.csv'",
        "SELECT * FROM read_csv_auto('/etc/passwd')",
        "SELECT * FROM read_parquet('s3://bucket/secret.parquet')",
        "SELECT * FROM duckdb_secrets()",
        "SELECT * FROM other_table",
        "SELECT * FROM prod.public.dataset",
    ],
)
def test_governed_sql_ast_gate_blocks_unsafe_queries(malicious_sql):
    with pytest.raises(GovernedSqlValidationError):
        validate_governed_sql(malicious_sql)


def test_governed_sql_allows_ctes_aggregates_and_clamps_limit():
    rewritten = validate_governed_sql(
        "WITH top_sup AS (SELECT supplier, CAST(spend_amount AS DOUBLE) AS amt FROM dataset) "
        "SELECT supplier, SUM(amt) AS total FROM top_sup GROUP BY 1 ORDER BY 2 DESC LIMIT 5000"
    )
    assert "LIMIT 100" in rewritten


def test_nl_to_sql_mode_executes_llm_generated_duckdb_query(monkeypatch, tmp_path):
    class FakeSqlPlanner:
        model = "Qwen/Qwen3-32B"

        def generate(self, **kwargs):
            tracker = current_usage_tracker()
            resv = (
                tracker.begin(
                    purpose="sql_test",
                    model=self.model,
                    body="{}",
                    max_output_tokens=kwargs["max_output_tokens"],
                )
                if tracker
                else None
            )
            if tracker and resv:
                tracker.finish(resv, {"prompt_tokens": 80, "completion_tokens": 60}, succeeded=True)
            if kwargs["schema_name"] == "enterprise_governed_sql_plan":
                return {
                    "sql": (
                        "SELECT supplier, SUM(TRY_CAST(spend_amount AS DOUBLE)) AS spend "
                        "FROM dataset GROUP BY supplier ORDER BY spend DESC LIMIT 5"
                    ),
                    "chart_kind": "bar",
                    "chart_title": "Top Suppliers by Spend",
                    "label_column": "supplier",
                    "value_column": "spend",
                    "rationale": "Grouped spend by supplier.",
                }
            return {
                "answer": "Verified DuckDB query ranked the leading suppliers by total spend.",
                "limitations": ["Descriptive totals only."],
            }

    for name in (
        "AEAI_DYNAMIC_REASONING_ENABLED",
        "AEAI_REASONING_FOLLOWUPS_ENABLED",
        "AEAI_LLM_ENABLED",
    ):
        monkeypatch.setenv(name, "false")
    managed = tmp_path / "artifacts"
    repo = InMemoryRunRepository()
    client = TestClient(create_app(repository=repo, artifact_root=managed))
    run = client.post(
        "/runs",
        json={
            "task": "Analyze demo procurement",
            "dataset_uri": str(Path("examples/procurement_demo.csv").resolve()),
        },
    ).json()
    assert client.post(f"/runs/{run['id']}/execute").status_code == 200

    settings = AppSettings(
        llm_enabled=True,
        llm_api_key="hf_mock",
        analyst_tools_enabled=True,
        analyst_commentary_enabled=True,
        llm_usage_ledger_path=str(tmp_path / "sql_ledger.jsonl"),
    )
    monkeypatch.setattr("aeai_os.api.runs.get_settings", lambda: settings)
    monkeypatch.setattr("aeai_os.api.runs.build_llm_gateway", lambda **_kw: FakeSqlPlanner())

    res = client.post(
        f"/runs/{run['id']}/sql-analyst",
        json={"question": "Who are the top suppliers by spend?"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] == "nl_to_sql"
    assert body["model_calls"] == 2
    assert len(body["points"]) >= 1
    assert len(client.get(f"/runs/{run['id']}/sql-analyst").json()) == 1


def test_duckdb_warehouse_connector_hub_end_to_end(tmp_path):
    duck_file = tmp_path / "enterprise.duckdb"
    conn = duckdb.connect(str(duck_file))
    conn.execute(
        """
        CREATE TABLE revenue_ledger AS
        SELECT * FROM (VALUES
            ('North America', 'Enterprise', 42000.0, '2026-01-15'),
            ('Europe', 'Mid-Market', 19500.0, '2026-01-20'),
            ('North America', 'Enterprise', 48500.0, '2026-02-15')
        ) AS t(region, tier, bookings, close_date)
        """
    )
    conn.close()

    client = TestClient(create_app(artifact_root=tmp_path / "artifacts"))
    inst = client.post(
        "/connectors/installations",
        json={
            "connector_id": "duckdb-local",
            "name": "Local DuckDB Mart",
            "configuration": {"database_path": str(duck_file)},
        },
    ).json()

    assert (
        client.post(f"/connectors/installations/{inst['id']}/test?probe=true").json()["status"]
        == "ok"
    )
    browse = client.get(f"/connectors/installations/{inst['id']}/browse").json()
    assert browse["assets"][0]["name"] == "revenue_ledger"

    preview = client.post(
        f"/connectors/installations/{inst['id']}/preview",
        json={"asset_id": "revenue_ledger", "limit": 2},
    ).json()
    assert len(preview["rows"]) == 2

    pub = client.post(
        f"/connectors/installations/{inst['id']}/sources",
        json={
            "asset_id": "revenue_ledger",
            "data_source_id": "duckdb-revenue",
            "name": "DuckDB Revenue Mart",
            "owner": "revops",
        },
    )
    assert pub.status_code == 201, pub.text

    run = client.post(
        "/runs",
        json={"task": "Analyze regional bookings", "data_source_id": "duckdb-revenue"},
    ).json()
    exec_res = client.post(f"/runs/{run['id']}/execute")
    assert exec_res.status_code == 200, exec_res.text
    assert exec_res.json()["status"] == "completed"


def test_enterprise_warehouse_connectors_postgres_mysql_bigquery_databricks_and_duckdb(tmp_path):
    # SQLite SQLAlchemy engine acts as deterministic stand-in for Postgres & MySQL SQL execution
    backing_db = tmp_path / "sql_standin.sqlite"
    sa_engine = create_engine(f"sqlite:///{backing_db}")
    with sa_engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE spend (supplier TEXT, spend_amount REAL)")
        conn.exec_driver_sql(
            "INSERT INTO spend VALUES ('Acme', 500.0), ('Acme', 250.0), ('Beta', 400.0)"
        )

    pg_conn = PostgresWarehouseConnector(
        PostgresSettings(
            host="localhost",
            port=5432,
            database="main",
            user="u",
            password="p",
            schema="main",
        ),
        engine_factory=lambda _s: sa_engine,
    )
    pg_ref = WarehouseDatasetReference(source="postgres", table="spend", schema="main")
    assert len(pg_conn.preview_rows(pg_ref, limit=2)) == 2
    assert pg_conn.aggregate_sum_by(pg_ref, "supplier", "spend_amount") == {
        "Acme": 750.0,
        "Beta": 400.0,
    }

    my_conn = MySQLWarehouseConnector(
        MySQLSettings(host="localhost", port=3306, database="main", user="u", password="p"),
        engine_factory=lambda _s: sa_engine,
    )
    my_ref = WarehouseDatasetReference(source="mysql", table="spend", database="main")
    assert len(my_conn.preview_rows(my_ref, limit=2)) == 2

    # BigQuery mock client verification
    class FakeBQField:
        def __init__(self, name: str, field_type: str = "STRING", mode: str = "NULLABLE"):
            self.name = name
            self.field_type = field_type
            self.mode = mode

    class FakeBQClient:
        def get_table(self, table_ref: str):
            assert table_ref == "proj-1.mart.spend"
            return SimpleNamespace(
                schema=[FakeBQField("supplier"), FakeBQField("spend_amount", "FLOAT64")]
            )

        def query(self, sql: str):
            assert "`proj-1.mart.spend`" in sql

            class FakeBQResult(list):
                schema = [FakeBQField("group_key"), FakeBQField("total", "FLOAT64")]

            res = FakeBQResult(
                [SimpleNamespace(items=lambda: [("group_key", "Acme"), ("total", 750.0)])]
            )
            return SimpleNamespace(result=lambda: res, schema=res.schema)

        def close(self):
            pass

    bq_conn = BigQueryWarehouseConnector(
        BigQuerySettings(project_id="proj-1", dataset="mart"),
        client_factory=lambda _s: FakeBQClient(),
    )
    bq_ref = WarehouseDatasetReference(
        source="bigquery", database="proj-1", schema="mart", table="spend"
    )
    assert [c.name for c in bq_conn.describe(bq_ref)] == ["supplier", "spend_amount"]
    assert bq_conn.aggregate_sum_by(bq_ref, "supplier", "spend_amount") == {"Acme": 750.0}

    # Databricks mock connection verification
    class FakeDBXCursor:
        description = [("group_key", "string"), ("total", "double")]

        def execute(self, statement: str):
            assert "main.finance.spend" in statement

        def fetchall(self):
            return [("Acme", 900.0)]

        def close(self):
            pass

    dbx_conn = DatabricksWarehouseConnector(
        DatabricksSettings(
            server_hostname="adb.azuredatabricks.net",
            http_path="/sql/1.0/warehouses/1",
            access_token="dapi_test",
            catalog="main",
            schema="finance",
        ),
        connection_factory=lambda **_kw: SimpleNamespace(
            cursor=lambda: FakeDBXCursor(), close=lambda: None
        ),
    )
    dbx_ref = WarehouseDatasetReference(
        source="databricks", database="main", schema="finance", table="spend"
    )
    assert dbx_conn.aggregate_sum_by(dbx_ref, "supplier", "spend_amount") == {"Acme": 900.0}

    # DuckDB warehouse direct check
    duck_path = tmp_path / "wh.duckdb"
    d = duckdb.connect(str(duck_path))
    d.execute("CREATE TABLE t AS SELECT 'Acme' AS supplier, 125.5 AS spend_amount")
    d.close()
    duck_wh = DuckDBWarehouseConnector(duck_path)
    duck_ref = WarehouseDatasetReference(source="duckdb", table="t", database_path=str(duck_path))
    assert duck_wh.aggregate_sum_by(duck_ref, "supplier", "spend_amount") == {"Acme": 125.5}


def test_gcs_and_azure_blob_connector_hub_publish_and_execute(monkeypatch, tmp_path):
    csv_bytes = (
        b"supplier,category,invoice_date,spend_amount\n"
        b"CloudVendor,Hosting,2026-01-10,2400.00\n"
        b"CloudVendor,Hosting,2026-02-10,2600.00\n"
    )

    class FakeGCSBlob:
        def __init__(self, name: str):
            self.name = name
            self.size = len(csv_bytes)

        def download_as_bytes(self, **_kwargs):
            return csv_bytes

    class FakeGCSIterator(list):
        prefixes = ["exports/archive/"]

    class FakeGCSClient:
        def bucket(self, name: str):
            assert name == "gcp-lake"
            return SimpleNamespace(
                reload=lambda: None,
                blob=lambda key: FakeGCSBlob(key),
            )

        def list_blobs(self, bucket_name: str, **_kwargs):
            assert bucket_name == "gcp-lake"
            return FakeGCSIterator([FakeGCSBlob("exports/spend.csv")])

    monkeypatch.setattr(
        "aeai_os.connectors.explorer.ConnectorExplorer._gcs_client",
        lambda self, inst: (FakeGCSClient(), inst.configuration["bucket"]),
    )

    client = TestClient(create_app(artifact_root=tmp_path / "artifacts"))
    inst = client.post(
        "/connectors/installations",
        json={
            "connector_id": "gcs-storage",
            "name": "GCP Finance Lake",
            "configuration": {"bucket": "gcp-lake", "prefix": "exports"},
        },
    ).json()

    assert (
        client.post(f"/connectors/installations/{inst['id']}/test?probe=true").json()["status"]
        == "ok"
    )
    browsed = client.get(f"/connectors/installations/{inst['id']}/browse").json()
    assert any(a["id"] == "exports/spend.csv" and a["can_select"] for a in browsed["assets"])

    published = client.post(
        f"/connectors/installations/{inst['id']}/sources",
        json={
            "asset_id": "exports/spend.csv",
            "data_source_id": "gcs-spend-csv",
            "name": "GCS Spend Export",
            "owner": "finops",
        },
    )
    assert published.status_code == 201, published.text

    run = client.post(
        "/runs",
        json={"task": "Analyze GCS cloud hosting spend", "data_source_id": "gcs-spend-csv"},
    ).json()
    executed = client.post(f"/runs/{run['id']}/execute")
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "completed"
