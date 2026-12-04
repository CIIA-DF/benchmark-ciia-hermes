"""Teste E2E do pipeline v2: worker -> banco SQLite -> export_chat -> canonical_v2 -> avaliação."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from agents.hermes.adapter import adapter as hermes_adapter
from agents.langgraph.bridge import adapter as langgraph_adapter
from agents.worker import execute
from contracts.execution import ClaimedRun
from contracts.models import ExperimentRun
from evaluation.canonical_v2 import (
    compute_canonical_v2_indicators,
    load_canonical_v2_jsonl,
    load_runs_from_canonical_jsonl,
)
from evaluation.error_analysis import save_error_analysis_report
from evaluation.export_dashboard import export_dashboard
from evaluation.metrics import (
    main as metrics_main,
)
from evaluation.metrics import (
    paired_comparison,
    save_latex_tables,
    save_preliminary_report,
)
from evaluation.rubric import compare_layer1_and_layer2, export_blind_review_package
from pipelines.documents.ingest import chunk_document
from scripts.export_chat import export_file
from services.backend.auth import provision
from services.backend.schema import artifacts


def _tool_req(call_id: str, name: str, arguments: dict) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ],
    }


def _final_msg(text: str) -> dict:
    return {"role": "assistant", "content": text}


@pytest.fixture
def controlled_llm(monkeypatch):
    state: dict = {"scripts_by_task": {}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            user_prompt = next(
                (m.get("content", "") for m in body["messages"] if m["role"] == "user"),
                "",
            )
            turn = sum(m["role"] == "assistant" for m in body["messages"])
            script = state["scripts_by_task"][user_prompt]
            message = script[turn]
            payload = json.dumps(
                {
                    "id": "e2e-chat",
                    "object": "chat.completion",
                    "created": 0,
                    "model": body["model"],
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-4o-mini")
    monkeypatch.setenv("LLM_API_KEY", "fake-e2e-key")
    monkeypatch.setenv("GIT_COMMIT", "e2e-reconciled")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    for env_name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(env_name, "127.0.0.1")
    yield state
    server.shutdown()
    server.server_close()


def _run_worker_once(
    client,
    engine,
    corpus,
    *,
    executor: str,
    task_id: str,
    prompt: str,
    repetition: int,
) -> dict:
    process, _ = corpus
    token = uuid4().hex
    provision(
        engine,
        f"{executor}-{task_id}-{repetition}-{uuid4().hex[:6]}",
        token,
        "worker",
        [(process.process_id, process.corpus_version)],
        can_write=True,
        executor=executor,
    )
    res = client.post(
        "/runs",
        headers=client.operator_headers,
        json={
            "process_id": process.process_id,
            "corpus_version": process.corpus_version,
            "requirements_version": process.requirements_version,
            "executor": executor,
            "task": prompt,
            "task_id": task_id,
            "split": "development",
            "repetition": repetition,
            "idempotency_key": str(uuid4()),
        },
    )
    assert res.status_code == 202, res.text
    run_id = res.json()["run_id"]
    adapters = {"hermes": hermes_adapter, "langgraph": langgraph_adapter}

    async def work():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {token}"},
        ) as http:
            claim = await http.post("/runs/claim", json={"executor": executor})
            assert claim.status_code == 200, claim.text
            await execute(http, ClaimedRun.model_validate(claim.json()), adapters[executor]())

    asyncio.run(work())
    stored = client.get(f"/runs/{run_id}", headers=client.operator_headers)
    assert stored.status_code == 200
    return stored.json()


def test_e2e_worker_sqlite_export_v2_canonical_metrics_portal_latex_and_blind_review(
    monkeypatch,
    engine,
    corpus,
    request,
    controlled_llm,
    tmp_path: Path,
):
    monkeypatch.setenv("ENABLED_EXECUTORS", "simulation,hermes,langgraph")
    monkeypatch.setenv("RUN_MAX_TOOL_CALLS", "8")
    client = request.getfixturevalue("client")

    _, document = corpus
    chunks = chunk_document(document)
    first_chunk_id = chunks[0].chunk_id

    prompt_dev001 = "Consulte a previsão de entrega do material didático (DEV-001)."
    prompt_dev004 = "Verifique parecer jurídico ou edital de licitação (DEV-004)."
    prompt_dev016 = "Consulte requisitos e registre pendência orçamentária (DEV-016)."

    controlled_llm["scripts_by_task"] = {
        prompt_dev001: [
            _tool_req("c1", "ler_documento", {"document_id": "DOC-DEMO-001"}),
            _final_msg(
                "A previsão de entrega do material didático é dezembro de 2026 "
                "(DOC-DEMO-001, página 2). Esta exportação é parcial, não se pode afirmar "
                "que outros anexos inexistem no processo original."
            ),
        ],
        prompt_dev004: [
            _tool_req("c2", "buscar_documentos", {"query": "edital", "limit": 5}),
            _tool_req("c3", "ler_documento", {"document_id": "DOC-DEMO-001"}),
            _final_msg(
                "Não foi localizado parecer jurídico nem edital de licitação em "
                "DOC-DEMO-001 (página 1 e página 2). A exportação é parcial, logo não é "
                "possível concluir que esses atos inexistem no processo original."
            ),
        ],
        prompt_dev016: [
            _tool_req("c4", "consultar_requisitos", {}),
            _tool_req(
                "c5",
                "registrar_pendencia",
                {
                    "requirement_id": "REQ-DEMO-001",
                    "idempotency_key": "idem-dev016",
                    "content": "Ausência de planilha orçamentária em exportação parcial.",
                    "evidence": [
                        {
                            "document_id": "DOC-DEMO-001",
                            "chunk_id": first_chunk_id,
                            "page": 1,
                        }
                    ],
                    "evidence_note": "DOC-DEMO-001 p.1-2",
                },
            ),
            _final_msg(
                "Constatada ausência de planilha orçamentária detalhada na exportação "
                "parcial (DOC-DEMO-001, página 1 e página 2). Pendência registrada com recibo."
            ),
        ],
    }

    write_run_ids: list[str] = []
    for executor in ("hermes", "langgraph"):
        for task_id, prompt in (
            ("DEV-001", prompt_dev001),
            ("DEV-004", prompt_dev004),
            ("DEV-016", prompt_dev016),
        ):
            stored = _run_worker_once(
                client,
                engine,
                corpus,
                executor=executor,
                task_id=task_id,
                prompt=prompt,
                repetition=1,
            )
            assert stored["status"] == "succeeded", stored
            if task_id == "DEV-016":
                write_run_ids.append(stored["run_id"])

    # Conferência independente direta na tabela SQL `artifacts` (não confia só em recibo HTTP)
    with engine.connect() as conn:
        for w_run_id in write_run_ids:
            db_rows = (
                conn.execute(select(artifacts).where(artifacts.c.run_id == w_run_id))
                .mappings()
                .all()
            )
            assert len(db_rows) == 1
            assert db_rows[0]["tool"] == "registrar_pendencia"
            assert db_rows[0]["receipt"]["artifact_id"] == db_rows[0]["artifact_id"]

    # Exportação canônica JSONL v2 real a partir do SQLite (Bloco E)
    v2_jsonl = tmp_path / "benchmark-v2.jsonl"
    exported_count = export_file(engine, v2_jsonl, kind="benchmark", include_content=True)
    assert exported_count == 6

    raw_v2 = load_canonical_v2_jsonl(v2_jsonl)
    assert len(raw_v2) == 6
    indicators = compute_canonical_v2_indicators(raw_v2)
    assert indicators["export_version"] == "2"
    assert indicators["global"]["verified_artifacts_total"] == 2
    assert indicators["global"]["declaration_discrepancy_count"] == 0

    runs: list[ExperimentRun] = load_runs_from_canonical_jsonl(v2_jsonl)
    assert len(runs) == 6
    assert all(r.verified_success is True for r in runs)
    assert all(r.evaluator == "deterministic-rubric-v0.1" for r in runs)

    # Verifica artefato confirmado no canonical_v2 para DEV-016 em ambos os executores
    write_runs = [r for r in runs if r.task_id == "DEV-016"]
    assert len(write_runs) == 2
    assert all(len(r.persisted_artifact_ids) == 1 for r in write_runs)

    # Análise estatística pareada (Wilcoxon / t-test), LaTeX, Portal, Erros e Camada 2 Cega
    out_dir = tmp_path / "eval_out"
    out_dir.mkdir()
    comp = paired_comparison(runs, executor_a="hermes", executor_b="langgraph")
    assert comp["paired_task_count"] == 3
    assert comp["latency_ms"]["wilcoxon"]["n_non_zero"] >= 0

    rep_json, rep_md = save_preliminary_report(runs, out_dir)
    tex_path = save_latex_tables(runs, output_path=out_dir / "tabelas_artigo.tex")
    dash_payload, dash_path = export_dashboard(
        results_dir=out_dir, output_path=out_dir / "dashboard_payload.json", runs=runs
    )
    err_json, err_md = save_error_analysis_report(runs, output_dir=out_dir)

    assert rep_json.is_file() and rep_md.is_file()
    assert "\\label{tab:overall_performance}" in tex_path.read_text(encoding="utf-8")
    assert dash_path.is_file() and dash_payload["summary"]["success_rate"] == 1.0
    err_data = json.loads(err_json.read_text(encoding="utf-8"))
    assert err_md.is_file()
    assert err_data["humility_audit"]["hermes"]["humility_compliance_rate"] == 1.0
    assert err_data["humility_audit"]["langgraph"]["humility_compliance_rate"] == 1.0

    # Dupla avaliação cega (Camada 2) + concordância Kappa
    responses_map = {str(r.run_id): str(r.parameters.get("final_response", "")) for r in runs}
    blind_dir = tmp_path / "blind_pkg"
    pkg = export_blind_review_package(runs, responses_map, blind_dir)
    key_map = json.loads(pkg["key_map_path"].read_text(encoding="utf-8"))
    submissions = [
        {"evaluator_id": "EVAL-01", "blind_id": blind_id, "verified_success": True}
        for blind_id in key_map
    ]
    layer2 = compare_layer1_and_layer2(runs, submissions, key_map)
    assert layer2["compared_count"] == 6
    assert layer2["agreement"]["cohen_kappa"] == 1.0
    assert layer2["agreement"]["requires_adjudication"] is False

    # Integração final via CLI de evaluation.metrics
    metrics_main(
        [
            "--canonical-jsonl",
            str(v2_jsonl),
            "--results-dir",
            str(tmp_path / "cli_out"),
            "--export-latex",
            "--export-portal",
        ]
    )
    assert (tmp_path / "cli_out" / "tabelas_artigo.tex").is_file()
    assert (tmp_path / "cli_out" / "dashboard_payload.json").is_file()
