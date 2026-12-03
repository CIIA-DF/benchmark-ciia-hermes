# LangGraph

Executor experimental por grafo de estados, comparável ao Hermes, sobre o backend v0.2.

## No benchmark

```sh
uv run --locked python -m agents.worker --executor langgraph --adapter agents.langgraph.bridge:adapter
```

[Passo a passo e condições comuns](../../docs/04-operacoes/benchmark-pareado.md). O prompt,
o catálogo de 6 ferramentas e os parâmetros do modelo são os mesmos do Hermes. Limite de
ferramentas e prazo são impostos pelo servidor. Falha ou limite estourado encerram o run
como `failed`, como no Hermes. O worker usa HTTPX assíncrono; o grafo é síncrono e passa
pela `RunBridge`.

## Fluxo

```mermaid
flowchart LR
    T["Run reservado"] --> M["ChatModel"]
    M -->|"pede ferramenta"| TN["ToolNode: catálogo comum"]
    TN --> TC["Cliente comum"] --> B["Backend"]
    B --> TN --> M
    M -->|"JSON inválido"| IC["devolve o erro"] --> M
    M -->|"resposta"| E(["Resultado + ExperimentRun"])
    M -->|"limite local"| L["encerra"]
```

Erros corrigíveis (`validation_error`, `not_found`, `idempotency_conflict`) voltam ao
modelo. Recusas definitivas (credencial, reserva, orçamento) encerram a execução. As
chamadas são executadas em sequência. `recursion_limit` acompanha o teto de chamadas.

## Níveis de uso, fora da comparação

`LangGraphAdapter` aceita `assisted` (uma ferramenta e síntese), `chained` (padrão e único
usado no benchmark) e `resumable` (checkpoint SQLite por `run_id`, via
`open_persistent_checkpointer`). Fora do worker, `ExecutionLimits` define tetos locais e
a falha gera um `ExperimentRun` com `status=error`.

Na retomada, a pausa não consome prazo, contadores não são zerados e chamadas
interrompidas recebem aviso antes da nova instrução. Não há comando para retomar: use
`continue_run`. Checkpoints guardam conteúdo documental; use somente dados sintéticos.
`LANGGRAPH_CHECKPOINT_PATH` muda o arquivo.

## Pendências

Validação com modelo real e congelamento da condição experimental.
