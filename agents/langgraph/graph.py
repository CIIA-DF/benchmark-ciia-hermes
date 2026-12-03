"""Orquestração LangGraph das tarefas experimentais de consulta ao SEI."""

from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter, time
from typing import Any, Literal, Protocol

import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from agents.protocol import MAX_MODEL_CALLS, SYSTEM_PROMPT
from contracts.catalog import openai_tools
from contracts.models import ToolContext

ExecutionLevel = Literal["assisted", "chained", "resumable"]

INVALID_CALL_REPLY = "Argumentos inválidos: envie um objeto JSON válido para a ferramenta."
OVER_BUDGET_REPLY = "Limite de chamadas a ferramentas atingido; esta chamada não foi executada."


@dataclass(frozen=True)
class ExecutionLimits:
    """Limites por execução completa, incluindo continuações checkpointed."""

    max_model_calls: int = MAX_MODEL_CALLS
    max_tool_calls: int = 8
    timeout_seconds: float = 120

    def __post_init__(self):
        if self.max_model_calls < 1 or self.max_tool_calls < 1 or self.timeout_seconds <= 0:
            raise ValueError("Limites devem ser positivos.")


DEFAULT_LIMITS: dict[ExecutionLevel, ExecutionLimits] = {
    "assisted": ExecutionLimits(max_model_calls=2, max_tool_calls=1),
    "chained": ExecutionLimits(),
    "resumable": ExecutionLimits(),
}
DEFAULT_SYSTEM_PROMPT = SYSTEM_PROMPT


class ToolClientLike(Protocol):
    def call(self, name: str, arguments: dict) -> dict: ...


class ChatModelLike(Protocol):
    def bind_tools(self, tools: list[BaseTool]) -> "ChatModelLike": ...

    def invoke(self, messages: list[BaseMessage]) -> AIMessage: ...


class GraphState(MessagesState):
    """Estado de conversa, orçamento e resultado da execução."""

    task: str
    level: ExecutionLevel
    llm_calls: int
    tool_calls: int
    max_model_calls: int
    max_tool_calls: int
    deadline_at: float
    input_tokens: int
    output_tokens: int
    usage_unknown: int
    tool_call_records: list[dict]
    started_at: str
    elapsed_ms: float
    status: Literal["running", "completed", "budget_exhausted", "deadline_exceeded"]


def make_backend_tools(client: ToolClientLike) -> list[BaseTool]:
    """As seis ferramentas do catálogo comum; o contexto é injetado pelo cliente."""

    def build(definition: dict) -> BaseTool:
        name = definition["name"]

        def call_backend(**arguments) -> dict:
            # O modelo não escolhe processo, corpus ou run.
            arguments = {k: v for k, v in arguments.items() if k not in ToolContext.model_fields}
            try:
                return client.call(name, arguments)
            except httpx.TransportError:
                # Recusas definitivas (HTTPStatusError) encerram a execução, como no Hermes.
                return {
                    "error": {
                        "code": "backend_unavailable",
                        "message": "Falha de comunicação com o backend.",
                    }
                }

        return StructuredTool(
            name=name,
            description=definition["description"],
            args_schema=definition["parameters"],
            func=call_backend,
        )

    return [build(item["function"]) for item in openai_tools()]


def _reply_to_calls(calls: list, content: str) -> list[ToolMessage]:
    """Toda chamada pedida pelo modelo precisa de resposta no histórico."""

    return [
        ToolMessage(content=content, tool_call_id=call["id"], status="error")
        for call in calls
        if call.get("id")
    ]


def route_after_model(
    state: GraphState,
) -> Literal["tools", "invalid_calls", "budget_end", "__end__"]:
    """Executa chamadas dentro do orçamento; encerra respostas finais."""

    last_message = state["messages"][-1]
    if not isinstance(last_message, AIMessage):
        return END
    if not last_message.tool_calls:
        invalid = last_message.invalid_tool_calls and state["status"] == "running"
        return "invalid_calls" if invalid else END
    # A última chamada permitida ao modelo precisa responder, não pedir ferramenta.
    if (
        time() >= state["deadline_at"]
        or state["tool_calls"] >= state["max_tool_calls"]
        or state["llm_calls"] >= state["max_model_calls"]
    ):
        return "budget_end"
    return "tools"


def build_graph(
    model: ChatModelLike,
    client: ToolClientLike,
    context: ToolContext,
    *,
    level: ExecutionLevel = "chained",
    limits: ExecutionLimits | None = None,
    checkpointer: Any | None = None,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
):
    """Compila o ciclo agente/ferramenta; nível retomável exige checkpointer."""

    if level not in DEFAULT_LIMITS:
        raise ValueError("Nível LangGraph desconhecido.")
    if level == "resumable" and checkpointer is None:
        raise ValueError("O nível resumable exige um checkpointer persistente.")

    tools = make_backend_tools(client)
    # O modelo recebe o catálogo comum sem conversão, byte a byte como no Hermes.
    model_with_tools = model.bind_tools(openai_tools())
    tool_executor = ToolNode(tools)

    def call_model(state: GraphState) -> dict:
        node_started = perf_counter()
        if time() >= state["deadline_at"]:
            return {
                "messages": [AIMessage(content="Execução encerrada pelo limite de tempo.")],
                "status": "deadline_exceeded",
            }
        if state["llm_calls"] >= state["max_model_calls"]:
            return {
                "messages": [
                    AIMessage(content="Execução encerrada pelo limite de chamadas ao modelo.")
                ],
                "status": "budget_exhausted",
            }
        # No nível assistido, a síntese após a única consulta não oferece ferramentas.
        synthesis = level == "assisted" and state["tool_calls"] >= state["max_tool_calls"]
        selected_model = model if synthesis else model_with_tools
        response = selected_model.invoke([SystemMessage(content=system_prompt), *state["messages"]])
        finished_after_deadline = time() >= state["deadline_at"]
        usage = response.usage_metadata or {}
        return {
            "messages": [response],
            "llm_calls": state["llm_calls"] + 1,
            "input_tokens": state["input_tokens"] + usage.get("input_tokens", 0),
            "output_tokens": state["output_tokens"] + usage.get("output_tokens", 0),
            "usage_unknown": state["usage_unknown"] + (not response.usage_metadata),
            "elapsed_ms": state["elapsed_ms"] + (perf_counter() - node_started) * 1000,
            "status": (
                "deadline_exceeded"
                if finished_after_deadline
                else "running"
                if response.tool_calls or response.invalid_tool_calls
                else "completed"
            ),
        }

    def call_tools(state: GraphState) -> dict:
        node_started = perf_counter()
        previous_records = getattr(client, "records", [])
        offset = len(previous_records)
        last_message = state["messages"][-1]
        # Um pedido paralelo maior que o saldo executa só o que cabe no orçamento.
        remaining = state["max_tool_calls"] - state["tool_calls"]
        allowed = last_message.tool_calls[:remaining]
        selected = last_message.model_copy(update={"tool_calls": allowed})
        result = tool_executor.invoke({**state, "messages": [*state["messages"][:-1], selected]})
        new_records = getattr(client, "records", [])[offset:]
        return {
            "messages": [
                *result["messages"],
                *_reply_to_calls(last_message.tool_calls[remaining:], OVER_BUDGET_REPLY),
                *_reply_to_calls(last_message.invalid_tool_calls, INVALID_CALL_REPLY),
            ],
            "tool_calls": state["tool_calls"] + len(allowed),
            "tool_call_records": [*state["tool_call_records"], *new_records],
            "elapsed_ms": state["elapsed_ms"] + (perf_counter() - node_started) * 1000,
        }

    def invalid_calls(state: GraphState) -> dict:
        calls = state["messages"][-1].invalid_tool_calls
        return {"messages": _reply_to_calls(calls, INVALID_CALL_REPLY)}

    def budget_end(state: GraphState) -> dict:
        last_message = state["messages"][-1]
        calls = last_message.tool_calls if isinstance(last_message, AIMessage) else []
        if time() >= state["deadline_at"]:
            limit = "tempo"
        elif state["llm_calls"] >= state["max_model_calls"]:
            limit = "chamadas ao modelo"
        else:
            limit = "chamadas a ferramentas"
        reason = f"Limite de {limit} atingido; as ferramentas solicitadas não foram executadas."
        return {
            "messages": [*_reply_to_calls(calls, reason), AIMessage(content=reason)],
            "status": "deadline_exceeded" if time() >= state["deadline_at"] else "budget_exhausted",
        }

    builder = StateGraph(GraphState)
    builder.add_node("model", call_model)
    builder.add_node("tools", call_tools)
    builder.add_node("invalid_calls", invalid_calls)
    builder.add_node("budget_end", budget_end)
    builder.add_edge(START, "model")
    builder.add_conditional_edges(
        "model", route_after_model, ["tools", "invalid_calls", "budget_end", END]
    )
    builder.add_edge("tools", "model")
    builder.add_edge("invalid_calls", "model")
    builder.add_edge("budget_end", END)
    return builder.compile(checkpointer=checkpointer)


def initial_state(
    task: str,
    *,
    level: ExecutionLevel = "chained",
    limits: ExecutionLimits | None = None,
) -> GraphState:
    """Cria uma tarefa visível ao modelo e inicializa o orçamento da execução."""

    selected_limits = limits or DEFAULT_LIMITS[level]
    max_tool_calls = (
        min(selected_limits.max_tool_calls, 1)
        if level == "assisted"
        else selected_limits.max_tool_calls
    )
    return {
        "task": task,
        "level": level,
        "messages": [HumanMessage(content=task)],
        "llm_calls": 0,
        "tool_calls": 0,
        "max_model_calls": selected_limits.max_model_calls,
        "max_tool_calls": max_tool_calls,
        "deadline_at": time() + selected_limits.timeout_seconds,
        "input_tokens": 0,
        "output_tokens": 0,
        "usage_unknown": 0,
        "tool_call_records": [],
        "started_at": datetime.now(UTC).isoformat(),
        "elapsed_ms": 0,
        "status": "running",
    }


def checkpoint_config(context: ToolContext) -> dict[str, dict[str, str]]:
    """Isola checkpoints da execuções diferentes usando o UUID do run."""

    return {"configurable": {"thread_id": str(context.run_id)}}


def follow_up_state(
    task: str, previous: dict | None = None, *, timeout_seconds: float | None = None
) -> dict:
    """Anexa uma nova instrução sem zerar mensagens, contadores ou orçamento.

    Com o estado anterior, o prazo passa a ser o tempo de execução ainda não
    consumido (a pausa não conta) e chamadas interrompidas recebem resposta.
    """

    previous = previous or {}
    messages = previous.get("messages", [])
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    pending = [
        call
        for message in messages
        if isinstance(message, AIMessage)
        for call in [*message.tool_calls, *message.invalid_tool_calls]
        if call.get("id") not in answered
    ]
    update = {
        "task": task,
        "messages": [
            *_reply_to_calls(pending, "Execução interrompida antes do resultado."),
            HumanMessage(content=task),
        ],
        "status": "running",
    }
    if timeout_seconds is not None and previous:
        update["deadline_at"] = time() + max(0, timeout_seconds - previous["elapsed_ms"] / 1000)
    return update
