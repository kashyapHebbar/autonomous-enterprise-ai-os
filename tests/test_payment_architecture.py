"""Real migrated databases, independent connections, concurrent workers and tenant fences."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from aeai_os.api.app import create_app
from aeai_os.monitoring.store import MonitorStore
from aeai_os.scaling.risk import latest_scan, process_next, set_scan_action, start_scan
from aeai_os.scaling.summary import ScalingError
from aeai_os.storage.job_database import job_engine
from aeai_os.storage.migrations import upgrade_database, validate_persistent_schema

BACKENDS = ["sqlite"] + (["postgresql"] if os.getenv("AEAI_TEST_POSTGRES_URL") else [])


@pytest.fixture(params=BACKENDS)
def database(request, tmp_path, monkeypatch):
    """Use a unique, empty PostgreSQL schema, never the configured service tables."""
    pg = request.param == "postgresql"
    if pg:
        base = sa.engine.make_url(os.environ["AEAI_TEST_POSTGRES_URL"])
        assert base.get_backend_name() == "postgresql"
        admin = sa.create_engine(base)
        name = "ap_test_" + uuid4().hex
        with admin.begin() as db:
            db.execute(sa.schema.CreateSchema(name))
        url = base.update_query_dict({"options": "-csearch_path=" + name}).render_as_string(
            hide_password=False
        )
    else:
        url = f"sqlite+pysqlite:///{tmp_path / 'review.db'}"
    try:
        upgrade_database(url)
        assert validate_persistent_schema(url) == []
        monkeypatch.setenv("AEAI_DATABASE_URL", url)
        monkeypatch.setenv("AEAI_ENV", "staging" if pg else "local")
        monkeypatch.setenv("AEAI_RUN_REPOSITORY_BACKEND", "sqlalchemy")
        monkeypatch.setenv("AEAI_RUN_REPOSITORY_CREATE_SCHEMA", "false")
        monkeypatch.setenv("AEAI_MONITOR_DB_PATH", str(tmp_path / "monitor.db"))
        monkeypatch.setenv("AEAI_RISK_DB_PATH", str(tmp_path / "risk.db"))
        monkeypatch.setenv("AEAI_AUTH_MODE", "token")
        monkeypatch.setenv(
            "AEAI_AUTH_TOKEN_PROFILES",
            "first=operator1|Operator|admin|a|one;second=reviewer|Reviewer|reviewer|a|one;"
            "neighbor=neighbor|Other|admin|b|one",
        )
        yield pg
    finally:
        if pg:
            with admin.begin() as db:
                db.execute(sa.schema.DropSchema(name, cascade=True))
            admin.dispose()


def parallel(fn):
    barrier = Barrier(4, timeout=15)

    def start(i):
        barrier.wait()
        return fn(i)

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(start, range(4)))


def test_parallel_monitor_claim_and_finish(database):
    stores = [MonitorStore() for _ in range(4)]
    store = stores[0]
    assert (store.engine.dialect.name == "postgresql") == database
    definition = store.create(
        organization_id="a",
        workspace_id="one",
        name="AP",
        task="Check possible duplicates",
        source_id="input",
        interval="daily",
    )
    ident = definition["id"]
    store.set_enabled(ident, "a", "one", True)
    store.heartbeat("worker-1")
    stores[1].heartbeat("worker-1")
    assert store.summary("a", "one")["worker_online"]
    claims = [row for jobs in parallel(lambda i: stores[i].claim()) for row in jobs]
    assert len(claims) == 1
    job = claims[0]
    assert not store.finish(dict(job, workspace_id="two"), status="completed")
    assert not store.history(ident, "a", "two")
    assert stores[2].finish(job, status="completed", fingerprint="first", run_id="r")
    assert not store.finish(job, status="completed", fingerprint="stale", run_id="other")
    assert store.get(ident, "a", "one")["last_fingerprint"] == "first"
    assert store.last_completed(ident, "b", "one") is None
    assert store.last_completed(ident, "a", "one")["run_id"] == "r"

    def alert(i):
        return stores[i].create_alert(
            job,
            rule="duplicate",
            severity="high",
            title="Possible duplicate",
            description="Compare invoices",
            evidence={"count": 1},
            run_id="r",
        )

    assert sum(parallel(alert)) == 1
    assert len(store.alerts("a", "one")) == 1
    assert not store.alerts("b", "one")


def test_scan_admission_checkpoint_and_worker_exclusion(database, tmp_path):
    path = tmp_path / "risk.csv"
    path.write_text(
        "supplier,category,date,amount,currency,invoice_id\n"
        + "Sample,Services,2026-01-01,0.123,KWD,INV-8\n" * 1050
    )
    jobs = parallel(lambda _: start_scan("r", path, "a", "one"))
    assert len({job["id"] for job in jobs}) == 1
    ident = jobs[0]["id"]
    assert latest_scan("r", "a", "two") is None
    with pytest.raises(KeyError):
        set_scan_action("r", ident, "a", "two", "cancel")
    calls = iter(range(501))
    assert process_next(stop=lambda: next(calls) == 500) == ident
    assert latest_scan("r", "a", "one")["rows_scanned"] == 500
    set_scan_action("r", ident, "a", "one", "resume")
    assert parallel(lambda _: process_next(worker_id="shared-name")).count(ident) == 1
    result = latest_scan("r", "a", "one")
    assert result["status"] == "completed", result
    assert result["result"]["signals"]["repeated_supplier_invoice_groups"] == 1
    assert result["result"]["metrics"]["total_amount_source_units"] == 129.15
    assert result["result"]["currency"] == "KWD"
    assert result["rows_scanned"] == 1050
    assert (job_engine("risk").dialect.name == "postgresql") == database
    with pytest.raises(ScalingError):
        set_scan_action("r", ident, "a", "one", "resume")


def test_concurrent_imports_verified_once_across_restarts(database, tmp_path):
    first = {"Authorization": "Bearer first"}
    other = {"Authorization": "Bearer neighbor"}
    second = {"Authorization": "Bearer second"}
    a = {
        "supplier": "Acme",
        "posting_id": "10",
        "invoice_date": "2026-01-01",
        "invoice_id": "INV-10",
        "payment_status": "paid",
        "amount": "15.99",
        "currency": "USD",
    }
    body = {"source": "ERP", "records": [a, dict(a, posting_id="11", payment_status="proposed")]}
    root = "/payment-review"
    with TestClient(create_app(artifact_root=tmp_path)) as api:

        def submit(_):
            response = api.post(root + "/imports/records", headers=first, json=body)
            assert response.status_code == 200, response.text
            return response.json()

        assert sum(r["new_cases"] for r in parallel(submit)) == 1
        case = api.get(root, headers=first).json()["cases"][0]
        endpoint = root + "/cases/" + case["id"] + "/decisions"
        assert api.get(root, headers=other).json()["cases"] == []
        assert api.get(root + "/cases/" + case["id"], headers=other).status_code == 404

        def act(headers, action, version, **data):
            return api.post(
                endpoint,
                headers=headers,
                json={
                    "action": action,
                    "version": version,
                    "reason": "Checked invoice",
                    **data,
                },
            )

        assert act(first, "refer", 1).status_code == 200
        proof = act(first, "evidence", 2, kind="void", amount="15.99", reference="V-15").json()
        ident = proof["outcomes"][0]["id"]
        if database:
            assert act(first, "verify", 3, outcome_id=ident).status_code == 403
        responses = parallel(lambda _: act(second, "verify", 3, outcome_id=ident))
        assert sorted(r.status_code for r in responses) == [200, 409, 409, 409]
    with TestClient(create_app(artifact_root=tmp_path)) as api:
        data = api.get(root, headers=first).json()
        assert data["total"] == 1 and data["open"] == 0
        assert data["currencies"]["USD"]["prevented"] == "15.99"
        assert api.get(root + "/register.csv", headers=first).text.count("V-15") == 1


def test_production_never_falls_back_to_sqlite(tmp_path, monkeypatch):
    monkeypatch.setenv("AEAI_RUN_REPOSITORY_BACKEND", "sqlalchemy")
    monkeypatch.setenv("AEAI_DATABASE_URL", f"sqlite:///{tmp_path / 'dev.sqlite'}")
    monkeypatch.setenv("AEAI_ENV", "production")
    for kind in ["monitor", "risk"]:
        with pytest.raises(ValueError, match="PostgreSQL"):
            job_engine(kind, tmp_path / "other.db")


def test_source_catalog_is_scoped_and_visible_to_another_worker(database, tmp_path, monkeypatch):
    monkeypatch.setenv("AEAI_LOCAL_SOURCE_CATALOG_PATH", str(tmp_path / "sources.json"))
    first = {"Authorization": "Bearer first"}
    other = {"Authorization": "Bearer neighbor"}
    params = {
        "source_type": "local_file",
        "id": "ap-export",
        "name": "AP invoices",
        "owner": "operator1",
        "dataset_uri": "examples/procurement_demo.csv",
    }
    with TestClient(create_app(artifact_root=tmp_path)) as writer:
        r = writer.post("/data-sources", headers=first, json=params)
        assert r.status_code == 201, r.text
        assert writer.post("/data-sources", headers=first, json=params).status_code == 409
        assert writer.post("/data-sources", headers=other, json=params).status_code == 201
    with TestClient(create_app(artifact_root=tmp_path)) as worker:
        records = worker.get("/data-sources", headers=first).json()
        assert len(records) == 1 and records[0]["organization_id"] == "a"
        assert worker.post("/data-sources/ap-export/validate", headers=first).status_code == 200
        res = worker.post(
            "/monitoring/monitors",
            headers=first,
            json={
                "source_id": "ap-export",
                "name": "AP review",
                "task": "Check procurement anomalies",
                "interval": "daily",
            },
        )
        assert res.status_code == 201, res.text
        assert worker.get("/monitoring/monitors", headers=other).json() == []
        if database:
            assert not (tmp_path / "sources.json").exists()
            assert (
                worker.post(
                    "/runs",
                    headers=first,
                    json={
                        "task": "Procurement review",
                        "dataset_uri": str(tmp_path / "outside.csv"),
                    },
                ).status_code
                == 403
            )
            assert worker.post("/llm/runtime-config", headers=first, json={}).status_code == 403


def test_private_sources_reject_cross_workspace_paths(tmp_path, monkeypatch):
    from aeai_os.security.workspaces import allowed_file

    monkeypatch.chdir(tmp_path)
    for name in ["one", "two"]:
        folder = tmp_path / "data" / "org" / name
        folder.mkdir(parents=True)
        (folder / "export.csv").touch()
    assert allowed_file("data/org/one/export.csv", "org", "one")
    assert not allowed_file("data/org/two/export.csv", "org", "one")
    assert not allowed_file("data/org/one/export.csv", "../org", "one")
    (tmp_path / "data/org/one/link.csv").symlink_to(tmp_path / "data/org/two/export.csv")
    assert not allowed_file("data/org/one/link.csv", "org", "one")


def test_deployed_credential_grant_checks_destination_workspace_and_revocation():
    import json

    from aeai_os.connectors import ConnectorInstallationError, build_default_connector_registry
    from aeai_os.settings import AppSettings

    grant = {
        "connector_id": "snowflake-default",
        "organization_id": "org",
        "workspace_id": "one",
        "credential_reference": "aws-secrets://org/finance",
        "configuration": {
            "account": "acme.eu-west-1",
            "warehouse": "DEMO",
            "database": "DATA",
            "schema": "PUBLIC",
        },
    }
    env = {"AEAI_CONNECTOR_GRANTS": json.dumps([grant]), "OTHER_APP_SECRET": "unrelated"}

    class Resolver:
        def resolve(self, ref):
            assert ref == grant["credential_reference"]
            return {"SNOWFLAKE_USER": "reader"}

    registry = build_default_connector_registry(
        AppSettings(environment="production"), env=env, credential_resolver=Resolver()
    )

    def create(**kwargs):
        return registry.create_installation(**{**grant, **kwargs}, created_by="operator", name="AP")

    installation = create()
    values = registry.resolve_installation_environment(installation)
    assert values["SNOWFLAKE_USER"] == "reader" and "OTHER_APP_SECRET" not in values
    with pytest.raises(ConnectorInstallationError):
        create(configuration={**grant["configuration"], "account": "other"})
    with pytest.raises(ConnectorInstallationError):
        create(workspace_id="two")
    with pytest.raises(ConnectorInstallationError):
        create(credential_reference="not-a-reference")
    env["AEAI_CONNECTOR_GRANTS"] = "[]"
    with pytest.raises(ConnectorInstallationError):
        registry.resolve_installation_environment(installation)


def test_stale_worker_cannot_publish_after_lease_reassigned(tmp_path):
    from aeai_os.scaling import risk
    from aeai_os.storage.job_schema_v1 import scans

    path = tmp_path / "data.csv"
    path.write_text("supplier,category,amount\nDemo,Office,12\n")
    spool = tmp_path / "risk.db"
    job = start_scan("r", path, "org", "ws", db_path=spool)
    engine = risk._engine(spool)
    original = risk._claim(engine, "first")
    with engine.begin() as con:
        con.execute(scans.update().where(scans.c.id == job["id"]).values(updated_at=0))
    current = risk._claim(engine, "second")
    with pytest.raises(ScalingError, match="lease"):
        risk._run_job(engine, original, lambda: False)
    risk._run_job(engine, current, lambda: False)
    assert latest_scan("r", "org", "ws", db_path=spool)["status"] == "completed"
