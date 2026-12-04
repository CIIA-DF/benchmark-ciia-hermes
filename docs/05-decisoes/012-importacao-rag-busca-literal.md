# ADR 012 — importação da saída do parser RAG e busca literal

Data: 02/12/2026. Estado: proposta; revisão de Documentos pendente.
Responsáveis: Backend e Documentos/RAG.

## Contexto

O parser RAG (`pipelines/RAG-main`) grava um JSONL por exportação, um documento por linha, com páginas físicas, `texto_limpo`, flags e alertas. O backend só aceita `Process`, `Document` e `Chunk` pelo contrato e por `storage.ingest`, e o corpus de cada `corpus_version` é imutável. Faltava o elo entre os dois, hoje feito à mão com fixtures sintéticas.

## Decisão

Importar a saída do parser para o corpus do backend com `scripts/import_rag_export.py`, lendo o JSONL como dados (sem importar código do parser, que depende de pymupdf, pgvector e torch fora do lock). Mapeamento:

- `process_id`: `processo_sei` com "/" trocado por "_" (reversível, pois o formato SEI não usa "_"); o número original vai para `export_note`. Todos os arquivos precisam ter o mesmo processo.
- `document_id`: `SEI-<documento_sei_id>` quando o ID existe e é único; ausente ou repetido, `DOC-<sha256("<arquivo_origem>:<pagina_inicio>")[:16]>` em todas as ocorrências, com o motivo em `export_note`. Colisão final é erro.
- Páginas: `Page.number` é a página física do PDF (`pagina`); `Page.text` é `texto_limpo`. Páginas sem texto são omitidas, listadas em `export_note` e forçam `export_completeness = partial`; documento sem nenhuma página com texto não é ingerido e também é listado. U+0000 é erro, nunca removido.
- `Document.source` é `arquivo_origem`; `sha256` é o hash da linha original parseada em JSON canônico; chunks vêm de `chunk_document` (140/20).
- Tudo é validado em memória antes da primeira escrita; `export_note` é determinístico, então reimportar a mesma entrada grava 0 chunks e mudar o conteúdo na mesma versão falha pela regra do storage. O `export_note` registra a completude declarada e não lista nomes de arquivo (a proveniência está em `Document.source`): reimportar na mesma `corpus_version` exige o mesmo conteúdo e o mesmo `--completeness`; outra declaração exige nova `corpus_version`. A gravação é por documento; se falhar no meio, a mensagem informa quantos foram gravados e reexecutar com a mesma entrada retoma de forma idempotente.

`buscar_documentos` permanece busca literal nesta coleta. Expor busca híbrida ou vetorial mudaria a descrição do catálogo e, com ela, o `catalog_version` (afeta o freeze do benchmark), exigiria pgvector (a imagem do Compose do benchmark não o tem) e pede revisão de RAG e Metodologia.

## Alternativas e consequências

- Caminho futuro: um provedor de ranking atrás do `CorpusRepository`, sem alterar o contrato das tools; exige nova decisão e novo `catalog_version`.
- Descartado: importar o código do parser (dependências fora do lock) e descartar páginas sem texto em silêncio (apagaria evidência de lacuna na exportação).
- Pendências: higienização LGPD e `corpus_version` final são de Documentos; as 10 consultas de referência para medir a busca literal são combinadas com a Metodologia. Nenhum documento real entra no repositório.

Ver [ADR 005](005-tools-fronteira-rag.md) e [scripts](../../scripts/README.md).
