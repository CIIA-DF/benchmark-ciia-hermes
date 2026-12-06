# Validação Q — bloco de qualidade do Backend (B1–B8) e resíduos da issue #28

Data: 05–06/12/2026. Worktree `team/backend`; resíduos em `task/backend-qualidade-residuos`, a partir de `cd472e8`. Issue [#28](https://github.com/CIIA-DF/benchmark-ciia-hermes/issues/28). Origem: [`services/backend/review.md`](../../services/backend/review.md), seções 2 e 9.

## Bloco B1–B8 (PRs #34–#41)

| Bloco | PR | O que mudou | Efeito no PR |
| --- | --- | --- | --- |
| B1 | #34 | `tests/backend/test_integrity_mutants.py`: testes dirigidos aos sobreviventes da amostra de mutação (filtros do efeito confirmado, contexto armazenado, escrita sem artefato, chamadas que diferem num só campo, limite de 1 MiB, `authorization`, `more_body`, `validate_artifact`); `result_integrity.py` e `artifact_integrity.py` a 100% de cobertura | Parte do `pytest` |
| B2 | #35 | Ciclo `storage` ↔ `migrate` removido (`services/backend/tables.py`); `import-linter` com contrato de camadas de `services.backend` | Barra em `scripts.dev check` |
| B3 | #36 | `pytest-cov` e `diff-cover`; `scripts.dev test-coverage` com `--cov-branch --cov-fail-under=94` no job `integration` | Total ≥ 94% barra; cobertura do diff (≥ 90%) é informativa até 18/12/2026 |
| B4 | #37 | `ruff` com `C901` (≤ 15) e `PLR0915` (≤ 60) só em `services/backend/`; `tests/backend/test_module_size.py` (`app.py` ≤ 827, `execution.py` ≤ 1.286, demais ≤ 400 linhas) | Barra |
| B5 | #38 | `timeout=30` no SQLite da fixture `engine` (fim do 503 por `database is locked`) e `pytest-randomly` | Parte do `pytest` |
| B6 | #39 | Node e dependências do portal no job `integration`, para o I3 (proxy do portal) rodar na CI | Barra |
| B7 | #40 | `mutmut` 3.10 sob demanda: `[tool.mutmut]`, `scripts.dev mutation`, procedimento no `review.md` | Fora do gate (custo de horas) |
| B8 | #41 | `mypy` informativo (14 erros) e `pip-audit` no job `quality` (0 vulnerabilidades) | `pip-audit` barra; `mypy` só informava |

## Resíduos da #28 feitos em 06/12/2026

### 1. Sobreviventes da mutação de `result_integrity.py`

A rodada parcial de 05/12 (63 mutantes, 7 arquivos de teste) deixou 6 sobreviventes: `x_validate_experiment_history__mutmut_8, 17, 38, 51, 52, 53`. Reexecutada em 06/12 no código de `cd472e8` e com `test_integrity_mutants.py` na seleção, a numeração se confirmou e o resultado foi:

| Mutante | Diff resumido | Situação em `cd472e8` | Teste que o mata |
| --- | --- | --- | --- |
| 8 | `where(logical_tool_calls.c.run_id == run_id)` → `where(None)` | Já morto pelos testes de B1 (o sobrevivente de 05/12 usava seleção sem `test_integrity_mutants.py`) | `test_physical_attempt_with_other_tool_does_not_match` e demais de B1 |
| 17 | remove `physical_tool_attempts.c.tool_call_id.is_not(None)` | Sobrevivia | `test_attempt_without_tool_call_id_is_not_a_recorded_call` |
| 38 | `set(bindings) \| set(physical) \| set(legacy)` → `set(bindings) & set(physical) \| set(legacy)` | Sobrevivia | `test_a_call_known_to_only_one_source_is_still_recorded` e `test_a_call_with_only_a_logical_binding_is_still_recorded` |
| 51, 52, 53 | mensagem "Chamadas declaradas incompatíveis com o histórico." com `XX…XX`, minúscula e maiúscula | Sobreviviam (nenhum teste conferia a mensagem) | `test_declared_calls_must_equal_the_recorded_history` (chamada inexistente, omitida e a mais) |

Mutante 8 foi reaplicado à mão para confirmar: com o diff aplicado, o teste citado falha; sem ele, passa. Para os demais, cada diff foi aplicado a `result_integrity.py` num script temporário (arquivo restaurado ao final; `git diff` só mostra as anotações de tipos) e o teste novo falhou no mutante e passou no código original.

A rodada completa de 06/12 mostrou mais sobreviventes além dos seis (a amostra de 05/12 não chegava lá); os que eram lacunas de teste também ganharam teste:

| Mutante | Diff resumido | Teste que o mata |
| --- | --- | --- |
| 69, 70, 71 | mensagem "Artefatos declarados incompatíveis com as chamadas." alterada | `test_persisted_artifacts_must_equal_the_artifacts_claimed_by_the_calls` (lista vazia, artefato a mais e artefato trocado) |
| 80 | remove `physical_tool_phases.c.artifact_id.is_not(None)` (fase de efeito sem artefato contaria como conclusão) | `test_effect_phase_without_artifact_does_not_complete_a_call` |
| 202 | `domain_completed = bool(confirmed_ids) or any(...)` → `bool(None) or any(...)` | `test_confirmed_effect_completes_a_call_without_http_status` |

### 2. Escore da mutação completa de `result_integrity.py`

Medida em 06/12/2026 com `mutmut` 3.10.0 num contêiner Linux (`ghcr.io/astral-sh/uv:python3.12-bookworm` sobre WSL2, Python 3.12.12, `fork`, `--max-children 6`, 3 GB, 8 CPUs, SQLite), sobre o código final desta entrega (testes novos e correções de tipos já copiados). `only_mutate` restrito a `services/backend/result_integrity.py` e seleção de testes aos 8 arquivos de integridade (a2, f5, f6, experiment_runs, p10_unobserved, p3_nul_text, compat, integrity_mutants), só na cópia `/work/pyproject.toml` do contêiner.

| Total | Mortos | Timeout | Sobreviventes | `no tests` | Escore (mortos + timeout) / total | Duração |
| ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 300 | 291 | 0 | 9 | 0 | **97,0%** (meta ≥ 85%) | 39 min 4 s |

Passagens anteriores no mesmo dia, para a trilha do trabalho: com os testes de B1 mais os cinco primeiros testes novos, 286 de 300 mortos (95,3%; 14 sobreviventes, dos quais 69–71, 80 e 202 viraram os testes da tabela acima e 293 e 297 são equivalentes novos trazidos pelos `cast`); a primeira rodada, interrompida em 78 de 292 mutantes no código de `cd472e8`, tinha 8 sobreviventes (17, 38, 51–53 e 69–71). O escore do módulo em `cd472e8` não foi medido por inteiro.

### 3. Mutantes equivalentes (justificados)

Os 9 sobreviventes não têm teste possível que os distinga do original. Diffs de `mutmut show` e motivo:

| Mutante | Diff | Motivo |
| --- | --- | --- |
| 78 | remove `physical_tool_attempts.c.run_id == run_id` do `where` da consulta de efeitos | `effect_ids` só é lido por `attempt_id` das tentativas do próprio `run_id` (`matching_physical`); linhas de outras execuções só criam chaves que ninguém consulta. O filtro é otimização, sem efeito observável |
| 82 | `.join(physical_tool_attempts, None)` no lugar de `.join(physical_tool_attempts, <igualdade de attempt_id>)` | O SQLAlchemy infere o `ON` pela chave estrangeira `physical_tool_phases.attempt_id` → `physical_tool_attempts.attempt_id`. Compilado em SQLite e PostgreSQL, o SQL só troca a ordem dos lados da igualdade |
| 84 | `.join(physical_tool_attempts)` sem condição | Mesmo caso do 82: SQL compilado idêntico ao do 82 |
| 119, 120, 121, 122 | texto do `ValueError("Stored run context differs")` vira `None`, `XX…XX`, minúsculas e maiúsculas | A exceção é capturada no `except (ValidationError, ValueError)` na linha seguinte e substituída pela falha fixa `500 invalid_response "Contexto armazenado inconsistente."`, que o teste já confere; o texto nunca chega a quem chama |
| 293, 297 | `cast(Mapping[str, Any], artifact)` e `cast(WriterTool, item.tool)` viram `cast(None, ...)` | `typing.cast` devolve o segundo argumento sem olhar o primeiro; só existe para o mypy. Nasceram das correções de tipos, sem criar ramos |

### 4. mypy de 14 para 0 erros e catraca

| Local | Código | Resolução (sem mudar comportamento) |
| --- | --- | --- |
| `experiments.py:112` (5 erros) | `operator` | `cast(int, ...)` nos dois lados da comparação do parâmetro `unobserved_tool_calls`; o valor já é validado como inteiro não negativo em `check_scope` (o registro anterior passou pela mesma regra ao ser gravado) |
| `artifact_integrity.py:32` e `:38` | `attr-defined` | `cast(WriteInput, ...)`: `registrar_pendencia` (`PendencyInput`) e `salvar_minuta` (`WriteInput`) usam esse modelo ou subclasse |
| `result_integrity.py:132` (2 erros) | `arg-type` | `cast(Mapping[str, Any], artifact)` e `cast(WriterTool, item.tool)` (alias novo em `artifact_integrity.py`; `item.tool in WRITERS` já foi checado antes); nenhum ramo novo |
| `auth.py:208` | `arg-type` | lista de identidades do `bootstrap` anotada como `list[tuple[str, str, Role]]` |
| `migrate.py:24` | `return-value` | `cast(str, head)`: o Alembic só devolve `None` sem revisões, e o repositório as tem |
| `storage.py:26` | `arg-type` | `make_engine` usa variável própria (`target`) em vez de reatribuir o parâmetro; o contexto de tipo do `or` fazia `os.getenv` inferir `str \| URL \| None` |
| `app.py:826` | `method-assign` | `# type: ignore[method-assign]` com justificativa na linha: `app.openapi = openapi` é o padrão documentado do FastAPI; `app.py` continua com 827 linhas |
| `contracts/execution.py:140` | `assignment` | `# type: ignore[assignment]` com justificativa na linha: `StoredResult` amplia o `Literal` de `error_code` de propósito (área compartilhada, contrato inalterado) |

`mypy` termina com `Success: no issues found in 17 source files`.

Catraca:

- `scripts/dev.py`: `report_mypy` virou `check_mypy`. `parse_mypy_error_count` extrai a contagem (`Success: no issues found` = 0, `Found N error(s) in ...`; qualquer outra saída é `None`). `mypy_verdict` falha acima de `MYPY_MAX_ERRORS` (**0**) ou com saída ilegível, e avisa para baixar a constante se a contagem cair abaixo dela. O `scripts.dev check` usa `check_mypy` e, como o job `quality` roda esse comando, o mypy passa a barrar no PR.
- `tests/backend/test_dev_mypy.py`: parser e veredito (saída sintética, sem rodar o mypy), `MYPY_MAX_ERRORS == 0`, e catraca de `# type: ignore` em `services/backend` e `contracts` (limite **2**, cada um com código entre colchetes e justificativa). Contra o furo apontado na revisão: um teste proíbe comentários `# mypy: ...` (como `ignore-errors`) em `services/backend` e `contracts`, outro exige `warn_unused_ignores = true` e proíbe `ignore_errors`, `disable_error_code` e `overrides` em `[tool.mypy]`. Com `warn_unused_ignores`, um dos 2 `ignore` que deixar de ser necessário vira erro.
- Evidência de que barra: com `TEMP_TYPE_ERROR: int = "nao e inteiro"` acrescentado a `services/backend/hashing.py`, `python -m scripts.dev check` passou por ruff, import-linter e `validate_repository`, e falhou no mypy com `mypy: 1 erros, acima do limite 0 (MYPY_MAX_ERRORS)` (código de saída 1; o `pytest` nem chegou a rodar). A alteração foi revertida.

## Comandos e resultados

Ambiente: Windows (Python 3.12.10, `uv` lock versionado) para os testes e o `check`; contêiner Linux para a mutação; PostgreSQL 17 (`pg17`, porta 55432, dados fictícios) só nas execuções marcadas.

| Verificação | Resultado |
| --- | --- |
| `.venv/Scripts/python.exe -m mypy` (antes) | 14 erros em 8 arquivos |
| `.venv/Scripts/python.exe -m mypy` (depois) | `Success: no issues found in 17 source files` |
| `uv run --locked python -m scripts.dev check` (ruff, format, import-linter, `validate_repository`, mypy em catraca, pytest completo em SQLite) | saída 0: import-linter 1 contrato mantido; `mypy: 0 erros (limite 0)`; **823 aprovados, 18 pulados** (PostgreSQL-only) em 16 min 20 s |
| `check` com `TEMP_TYPE_ERROR: int = "nao e inteiro"` temporário em `hashing.py` | saída 1 no passo do mypy (`mypy: 1 erros, acima do limite 0`); alteração revertida |
| `pytest tests/backend/test_integrity_mutants.py tests/backend/test_dev_mypy.py` (SQLite) | 42 aprovados |
| Os 8 arquivos de integridade da mutação em PostgreSQL 17 (`TEST_DATABASE_URL=postgresql+psycopg://…@localhost:55432/benchmark_test`) | 100 aprovados, 0 pulados (antes dos três últimos testes; a execução de cobertura abaixo inclui todos) |
| `TEST_DATABASE_URL=… uv run --locked python -m scripts.dev test-coverage` (PostgreSQL 17, `tests/backend` + `tests/integration`) | 1ª execução: cobertura 95,54% (meta 94%), 681 aprovados, 14 pulados e **1 falha** (`test_a5` instável, abaixo); 2ª execução: saída 0, **682 aprovados, 14 pulados** (os 14 pulados são o I3), cobertura **95,54%** |
| `mutmut run --max-children 6` no contêiner | 300 mutantes, 291 mortos, 9 sobreviventes equivalentes, escore 97,0% |
| Testes novos contra o mutante aplicado à mão (17, 38, 51, 52, 53, 69, 70, 71, 80, 202, 8) | falham com o mutante e passam sem ele |

Falha pré-existente observada: `tests/backend/test_a5.py::test_expiry_and_claim_across_apps_produce_one_terminal_event` é instável no PostgreSQL (corrida entre `snapshot` e `claim`; `queued` no lugar de `timed_out`). Falhou 1 de 3 execuções isoladas na árvore desta entrega e 1 de 6 na árvore pura de `cd472e8` (extraída com `git archive`), portanto não vem das mudanças desta entrega; não foi alterada nem pulada. Fica como acompanhamento para quem for dono dos testes de execução.

## Limitações

- A mutação roda num contêiner Linux (`ghcr.io/astral-sh/uv:python3.12-bookworm`, `fork`, 6 processos filhos, 3 GB), com SQLite e só os 8 arquivos de teste de integridade; não é CI e não roda no Windows em tempo útil. O escore vale para os operadores do `mutmut` 3.10 e para este conjunto de testes.
- A seleção de testes da mutação foi restrita no contêiner (`only_mutate` e `pytest_add_cli_args_test_selection` editados só em `/work/pyproject.toml`); o `pyproject.toml` do repositório continua cobrindo os cinco módulos e `tests/backend` inteiro. `artifact_integrity.py`, `http_boundary.py`, `auth.py` e `execution.py` não foram remedidos em 06/12.
- A complexidade de `validate_experiment_history` (CC 52 pelo `radon`) não foi tocada: refatorar está fora desta entrega.
- A suíte completa com PostgreSQL leva cerca de 25 a 36 minutos nesta máquina; o `check` em SQLite, 16 minutos. O job `integration` do CI é a evidência oficial dos caminhos exclusivos de PostgreSQL.

## Acompanhamentos

- **Complexidade:** os `# noqa: C901` de `create_app` (69) e `HTTPBoundary.__call__` (17) têm revisão até 05/01/2027; reduzi-los, sem novo `noqa`.
- **Cobertura do diff:** decidir até 18/12/2026 se `diff-cover` (≥ 90%) passa a bloquear o job `integration`.
- **Mutação fora da CI:** continua sob demanda; criar workflow agendado exige aprovação da coordenação, porque `scripts/validate_repository.py` limita o `ci.yml` aos jobs `quality`, `integration` e `portal`. Remedir os outros quatro módulos e registrar o escore de cada um.
- **Catracas:** baixar `MYPY_MAX_ERRORS` e o limite de `type: ignore` se algum for removido; remover os dois `ignore` exige mudança de contrato ou de uso do FastAPI.
- **Branch protection:** marcar os jobs como checks obrigatórios para `main` e `production` ([governança](github-governance.md)); sem isso o gate só avisa.

## Revisão por agente (review.md, seção 9)

Revisão de 06/12/2026 pelo agente revisor (A3.1), no PR #45 (`cf79c54` mais a rodada de correções abaixo), seguindo o roteiro da seção 9. Comandos rodados na worktree da tarefa, em Windows; PostgreSQL 17 no contêiner `pg17`.

| Critério | Estado | Evidência |
| --- | --- | --- |
| Testes | cumprido | `uv run --locked python -m scripts.dev check` (SQLite): saída 0, 852 aprovados, 18 pulados (os mesmos de antes, só PostgreSQL) |
| Cobertura (total ≥ 94%, nenhum módulo abaixo do atual) | cumprido | `TEST_DATABASE_URL=… scripts.dev test-coverage` (PostgreSQL 17): saída 0, 710 aprovados, 14 pulados, **95,54%**; `storage.py` 86% (linha de base 84%), `experiments.py` 89% |
| Mutação de `result_integrity.py` | cumprido (escore não remedido) | Mutantes 17, 38, 51, 70, 80 e 202 reaplicados à mão numa cópia: cada um é morto pelo teste citado na seção 1, e o 78 sobrevive, como declarado. O SQL compilado do 82/84 só inverte os lados do `ON` (SQLite e PostgreSQL). Equivalências da seção 3 conferidas no código. O escore de 97,0% vem da medição do autor; o revisor não refez a rodada completa |
| Complexidade e tamanho | cumprido | `ruff check .` sem erros (`C901` ≤ 15, `PLR0915` ≤ 60); `test_module_size.py` passa; `app.py` continua com 827 linhas e `execution.py` com 1.286; nenhuma função cresceu além de anotações e `cast` |
| Dependências | cumprido | `import-linter`: 1 contrato mantido, 0 quebrados |
| Lint e formatação, links, YAML | cumprido | `ruff check`, `ruff format --check` (340 arquivos) e `validate_repository` sem erros |
| Tipos (mypy em catraca) | cumprido | `python -m mypy`: `Success: no issues found in 17 source files`, também com `warn_unused_ignores`; `check` imprime `mypy: 0 erros (limite 0)`. `check_mypy` falha com saída ilegível (simulado: traceback com código 2 e saída vazia). Exatamente 2 `# type: ignore`, cada um com código e justificativa (`MAX_TYPE_IGNORES = 2`) |
| Gate burlado | nenhum sinal | O diff não acrescenta `noqa` (continuam os 2 datados), `skip`, `xfail` nem limite afrouxado; `--cov-fail-under=94` inalterado |

Também conferido, sem achado:
- Os `cast` não mudam comportamento.
- `item.tool in WRITERS` e `artifact` não nulo são garantidos antes da chamada.
- O parâmetro P10 chega a `check_revision` já validado por `check_scope`, nos dois lados.
- `make_engine` mantém a mesma semântica para `None`, `""` e objeto `URL`.

**Achado da rodada 1 (corrigido).** A catraca do mypy podia ser burlada sem nenhum `type: ignore`. Com `# mypy: ignore-errors` na primeira linha de `services/backend/hashing.py` e um erro de tipo real no mesmo arquivo, o mypy respondia `Success` e `test_dev_mypy.py` passava (reproduzido numa cópia). Correção:
- `warn_unused_ignores = true` em `[tool.mypy]`;
- `test_no_inline_mypy_configuration_comments`, que proíbe comentários `# mypy:` em `services/backend` e `contracts`;
- `test_mypy_configuration_does_not_silence_errors`, que proíbe `ignore_errors`, `disable_error_code` e `overrides` em `[tool.mypy]`.

Refeita a prova, o teste novo falha com a diretiva. Nit também corrigido: o comentário de `experiments.py` passou a dizer que o inteiro é validado em `check_scope`.

**Veredito:** aceito, após 1 rodada. Não verificado pelo revisor: a rodada completa de mutação (39 min em contêiner Linux) e a instabilidade de `test_a5` no PostgreSQL, que não se repetiu nas execuções da revisão.
