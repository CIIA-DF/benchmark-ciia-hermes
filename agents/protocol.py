"""Condições experimentais comuns a Hermes e LangGraph.

Mudar qualquer valor daqui altera a condição experimental: congele antes da coleta.
Limites de ferramentas e de prazo são impostos pelo servidor para os dois executores
(``RUN_MAX_TOOL_CALLS`` e ``RUN_TIMEOUT_SECONDS``).
"""

import hashlib
import ipaddress
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

SYSTEM_PROMPT = (
    "Responda às tarefas sobre processos SEI usando as ferramentas disponíveis. "
    "Antes de apresentar qualquer fato, data ou avaliação de conformidade sobre o processo, "
    "leia o documento relevante na íntegra com ler_documento; resultados de busca servem "
    "apenas para localizar documentos e não bastam como evidência. "
    "Fundamente toda afirmação factual extraída de um documento com seu ID exato e o número "
    "da página física retornado pela leitura, por exemplo: [DOC-DEMO-001, página 2]. "
    "Não invente fatos, datas ou conformidades. Se não leu o documento ou não encontrou "
    "nele evidência suficiente, não apresente a afirmação como fato e explicite a limitação. "
    "Se buscar_documentos retornar uma lista items vazia, informe que nenhum trecho "
    "correspondente foi localizado na base consultada e que isso não prova que o documento "
    "não exista no processo SEI original; não conclua pela ausência no SEI original."
)
# Até 10 rodadas de ferramentas (ADR 003); a 11ª chamada ao modelo precisa ser a resposta.
MAX_TOOL_ROUNDS = 10
MAX_MODEL_CALLS = MAX_TOOL_ROUNDS + 1
TEMPERATURE = 0.0
SEED = 42
VERSION = "0.1.0"

# Preços por 1 milhão de tokens (prompt_usd, completion_usd) conforme ADR 003.
TOKEN_PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4o-mini": (0.15, 0.60),
    "meta-llama/llama-3.1-70b-instruct": (0.35, 0.40),
    "meta-llama/llama-3.3-70b-instruct": (0.35, 0.40),
    "meta-llama/llama-3.3-70b-instruct:free": (0.0, 0.0),
    "deepseek/deepseek-chat": (0.14, 0.28),
    "qwen/qwen-2.5-72b-instruct": (0.35, 0.40),
    "anthropic/claude-sonnet-4.5": (3.00, 15.00),
    "anthropic/claude-sonnet-4.6": (3.00, 15.00),
}


def _is_loopback_host(hostname: str) -> bool:
    if hostname.lower() == "localhost" or hostname.lower().endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def calculate_cost_usd(
    model: str, base_url: str, input_tokens: int | None, output_tokens: int | None
) -> float | None:
    """Custo estimado; ``None`` quando falta preço ou contagem de tokens."""

    hostname = urlsplit(base_url).hostname
    if (hostname is not None and _is_loopback_host(hostname)) or model.endswith(":free"):
        return 0.0
    prices = TOKEN_PRICES_PER_MILLION.get(model)
    if prices is None or input_tokens is None or output_tokens is None:
        return None
    return (input_tokens * prices[0] + output_tokens * prices[1]) / 1_000_000


def prompt_sha256(system_prompt: str, task: str, tools: list[dict]) -> str:
    """Hash do que o modelo recebe de início: prompt, tarefa e catálogo."""

    return hashlib.sha256(
        json.dumps(
            {"system": system_prompt, "task": task, "tools": tools},
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()


def endpoint_id(base_url: str) -> str:
    """Rótulo do endpoint sem expor URL ou chave."""

    return f"endpoint-{hashlib.sha256(base_url.encode()).hexdigest()[:16]}"


def code_commit() -> str:
    """Commit avaliado; em container, defina ``GIT_COMMIT``."""

    if commit := os.getenv("GIT_COMMIT"):
        return commit
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
