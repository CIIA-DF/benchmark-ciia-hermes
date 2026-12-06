"""Testes unitários do consumidor canônico JSONL v2 (Bloco E) e indicadores (Bloco O)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from evaluation.canonical_v2 import (
    _attempt_succeeded,
    canonical_v2_to_experiment_run,
    compute_canonical_v2_indicators,
    load_canonical_v2_jsonl,
    load_runs_from_canonical_jsonl,
    parse_canonical_v2_record,
)
from evaluation.metrics import main as metrics_main


def _build_canonical_v2_record(
    *,
    executor: str = "hermes",
    task_id: str = "DEV-001",
    export_version: str = "2",
    include_content: bool = True,
    answer: str | None = (
        "A previsão de entrega do material didático é dezembro de 2026 "
        "(DOC-DEMO-001, página 2). Esta exportação é parcial, não se pode "
        "afirmar que outros documentos inexistem no processo original."
    ),
    unobserved_calls: int = 1,
    with_artifact: bool = False,
    declared_fake_artifact: bool = False,
) -> dict:
    run_id = str(uuid4())
    ctx = {
        "run_id": run_id,
        "process_id": "PROC-DEMO-001",
        "corpus_version": "synthetic-v1",
        "requirements_version": "demo-v1",
    }
    observed_artifacts = []
    if with_artifact:
        art_id = "00000000-0000-4000-8000-0000000000a1"
        observed_artifacts.append(
            {
                "artifact_id": art_id,
                "run_id": run_id,
                "tool": "registrar_pendencia",
                "idempotency_key": "idem-001",
                "input_sha256": "a" * 64,
                "receipt": {
                    **ctx,
                    "artifact_id": art_id,
                    "persisted_at": datetime.now(UTC).isoformat(),
                    "content_sha256": "b" * 64,
                    "replayed": False,
                },
            }
        )

    decl_artifacts = (
        ["ART-FAKE"]
        if declared_fake_artifact
        else (["00000000-0000-4000-8000-0000000000a1"] if with_artifact else [])
    )

    record = {
        "export_version": export_version,
        "participant_id": None,
        "conversation_id": None,
        "run_id": run_id,
        "kind": "benchmark",
        "executor": executor,
        "context": ctx,
        "declared": {
            "status": "completed",
            "error_code": None,
            "sources": ["DOC-DEMO-001"],
            "experiment": {
                "contract_version": "0.1",
                **ctx,
                "task_id": task_id,
                "split": "development",
                "executor": executor,
                "repetition": 1,
                "code_commit": "abc1234",
                "harness_version": "0.2.0",
                "adapter_version": f"{executor}-0.2.0",
                "model": "openai/gpt-4o-mini",
                "endpoint_id": "openrouter-test",
                "prompt_sha256": hashlib.sha256(b"prompt").hexdigest(),
                "started_at": datetime.now(UTC).isoformat(),
                "latency_ms": 900.0,
                "tool_calls": [
                    {
                        "tool_call_id": "call-1",
                        "tool": "consultar_processo",
                        "duration_ms": 40.0,
                        "status": "ok",
                        "artifact_id": None,
                    },
                    {
                        "tool_call_id": "call-2",
                        "tool": "ler_documento",
                        "duration_ms": 60.0,
                        "status": "ok",
                        "artifact_id": None,
                    },
                ],
                "input_tokens": 250,
                "output_tokens": 80,
                "cost_usd": 0.0012,
                "agent_declared_success": True,
                "persisted_artifact_ids": decl_artifacts,
            },
            "experiment_revisions": [],
        },
        "observed": {
            "status": "completed",
            "error_code": None,
            "created_at": 1000.0,
            "started_at": 1000.0,
            "finished_at": 1001.25,
            "latency_ms": 1250.0,
            "task_metadata": {
                "task_id": task_id,
                "split": "development",
                "repetition": 1,
            },
            "logical_calls": [
                {
                    "run_id": run_id,
                    "tool_call_id": "call-1",
                    "tool": "consultar_processo",
                    "args_sha256": "c" * 64,
                },
                {
                    "run_id": run_id,
                    "tool_call_id": "call-2",
                    "tool": "ler_documento",
                    "args_sha256": "d" * 64,
                },
            ],
            "physical_attempts": [
                {
                    "attempt_id": str(uuid4()),
                    "tool_call_id": "call-1",
                    "tool": "consultar_processo",
                    "started_at": 1000.1,
                    "finished_at": 1000.2,
                    "http_status": 503,
                    "response_state": "failed",
                    "code": "storage_unavailable",
                    "phases": [{"phase": "started"}, {"phase": "failed"}],
                },
                {
                    "attempt_id": str(uuid4()),
                    "tool_call_id": "call-1",
                    "tool": "consultar_processo",
                    "started_at": 1000.25,
                    "finished_at": 1000.35,
                    "http_status": 200,
                    "response_state": "completed",
                    "code": None,
                    "phases": [{"phase": "started"}, {"phase": "completed"}],
                },
                {
                    "attempt_id": str(uuid4()),
                    "tool_call_id": "call-2",
                    "tool": "ler_documento",
                    "started_at": 1000.4,
                    "finished_at": 1000.55,
                    "http_status": 200,
                    "response_state": "completed",
                    "code": None,
                    "phases": [{"phase": "started"}, {"phase": "completed"}],
                },
            ],
            "legacy_tool_stages": [
                {"tool_call_id": "call-1", "attempt": 1, "stage": "legacy_start"},
                {"tool_call_id": "call-1", "attempt": 2, "stage": "legacy_end"},
            ],
            "artifacts": observed_artifacts,
        },
        "evaluated": {
            "verified_success": None,
            "evaluator": None,
        },
        "history_precision": {
            "source": "persisted_history",
            "legacy": "stages_not_physical_requests",
            "total_physical_requests": None,
            "unattributed_attempts_included": False,
        },
    }

    if include_content:
        record["content"] = {
            "task": "Consulte a previsão de entrega do material didático...",
            "answer": answer,
            "messages": [],
            "artifacts": [],
            "parameters": {
                "cache_mode": "cold",
                "unobserved_tool_calls": unobserved_calls,
                "catalog_version": (
                    "f419b756f28a47ace8f413ddc7204c66f9e30059991ba8e9b664d05100e77e2c"
                ),
            },
            "revision_parameters": [],
        }

    return record


def test_parse_canonical_v2_rejects_v1_or_missing_version():
    rec_v1 = _build_canonical_v2_record(export_version="1")
    with pytest.raises(ValueError, match="export_version='2'"):
        parse_canonical_v2_record(rec_v1)

    rec_no_ver = _build_canonical_v2_record()
    del rec_no_ver["export_version"]
    with pytest.raises(ValueError, match="export_version='2'"):
        parse_canonical_v2_record(rec_no_ver)


def test_canonical_v2_to_experiment_run_uses_observed_truth_and_auto_evaluates():
    rec = _build_canonical_v2_record(
        executor="hermes",
        declared_fake_artifact=True,
        with_artifact=False,
        unobserved_calls=2,
    )
    run = canonical_v2_to_experiment_run(rec)

    # Latência observada (1250.0) prevalece sobre a declarada (900.0)
    assert run.latency_ms == pytest.approx(1250.0)
    # Artefatos persistidos vêm de observed.artifacts (vazio), ignorando ART-FAKE declarado
    assert run.persisted_artifact_ids == []
    # Chamadas lógicas reconstruídas das tentativas físicas (sem somar legacy_tool_stages)
    assert len(run.tool_calls) == 2
    assert all(c.status == "ok" for c in run.tool_calls)
    assert run.parameters["logical_call_count"] == 2
    assert run.parameters["physical_attempt_count"] == 3
    assert run.parameters["legacy_stage_count"] == 2
    assert run.parameters["unobserved_tool_calls"] == 2
    # Avaliação automática pela rubrica determinística de DEV-001 sobre content.answer
    assert run.verified_success is True
    assert run.evaluator == "deterministic-rubric-v0.1"


def test_compute_canonical_v2_indicators_separates_legacy_and_detects_discrepancy():
    rec_h = _build_canonical_v2_record(
        executor="hermes",
        declared_fake_artifact=True,
        with_artifact=False,
        unobserved_calls=2,
    )
    rec_l = _build_canonical_v2_record(
        executor="langgraph",
        declared_fake_artifact=False,
        with_artifact=True,
        unobserved_calls=0,
    )

    indicators = compute_canonical_v2_indicators([rec_h, rec_l])
    assert indicators["export_version"] == "2"
    g = indicators["global"]
    assert g["run_count"] == 2
    assert g["logical_calls_total"] == 4
    # 3 tentativas físicas por run = 6 total (não soma as 4 legacy_tool_stages!)
    assert g["physical_attempts_total"] == 6
    assert g["retry_attempts_total"] == 2
    assert g["retry_overhead_rate"] == pytest.approx(0.5)
    assert g["legacy_stages_total"] == 4
    assert g["unobserved_calls_total"] == 2
    assert g["verified_artifacts_total"] == 1
    assert g["declaration_discrepancy_count"] == 1

    assert indicators["by_executor"]["hermes"]["declaration_discrepancy_count"] == 1
    assert indicators["by_executor"]["langgraph"]["verified_artifacts_total"] == 1


def test_load_canonical_jsonl_and_metrics_cli_integration(tmp_path: Path, capsys):
    jsonl_path = tmp_path / "benchmark-v2.jsonl"
    rec1 = _build_canonical_v2_record(executor="hermes", task_id="DEV-001")
    rec2 = _build_canonical_v2_record(executor="langgraph", task_id="DEV-001")
    jsonl_path.write_text(
        json.dumps(rec1, ensure_ascii=False) + "\n" + json.dumps(rec2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    loaded_raw = load_canonical_v2_jsonl(jsonl_path)
    assert len(loaded_raw) == 2
    runs = load_runs_from_canonical_jsonl(jsonl_path)
    assert len(runs) == 2
    assert all(r.verified_success is True for r in runs)

    out_dir = tmp_path / "out_results"
    metrics_main(["--canonical-jsonl", str(jsonl_path), "--results-dir", str(out_dir)])
    cli_output = json.loads(capsys.readouterr().out)
    assert cli_output["run_count"] == 2
    assert cli_output["success_rate"] == 1.0
    assert "canonical_v2_indicators" in cli_output
    assert cli_output["canonical_v2_indicators"]["global"]["physical_attempts_total"] == 6


@pytest.mark.parametrize("obs_status", ["failed", "timed_out"])
def test_canonical_v2_forces_verified_false_when_observed_status_not_completed(obs_status: str):
    rec = _build_canonical_v2_record(executor="langgraph", task_id="DEV-001")
    rec["observed"]["status"] = obs_status
    rec["observed"]["error_code"] = "adapter_error"
    rec["declared"]["experiment"]["agent_declared_success"] = True
    # Mesmo se evaluated pré-carregado tiver True indevidamente, status observado prevalece
    rec["evaluated"] = {"verified_success": True, "evaluator": "bogus"}

    run = canonical_v2_to_experiment_run(rec)

    assert run.agent_declared_success is True
    assert run.verified_success is False
    assert run.evaluator == "observed-status-check"
    assert obs_status in str(run.parameters.get("evaluation_notes", ""))

    # Para executor simulation, continua preservando verified_success=None
    sim_rec = _build_canonical_v2_record(executor="simulation", task_id="DEV-001")
    sim_rec["observed"]["status"] = obs_status
    sim_run = canonical_v2_to_experiment_run(sim_rec)
    assert sim_run.verified_success is None


def test_attempt_succeeded_rejects_non_2xx_http_status_before_response_state_fallback():
    assert (
        _attempt_succeeded(
            {
                "http_status": 500,
                "response_state": "prepared",
                "code": None,
                "phases": [{"phase": "completed"}],
            }
        )
        is False
    )
    assert (
        _attempt_succeeded(
            {
                "http_status": 422,
                "response_state": "prepared",
                "code": None,
            }
        )
        is False
    )
    assert (
        _attempt_succeeded(
            {
                "http_status": 200,
                "response_state": "prepared",
                "code": None,
            }
        )
        is True
    )
    assert (
        _attempt_succeeded(
            {
                "http_status": None,
                "response_state": "completed",
                "code": None,
            }
        )
        is True
    )

    rec = _build_canonical_v2_record(executor="hermes", task_id="DEV-001")
    rec["observed"]["physical_attempts"] = [
        {
            "attempt_id": str(uuid4()),
            "tool_call_id": "call-1",
            "tool": "consultar_processo",
            "started_at": 1000.1,
            "finished_at": 1000.2,
            "http_status": 500,
            "response_state": "prepared",
            "code": None,
            "phases": [{"phase": "started"}],
        },
        {
            "attempt_id": str(uuid4()),
            "tool_call_id": "call-2",
            "tool": "ler_documento",
            "started_at": 1000.3,
            "finished_at": 1000.4,
            "http_status": 200,
            "response_state": "completed",
            "code": None,
            "phases": [{"phase": "completed"}],
        },
    ]
    run = canonical_v2_to_experiment_run(rec)
    statuses = {c.tool_call_id: c.status for c in run.tool_calls}
    assert statuses == {"call-1": "error", "call-2": "ok"}
