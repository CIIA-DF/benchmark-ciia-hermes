# Integração compartilhada dos agentes

Backend oferece [AgentAdapter e clientes HTTP](interface.py),
[catálogo público](../contracts/catalog.py) e [worker](worker.py).
[smoke.py](smoke.py) testa apenas comunicação HTTP com backend populado.
O worker carrega uma fábrica local explicitamente fornecida pela equipe:

```powershell
uv run --locked python -m agents.worker --executor simulation
```

Para Hermes/LangGraph, seguir o [handoff](../docs/04-operacoes/integracao-agentes.md).
O adaptador Hermes existe (fábrica `agents.hermes.adapter:adapter` para o worker; [Hermes](hermes/README.md)
inclui integração experimental com endpoint OpenAI-compatible e executa o loop ReAct experimental),
mas a homologação com LLM real continua pendente. O simulador é identificado como tal e não chama LLM.
Smoke e dublês de teste validam HTTP/protocolo, não inferência.

O cliente injeta o contexto autenticado, limita o catálogo (allowlist de ferramentas), usa timeout explícito,
propaga erros HTTP e não repete escritas com chave nova. Modelo não recebe credenciais. Configuração privada
de inferência: LLM_BASE_URL, LLM_MODEL, LLM_API_KEY e LLM_TIMEOUT_SECONDS; o smoke não lê chave.
Antes do smoke: execute demo e deixe serve rodando em outro terminal; BACKEND_URL escolhe o endpoint
e BACKEND_OPERATOR_TOKEN/BACKEND_WORKER_TOKEN autenticam as chamadas:

```sh
uv run --locked python -m agents.smoke --adapter hermes
uv run --locked python -m agents.smoke --adapter langgraph
```

[Contratos](../contracts/README.md) · [Hermes](hermes/README.md) · [LangGraph](langgraph/README.md).
