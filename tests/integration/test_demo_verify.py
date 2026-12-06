import secrets
from uuid import uuid4

from fastapi.testclient import TestClient

from scripts.demo import seed, verify
from services.backend.app import create_app
from services.backend.auth import provision
from services.backend.storage import make_engine


def test_demo_verify_closes_run_as_succeeded(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'demo.db'}")
    seed()
    operator_token, worker_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    grants = [("PROC-DEMO-001", "synthetic-v1")]
    suffix = uuid4().hex
    database = make_engine()
    provision(database, "op-" + suffix, operator_token, "operator", grants)
    provision(database, "wk-" + suffix, worker_token, "worker", grants, executor="simulation")
    database.dispose()
    with TestClient(create_app()) as client:
        result = verify(client, operator_token, worker_token)
    run = result["verification_run"]
    assert run["status"] == "succeeded"
    assert run["result"].get("error_code") != "adapter_error"
    assert run["result"]["experiment"]["executor"] == "simulation"
    assert run["result"]["sources"]
