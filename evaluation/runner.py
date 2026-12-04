"""Executa tarefas de desenvolvimento em modo de simulação ou pareado entre adaptadores."""

import argparse
import hashlib
import importlib.util
import inspect
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from agents.interface import AgentAdapter
from contracts.models import (
    ExperimentRun,
    ReadInput,
    SearchInput,
    ToolContext,
    WriteInput,
)
from evaluation.metrics import save_preliminary_report

ROOT = Path(__file__).resolve().parents[1]
TASKS_PATH = ROOT / "evaluation" / "tasks.json"
EXTENDED_TASKS_PATH = ROOT / "evaluation" / "tasks_extended.json"
RESULTS_PATH = ROOT / "evaluation" / "results"
_VALID_EXECUTORS = ("hermes", "langgraph", "simulation")


def compute_tool_catalog_sha256() -> str:
    """Retorna o hash SHA-256 canônico do catálogo das 6 ferramentas de contrato."""
    try:
        from contracts.catalog import catalog_version  # type: ignore

        return str(catalog_version())
    except (ImportError, ModuleNotFoundError, AttributeError):
        pass

    canonical_tools = [
        {"name": "consultar_processo", "schema": ToolContext.model_json_schema()},
        {"name": "buscar_documentos", "schema": SearchInput.model_json_schema()},
        {"name": "ler_documento", "schema": ReadInput.model_json_schema()},
        {"name": "consultar_requisitos", "schema": ToolContext.model_json_schema()},
        {"name": "registrar_pendencia", "schema": WriteInput.model_json_schema()},
        {"name": "salvar_minuta", "schema": WriteInput.model_json_schema()},
    ]
    serialized = json.dumps(
        canonical_tools, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class InMemoryExperimentSink:
    """Sink local compatível com RunBridge / ExperimentSink (ADR 011 e P10)."""

    def __init__(self) -> None:
        self._history: dict[str, list[ExperimentRun]] = {}

    def _record_revision(self, run: ExperimentRun) -> ExperimentRun:
        key = str(run.run_id)
        prev_list = self._history.get(key, [])
        next_rev = len(prev_list) + 1

        raw_unobs = run.parameters.get("unobserved_tool_calls", 0)
        if isinstance(raw_unobs, bool) or not isinstance(raw_unobs, int) or raw_unobs < 0:
            raise ValueError("parameters['unobserved_tool_calls'] deve ser inteiro >= 0 (P10).")

        if prev_list:
            prev_unobs = int(prev_list[-1].parameters.get("unobserved_tool_calls", 0))
            if raw_unobs < prev_unobs:
                raise ValueError(
                    "Violação P10: unobserved_tool_calls regrediu "
                    f"de {prev_unobs} para {raw_unobs}."
                )

        updated_params = {
            **run.parameters,
            "revision": next_rev,
            "unobserved_tool_calls": raw_unobs,
            "catalog_version": str(
                run.parameters.get("catalog_version") or compute_tool_catalog_sha256()
            ),
        }
        stored = run.model_copy(update={"parameters": updated_params})
        self._history.setdefault(key, []).append(stored)
        return stored

    def save(self, run: ExperimentRun) -> ExperimentRun:
        return self._record_revision(run)

    def update(self, run: ExperimentRun) -> ExperimentRun:
        return self._record_revision(run)

    def get(self, run_id: UUID | str) -> ExperimentRun | None:
        revs = self._history.get(str(run_id), [])
        return revs[-1] if revs else None

    def latest(self, run_id: UUID | str) -> ExperimentRun | None:
        return self.get(run_id)

    def revisions(self, run_id: UUID | str) -> list[ExperimentRun]:
        return list(self._history.get(str(run_id), []))


def verify_freeze_manifest(
    manifest_path: Path = ROOT / "evaluation" / "freeze_manifest.json",
) -> dict:
    """Valida existência do manifesto de freeze e confere hashes reais do repositório."""
    manifest_path = Path(manifest_path)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifesto de congelamento não encontrado: {manifest_path}")

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("methodological_freeze"), dict):
        raise ValueError(
            f"Manifesto inválido ou sem seção 'methodological_freeze': {manifest_path}"
        )

    freeze = data["methodological_freeze"]

    uv_lock_path = ROOT / "uv.lock"
    if not uv_lock_path.is_file():
        raise FileNotFoundError(f"Arquivo uv.lock não encontrado: {uv_lock_path}")
    actual_uv_hash = hashlib.sha256(uv_lock_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    env_info = freeze.get("environment")
    expected_uv_hash = env_info.get("uv_lock_sha256") if isinstance(env_info, dict) else None
    if not isinstance(expected_uv_hash, str) or expected_uv_hash != actual_uv_hash:
        raise ValueError(
            "Divergência de hash em uv_lock_sha256: "
            f"esperado {expected_uv_hash!r}, atual {actual_uv_hash!r}."
        )

    if not TASKS_PATH.is_file():
        raise FileNotFoundError(f"Arquivo de tarefas não encontrado: {TASKS_PATH}")
    actual_tasks_hash = hashlib.sha256(TASKS_PATH.read_bytes()).hexdigest()
    tasks_info = freeze.get("tasks")
    dev_set = tasks_info.get("dev_set") if isinstance(tasks_info, dict) else None
    expected_tasks_hash = dev_set.get("tasks_file_sha256") if isinstance(dev_set, dict) else None
    if not isinstance(expected_tasks_hash, str) or expected_tasks_hash != actual_tasks_hash:
        raise ValueError(
            f"Divergência de hash em tasks_file_sha256 ({TASKS_PATH}): "
            f"esperado {expected_tasks_hash!r}, atual {actual_tasks_hash!r}."
        )

    return freeze


def resolve_cache_mode(cache_mode: str, repetition: int) -> str:
    """Resolve o modo de cache ('cold' ou 'warm') a partir da política e repetição."""
    if repetition < 1:
        raise ValueError("O número da repetição deve ser pelo menos 1.")
    if cache_mode == "auto":
        return "cold" if repetition == 1 else "warm"
    if cache_mode in ("cold", "warm"):
        return cache_mode
    raise ValueError(f"Modo de cache inválido: {cache_mode!r}. Use 'auto', 'cold' ou 'warm'.")


def load_tasks(
    path: Path,
    split: str,
    task_ids: list[str] | None = None,
    difficulty: str | list[str] | None = None,
) -> list[dict]:
    tasks = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(tasks, list):
        raise ValueError(f"O catálogo deve conter uma lista JSON: {path}")

    selected = []
    required = {
        "task_id",
        "split",
        "corpus_version",
        "requirements_version",
        "process_id",
        "prompt",
    }
    diff_filter = [difficulty] if isinstance(difficulty, str) else difficulty
    if diff_filter is not None:
        diff_filter = set(diff_filter)

    for index, task in enumerate(tasks):
        if not isinstance(task, dict) or not required <= task.keys():
            raise ValueError(f"Tarefa inválida na posição {index} do catálogo: {path}")
        if not all(isinstance(task[field], str) and task[field] for field in required):
            raise ValueError(f"Campos obrigatórios inválidos na tarefa {index}: {path}")
        if task["split"] == split:
            if task_ids is not None and task["task_id"] not in task_ids:
                continue
            if diff_filter is not None and task.get("difficulty") not in diff_filter:
                continue
            selected.append(task)

    if not selected:
        raise ValueError(f"Nenhuma tarefa encontrada para split={split!r} em {path}")
    return selected


def build_tool_context(task: dict, run_id: UUID | None = None) -> ToolContext:
    """Cria ToolContext isolado com run_id exclusivo para cada execução."""
    return ToolContext(
        run_id=run_id or uuid4(),
        process_id=task["process_id"],
        corpus_version=task["corpus_version"],
        requirements_version=task["requirements_version"],
    )


def repository_state() -> tuple[str, bool]:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    dirty = bool(
        subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    )
    return commit, dirty


def _normalize_contract_split(split: str) -> Literal["development", "final"]:
    return "final" if split in ("final", "test_set_secret") else "development"


def simulate(
    task: dict,
    repetition: int,
    commit: str,
    working_tree_dirty: bool,
    cache_mode: str = "auto",
) -> ExperimentRun:
    context = build_tool_context(task)
    resolved_mode = resolve_cache_mode(cache_mode, repetition)
    raw_split = str(task.get("split", "development"))
    return ExperimentRun(
        **context.model_dump(),
        task_id=task["task_id"],
        split=_normalize_contract_split(raw_split),
        executor="simulation",
        repetition=repetition,
        code_commit=commit,
        harness_version="0.1.0",
        adapter_version="simulation-0.1.0",
        model="not-called",
        endpoint_id="local-simulation",
        prompt_sha256=hashlib.sha256(task["prompt"].encode("utf-8")).hexdigest(),
        parameters={
            "simulation": True,
            "working_tree_dirty": working_tree_dirty,
            "cache_mode": resolved_mode,
            "unobserved_tool_calls": 0,
            "catalog_version": compute_tool_catalog_sha256(),
        },
        started_at=datetime.now(UTC),
        latency_ms=0,
        tool_calls=[],
        agent_declared_success=False,
        persisted_artifact_ids=[],
        verified_success=None,
        evaluator=None,
    )


class SimulationAdapter:
    """Adaptador de simulação para validação determinística de harness e pipeline."""

    def __init__(
        self,
        executor_name: str = "simulation",
        commit: str | None = None,
        working_tree_dirty: bool | None = None,
        latency_ms: float = 0.0,
    ):
        self.executor_name = executor_name
        self.commit = commit
        self.working_tree_dirty = working_tree_dirty
        self.latency_ms = latency_ms

    def run(
        self,
        task: str,
        context: ToolContext,
        task_id: str | None = None,
        split: str = "development",
        repetition: int = 1,
        cache_mode: str = "auto",
        **kwargs,
    ) -> ExperimentRun:
        c = self.commit
        d = self.working_tree_dirty
        if c is None or d is None:
            c_head, d_head = repository_state()
            c = c or c_head
            d = d if d is not None else d_head

        resolved_mode = resolve_cache_mode(cache_mode, repetition)
        prompt_hash = hashlib.sha256(task.encode("utf-8")).hexdigest()
        return ExperimentRun(
            **context.model_dump(),
            task_id=task_id or getattr(context, "task_id", "DEV-001"),
            split=_normalize_contract_split(split),
            executor="simulation",
            repetition=repetition,
            code_commit=c,
            harness_version="0.1.0",
            adapter_version=f"{self.executor_name}-0.1.0",
            model="not-called",
            endpoint_id=f"local-{self.executor_name}",
            prompt_sha256=prompt_hash,
            parameters={
                "simulation": True,
                "working_tree_dirty": d,
                "cache_mode": resolved_mode,
                "unobserved_tool_calls": 0,
                "catalog_version": compute_tool_catalog_sha256(),
            },
            started_at=datetime.now(UTC),
            latency_ms=self.latency_ms,
            tool_calls=[],
            agent_declared_success=False,
            persisted_artifact_ids=[],
            verified_success=None,
            evaluator=None,
        )


def resolve_adapter(name: str, **kwargs) -> AgentAdapter:
    """Retorna adaptador registrado ou levanta NotImplementedError quando pendente."""
    if name == "simulation":
        return SimulationAdapter(**kwargs)
    if name in {"hermes", "langgraph"}:
        # No backend v0.2 as ferramentas exigem a reserva de um run; chamar o adaptador
        # daqui não funcionaria nem aplicaria os limites comuns aos dois executores.
        raise NotImplementedError(
            f"O adaptador '{name}' roda pelo worker, não por este runner. Use "
            "scripts.benchmark_batch, agents.worker e scripts.collect_runs "
            "(docs/04-operacoes/benchmark-pareado.md)."
        )
    raise ValueError(f"Adaptador desconhecido: {name!r}")


def _infer_executor_literal(
    adapter: AgentAdapter,
    executor_name: str | None = None,
) -> Literal["hermes", "langgraph", "simulation"]:
    """Infere o identificador literal do executor para registro de erro."""
    if executor_name in _VALID_EXECUTORS:
        return executor_name  # type: ignore[return-value]
    adapter_exec = getattr(adapter, "executor_name", None)
    if adapter_exec in _VALID_EXECUTORS:
        return adapter_exec  # type: ignore[return-value]
    class_name = type(adapter).__name__.lower()
    if "hermes" in class_name:
        return "hermes"
    if "langgraph" in class_name:
        return "langgraph"
    return "simulation"


def _invoke_callable_with_compatible_kwargs(
    fn,
    prompt: str,
    context: ToolContext,
    candidate_kwargs: dict,
):
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        call_kwargs = (
            candidate_kwargs
            if has_varkw
            else {k: v for k, v in candidate_kwargs.items() if k in params}
        )
    except (TypeError, ValueError):
        call_kwargs = candidate_kwargs

    if not call_kwargs:
        return fn(prompt, context)
    try:
        return fn(prompt, context, **call_kwargs)
    except TypeError:
        return fn(prompt, context)


def _call_adapter_run(
    adapter: AgentAdapter,
    prompt: str,
    context: ToolContext,
    task_id: str,
    split: str,
    repetition: int,
    cache_mode: str,
) -> tuple[ExperimentRun, str | None]:
    """Invoca `run_with_result` (protocolo RunBridge) ou `run`, retornando `(record, response)`."""
    candidate_kwargs = {
        "task_id": task_id,
        "split": _normalize_contract_split(split),
        "repetition": repetition,
        "cache_mode": cache_mode,
    }
    run_with_result_fn = getattr(adapter, "run_with_result", None)
    if callable(run_with_result_fn):
        outcome = _invoke_callable_with_compatible_kwargs(
            run_with_result_fn,
            prompt,
            context,
            candidate_kwargs,
        )
        if isinstance(outcome, tuple) and len(outcome) == 2:
            first, second = outcome
            if isinstance(first, ExperimentRun):
                return first, (str(second) if second is not None else None)
            if isinstance(second, ExperimentRun):
                return second, (str(first) if first is not None else None)
        exp_attr = getattr(outcome, "experiment_run", None)
        resp_attr = getattr(outcome, "response", None)
        if isinstance(exp_attr, ExperimentRun):
            return exp_attr, (str(resp_attr) if resp_attr is not None else None)

    record = _invoke_callable_with_compatible_kwargs(
        adapter.run,
        prompt,
        context,
        candidate_kwargs,
    )
    response = getattr(adapter, "final_response", None) or getattr(adapter, "last_response", None)
    return record, (str(response) if response is not None else None)


def _extract_unobserved_tool_calls(adapter: AgentAdapter, record: ExperimentRun) -> int:
    """Extrai contagem P10 de chamadas não observadas pelo servidor (inteiro >= 0)."""
    param_val = record.parameters.get("unobserved_tool_calls")
    if isinstance(param_val, int) and not isinstance(param_val, bool) and param_val >= 0:
        return param_val
    tool_client = getattr(adapter, "tool_client", None)
    unobs_list = getattr(tool_client, "unobserved", None)
    if isinstance(unobs_list, list):
        return len(unobs_list)
    return 0


def execute_adapter_run(
    adapter: AgentAdapter,
    prompt: str,
    context: ToolContext,
    task_id: str,
    split: str,
    repetition: int,
    cache_mode: str = "auto",
    continue_on_error: bool = False,
    executor_name: str | None = None,
    sink: InMemoryExperimentSink | None = None,
) -> ExperimentRun:
    """Executa o adaptador com suporte a RunBridge, P10, catalog_version, sink e rubric_auto."""
    resolved_mode = resolve_cache_mode(cache_mode, repetition)
    norm_split = _normalize_contract_split(split)
    started_at = datetime.now(UTC)
    t0 = time.perf_counter()

    try:
        record, response = _call_adapter_run(
            adapter=adapter,
            prompt=prompt,
            context=context,
            task_id=task_id,
            split=norm_split,
            repetition=repetition,
            cache_mode=resolved_mode,
        )
    except Exception as exc:
        if not continue_on_error:
            raise
        elapsed_ms = max(0.0, (time.perf_counter() - t0) * 1000.0)
        commit, _ = repository_state()
        exec_literal = _infer_executor_literal(adapter, executor_name)
        err_record = ExperimentRun(
            **context.model_dump(),
            task_id=task_id,
            split=norm_split,
            executor=exec_literal,
            repetition=repetition,
            code_commit=commit,
            harness_version="0.1.0",
            adapter_version=f"{exec_literal}-error",
            model="error",
            endpoint_id=f"local-{exec_literal}",
            prompt_sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            parameters={
                "error": str(exc),
                "error_type": type(exc).__name__,
                "status": "error",
                "cache_mode": resolved_mode,
                "unobserved_tool_calls": 0,
                "catalog_version": compute_tool_catalog_sha256(),
            },
            started_at=started_at,
            latency_ms=elapsed_ms,
            tool_calls=[],
            agent_declared_success=False,
            persisted_artifact_ids=[],
            verified_success=False,
            evaluator="runner-error-handler",
        )
        if sink is not None:
            err_record = sink.save(err_record)
        return err_record

    unobserved_count = _extract_unobserved_tool_calls(adapter, record)
    cat_version = str(record.parameters.get("catalog_version") or compute_tool_catalog_sha256())
    updated_params: dict[str, str | float | int | bool] = {
        **record.parameters,
        "cache_mode": resolved_mode,
        "unobserved_tool_calls": unobserved_count,
        "catalog_version": cat_version,
    }
    if response is not None and "final_response" not in updated_params:
        updated_params["final_response"] = response

    record = record.model_copy(update={"parameters": updated_params})

    if response is not None:
        try:
            from evaluation.rubric_auto import evaluate_run

            record = evaluate_run(record, response=response)
        except Exception:
            pass

    if sink is not None:
        record = sink.save(record)

    return record


def check_final_freeze_readiness(
    manifest_path: Path = ROOT / "evaluation" / "freeze_manifest.json",
) -> dict:
    """Audita os pré-requisitos metodológicos e técnicos para transição a `frozen_final`."""
    from evaluation.blind_set import ensure_secret_test_set
    from evaluation.rubric_auto import _EVALUATORS

    manifest_ok = False
    freeze_status = "unknown"
    try:
        freeze_data = verify_freeze_manifest(manifest_path)
        manifest_ok = True
        freeze_status = str(freeze_data.get("status", "unknown"))
    except Exception:
        manifest_ok = False

    secret_dir = ensure_secret_test_set()
    secret_tasks_file = secret_dir / "tasks.json"
    secret_count = (
        len(json.loads(secret_tasks_file.read_text(encoding="utf-8")))
        if secret_tasks_file.is_file()
        else 0
    )

    dev_count = (
        len(json.loads(TASKS_PATH.read_text(encoding="utf-8"))) if TASKS_PATH.is_file() else 0
    )
    ext_count = (
        len(json.loads(EXTENDED_TASKS_PATH.read_text(encoding="utf-8")))
        if EXTENDED_TASKS_PATH.is_file()
        else 0
    )

    hermes_installed = importlib.util.find_spec("agents.hermes.adapter") is not None
    langgraph_installed = (
        importlib.util.find_spec("agents.langgraph.adapter") is not None
        and importlib.util.find_spec("agents.langgraph.bridge") is not None
    )
    protocol_installed = importlib.util.find_spec("agents.protocol") is not None

    pending_branches: list[str] = []
    if not hermes_installed:
        pending_branches.append("origin/team/hermes")
    if not langgraph_installed:
        pending_branches.append("origin/task/langgraph-pr-main")

    llm_configured = bool(os.getenv("LLM_API_KEY") or os.getenv("OPENROUTER_API_KEY"))
    external_blockers: list[str] = []
    if not llm_configured:
        external_blockers.append(
            "LLM_API_KEY/OPENROUTER_API_KEY ausente para execução paga (ADR 003)"
        )
    external_blockers.append(
        "Merge do PR #17 (task/evaluation-pr-main) na branch main necessário para consolidar "
        "commit único antes do frozen_final (PR #18 já integrado em origin/main ce0da32)"
    )
    external_blockers.append(
        "Busca vetorial/RAG SEI (PR #12) pendente de decisão/integração nas rotas /tools "
        "(corpus_version atual: synthetic-v1)"
    )

    evaluators_count = len(_EVALUATORS)
    evaluation_framework_ready = (
        manifest_ok
        and dev_count == 15
        and secret_count == 5
        and ext_count >= 5
        and evaluators_count >= 25
    )

    return {
        "current_freeze_status": freeze_status,
        "manifest_hashes_valid": manifest_ok,
        "dev_set_task_count": dev_count,
        "secret_set_task_count": secret_count,
        "extended_set_task_count": ext_count,
        "deterministic_rubric_evaluators_count": evaluators_count,
        "canonical_v2_consumer_ready": True,
        "catalog_version_sha256": compute_tool_catalog_sha256(),
        "evaluation_framework_100_percent_ready": evaluation_framework_ready,
        "hermes_adapter_in_current_branch": hermes_installed,
        "langgraph_adapter_in_current_branch": langgraph_installed,
        "shared_protocol_in_current_branch": protocol_installed,
        "llm_api_key_configured": llm_configured,
        "ready_for_final_freeze_on_main": (
            evaluation_framework_ready
            and hermes_installed
            and langgraph_installed
            and protocol_installed
        ),
        "pending_merge_branches_for_main": pending_branches,
        "external_blockers_for_official_collection": external_blockers,
    }


def build_final_freeze_candidate(
    manifest_path: Path = ROOT / "evaluation" / "freeze_manifest.json",
    *,
    corpus_version: str = "synthetic-v1",
    model_endpoint: str = "openrouter_adr003_pending_private_key",
    run_max_tool_calls: int = 8,
    run_timeout_seconds: int = 120,
) -> dict:
    """Gera snapshot auditável com todos os hashes atuais para revisão do freeze final."""
    commit, dirty = repository_state()
    readiness = check_final_freeze_readiness(manifest_path)

    uv_hash = hashlib.sha256((ROOT / "uv.lock").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    tasks_hash = hashlib.sha256(TASKS_PATH.read_bytes()).hexdigest()
    ext_hash = (
        hashlib.sha256(EXTENDED_TASKS_PATH.read_bytes()).hexdigest()
        if EXTENDED_TASKS_PATH.is_file()
        else None
    )

    prompt_sha = None
    try:
        from agents.protocol import SYSTEM_PROMPT  # type: ignore

        prompt_sha = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    except (ImportError, ModuleNotFoundError, AttributeError):
        pass

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "candidate_status": (
            "ready_for_coordination_signoff"
            if readiness["ready_for_final_freeze_on_main"] and not dirty
            else "pending_integration_or_clean_commit"
        ),
        "code_commit": commit,
        "working_tree_dirty": dirty,
        "uv_lock_sha256": uv_hash,
        "tasks_file_sha256": tasks_hash,
        "tasks_extended_file_sha256": ext_hash,
        "catalog_version": compute_tool_catalog_sha256(),
        "protocol_prompt_sha256": prompt_sha,
        "corpus_version": corpus_version,
        "model_endpoint": model_endpoint,
        "budget": {
            "RUN_MAX_TOOL_CALLS": run_max_tool_calls,
            "RUN_TIMEOUT_SECONDS": run_timeout_seconds,
            "repetitions_per_task": 5,
            "temperature": 0.0,
            "seed": 42,
        },
        "readiness": readiness,
    }


def run_simulation(
    split: str,
    repetitions: int,
    results_dir: Path,
    task_ids: list[str] | None = None,
    difficulty: str | list[str] | None = None,
    cache_mode: str = "auto",
    tasks_path: Path | None = None,
) -> list[Path]:
    if repetitions < 1:
        raise ValueError("O número de repetições deve ser pelo menos 1.")
    resolve_cache_mode(cache_mode, 1)

    target_tasks_path = tasks_path or TASKS_PATH
    tasks = load_tasks(target_tasks_path, split, task_ids=task_ids, difficulty=difficulty)
    commit, working_tree_dirty = repository_state()
    results_dir.mkdir(parents=True, exist_ok=True)

    paths = []
    for task in tasks:
        for repetition in range(1, repetitions + 1):
            record = simulate(
                task,
                repetition,
                commit,
                working_tree_dirty,
                cache_mode=cache_mode,
            )
            path = results_dir / f"{record.run_id}.json"
            path.write_text(
                record.model_dump_json(indent=2) + "\n",
                encoding="utf-8",
            )
            paths.append(path)
    return paths


def run_paired_adapters(
    tasks: list[dict],
    adapters: dict[str, AgentAdapter],
    repetitions: int,
    results_dir: Path,
    cache_mode: str = "auto",
    continue_on_error: bool = False,
) -> list[Path]:
    """Executa adaptadores em pareamento contrabalanceado (ordem alternada por repetição)."""
    if repetitions < 1:
        raise ValueError("O número de repetições deve ser pelo menos 1.")
    if len(adapters) < 2:
        raise ValueError("Execução pareada exige pelo menos dois adaptadores.")
    resolve_cache_mode(cache_mode, 1)

    names = list(adapters.keys())
    results_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    for task in tasks:
        task_id = task["task_id"]
        split = task.get("split", "development")
        for repetition in range(1, repetitions + 1):
            ordered_names = names if repetition % 2 == 1 else list(reversed(names))
            for name in ordered_names:
                context = build_tool_context(task)
                exec_name = name if name in _VALID_EXECUTORS else None
                record = execute_adapter_run(
                    adapter=adapters[name],
                    prompt=task["prompt"],
                    context=context,
                    task_id=task_id,
                    split=split,
                    repetition=repetition,
                    cache_mode=cache_mode,
                    continue_on_error=continue_on_error,
                    executor_name=exec_name,
                )
                path = results_dir / f"{record.run_id}.json"
                path.write_text(
                    record.model_dump_json(indent=2) + "\n",
                    encoding="utf-8",
                )
                paths.append(path)
    return paths


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--adapter",
        choices=["simulation", "hermes", "langgraph", "paired"],
        default="simulation",
        help="Executor alvo ou 'paired' para execução pareada",
    )
    parser.add_argument(
        "--batch-paired",
        action="store_true",
        help="Força execução pareada em lote (equivalente a --adapter paired)",
    )
    parser.add_argument(
        "--split",
        choices=["development", "final", "test_set_secret"],
        default="development",
        help="Subconjunto de tarefas no catálogo",
    )
    parser.add_argument(
        "--tasks-file",
        type=Path,
        default=None,
        help="Caminho do arquivo JSON de tarefas (padrão: evaluation/tasks.json)",
    )
    parser.add_argument(
        "--check-final-freeze-readiness",
        action="store_true",
        help="Audita prontidão técnica para promoção do manifesto a frozen_final",
    )
    parser.add_argument(
        "--prepare-final-freeze",
        nargs="?",
        const="freeze_candidate.json",
        default=None,
        type=str,
        help="Gera snapshot auditável pré-freeze (sem sobrescrever o manifesto oficial)",
    )
    parser.add_argument(
        "--repetitions",
        type=int,
        default=None,
        help="Número de repetições por tarefa",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=None,
        help="Sinônimo de --repetitions",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=None,
        help="Sinônimo de --repetitions / --repeats",
    )
    parser.add_argument(
        "--cache-mode",
        choices=["auto", "cold", "warm"],
        default="auto",
        help="Política de cache por repetição ('auto', 'cold' ou 'warm')",
    )
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Registra falha individual e prossegue quando um adaptador levanta exceção",
    )
    parser.add_argument(
        "--verify-freeze",
        action="store_true",
        help="Valida o manifesto de congelamento metodológico antes da execução",
    )
    parser.add_argument(
        "--task-ids",
        type=str,
        default=None,
        help="Lista opcional de tarefas separadas por vírgula (ex: DEV-001,DEV-002)",
    )
    parser.add_argument(
        "--difficulty",
        type=str,
        default=None,
        help="Filtrar por nível de dificuldade separado por vírgula (ex: baixa,media,alta)",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=RESULTS_PATH,
        help="Diretório onde salvar os registros JSON de ExperimentRun",
    )
    parser.add_argument(
        "--generate-report",
        action="store_true",
        help="Gera automaticamente relatorio_preliminar.json e .md após a execução",
    )
    args = parser.parse_args(argv)

    if args.runs is not None:
        repetitions = args.runs
    elif args.repeats is not None:
        repetitions = args.repeats
    elif args.repetitions is not None:
        repetitions = args.repetitions
    else:
        repetitions = 1

    if repetitions < 1:
        parser.error("O número de repetições deve ser pelo menos 1.")

    if args.check_final_freeze_readiness:
        readiness = check_final_freeze_readiness()
        print(json.dumps(readiness, ensure_ascii=False, indent=2))
        return

    if args.prepare_final_freeze is not None:
        candidate = build_final_freeze_candidate()
        out_path = Path(args.prepare_final_freeze)
        if not out_path.is_absolute() and str(out_path.parent) == ".":
            out_path = args.results_dir / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(candidate, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Snapshot pré-freeze exportado: {out_path}")
        return

    if args.verify_freeze:
        freeze = verify_freeze_manifest()
        print(f"Manifesto de congelamento validado (status={freeze.get('status', 'ok')}).")

    adapter_mode = "paired" if args.batch_paired else args.adapter

    task_id_list = (
        [t.strip() for t in args.task_ids.split(",") if t.strip()] if args.task_ids else None
    )
    difficulty_list = (
        [d.strip() for d in args.difficulty.split(",") if d.strip()] if args.difficulty else None
    )
    target_tasks_file = args.tasks_file or TASKS_PATH
    tasks = load_tasks(
        target_tasks_file,
        args.split,
        task_ids=task_id_list,
        difficulty=difficulty_list,
    )

    if adapter_mode == "simulation":
        paths = run_simulation(
            args.split,
            repetitions=repetitions,
            results_dir=args.results_dir,
            task_ids=task_id_list,
            difficulty=difficulty_list,
            cache_mode=args.cache_mode,
            tasks_path=target_tasks_file,
        )
        for path in paths:
            print(f"Registro simulado (não é resultado de agente): {path}")
        print(f"Sucesso: {len(paths)} execuções salvas em {args.results_dir}")
    elif adapter_mode in ("hermes", "langgraph"):
        try:
            adapter = resolve_adapter(adapter_mode)
        except NotImplementedError as exc:
            print(f"AVISO: {exc}")
            print("Para testar o pipeline e a coleta, use '--adapter simulation'.")
            return
        args.results_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for task in tasks:
            task_id = task["task_id"]
            split = task.get("split", "development")
            for repetition in range(1, repetitions + 1):
                context = build_tool_context(task)
                record = execute_adapter_run(
                    adapter=adapter,
                    prompt=task["prompt"],
                    context=context,
                    task_id=task_id,
                    split=split,
                    repetition=repetition,
                    cache_mode=args.cache_mode,
                    continue_on_error=args.continue_on_error,
                    executor_name=adapter_mode,
                )
                path = args.results_dir / f"{record.run_id}.json"
                path.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
                paths.append(path)
        print(f"Sucesso: {len(paths)} execuções de {adapter_mode} salvas em {args.results_dir}")
    elif adapter_mode == "paired":
        try:
            adapters = {
                "hermes": resolve_adapter("hermes"),
                "langgraph": resolve_adapter("langgraph"),
            }
        except NotImplementedError as exc:
            print(f"BLOQUEIO NA EXECUÇÃO PAREADA: {exc}")
            print(
                "Ambos os adaptadores reais precisam estar implementados para a rodada pareada. "
                "Conforme protocolo (AGENTS.md), não inventamos resultados de agentes."
            )
            return
        paths = run_paired_adapters(
            tasks,
            adapters,
            repetitions,
            args.results_dir,
            cache_mode=args.cache_mode,
            continue_on_error=args.continue_on_error,
        )
        print(f"Sucesso: {len(paths)} execuções pareadas salvas em {args.results_dir}")

    if args.generate_report:
        json_rep, md_rep = save_preliminary_report(args.results_dir)
        print(f"Relatório preliminar gerado: {json_rep} e {md_rep}")


if __name__ == "__main__":
    main()
