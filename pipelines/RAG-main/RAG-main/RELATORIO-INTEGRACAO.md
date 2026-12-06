# Validação da integração RAG e Tools

06/12/2026 · Branch `task/documentos-parser-sei`.

## Estado anterior e incorporação

A `origin/main` em `bbd9fbd` já continha os PRs #11, #12, #13, #14, #15 e #18. O RAG já fazia extração, parsing, chunking, embeddings, indexação, busca lexical e vetorial, fusão RRF, reranking e diagnóstico. O Backend já importava o JSONL do parser, gerava chunks canônicos e tinha seis Tools autenticadas, catálogo comum, migrações e busca literal. A ADR 012 mantinha o ranking fora da coleta padrão.

O merge `94bce09` incorporou `origin/main` na branch selecionada sem conflitos. O ponto anterior ficou em `backup/documentos-parser-sei-pre-main-2503dc2`. Os commits do RAG já eram ancestrais da main remota e os arquivos do RAG permaneceram idênticos na incorporação. Nenhuma outra branch de equipe foi mesclada.

## Implementação

- `buscar_documentos` continua aceitando o `ToolContext`, `query` e `limit` canônicos. A versão configurada pode usar o ranking do RAG local. O Backend aplica o escopo autorizado, solta o lock durante a consulta e reautoriza antes de devolver os chunks armazenados no corpus original.
- O snapshot privado usa uma impressão digital do processo, versão, IDs e textos. O indexador reaproveita os módulos RAG e conserva a relação com os IDs canônicos. `ler_documento`, autenticação, chamadas auditadas e escritas seguem os fluxos existentes. O catálogo padrão continua literal durante a coleta conforme a ADR 012.
- O importador aceita `--derive-version`. O manifesto existente continua registrando hashes por documento, chunks, páginas e completude. O verificador existente passa a registrar posições, métricas e latência em relatório privado.

## Consultas sobre o PDF sintético

O loader e o parser extraíram **10 páginas de 2 documentos**. A importação produziu **10 chunks**. Na segunda importação o Backend gravou zero chunks. O índice do RAG gerou 10 embeddings e reutilizou os 10 na segunda execução. O manifesto registrou completude `complete` para esta fixture. A segunda geração do manifesto produziu bytes idênticos.

| Artefato verificado | SHA-256 |
| --- | --- |
| PDF sintético desta execução | `edc1d0abe547a898e2f9a5373cd1c54a4c9adcc0e42e83a8e3c6046aee7625a7` |
| JSONL de documentos do parser | `040d1de9130aaf251517dd8f41bac0d410fc12f4ebaf0ca937a4eced0c1ae9ca` |
| Hash canônico do corpus | `ac580d92e61817b31715b3e689877916d12ce7ee327aecc9762ea027e1f177a5` |
| Snapshot privado usado para indexar | `11a639a04f2f372e4bd8a74e51bb19309b666797f16c687c603ec16e1d4e21f1` |

Versão derivada `sei-5cc216c4f571d324430214ecb8041f0653b07e5bc5c52dda7bbe3d8ac317e9b8`. Perfil em CPU com BGE-M3 e BGE-Reranker-v2-M3 nas revisões fixadas em `app/config.py`. K igual a 5, 20 candidatos no híbrido, constante RRF 60. As medianas incluem HTTP da Tool, com modelos aquecidos. O gabarito foi escrito para o PDF sintético e conferido por `ler_documento`. Cada coluna de modo lista a posição de cada fonte esperada, na ordem em que as fontes aparecem na coluna anterior. Os arquivos privados de `--report` registram os resultados em ordem e os tempos individuais.

| Consulta | Fonte esperada, offsets [início:fim] | Lexical | Densa | Híbrida | Reranking |
| --- | --- | ---: | ---: | ---: | ---: |
| SEI-REF-01 · protocolo azul | SEI-91000001 p.1 [0:61], SEI-91000002 p.6 [0:64] | 2, 1 | 2, 1 | 2, 1 | 1, 2 |
| SEI-REF-02 · oficina de cerâmica | SEI-91000001 p.2 [0:56] | 1 | 1 | 1 | 1 |
| SEI-REF-03 · sementes de maracujá | SEI-91000001 p.3 [0:52] | 1 | 1 | 1 | 1 |
| SEI-REF-04 · prateleira de cedro | SEI-91000001 p.4 [0:57] | 1 | 1 | 1 | 1 |
| SEI-REF-05 · código âmbar | SEI-91000001 p.5 [0:50] | 1 | 1 | 1 | 1 |
| SEI-REF-06 · equipe Aurora | SEI-91000002 p.6 [0:64] | 1 | 1 | 1 | 1 |
| SEI-REF-07 · código safira | SEI-91000002 p.7 [0:51] | 1 | 1 | 1 | 1 |
| SEI-REF-08 · quinze de setembro | SEI-91000002 p.8 [0:60] | 1 | 1 | 1 | 1 |
| SEI-REF-09 · acopladores de bronze | SEI-91000002 p.9 [0:58] | 1 | 1 | 1 | 1 |
| SEI-REF-10 · vitrais do auditório | SEI-91000002 p.10 [0:54] | 1 | 1 | 1 | 1 |

| Modo | Consultas conferidas | Hit Rate@5 | Recall@5 | MRR@5 | Mediana |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lexical em português | 10/10 | 1,00 | 1,00 | 1,00 | 38 ms |
| Densa | 10/10 | 1,00 | 1,00 | 1,00 | 161 ms |
| Híbrida | 10/10 | 1,00 | 1,00 | 1,00 | 173 ms |
| Híbrida com reranking | 10/10 | 1,00 | 1,00 | 1,00 | 1.169 ms |

Na API autenticada, uma consulta retornou dois documentos com a mesma ordem em duas chamadas. Pergunta fora do corpus retornou lista vazia em modo lexical. Documento ausente retornou 404, identificadores inválidos retornaram 422 e processo sem autorização retornou 403. Uma evidência recuperada serviu para registrar pendência. A repetição devolveu o mesmo artefato com `replayed=true`.

Os workers Hermes e LangGraph também executaram uma consulta híbrida através do `RunBridge` e do Backend HTTP local, com respostas de uma LLM sintética em loopback. As duas execuções terminaram como `succeeded`, gravaram o registro experimental, receberam a mesma ordem de evidências e registraram a versão de catálogo `f419b756f28a47ace8f413ddc7204c66f9e30059991ba8e9b664d05100e77e2c`. A execução confirma a integração dos adaptadores e a paridade de fontes.

## Testes e próximos passos

A verificação antes da implementação, após o merge, passou com 803 testes da raiz e 18 skips de ambiente. A suíte RAG sem PostgreSQL passou com 65 testes e 4 skips. A validação final do RAG usou PostgreSQL 16 com pgvector 0.8.2 e passou com 70 testes. A integração HTTP usou PostgreSQL 17 no Backend e PostgreSQL 16 com pgvector no RAG, com os dois serviços em loopback. A [sequência de reprodução](INTEGRACAO-TOOLS.md) registra comandos e configurações.

| Verificação | Resultado |
| --- | --- |
| `uv run --locked python -m scripts.dev check` | 824 aprovados, 4 skips de ambiente. Ruff, validador e Import Linter aprovados. O mypy continuou informando os 14 erros já presentes na baseline. |
| `uv run --locked python -m pytest -q` no diretório RAG | 70 aprovados com `RAG_TEST_DATABASE_URL` e pgvector. |
| `uv run --locked python -m scripts.dev test-backend` | 600 aprovados em PostgreSQL 17 no banco temporário com ICU `en-US`. |
| `uv run --locked python -m scripts.dev test-integration` | 83 aprovados no mesmo PostgreSQL 17, incluindo o proxy I3 com as dependências do portal instaladas. |
| `uv run --locked python -m scripts.dev demo` | Execução padrão concluída com resultado, fonte e registro experimental em banco descartável. |
| `docker compose config --quiet` | Configuração de Backend e RAG aprovada com variáveis sintéticas. |
| Suíte Backend com PostgreSQL 17 e locale `C` | 598 aprovados. A asserção de `ILIKE` com acentos falhou. O mesmo SQL retornou o esperado em banco de teste com ICU `en-US`. |

O Docker Engine estava indisponível. Os dois serviços PostgreSQL foram iniciados em clusters nativos e descartáveis para os testes. O erro inicial do verificador ao encerrar uma sonda como `succeeded` foi corrigido no próprio verificador, pois o Backend exige `ExperimentRun` para sucesso científico. A rodada final encerrou as sondas técnicas e manteve os resultados das 40 consultas.

Faltam a autorização e a higienização do corpus definitivo, a validação humana do gabarito real e a homologação com OpenRouter. A fixture sintética mede contrato, rastreabilidade e comportamento da recuperação. A comparação científica de relevância depende de corpus autorizado e referências anotadas. Há exportações reais legadas já rastreadas no histórico e elas foram preservadas. A equipe pode continuar com OCR nas páginas sem texto, revisão de completude, medição do custo de conferência da impressão digital em escala e congelamento do perfil com Metodologia e Backend. O conjunto cego permanece fora da indexação.
