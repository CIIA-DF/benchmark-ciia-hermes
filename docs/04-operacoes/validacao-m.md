# Validação M — incorporação da `main` (PRs #12–#15) na `team/backend`

Data: 02–03/12/2026. Worktree `team/backend`. Motivo: o Roadmap de Conclusão de 02/12/2026 põe o PR #11 como primeiro bloqueio do caminho crítico; ele precisava ser atualizado sobre a `main` `7818bb1` (RAG #12, Hermes #13, Evaluation #14 e #15).

## Commits

| Commit | Conteúdo |
| --- | --- |
| `4367c94` | `git merge --no-ff origin/main` (pais `9cc7ddb` e `7818bb1`) |
| `199a19a` | Importador da saída do parser RAG e [ADR 012](../05-decisoes/012-importacao-rag-busca-literal.md) (proposta) |
| `dd93960` | Consumidor Hermes adaptado ao `ToolClient` v0.2 |
| este | Registro M, comando do smoke e handoff dos agentes atualizados |

## Merge

`git merge-tree` previu, e o merge confirmou, quatro conflitos textuais: `.env.example`, `agents/README.md`, `evaluation/README.md` e `evaluation/protocol.md`. `pyproject.toml` e `uv.lock` não mudaram na `main`; vale o lado do backend (com `alembic`). A ADR 003 da `main` não colide com a numeração 004–011.

- `.env.example`: bloco do backend mantido; modelos sugeridos da ADR 003 e `LLM_MODEL=openai/gpt-4o-mini` da `main`.
- `agents/README.md`: os dois lados unidos; a frase "não há adaptadores reais" saiu, porque o Hermes está na `main`.
- `evaluation/README.md`: conteúdo da `main` mais a seção "Consumo do bloco E".
- `evaluation/protocol.md`: reescrita da `main` mantida; a frase do backend sobre conferência independente de escritas virou a §4.3.
- Notas desatualizadas pelo merge corrigidas em `docs/05-decisoes/README.md` e `docs/01-overview/project-status.md`.

## Consumidor Hermes sobre a v0.2

O adaptador da `main` foi escrito contra a v0.1: sem cliente injetado, criava `ToolClient(backend_url)`. Na v0.2 as tools exigem token de worker, contexto e reserva; 18 testes de `tests/hermes` falhavam (17 `TypeError` do construtor e 1 resposta 401 no ponta a ponta). Correção:

- `HermesAdapter.run()` sem cliente levanta `MissingToolClientError` com a orientação do worker; a CLI `agents.hermes.run` sai com código 2; `adapter()` não cai mais num `HermesAdapter()` sem cliente.
- Testes injetam o cliente; o ponta a ponta roda o adaptador real pela `RunBridge`, worker `hermes`, reserva com repetição 2, leitura com sucesso (texto da página chega à LLM) e `not_found`, conferidos pelo servidor.
- Nenhum teste removido ou pulado: a coleta de `tests/hermes` foi de 46 para 48.

## Importador RAG

`scripts/import_rag_export.py` lê o `*.documentos.jsonl` do parser como dados e grava pelo `storage.ingest`, sem mudar contratos nem importar dependências do RAG-main. Regras e limites na [ADR 012](../05-decisoes/012-importacao-rag-busca-literal.md). `buscar_documentos` continua literal.

## Revisão de código

Duas revisões independentes (merge + importador; Hermes). Achados baixos corrigidos antes dos commits: teste de imutabilidade que não provava a recusa do documento, nomes de arquivo no `export_note`, progresso em falha parcial, arquivo repetido, ID SEI numérico, docstring enganosa sobre 501, fábrica com fallback inútil e guia `docs/03-equipes/hermes.md` desatualizado. A skill de revisão automática rodou fora da worktree e seus achados foram descartados; a revisão valeu pela leitura manual.

## Comandos e resultados

| Verificação | Commit | Resultado |
| --- | --- | --- |
| `ruff check .`, `ruff format --check .`, `scripts.validate_repository` | este | aprovados |
| `scripts.dev test-integration` em PostgreSQL 17 descartável (`postgres:17`, loopback) | `4367c94` | 57 aprovados, 149 s |
| `pytest tests/hermes tests/evaluation tests/backend/test_compat.py` (SQLite) | `dd93960` | 134 aprovados |
| Ponta a ponta Hermes e `test_run.py`, três vezes seguidas | `dd93960` | 6 aprovados em cada |
| `pytest tests/backend/test_import_rag_export.py` (SQLite) | `199a19a` | 18 aprovados |

## Não verificado

- Suíte completa local em SQLite e em PostgreSQL 17: duas tentativas interrompidas por falta de memória da máquina (uma terminou sem resumo confiável, a outra foi encerrada pelo sistema). A evidência da suíte completa fica com o CI do PR #11 (`quality`: `scripts.dev check`; `integration`: `test-integration`, `test-backend` e demo em PostgreSQL 17).
- Hermes e LangGraph com LLM real ou OpenRouter; LangGraph sobre esta base (fora da `main`).
- Revisão das equipes Hermes, Evaluation, Documentos e Coordenação.
- `freeze_manifest.json` da Evaluation: o hash do `uv.lock` muda com este PR e precisa ser regerado pela equipe.
