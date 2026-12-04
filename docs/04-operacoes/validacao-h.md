# Validação H — homologação em PostgreSQL 17 (parte CI)

Data: 04/12/2026. Branch `task/backend-postgres-h`, a partir da `main` `2ce9ec9`. Issue #21.

Esta máquina não tem PostgreSQL nem Docker. Os testes abaixo usam a fixture `engine`: rodam em SQLite localmente e em PostgreSQL 17 no job `integration` do CI, com schema isolado por teste. Os caminhos exclusivos de PostgreSQL só valem como evidência depois do run do CI, registrado na seção [Resultado no CI](#resultado-no-ci).

## O que foi acrescentado

| Pendência | Origem | Teste ou mudança |
| --- | --- | --- |
| Upgrade 0001→0012 sobre base com dados | [P2](validacao-p2.md) (P9a), [suíte de 21/11](validacao-suite-2026-11-21.md) | `test_migrations.py::test_upgrade_from_0001_to_head_over_populated_database`: popula cada tabela na revisão que a cria e confere contagens, valores e o backfill de `partial_chars` no head |
| 0011 com U+0000 em JSON no PostgreSQL | [P](validacao-p.md) | `test_p3_legacy_nul.py::test_upgrade_refuses_json_nul_then_succeeds_after_cleanup` (os dois dialetos) e `test_postgresql_text_column_cannot_hold_nul` (só PostgreSQL) |
| Espera real por trava no A7 | [A7](validacao-a7.md) | `test_a7.py::test_deadline_crossed_while_waiting_for_real_profile_lock[lease/budget]` (só PostgreSQL): uma conexão segura `FOR UPDATE` na linha do worker em `principals`, o heartbeat aparece em `pg_stat_activity` esperando a trava, o prazo vence durante a espera e a resposta é 409 com rollback |
| Backup e restauração de todas as tabelas | [backup e restauração](backup-restore.md), [chat](chat.md) | `scripts/database_backup.py restore-test` compara revisão, contagem e hash de conteúdo de todas as tabelas, remove a cópia (exceto com `--keep`) e imprime um registro JSON; `tests/integration/test_backup_restore.py` cobre as funções puras e um ciclo `pg_dump`/`pg_restore` com `GET /ready` na cópia (PostgreSQL e Docker) |

## Comandos locais (SQLite)

| Comando | Resultado |
| --- | --- |
| `pytest tests/backend/test_migrations.py tests/backend/test_p3_legacy_nul.py tests/backend/test_p9_partial_chars.py -rs` | 10 aprovados, 1 pulado (só PostgreSQL) |
| `pytest tests/backend/test_a7.py -rs` | 10 aprovados, 2 pulados (só PostgreSQL) |
| `pytest tests/integration/test_backup_restore.py -rs` | 9 aprovados, 1 pulado (PostgreSQL e Docker) |
| `ruff check`, `ruff format --check`, `scripts.validate_repository` | aprovados |

## Resultado no CI

[Run 47366555453](https://github.com/CIIA-DF/benchmark-ciia-hermes/actions/runs/47366555453) (04/12/2026, `workflow_dispatch` sobre `0587f66`): jobs quality, integration e portal aprovados. No job `integration`, com `postgres:17`, `test-backend` teve 534 aprovados e nenhum pulado, então os testes exclusivos de PostgreSQL do A7, do upgrade e do U+0000 rodaram; `test-integration` teve 57 aprovados e 14 pulados, que são os 14 cenários do I3 (proxy do portal sem `node_modules`), então o ciclo `pg_dump`/`pg_restore` também rodou.

## Não verificado

- `restore-test` contra o banco do Compose e na VPS: depende de Docker local ou da Infra ([#29](https://github.com/CIIA-DF/benchmark-ciia-hermes/issues/29)).
- Nginx/Compose e infraestrutura real.
- Falhas no meio de um upgrade em PostgreSQL.
