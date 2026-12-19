"""Concurrency, parallel DAG execution, SQLite WAL multi-worker, and streaming scale tests."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from aeai_os.agents.base import AgentInput, AgentOutput
from aeai_os.agents.registry import build_default_registry
from aeai_os.api.app import create_app
from aeai_os.connectors import build_default_connector_registry
from aeai_os.data.profiling import profile_csv_dataset, profile_tabular_rows
from aeai_os.data.sources import DataSourceRegistry
from aeai_os.orchestration.graph import ExecutionGraph, ExecutionNode
from aeai_os.orchestration.service import OrchestratorService
from aeai_os.runs.models import AgentEventRecord
from aeai_os.runs.repository import InMemoryRunRepository, utc_now
from aeai_os.runs.sqlalchemy_repository import SQLAlchemyRunRepository
from aeai_os.schemas.enums import AgentEventType, ArtifactType, RunStatus
from aeai_os.settings import get_settings
from aeai_os.storage import LocalArtifactStore
from aeai_os.workflows.worker import WorkflowWorker, enqueue_dynamic_workflow


class TimedAgent:
    def __init__(self, agent_type: str, artifact_id: str, delay: float = 0.22) -> None:
        self.agent_type = agent_type
        self.artifact_id = artifact_id
        self.delay = delay

    def execute(self, agent_input: AgentInput) -> AgentOutput:
        del agent_input
        time.sleep(self.delay)
        return AgentOutput(
            status="succeeded",
            summary=f"{self.agent_type} done",
            artifacts=[self.artifact_id],
        )


def test_orchestrator_executes_independent_dag_branches_in_parallel():
    repo = InMemoryRunRepository()
    run = repo.create_run("Parallel branch execution test")
    service = OrchestratorService(
        repository=repo,
        registry=build_default_registry(),
        agents={
            "data_retrieval": TimedAgent("data_retrieval", "art_profile", delay=0.02),
            "visualization": TimedAgent("visualization", "art_viz", delay=0.25),
            "investigation": TimedAgent("investigation", "art_inv", delay=0.25),
            "report": TimedAgent("report", "art_rep", delay=0.02),
        },
        max_parallel_nodes=4,
    )
    graph = ExecutionGraph(
        run_id=run.id,
        nodes=[
            ExecutionNode(id="root", agent="data_retrieval", task="Profile data"),
            ExecutionNode(
                id="branch_viz", agent="visualization", task="Build charts", depends_on=["root"]
            ),
            ExecutionNode(
                id="branch_inv", agent="investigation", task="Rank anomalies", depends_on=["root"]
            ),
            ExecutionNode(
                id="join_rep",
                agent="report",
                task="Compile report",
                depends_on=["branch_viz", "branch_inv"],
            ),
        ],
    )
    t0 = time.perf_counter()
    result = service.execute_run(run.id, graph)
    elapsed = time.perf_counter() - t0

    assert result.status == RunStatus.COMPLETED
    assert set(result.completed_node_ids) == {"root", "branch_viz", "branch_inv", "join_rep"}
    # Sequential execution would require >= 0.54s; parallel branch execution completes in ~0.30s.
    assert elapsed < 0.46, f"Expected parallel execution under 0.46s, took {elapsed:.3f}s"
    saved = repo.get_checkpoint(run.id).state["artifacts"]
    assert saved["branch_viz"] == ["art_viz"]
    assert saved["branch_inv"] == ["art_inv"]


def test_multi_worker_concurrent_execution_on_sqlite_wal(tmp_path, monkeypatch):
    monkeypatch.setenv("AEAI_LLM_ENABLED", "false")
    db_url = f"sqlite:///{tmp_path / 'concurrent.db'}"
    repo = SQLAlchemyRunRepository.from_url(db_url, create_schema=True)
    store = LocalArtifactStore(tmp_path / "artifacts")
    csv_uri = str(Path("examples/procurement_demo.csv").resolve())

    run_ids = []
    for idx in range(4):
        run = repo.create_run(
            f"Concurrent procurement analysis {idx}",
            metadata={"organization_id": "local-org", "workspace_id": "default"},
        )
        repo.add_artifact(
            run_id=run.id,
            artifact_type=ArtifactType.DATASET,
            uri=csv_uri,
            metadata={"source": "reference", "format": "csv"},
        )
        enqueue_dynamic_workflow(repo, run.id)
        run_ids.append(run.id)

    def worker_slot(slot: int):
        w = WorkflowWorker(
            repository=repo,
            artifact_root=tmp_path / "artifacts",
            worker_id=f"concurrent_slot_{slot}",
            artifact_store=store,
        )
        while w.process_next_job() is not None:
            pass

    threads = [threading.Thread(target=worker_slot, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    for rid in run_ids:
        assert repo.get_run(rid).status == RunStatus.COMPLETED


def test_streaming_csv_profiler_matches_tabular_profiler():
    path = Path("examples/ai_os_procurement_test.csv")
    streamed = profile_csv_dataset(path)
    import csv

    with path.open(newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        rows = list(r)
        fields = list(r.fieldnames or [])
    eager = profile_tabular_rows(str(path), rows, fields)

    assert streamed.row_count == eager.row_count
    assert streamed.column_count == eager.column_count
    assert streamed.quality_summary == eager.quality_summary
    for sc, ec in zip(streamed.columns, eager.columns, strict=True):
        assert sc.name == ec.name
        assert sc.inferred_type == ec.inferred_type
        assert sc.missing_count == ec.missing_count
        assert sc.unique_count == ec.unique_count
        assert sc.summary_statistics == ec.summary_statistics


def test_data_source_registry_resolves_underscore_and_hyphen_ids():
    reg = DataSourceRegistry(connector_registry=build_default_connector_registry(get_settings()))
    created = reg.register(
        data_source_id="finance_q4_ledger",
        name="Finance Q4 Ledger",
        source_type="local_file",
        dataset_uri="examples/procurement_demo.csv",
        owner="kashyap",
    )
    assert created.id == "finance-q4-ledger"
    assert reg.get("finance_q4_ledger").id == "finance-q4-ledger"
    assert reg.validate("finance_q4_ledger").status == "ok"


def test_operations_usage_summary_aggregates_without_fanout(tmp_path, monkeypatch):
    monkeypatch.setenv("AEAI_MONITOR_DB_PATH", str(tmp_path / "monitors.db"))
    repo = InMemoryRunRepository()
    run = repo.create_run(
        "LLM cost aggregation check",
        metadata={"organization_id": "local-org", "workspace_id": "default"},
    )
    repo.add_event(
        AgentEventRecord(
            id="evt_usage_1",
            run_id=run.id,
            node_id="llm_budget",
            event_type=AgentEventType.LOG.value,
            created_at=utc_now(),
            payload={
                "llm_usage_summary": {
                    "model_calls": 2,
                    "model_calls_completed": 2,
                    "model_calls_blocked": 0,
                    "estimated_input_units": 400,
                    "estimated_output_units": 150,
                    "estimated_cost_usd": 0.00012,
                    "app_ledger_booked_usd": 0.00012,
                    "monthly_app_budget_usd": 4.5,
                    "month": "2026-12",
                }
            },
        )
    )
    client = TestClient(create_app(repository=repo, artifact_root=tmp_path / "artifacts"))
    res = client.get("/operations/usage-summary")
    assert res.status_code == 200
    body = res.json()
    assert body["totals"]["calls"] == 2
    assert body["totals"]["input_tokens"] == 400
    assert len(body["runs"]) == 1
