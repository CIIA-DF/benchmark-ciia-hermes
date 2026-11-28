"""Fábrica do chat model para o gateway compatível com OpenAI (ADR 003)."""

from langchain_openai import ChatOpenAI

from agents.interface import ModelConfig

# Mesmos valores do Hermes; alterar exige nova condição experimental.
MODEL_PARAMETERS: dict[str, float | int] = {"temperature": 0.0, "seed": 42}


def build_chat_model(config: ModelConfig) -> ChatOpenAI:
    """Usa /chat/completions, sem novas tentativas automáticas, como o Hermes."""

    return ChatOpenAI(
        base_url=config.base_url,
        api_key=config.api_key,
        model=config.model,
        timeout=config.timeout_seconds,
        max_retries=0,
        use_responses_api=False,
        **MODEL_PARAMETERS,
    )
