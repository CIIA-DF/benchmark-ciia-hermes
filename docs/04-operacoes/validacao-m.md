# Validação M — importador da saída do parser RAG

Data: 02–03/12/2026. Worktree `team/backend`. Parte do Backend no item "conectar `pipelines/RAG-main/` às rotas do Backend" do Roadmap de Conclusão de 02/12/2026 (fronteira conjunta da [ADR 005](../05-decisoes/005-tools-fronteira-rag.md)).

## Histórico do bloco

O bloco começou com um merge local de `origin/main` (`7818bb1`) e a adaptação do Hermes ao `ToolClient` v0.2. Em paralelo, o mesmo trabalho entrou pela coordenação (`5821d6e`, PR #11 mesclado em `abb3523`), junto com o LangGraph (PR #18). Na reconciliação por merge com a `main` `ce0da32`, prevaleceram as versões da `main` em todos os arquivos fora do importador, inclusive `agents/hermes/` e `tests/hermes/`. Ficaram deste bloco apenas o importador, a [ADR 012](../05-decisoes/012-importacao-rag-busca-literal.md) e as linhas de índice.

## Importador

`scripts/import_rag_export.py` lê o `*.documentos.jsonl` do parser (`pipelines/RAG-main`) como dados e grava `Process`, `Document` e `Chunk` pelo `storage.ingest`, sem mudar contratos nem importar dependências do RAG-main (pymupdf, pgvector, torch).

- `process_id`: `processo_sei` com "/" trocado por "_"; o número original fica em `export_note`.
- `document_id`: `SEI-<id>` quando único; ausente ou repetido, `DOC-<sha256(arquivo:página inicial)[:16]>`.
- Páginas físicas do PDF; páginas sem texto listadas em `export_note` e completude `partial`; U+0000 é erro.
- Tudo validado em memória antes da primeira escrita; reimportar a mesma entrada (mesmo conteúdo e mesmo `--completeness`) grava 0 chunks; falha parcial informa o progresso e reexecutar retoma.
- `buscar_documentos` continua literal nesta coleta (ADR 012).

## Revisão de código

Revisão independente; achados baixos corrigidos antes do commit: teste de imutabilidade que não provava a recusa do documento, nomes de arquivo no `export_note`, progresso em falha parcial, arquivo repetido, ID SEI numérico e lacunas de teste. A skill de revisão automática rodou fora da worktree; a revisão valeu pela leitura manual.

## Comandos e resultados

| Verificação | Resultado |
| --- | --- |
| `pytest tests/backend/test_import_rag_export.py` (SQLite) | 18 aprovados |
| `ruff check .`, `ruff format --check .`, `scripts.validate_repository` | aprovados |

## Não verificado

- Suíte completa local: interrompida por falta de memória da máquina; a evidência fica com o CI da `team/backend`.
- Importação de exportação real do SEI (nenhum documento real entra no repositório) e as 10 consultas de referência com a Metodologia.
- Revisão da equipe de Documentos sobre a ADR 012.
