"""Demonstração verificável, local ou via API HTTP; somente corpus fictício."""

import argparse
import asyncio
import json
import os
import secrets
import time
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from agents.simulation import SimulationAdapter
from agents.worker import execute
from contracts.execution import ClaimedRun
from pipelines.documents.ingest import chunk_document, load_fixture
from scripts.checklist import import_checklist
from services.backend.app import create_app
from services.backend.auth import provision
from services.backend.storage import ingest, initialize, make_engine

ROOT = Path(__file__).resolve().parents[1]


def seed() -> int:
    engine = make_engine()
    initialize(engine)
    process, document = load_fixture(ROOT / "examples")
    try:
        count = ingest(engine, process, document, chunk_document(document))
        import_checklist(
            engine,
            process.process_id,
            process.corpus_version,
            process.requirements_version,
            json.loads((ROOT / "examples/requirements.json").read_text(encoding="utf-8")),
        )
        return count
    finally:
        engine.dispose()


def _await_worker(client, headers, run_id) -> dict:
    # Um worker já ativo pode ter reservado a verificação; nunca assumir outra tarefa.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = client.get(f"/runs/{run_id}", headers=headers)
        state.raise_for_status()
        if state.json()["status"] == "succeeded":
            return state.json()
        if state.json()["status"] in {"failed", "timed_out"}:
            raise RuntimeError("Worker não concluiu a verificação da demo.")
        time.sleep(0.2)
    raise RuntimeError("A verificação continua em execução; consulte o run_id no portal.")


def _async_client(client, worker_token) -> httpx.AsyncClient:
    # TestClient já executou o lifespan; o ASGITransport reutiliza a mesma aplicação (e o
    # mesmo estado/banco) sem iniciar outro servidor. Em modo HTTP basta a mesma base_url.
    headers = {"Authorization": f"Bearer {worker_token}"}
    app = getattr(client, "app", None)
    if app is not None:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
            timeout=15,
        )
    return httpx.AsyncClient(base_url=str(client.base_url), headers=headers, timeout=15)


async def _simulate(async_client, claim) -> None:
    execution = ClaimedRun.model_validate(claim)
    await execute(async_client, execution, SimulationAdapter())


def _run_simulation(client, worker_token, claim) -> None:
    async def go():
        async with _async_client(client, worker_token) as async_client:
            await _simulate(async_client, claim)

    asyncio.run(go())


def _check_evidence(run) -> None:
    result = run["result"]
    used = {call["tool"] for call in result["experiment"]["tool_calls"]}
    if not result["sources"] or not {"consultar_processo", "buscar_documentos"} <= used:
        raise RuntimeError("A run da demo não registrou evidências do processo.")
    if run["context"]["process_id"] != result["experiment"]["process_id"]:
        raise RuntimeError("A run da demo registrou evidência de outro processo.")


def verify(client, operator_token, worker_token) -> dict:
    operator = {"Authorization": f"Bearer {operator_token}"}
    scope = {
        "process_id": "PROC-DEMO-001",
        "corpus_version": "synthetic-v1",
        "requirements_version": "demo-v1",
    }
    response = client.post(
        "/runs",
        headers=operator,
        json={
            **scope,
            "task": "Conferência da base fictícia",
            "task_id": "DEV-DEMO",
            "idempotency_key": str(uuid4()),
        },
    )
    response.raise_for_status()
    run_id = response.json()["run_id"]
    response = client.post(
        "/runs/claim",
        headers={"Authorization": f"Bearer {worker_token}"},
        json={"executor": "simulation", "run_id": run_id},
    )
    response.raise_for_status()
    if response.status_code == 204:
        return {"verification_run": _await_worker(client, operator, run_id)}
    claim = response.json()
    _run_simulation(client, worker_token, claim)
    state = client.get(f"/runs/{run_id}", headers=operator)
    state.raise_for_status()
    if state.json()["status"] != "succeeded":
        raise RuntimeError(f"A run da demo terminou como {state.json()['status']}.")
    _check_evidence(state.json())
    return {"verification_run": state.json()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="Consulta API HTTP já populada; não ingere remotamente.")
    parser.add_argument("--seed-only", action="store_true")
    args = parser.parse_args()
    if args.url and args.seed_only:
        parser.error("Use --url ou --seed-only, separadamente.")
    if not args.url:
        print(f"Chunks novos persistidos: {seed()}")
    if args.seed_only:
        return
    if args.url:
        with httpx.Client(base_url=args.url, timeout=15) as client:
            result = verify(
                client, os.environ["BACKEND_OPERATOR_TOKEN"], os.environ["BACKEND_WORKER_TOKEN"]
            )
    else:
        operator_token, worker_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        database = make_engine()
        grants = [("PROC-DEMO-001", "synthetic-v1")]
        suffix = uuid4().hex
        provision(database, "demo-operator-" + suffix, operator_token, "operator", grants)
        provision(
            database, "demo-worker-" + suffix, worker_token, "worker", grants, executor="simulation"
        )
        database.dispose()
        # Outra engine/conexão comprova leitura após commit, usando a API ASGI real.
        with TestClient(create_app()) as client:
            result = verify(client, operator_token, worker_token)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
