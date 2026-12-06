# Integração compartilhada dos agentes

Backend oferece [AgentAdapter, ModelConfig e clientes HTTP](interface.py), [catálogo público](../contracts/catalog.py) e [worker](worker.py). [smoke.py](smoke.py) testa apenas comunicação HTTP com backend populado; [Hermes](hermes/README.md) e [LangGraph](langgraph/README.md) implementam os adaptadores experimentais.
O worker carrega uma fábrica local explicitamente fornecida pela equipe:

```powershell
uv run --locked python -m agents.worker --executor simulation
```

Para Hermes/LangGraph, seguir o [handoff](../docs/04-operacoes/integracao-agentes.md) e [benchmark pareado](../docs/04-operacoes/benchmark-pareado.md). O simulador é identificado como tal e não chama LLM. Smoke e dublês de teste validam HTTP/protocolo, não inferência.

O cliente injeta o contexto autenticado, usa timeout explícito, limita o catálogo (allowlist), propaga erros HTTP e não repete escritas com chave nova. O modelo não recebe credenciais. Configuração privada de inferência: `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` e `LLM_TIMEOUT_SECONDS` (o smoke não lê chave; `BACKEND_URL` permite escolher endpoint).

[Contratos](../contracts/README.md) · [Hermes](hermes/README.md) · [LangGraph](langgraph/README.md). Hermes e LangGraph integram ao worker via RunBridge; avaliação comparativa oficial em ambiente congelado permanece pendente.
