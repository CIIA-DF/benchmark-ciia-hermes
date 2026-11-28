"""Executa uma tarefa de avaliação com o LangGraph contra a API local."""

import argparse
import json
import os
import subprocess
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from agents.interface import ExperimentRunClient, ModelConfig, ToolClient
from agents.langgraph.adapter import LangGraphAdapter, RunMetadata
from agents.langgraph.graph import DEFAULT_LIMITS
from agents.langgraph.model import MODEL_PARAMETERS, build_chat_model
from agents.langgraph.persistence import open_persistent_checkpointer
from contracts.models import ToolContext

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.1.0"


def load_task(task_id: str) -> dict:
    tasks = json.loads((ROOT / "evaluation" / "tasks.json").read_text(encoding="utf-8"))
    for task in tasks:
        if task["task_id"] == task_id:
            return task
    raise ValueError(f"Tarefa {task_id!r} não encontrada em evaluation/tasks.json.")


def code_commit() -> str:
    """Commit avaliado; o sufixo -dirty denuncia alterações não registradas."""

    if commit := os.getenv("GIT_COMMIT"):
        return commit

    def git(*arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=ROOT, check=True, capture_output=True, text=True
        ).stdout.strip()

    return git("rev-parse", "HEAD") + ("-dirty" if git("status", "--porcelain") else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-id", default="DEV-001")
    parser.add_argument("--level", default="chained", choices=list(DEFAULT_LIMITS))
    parser.add_argument("--split", default="development", choices=["development", "final"])
    parser.add_argument("--repetition", type=int, default=1)
    args = parser.parse_args(argv)

    task = load_task(args.task_id)
    context = ToolContext(
        run_id=uuid4(),
        process_id=task["process_id"],
        corpus_version=task["corpus_version"],
        requirements_version=task["requirements_version"],
    )
    config = ModelConfig.from_environment()
    backend_url = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
    metadata = RunMetadata(
        task_id=task["task_id"],
        split=args.split,
        repetition=args.repetition,
        code_commit=code_commit(),
        harness_version=VERSION,
        adapter_version=VERSION,
        # Mesmo rótulo do Hermes: identifica o endpoint sem registrar a URL.
        endpoint_id=f"endpoint-{sha256(config.base_url.encode()).hexdigest()[:16]}",
    )
    options = {
        "model": build_chat_model(config),
        "model_config": config,
        "tool_client": ToolClient(backend_url),
        "metadata": metadata,
        "sink": ExperimentRunClient(backend_url),
        "level": args.level,
        "model_parameters": MODEL_PARAMETERS,
    }
    if args.level == "resumable":
        with open_persistent_checkpointer() as checkpointer:
            adapter = LangGraphAdapter(**options, checkpointer=checkpointer)
            result = adapter.run_with_result(task["prompt"], context)
    else:
        result = LangGraphAdapter(**options).run_with_result(task["prompt"], context)

    print("Resposta final do agente:")
    print(result.response)
    print("ExperimentRun:")
    print(result.experiment_run.model_dump_json(indent=2))
    return 1 if result.experiment_run.parameters["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
