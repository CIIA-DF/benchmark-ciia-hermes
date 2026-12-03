"""Fábrica do LangGraph para o worker comum.

``python -m agents.worker --executor langgraph --adapter agents.langgraph.bridge:adapter``
"""

from agents.compat import RunBridge, task_fields
from agents.interface import ModelConfig
from agents.langgraph.adapter import LangGraphAdapter, RunMetadata
from agents.langgraph.graph import ExecutionLimits
from agents.langgraph.model import MODEL_PARAMETERS, build_chat_model
from agents.protocol import MAX_MODEL_CALLS, VERSION, code_commit, endpoint_id

# Ferramentas e prazo são limitados pelo servidor, igual para Hermes. Os tetos locais ficam
# altos para nunca agir antes dele e produzir um comportamento só do LangGraph.
BENCHMARK_LIMITS = ExecutionLimits(
    max_model_calls=MAX_MODEL_CALLS, max_tool_calls=1000, timeout_seconds=3600
)


class _MemorySink:
    """O worker grava o registro junto do resultado, como no Hermes."""

    def __init__(self):
        self.runs = {}

    def save(self, run):
        self.runs[run.run_id] = run
        return run

    update = save

    def get(self, run_id):
        return self.runs.get(run_id)


def create_adapter(tool_client, execution) -> LangGraphAdapter:
    config = ModelConfig.from_environment()
    task = task_fields(execution)
    return LangGraphAdapter(
        model=build_chat_model(config),
        model_config=config,
        tool_client=tool_client,
        metadata=RunMetadata(
            task_id=task.get("task_id", "chat"),
            split=task.get("split", "development"),
            repetition=task.get("repetition", 1),
            code_commit=code_commit(),
            harness_version=VERSION,
            adapter_version=VERSION,
            endpoint_id=endpoint_id(config.base_url),
        ),
        sink=_MemorySink(),
        limits=BENCHMARK_LIMITS,
        raise_on_failure=True,
        model_parameters=MODEL_PARAMETERS,
    )


def adapter() -> RunBridge:
    return RunBridge(create_adapter)
