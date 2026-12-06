"""O: cenário da "Análise sintética" de docs/04-operacoes/indicadores.md, reproduzido e conferido.

Três runs de simulação (caminho de scripts/demo.py), um run com três leituras 404 e uma escrita
repetida (replay) e um run deixado na fila. Dados fictícios; não medem desempenho real.
"""

import json
from uuid import uuid4

import pytest

from scripts import demo, export_chat, indicators


@pytest.fixture(autouse=True)
def long_lease(monkeypatch):
    monkeypatch.setenv("RUN_LEASE_SECONDS", "3600")


def test_synthetic_analysis_numbers(client, corpus, engine, tmp_path):
    process, _ = corpus
    scope = {
        k: getattr(process, k) for k in ("process_id", "corpus_version", "requirements_version")
    }
    worker_token = client.worker_headers["Authorization"].split()[1]

    def submit(task_id):
        response = client.post(
            "/runs",
            headers=client.operator_headers,
            json={
                **scope,
                "task": "Tarefa sintética",
                "task_id": task_id,
                "idempotency_key": str(uuid4()),
            },
        )
        assert response.status_code == 202, response.text
        return response.json()["run_id"]

    def claim(run_id):
        response = client.post(
            "/runs/claim",
            headers=client.worker_headers,
            json={"executor": "simulation", "run_id": run_id},
        )
        assert response.status_code == 200, response.text
        return response.json()

    for task in ("DEV-001", "DEV-002", "DEV-003"):
        demo._run_simulation(client, worker_token, claim(submit(task)))
    run_id = submit("DEV-004")
    value = claim(run_id)
    headers = {**client.worker_headers, "X-Run-Token": value["run_token"]}

    def tool(name, body, call_id):
        return client.post(
            f"/tools/{name}",
            headers={**headers, "X-Tool-Call-Id": call_id},
            json={**value["context"], **body},
        )

    assert tool("consultar_processo", {}, "c1").status_code == 200
    for i in range(3):
        assert (
            tool("ler_documento", {"document_id": f"DOC-INEXISTENTE-{i}"}, f"bad-{i}").status_code
            == 404
        )
    write = {
        "idempotency_key": "min-1",
        "content": "Minuta sintética",
        "evidence": [
            {
                "kind": "inventory",
                "process_id": process.process_id,
                "corpus_version": process.corpus_version,
            }
        ],
        "evidence_note": "Sintético.",
    }
    assert tool("salvar_minuta", write, "w1").status_code == 200
    assert tool("salvar_minuta", write, "w1").json()["replayed"] is True
    done = client.post(
        f"/runs/{run_id}/result",
        headers=headers,
        json={"status": "failed", "error_code": "adapter_error"},
    )
    assert done.status_code == 200, done.text
    submit("DEV-005")  # fica na fila

    path = tmp_path / "synthetic.jsonl"
    assert export_chat.export_file(engine, path, kind="all") == 5
    runs = indicators.load_runs(path.read_text(encoding="utf-8").splitlines())
    result = indicators.compute(runs)

    def counts(name):
        block = result[name]
        return block["numerator"], block["denominator"]

    assert counts("logical_success") == (14, 17)
    assert counts("attempt_error") == (3, 18)
    assert counts("retry_recovery") == (0, 3)
    assert result["retry_recovery"]["calls_with_new_attempt"] == 0
    assert counts("confirmed_effect") == (1, 1)
    assert result["confirmed_effect"]["replay_phases"] == 1
    assert counts("finished_runs") == (4, 4)
    assert result["finished_runs"]["distribution"]["succeeded"] == 3
    assert result["finished_runs"]["distribution"]["failed"] == 1
    assert result["finished_runs"]["gaps"]["runs_ativos_sem_inicio"] == 1
    assert counts("iterations") == (17, 4)
    assert result["iterations"]["value"] == {"median": 4, "p95": 5}
    assert result["unobserved_calls"]["value"] is None
    assert result["unobserved_calls"]["null_reason"] == "export sem --include-content"
    by_task = indicators.report(runs, "task")["groups"]
    assert by_task["DEV-004"]["logical_success"]["value"] == 0.4
    assert by_task["DEV-004"]["attempt_error"]["value"] == 0.5
    assert by_task["DEV-001"]["logical_success"]["value"] == 1.0
    assert by_task["DEV-005"]["logical_success"]["value"] is None
    json.dumps(result)
