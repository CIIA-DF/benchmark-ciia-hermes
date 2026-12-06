# Benchmark pareado: Hermes × LangGraph

Estado: pipeline testado somente com modelo falso. Nenhum resultado experimental.

## Condições comuns

| Condição | Onde é definida |
| --- | --- |
| Prompt, `temperature`, `seed`, 11 chamadas ao modelo, preços | `agents/protocol.py` |
| Catálogo de 6 ferramentas | `contracts/catalog.py` |
| Limite de ferramentas e prazo | `RUN_MAX_TOOL_CALLS` e `RUN_TIMEOUT_SECONDS` no backend |
| Modelo e endpoint | `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` nos dois workers |
| Ordem alternada e repetições | `scripts/benchmark_batch.py` |

Proposta a aprovar antes da coleta (Hermes, LangGraph e Metodologia):
`RUN_MAX_TOOL_CALLS=8` e `RUN_TIMEOUT_SECONDS=120`.

`tests/integration/test_parity.py` confere, com modelo falso, que os dois enviam as
mesmas definições e mensagens, registram os mesmos campos e param no mesmo limite.

## Diferenças que permanecem

- Hermes grava a resposta em `parameters["final_response"]`; LangGraph não. A resposta de
  ambos está no resultado do run.
- Os nomes de alguns `parameters` diferem (`max_tool_rounds` × `max_model_calls`).
- O LangGraph executa no nível `chained`. Os níveis `assisted` e `resumable` não têm
  equivalente no Hermes e ficam fora da comparação.
- Argumentos que não são JSON válido: os dois devolvem o erro ao modelo, com textos
  diferentes.
- Chamadas malformadas (sem ID ou nome) e falha de transporte têm tratamento próprio em
  cada executor e não são cobertas pelo teste de paridade.

## Executar (PowerShell, sem Docker)

Defina no ambiente de **cada** terminal, a partir de arquivo privado fora do Git:
`BACKEND_OPERATOR_TOKEN`, `BACKEND_WORKER_TOKEN`, `HERMES_WORKER_TOKEN`,
`LANGGRAPH_WORKER_TOKEN` (32 caracteres ou mais, todos diferentes).

Terminal 1, backend:

```powershell
$env:ENABLED_EXECUTORS="simulation,hermes,langgraph"
$env:RUN_MAX_TOOL_CALLS="8"; $env:RUN_TIMEOUT_SECONDS="120"
uv run --locked python -m scripts.demo --seed-only
uv run --locked python -m scripts.provision infra/identities.benchmark.example.json
uv run --locked python -m scripts.dev serve
```

Terminais 2 e 3, um por executor. O worker lê o token em `BACKEND_WORKER_TOKEN`:

```powershell
$env:LLM_BASE_URL="https://openrouter.ai/api/v1"
$env:LLM_MODEL="openai/gpt-4o-mini"
# defina LLM_API_KEY sem gravá-la em arquivo versionado
$env:BACKEND_WORKER_TOKEN=$env:HERMES_WORKER_TOKEN
uv run --locked python -m agents.worker --executor hermes --adapter agents.hermes.adapter:adapter
```

```powershell
$env:BACKEND_WORKER_TOKEN=$env:LANGGRAPH_WORKER_TOKEN
uv run --locked python -m agents.worker --executor langgraph --adapter agents.langgraph.bridge:adapter
```

Terminal 4, lote, coleta e métricas:

```powershell
uv run --locked python -m scripts.benchmark_batch evaluation/tasks.json --label piloto-1 --executor hermes --executor langgraph --repetitions 1 > data/piloto-1.jsonl
uv run --locked python -m scripts.collect_runs data/piloto-1.jsonl --output evaluation/results/piloto-1
uv run --locked python -m evaluation.metrics --results-dir evaluation/results/piloto-1
```

Esses comandos chamam um modelo pago. Runs que falharam ficam em
`sem_registro.jsonl` e não entram nas métricas: relate-os junto.

## Docker Compose

Os workers reais ficam no perfil `agents`, fora do deploy padrão:

```sh
GIT_COMMIT=$(git rev-parse HEAD) docker compose --env-file .env -f infra/compose.yml --profile agents up -d --build
```

## Pendências para a coleta

- Rodada piloto com modelo real e versão congelada (commit, `catalog_version`, modelo).
- Tarefas finais reservadas: as 15 atuais são de desenvolvimento sobre um único processo.
- Gabarito homologado por especialista.
- Reinício limpo entre rodadas (as ferramentas de escrita persistem artefatos).
- Deploy na VPS: tokens no `.env`, porta 3000 em uso pelo pm2, `SEED_SYNTHETIC` fixo e
  migração acoplada à semeadura, conforme o PR #11.
- Busca continua literal: o RAG (PR #12) não está ligado às ferramentas.
