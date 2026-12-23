"""Boundary, warehouse and job lease regressions from the analytics review."""

import sqlite3
import time
from types import SimpleNamespace

import pytest

from aeai_os.agents.sql_analyst import execute_governed_sql_analysis, stream_governed_sql_analysis
from aeai_os.analytics.kpis import analyze_procurement_dataset
from aeai_os.data.duckdb_engine import DuckDBDatasetAdapter, analyze_procurement_out_of_core
from aeai_os.data.warehouse import WarehouseDatasetAdapter, WarehouseDatasetReference
from aeai_os.quality.reconcile import stream_reconcile
from aeai_os.runs.repository import InMemoryRunRepository
from aeai_os.runs.sqlalchemy_repository import SQLAlchemyRunRepository
from aeai_os.scaling.summary import stream_financial_summary
from aeai_os.schemas.enums import RunStatus
from aeai_os.settings import AppSettings
from aeai_os.workflows import worker


def _analyze(path, rows):
    path.write_text("supplier,category,amount,invoice_id\n" + rows, encoding="utf-8")
    analysis = analyze_procurement_dataset(DuckDBDatasetAdapter.from_path(path)).to_dict()
    assert stream_reconcile(path, analysis)["status"] == "verified"
    return analysis


def test_zero_value_invoice_does_not_change_total_spend(tmp_path):
    rows = "ABC,Supply,(100),credit\n" + "".join(f"ABC,Supply,1,i{i}\n" for i in range(24_999))
    before = _analyze(tmp_path / "before.csv", rows)
    after = _analyze(tmp_path / "after.csv", rows + "ABC,Supply,0,last\n")
    assert before["kpis"]["total_spend"] == after["kpis"]["total_spend"] == 24_899


def test_extra_unique_invoice_preserves_duplicate_exposure(tmp_path):
    rows = "ABC,Supply,10,duplicate\n" * 3_000 + "".join(
        f"ABC,Supply,10,i{i}\n" for i in range(22_000)
    )
    before = _analyze(tmp_path / "before.csv", rows)
    after = _analyze(tmp_path / "after.csv", rows + "ABC,Supply,10,last\n")
    keys = ("anomaly_count", "high_risk_count", "risk_exposure")
    assert tuple(before["kpis"][k] for k in keys) == (3000, 3000, 30000)
    assert tuple(after["kpis"][k] for k in keys) == tuple(before["kpis"][k] for k in keys)

    profile = after["supplier_risk_profiles"][0]
    assert profile["spend"] == 250_010
    assert profile["anomaly_count"] == 3_000
    assert profile["anomaly_exposure"] == 30_000
    assert len(after["anomalies"]) == 2500
    assert after["anomaly_intelligence"]["details_truncated"]
    assert after["anomaly_intelligence"]["summary"] == before["anomaly_intelligence"]["summary"]


@pytest.mark.parametrize("persistent", [False, True])
def test_worker_keeps_an_active_claim(monkeypatch, tmp_path, persistent):
    repo = (
        SQLAlchemyRunRepository.from_url(
            f"sqlite+pysqlite:///{tmp_path / 'jobs.db'}", create_schema=True
        )
        if persistent
        else InMemoryRunRepository()
    )
    run = repo.create_run("Check active lease renewal")
    job = worker.enqueue_procurement_workflow(repo, run.id)
    other_claims = []

    def slow_workflow(**kwargs):
        time.sleep(1.3)  # Leave room for periodic renewal during a one-second lease.
        other_claims.append(
            repo.claim_next_workflow_job(
                worker_id="B", workflow_name="procurement", stale_after_seconds=1
            )
        )
        return SimpleNamespace(status=RunStatus.COMPLETED)

    monkeypatch.setattr(worker, "execute_procurement_workflow", slow_workflow)
    first = worker.WorkflowWorker(repo, tmp_path, worker_id="A", claim_timeout_seconds=1)
    completed = first.process_next_job()
    assert other_claims == [None]
    assert completed.id == job.id


def test_warehouse_count_is_complete_or_explicitly_partial(tmp_path):
    db = tmp_path / "warehouse.db"
    conn = sqlite3.connect(db)
    try:
        conn.execute("CREATE TABLE invoices (invoice_id INTEGER)")
        conn.executemany("INSERT INTO invoices VALUES (?)", ((i,) for i in range(50_001)))
        conn.commit()
    finally:
        conn.close()
    result, _ = execute_governed_sql_analysis(
        question="",
        explicit_sql="SELECT COUNT(*) AS total_rows FROM dataset",
        preferred_chart_kind="table",
        dataset_uri=f"sqlite://{db}#invoices",
        dataset_metadata={"source": "warehouse", "format": "sqlite"},
        organization_id="review",
        artifact_root=tmp_path,
        gateway=None,
        settings=None,
        query_id="review_count",
    )
    assert result["rows"] == [{"total_rows": 50_000}]
    assert "Partial warehouse" in result["source_warning"]
    assert result["source_warning"] in result["limitations"]
    assert result["answer"] == result["source_warning"]


def test_money_matches_across_python_duckdb_and_decimal_audits(tmp_path):
    path = tmp_path / "credits.csv"
    rows = "".join(f"ABC,Supply,1,i{i}\n" for i in range(60)) + (
        'ABC,Supply,"(£1,000.25)",credit\n'
        "ABC,Supply,£20.50,expense\n"
        "ABC,Supply,10%,percent\n"
        "ABC,Supply,Infinity,infinite\n"
        "ABC,Supply,(invalid),invalid\n"
        "ABC,Supply,(-5),double_negative\n"
        "NA,NA,0,empty\n"
    )
    small = _analyze(path, rows)
    large = analyze_procurement_out_of_core(path)
    assert small["kpis"] == large["kpis"]
    assert small["dataset"]["currency"] == large["dataset"]["currency"] == "GBP"
    assert large["dataset"]["invalid_amount_rows"] == 4
    assert large["kpis"]["total_spend"] == -919.75
    assert stream_reconcile(path, large)["status"] == "verified"
    assert stream_financial_summary(path)["metrics"]["total_spend"] == -919.75


def test_detail_limit_does_not_change_outliers_savings_or_ranking(tmp_path, monkeypatch):
    monkeypatch.setattr("aeai_os.data.duckdb_engine.MAX_ANOMALY_DETAILS", 2)
    path = tmp_path / "risk.csv"
    rows = "".join(f"A,X,10,i{i}\n" for i in range(30))
    rows += "A,X,900,a\nA,X,800,b\nB,Y,500,dup\nB,Y,500,dup\n"
    small = _analyze(path, rows)
    large = analyze_procurement_out_of_core(path)
    assert large["kpis"]["outlier_count"] == 4
    assert large["kpis"] == small["kpis"]
    assert large["supplier_risk_profiles"] == small["supplier_risk_profiles"]
    assert large["savings_opportunities"] == small["savings_opportunities"]
    assert large["anomalies"] == small["anomalies"][:2]


@pytest.mark.parametrize(
    "size,cap,partial", [(2, 5, False), (3, 5, False), (4, 5, True), (4, 2, True)]
)
def test_warehouse_probe_respects_both_limits(size, cap, partial):
    connector = SimpleNamespace(
        settings=SimpleNamespace(row_limit=cap),
        fetch_rows=lambda ref, limit: [{"v": i} for i in range(min(size, limit, cap))],
    )
    adapter = WarehouseDatasetAdapter(
        connector, WarehouseDatasetReference(source="sqlite", table="records"), row_limit=3
    )
    assert len(adapter.rows()) == min(3, size, cap)
    assert bool(adapter.source_warning) is partial


def test_streamed_sql_preserves_connector_warning_and_skips_commentary(tmp_path, monkeypatch):
    class Gateway:
        model = "test"

        def generate(self, **kwargs):
            assert kwargs["schema_name"] == "enterprise_governed_sql_plan"
            return {"sql": "SELECT COUNT(*) AS n FROM dataset"}

    connector = SimpleNamespace(
        row_limit=2,
        describe=lambda ref: [SimpleNamespace(name="id")],
        fetch_rows=lambda ref, limit: [{"id": 1}, {"id": 2}],
    )
    monkeypatch.setattr(
        "aeai_os.agents.sql_analyst.default_warehouse_registry",
        lambda: SimpleNamespace(connector_for_reference=lambda ref: connector),
    )
    packets = list(
        stream_governed_sql_analysis(
            question="How many invoices?",
            explicit_sql=None,
            preferred_chart_kind="table",
            dataset_uri=f"sqlite://{tmp_path / 'invoice.db'}#invoices",
            dataset_metadata={},
            organization_id="review",
            artifact_root=tmp_path,
            gateway=Gateway(),
            settings=AppSettings(analyst_commentary_enabled=True),
            query_id="limited",
        )
    )
    result = packets[-1]["result"]
    assert result["rows"] == [{"n": 2}]
    assert result["source_warning"] in result["limitations"]
    assert result["answer"] == result["source_warning"]
    assert "source_limit" in [p.get("stage") for p in packets]
    assert "commentary" not in [p.get("stage") for p in packets]
