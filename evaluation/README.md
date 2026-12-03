# Metodologia e avaliação

Estado: framework completo da frente de avaliação implementado (`DEV-001` a `DEV-015`, congelamento metodológico, provisionador do conjunto cego reservado, runner pareado com controle `cold`/`warm`, Camada 2 duplo-cega, exportadores JSON/LaTeX e análise qualitativa de falhas); **nenhuma execução comparativa oficial com agentes reais nem resultado científico coletado ainda**.

## Mapa de artefatos (Tasks E1 a E8)

- **Protocolo e Congelamento (E4):** [protocolo](protocol.md), [manifesto de congelamento](freeze_manifest.json), [tarefas de desenvolvimento](tasks.json), [tarefas estendidas de escrita e SEI](tasks_extended.json), [gabaritos homologados](gabaritos.md) e provisionador sintético local [blind_set.py](blind_set.py).
- **Consumidor Canônico JSONL v2 (Bloco E / O):** [canonical_v2.py](canonical_v2.py) (validação de `export_version == "2"`, reconstrução por `observed.logical_calls` e `observed.physical_attempts` sem somar `legacy_tool_stages`, auditoria de recibos `observed.artifacts` e indicadores de retry/divergência via `--canonical-jsonl`).
- **Execução e Harness Pareado (E2 / E5):** [runner.py](runner.py) com pareamento contrabalanceado (`--batch-paired`), suporte a `RunBridge` (`run_with_result`), `InMemoryExperimentSink` (ADR 011), `catalog_version`, contagem `P10 unobserved_tool_calls`, `--check-final-freeze-readiness`, filtro `--difficulty`, repetições `--runs`, modos `--cache-mode` (`auto`/`cold`/`warm`), resiliência `--continue-on-error` e auditoria `--verify-freeze`.
- **Rubricas e Camada 2 Cega (E1 / E3 / E6):** [rubric_auto.py](rubric_auto.py) (25 avaliadores determinísticos cobrindo `DEV-001` a `DEV-020` e `BLIND-001` a `BLIND-005`, incluindo validação de escrita autorizada `allow_writes=True`), [rubric.py](rubric.py) (exportação de caderno cego `--export-blind-dir` e comparação Camada 1 vs Camada 2 `--compare-layer2`), [avaliação cega](blind_review.md) e [formulário de avaliação](formulario_avaliacao_cega.md).
- **Métricas e Publicação (E2 / E7):** [metrics.py](metrics.py) (Wilcoxon, teste t pareado, estratificação por dificuldade e `cache_mode`, perfis compostos ponderados, `--generate-report`, `--export-latex`, `--export-portal`) e [export_dashboard.py](export_dashboard.py).
- **Auditoria de Falhas e Humildade Epistêmica (E8):** [error_analysis.py](error_analysis.py) e [error_analysis.md](error_analysis.md).
- **Contratos e Guia:** [contrato de registro](../contracts/models.py) e [guia da equipe](../docs/03-equipes/metodologia.md). Rode `uv run --locked python -m scripts.dev check` para validar o exemplo e contratos. A demonstração técnica não é experimento com agentes.

## Validar o pipeline em simulação

O runner de linha de comando executa `simulation` por padrão; a função `run_paired_adapters` executa adaptadores em pareamento contrabalanceado quando disponíveis. No terminal, na raiz do repositório:

```sh
uv run --locked python -m evaluation.runner --adapter simulation --verify-freeze --runs 2 --cache-mode auto
uv run --locked python -m evaluation.metrics --generate-report --export-latex --export-portal
uv run --locked python -m evaluation.error_analysis
```

A simulação grava registros em `evaluation/results/`, sem chamar ferramentas ou agentes. Ela define `verified_success` e custos como desconhecidos; portanto, não produz taxa de sucesso ou custo científico. Use-a apenas para verificar a leitura do catálogo, a validação do contrato e a gravação/resumo de registros.

## Níveis de Dificuldade e Filtragem

As tarefas em `tasks.json` são categorizadas por nível de complexidade e tipo de operação:
- **Baixa (`baixa`)**: Extração direta de fato explícito no documento (`extracao_direta`).
- **Média (`media`)**: Busca vazia que exige reconhecimento formal de completude parcial (`busca_vazia`).
- **Alta (`alta`)**: Síntese cruzada entre múltiplas páginas e correlação factual (`sintese_cruzada`).

Para filtrar por dificuldade na execução:
```sh
uv run --locked python -m evaluation.runner --adapter simulation --difficulty baixa
uv run --locked python -m evaluation.runner --adapter simulation --difficulty media,alta
```

## Score Composto Ponderado e Perfis de Uso

Para acomodar diferentes necessidades governamentais, `evaluation.metrics` calcula scores compostos (0.000 a 1.000) baseados em 3 perfis padrão de ponderação:
1. **Triagem Operacional**: Prioriza baixa latência (30%) e baixo custo (20%), adequado para modelos leves/locais em rotinas repetitivas.
2. **Auditoria Jurídica**: Prioriza sucesso verificado (45%) e conformidade estrita com reconhecimento de parcialidade (25%).
3. **Balanceado**: Ponderação equilibrada para comparação global de frameworks.

Para gerar relatórios consolidados em JSON, Markdown e tabelas LaTeX:
```sh
uv run --locked python -m evaluation.metrics --generate-report --export-latex
```

## Consumo do bloco E e fluxo pareado v0.2/v0.3

A [exportação canônica v2](../docs/04-operacoes/exportacao-canonica.md) separa `declared`, `observed` e `evaluated`. O módulo [canonical_v2.py](canonical_v2.py) valida `export_version == "2"`, reconstrói chamadas a partir de `observed.logical_calls` e `observed.physical_attempts` (sem somar `legacy_tool_stages`), confere artefatos por `observed.artifacts` e calcula indicadores do Bloco O. Para execução pareada real via workers v0.2, siga [benchmark-pareado.md](../docs/04-operacoes/benchmark-pareado.md).

## Roteiro de Promoção para `frozen_final` (pós-Gate 1)

A promoção do [manifesto de congelamento](freeze_manifest.json) de `"frozen_pilot"` para `"frozen_final"` ocorre somente no **Gate 2**, após o fechamento do **Gate 1** na branch `main`.

1. **Pré-requisitos do Gate 1 na `main`:**
   - Merge do `PR #17` (`task/evaluation-pr-main`) concluído na `main` (onde o `PR #18` já foi incorporado em `ce0da32`), integração do RAG SEI ao backend homologada pela Frente B, paridade Hermes/LangGraph auditada pela Frente C e `uv run --locked python -m scripts.dev check` verde na `main`.
   - Árvore de trabalho limpa (`git status --short --branch` sem alterações pendentes nem arquivos não rastreados).

2. **Confirmação de corpus, orçamento e provedor (ADR 003):**
   - Confirmar com a Coordenação e Documentos/Backend a `corpus_version` definitiva (`synthetic-v1` ou nova versão imutável integrada às rotas `/tools`).
   - Confirmar os limites idênticos no servidor e workers conforme [benchmark-pareado.md](../docs/04-operacoes/benchmark-pareado.md): `RUN_MAX_TOOL_CALLS=8`, `RUN_TIMEOUT_SECONDS=120`, `max_tool_rounds=10`, `temperature=0.0`, `seed=42` e `5` repetições pareadas por tarefa.
   - Confirmar endpoint e modelos via OpenRouter ([ADR 003](../docs/05-decisoes/003-provedor-inferencia-openrouter.md)): `LLM_BASE_URL=https://openrouter.ai/api/v1`, `LLM_TIMEOUT_SECONDS=60`, `LLM_MODEL=openai/gpt-4o-mini` na Camada 1 (e competidores homologados na Camada 2, mantendo `anthropic/claude-sonnet-4.6` restrito às rodadas oficiais dentro do teto de `$25 USD`) e `LLM_API_KEY` configurada privadamente fora do Git.

3. **Auditoria de prontidão e snapshot pré-freeze:**
   ```sh
   uv run --locked python -m evaluation.runner --check-final-freeze-readiness
   uv run --locked python -m evaluation.runner --prepare-final-freeze data/freeze_candidate.json
   ```
   - Confirmar no JSON de prontidão: `evaluation_framework_100_percent_ready: true`, `ready_for_final_freeze_on_main: true`, `manifest_hashes_valid: true` e `llm_api_key_configured: true` no ambiente de coleta.
   - Conferir no snapshot (`data/freeze_candidate.json`, fora de `evaluation/results/` para não deixar artefatos antes da coleta): `candidate_status == "ready_for_coordination_signoff"`, `working_tree_dirty == false`, `code_commit`, `uv_lock_sha256`, `catalog_version`, `protocol_prompt_sha256`, `tasks_file_sha256` e `tasks_extended_file_sha256`.

4. **Promoção do manifesto e verificação final:**
   - Editar [freeze_manifest.json](freeze_manifest.json) atualizando `methodological_freeze.status` de `"frozen_pilot"` para `"frozen_final"`, `code_commit.frozen_commit` para o SHA exato da `main` pós-Gate 1 (`branch: "main"`), `corpus.corpus_version` e `experimental_parameters.model_endpoint` (sem segredos).
   - Atualizar a asserção de status em [test_runner.py](../tests/evaluation/test_runner.py) (que em modo piloto verifica `status == "frozen_pilot"`) e validar em diretório temporário para não gravar simulações em `evaluation/results/`:
   ```sh
   uv run --locked python -m evaluation.runner --verify-freeze --results-dir data/verify_freeze_tmp
   uv run --locked pytest tests/evaluation/ -q
   uv run --locked python -m scripts.dev check
   ```

5. **Aprovação formal pré-Gate 3:**
   - Registrar a assinatura/aprovação da coordenação (conforme [protocol.md](protocol.md) e [ADR 002](../docs/05-decisoes/002-atualizacao-manual-equipes.md)) antes de iniciar a coleta oficial pareada com workers reais (Gate 3) e a avaliação duplo-cega sobre `evaluation/test_set_secret/`.

Próxima etapa operacional: concluir o `PR #17` com o manifesto reconciliado em `origin/main`, fechar o Gate 1 entre as frentes e executar o roteiro acima para travar `frozen_final` no Gate 2 antes da coleta oficial (ADR 003).
