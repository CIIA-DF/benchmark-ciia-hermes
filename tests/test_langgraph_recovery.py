"""Falhas de ferramenta, limites e retomada do executor LangGraph."""

import time
from contextlib import suppress

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

from agents.interface import ModelConfig
from agents.langgraph.graph import ExecutionLimits, build_graph, initial_state
from agents.langgraph.model import build_chat_model
from tests.test_langgraph_adapter import FakeSink, build_adapter
from tests.test_langgraph_graph import FakeClient, FakeModel, context, tool_call

USAGE = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}


class FailingModel(FakeModel):
    def invoke(self, messages):
        response = super().invoke(messages)
        if isinstance(response, Exception):
            raise response
        return response


class MissingDocumentClient:
    def call(self, name, arguments):
        return {"error": {"code": "not_found", "message": "Documento ausente."}}


class RefusedClient:
    def call(self, name, arguments):
        request = httpx.Request("POST", "http://backend.invalid")
        response = httpx.Response(409, request=request)
        raise httpx.HTTPStatusError("409", request=request, response=response)


def read_call(call_id="call-1"):
    message = tool_call("ler_documento", {"document_id": "DOC-X"}, call_id)
    message.usage_metadata = USAGE
    return message


def test_recoverable_tool_error_returns_to_model_and_is_recorded():
    model = FakeModel([read_call(), AIMessage(content="Não localizado.")])
    adapter = build_adapter(model, FakeSink())
    adapter.tool_client.client = MissingDocumentClient()

    result = adapter.run_with_result("Ler.", context())

    assert result.response == "Não localizado."
    assert result.experiment_run.parameters["status"] == "completed"
    assert result.experiment_run.tool_calls[0].status == "error"
    assert "not_found" in model.invocations[-1][-1].content


def test_definitive_refusal_ends_the_run():
    adapter = build_adapter(FakeModel([read_call()]), FakeSink())
    adapter.tool_client.client = RefusedClient()

    run = adapter.run("Ler.", context())

    assert run.parameters["status"] == "error"
    assert run.parameters["failure_category"] == "HTTPStatusError"


def test_worker_mode_raises_instead_of_recording_failure():
    sink = FakeSink()
    adapter = build_adapter(FailingModel([RuntimeError("queda")]), sink)
    adapter.raise_on_failure = True

    with pytest.raises(RuntimeError, match="queda"):
        adapter.run("Ler.", context())
    assert not sink.runs


def test_unreported_usage_makes_tokens_unknown():
    model = FakeModel([tool_call("consultar_processo", {}, "c1"), AIMessage(content="ok")])
    run = build_adapter(model, FakeSink()).run("Consultar.", context())

    assert (run.input_tokens, run.output_tokens, run.cost_usd) == (None, None, None)


def test_failed_run_keeps_tokens_and_tool_calls():
    adapter = build_adapter(FailingModel([read_call(), RuntimeError("queda")]), FakeSink())

    run = adapter.run("Ler.", context())

    assert run.parameters["status"] == "error"
    assert (run.input_tokens, run.output_tokens) == (10, 5)
    assert len(run.tool_calls) == 1


def test_pause_does_not_consume_the_deadline():
    adapter = build_adapter(
        FakeModel([AIMessage(content="Primeira."), AIMessage(content="Retomada.")]),
        FakeSink(),
        checkpointer=MemorySaver(),
    )
    adapter.limits = ExecutionLimits(timeout_seconds=0.5)
    adapter.run("Tarefa.", context())
    time.sleep(0.7)

    resumed = adapter.continue_run("Continue.", context())

    assert resumed.response == "Retomada."
    assert resumed.experiment_run.parameters["status"] == "completed"


def test_resume_after_crash_without_record_answers_pending_calls():
    class CrashingClient:
        def call(self, name, arguments):
            raise SystemExit("processo encerrado")

    saver = MemorySaver()
    sink = FakeSink()
    crashed = build_adapter(FakeModel([read_call()]), sink, checkpointer=saver)
    crashed.tool_client.client = CrashingClient()
    with suppress(SystemExit):
        crashed.run("Ler.", context())
    assert sink.get(context().run_id) is None

    model = FakeModel([AIMessage(content="Retomada.")])
    result = build_adapter(model, sink, checkpointer=saver).continue_run("Continue.", context())

    assert result.response == "Retomada."
    assert result.experiment_run.parameters["revision"] == 1
    assert any(
        isinstance(message, ToolMessage) and message.tool_call_id == "call-1"
        for message in model.invocations[0]
    )


def test_assisted_runs_first_of_parallel_calls_then_synthesizes():
    client = FakeClient()
    parallel = AIMessage(
        content="",
        tool_calls=[
            {"name": "consultar_processo", "args": {}, "id": "call-1"},
            {"name": "buscar_documentos", "args": {"query": "prazo"}, "id": "call-2"},
        ],
    )
    model = FakeModel([parallel, AIMessage(content="Síntese.")])
    graph = build_graph(model, client, context(), level="assisted")

    result = graph.invoke(initial_state("Consultar.", level="assisted"))

    assert [name for name, _ in client.calls] == ["consultar_processo"]
    assert result["status"] == "completed"
    answered = {m.tool_call_id for m in result["messages"] if isinstance(m, ToolMessage)}
    assert answered == {"call-1", "call-2"}


def test_malformed_arguments_are_returned_for_correction():
    malformed = AIMessage(
        content="",
        invalid_tool_calls=[{"name": "ler_documento", "args": "{", "id": "bad-1", "error": "JSON"}],
    )
    model = FakeModel([malformed, AIMessage(content="Corrigido.")])
    graph = build_graph(model, FakeClient(), context())

    result = graph.invoke(initial_state("Ler."))

    assert result["messages"][-1].content == "Corrigido."
    assert result["llm_calls"] == 2


def test_model_factory_uses_frozen_parameters_without_retries():
    model = build_chat_model(ModelConfig("https://example.invalid/v1", "m", "test-key", 7))

    assert (model.temperature, model.seed, model.max_retries) == (0.0, 42, 0)
    assert model.use_responses_api is False
