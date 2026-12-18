from fastapi.testclient import TestClient

from aeai_os.api.app import create_app


def test_accounts_isolate_workspace_and_revoke_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("AEAI_ACCOUNT_DIR", str(tmp_path / "accounts"))
    monkeypatch.setenv("AEAI_MONITOR_DB_PATH", str(tmp_path / "monitors.db"))
    monkeypatch.setenv("AEAI_AUTH_MODE", "session")
    monkeypatch.setenv("AEAI_LOCAL_SOURCE_CATALOG_PATH", str(tmp_path / "sources.json"))
    app = create_app(artifact_root=tmp_path)
    header = {"X-AEAI-Client": "workspace"}
    a = TestClient(app, headers=header)
    b = TestClient(app, headers=header)
    assert a.get("/runs").status_code == 401
    assert a.get("/metrics").status_code == 401
    assert TestClient(app).post("/auth/register", json={}).status_code == 403
    owner = {"username": "testowner", "password": "local-test-only-987"}
    code = (tmp_path / "accounts" / "owner-invite.txt").read_text().strip()
    assert a.post("/auth/register", json={**owner, "invitation": code}).status_code == 201
    assert a.get("/auth/me").json()["organization_id"] == "local-org"
    invite = a.post("/auth/invitations").json()["invitation"]
    other = {**owner, "username": "second", "invitation": invite}
    assert b.post("/auth/register", json=other).status_code == 201
    assert b.post("/auth/register", json={**other, "username": "third"}).status_code == 400
    assert b.post("/auth/invitations").status_code == 403
    assert (
        a.get("/auth/me").json()["organization_id"] != b.get("/auth/me").json()["organization_id"]
    )
    assert b.get("/runs", headers={"X-AEAI-User": "testowner"}).status_code == 401
    assert (
        b.post(
            "/runs", json={"task": "Private run", "dataset_uri": str(tmp_path / "secret.csv")}
        ).status_code
        == 403
    )
    run = a.post(
        "/runs", json={"task": "Owner analysis", "dataset_uri": "examples/sales_demo.csv"}
    ).json()
    assert b.get("/runs").json() == []
    assert b.get("/runs/" + run["id"]).status_code == 404
    assert "aeai_runs_total 0" in b.get("/metrics").text
    assert (
        b.post(
            "/runs", json={"task": "Member analysis", "dataset_uri": "examples/sales_demo.csv"}
        ).status_code
        == 201
    )
    assert len(a.get("/runs").json()) == 1
    cookie = a.cookies.get("aeai_session")
    assert a.post("/auth/logout").status_code == 200
    a.cookies.set("aeai_session", cookie)
    assert a.get("/auth/me").status_code == 401
    assert b.get("/auth/me").status_code == 200
    assert (
        a.post("/auth/login", json={**owner, "password": "wrong-password-000"}).status_code == 401
    )
    response = a.post("/auth/login", json=owner)
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "samesite=strict" in response.headers["set-cookie"].lower()
    assert cookie not in response.headers["set-cookie"]
    assert a.post("/auth/register", json={**other, "invitation": code}).status_code == 400
