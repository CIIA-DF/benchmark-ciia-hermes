# Integração experimental entre RAG e Tools

O Backend continua sendo a entrada de Hermes e LangGraph. A autorização do worker, a reserva ativa, o `ToolContext` e a auditoria de chamadas continuam nas seis rotas canônicas. Quando o corpus está habilitado para ranking, `buscar_documentos` consulta o serviço RAG local já existente e reautoriza a execução antes de devolver evidências.

| Etapa | Componente | Responsabilidade |
| --- | --- | --- |
| Extrair e importar | Loader, parser e `scripts.import_rag_export` | Registrar texto limpo, página física, completude e trechos canônicos com offsets. |
| Congelar a entrada | `scripts.corpus_manifest` e `scripts.export_rag_corpus` | Gerar hashes e exportar uma cópia privada dos trechos da versão. |
| Indexar | `scripts.index_backend_corpus` | Usar pgvector, busca lexical e embeddings sobre os mesmos trechos guardados no Backend. |
| Consultar | `POST /tools/buscar_documentos` | Autorizar escopo, ordenar os candidatos via RAG e reler os trechos canônicos antes de devolvê-los. |
| Conferir | `POST /tools/ler_documento` | Confirmar que `Page.text[start:end]` coincide com o texto do chunk no corpus autorizado. |

## Isolamento e versionamento

- O snapshot é identificado por processo, `corpus_version`, IDs dos chunks e SHA-256 de cada texto. Uma alteração desse conjunto exige exportar e indexar novamente. Uma consulta a um escopo ausente ou uma resposta incompatível gera HTTP 503 com `storage_unavailable`. Para uma consulta atendida sem candidatos, a Tool retorna 200 com `items: []`.
- Os IDs internos no pgvector são derivados do escopo e do ID canônico, de forma que versões e builds possam coexistir. O Backend devolve os IDs canônicos. `page` é a página física do PDF. `start` inclui o primeiro caractere do recorte e `end` exclui o último limite no texto da página limpa.
- `process_id` e `corpus_version` vêm da execução autenticada. Os argumentos públicos de `buscar_documentos` são `query` e `limit`. A leitura por documento e páginas continua em `ler_documento`. O catálogo canônico e seu `catalog_version()` permanecem os mesmos.
- A busca literal segue como padrão da [ADR 012](../../../docs/05-decisoes/012-importacao-rag-busca-literal.md). Habilitar ranking requer configuração explícita da versão. Para o benchmark oficial, Documentos, Backend e Metodologia precisam revisar o comportamento e congelar corpus, perfil, modo e descrição do catálogo antes da coleta pareada.
- Declare `complete`, `partial` ou `unknown` com base na exportação autorizada. O importador registra páginas omitidas e reduz para `partial` quando há perda de texto. O manifesto contém identificadores e hashes. O snapshot contém o texto dos chunks e deve ficar em armazenamento privado, assim como o PDF e o JSONL real.

## Preparar um corpus autorizado

Use dois bancos separados em ambiente experimental. O Backend usa suas migrações Alembic e `DATABASE_URL`. O RAG usa PostgreSQL com pgvector 0.8 ou posterior e `RAG_DATABASE_URL`. Os comandos a seguir usam PowerShell e partem da raiz do repositório, exceto onde indicado.

Para reproduzir o corpus sintético de desenvolvimento, gere o PDF e as perguntas dentro de um diretório privado. Em `pipelines/RAG-main/RAG-main`, com o ambiente do RAG instalado:

```powershell
$pasta = Join-Path $env:TEMP 'sei-rag-validacao'
uv run --locked python -m scripts.reference_fixture $pasta
uv run --locked python -m scripts.build_index --prepare-only "$pasta/sei-sintetico.pdf" --processed "$pasta/processados" --reports "$pasta/diagnosticos"
```

Na raiz, aponte `DATABASE_URL` para o banco local do Backend e informe o caminho produzido pelo parser. Para a fixture acima, a versão nomeada abaixo coincide com as consultas geradas.

```powershell
$versao = 'sei-referencia-sintetica-v1'
$jsonl = Get-ChildItem "$pasta/processados" -Recurse -Filter '*.documentos.jsonl' | Select-Object -First 1
uv run --locked python -m scripts.import_rag_export $jsonl.FullName --corpus-version $versao --requirements-version ref-v1 --title 'Validação sintética' --completeness complete
uv run --locked python -m scripts.corpus_manifest $versao --output "$pasta/manifesto.json"
uv run --locked python -m scripts.export_rag_corpus $versao --output "$pasta/snapshot.json"
```

Para derivar a versão, use `--derive-version` no lugar de `--corpus-version` e copie a versão gerada para o manifesto, a configuração e as perguntas. O ID `sei-<SHA-256>` inclui os hashes dos registros originais do parser, o perfil de importação, a versão de requisitos, o título e a completude declarada. Registre também o SHA-256 de cada PDF autorizado no inventário privado. Os comandos de exportação e relatório exigem caminhos novos para preservar execuções anteriores.

## Servir e validar

Em `pipelines/RAG-main/RAG-main`, configure `RAG_DATABASE_URL` para o PostgreSQL do RAG e execute:

```powershell
uv sync --locked --extra models
uv run --locked --extra models python -m scripts.index_backend_corpus "$pasta/snapshot.json"
uv run --locked --extra models uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8010 --no-access-log
```

Na raiz, configure `DATABASE_URL` para o Backend. Use `keyword`, `dense`, `hybrid` ou `hybrid_rerank` em `BACKEND_RAG_MODE`. Módulos e modelos de recuperação permanecem no processo RAG. O endereço aceito pelo Backend é HTTP em loopback e o timeout de consulta é de 35 segundos.

```powershell
$env:BACKEND_RAG_URL = 'http://127.0.0.1:8010'
$env:BACKEND_RAG_CORPUS_VERSION = $versao
$env:BACKEND_RAG_MODE = 'hybrid'
uv run --locked python -m scripts.dev serve
```

Em outro terminal, use as identidades de desenvolvimento provisionadas no Backend com concessão para aquele processo e corpus. Confira o [roteiro do Backend](../../../docs/04-operacoes/corpus-referencia.md) e a [provisão de operador, worker e checklist](../../../scripts/README.md). Preencha `VERIFY_OPERATOR_TOKEN` e `VERIFY_WORKER_TOKEN` no ambiente privado e rode:

```powershell
uv run --locked python -m scripts.verify_reference_queries "$pasta/consultas.json" --url http://127.0.0.1:8000 --limit 5 --report "$pasta/resultado-hibrido.json"
```

O verificador mede o HTTP da Tool, registra a posição de cada evidência esperada e confirma as páginas por leitura autorizada. As sondas são encerradas como `failed` no Backend porque não há inferência nem `ExperimentRun`. O resultado da recuperação fica no relatório. Repita com os mesmos termos e K, reiniciando somente o Backend para mudar o modo e aquecendo o modelo antes das medições. Use novos arquivos de relatório a cada rodada. Perguntas abertas e gabaritos cegos ficam com a Metodologia e fora do contexto de recuperação.

## Limites operacionais

Use a API RAG apenas em loopback num ambiente autorizado. O protocolo local usa `corpus_scope` e devolve IDs internos ao Backend. Os agentes recebem exclusivamente o contrato canônico pela API autenticada. Indexação ocorre antes da consulta. A Tool lê os textos e IDs do processo em escopo para conferir a impressão digital, o que precisa ser medido em corpora maiores. A busca densa pode retornar evidência relacionada mesmo quando a pergunta fica sem resposta no corpus. Um chunk retornado comprova o recorte original, e sua relevância continua sujeita à avaliação.
