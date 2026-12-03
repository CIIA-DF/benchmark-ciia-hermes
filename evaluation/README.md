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

Próxima etapa operacional: integrar os adaptadores finais (`Hermes` e `LangGraph`) na branch `main` para executar o congelamento definitivo e a coleta pareada oficial.

## Consumo do bloco E — 02/11/2026

A [exportação canônica v2](../docs/04-operacoes/exportacao-canonica.md) separa declarado, observado e avaliado. Conferir `export_version` antes de consumir; não interpretar fases/ledger legado como tentativas físicas. `verified_success`/`evaluator` permanecem nulos até existir fonte independente. A revisão conjunta do consumidor continua pendente; esta entrega não coleta resultado científico.

Próxima entrega: tarefas finais reservadas fora do Git aprovadas pelo especialista de domínio e congelamento pré-coleta.
