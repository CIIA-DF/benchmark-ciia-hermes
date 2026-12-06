# Roadmap de conclusão do benchmark por área

> [!NOTE]
> Diagnóstico consolidado em **02/12/2026** sobre o estado real de `origin/main` (`7818bb1`, após PR #15) e das branches ativas (`team/backend`, `task/langgraph-grafo`, `team/evaluation`). Meta planejada do projeto: **10/12/2026**. Os dados abaixo não incluem resultados comparativos experimentais, pois a coleta pareada ainda não foi iniciada.

> [!NOTE]
> **Atualização do Backend & Tools em 06/12/2026** (`team/backend` em `52a64ef`). Só a frente do Backend foi atualizada. As demais frentes, o cronograma e os marcos das outras áreas continuam como na data-base de 02/12/2026. O [PR #11](https://github.com/CIIA-DF/benchmark-ciia-hermes/pull/11) (03/12) e o PR #30 (04/12) já estão na `main`. O PR #42 (`team/backend` → `main`) foi mesclado em 06/12/2026 às 02:24 (merge `bbd9fbd`, por gus-ant): levou a camada H (PostgreSQL 17 testado pela CI), as ferramentas do corpus (#23) e a qualidade B1–B8. As entregas do bloco A (PRs #43, #44 e #45) estão na `team/backend`, ainda fora da `main`. Detalhes no [Anexo A](#anexo-a--atualização-do-backend--tools-06122026).

## Visão executiva: o que já existe e o que falta

O repositório já possui a base de ingestão e RAG SEI (`PR #12`), o adaptador `Hermes` (`PR #13`), o framework piloto de `Evaluation` (`PR #14` e `PR #15`) e a stack de `CI/CD` e `Portal` (`PR #9` e `PR #10`). Contudo, **o benchmark ainda não pode rodar a coleta comparativa final na `main`** por quatro bloqueios estruturais:

1. **Backend na `main`; falta homologar os workers reais:** o Backend v0.2/v0.3 entrou na `main` pelos PRs #11 e #30 (03 e 04/12) e o PR #42 (H em PostgreSQL 17, corpus e gates) foi mesclado em 06/12/2026 (`bbd9fbd`). Isso inclui as 6 ferramentas com escrita idempotente, persistência de `ExperimentRun`, fila `/runs`, `scripts.benchmark_batch`, `scripts.export_chat` (JSONL v2) e `agents/compat.py` (`RunBridge`). Falta a homologação E2E de Hermes e LangGraph via OpenRouter (#22).
2. **LangGraph ainda não foi integrado nem testado no repositório principal:** existe implementação em `origin/task/langgraph-grafo`, porém sem PR aberto para `main` e sem suíte em `tests/langgraph/`.
3. **Entregas recentes de `Evaluation` ainda estão fora da `main`:** consumidor canônico v2 (`canonical_v2.py`), conjunto cego (`blind_set.py`), manifesto de congelamento (`freeze_manifest.json`) e análise de erros (`error_analysis.py`) estão em trabalho local na `team/evaluation`.
4. **Coleta real, avaliação cega e operação em produção não foram executadas:** faltam o congelamento pré-coleta, as rodadas pareadas `Hermes × LangGraph` contra endpoint LLM real (ADR 003), a dupla avaliação cega e a validação completa na VPS Hostinger.

---

## Gráfico de maturidade por frente (35 marcos mapeados)

As contagens abaixo representam **5 marcos operacionais por frente** (35 no total), detalhados na tabela e nas seções seguintes, classificando cada entrega entre **Na `main`**, **Pronto em branch/PR** e **Pendente de execução ou integração**.

```mermaid
xychart-beta
    title "Marcos por frente: na main vs. branch/PR vs. pendente (02/12/2026)"
    x-axis ["Documentos", "Backend", "Hermes", "LangGraph", "Evaluation", "Infra/Portal", "Coordenação"]
    y-axis "Marcos (de 5 por frente)" 0 --> 5
    bar [3, 4, 4, 0, 2, 3, 1]
    line [3, 4, 4, 3, 4, 4, 1]
```

> [!TIP]
> **Leitura do gráfico:** as **barras** mostram quantos dos 5 marcos já estão integrados na `main`; a **linha** mostra o total já construído quando somamos o código pronto em branches/PRs (`team/backend`, `task/langgraph-grafo`, `team/evaluation`). A distância entre a linha e o teto `5` indica o trabalho que ainda precisa ser implementado ou executado.

| Frente | Na `main` | Pronto em branch/PR | Pendente (execução/integração) | Principal bloqueio atual |
| --- | :---: | :---: | :---: | --- |
| **Documentos / RAG** | 3 | 0 | 2 | Unificar RAG SEI com Backend e validar 10 consultas |
| **Backend & Tools** (06/12) | 4 (`PR #11`, `PR #30`, `PR #42`) | 0 | 1 | Homologar os workers reais via OpenRouter (#22) |
| **Hermes** | 4 | 0 | 1 | Homologação E2E com worker v0.2 e confirmação oficial do runtime |
| **LangGraph** | 0 | 3 (`task/langgraph-grafo`) | 2 | Criar `tests/langgraph/`, paridade de catálogo e PR para `main` |
| **Evaluation** | 2 | 2 (`team/evaluation` local) | 1 | PR final, coleta pareada real, avaliação cega e estatística |
| **Infra & Portal** | 3 | 1 (`team/backend` Compose) | 1 | Configurar segredos/VPS Hostinger, backups e resultados reais |
| **Coordenação** | 1 | 0 | 4 | Revisão dos PRs, freeze formal, aprovação `production` e artigo |

---

## Caminho crítico e dependências entre áreas

O diagrama a seguir mostra a ordem obrigatória de desbloqueio: sem o Backend v0.2/v0.3 e os dois adaptadores homologados na `main`, o congelamento metodológico e a coleta pareada não podem começar.

```mermaid
flowchart TD
    A["1. Backend na main (PRs #11, #30 e #42, feito); falta homologar os workers (#22)"] --> B["2. Unificação RAG SEI + Tools no Backend"]
    A --> C["3. Homologação E2E Hermes (RunBridge + Worker)"]
    A --> D["4. PR e Testes LangGraph (paridade 6 tools)"]
    B --> E["5. Freeze Metodológico (uv.lock, corpus, catalog_version, prompts)"]
    C --> E
    D --> E
    F["Infra: Compose + VPS Hostinger + PostgreSQL 17 + Backups"] --> E
    E --> G["6. Coleta Pareada Hermes vs LangGraph (Camada 1: Cold/Warm)"]
    G --> H["7. Exportação JSONL v2 + Rubrica Auto + Avaliação Cega (Kappa)"]
    H --> I["8. Análise Estatística (Wilcoxon/t) + Portal + Relatório Final"]
```

---

## Fluxo de integração Git até a produção

Pela [ADR 002](../05-decisoes/002-atualizacao-manual-equipes.md) e pelo [fluxo Git obrigatório](../00-comece-aqui/02-fluxo-git.md), nenhuma equipe faz push direto na `main` ou `production`. Todas incorporam `origin/main` manualmente com merge antes de abrir PR.

```mermaid
flowchart LR
    T1["team/backend (#11, #30 e #42 mesclados; bloco A pendente)"] -->|"Merge origin/main + CI"| M["main (7818bb1 em 02/12; #42 em bbd9fbd)"]
    T2["task/langgraph-grafo (sem PR)"] -->|"PR com tests/langgraph/"| M
    T3["team/evaluation (local ahead)"] -->|"PR canonical_v2 + freeze"| M
    T4["team/documentos (PR #12 merged)"] -->|"Ajustes de integração RAG"| M
    T5["team/hermes (PR #13 merged)"] -->|"Ajustes pós-PR #11"| M
    M -->|"PR aprovado pela Coordenação"| P["production"]
    P -->|"Deploy autorizado (CD VPS)"| V["VPS Hostinger"]
```

---

## Planejamento detalhado por área do projeto

### 1. Documentos / RAG (`team/documentos`)

- **Já concluído:**
  - Pipeline sintético paginado em `pipelines/documents/` com chunking determinístico (140 caracteres, sobreposição 20) e ingestão transacional.
  - Pipeline de ingestão, parser SEI, indexação e busca híbrida integrado na `main` em `pipelines/RAG-main/` via `PR #12` (`task/documentos-parser-sei`).
- **O que falta fazer:**
  1. Conectar a ingestão/recuperação de `pipelines/RAG-main/` com o schema e as rotas de ferramentas do Backend (`services/backend/`), definindo claramente se a busca híbrida/vetorial será exposta pelo Backend sem quebrar os contratos em [contracts/README.md](../../contracts/README.md).
  2. Higienizar e validar o acervo de processos de teste (conformidade LGPD, manifesto de hashes SHA-256 e completude `complete`/`partial`/`unknown`), gerando nova `corpus_version` imutável para a coleta.
  3. Validar conjuntamente com a Metodologia 10 consultas de referência comprovando retorno exato de `document_id`, `page` e offsets.
- **Critério de aceite:** corpus congelado com hash estável, sem dados sensíveis, e recuperação auditável via API do Backend.

---

### 2. Backend & Tools (`team/backend` — PRs #11, #30 e #42 na `main`)

> [!NOTE]
> Atualização de 06/12/2026 (`team/backend` em `52a64ef`). O PR #42 foi mesclado em 06/12/2026 às 02:24 (merge `bbd9fbd`, por gus-ant). Os PRs #43, #44 e #45 (bloco A) estão na `team/backend` e ainda não estão na `main`.

- **Já concluído:**
  - **Na `main` (PR #11, 03/12, e PR #30, 04/12):** API v0.2/v0.3 com as 6 ferramentas (`consultar_processo`, `buscar_documentos`, `ler_documento`, `consultar_requisitos`, `registrar_pendencia`, `salvar_minuta`) incluindo escrita com idempotência por `(run_id, ferramenta, idempotency_key)`. Migrações Alembic 0001–0012, autenticação de operador/worker, fila `/runs` com lease/heartbeat, streaming SSE, `scripts.benchmark_batch`, exportação canônica JSONL v2 (`scripts.export_chat`), `agents/compat.py` (`RunBridge`), registro P10 (`unobserved_tool_calls`) e importador RAG (ADR 012).
  - **Na `main` (PR #42, 06/12):** camada H com PostgreSQL 17 testado pela CI (upgrade com dados, 0011 em JSON, trava real no A7, restauração com hash); ferramentas do corpus (#23: `scripts/corpus_manifest.py`, `scripts/verify_reference_queries.py` e [corpus-referencia.md](../04-operacoes/corpus-referencia.md)); qualidade B1–B8 (PRs #34 a #41).
  - **Na `team/backend`, fora da `main` (bloco A):**
    - **A1, PR #43:** descrições das tools e dos argumentos (Task 2.7). O `catalog_version()` mudou de `f419b756…` para `f987313ce465f6b4eeefc18c85490d58f750a2bd3d633a7d28a65d461d71f8d7`. O fallback `TOOL_DEFINITIONS` do Hermes foi alinhado ao catálogo, com teste.
    - **A2, PR #44:** indicadores do bloco O (#27, fechada), em [indicadores.md](../04-operacoes/indicadores.md), com `scripts/indicators.py` (JSONL v2), testes e análise sintética.
    - **A3, PR #45:** resíduos de qualidade (#28, fechada), em [validacao-q.md](../04-operacoes/validacao-q.md). Mutação de `result_integrity.py` em 291 de 300 (97,0%) e mypy de 14 erros para 0, como gate em catraca.
- **O que falta fazer:**
  1. Abrir o PR `team/backend` → `main` com o bloco A (#43, #44 e #45). A abertura não implica merge.
  2. Homologar ponta a ponta os workers reais de Hermes e LangGraph via OpenRouter, na fase 4, depois da consolidação (#22).
  3. Com a infraestrutura: restauração na VPS e cadeia Compose/Nginx (#21).
  4. Com Documentos e Metodologia: importar a exportação real do SEI e validar as 10 consultas de referência (#23).
  5. Aceite da Metodologia sobre os indicadores (#27) e sobre o P10 (#24).
  6. Revisões das outras equipes: ADR 012 (#20), P10 (#24), P3 e P4 (#25).
  7. Acompanhamento da qualidade (#47): `noqa` de complexidade até 05/01/2027, decisão da cobertura do diff em 18/12/2026 e teste `test_a5` instável em PostgreSQL.
- **Critério de aceite:** `PR #11` na `main` (feito em 03/12), migrações Alembic validadas em PostgreSQL 17 (feito pela CI no PR #42) e rodada piloto registrada no banco sem erro de contrato (pendente, #22).

---

### 3. Hermes (`team/hermes` — PR #13 integrado)

- **Já concluído (na `main`):**
  - `HermesAdapter` com loop ReAct OpenAI-compatible, tabela de custos da ADR 003, injeção estrita de `ToolContext`, catálogo completo de 6 ferramentas, fábrica `agents.hermes.adapter:adapter` compatível com `RunBridge`, tratamento de `ToolCallError`, contagem P10 e testes unitários em `tests/hermes/`.
- **O que falta fazer:**
  1. Confirmar com a Coordenação o runtime/pacote oficial definitivo do Hermes (ou formalizar em ADR a adoção do adaptador experimental OpenAI-compatible atual para a rodada).
  2. Após o merge do `PR #11` (`team/backend`), executar teste fim a fim real usando `uv run --locked python -m agents.worker --executor hermes --adapter agents.hermes.adapter:adapter` contra o Backend com PostgreSQL e LLM via OpenRouter.
  3. Garantir alinhamento do `catalog_version()` com `contracts.catalog` do Backend e registrar o hash de `SYSTEM_PROMPT` no congelamento metodológico.
- **Critério de aceite:** cumprimento integral do checklist de homologação operacional (consulta com citação de página, busca vazia sem alucinação, escrita idempotente, parada por `budget_exceeded` e persistência de `ExperimentRun`).

---

### 4. LangGraph (`team/langgraph` / `task/langgraph-grafo`)

- **Já concluído (fora da `main`, na branch `origin/task/langgraph-grafo`):**
  - Estrutura do grafo com `StateGraph` (`agents/langgraph/graph.py`), `LangGraphAdapter` (`adapter.py`), `bridge.py`, `model.py` e `persistence.py`.
- **O que falta fazer:**
  1. Atualizar `team/langgraph` / `task/langgraph-grafo` sobre a `main` após a entrada do `PR #11` (`team/backend`).
  2. Garantir paridade estrita com o Hermes: usar exatamente o mesmo catálogo de 6 ferramentas (`contracts.catalog.openai_tools()`), mesmo modelo/temperatura/seed (ADR 003), tratamento de `ToolCallError`, contagem P10 (`unobserved_tool_calls`) e `RunBridge`.
  3. Criar a suíte de testes unitários e de integração em `tests/langgraph/` (atualmente ausente na branch) cobrindo fluxo normal, erro corrigível, erro definitivo e limite de recursão.
  4. Abrir PR para a `main`, aprovar `scripts.dev check` e homologar o worker `agents.worker --executor langgraph`.
- **Critério de aceite:** PR integrado na `main` com testes passando e execução pareada equivalente ao Hermes sem roteiro fixo pré-resolvido.

---

### 5. Evaluation / Metodologia (`team/evaluation`)

- **Já concluído (na `main`):**
  - Catálogo inicial `DEV-001`..`DEV-015` em [evaluation/tasks.json](../../evaluation/tasks.json), gabaritos, runner base, métricas (`TUA`, `CTCE`, `SR`), rubricas e documentação de avaliação cega.
- **Já implementado localmente na `team/evaluation` (aguardando PR):**
  - Consumidor JSONL v2 (`canonical_v2.py`), provisionamento do conjunto secreto (`blind_set.py` com `BLIND-001`..`BLIND-005`), manifesto de freeze (`freeze_manifest.json`), análise de 5 categorias de falha e humildade epistêmica (`error_analysis.py`), `tasks_extended.json` (`DEV-016`..`DEV-020`) e testes correspondentes.
- **O que falta fazer:**
  1. Após a entrada do `PR #11` (`team/backend`) e atualização do `uv.lock`, regenerar os hashes do `freeze_manifest.json` e abrir o PR final da `team/evaluation` para a `main`.
  2. Congelar formalmente versões (`frozen_final`): commit, `uv.lock`, `catalog_version`, `corpus_version`, `requirements_version`, prompts SHA-256, modelo/endpoint (ADR 003) e orçamento (`RUN_MAX_TOOL_CALLS`).
  3. Executar a bateria pareada contrabalanceada (`scripts.benchmark_batch --executor hermes --executor langgraph --repetitions 5`, separando rodadas `cold` e `warm`).
  4. Executar conferência independente de artefatos no banco, dupla avaliação cega de textos (calculando concordância Kappa), testes pareados (Wilcoxon / teste t) e exportação para o Portal e artigo científico.
- **Critério de aceite:** relatório estatístico reproduzível com dados reais verificados, zero discrepância não documentada entre sucesso declarado e verificado, e tabelas LaTeX/JSON exportadas.

---

### 6. Infraestrutura & Portal (`team/infra` e `portal/`)

- **Já concluído (na `main`):**
  - Workflows de `CI` (`quality`, `integration` com PostgreSQL 17, `portal`) e `CD` (`build-and-push` para GHCR e `deploy-vps`), `infra/compose.yml` e aplicação Next.js em `portal/`.
  - Correção do Compose para deploy na VPS e exclusão de `RAG-main` no build Docker já preparada no commit `9cc7ddb` da `team/backend`.
- **O que falta fazer:**
  1. Integrar na `main` os ajustes de infraestrutura/Compose do `PR #11` (`team/backend`).
  2. Configurar na VPS Hostinger os segredos de runtime (`.env`, `POSTGRES_PASSWORD`, `LLM_API_KEY`, tokens de operador/workers, `VPS_HOST`, `VPS_SSH_KEY`, `VPS_USER`) fora do Git.
  3. Validar `docker compose up -d --build --wait`, migrações Alembic, backup/restauração ([backup-restore.md](../04-operacoes/backup-restore.md)) e procedimento de limpeza limpa entre rodadas experimentais.
  4. Atualizar a exibição de resultados no Portal (`portal/`) somente após a Metodologia publicar os agregados reais verificados.
- **Critério de aceite:** stack saudável na VPS via workflow autorizado de `production`, persistência comprovada após reinício e Portal exibindo apenas dados reais auditados.

---

### 7. Coordenação e Governança

- **O que falta fazer:**
  1. Organizar a janela de merges na `main` na ordem correta: `PR #11` (`team/backend`) → `task/langgraph-grafo` (`team/langgraph`) → `team/evaluation` (complementos + `freeze_manifest.json`).
  2. Validar `CODEOWNERS`, rulesets de proteção de branch e revisores obrigatórios ([github-governance.md](../04-operacoes/github-governance.md)).
  3. Formalizar as decisões pendentes: runtime oficial do Hermes, modelo/orçamento definitivo na OpenRouter (ADR 003), tamanho final do conjunto reservado e aprovação do PR `main → production`.
  4. Coordenar a revisão final do artigo/relatório experimental antes do marco de **10/12/2026**.

---

## Fluxo operacional da coleta final (ponta a ponta)

Quando todas as frentes estiverem integradas na `main`, a execução experimental seguirá esta sequência única para garantir paridade entre **Hermes** e **LangGraph**:

```mermaid
sequenceDiagram
    participant Op as Operador / Batch
    participant API as Backend FastAPI + Postgres
    participant WH as Worker Hermes (RunBridge)
    participant WL as Worker LangGraph (RunBridge)
    participant LLM as OpenRouter (ADR 003)
    participant Eval as Evaluation (canonical_v2)

    Op->>API: POST /runs (scripts.benchmark_batch, ordem contrabalançada)
    par Execução Hermes
        WH->>API: POST /runs/claim (executor=hermes)
        WH->>LLM: /chat/completions + 6 tools canônicas
        WH->>API: POST /tools/* (X-Run-Token, X-Tool-Call-Id)
        WH->>API: POST /runs/{id}/result + /experiments
    and Execução LangGraph
        WL->>API: POST /runs/claim (executor=langgraph)
        WL->>LLM: /chat/completions + 6 tools canônicas
        WL->>API: POST /tools/* (X-Run-Token, X-Tool-Call-Id)
        WL->>API: POST /runs/{id}/result + /experiments
    end
    Op->>API: scripts.export_chat --kind benchmark (JSONL v2)
    API-->>Eval: Registros declared + observed + artifacts
    Eval->>Eval: rubric_auto + error_analysis + avaliação cega + Wilcoxon/t
```

---

## Anexo A — Atualização do Backend & Tools (06/12/2026)

Atualiza só a frente Backend & Tools, com base em `team/backend` (`52a64ef`). As demais áreas e o cronograma seguem como na data-base de 02/12/2026.

### Pontos de integração do Backend com as outras frentes

| Frente | Ponto de contato |
| --- | --- |
| Evaluation | O PR #42 mudou o `uv.lock`, e o `freeze_manifest.json` (PR #17) fixa o hash antigo. O `catalog_version()` também mudou no PR #43, de `f419b756…` para `f987313ce465f6b4eeefc18c85490d58f750a2bd3d633a7d28a65d461d71f8d7`, e o manifesto precisa ser regenerado pela Evaluation depois que o bloco A chegar à `main`. |
| Hermes e LangGraph | O fallback `TOOL_DEFINITIONS` do Hermes foi alinhado ao catálogo no PR #43. A homologação E2E (#22) é conjunta: o Backend conduz e confere o banco; cada equipe dá o aceite. |
| Metodologia | Os 7 indicadores de [indicadores.md](../04-operacoes/indicadores.md) pedem aceite das definições (#27) e a decisão de levar o P10 para `declared` (#24). |
| Documentos | Exportação higienizada e decisão entre corpus sintético e SEI real antes do freeze (#23); revisão da ADR 012 (#20). |
| Infra e Portal | Restauração na VPS e cadeia Compose/Nginx (#21); revisão de P3 e P4 (#25). |

---

## Referências

- [Estado do projeto e evidências](project-status.md)
- [Backlog de tarefas por área](backlog.md)
- [Fluxo Git obrigatório](../00-comece-aqui/02-fluxo-git.md)
- [Contratos v0.1](../../contracts/README.md)
- [Decisão 002 — incorporação manual](../../docs/05-decisoes/002-atualizacao-manual-equipes.md)
- [Decisão 003 — provedor OpenRouter e duas camadas](../../docs/05-decisoes/003-provedor-inferencia-openrouter.md)
