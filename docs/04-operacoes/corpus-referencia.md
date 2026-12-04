# Corpus real e consultas de referência — roteiro do Backend

Data: 04/12/2026. Issue #23. Este roteiro reúne as ferramentas do Backend para a etapa que importa uma exportação real do SEI e valida as 10 consultas de referência com a Metodologia.

O Backend só lê o corpus. Ingestão, schema do corpus e `pipelines/` pertencem a Documentos e não mudam aqui ([ADR 005](../05-decisoes/005-tools-fronteira-rag.md), [ADR 012](../05-decisoes/012-importacao-rag-busca-literal.md)). Nenhum documento real, consulta real ou token entra no Git.

## Responsáveis

| Etapa | Responsável | Ferramenta |
| --- | --- | --- |
| 1. Higienização (LGPD) e entrega do `*.documentos.jsonl` fora do Git | Documentos | `pipelines/RAG-main` |
| 2. Importação numa `corpus_version` nova | Backend, com Documentos | `scripts/import_rag_export.py` |
| 3. Manifesto com hash estável do corpus | Backend | `scripts/corpus_manifest.py` |
| 4. Arquivo das 10 consultas, fora do Git | Metodologia | formato abaixo |
| 5. Conferência pela API | Backend, com a Metodologia | `scripts/verify_reference_queries.py` |

## Comandos

```sh
# 2. Importar (simular antes com --dry-run)
uv run --locked python -m scripts.import_rag_export <arquivos.documentos.jsonl> \
  --corpus-version <versao> --requirements-version <versao-requisitos> --title "<titulo>" \
  --completeness partial --dry-run

# 3. Gerar o manifesto duas vezes e comparar corpus_sha256 (deve ser igual)
uv run --locked python -m scripts.corpus_manifest <versao> --output <fora-do-git>/manifesto.json

# 5. Conferir as consultas contra o backend em execução
VERIFY_OPERATOR_TOKEN=... VERIFY_WORKER_TOKEN=... \
uv run --locked python -m scripts.verify_reference_queries <fora-do-git>/consultas.json --url http://127.0.0.1:8000
```

O operador e o worker usados no passo 5 precisam de concessão para o `process_id` e a `corpus_version` novos (`scripts/provision.py`), e o checklist de requisitos da versão precisa estar importado (`scripts/checklist.py`).

## Manifesto

- O manifesto é JSON determinístico, sem texto de documento.
- Por documento, traz `sha256`, páginas, `chunk_count` e `chunks_sha256` (hash de identificador, página, offsets e SHA-256 do texto de cada chunk).
- `corpus_sha256` é o hash da lista ordenada dessas entradas. A regra de canonicalização está no docstring de `scripts/corpus_manifest.py`.
- O mesmo corpus dá o mesmo hash, e qualquer mudança de documento ou de chunk muda o hash.

## Arquivo de consultas

Lista JSON de itens `{id, query, process_id, corpus_version, requirements_version?, expected: [{document_id, page, start, end}]}`. A página é a física, contada a partir de 1, e os offsets são caracteres dentro da página. Exemplo sintético: [`examples/reference_queries.example.json`](../../examples/reference_queries.example.json).

Uma consulta passa quando a busca devolve cada fonte esperada com `document_id`, página e offsets exatos, e quando o recorte de `ler_documento` nesses offsets é igual ao trecho devolvido pela busca.

## Limitações

- A busca é literal nesta coleta (ADR 012): a consulta precisa ser um trecho do texto. Não há verificação semântica nem de ranking.
- Os offsets esperados são fronteiras de chunk. Se o chunker ou o corpus mudarem, a falha pode ser regressão ou só re-chunking; o `corpus_sha256` mostra qual dos dois.
- Cada consulta abre um run do executor `simulation` com `task_id` `VERIFY-*`. Esses runs não entram no manifesto do `benchmark_batch`, mas aparecem em `export_chat --kind benchmark`. Rode a conferência antes do freeze ou filtre por esse prefixo.
- Cada consulta ocupa a cota de runs em fila do operador (`RUN_MAX_QUEUED_PER_OPERATOR`).

## Verificação desta entrega

| Comando | Resultado |
| --- | --- |
| `pytest tests/backend/test_corpus_manifest.py -rs` | 7 aprovados (SQLite) |
| `pytest tests/integration/test_reference_queries.py -rs` | 7 aprovados (SQLite, aplicação ASGI em processo) |
| `ruff check`, `ruff format --check`, `scripts.validate_repository` | aprovados |
| CI, [run 47372198608](https://github.com/CIIA-DF/benchmark-ciia-hermes/actions/runs/47372198608) (`workflow_dispatch` sobre `114ddad`) | quality, integration e portal aprovados; no PostgreSQL 17, `test-backend` com 536 aprovados e `test-integration` com 54 aprovados e 14 pulados (I3) |

Não verificado: importação de exportação real (depende de Documentos), as 10 consultas reais (dependem da Metodologia) e o verificador contra um servidor HTTP em execução.
