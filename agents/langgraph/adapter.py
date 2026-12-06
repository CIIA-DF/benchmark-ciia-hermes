"""Adaptador LangGraph com limites, medição e persistência via backend."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from time import perf_counter
from typing import Literal, Protocol
from uuid import UUID, uuid4

import httpx
from langchain_core.messages import AIMessage

from agents.interface import AgentAdapter, ModelConfig
from agents.langgraph.graph import (
    DEFAULT_LIMITS,
    DEFAULT_SYSTEM_PROMPT,
    ExecutionLevel,
    ExecutionLimits,
    ToolClientLike,
    build_graph,
    checkpoint_config,
    follow_up_state,
    initial_state,
)
from agents.protocol import calculate_cost_usd, prompt_sha256
from contracts.catalog import catalog_version, openai_tools
from contracts.models import ExperimentRun, ToolCallRecord, ToolContext


@dataclass(frozen=True)
class RunMetadata:
    task_id: str
    split: Literal["development", "final"]
    repetition: int
    code_commit: str
    harness_version: str
    adapter_version: str
    endpoint_id: str


@dataclass(frozen=True)
class AgentResult:
    response: str
    experiment_run: ExperimentRun


class ExperimentRunSink(Protocol):
    def save(self, run: ExperimentRun) -> ExperimentRun: ...

    def get(self, run_id: UUID) -> ExperimentRun | None: ...

    def update(self, run: ExperimentRun) -> ExperimentRun: ...


class RecordingToolClient:
    """Registra metadados de chamadas sem guardar entradas ou conteúdo retornado."""

    def __init__(self, client: ToolClientLike):
        self.client = client
        self.records: list[dict] = []
        self.lock = Lock()

    def call(self, name: str, arguments: dict) -> dict:
        started = perf_counter()
        status = "ok"
        try:
            result = self.client.call(name, arguments)
            if isinstance(result, dict) and "error" in result:
                status = "error"
            return result
        except BaseException:
            status = "error"
            raise
        finally:
            record = {
                "tool_call_id": f"tool-{uuid4().hex}",
                "tool": name,
                "duration_ms": max(0, (perf_counter() - started) * 1000),
                "status": status,
                "artifact_id": None,
            }
            with self.lock:
                self.records.append(record)


def _message_text(message: AIMessage | None) -> str:
    if message is None:
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    return "\n".join(
        str(part.get("text", "")) for part in content if isinstance(part, dict)
    ).strip()


class LangGraphAdapter(AgentAdapter):
    """Executor de uma tarefa; receba modelo e armazenamento já configurados.

    O modelo é injetado pelo chamador; ``agents.langgraph.model`` traz a fábrica
    do gateway compatível com OpenAI usada por ``agents.langgraph.run``.
    """

    def __init__(
        self,
        *,
        model,
        model_config: ModelConfig,
        tool_client: ToolClientLike,
        metadata: RunMetadata,
        sink: ExperimentRunSink,
        level: ExecutionLevel = "chained",
        limits: ExecutionLimits | None = None,
        checkpointer=None,
        system_prompt: str | None = None,
        model_parameters: dict[str, str | float | int | bool] | None = None,
        raise_on_failure: bool = False,
    ):
        if level == "resumable" and checkpointer is None:
            raise ValueError("O nível resumable requer um checkpointer persistente.")
        self.model = model
        self.model_config = model_config
        self.tool_client = RecordingToolClient(tool_client)
        self.metadata = metadata
        self.sink = sink
        self.level = level
        self.limits = limits
        self.checkpointer = checkpointer
        self.system_prompt = system_prompt
        self.model_parameters = dict(model_parameters or {})
        self.raise_on_failure = raise_on_failure

    @classmethod
    def from_environment(
        cls,
        *,
        model_factory: Callable[[ModelConfig], object],
        tool_client: ToolClientLike,
        metadata: RunMetadata,
        sink: ExperimentRunSink,
        **options,
    ):
        """Cria o chat model via fábrica específica do provedor configurado."""

        config = ModelConfig.from_environment()
        return cls(
            model=model_factory(config),
            model_config=config,
            tool_client=tool_client,
            metadata=metadata,
            sink=sink,
            **options,
        )

    def _execute(self, task: str, context: ToolContext, *, resume: bool) -> AgentResult:
        started_at = datetime.now(UTC)
        started = perf_counter()
        tool_offset = len(self.tool_client.records)
        previous_run = self.sink.get(context.run_id) if resume else None
        limits = self.limits or DEFAULT_LIMITS[self.level]
        graph_kwargs = {
            "level": self.level,
            "limits": limits,
            "checkpointer": self.checkpointer,
        }
        if self.system_prompt is not None:
            graph_kwargs["system_prompt"] = self.system_prompt
        graph = build_graph(self.model, self.tool_client, context, **graph_kwargs)
        config = checkpoint_config(context) if self.level == "resumable" else {}
        # Queda do processo pode deixar checkpoint sem registro; sem checkpoint não há retomada.
        checkpoint = graph.get_state(config).values if resume else {}
        if resume and not checkpoint:
            raise ValueError("Não há checkpoint para continuar esta execução.")
        initial = (
            follow_up_state(task, checkpoint, timeout_seconds=limits.timeout_seconds)
            if resume
            else initial_state(task, level=self.level, limits=limits)
        )
        # O último estado emitido preserva as métricas mesmo se um nó falhar.
        state: dict = dict(checkpoint)
        failure = None
        try:
            # Ferramentas em sequência, como no Hermes; a recursão nunca é o primeiro limite.
            run_config = {
                **config,
                "max_concurrency": 1,
                "recursion_limit": 2 * limits.max_model_calls + 5,
            }
            for snapshot in graph.stream(initial, run_config, stream_mode="values"):
                state = snapshot
        except Exception as exc:
            failure = exc
        failure_category = type(failure).__name__ if failure else None
        if self.raise_on_failure:
            # No worker, falha e limite estourado encerram o run como no Hermes.
            if failure:
                # O SDK embrulha o timeout HTTP; a ponte precisa dele para classificar.
                if isinstance(failure.__cause__, httpx.TimeoutException):
                    raise failure.__cause__
                raise failure
            if state.get("status") != "completed":
                raise RuntimeError("Limite de execução do LangGraph excedido.")
        measured_ms = max(0, (perf_counter() - started) * 1000)
        messages = state.get("messages", [])
        final_message = messages[-1] if messages and isinstance(messages[-1], AIMessage) else None
        response = "" if failure_category else _message_text(final_message)
        status = "error" if failure_category else state.get("status", "error")
        # Junta o estado com chamadas feitas por um nó que não chegou a concluir.
        records = {
            record.tool_call_id: record
            for record in (previous_run.tool_calls if previous_run else [])
        }
        for record in [
            *state.get("tool_call_records", []),
            *self.tool_client.records[tool_offset:],
        ]:
            records.setdefault(record["tool_call_id"], ToolCallRecord.model_validate(record))
        latency_ms = state.get("elapsed_ms", 0)
        if failure_category:
            previous_ms = previous_run.latency_ms if previous_run else 0
            latency_ms = max(latency_ms, previous_ms + measured_ms)
        revision = int(previous_run.parameters.get("revision", 1)) + 1 if previous_run else 1
        parameters: dict[str, str | float | int | bool] = {
            **self.model_parameters,
            "level": self.level,
            "max_model_calls": limits.max_model_calls,
            "max_tool_calls": min(limits.max_tool_calls, 1)
            if self.level == "assisted"
            else limits.max_tool_calls,
            "timeout_seconds": limits.timeout_seconds,
            "model_timeout_seconds": self.model_config.timeout_seconds,
            "status": status,
            "revision": revision,
        }
        if failure_category:
            parameters["failure_category"] = failure_category
        backend_timeout = getattr(self.tool_client.client, "timeout_seconds", None)
        if backend_timeout is not None:
            parameters["backend_timeout_seconds"] = backend_timeout
        known = not state.get("usage_unknown")
        input_tokens = (
            (state.get("input_tokens") or (previous_run.input_tokens if previous_run else None))
            if known
            else None
        )
        output_tokens = (
            (state.get("output_tokens") or (previous_run.output_tokens if previous_run else None))
            if known
            else None
        )
        parameters["catalog_version"] = catalog_version()
        run = ExperimentRun(
            **context.model_dump(),
            task_id=self.metadata.task_id,
            split=self.metadata.split,
            executor="langgraph",
            repetition=self.metadata.repetition,
            code_commit=self.metadata.code_commit,
            harness_version=self.metadata.harness_version,
            adapter_version=self.metadata.adapter_version,
            model=self.model_config.model,
            endpoint_id=self.metadata.endpoint_id,
            # Continuações mantêm o hash da tarefa original.
            prompt_sha256=previous_run.prompt_sha256
            if previous_run
            else prompt_sha256(self.system_prompt or DEFAULT_SYSTEM_PROMPT, task, openai_tools()),
            parameters=parameters,
            started_at=(
                previous_run.started_at
                if previous_run
                else datetime.fromisoformat(state["started_at"])
                if state.get("started_at")
                else started_at
            ),
            latency_ms=latency_ms,
            tool_calls=list(records.values()),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=calculate_cost_usd(
                self.model_config.model,
                self.model_config.base_url,
                input_tokens,
                output_tokens,
            ),
            agent_declared_success=status == "completed" and bool(response.strip()),
            persisted_artifact_ids=[],
            verified_success=None,
            evaluator=None,
        )
        persisted = self.sink.update(run) if previous_run else self.sink.save(run)
        return AgentResult(response=response, experiment_run=persisted)

    def run(self, task: str, context: ToolContext) -> ExperimentRun:
        """Executa e persiste o registro; sucesso verificado fica com o avaliador."""

        return self._execute(task, context, resume=False).experiment_run

    def run_with_result(self, task: str, context: ToolContext) -> AgentResult:
        """Retorna a resposta para o harness sem persistir seu conteúdo no banco."""

        return self._execute(task, context, resume=False)

    def continue_run(self, task: str, context: ToolContext) -> AgentResult:
        """Continua o mesmo thread/run_id com o checkpoint existente."""

        if self.level != "resumable":
            raise ValueError("Somente o nível resumable aceita continuação.")
        return self._execute(task, context, resume=True)
