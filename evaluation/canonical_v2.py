"""Consumidor da exportação canônica JSONL v2 (Bloco E) e indicadores observados (Bloco O).

Valida estritamente `export_version == "2"`, preserva a separação entre `declared`, `observed`
e `evaluated`, nunca soma `legacy_tool_stages` como requisições físicas, audita recibos
reais em `observed.artifacts` e avalia respostas via `rubric_auto` quando `content.answer`
estiver presente.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from contracts.models import ExperimentRun, ToolCallRecord, ToolContext, WriteReceipt
from evaluation.rubric_auto import evaluate_run

EXPORT_VERSION_V2 = "2"
REQUIRED_TOP_LEVEL_KEYS = frozenset(
    {
        "export_version",
        "run_id",
        "executor",
        "context",
        "declared",
        "observed",
        "evaluated",
        "history_precision",
    }
)


def parse_canonical_v2_record(raw: str | dict[str, Any]) -> dict[str, Any]:
    """Analisa e valida estruturalmente um registro da exportação canônica JSONL v2."""
    if isinstance(raw, str):
        try:
            record = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Linha JSONL inválida na exportação canônica: {exc}") from exc
    elif isinstance(raw, dict):
        record = raw
    else:
        raise ValueError("Registro canônico deve ser uma string JSON ou dicionário.")

    if not isinstance(record, dict):
        raise ValueError("Registro canônico deve representar um objeto JSON.")

    version = record.get("export_version")
    if version != EXPORT_VERSION_V2:
        raise ValueError(
            f"Versão de exportação incompatível: esperado export_version={EXPORT_VERSION_V2!r}, "
            f"recebido {version!r}. Arquivos v1 ou sem versão não possuem precisão física v2."
        )

    missing = REQUIRED_TOP_LEVEL_KEYS - record.keys()
    if missing:
        raise ValueError(f"Registro canônico v2 incompleto; campos ausentes: {sorted(missing)}")

    if not isinstance(record["declared"], dict) or not isinstance(record["observed"], dict):
        raise ValueError("Seções 'declared' e 'observed' devem ser objetos JSON.")
    if not isinstance(record["evaluated"], dict):
        raise ValueError("Seção 'evaluated' deve ser um objeto JSON.")
    if not isinstance(record["history_precision"], dict):
        raise ValueError("Seção 'history_precision' deve ser um objeto JSON.")

    ToolContext.model_validate(record["context"])

    observed_artifacts = record["observed"].get("artifacts") or []
    if not isinstance(observed_artifacts, list):
        raise ValueError("Campo 'observed.artifacts' deve ser uma lista.")
    for artifact in observed_artifacts:
        if not isinstance(artifact, dict) or "receipt" not in artifact:
            raise ValueError("Artefato observado inválido ou sem recibo ('receipt').")
        WriteReceipt.model_validate(artifact["receipt"])

    return record


def _attempt_succeeded(attempt: dict[str, Any]) -> bool:
    """Determina se uma tentativa física teve efeito/sucesso confirmado no servidor."""
    http_status = attempt.get("http_status")
    if isinstance(http_status, int) and not isinstance(http_status, bool):
        if 200 <= http_status < 300:
            return True
        return False
    if attempt.get("response_state") in ("prepared", "completed") and not attempt.get("code"):
        return True
    phases = attempt.get("phases") or []
    if isinstance(phases, list):
        for phase in phases:
            if isinstance(phase, dict) and phase.get("phase") in (
                "effect",
                "effect_confirmed",
                "completed",
            ):
                return True
    return False


def _attempt_duration_ms(attempt: dict[str, Any]) -> float:
    """Extrai duração em ms de uma tentativa física observada quando disponível."""
    if isinstance(attempt.get("duration_ms"), (int, float)) and attempt["duration_ms"] >= 0:
        return float(attempt["duration_ms"])
    started = attempt.get("started_at")
    finished = attempt.get("finished_at")
    if isinstance(started, (int, float)) and isinstance(finished, (int, float)):
        return max(0.0, (float(finished) - float(started)) * 1000.0)
    return 0.0


def _attempt_artifact_id(attempt: dict[str, Any]) -> str | None:
    """Extrai artifact_id das fases de uma tentativa física, se presente."""
    if isinstance(attempt.get("artifact_id"), str) and attempt["artifact_id"]:
        return attempt["artifact_id"]
    phases = attempt.get("phases") or []
    if isinstance(phases, list):
        for phase in phases:
            if isinstance(phase, dict) and isinstance(phase.get("artifact_id"), str):
                if phase["artifact_id"]:
                    return phase["artifact_id"]
    return None


def _reconstruct_observed_tool_calls(
    observed: dict[str, Any],
    declared_experiment: dict[str, Any],
) -> list[ToolCallRecord]:
    """Reconstrói ToolCallRecord priorizando chamadas lógicas e tentativas físicas observadas.

    Nunca soma `legacy_tool_stages` como tentativas físicas.
    """
    logical_calls = observed.get("logical_calls") or []
    physical_attempts = observed.get("physical_attempts") or []
    observed_artifacts = observed.get("artifacts") or []
    declared_calls = declared_experiment.get("tool_calls") or []

    declared_by_id: dict[str, dict[str, Any]] = {}
    for d_call in declared_calls:
        if isinstance(d_call, dict) and isinstance(d_call.get("tool_call_id"), str):
            declared_by_id[d_call["tool_call_id"]] = d_call

    attempts_by_logical_id: dict[str, list[dict[str, Any]]] = {}
    for att in physical_attempts:
        if isinstance(att, dict):
            cid = att.get("tool_call_id") or att.get("logical_tool_call_id")
            if isinstance(cid, str) and cid:
                attempts_by_logical_id.setdefault(cid, []).append(att)

    artifacts_by_tool: dict[str, list[str]] = {}
    for art in observed_artifacts:
        if isinstance(art, dict) and isinstance(art.get("artifact_id"), str):
            t_name = str(art.get("tool") or "")
            artifacts_by_tool.setdefault(t_name, []).append(art["artifact_id"])

    if logical_calls:
        records: list[ToolCallRecord] = []
        for l_call in logical_calls:
            if not isinstance(l_call, dict):
                continue
            cid = str(l_call.get("tool_call_id") or "")
            tool_name = str(l_call.get("tool") or "")
            if not cid or not tool_name:
                continue

            linked_attempts = attempts_by_logical_id.get(cid, [])
            d_fallback = declared_by_id.get(cid, {})

            if linked_attempts:
                ok = any(_attempt_succeeded(a) for a in linked_attempts)
                status = "ok" if ok else "error"
                dur = sum(_attempt_duration_ms(a) for a in linked_attempts)
                if dur == 0.0 and isinstance(d_fallback.get("duration_ms"), (int, float)):
                    dur = float(d_fallback["duration_ms"])
                art_id = next(
                    (
                        _attempt_artifact_id(a)
                        for a in linked_attempts
                        if _attempt_artifact_id(a) is not None
                    ),
                    None,
                )
            else:
                raw_status = d_fallback.get("status", "ok")
                status = "ok" if raw_status == "ok" else "error"
                dur = float(d_fallback.get("duration_ms") or 0.0)
                art_id = d_fallback.get("artifact_id")

            if art_id is None and status == "ok" and artifacts_by_tool.get(tool_name):
                art_id = artifacts_by_tool[tool_name][0]

            records.append(
                ToolCallRecord(
                    tool_call_id=cid,
                    tool=tool_name,
                    duration_ms=max(0.0, dur),
                    status=status,
                    artifact_id=art_id if isinstance(art_id, str) else None,
                )
            )
        return records

    if declared_calls:
        return [ToolCallRecord.model_validate(c) for c in declared_calls]

    return []


def _parse_started_at(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(UTC)


def canonical_v2_to_experiment_run(
    record: str | dict[str, Any],
    *,
    evaluate_if_content: bool = True,
) -> ExperimentRun:
    """Converte um registro canônico JSONL v2 em `ExperimentRun` com verdade observada."""
    parsed = parse_canonical_v2_record(record)
    context = ToolContext.model_validate(parsed["context"])
    declared = parsed["declared"]
    observed = parsed["observed"]
    evaluated = parsed["evaluated"]
    content = parsed.get("content") if isinstance(parsed.get("content"), dict) else {}

    decl_exp = declared.get("experiment") if isinstance(declared.get("experiment"), dict) else {}
    if not decl_exp:
        revs = declared.get("experiment_revisions") or []
        if isinstance(revs, list) and revs and isinstance(revs[-1], dict):
            last_exp = revs[-1].get("experiment")
            if isinstance(last_exp, dict):
                decl_exp = last_exp

    task_meta = (
        observed.get("task_metadata") if isinstance(observed.get("task_metadata"), dict) else {}
    )
    task_id = str(task_meta.get("task_id") or decl_exp.get("task_id") or "DEV-001")
    raw_split = str(task_meta.get("split") or decl_exp.get("split") or "development")
    split = "final" if raw_split in ("final", "test_set_secret") else "development"
    repetition = max(1, int(task_meta.get("repetition") or decl_exp.get("repetition") or 1))

    raw_exec = str(parsed.get("executor") or decl_exp.get("executor") or "simulation")
    executor = raw_exec if raw_exec in ("hermes", "langgraph", "simulation") else "simulation"

    tool_calls = _reconstruct_observed_tool_calls(observed, decl_exp)
    observed_artifacts = observed.get("artifacts") or []
    persisted_artifact_ids = [
        str(art["artifact_id"])
        for art in observed_artifacts
        if isinstance(art, dict) and isinstance(art.get("artifact_id"), str) and art["artifact_id"]
    ]

    if observed.get("latency_ms") is not None:
        latency_ms = max(0.0, float(observed["latency_ms"]))
    elif decl_exp.get("latency_ms") is not None:
        latency_ms = max(0.0, float(decl_exp["latency_ms"]))
    else:
        latency_ms = 0.0

    started_at = _parse_started_at(
        decl_exp.get("started_at") or observed.get("started_at") or observed.get("created_at")
    )

    raw_params = content.get("parameters")
    if not isinstance(raw_params, dict):
        rev_params = content.get("revision_parameters")
        if isinstance(rev_params, list) and rev_params and isinstance(rev_params[-1], dict):
            raw_params = rev_params[-1]
        else:
            raw_params = {}

    parameters: dict[str, str | float | int | bool] = {
        str(k): v for k, v in raw_params.items() if isinstance(v, (str, float, int, bool))
    }
    parameters["export_version"] = EXPORT_VERSION_V2
    parameters["observed_status"] = str(observed.get("status") or "unknown")
    parameters["logical_call_count"] = len(observed.get("logical_calls") or [])
    parameters["physical_attempt_count"] = len(observed.get("physical_attempts") or [])
    parameters["legacy_stage_count"] = len(observed.get("legacy_tool_stages") or [])
    parameters["observed_artifact_count"] = len(persisted_artifact_ids)
    parameters.setdefault("unobserved_tool_calls", 0)

    answer_text = content.get("answer")
    if isinstance(answer_text, str) and answer_text.strip():
        parameters["final_response"] = answer_text

    task_text = str(content.get("task") or task_id)
    default_hash = hashlib.sha256(task_text.encode("utf-8")).hexdigest()
    prompt_sha256 = str(decl_exp.get("prompt_sha256") or default_hash)

    agent_declared_success = bool(
        decl_exp.get("agent_declared_success")
        if decl_exp.get("agent_declared_success") is not None
        else (declared.get("status") in ("succeeded", "completed"))
    )

    verified_success = evaluated.get("verified_success")
    if not isinstance(verified_success, bool):
        verified_success = None
    evaluator = evaluated.get("evaluator") if isinstance(evaluated.get("evaluator"), str) else None

    run = ExperimentRun(
        **context.model_dump(),
        task_id=task_id,
        split=split,
        executor=executor,  # type: ignore[arg-type]
        repetition=repetition,
        code_commit=str(decl_exp.get("code_commit") or "canonical-export-v2"),
        harness_version=str(decl_exp.get("harness_version") or "0.2.0"),
        adapter_version=str(decl_exp.get("adapter_version") or f"{executor}-v2"),
        model=str(decl_exp.get("model") or "unknown"),
        endpoint_id=str(decl_exp.get("endpoint_id") or f"canonical-{executor}"),
        prompt_sha256=prompt_sha256,
        parameters=parameters,
        started_at=started_at,
        latency_ms=latency_ms,
        tool_calls=tool_calls,
        input_tokens=decl_exp.get("input_tokens"),
        output_tokens=decl_exp.get("output_tokens"),
        cost_usd=decl_exp.get("cost_usd"),
        agent_declared_success=agent_declared_success,
        persisted_artifact_ids=persisted_artifact_ids,
        verified_success=verified_success,
        evaluator=evaluator,
    )

    observed_status = str(observed.get("status") or "unknown").strip().lower()
    if run.executor != "simulation" and observed_status not in ("succeeded", "completed"):
        updated_params = dict(run.parameters)
        updated_params["evaluation_notes"] = (
            f"Execução não concluída no servidor (observed.status={observed_status}): "
            "sucesso verificado forçado para False independentemente de content.answer."
        )
        run = run.model_copy(
            update={
                "verified_success": False,
                "evaluator": (
                    run.evaluator
                    if (run.verified_success is False and run.evaluator)
                    else "observed-status-check"
                ),
                "parameters": updated_params,
            }
        )
    elif (
        run.verified_success is None
        and evaluate_if_content
        and isinstance(answer_text, str)
        and answer_text.strip()
        and run.executor != "simulation"
    ):
        try:
            run = evaluate_run(run, response=answer_text)
        except NotImplementedError:
            pass

    return run


def load_canonical_v2_jsonl(path: Path) -> list[dict[str, Any]]:
    """Carrega todos os registros brutos validados de um arquivo JSONL canônico v2."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Arquivo JSONL canônico não encontrado: {file_path}")

    records: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(
        file_path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            records.append(parse_canonical_v2_record(stripped))
        except ValueError as exc:
            raise ValueError(f"Erro na linha {line_no} de {file_path}: {exc}") from exc
    return records


def load_runs_from_canonical_jsonl(
    path: Path,
    *,
    evaluate_if_content: bool = True,
) -> list[ExperimentRun]:
    """Carrega registros `ExperimentRun` a partir de um arquivo JSONL canônico v2."""
    raw_records = load_canonical_v2_jsonl(path)
    return [
        canonical_v2_to_experiment_run(rec, evaluate_if_content=evaluate_if_content)
        for rec in raw_records
    ]


def _extract_unobserved_calls(record: dict[str, Any]) -> int:
    content = record.get("content") if isinstance(record.get("content"), dict) else {}
    params = content.get("parameters")
    if isinstance(params, dict) and isinstance(params.get("unobserved_tool_calls"), int):
        return max(0, int(params["unobserved_tool_calls"]))
    rev_params = content.get("revision_parameters")
    if isinstance(rev_params, list) and rev_params:
        counts = [
            int(p["unobserved_tool_calls"])
            for p in rev_params
            if isinstance(p, dict) and isinstance(p.get("unobserved_tool_calls"), int)
        ]
        if counts:
            return max(0, max(counts))
    return 0


def _summarize_v2_group(records: list[dict[str, Any]]) -> dict[str, Any]:
    logical_total = 0
    physical_total = 0
    retry_total = 0
    legacy_stages_total = 0
    unobserved_total = 0
    verified_artifacts_total = 0
    discrepancy_count = 0

    observed_ok_calls = 0
    observed_total_calls = 0
    declared_ok_calls = 0
    declared_total_calls = 0

    for rec in records:
        declared = rec["declared"]
        observed = rec["observed"]
        decl_exp = (
            declared.get("experiment") if isinstance(declared.get("experiment"), dict) else {}
        )

        l_calls = observed.get("logical_calls") or []
        p_attempts = observed.get("physical_attempts") or []
        leg_stages = observed.get("legacy_tool_stages") or []
        obs_arts = observed.get("artifacts") or []

        n_logical = len(l_calls)
        n_physical = len(p_attempts)
        logical_total += n_logical
        physical_total += n_physical
        retry_total += max(0, n_physical - n_logical)
        legacy_stages_total += len(leg_stages)
        unobserved_total += _extract_unobserved_calls(rec)
        verified_artifacts_total += len(obs_arts)

        reconstructed = _reconstruct_observed_tool_calls(observed, decl_exp)
        observed_total_calls += len(reconstructed)
        observed_ok_calls += sum(c.status == "ok" for c in reconstructed)

        decl_calls = decl_exp.get("tool_calls") or []
        if isinstance(decl_calls, list):
            declared_total_calls += len(decl_calls)
            declared_ok_calls += sum(
                isinstance(c, dict) and c.get("status") == "ok" for c in decl_calls
            )

        decl_success = bool(
            decl_exp.get("agent_declared_success")
            or declared.get("status") in ("succeeded", "completed")
        )
        obs_completed = observed.get("status") in ("succeeded", "completed")
        decl_art_ids = decl_exp.get("persisted_artifact_ids") or []
        obs_art_ids = [
            a.get("artifact_id") for a in obs_arts if isinstance(a, dict) and a.get("artifact_id")
        ]
        if (decl_success and not obs_completed) or (
            isinstance(decl_art_ids, list)
            and decl_art_ids
            and set(decl_art_ids) != set(obs_art_ids)
        ):
            discrepancy_count += 1

    return {
        "run_count": len(records),
        "logical_calls_total": logical_total,
        "physical_attempts_total": physical_total,
        "retry_attempts_total": retry_total,
        "retry_overhead_rate": (retry_total / logical_total if logical_total > 0 else 0.0),
        "legacy_stages_total": legacy_stages_total,
        "unobserved_calls_total": unobserved_total,
        "verified_artifacts_total": verified_artifacts_total,
        "observed_tua": (
            observed_ok_calls / observed_total_calls if observed_total_calls > 0 else None
        ),
        "declared_tua": (
            declared_ok_calls / declared_total_calls if declared_total_calls > 0 else None
        ),
        "declaration_discrepancy_count": discrepancy_count,
    }


def compute_canonical_v2_indicators(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Calcula indicadores metodológicos do Bloco O sobre registros canônicos JSONL v2."""
    parsed_records = [parse_canonical_v2_record(r) for r in records]
    by_exec_records: dict[str, list[dict[str, Any]]] = {}
    for rec in parsed_records:
        exec_name = str(rec.get("executor") or "simulation")
        by_exec_records.setdefault(exec_name, []).append(rec)

    return {
        "export_version": EXPORT_VERSION_V2,
        "global": _summarize_v2_group(parsed_records),
        "by_executor": {
            exec_name: _summarize_v2_group(group)
            for exec_name, group in sorted(by_exec_records.items())
        },
    }
