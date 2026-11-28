"""Fábrica do chat model para o gateway compatível com OpenAI (ADR 003)."""

import os

from langchain_openai import ChatOpenAI

from agents.interface import ModelConfig
from agents.protocol import SEED, TEMPERATURE

# Mesmos valores do Hermes; alterar exige nova condição experimental.
MODEL_PARAMETERS: dict[str, float | int] = {"temperature": TEMPERATURE, "seed": SEED}


def build_chat_model(config: ModelConfig) -> ChatOpenAI:
    """Usa /chat/completions, sem novas tentativas automáticas, como o Hermes."""

    headers = {
        "HTTP-Referer": os.getenv("OPENROUTER_HTTP_REFERER"),
        "X-OpenRouter-Title": os.getenv("OPENROUTER_TITLE"),
    }
    return ChatOpenAI(
        default_headers={k: v for k, v in headers.items() if v},
        base_url=config.base_url,
        api_key=config.api_key,
        model=config.model,
        timeout=config.timeout_seconds,
        max_retries=0,
        use_responses_api=False,
        **MODEL_PARAMETERS,
    )
