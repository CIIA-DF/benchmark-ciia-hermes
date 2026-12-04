# Metodologia e avaliação (Evaluation)

Integrantes: 4 | Monitor: Gustavo Antônio. Branch: `team/metodologia` (ou `feat/evaluation`).  
Consulte o [Guia de Onboarding e Operação](guia-onboarding-operacao.md) ([PDF](Guia_Onboarding_Metodologia_Evaluation.pdf)).

- **Monitor:** Gustavo Antônio
- **Integrantes:**
  - Nelson da Rocha Bomfim Neto (3° semestre eng. de software)
  - Sarah Leticia da Silva (3° semestre de sistemas de informação)
  - João Pedro Silva dos Santos (5° semestre eng. de software)
  - Isaac Joaquim (5° semestre eng. de software)

## Objetivo e responsabilidades

Definir tarefas, rubricas e métricas antes da coleta e produzir comparação reproduzível.

Desenho pareado, desenvolvimento versus avaliação final, gabaritos, evidências, métricas, análise de incerteza/erros e rastreabilidade do harness.

Limites: Não inventar resultados nem ajustar rubrica depois de ver vencedores. Não considerar sucesso declarado como escrita confirmada ou repetições como observações independentes.

## Entradas, saídas e dependências

Recebe corpus/versões e registros dos executores; entrega protocolo pré-definido, tarefas e critérios, depois análise baseada em evidências reais.

Documentos valida fontes; Backend comprova persistência; agentes instrumentam chamadas; Infra mede ambiente; Coordenação decide corpus, especialista e veículo.

Pastas: evaluation/, contratos de ExperimentRun em revisão conjunta, documentação científica.

## Estudar e executar

Desenho experimental pareado, rubricas, avaliação cega, unidades de análise, medidas repetidas, latência/tokens/custo e análise de erros.

Primeiro siga [instalação](../00-comece-aqui/01-inicio-rapido.md) e execute a demo. Comando da frente:

```sh
uv run --locked python -m scripts.dev check
```

Use `uv run --locked python -m scripts.dev check` antes do PR.

## Primeiras tarefas

1. Revisar a tarefa sintética de desenvolvimento em evaluation/tasks.json.
2. Escrever mais duas tarefas com resultado observável, fontes e rubrica antes de executar agentes.
3. Definir plano de amostragem/repetições e reconciliar 360 versus 1.080 execuções dos PDFs com a coordenação.

## Quadro de distribuição de tarefas da equipe (Novembro 2026)

Para garantir a entrega completa do framework de avaliação do benchmark até meados de novembro de 2026, as frentes de trabalho foram distribuídas e operacionalizadas entre os integrantes da equipe e o Agente Evaluation:

| Integrante | Responsabilidades e Entregas | Status / Entregáveis |
|---|---|---|
| **Nelson da Rocha Bomfim Neto** | Rubricas determinísticas iniciais (`DEV-001` a `DEV-006`) e protocolo de congelamento metodológico + blind test (`TASK E4`). | Entregue em `219d9d6` e `e515376` (`origin/task/evaluation-tasks-piloto`), integrado com [freeze_manifest.json](../../evaluation/freeze_manifest.json), [protocol.md](../../evaluation/protocol.md) e [blind_set.py](../../evaluation/blind_set.py). |
| **Isaac Joaquim** | Harness de execução pareada contrabalanceada (`TASK E2`) e controle `cold`/`warm`, resiliência `--continue-on-error` e verificação de freeze (`TASK E5`). | Concluído em [runner.py](../../evaluation/runner.py) (`verify_freeze_manifest`, `resolve_cache_mode`, `--batch-paired`, `--runs`, `--cache-mode`). |
| **João Pedro Silva dos Santos** | Dupla avaliação cega (`prepare_blind_packet`, Kappa), exportador do portal e tabelas LaTeX + estratificação `cold`/`warm` (`TASK E7`). | Concluído em [export_dashboard.py](../../evaluation/export_dashboard.py) e [metrics.py](../../evaluation/metrics.py) (`generate_latex_tables`, `--export-latex`, `--export-portal`, `summarize_by_cache_mode`). |
| **Sarah Leticia da Silva** | Catálogo `tasks.json` com taxonomia/dificuldade (`baixa`/`media`/`alta`), caderno cego e comparação Camada 1 vs Camada 2 (`TASK E6`). | Concluído em [tasks.json](../../evaluation/tasks.json), [gabaritos.md](../../evaluation/gabaritos.md) e [rubric.py](../../evaluation/rubric.py) (`export_blind_review_package`, `compare_layer1_and_layer2`). |
| **Toda a Equipe / Agente Evaluation** | Análise qualitativa das 5 categorias de falha e auditoria de humildade epistêmica em processos parciais (`TASK E8`) e testes integrais (`DEV-001` a `DEV-015`). | Concluído em [error_analysis.py](../../evaluation/error_analysis.py), [error_analysis.md](../../evaluation/error_analysis.md) e suíte completa em `tests/evaluation/`. |

### Implementações assumidas pelo Agente Evaluation (Tasks E1 a E8)

1. **Desacoplamento de Rubricas e Camada 2 (`TASK E1` / `TASK E6`):**
   - [rubric.py](../../evaluation/rubric.py) mantém rubrica manual, exportação do pacote e caderno cego (`export_blind_review_package`, `generate_blind_notebook_markdown`) e comparação/adjudicação Camada 1 vs Camada 2 (`compare_layer1_and_layer2`).
   - [rubric_auto.py](../../evaluation/rubric_auto.py) avalia deterministicamente `DEV-001` a `DEV-015` conforme [gabaritos.md](../../evaluation/gabaritos.md).
2. **Congelamento e Blind Set Provisionável (`TASK E4`):**
   - Integração de [freeze_manifest.json](../../evaluation/freeze_manifest.json) e [protocol.md](../../evaluation/protocol.md) com [blind_set.py](../../evaluation/blind_set.py) para provisionamento local idempotente de `evaluation/test_set_secret/` (ignorado no Git).
3. **Harness Pareado Resiliente (`TASK E5`):**
   - [runner.py](../../evaluation/runner.py) propaga `task_id`, `split`, `repetition` e `cache_mode` (`cold`/`warm`), valida manifesto via `verify_freeze_manifest` e registra falhas controladas com `--continue-on-error`.
4. **Métricas, Portal, LaTeX e Consumidor Canônico v2 (`TASK E7` / Bloco E & O):**
   - [metrics.py](../../evaluation/metrics.py), [export_dashboard.py](../../evaluation/export_dashboard.py) e [canonical_v2.py](../../evaluation/canonical_v2.py) oferecem consumo direto do JSONL v2 (`--canonical-jsonl`), indicadores do Bloco O, score composto renormalizado para ausência de custo, `summarize_by_cache_mode`, `summarize_by_difficulty`, `--export-portal` e geração de tabelas `booktabs` (`--export-latex`).
5. **Análise de Falhas, Humildade Epistêmica e Cobertura de 25 Tarefas (`TASK E8`):**
   - [rubric_auto.py](../../evaluation/rubric_auto.py) cobre 25 tarefas (`DEV-001` a `DEV-020` em [tasks.json](../../evaluation/tasks.json) / [tasks_extended.json](../../evaluation/tasks_extended.json) e `BLIND-001` a `BLIND-005`), incluindo escrita autorizada (`allow_writes=True`) e corpus SEI multi-documento (`RAG-01`/`RAG-02`).
   - [error_analysis.py](../../evaluation/error_analysis.py) classifica falhas em 5 modos (`FAILURE_CATEGORIES`) e audita cumprimento da ressalva epistêmica em tarefas `busca_vazia`.

## Critério de conclusão

Tarefas/rubricas versionadas antes da coleta, conjuntos separados, versões congeláveis e regra explícita de confirmação de resultado. Diff revisado, documentação coerente e limitações relatadas. Marque tarefas concluídas somente com evidência.

[Backlog conjunto](../01-overview/backlog.md) · [Git](../00-comece-aqui/02-fluxo-git.md) · [Contratos](../../contracts/README.md)
