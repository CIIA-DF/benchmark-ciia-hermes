# LangGraph

Executor experimental para comparar níveis de apoio de IA em tarefas
administrativas de consulta ao SEI. O escopo é somente leitura: consultar
metadados do processo, buscar trechos e ler documentos. Consulta a requisitos,
registro de pendências e salvamento de minutas continuam fora do agente porque
essas operações ainda não estão implementadas no backend.

## Níveis executáveis

Os níveis usam a mesma tarefa, corpus, ferramentas e orçamento comparável entre
executores.

| Nível | Comportamento | Limite padrão |
| --- | --- | --- |
| `assisted` | Uma consulta ao backend; o modelo sintetiza o resultado. | 1 chamada de ferramenta; até 2 chamadas ao modelo. |
| `chained` | O modelo escolhe e encadeia operações de leitura durante uma tarefa. | Até 8 chamadas de ferramenta e 10 ao modelo. |
| `resumable` | O ciclo encadeado retoma mensagens, contadores, métricas e orçamento pela mesma execução. | Até 8 chamadas de ferramenta e 10 ao modelo; checkpointer obrigatório. |

Todos aceitam `ExecutionLimits` para reduzir os tetos e ajustar a duração total.
O limite de duração é cooperativo entre etapas do grafo; timeout dos clientes de
modelo e backend também precisa ser configurado para limitar chamadas em curso.
Um pedido paralelo maior que o saldo executa só as primeiras chamadas e responde
às demais com aviso de limite. No nível 1, a síntese após a consulta é feita sem
oferecer ferramentas. O teto de 10 chamadas ao modelo segue a ADR 003.

Falhas HTTP das ferramentas (por exemplo, documento inexistente) voltam ao modelo
como `error`, para que ele corrija a chamada; o registro marca `status=error`.
Argumentos que não são JSON válido também voltam ao modelo, consomem o orçamento
de chamadas ao modelo e não entram em `tool_calls`, pois nada chegou ao backend.

## Executar uma tarefa

Pré-requisitos: banco populado, API em outro terminal
(`uv run --locked python -m scripts.dev serve`) e as variáveis `LLM_BASE_URL`,
`LLM_MODEL` e `LLM_API_KEY` no ambiente (o comando não lê `.env`). A ADR 003, na
branch `team/evaluation`, define o OpenRouter (`https://openrouter.ai/api/v1`) e
`openai/gpt-4o-mini` para a comparação entre orquestradores.

```sh
uv run --locked python -m agents.langgraph.run --task-id DEV-001 --level chained
```

`agents.langgraph.model.build_chat_model` usa `temperature=0`, `seed=42` e nenhuma
nova tentativa automática. O comando imprime a resposta e o `ExperimentRun`;
`code_commit` recebe o sufixo `-dirty` quando há alterações não commitadas.

## Checkpoint e retomada

`agents.langgraph.persistence.open_persistent_checkpointer()` abre o saver SQLite
por padrão em `data/langgraph-checkpoints.sqlite`; `LANGGRAPH_CHECKPOINT_PATH`
permite mudar o caminho. O serializer usa allowlist restrita. O mesmo
`ToolContext.run_id` define o `thread_id`; uma nova execução usa um UUID novo.

```python
from agents.langgraph.persistence import open_persistent_checkpointer
from agents.langgraph.adapter import LangGraphAdapter

with open_persistent_checkpointer() as checkpointer:
    adapter = LangGraphAdapter(..., level="resumable", checkpointer=checkpointer)
    result = adapter.run_with_result(task, context)
    # Após uma interrupção ou nova etapa da mesma tarefa:
    resumed = adapter.continue_run(follow_up_task, context)
```

Na retomada, o prazo é o tempo de execução ainda não consumido (a pausa não
conta); contadores de chamadas não são zerados. Chamadas interrompidas recebem
uma resposta de aviso antes da nova instrução. Se o processo caiu antes de gravar
o registro, a retomada parte do checkpoint e grava a primeira revisão; tokens e
chamadas do trecho interrompido que não chegaram ao checkpoint se perdem. O
comando `run` não retoma execuções: use `continue_run`.

Checkpoints guardam mensagens e resultados das ferramentas, que podem conter
texto documental. Até haver controles de acesso e retenção apropriados, use
somente os dados sintéticos de desenvolvimento. SQLite local é adequado para
teste e execução leve, não para múltiplos workers concorrentes.

## Adaptador e registros

`LangGraphAdapter` implementa `AgentAdapter`; recebe um ChatModel configurado
por injeção, usa `ToolClient` para o backend e persiste o contrato
`ExperimentRun` via `ExperimentRunClient`. O ID do endpoint usado na metodologia
é um rótulo derivado da URL, como no Hermes, sem expor URL ou chave. Execuções
que falham preservam tokens e chamadas já observados.

O adaptador registra limites, status, latência, contagem de tokens quando o
modelo os reporta e metadados de chamadas sem guardar seus argumentos ou
respostas. Conteúdo final é devolvido ao harness e não armazenado no registro.
`agent_declared_success` significa apenas que o fluxo terminou com resposta;
`verified_success` permanece nulo até avaliação independente. Repetições da
mesma execução geram revisões sequenciais do registro.

## Fluxo

```mermaid
flowchart LR
    T["Tarefa + ToolContext"] --> S["Estado / orçamento"]
    S --> M["ChatModel"]
    M -->|"tool call dentro do limite"| TN["ToolNode de leitura"]
    TN --> TC["ToolClient"] --> B["Backend / API"]
    B --> TN --> M
    M -->|"resposta ou orçamento esgotado"| E(["Resultado + ExperimentRun"])
    S -. "nível resumable" .-> CP[("SQLite checkpointer por run_id")]
```

Smoke HTTP (não executa modelo):
`uv run --locked python -m agents.smoke --adapter langgraph`.

## Pendências antes da coleta

- Validação com modelo real: até aqui, só modelos falsos.
- Catálogo: o LangGraph expõe 3 ferramentas; o Hermes, em `team/hermes`, expõe 6.
- Prompt de sistema difere do Hermes, que exige leitura integral e citação de página.
- Integração com o backend v0.2 (`team/backend`): interface de agentes diferente.

O histórico de execuções fica disponível em
`/experiments/{run_id}` e `/experiments/{run_id}/revisions`.
