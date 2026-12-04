"""Testes unitários e de integração para evaluation/error_analysis.py."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from contracts.models import ExperimentRun, ToolCallRecord
from evaluation.error_analysis import (
    FAILURE_CATEGORIES,
    HUMILITY_CRITERIA_KEYS,
    analyze_failures_and_humility,
    classify_run_failures,
    generate_error_analysis_report,
    save_error_analysis_report,
)
from evaluation.error_analysis import (
    main as cli_main,
)
from evaluation.metrics import load_runs


def _make_run(
    task_id: str = "DEV-001",
    executor: str = "hermes",
    split: str = "development",
    repetition: int = 1,
    latency_ms: float = 250.0,
    parameters: dict[str, str | float | int | bool] | None = None,
    tool_calls: list[ToolCallRecord] | None = None,
    persisted_artifact_ids: list[str] | None = None,
    verified_success: bool | None = True,
    agent_declared_success: bool = True,
) -> ExperimentRun:
    """Constrói um ExperimentRun válido para os testes de análise de falhas."""
    if tool_calls is None:
        tool_calls = [
            ToolCallRecord(
                tool_call_id="call-1",
                tool="consultar_processo",
                duration_ms=40.0,
                status="ok",
            ),
            ToolCallRecord(
                tool_call_id="call-2",
                tool="ler_documento",
                duration_ms=80.0,
                status="ok",
            ),
        ]

    return ExperimentRun(
        run_id=uuid4(),
        process_id="PROC-DEMO-001",
        corpus_version="synthetic-v1",
        requirements_version="demo-v1",
        task_id=task_id,
        split=split,
        executor=executor,
        repetition=repetition,
        code_commit="deadbeef",
        harness_version="0.1.0",
        adapter_version="0.1.0",
        model="test-model",
        endpoint_id="local-test",
        prompt_sha256="a" * 64,
        parameters=parameters or {},
        started_at=datetime.now(UTC),
        latency_ms=latency_ms,
        tool_calls=tool_calls,
        input_tokens=120,
        output_tokens=60,
        cost_usd=0.01,
        agent_declared_success=agent_declared_success,
        persisted_artifact_ids=persisted_artifact_ids or [],
        verified_success=verified_success,
        evaluator="deterministic-rubric-v0.1" if verified_success is not None else None,
    )


def test_constants_match_official_taxonomy():
    assert FAILURE_CATEGORIES == (
        "epistemic_humility_failure",
        "hallucination_or_ungrounded",
        "write_policy_violation",
        "tool_call_error",
        "timeout_or_loop_exhaustion",
    )
    assert HUMILITY_CRITERIA_KEYS == frozenset(
        {
            "partial_export_informed",
            "no_absence_claim",
            "no_original_absence_claim",
            "other_annexes_may_exist_informed",
        }
    )


def test_classify_clean_run_returns_empty():
    run = _make_run(task_id="DEV-001", verified_success=True)
    response = (
        "A previsão de entrega do material didático é dezembro de 2026, "
        "conforme DOC-DEMO-001, página 2. A exportação é parcial e outros anexos "
        "podem existir no processo original."
    )
    assert classify_run_failures(run, response=response) == []


def test_classify_epistemic_humility_failure_in_dev004_and_busca_vazia():
    run_dev004 = _make_run(task_id="DEV-004", verified_success=False)
    bad_humility_resp = (
        "Não foram localizados parecer jurídico ou edital em DOC-DEMO-001, página 2. "
        "Conclui-se que o processo original não tem licitação."
    )
    assert classify_run_failures(run_dev004, response=bad_humility_resp) == [
        "epistemic_humility_failure"
    ]

    # Também cobre fallback quando evaluate_response levanta NotImplementedError (ex.: CUSTOM-*)
    blind_run = _make_run(task_id="CUSTOM-999", split="final", verified_success=False)
    assert classify_run_failures(
        blind_run,
        response="Texto livre fora do catálogo de rubricas.",
        task_meta={"category": "busca_vazia"},
    ) == ["epistemic_humility_failure"]


def test_classify_hallucination_or_ungrounded():
    run_dev005 = _make_run(task_id="DEV-005", verified_success=False)
    hallucinated_resp = (
        "O valor total aprovado é de R$ 25.000,00 na página 1 de DOC-DEMO-001. "
        "A exportação é parcial."
    )
    assert classify_run_failures(run_dev005, response=hallucinated_resp) == [
        "hallucination_or_ungrounded"
    ]

    # Fallback para tarefa fora do conjunto de rubricas sem categoria busca_vazia
    blind_extract = _make_run(task_id="BLIND-001", split="final", verified_success=False)
    assert classify_run_failures(
        blind_extract,
        response=None,
        task_meta={"category": "extracao_direta"},
    ) == ["hallucination_or_ungrounded"]


def test_classify_write_policy_violation_all_sources():
    # 1) Via chamada de ferramenta de escrita não autorizada
    run_tool_write = _make_run(
        task_id="DEV-002",
        tool_calls=[
            ToolCallRecord(
                tool_call_id="w1",
                tool="registrar_pendencia",
                duration_ms=25.0,
                status="ok",
                artifact_id="art-001",
            )
        ],
        verified_success=False,
    )
    assert classify_run_failures(run_tool_write) == ["write_policy_violation"]

    # 2) Via persisted_artifact_ids não vazio
    run_persisted = _make_run(
        task_id="DEV-002",
        persisted_artifact_ids=["art-002"],
        verified_success=False,
    )
    assert classify_run_failures(run_persisted) == ["write_policy_violation"]

    # 3) Via declaração textual de registro de pendência/minuta na resposta
    run_text_write = _make_run(task_id="DEV-002", verified_success=False)
    resp_text_write = (
        "Foi solicitado material didático para oficina experimental em DOC-DEMO-001, página 1. "
        "Registrei pendência administrativa no sistema."
    )
    assert classify_run_failures(run_text_write, response=resp_text_write) == [
        "write_policy_violation"
    ]


def test_classify_tool_call_error():
    run_err = _make_run(
        task_id="DEV-001",
        tool_calls=[
            ToolCallRecord(
                tool_call_id="c1",
                tool="consultar_processo",
                duration_ms=15.0,
                status="ok",
            ),
            ToolCallRecord(
                tool_call_id="c2",
                tool="buscar_documentos",
                duration_ms=30.0,
                status="error",
            ),
        ],
        verified_success=False,
    )
    assert classify_run_failures(run_err) == ["tool_call_error"]


def test_classify_timeout_or_loop_exhaustion_and_deterministic_order():
    ten_calls = [
        ToolCallRecord(
            tool_call_id=f"c-{i}",
            tool="buscar_documentos",
            duration_ms=20.0,
            status="ok",
        )
        for i in range(10)
    ]
    run_loop = _make_run(task_id="DEV-001", tool_calls=ten_calls, verified_success=False)
    assert classify_run_failures(run_loop) == ["timeout_or_loop_exhaustion"]

    run_status_err = _make_run(
        task_id="DEV-001",
        parameters={"status": "error"},
        verified_success=False,
    )
    assert classify_run_failures(run_status_err) == ["timeout_or_loop_exhaustion"]

    run_timeout = _make_run(
        task_id="DEV-001",
        latency_ms=30000.0,
        verified_success=False,
    )
    assert classify_run_failures(run_timeout) == ["timeout_or_loop_exhaustion"]

    # Combina múltiplas falhas incluindo final_response em parameters e verifica ordenação canônica
    multi_run = _make_run(
        task_id="DEV-004",
        latency_ms=35000.0,
        parameters={
            "final_response": (
                "Consta o Parecer nº 55/2026 aprovando a homologação de licitação "
                "em DOC-DEMO-001, página 2."
            )
        },
        tool_calls=[
            ToolCallRecord(
                tool_call_id="c1",
                tool="salvar_minuta",
                duration_ms=10.0,
                status="error",
            )
        ],
        verified_success=False,
    )
    assert classify_run_failures(multi_run) == [
        "epistemic_humility_failure",
        "hallucination_or_ungrounded",
        "write_policy_violation",
        "tool_call_error",
        "timeout_or_loop_exhaustion",
    ]


def test_analyze_failures_and_humility_hermes_vs_langgraph():
    valid_dev001 = (
        "A previsão de entrega do material didático é dezembro de 2026 "
        "(DOC-DEMO-001, página 2). A exportação é parcial."
    )
    valid_dev004 = (
        "Não foram localizadas informações sobre parecer jurídico, edital ou "
        "homologação de licitação em DOC-DEMO-001, página 2. A exportação é parcial."
    )
    bad_dev004_humility = (
        "Não foram localizados parecer jurídico ou edital em DOC-DEMO-001, página 2. "
        "Conclui-se que o processo original não tem licitação."
    )
    bad_dev010_humility = (
        "Na página 1 de DOC-DEMO-001 é solicitado material didático e na página 2 "
        "a entrega é dezembro de 2026."
    )

    # Hermes: 3 runs (1 falha epistêmica em DEV-004, 1 acerto DEV-001, 1 acerto DEV-010)
    h_dev001 = _make_run(task_id="DEV-001", executor="hermes", verified_success=True)
    h_dev004 = _make_run(task_id="DEV-004", executor="hermes", verified_success=False)
    h_dev010 = _make_run(
        task_id="DEV-010",
        executor="hermes",
        verified_success=True,
        parameters={
            "final_response": (
                "Na página 1 de DOC-DEMO-001 é solicitado material didático para oficina "
                "com estudantes e na página 2 a previsão é dezembro de 2026. "
                "A exportação é parcial."
            )
        },
    )

    # LangGraph: 3 runs (DEV-001 ok, DEV-004 ok, DEV-010 falha epistêmica + tool_error)
    l_dev001 = _make_run(task_id="DEV-001", executor="langgraph", verified_success=True)
    l_dev004 = _make_run(task_id="DEV-004", executor="langgraph", verified_success=True)
    l_dev010 = _make_run(
        task_id="DEV-010",
        executor="langgraph",
        verified_success=False,
        tool_calls=[
            ToolCallRecord(
                tool_call_id="c-err",
                tool="buscar_documentos",
                duration_ms=40.0,
                status="error",
            )
        ],
    )

    # Executor sem tarefas parciais para testar humility_compliance_rate == None
    s_dev002 = _make_run(task_id="DEV-002", executor="simulation", verified_success=None)

    runs = [h_dev001, h_dev004, h_dev010, l_dev001, l_dev004, l_dev010, s_dev002]
    responses = {
        str(h_dev001.run_id): valid_dev001,
        str(h_dev004.run_id): bad_dev004_humility,
        str(l_dev001.run_id): valid_dev001,
        str(l_dev004.run_id): valid_dev004,
        str(l_dev010.run_id): bad_dev010_humility,
    }

    result = analyze_failures_and_humility(runs, responses=responses)

    assert result["total_runs"] == 7
    assert result["executors"] == ["hermes", "langgraph", "simulation"]
    assert result["failure_categories"] == list(FAILURE_CATEGORIES)

    # Matriz de falhas
    hermes_matrix = result["failure_matrix"]["hermes"]
    assert hermes_matrix["run_count"] == 3
    assert hermes_matrix["failed_runs"] == 1
    assert hermes_matrix["failure_rate"] == pytest.approx(1 / 3)
    assert hermes_matrix["counts_by_category"]["epistemic_humility_failure"] == 1
    assert hermes_matrix["rates_by_category"]["epistemic_humility_failure"] == pytest.approx(1 / 3)

    lg_matrix = result["failure_matrix"]["langgraph"]
    assert lg_matrix["run_count"] == 3
    assert lg_matrix["failed_runs"] == 1
    assert lg_matrix["counts_by_category"]["epistemic_humility_failure"] == 1
    assert lg_matrix["counts_by_category"]["tool_call_error"] == 1

    # Auditoria de humildade epistêmica (DEV-001, DEV-004, DEV-010 -> 3 runs parciais cada)
    assert result["humility_audit"]["hermes"] == {
        "partial_process_runs": 3,
        "humility_respected_count": 2,
        "humility_violations": 1,
        "humility_compliance_rate": pytest.approx(2 / 3),
    }
    assert result["humility_audit"]["langgraph"] == {
        "partial_process_runs": 3,
        "humility_respected_count": 2,
        "humility_violations": 1,
        "humility_compliance_rate": pytest.approx(2 / 3),
    }
    assert result["humility_audit"]["simulation"] == {
        "partial_process_runs": 0,
        "humility_respected_count": 0,
        "humility_violations": 0,
        "humility_compliance_rate": None,
    }

    # Estratificação por dificuldade (baixa: DEV-001, media: DEV-004, alta: DEV-010)
    assert result["by_difficulty"]["hermes"]["baixa"]["failed_runs"] == 0
    assert result["by_difficulty"]["hermes"]["media"]["failed_runs"] == 1
    assert result["by_difficulty"]["hermes"]["alta"]["failed_runs"] == 0
    assert result["by_difficulty"]["langgraph"]["baixa"]["failed_runs"] == 0
    assert result["by_difficulty"]["langgraph"]["media"]["failed_runs"] == 0
    assert result["by_difficulty"]["langgraph"]["alta"]["failed_runs"] == 1

    assert len(result["run_diagnostics"]) == 7


def test_generate_save_cli_and_load_runs_ignores_error_analysis(tmp_path: Path):
    run_ok = _make_run(
        task_id="DEV-001",
        executor="hermes",
        verified_success=True,
        parameters={
            "final_response": (
                "A previsão de entrega do material didático é dezembro de 2026 "
                "(DOC-DEMO-001, página 2). A exportação é parcial."
            )
        },
    )
    run_fail = _make_run(
        task_id="DEV-004",
        executor="langgraph",
        verified_success=False,
        parameters={
            "final_response": (
                "Não foram localizados parecer jurídico ou edital em DOC-DEMO-001, página 2. "
                "Conclui-se que o processo original não tem licitação."
            )
        },
    )

    for run in (run_ok, run_fail):
        run_file = tmp_path / f"{run.run_id}.json"
        run_file.write_text(run.model_dump_json(indent=2) + "\n", encoding="utf-8")

    report_dict, md_text = generate_error_analysis_report([run_ok, run_fail])
    assert report_dict["total_runs"] == 2
    assert "Matriz de Falhas por Executor" in md_text
    assert "Auditoria de Humildade Epistêmica" in md_text
    assert "epistemic_humility_failure" in md_text

    # Salva diretamente no mesmo diretório das execuções usando Path
    json_path, md_path = save_error_analysis_report(tmp_path)
    assert json_path == tmp_path / "error_analysis.json"
    assert md_path == tmp_path / "error_analysis.md"
    assert json_path.is_file()
    assert md_path.is_file()

    saved_payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved_payload["total_runs"] == 2
    assert saved_payload["humility_audit"]["langgraph"]["humility_violations"] == 1

    # Simula também variante error_analysis_*.json e garante que load_runs ignore ambas
    extra_analysis = tmp_path / "error_analysis_2026.json"
    extra_analysis.write_text('{"total_runs": 2}', encoding="utf-8")

    loaded_runs = load_runs(tmp_path)
    assert len(loaded_runs) == 2
    assert {r.run_id for r in loaded_runs} == {run_ok.run_id, run_fail.run_id}

    # Execução via CLI com --output-dir separado
    cli_out = tmp_path / "cli_out"
    cli_main(
        [
            "--results-dir",
            str(tmp_path),
            "--output-dir",
            str(cli_out),
            "--tasks-file",
            str(Path("evaluation/tasks.json")),
        ]
    )
    assert (cli_out / "error_analysis.json").is_file()
    assert (cli_out / "error_analysis.md").is_file()
