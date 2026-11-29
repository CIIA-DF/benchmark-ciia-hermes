"""Hermes × LangGraph no mesmo backend e worker reais, com um modelo HTTP falso.

Prova a paridade do que chega ao modelo e do que é registrado; não mede qualidade.
"""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import httpx
import pytest

from agents.hermes.adapter import adapter as hermes_adapter
from agents.langgraph.bridge import adapter as langgraph_adapter
from agents.worker import execute
from contracts.catalog import openai_tools
from contracts.models import ExperimentRun
from services.backend.auth import provision

ADAPTERS = {"hermes": hermes_adapter, "langgraph": langgraph_adapter}
USAGE = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
TASK = "Consulte a previsão de entrega e informe a fonte."


def tool_request(call_id, name, arguments):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}
        ],
    }


# Consulta válida, documento inexistente (erro corrigível) e resposta.
SCRIPT = [
    tool_request("call-1", "consultar_processo", "{}"),
    tool_request("call-2", "ler_documento", json.dumps({"document_id": "DOC-NAO-EXISTE"})),
    {"role": "assistant", "content": "Resposta final fictícia."},
]
ENDLESS = [tool_request(f"call-{i}", "consultar_processo", "{}") for i in range(30)]


@pytest.fixture
def model(monkeypatch):
    state = {"script": SCRIPT, "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append(body)
            turn = sum(m["role"] == "assistant" for m in body["messages"])
            message = state["script"][turn]
            payload = json.dumps(
                {
                    "id": "x",
                    "object": "chat.completion",
                    "created": 0,
                    "model": body["model"],
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                    "usage": USAGE,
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
    monkeypatch.setenv("LLM_API_KEY", "fake")
    monkeypatch.setenv("GIT_COMMIT", "test-commit")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1")
    yield state
    server.shutdown()
    server.server_close()


def benchmark(client, engine, corpus, executor):
    process, _ = corpus
    token = uuid4().hex
    provision(
        engine,
        f"{executor}-{uuid4().hex}",
        token,
        "worker",
        [(process.process_id, process.corpus_version)],
        can_write=True,
        executor=executor,
    )
    response = client.post(
        "/runs",
        headers=client.operator_headers,
        json={
            "process_id": process.process_id,
            "corpus_version": process.corpus_version,
            "requirements_version": process.requirements_version,
            "executor": executor,
            "task": TASK,
            "task_id": "DEV-001",
            "repetition": 2,
            "idempotency_key": str(uuid4()),
        },
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    headers = {"Authorization": f"Bearer {token}"}

    async def work():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app),
            base_url="http://testserver",
            headers=headers,
        ) as http:
            claim = await http.post("/runs/claim", json={"executor": executor})
            from contracts.execution import ClaimedRun

            await execute(http, ClaimedRun.model_validate(claim.json()), ADAPTERS[executor]())

    asyncio.run(work())
    return client.get(f"/runs/{run_id}", headers=client.operator_headers).json()


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv("ENABLED_EXECUTORS", "simulation,hermes,langgraph")


def conversation(requests):
    """O que o modelo viu, sem identificadores que mudam a cada execução."""
    seen = []
    for message in requests[-1]["messages"]:
        content = message.get("content")
        if message["role"] == "tool":
            content = json.loads(content)
            content.pop("run_id", None)
            content.get("error", {}).pop("run_id", None)
        calls = [
            (c["function"]["name"], json.loads(c["function"]["arguments"]))
            for c in message.get("tool_calls") or []
        ]
        seen.append((message["role"], content or None, calls))
    return seen


def test_both_executors_send_and_record_the_same(enabled, client, engine, corpus, model):
    observed = {}
    for executor in ADAPTERS:
        model["requests"] = []
        stored = benchmark(client, engine, corpus, executor)
        assert stored["status"] == "succeeded", stored
        observed[executor] = (model["requests"], stored["result"])

    (hermes_requests, hermes), (graph_requests, graph) = observed.values()
    for requests in (hermes_requests, graph_requests):
        assert all(r["tools"] == openai_tools() for r in requests)
        assert all((r["temperature"], r["seed"]) == (0.0, 42) for r in requests)
    assert len(hermes_requests) == len(graph_requests) == 3
    assert conversation(hermes_requests) == conversation(graph_requests)
    assert hermes["answer"] == graph["answer"] == "Resposta final fictícia."

    first = ExperimentRun.model_validate(hermes["experiment"])
    second = ExperimentRun.model_validate(graph["experiment"])
    for field in (
        "task_id",
        "repetition",
        "model",
        "endpoint_id",
        "prompt_sha256",
        "input_tokens",
        "output_tokens",
        "cost_usd",
        "harness_version",
        "code_commit",
        "agent_declared_success",
    ):
        assert getattr(first, field) == getattr(second, field), field
    assert first.parameters["catalog_version"] == second.parameters["catalog_version"]
    assert [(c.tool, c.status) for c in first.tool_calls] == [
        (c.tool, c.status) for c in second.tool_calls
    ]
    assert [c.status for c in second.tool_calls] == ["ok", "error"]


@pytest.mark.parametrize(("tool_limit", "requests"), [("0", 11), ("8", 9)])
def test_both_executors_stop_at_the_same_limit(
    monkeypatch, enabled, engine, corpus, model, request, tool_limit, requests
):
    monkeypatch.setenv("RUN_MAX_TOOL_CALLS", tool_limit)
    client = request.getfixturevalue("client")  # o limite é lido na criação da API
    model["script"] = ENDLESS
    outcomes = {}
    for executor in ADAPTERS:
        model["requests"] = []
        stored = benchmark(client, engine, corpus, executor)
        outcomes[executor] = (
            stored["status"],
            stored["result"]["error_code"],
            len(model["requests"]),
        )

    assert outcomes["hermes"] == outcomes["langgraph"] == ("failed", "adapter_error", requests)
