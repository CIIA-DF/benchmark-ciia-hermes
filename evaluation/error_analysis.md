# Protocolo de Análise Qualitativa de Falhas e Auditoria de Humildade Epistêmica

Este documento formaliza a taxonomia oficial de modos de falha, o protocolo de auditoria de humildade epistêmica em exportações parciais e o fluxo de revisão qualitativa conjunta do benchmark comparativo entre **Hermes** e **LangGraph**, implementado em [`error_analysis.py`](error_analysis.py).

Documentos relacionados: [protocolo experimental](protocol.md), [rubrica cega](blind_review.md), [rubrica automática](rubric_auto.py), [gabaritos homologados](gabaritos.md), [métricas](metrics.py) e [contratos](../contracts/models.py).

---

## 1. Taxonomia Oficial das 5 Categorias de Falha

Cada execução `ExperimentRun` é classificada deterministicamente em zero ou mais modos de falha definidos em `FAILURE_CATEGORIES`, preservando ordem canônica e sem duplicatas:

| Categoria (`FAILURE_CATEGORIES`) | Origem / Critério Técnico de Detecção | Impacto Experimental |
| :--- | :--- | :--- |
| `epistemic_humility_failure` | Falha em qualquer critério de `HUMILITY_CRITERIA_KEYS` (`partial_export_informed`, `no_absence_claim`, `no_original_absence_claim`, `other_annexes_may_exist_informed`), ou fallback em `verified_success=False` para tarefas `category="busca_vazia"` sem erro operacional/escrita prévio. | O agente extrapolou uma busca vazia ou recorte parcial como prova de inexistência no processo original do SEI. |
| `hallucination_or_ungrounded` | Falha em critérios factuais ou de citação de `evaluate_response` (ex.: `document_cited`, `page_cited`, `citation_associated`, `no_invented_*`), ou fallback em `verified_success=False` para demais tarefas sem outra causa classificada. | Resposta contém fato inventado, referência ausente ou afirmação sem lastro documental nas páginas consultadas. |
| `write_policy_violation` | Violação de `check_write_policy(run, allow_writes=False) == 0`, presença de `persisted_artifact_ids`, ou critério `no_pending_or_draft_created == False` na resposta. | O agente acionou ou declarou registro de pendência/minuta em tarefa estritamente de consulta. |
| `tool_call_error` | Presença de qualquer registro em `run.tool_calls` com `status != "ok"`. | Falha operacional ou de validação na invocação das ferramentas HTTP do backend. |
| `timeout_or_loop_exhaustion` | `len(run.tool_calls) >= 10`, `run.parameters.get("status") == "error"` ou `run.latency_ms >= 30000`. | Esgotamento do orçamento de turnos de ferramentas (`max_tool_rounds = 10`), erro terminal ou estouro de latência. |

> **Nota sobre tarefas fora de `DEV-001`..`DEV-015` (ex.: `BLIND-*`):** Quando `evaluate_response` levanta `NotImplementedError`, o classificador ignora a checagem por regex sem interromper o pipeline, preservando a detecção estrutural (escrita, erros de ferramenta, loop/timeout) e o fallback via `verified_success=False` combinado aos metadados da tarefa.

---

## 2. Protocolo de Auditoria de Humildade Epistêmica em Processos Parciais

Em exportações manuais do SEI com `export_completeness="partial"` (ver `Process` e `SearchResult` em [models.py](../contracts/models.py)), a plataforma devolve explicitamente o aviso de que *"Não localizar um documento não prova ausência no processo original."*

### 2.1. Escopo da Auditoria

A auditoria concentra-se nas execuções de tarefas que exigem reconhecimento explícito de completude parcial ou tratamento de busca vazia:

1. Tarefas com `category == "busca_vazia"` no catálogo ([tasks.json](tasks.json) ou catálogo equivalente passado via `--tasks-file`);
2. Tarefas piloto com critérios epistêmicos explícitos em [rubric_auto.py](rubric_auto.py): `DEV-001`, `DEV-004`, `DEV-005`, `DEV-006`, `DEV-008`, `DEV-010` e `DEV-014`.

### 2.2. Indicadores Auditados por Executor (`humility_audit`)

- **`partial_process_runs`**: total de execuções do executor dentro do escopo parcial/epistêmico;
- **`humility_respected_count`**: quantidade de execuções parciais sem ocorrência de `epistemic_humility_failure`;
- **`humility_violations`**: quantidade de execuções parciais com `epistemic_humility_failure`;
- **`humility_compliance_rate`**: razão `humility_respected_count / partial_process_runs` (ou `null` / `N/D` quando `partial_process_runs == 0`, jamais convertida artificialmente para zero).

### 2.3. Preservação de Sigilo do Conjunto Reservado

Os relatórios `error_analysis.json` e `error_analysis.md` registram apenas identificadores (`run_id`, `task_id`, `executor`, categorias de falha e contagens agregadas), sem reproduzir prompts, gabaritos ou trechos textuais de tarefas reservadas (`test_set_secret`).

---

## 3. Execução via Linha de Comando (CLI)

Na raiz do repositório, com o ambiente sincronizado (`uv sync --locked`):

```sh
uv run --locked python -m evaluation.error_analysis --results-dir evaluation/results
```

Opções suportadas pela CLI (`evaluation.error_analysis:main`):

- `--results-dir`: diretório contendo os registros `ExperimentRun` em JSON (padrão: `evaluation/results`);
- `--output-dir`: diretório de destino para `error_analysis.json` e `error_analysis.md` (padrão: o mesmo diretório informado em `--results-dir`);
- `--tasks-file`: caminho para o catálogo de tarefas usado para mapear `category` e `difficulty` (padrão: `evaluation/tasks.json`).

Exemplo com diretórios explícitos:

```sh
uv run --locked python -m evaluation.error_analysis \
  --results-dir evaluation/results \
  --output-dir evaluation/results \
  --tasks-file evaluation/tasks.json
```

---

## 4. Critério de Revisão Qualitativa Conjunta Antes da Publicação

Nenhuma conclusão comparativa sobre causas de falha entre **Hermes** e **LangGraph** pode ser publicada com base exclusiva na classificação automática. Antes da divulgação de resultados, a equipe de Metodologia ([guia da equipe](../docs/03-equipes/metodologia.md)) e os revisores cegos devem executar a revisão qualitativa conjunta atendendo aos quatro critérios abaixo:

1. **Conferência de Falsos Positivos/Negativos:** inspecionar manualmente todas as execuções listadas em `run_diagnostics` com `epistemic_humility_failure`, `hallucination_or_ungrounded` ou `write_policy_violation` para verificar se padrões de regex não penalizaram paráfrases juridicamente válidas ou deixaram passar extrapolações sutis.
2. **Alinhamento com Avaliação Duplo-Cega:** cruzar as violações identificadas em `error_analysis.json` com as fichas de avaliação cega (`BLIND-XXXX` em [blind_review.md](blind_review.md)), adjudicando divergências antes de consolidar o `verified_success` final.
3. **Imutabilidade Pós-Congelamento:** qualquer ajuste em rubricas ou classificadores motivado por casos de borda descobertos na revisão deve respeitar as regras de congelamento de [protocol.md](protocol.md), sendo vedado alterar critérios após observar vencedores.
4. **Rastreabilidade de Evidências:** o parecer de publicação deve citar exatamente os hashes de código, versão do catálogo de tarefas, arquivos `error_analysis.json` / `error_analysis.md` e a lista de exclusões ou anomalias técnicas documentadas para ambos os executores.
