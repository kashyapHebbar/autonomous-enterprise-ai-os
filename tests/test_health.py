from aeai_os.api.health import build_health_payload


def test_health_payload_has_expected_shape():
    payload = build_health_payload()

    assert payload["service"] == "autonomous-enterprise-ai-os"
    assert payload["environment"] == "local"
    assert payload["status"] == "ok"

    component_names = {component["name"] for component in payload["components"]}
    assert {
        "api",
        "orchestrator",
        "agent_registry",
        "connector_registry",
        "data_source_registry",
        "artifact_store",
        "run_repository",
        "tracing",
    } <= component_names

    run_repository = next(
        component for component in payload["components"] if component["name"] == "run_repository"
    )
    assert run_repository["backend"] == "memory"
    assert run_repository["create_schema"] is True

    tracing = next(
        component for component in payload["components"] if component["name"] == "tracing"
    )
    assert tracing["exporter"] == "none"
    assert tracing["status"] == "not_configured"


def test_health_reports_live_configuration_and_scoped_job_totals(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from aeai_os.api.app import create_app
    from aeai_os.runs.repository import InMemoryRunRepository

    monkeypatch.setenv("AEAI_MONITOR_DB_PATH", str(tmp_path / "monitor.db"))
    repository = InMemoryRunRepository()
    app = create_app(repository=repository, artifact_root=tmp_path)
    for index in range(201):
        run = repository.create_run(f"Investigation {index}")
        repository.enqueue_workflow_job(run_id=run.id, workflow_name="dynamic_analysis")

    with TestClient(app) as client:
        components = {c["name"]: c for c in client.get("/health").json()["components"]}
        assert components["agent_registry"]["count"] == len(
            app.state.agent_registry.list_agent_types()
        )
        assert components["agent_registry"]["status"] == "ok"
        assert components["orchestrator"]["status"] == "configured"
        status = client.get("/operations/status").json()
        assert status["queue"]["queued"] == 201
        assert len(status["jobs"]) == 50
        assert status["jobs"][0]["run_id"] == run.id
