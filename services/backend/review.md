# Review de métricas de qualidade — Backend & Tools

Branch `team/backend`, HEAD `438a4d7`, medição em 03/12/2026 num container Linux (4 CPUs, Python 3.12.3, SQLite temporário por teste).
Escopo: código de produção em `services/backend/` (16 módulos, 3.920 linhas) e testes em `tests/backend/` e `tests/integration/` (354 funções de teste, 11.393 linhas).

Motivação: a ideia de trocar a revisão manual linha a linha por um ecossistema de testes e métricas objetivas (cobertura, mutação, regressão, E2E, complexidade ciclomática e grafo de dependências). Este review mede cada uma no backend atual, compara com referências da literatura e propõe metas e ferramentas. Nenhuma ferramenta nova foi adicionada ao `pyproject.toml` ou ao `uv.lock`; as medições usaram `uv run --with` e `uvx`, sem alterar o lock (ver [Como reproduzir](#como-reproduzir)).

## Resumo

| Métrica | Valor medido | Referência / meta sugerida | Situação |
| --- | --- | --- | --- |
| Testes backend + integração | 570 aprovados, 14 pulados, 0 falhas (105 s com 4 workers) | Suíte verde em todo PR | ✅ |
| Cobertura de linhas + ramos (`services/backend`) | **94%** (1.509 statements, 63 sem execução; 430 ramos, 46 parciais) | Google: 60% aceitável, 75% recomendável, 90% exemplar | ✅ exemplar, mas sem gate na CI |
| Escore de mutação (amostra de 3 módulos, 109 mutantes) | **83%** (90 mortos, 19 sobreviventes) | Sem limite universal; acompanhar tendência e revisar sobreviventes | ⚠️ lacunas reais em `result_integrity.py` |
| Complexidade ciclomática média | **4,9** (A) em 116 blocos | McCabe/NIST: ≤ 10 por função, até 15 com justificativa | ✅ média |
| Funções com CC > 10 | **10** (1 em F = 52; 9 em C = 11–20) | 0 acima de 15 sem justificativa registrada | ⚠️ 6 acima de 15 |
| Ciclos de dependência entre módulos | **1** (`storage` ↔ `migrate`, por import tardio) | 0 (Princípio das Dependências Acíclicas) | ⚠️ |
| Regressão | Testes `*_r*`, `test_p*` e marcos `a*/f*/t*` amarrados a validações em `docs/04-operacoes/` | Todo defeito corrigido ganha teste que falhava antes | ✅ prática presente |
| E2E | `scripts.dev demo` (CI), `test_roundtrip` (ASGI), `test_i3` (proxy Node, **pulado** aqui) | Poucos E2E, estáveis, rodando na CI | ⚠️ I3 depende de `npm ci` do portal |
| Gates automáticos na CI | ruff, format, links/YAML, pytest | Cobertura, complexidade e camadas também como gate ([seção 9](#9-quality-gate-proposto)) | ⚠️ só a suíte e o lint barram hoje |

## 1. Cobertura de testes

Comando: `pytest tests/backend tests/integration -n 4 --cov=services/backend --cov-branch`.

| Módulo | Stmts | Miss | Ramos | Parciais | Cobertura | Linhas sem execução |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `app.py` | 274 | 17 | 44 | 5 | 93% | 144-146, 174-176, 197-199, 258-259, 592-595, 630-631, 767, 776 |
| `artifact_integrity.py` | 21 | 0 | 4 | 0 | 100% | — |
| `auth.py` | 106 | 9 | 36 | 6 | 89% | 43, 47-50, 128, 131, 169, 181, 229-230 |
| `corpus.py` | 79 | 0 | 36 | 0 | 100% | — |
| `errors.py` | 9 | 0 | 0 | 0 | 100% | — |
| `execution.py` | 497 | 9 | 152 | 10 | 97% | 95, 104, 116, 322, 594, 611, 819, 933, 1024 |
| `experiments.py` | 114 | 9 | 42 | 9 | **88%** | 66, 118, 137, 162, 182, 189, 197, 199, 212 |
| `hashing.py` | 4 | 0 | 0 | 0 | 100% | — |
| `http_boundary.py` | 62 | 1 | 22 | 2 | 96% | 69 |
| `migrate.py` | 34 | 1 | 10 | 1 | 95% | 31 |
| `result_integrity.py` | 60 | 4 | 26 | 2 | 93% | 79-81, 121 |
| `schema.py` | 19 | 0 | 0 | 0 | 100% | — |
| `storage.py` | 47 | 5 | 22 | 6 | **84%** | 60, 87, 96, 98, 138 |
| `streaming.py` | 20 | 2 | 0 | 0 | 90% | 30-32 |
| `tools.py` | 117 | 5 | 28 | 3 | 94% | 57, 97, 100-101, 154 |
| `tracking.py` | 46 | 1 | 8 | 2 | 94% | 50 |
| **Total** | **1.509** | **63** | **430** | **46** | **94%** | |

Leitura:

- O número global está na faixa "exemplar" do guia do Google (Arguelles, Ivanković e Bender, 2020). A literatura alerta que cobertura alta não prova testes eficazes (Inozemtseva e Holmes, 2014; Fowler, 2012): ela aponta código **não exercitado**, não código **bem verificado**. Por isso o item 2 (mutação) importa mais que subir de 94% para 98%.
- As linhas sem execução concentram-se em caminhos de erro: `experiments.py` (rejeições de revisão), `storage.py` (`ingest` e configuração de engine), `auth.py` (falhas de autenticação/provisionamento) e `result_integrity.py` 79-81 e 121 (contexto armazenado inconsistente; escrita sem artefato). São justamente as guardas de integridade que o PRD exige — vale testá-las.
- A cobertura foi medida em SQLite. Os 14 testes pulados são todos de `tests/integration/test_i3.py` (proxy do portal), que exigem `portal/node_modules`. A [suíte de 21/11](../../docs/04-operacoes/validacao-suite-2026-11-21.md) registra 14 falhas de isolamento no PostgreSQL compartilhado; elas não aparecem nesta medição.

**Meta sugerida:** cobertura de ramos ≥ 90% no total e ≥ 85% por módulo, imposta com `--cov-fail-under=90` no job `integration`; e, principalmente, cobertura de diff ≥ 90% nas linhas alteradas de cada PR (Ivanković et al., 2019, mostram que a cobertura do *diff* é a que mais influencia a revisão).

## 2. Testes de mutação

Uma amostra foi rodada com um mutador próprio (operadores relacionais `==/!=`, `</>=`, `in/not in`, `is/is not`; `and/or`; remoção de `not`; `True/False`; inteiro `n → n+1`). Cada mutante rodou em cópias isoladas do repositório com `pytest -x` sobre os testes que exercitam o módulo:

| Módulo | Testes usados | Mutantes | Mortos | Sobreviventes | Escore |
| --- | --- | ---: | ---: | ---: | ---: |
| `artifact_integrity.py` | a2, f5, f6, experiment_runs, p10, p3_nul_text, compat | 14 | 13 | 1 | 93% |
| `result_integrity.py` | idem | 65 | 51 | 14 | **78%** |
| `http_boundary.py` | a0, a13 | 30 | 26 (3 por timeout) | 4 | 87% |
| **Total** | | **109** | **90** | **19** | **83%** |

Sobreviventes mais relevantes (cada um é um teste que falta ou uma condição redundante):

- `result_integrity.py:63, 66, 67` — trocar `==` por `!=` nos filtros SQL de `physical_tool_phases`/`physical_tool_attempts` (junção por `attempt_id`, `run_id`, fase `effect_confirmed`) não quebra nenhum teste. Falta um caso com **outra execução ou outra fase** no mesmo banco, que mostraria que o filtro isola o `run_id`.
- `result_integrity.py:78, 81` e `121` — a validação do contexto armazenado e a escrita sem artefato não são exercitadas (o mesmo trecho aparece sem cobertura no item 1). O código HTTP (`500`, `422`) pode mudar sem detecção.
- `result_integrity.py:93-106, 129` — as condições que casam chamadas de ferramenta por `tool`, `args_sha256`, `http_status == 200` e `input_sha256` admitem `and → or` sem falha. Faltam históricos com **duas chamadas parecidas que diferem num só campo**.
- `http_boundary.py:12` — `MAX_BODY_BYTES = 1024 * 1024` pode virar `1025 * 1024`: não há teste no **limite exato** (1 MiB aceito, 1 MiB + 1 byte rejeitado). `http_boundary.py:26` (`"authorization" in headers`) e `:75` (`more_body` padrão) também sobrevivem.
- `artifact_integrity.py:23` — `stored is None or expected_tool not in {...}` aceita `and`: falta o caso "artefato existe, ferramenta inesperada".

Leitura: escores de mutação são comparáveis só dentro do mesmo conjunto de operadores; a prática recomendada (Petrović e Ivanković, 2018; Papadakis et al., 2019) é **revisar os sobreviventes no diff do PR**, não perseguir 100%. Mutantes correlacionam-se com defeitos reais (Just et al., 2014), o que torna os sobreviventes acima candidatos concretos a testes novos. `validate_experiment_history` é ao mesmo tempo a função mais complexa do backend (CC 52) e a de pior escore — o ponto de maior risco desta revisão.

**Meta sugerida:** rodar mutação (por exemplo `mutmut` ou `cosmic-ray`) semanalmente ou sob demanda nos módulos de integridade, autorização e execução; escore ≥ 85% nesses módulos e nenhum sobrevivente novo sem justificativa nas linhas alteradas pelo PR. Não colocar como gate de todo push: o custo é alto (aqui, ~20 s por mutante).

### Resultado medido de `result_integrity.py` (06/12/2026)

Mutação completa do módulo com `mutmut` 3.10.0, num contêiner Linux (`ghcr.io/astral-sh/uv:python3.12-bookworm`, WSL2, Python 3.12.12, `fork`, `--max-children 6`, 3 GB, 8 CPUs, SQLite), a partir de `cd472e8` com os testes novos e as correções de tipos desta entrega. Só `result_integrity.py` em `only_mutate`, e os 8 arquivos de teste de integridade (a2, f5, f6, experiment_runs, p10_unobserved, p3_nul_text, compat, integrity_mutants) como seleção; essas duas chaves foram editadas apenas na cópia do contêiner.

| Total | Mortos | Timeout | Sobreviventes | `no tests` | Escore (mortos + timeout) / total | Duração |
| ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 300 | 291 | 0 | 9 | 0 | **97,0%** (meta ≥ 85%) | 39 min (inclui os testes limpos e as estatísticas) |

Os 9 sobreviventes são equivalentes (não há teste possível que os distinga do código original); o diff e o motivo de cada um estão em [validação Q](../../docs/04-operacoes/validacao-q.md): `x_validate_experiment_history__mutmut_78, 82, 84` (filtro e `ON` redundantes no SQL do efeito confirmado), `119–122` (texto de um `ValueError` capturado e descartado) e `293, 297` (`cast(None, ...)`, identidade em tempo de execução). Antes desta entrega, a rodada de 05/12 (63 mutantes, 7 arquivos) tinha 6 sobreviventes (`8, 17, 38, 51, 52, 53`); em `cd472e8`, com `test_integrity_mutants.py` na seleção, o 8 já estava morto e os outros cinco, mais `69–71`, `80` e `202`, sobreviviam e agora têm teste em `tests/backend/test_integrity_mutants.py`. O escore do módulo em `cd472e8` não foi medido por inteiro (a rodada foi interrompida em 78 de 292 mutantes, com 8 sobreviventes até ali). `artifact_integrity.py`, `http_boundary.py`, `auth.py` e `execution.py` não foram remedidos; os escores da tabela acima (amostra de 05/12 com mutador próprio) valem para eles.

Comandos (no contêiner, em `/work`, cópia da worktree sem `.venv`, `.git` e `portal`):

```bash
uv sync --locked
uv run mutmut run --max-children 6
uv run mutmut results            # sobreviventes
uv run mutmut show services.backend.result_integrity.x_validate_experiment_history__mutmut_78
```

### Como rodar (05/12/2026)

Ferramenta: `mutmut` 3.10.0 (grupo `dev`; configuração em `[tool.mutmut]` no `pyproject.toml`, restrita a `result_integrity.py`, `artifact_integrity.py`, `http_boundary.py`, `auth.py` e `execution.py`, com `tests/backend` como seleção de testes).

```bash
uv run --locked python -m scripts.dev mutation        # mutmut run + resumo (mutmut results)
uv run --locked mutmut run "services.backend.result_integrity*"   # filtra por nome de mutante (ver nota abaixo)
uv run --locked mutmut show <nome-do-mutante>          # diff do sobrevivente
```

- **Duração (estimativa):** a configuração gera 3 858 mutantes nos cinco módulos. Medido no Windows desta máquina, com 7 arquivos de teste e `spawn`: cerca de 7 mutantes por minuto (63 em ~9 min), o que projeta cerca de 9 horas para tudo; a suíte `tests/backend` completa levou mais de 9 minutos só para chegar a 25%, então o ciclo com `tests/backend` inteiro é bem mais lento. Os valores acima são estimativas, não uma execução completa. Em Linux/WSL (`fork`) tende a ser menor. Rode por módulo, fora do horário de trabalho. **Medido em 06/12/2026 em Linux (`fork`, 6 filhos, 3 GB):** `result_integrity.py` sozinho gera 300 mutantes e levou 39 min (0,19 mutante/s, incluindo a fase de testes limpos), com 8 arquivos de teste; no Windows, `spawn` é bem mais lento, então rode a mutação num contêiner Linux.
- **Rodada parcial de 05/12/2026 (histórico):** interrompida após 63 de 3 858 mutantes, só de `validate_experiment_history`, com 7 arquivos de teste: 57 mortos, 6 sobreviventes (`8, 17, 38, 51, 52, 53`). Superada pela medição completa de 06/12 acima, restrita a `result_integrity.py` (300 mutantes, 97,0%).
- **Plataforma:** o `mutmut` 3.10 usa `fork` em Linux/macOS e cai para `spawn` (um processo novo por mutante, mais lento) no Windows; a configuração é a mesma. Os módulos mutados ficam em `mutants/` (ignorado pelo Git e pelo `validate_repository`).
- **Filtro por módulo:** na rodada de 05/12 o filtro por nome não reduziu a geração (os 3 858 mutantes dos cinco módulos foram gerados); se restringe a execução não foi confirmado, porque a rodada foi interrompida. Para um módulo só, reduza `only_mutate` localmente.
- **Como ler:** `mutmut results` lista os sobreviventes (`survived`) e também os ainda não checados (`not checked`), então o resumo é longo numa rodada parcial; `mutmut show <nome>` mostra o diff aplicado. `killed` é bom; `timeout` conta como morto; `no tests` indica linha sem teste que a exercite. Para cada sobrevivente, decida entre (a) teste faltando, (b) mutante equivalente (justificar no PR) ou (c) condição redundante (simplificar o código).
- **Regra:** sobrevivente em `result_integrity.py` ganha um teste que o mata, no padrão do B1 (`tests/backend/test_integrity_mutants.py`). Nos demais módulos, justificar ou cobrir os sobreviventes das linhas alteradas pelo PR; meta de escore ≥ 85% (seção acima).
- **Agendamento:** não há workflow agendado. Criá-lo exige aprovação da coordenação, porque `scripts/validate_repository.py` limita o `ci.yml` aos jobs `quality`, `integration` e `portal`. Nenhum workflow foi criado; a mutação continua sob demanda.

## 3. Testes de regressão

O backend já segue a prática de "teste que reproduz o defeito antes da correção" (Beck, 2002; Feathers, 2004):

- Arquivos de regressão nomeados por rodada: `test_t0_r1.py`, `test_t0_r2.py`, `test_t1_r.py`, e de problemas específicos: `test_p2_tool_call_id.py`, `test_p3_legacy_nul.py`, `test_p3_nul_text.py`, `test_p9_claim.py`, `test_p9_partial_chars.py`, `test_p9_sse.py`, `test_p10_unobserved.py`.
- Marcos `test_a*`, `test_f*`, `test_t*` com registro de evidência em `docs/04-operacoes/validacao-*.md`.
- `test_migrations.py` e `test_compat.py` protegem esquema e compatibilidade de contratos.

Lacunas:

- **Isolamento**: no PostgreSQL compartilhado, 14 testes falham por contar linhas globais ou usar IDs fixos ([suíte de 21/11](../../docs/04-operacoes/validacao-suite-2026-11-21.md)). Meszaros (2007) classifica isso como *shared fixture* / *interacting tests*. Um teste que depende da ordem ou do estado do banco deixa de ser regressão confiável e tende a virar teste instável (Luo et al., 2014). Na CI o `conftest.py` cria um schema por teste, o que mitiga, mas os 14 casos continuam frágeis fora dela.

  *Atualização 05/12/2026.* O isolamento no PostgreSQL já está resolvido desde o commit 17b90eb (25/11, P8): o `conftest.py` cria um schema por teste, e a CI confirma (validação H, run 47366555453: 534 passed em postgres:17). A instabilidade restante era no SQLite sob `pytest -n 8`: os testes de concorrência (`test_t0`, `test_a13`, `test_f5`) recebiam 503 `storage_unavailable` porque `tracking.begin` levantava `OperationalError('(sqlite3.OperationalError) database is locked')` depois do busy timeout padrão do pysqlite (5 s). Reproduzido em 4 de 10 execuções em loop; a fixture `engine` passou a usar `?timeout=30` e o mesmo loop deu 0 falhas em 10. Produção usa PostgreSQL e `make_engine` não mudou. Adicionado `pytest-randomly` (4.1.0); suíte backend+integração com `--randomly-seed` 1, 2 e 3 (xdist `-n 4`): 636 passed, 4 skipped em cada, sem dependência de ordem. Para reproduzir uma falha, use `--randomly-seed=<N>`.
- A suíte agora roda em ordem aleatória (`pytest-randomly`, desde 05/12/2026), mas ainda não mede instabilidade (reexecução de falhas). Sem isso, a taxa de testes instáveis não é observável.

**Métricas sugeridas:** taxa de testes instáveis (meta 0%; qualquer teste que passa ao repetir é tratado como defeito), tempo da suíte (meta: estágio de commit ≤ 10 min, Humble e Farley, 2010; hoje 105 s com 4 workers e cerca de 30 min sequencial em 8 GB, segundo a validação de 21/11) e "defeitos corrigidos com teste de regressão" = 100%.

## 4. Testes End-to-End

| Teste | O que cobre | Na CI? |
| --- | --- | --- |
| `scripts.dev demo` | Ingestão fictícia → API → seis tools, com verificação de resultado | Sim, job `integration` |
| `tests/integration/test_roundtrip.py` | Ingestão, commit, reconexão de engine e consulta via ASGI | Sim |
| `tests/integration/test_parity.py`, `test_adapter_protocol.py` | Paridade dos agentes sobre o mesmo contrato | Sim |
| `tests/integration/test_i3.py` (14 cenários) | Proxy do portal Next.js → backend (corpo em blocos, timeouts) | **Não**: pulado se `portal/node_modules` não existir; o job `integration` não roda `npm ci` |
| `demo --url` com servidor real / Compose | HTTP real, Nginx, PostgreSQL | Manual |

Leitura: a pirâmide de testes (Cohn, 2009; Vocke, 2018) recomenda poucos E2E, estáveis e rápidos sobre uma base larga de testes unitários e de integração. O backend tem essa forma. O E2E que atravessa o portal (I3) é o único que verifica o caminho de usuário completo e hoje não roda na CI. Agentes reais (Hermes/LangGraph com LLM) seguem fora do alcance, como registram `AGENTS.md` e a [integração de agentes](../../docs/04-operacoes/integracao-agentes.md).

**Meta sugerida:** os 14 cenários do I3 rodando na CI (instalar o portal no job `integration` ou criar um job dedicado, o que exige revisão da coordenação, porque `scripts/validate_repository.py` fixa os nomes dos jobs) e nenhum teste E2E pulado sem registro.

## 5. Complexidade ciclomática e tamanho de funções

Comandos: `radon cc`, `radon mi`, `lizard` e `ruff --select C901,PLR09xx`.

- Média **4,9** em 116 blocos (classe A). 30 blocos acima de 5 (B ou pior).
- Funções acima do limite de McCabe (10):

| Função | CC | Linhas | Observação |
| --- | ---: | ---: | --- |
| `result_integrity.validate_experiment_history` | **52 (F)** | 108 | Maior risco: complexidade alta e mutação em 78% |
| `experiments.check_revision` | 20 | 34 | |
| `storage.ingest` | 19 | 78 | Também tem as linhas 87, 96 e 98 sem cobertura |
| `execution.ExecutionService.worker_run` | 17 | 44 | |
| `execution.ExecutionService.finish` | 17 | 52 | |
| `http_boundary.HTTPBoundary.__call__` | 16 | 79 | |
| `artifact_integrity.validate_artifact` | 14 | 36 | |
| `execution.ExecutionService.create_run` | 13 | 112 | |
| `execution.ExecutionService.authorize_tool_context` | 12 | — | |
| `migrate.migrate` | 12 | — | |
| `corpus.CorpusRepository.read` | 11 | — | |

- Funções longas (lizard, > 60 linhas): `app.create_app` (713 linhas, com rotas aninhadas), `execution.create_run` (112), `execution.write_artifact` (87), `execution.claim` (84), `http_boundary.__call__` (79), `storage.ingest` (78).
- Índice de manutenibilidade (radon MI): `execution.py` = **0 (C)**, causado sobretudo pelo tamanho (1.286 linhas); os demais módulos ficam em A. O MI é um indicador grosseiro e controverso (Coleman et al., 1994), útil só para apontar candidatos.
- **Hotspot** (frequência de mudança × complexidade, Tornhill, 2015): `execution.py` é o arquivo do backend mais alterado no histórico (9 commits), o maior e o de pior MI; `app.py` vem em seguida (7 commits, `create_app` com 713 linhas). Mudanças nesses dois arquivos merecem revisão e testes mais rigorosos.

Referências: McCabe (1976) e Watson e McCabe (NIST SP 500-235, 1996) recomendam CC ≤ 10, aceitando até 15 com justificativa; a complexidade cognitiva (Campbell, 2018) mede melhor a dificuldade de leitura de condições aninhadas e é uma boa companheira.

**Meta sugerida:** ativar no ruff `C901` com `max-complexity = 15` como gate (as 6 funções acima de 15 entram numa lista de exceções com prazo) e 10 como alerta; nenhuma função nova acima de 10. Não refatorar tudo de uma vez: começar por `validate_experiment_history`, junto com os testes de mutação do item 2.

## 6. Estrutura de dependências

Grafo de imports internos de `services/backend` (Ce = dependências de saída, Ca = dependentes, I = Ce/(Ce+Ca), instabilidade de Martin):

| Módulo | Ce | Ca | I | Depende de |
| --- | ---: | ---: | ---: | --- |
| `app` | 9 | 0 | 1,00 | auth, errors, execution, experiments, http_boundary, migrate, storage, streaming, tools |
| `execution` | 10 | 2 | 0,83 | artifact_integrity, auth, corpus, errors, experiments, hashing, result_integrity, schema, storage, tracking |
| `tools` | 4 | 1 | 0,80 | auth, errors, execution, schema |
| `corpus` | 2 | 1 | 0,67 | errors, storage |
| `experiments` | 4 | 2 | 0,67 | auth, errors, result_integrity, schema |
| `result_integrity` | 3 | 2 | 0,60 | artifact_integrity, errors, schema |
| `artifact_integrity` | 2 | 2 | 0,50 | errors, hashing |
| `tracking` | 1 | 1 | 0,50 | schema |
| `auth` | 2 | 4 | 0,33 | errors, schema |
| `migrate` | 1 | 2 | 0,33 | storage |
| `storage` | 1 | 5 | 0,17 | migrate |
| `schema` | 1 | 6 | 0,14 | storage |
| `errors`, `hashing`, `http_boundary`, `streaming` | 0 | — | 0,00 | — |

Leitura:

- A forma geral segue o Princípio das Dependências Estáveis (Martin, 2002): `app` (instável) depende de serviços, que dependem de `schema`/`storage`/`errors` (estáveis). Não há módulo estável dependendo de um instável.
- **Ciclo `storage` ↔ `migrate`**: `storage.initialize` importa `migrate` dentro da função (linha 72) e `migrate.migrate` importa as tabelas de `storage` dentro da função (linha 26). O import tardio esconde o ciclo do interpretador, mas ele existe: os dois módulos não podem ser entendidos nem testados separadamente. Uma saída simples é mover as definições de tabela legadas (`processes`, `documents`, `chunks`) para `schema.py` ou para um módulo `tables.py` sem dependências.
- `execution` concentra 10 dependências internas e é o hub do backend; somado ao tamanho e à frequência de mudança, confirma o hotspot do item 5.

**Meta sugerida:** 0 ciclos, verificado na CI com `import-linter` (contrato de camadas `app → tools/execution/experiments → integridade/auth/corpus → schema/storage → errors/hashing`) ou um teste simples sobre o grafo de imports.

**Atualização (04/12/2026):** o ciclo `storage` ↔ `migrate` foi removido movendo `metadata` e as tabelas legadas (`processes`, `documents`, `chunks`) para `services/backend/tables.py`, sem imports internos; `storage` as reexporta. O contrato de camadas de `import-linter` (`[tool.importlinter]` em `pyproject.toml`) roda em `scripts.dev check`, portanto no job `quality`.

## 7. Métricas adicionais da literatura

| Métrica | Por quê | Fonte | Situação no backend |
| --- | --- | --- | --- |
| Cobertura do diff | A cobertura das linhas alteradas pesa mais na revisão que a global | Ivanković et al. (2019) | Não medida |
| Taxa de testes instáveis | Testes instáveis corroem a confiança na suíte | Luo et al. (2014) | Não medida; 14 casos frágeis conhecidos em PostgreSQL |
| Tempo do estágio de commit | Feedback rápido mantém a integração contínua | Humble e Farley (2010) | 105 s (4 workers) |
| Complexidade cognitiva | Penaliza aninhamento, onde a CC é cega | Campbell (2018) | Não medida (SonarQube/`complexipy`) |
| Hotspots (churn × complexidade) | Prioriza refatoração onde o código muda | Tornhill (2015) | `execution.py`, `app.py` |
| Verificação de tipos | Pega erros de contrato antes dos testes | — | `mypy`: 14 erros em 8 arquivos em 05/12/2026; **0 erros e catraca que barra desde 06/12/2026** |
| Vulnerabilidades em dependências | Segurança da cadeia de suprimentos | OWASP | `pip-audit` no job `quality`: 0 vulnerabilidades conhecidas (05/12/2026); barra |
| DORA: frequência de deploy, lead time, taxa de falha de mudança, tempo de restauração | Indicadores de entrega correlacionados a desempenho | Forsgren, Humble e Kim (2018) | Não aplicável hoje: promoção para `production` só pela coordenação |
| SPACE | Produtividade não se mede por uma métrica só | Forsgren et al. (2021) | Fora do escopo técnico deste review |

## 8. Plano recomendado (ordem de retorno)

Cada item muda `pyproject.toml`/`uv.lock` ou a CI e, conforme `AGENTS.md`, deve ir como PR próprio com revisão da coordenação:

1. **Testes que matam os sobreviventes** de `result_integrity.py`, `http_boundary.py` (limite de 1 MiB) e `artifact_integrity.py`, incluindo as linhas 79-81 e 121 sem cobertura. Não muda dependência; maior ganho imediato.
2. **Cobertura como gate**: `pytest-cov` no grupo `dev`, `--cov-branch --cov-fail-under=90` no job `integration` e relatório de cobertura do diff no PR. *(Implementado em 04/12/2026 com limite de 94%: `scripts.dev test-coverage`; ver seção 9.)*
3. **Complexidade como gate**: `C901` no ruff com `max-complexity = 15` e lista de exceções datada.
4. **Grafo sem ciclos**: remover o ciclo `storage` ↔ `migrate` e adicionar `import-linter`.
5. **Isolamento dos 14 testes** que falham no PostgreSQL compartilhado, seguido de `pytest-randomly` para revelar dependências de ordem.
6. **I3 na CI** (portal instalado no job de integração) para ter um E2E de usuário automático.
7. **Mutação periódica** (`mutmut`) nos módulos de integridade, autorização e execução, com revisão dos sobreviventes.
8. Depois: `mypy` em `services/backend` e `pip-audit` no job `quality`.

## 9. Quality Gate proposto

Um quality gate é um conjunto de critérios objetivos que o PR precisa cumprir para ser mergeado; se algum falhar, o merge é barrado sem depender de revisão humana linha a linha. A prática vem da integração contínua (Humble e Farley, 2010) e de ferramentas como o SonarQube ("Clean as You Code": o gate vale para o código novo, não exige quitar o passado). Aqui ele usa as linhas de base medidas neste review, com duas regras: **o código novo cumpre o limite absoluto** e **o código antigo não piora** (catraca).

### Linhas de base (03/12/2026, `438a4d7`)

| Critério | Linha de base | Limite para código novo ou alterado | Regra de catraca (código existente) |
| --- | --- | --- | --- |
| Testes | 570 aprovados, 0 falhas | 100% aprovados | Não pular teste para esconder falha |
| Cobertura de linhas + ramos | 94% total; pior módulo 84% (`storage.py`) | Diff ≥ 90%; módulo novo ≥ 85% | Total ≥ 94% e nenhum módulo abaixo do seu valor atual |
| Escore de mutação (módulos de integridade) | 83% na amostra; `result_integrity.py` 78% | ≥ 85% nas linhas alteradas | Não baixar o escore do módulo |
| Complexidade ciclomática | Média 4,9; 10 funções acima de 10; 6 acima de 15 (máx. 52) | Função nova ≤ 10 | Função existente não pode crescer; ao tocar uma das 6 acima de 15, reduzi-la |
| Tamanho de função | 6 funções acima de 75 linhas (máx. 713 em `create_app`) | Função nova ≤ 60 linhas | Não crescer |
| Tamanho de módulo | `execution.py` 1.286 linhas; `app.py` 827; demais ≤ 266 | Módulo novo ≤ 400 linhas | `execution.py` e `app.py` não crescem; extrair ao adicionar funcionalidade |
| Dependências | 1 ciclo (`storage` ↔ `migrate`) | 0 ciclos novos | Não adicionar ciclo; remover o existente |
| Lint e formatação | `ruff check` e `format --check` sem erros | Sem erros | Já é gate hoje |
| Links, YAML e invariantes de CI | Sem erros | Sem erros | Já é gate hoje |

Os limites de cobertura e mutação seguem Arguelles et al. (2020) e o item 2; os de complexidade, McCabe (1976) e NIST SP 500-235; os de dependência, Martin (2002). Os de tamanho (60 linhas por função, 400 por módulo) são valores iniciais **sugeridos por este review, sem fonte normativa**, para a equipe ajustar.

### O que já barra hoje e o que falta

Barram hoje no PR (`ci.yml`, jobs `quality` e `integration`, via `scripts.dev check`, `test-coverage` e `pip-audit`): `ruff check` e `ruff format --check`; `validate_repository`; `pytest`; cobertura de linhas + ramos ≥ 94% no job `integration`; complexidade (`C901` ≤ 15 e `PLR0915` ≤ 60) e tamanho de módulo (`test_module_size.py`) em `services/backend/`; `import-linter` sem ciclos nem imports ascendentes; `pip-audit` sobre o lock; e `mypy` em catraca (0 erros, ver atualização de 06/12). A cobertura do diff (`diff-cover`, ≥ 90%) roda no mesmo job em modo informativo até 18/12/2026. Continua fora do gate: a mutação, sob demanda (`scripts.dev mutation`, seção 2), porque custa horas. A tabela acima permanece como linha de base de 03/12/2026; o estado atual está nas atualizações datadas abaixo.

**Atualização de 04/12/2026 (cobertura):** cobertura de linhas + ramos ≥ 94% passou a barrar o job `integration` via `uv run --locked python -m scripts.dev test-coverage` (`pytest-cov`, `--cov-branch --cov-fail-under=94`). A cobertura do diff (`diff-cover coverage.xml --fail-under=90`) roda no mesmo job em modo informativo (`continue-on-error: true`) até 18/12/2026; após calibração, deve passar a bloquear.

**Atualização de 05/12/2026 (complexidade e tamanho):** o `ruff` passou a barrar `C901` (`max-complexity = 15`) e `PLR0915` (`max-statements = 60`) em `services/backend/`; as outras frentes ficam fora do gate por `per-file-ignores`. Pela contagem do `ruff` (McCabe sem somar operadores booleanos, ao contrário do `radon`), só `app.create_app` (69) e `HTTPBoundary.__call__` (17) passam de 15; ambas têm `# noqa` datado (revisar até 05/01/2027), única exceção aceita à catraca de "nenhum noqa novo". `tests/backend/test_module_size.py` barra `app.py` acima de 827 linhas, `execution.py` acima de 1.286 e os demais módulos acima de 400. O alerta em 10 continua sendo revisão com `radon`, porque o `ruff` aceita um só limite.

**Atualização de 05/12/2026 (tipos e vulnerabilidades):** `mypy` (1.20.2, plugin `pydantic.mypy`, `[tool.mypy]` em `pyproject.toml`) roda em `services/backend` dentro de `scripts.dev check` em modo informativo: imprime o resultado e não barra. Linha de base: **14 erros em 8 arquivos** (o `mypy` segue o import de `contracts/execution.py`), sem erro de import ausente. Categorias: `operator` 5 (todos em `experiments.py:112`, comparação de uniões), `arg-type` 4, `attr-defined` 2 (`artifact_integrity.py`, `BaseModel` sem os campos), `return-value` 1 (`migrate.py`), `assignment` 1 (`contracts/execution.py:140`, `Literal` mais largo que a classe base), `method-assign` 1 (`app.py:826`). Nenhum código de produção foi alterado; a correção e a promoção a gate (catraca: não aumentar a contagem) ficam para PR próprio. O job `quality` passou a rodar `uv export --format requirements-txt --no-hashes --locked --no-emit-project` seguido de `uvx pip-audit==2.10.1 --disable-pip --no-deps` (276 linhas exportadas, dev incluído): **nenhuma vulnerabilidade conhecida**, portanto o passo é bloqueante. `--no-deps` é exigido por `--disable-pip` sem hashes; o export do lock já traz todas as dependências fixadas.

**Atualização de 06/12/2026 (mypy a 0 erros e catraca):** os 14 erros da linha de base foram corrigidos sem mudar comportamento: `experiments.py:112` (5 `operator`: `cast(int, ...)` nos dois lados da comparação, valores já validados como inteiros), `artifact_integrity.py:32,38` (2 `attr-defined`: `cast(WriteInput, ...)`, o modelo concreto das duas ferramentas de escrita), `result_integrity.py:132` (2 `arg-type`: `cast(Mapping[str, Any], ...)` e novo alias `WriterTool`, sem ramos novos), `auth.py:208` (lista de identidades anotada com `Role`), `migrate.py:24` (`cast(str, head)`), `storage.py:26` (variável própria para o destino do engine, sem sombrear o parâmetro). Duas linhas ficam com `# type: ignore[...]` justificado na mesma linha: `app.py:826` (`method-assign`, padrão documentado do FastAPI para `app.openapi`) e `contracts/execution.py:140` (`assignment`, `Literal` ampliado de propósito em `StoredResult`). Resultado: `Success: no issues found in 17 source files`. `scripts.dev check` agora usa `check_mypy`: falha se a contagem passar de `MYPY_MAX_ERRORS` (0, em `scripts/dev.py`) ou se a saída não puder ser interpretada, e avisa para baixar a constante se a contagem cair abaixo dela. `tests/backend/test_dev_mypy.py` cobre o parser e a catraca (sem rodar o mypy) e limita os `# type: ignore` de `services/backend` e `contracts` a 2, cada um com código e justificativa; também proíbe comentários `# mypy:` (p.ex. `ignore-errors`) nesses diretórios e exige `warn_unused_ignores = true` sem `ignore_errors`, `disable_error_code` ou `overrides` em `[tool.mypy]`. Confirmado em 06/12 que um erro de tipo temporário (`TEMP: int = "texto"`) faz o `check` falhar no passo do mypy (`mypy: 1 erros, acima do limite 0`); a alteração foi revertida.

### Como implementar (cada item é um PR próprio, revisado pela coordenação)

1. **Cobertura:** `pytest-cov` no grupo `dev` e `--cov-branch --cov-fail-under=94` no job `integration`. Para a cobertura do diff, `diff-cover` sobre o `coverage.xml` com `--fail-under=90`.
2. **Complexidade:** em `[tool.ruff.lint]`, adicionar `"C901"` ao `select` e `[tool.ruff.lint.mccabe] max-complexity = 15`. As 6 funções acima de 15 recebem `# noqa: C901` com data de revisão. `xenon` (`--max-absolute B`) é a alternativa por bloco.
3. **Dependências:** `import-linter` com os contratos "sem ciclos" e de camadas (`app` → serviços → `schema`/`storage` → `errors`/`hashing`). Remover antes o ciclo `storage` ↔ `migrate`, ou o gate nasce quebrado.
4. **Tamanho:** `ruff` `PLR0915` e `PLR0912` ou `lizard` com `-L 60`, por catraca; para módulos, um teste simples que conta linhas.
5. **Mutação:** fora do gate de todo push (cerca de 20 s por mutante). Rodar semanalmente ou por rótulo do PR nos módulos de integridade, autorização e execução, e bloquear só se o escore cair abaixo da linha de base.
6. **Branch protection:** marcar os novos jobs como checks obrigatórios para `main` e `production` ([governança](../../docs/04-operacoes/github-governance.md)). Sem isso o gate só avisa. `scripts/validate_repository.py` fixa hoje os nomes `quality`, `integration` e `portal`; novos jobs exigem atualizá-lo.

**Ordem sugerida:** começar em modo informativo (relatório no PR, sem barrar) por duas semanas, calibrar os limites e só então tornar obrigatório. Um gate que bloqueia por limite mal calibrado leva a pular a verificação, o que o `AGENTS.md` proíbe.

### Instruções para um agente revisor

O vídeo sugere que um arquivo `review.md` oriente a IA a fazer a primeira triagem dos PRs. Este projeto já mantém instruções para agentes em `AGENTS.md` e `CLAUDE.md`, então o `review.md` pode ser lido por eles em vez de duplicar regras. Roteiro que um agente deve seguir ao revisar um PR em `services/backend/`:

1. Rodar `uv run --locked python -m scripts.dev check` e `test-backend`; reportar comandos e resultados.
2. Comparar cobertura, complexidade e dependências com a tabela acima; listar cada critério como "cumprido", "piorou" ou "não medido", com o motivo.
3. Para cada função alterada, conferir se existe teste que **falharia** sem a mudança (regressão) e se as condições de erro têm teste, usando os sobreviventes do item 2 como exemplo.
4. Procurar sinais de gate burlado: teste pulado ou removido, `# noqa` novo, limite afrouxado, `--cov-fail-under` reduzido.
5. Não aprovar nem fazer merge: segundo o `AGENTS.md`, aprovação e promoção para `production` são da coordenação.

O agente deve citar evidência (saída de comando, linha de arquivo) em cada ponto e dizer o que não conseguiu verificar. Autonomia gradual, como o vídeo recomenda: começar com o agente só comentando em PRs de baixo risco (documentação, testes) e ampliar depois.

## Como reproduzir

```sh
uv sync --locked
# Cobertura (pytest-cov e pytest-xdist só nesta execução, sem alterar o lock)
uv run --locked --with pytest-cov --with pytest-xdist python -m pytest tests/backend tests/integration -n 4 --cov=services/backend --cov-branch --cov-report=term-missing
# Complexidade, manutenibilidade e tamanho
uvx radon cc services/backend -s -a
uvx radon mi services/backend -s
uvx lizard services/backend -L 60 -w
uv run --locked ruff check services/backend --select C901,PLR0912,PLR0913,PLR0915 --statistics
# Hotspots por frequência de mudança
git log --format= --name-only -- services/backend | sort | uniq -c | sort -rn
```

O grafo de dependências foi extraído com um script de `ast` (imports de `services.backend.*`, inclusive dentro de funções, com detecção de ciclos por Tarjan). A amostra de mutação usou um mutador próprio sobre cópias do repositório. Os dois scripts ficaram fora do repositório; `mutmut` dá resultado equivalente e mais completo.

## Limitações e o que não foi verificado

- O vídeo de referência não foi assistido; o review parte dos resumos fornecidos (testes, métricas, quality gate e `review.md`).
- Cobertura e mutação foram medidas só em SQLite; PostgreSQL 17 não estava disponível neste ambiente.
- Os 14 cenários de `test_i3.py` foram pulados (sem `portal/node_modules`).
- A mutação cobriu 3 de 16 módulos, com um subconjunto de testes por módulo e um conjunto reduzido de operadores. Um mutante que sobreviveu a esse subconjunto pode ser morto por outro arquivo de teste. Mutantes equivalentes não foram triados um a um.
- Métricas DORA, de testes instáveis e de cobertura do diff não foram medidas: faltam histórico de deploy e ferramentas na CI.
- `contracts/`, `agents/`, `pipelines/`, `portal/` e `evaluation/` ficaram fora do escopo, exceto quando exercitados pelos testes do backend.

## Referências

- Arguelles, C.; Ivanković, M.; Bender, A. *Code Coverage Best Practices*. Google Testing Blog, 2020.
- Beck, K. *Test-Driven Development: By Example*. Addison-Wesley, 2002.
- Campbell, G. A. *Cognitive Complexity: A New Way of Measuring Understandability*. SonarSource, 2018.
- Cohn, M. *Succeeding with Agile*. Addison-Wesley, 2009 (pirâmide de testes).
- Coleman, D.; Ash, D.; Lowther, B.; Oman, P. Using Metrics to Evaluate Software System Maintainability. *IEEE Computer*, 27(8), 1994.
- Feathers, M. *Working Effectively with Legacy Code*. Prentice Hall, 2004.
- Forsgren, N.; Humble, J.; Kim, G. *Accelerate*. IT Revolution, 2018.
- Forsgren, N. et al. The SPACE of Developer Productivity. *ACM Queue*, 19(1), 2021.
- Fowler, M. *TestCoverage*. martinfowler.com, 2012.
- Humble, J.; Farley, D. *Continuous Delivery*. Addison-Wesley, 2010.
- Inozemtseva, L.; Holmes, R. Coverage Is Not Strongly Correlated with Test Suite Effectiveness. *ICSE*, 2014.
- Ivanković, M.; Petrović, G.; Just, R.; Fraser, G. Code Coverage at Google. *ESEC/FSE*, 2019.
- Just, R. et al. Are Mutants a Valid Substitute for Real Faults in Software Testing? *FSE*, 2014.
- Luo, Q.; Hariri, F.; Eloussi, L.; Marinov, D. An Empirical Analysis of Flaky Tests. *FSE*, 2014.
- Martin, R. C. *Agile Software Development: Principles, Patterns, and Practices*. Prentice Hall, 2002 (ADP, SDP, instabilidade).
- McCabe, T. J. A Complexity Measure. *IEEE Transactions on Software Engineering*, SE-2(4), 1976.
- Meszaros, G. *xUnit Test Patterns*. Addison-Wesley, 2007.
- Papadakis, M. et al. Mutation Testing Advances: An Analysis and Survey. *Advances in Computers*, 112, 2019.
- Petrović, G.; Ivanković, M. State of Mutation Testing at Google. *ICSE-SEIP*, 2018.
- Tornhill, A. *Your Code as a Crime Scene*. Pragmatic Bookshelf, 2015.
- Vocke, H. *The Practical Test Pyramid*. martinfowler.com, 2018.
- Watson, A. H.; McCabe, T. J. *Structured Testing: A Testing Methodology Using the Cyclomatic Complexity Metric*. NIST SP 500-235, 1996.


## Pendências do ultrareview de 03/12/2026

### Inventário lê o payload completo de cada documento

`CorpusRepository.inventory` (`services/backend/corpus.py:41-70`) seleciona `documents.c.payload` (linha 44) e valida o `Document` inteiro (linhas 53-57), com todo o texto das páginas, só para devolver `document_id`, `title`, `source`, `sha256` e `len(doc.pages)`. A tabela `documents` (`services/backend/storage.py:30`) guarda apenas as chaves e o `payload` JSON; não há colunas com esses metadados. `consultar_processo` (`services/backend/tools.py:141`) paga esse custo a cada chamada.

Medição: documentos sintéticos de 20 páginas de 3.000 caracteres, ingeridos com `storage.ingest`; tempo de `CorpusRepository.inventory` em conexão aberta, sem HTTP; mediana de 5 execuções por cenário.

| Documentos | Payload lido (MB) | `inventory` (mediana, ms) | Só `document_id` (mediana, ms) |
| ---: | ---: | ---: | ---: |
| 1 | 0,06 | 0,74 | 0,21 |
| 50 | 3,04 | 30,3 | 0,48 |
| 200 | 12,16 | 119,6 | 0,70 |

Ambiente: Windows 11 (10.0.26300), Python 3.12.10, SQLite 3.49.1 (arquivo temporário), SQLAlchemy do `uv.lock`. O custo cresce linearmente (cerca de 0,6 ms e 61 kB por documento). Limitações: um processo, cache de página quente, sem PostgreSQL e sem concorrência; o valor absoluto muda com disco e driver, a proporção (decodificar e validar o JSON completo) não. Script descartável, fora do repositório, com dados sintéticos.

Situação em 04/12/2026: **implementado pela via SQL, sem migração** (branch `task/backend-inventario`). A proposta de colunas novas foi descartada: exigiria alterar a ingestão e o corpus, que pertencem a Documentos/RAG, e quebraria a adoção de bancos legados (`migrate.py` compara o schema com a definição atual de `documents`).

| Item | Descrição |
| --- | --- |
| Consulta | `inventory` extrai do JSON, no próprio SQL, só `document_id`, `process_id`, `corpus_version`, `title`, `source`, `sha256` (`payload[...].as_json()`) e a contagem de páginas (`json_array_length`; no PostgreSQL, protegida por `json_typeof = 'array'`) |
| Validação | `_InventoryFields` reaproveita `Identifier` e `Text` de `contracts/models.py` e o padrão de `sha256` do `Document`; como `as_json` devolve o tipo JSON real, um número não vira texto em nenhum dialeto. A checagem de escopo contra a chave da linha e o contexto continua igual. Payload inconsistente → 500 `invalid_response` |
| O que deixou de ser validado no inventário | Conteúdo e numeração das páginas; continuam validados na ingestão e em `ler_documento` (`read`) |
| Testes | `tests/backend/test_inventory_sql.py` (payload sem campo, tipos errados sem coerção, páginas vazias ou que não são lista); `test_f1` e `test_t1` passam sem mudar asserções |

Nova medição (mesmo método, documentos de 25 páginas, mediana de 20 execuções, saída antiga e nova idênticas):

| Documentos | Payload (MB) | Antes (ms) | Depois (ms) |
| ---: | ---: | ---: | ---: |
| 1 | 0,06 | 0,86 | 1,20 |
| 50 | 3,05 | 21,2 | 11,5 |
| 200 | 12,21 | 70,1 | 37,6 |

Ganho de cerca de 1,9× a partir de 50 documentos; com 1 documento a consulta nova é ligeiramente mais lenta (montagem da instrução). O ganho é limitado porque o SQLite reinterpreta o JSON a cada campo extraído. **Não medido em PostgreSQL** (sem Docker nesta máquina): lá o tipo é `json`, que também reinterpreta o texto a cada `->`; a medição fica para a CI ou para o item de isolamento no PostgreSQL.

### Achados 1–3 do ultrareview

Os achados 1–3 (módulos ausentes, dados pessoais no `AGENTS.md`, lint do portal) não se aplicam a `team/backend`: a revisão rodou sobre o checkout `task/backend-chat-streaming`, preservado como trabalho anterior.

### Achados 4–6 do ultrareview

| Achado | Situação | Mudança e evidência |
| --- | --- | --- |
| 4. A demo encerrava a verificação como `failed/adapter_error` | Corrigido | `scripts/demo.py::verify` executa a run pelo `agents.worker.execute` com o `SimulationAdapter` e exige `succeeded` com registro experimental; teste `tests/integration/test_demo_verify.py` |
| 5. Falha de tool sem evento `tool` | Sem defeito | `ToolService.failed` grava em transação própria e `tool_attempt` emite `status: error` com `code`; coberto por `tests/backend/test_tool_calls.py::test_every_attempt_is_recorded_with_correlation` |
| 6. SSE consultava o banco a cada 200 ms sem recuo | Corrigido | `streaming.next_poll_delay`: 0,2 s com eventos, dobra até 1,0 s sem eventos; autenticação por ciclo (P9c) mantida; `app.py` continua com 827 linhas; teste `tests/backend/test_streaming_backoff.py` |
