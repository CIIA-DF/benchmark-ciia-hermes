# Indicadores de observabilidade — bloco O

Data: 06/12/2026. Estado: definições propostas pelo Backend, **pendentes de aceite da Metodologia** (#24). Implementação em [`scripts/indicators.py`](../../scripts/indicators.py); issue #27. Origem do plano: item "O" de [backend-plano-blocos.md](../02-arquitetura/backend-plano-blocos.md) e [observabilidade orientada a decisões](observabilidade-decisoes-backend-2026-10-29.md).

## Uso

```powershell
uv run --locked python -m scripts.export_chat --kind all --output results/execucoes-v2.jsonl
uv run --locked python -m scripts.indicators results/execucoes-v2.jsonl
uv run --locked python -m scripts.indicators results/execucoes-v2.jsonl --by executor   # ou --by task
```

O script lê **somente** o JSONL v2 ([formato](exportacao-canonica.md)), sem banco nem rede, e imprime JSON. Cada indicador traz `value`, `numerator`, `denominator`, `unit` e `gaps` (contagem por motivo); quando `value` é `null`, há `null_reason`. Linha com `export_version` diferente de `"2"` ou JSON inválido encerra com código 1 e mensagem em stderr. Com `--by`, o mesmo cálculo é repetido por `executor` ou por `observed.task_metadata.task_id` em `groups`.

## Regras gerais

- **Ausência não é zero.** Dado que falta vira lacuna contada em `gaps`; denominador 0 dá `value: null`, nunca 0. Zero só aparece quando o numerador é 0 sobre denominador positivo.
- **HTTP 200 não é sucesso metodológico.** Os indicadores 1 a 4 medem o que o servidor registrou (operação). Sucesso verificado é `evaluated.verified_success`, hoje sempre `null` na exportação.
- **Não somar durações paralelas.** Nenhum indicador soma durações; só há contagens e proporções. Latência fica fora deste dicionário.
- **Não somar `observed.legacy_tool_stages` com tentativas físicas.** O ledger legado conta etapas, não requisições. Ele não entra em nenhum numerador ou denominador.
- **Run sem tentativas físicas** (legado, anterior à migração 0006) não gera sucesso nem falha: as chamadas lógicas dele viram lacuna (`chamadas_sem_tentativa_fisica`).
- **Desfecho conhecido de uma tentativa:** `http_status` não nulo ou `response_state = "interrupted"`. Tentativa `started` sem status (coleta final perdida) tem desfecho desconhecido: é lacuna, não falha.
- Tentativa **bem-sucedida** = `http_status` entre 200 e 299. Tentativa **com erro** = `http_status` ≥ 400 ou `response_state = "interrupted"`. Os demais códigos (1xx, 3xx) têm desfecho conhecido e não são erro nem sucesso.
- Ligação chamada lógica ↔ tentativas: dentro da mesma linha, `observed.logical_calls[].tool_call_id` = `observed.physical_attempts[].tool_call_id`, tentativas ordenadas por `started_at`. Tentativa com `tool_call_id` sem chamada lógica correspondente (ex.: recusada antes da identificação) entra no indicador 2, não no 1, e é contada em `tentativas_sem_chamada_logica`.

## Dicionário

Caminhos são relativos a uma linha do JSONL v2.

### 1. Sucesso lógico (operacional) da chamada

- **Unidade:** fração de chamadas lógicas.
- **Numerador:** chamadas lógicas (`observed.logical_calls[]`) com ≥ 1 tentativa (`observed.physical_attempts[]`, mesmo `tool_call_id`) com `http_status` 2xx.
- **Denominador:** numerador + chamadas lógicas sem nenhum 2xx cujas tentativas têm todas desfecho conhecido (falha lógica).
- **Lacunas (`gaps`):** `chamadas_sem_tentativa_fisica` (legado ou sem registro); `chamadas_sem_desfecho_conhecido` (sem 2xx e com tentativa de desfecho desconhecido: podem ter dado certo); `tentativas_sem_chamada_logica`.
- **Limitações:** operacional. Um 2xx não prova que a resposta serve à tarefa. Uma chamada com tentativa 2xx após falha conta como sucesso (a falha aparece no indicador 3). A taxa depende do que o agente tentou; não mede chamadas que nunca chegaram ao servidor (indicador 7).

### 2. Erro por tentativa física

- **Unidade:** fração de tentativas físicas.
- **Numerador:** tentativas com `http_status` ≥ 400 ou `response_state = "interrupted"`.
- **Denominador:** tentativas com desfecho conhecido.
- **Lacunas:** `tentativas_sem_desfecho` (contadas à parte, nunca no numerador).
- **Limitações:** `observed.physical_attempts` é o conjunto de registros atribuídos a runs naquele snapshot, não o total de requisições à API (`history_precision.total_physical_requests` é `null`). Códigos de erro de domínio (404, 409, 422) e de infraestrutura (503) entram juntos; a causa se classifica a partir de `code` e da [classificação de melhoria](observabilidade-decisoes-backend-2026-10-29.md), fora do script. `client_received` não é usado: `null` não significa falha.

### 3. Recuperação por retry

- **Unidade:** fração de chamadas lógicas com falha.
- **Numerador:** chamadas lógicas com uma tentativa com erro seguida (por `started_at`) de tentativa 2xx.
- **Denominador:** chamadas lógicas com ≥ 1 tentativa com erro (desfecho conhecido).
- **Lacunas:** `chamadas_com_tentativa_sem_desfecho` (a chamada entra nos números, mas há tentativa sem desfecho que pode alterar o resultado).
- **Limitações:** o export não distingue erro transitório de permanente; 404/409/422 raramente se recuperam e puxam a taxa para baixo. Ler a taxa junto com os `http_status` das primeiras falhas antes de mudar retry ou timeout. Recuperação não implica ausência de duplicação de efeito: ver indicador 4 e replays.

### 4. Efeito confirmado (escritas)

- **Unidade:** fração de chamadas lógicas de escrita.
- **Numerador:** chamadas lógicas de `registrar_pendencia` ou `salvar_minuta` com ≥ 1 fase `effect_confirmed` em alguma tentativa (`observed.physical_attempts[].phases[]`).
- **Denominador:** escritas com tentativa física, exceto as sem efeito e com tentativa de desfecho desconhecido (essas ficam como lacuna).
- **À parte (não somar ao numerador):** `confirmed_with_original_effect` (alguma fase com `replayed = false`), `confirmed_only_by_replay` (todas as fases confirmadas são replays), `replay_phases` (total de fases com `replayed = true`).
- **Relação com artefatos:** `phases[].artifact_id` deve existir em `observed.artifacts[].artifact_id`; a divergência aparece em `fases_com_artefato_fora_da_exportacao`.
- **Lacunas:** `escritas_sem_tentativa_fisica`, `escritas_sem_desfecho_conhecido`, `fases_com_artefato_fora_da_exportacao`.
- **Limitações:** efeito confirmado é a persistência de recibo/artefato, não qualidade da minuta nem entrega ao cliente. Escrita recusada (409, 422...) fica no denominador sem efeito, que é o resultado correto. O script não recalcula hash nem lê o payload.

### 5. Runs encerradas sobre iniciadas

- **Unidade:** fração de runs.
- **Numerador:** runs com `observed.started_at` não nulo e `observed.status` em `succeeded`, `failed` ou `timed_out`.
- **Denominador:** runs com `observed.started_at` não nulo.
- **Distribuição (`distribution`):** contagem por `observed.status` (`succeeded`, `failed`, `timed_out`, `running`, `queued`, `outros`) entre os runs iniciados; runs ainda ativos aparecem em `running`.
- **Lacunas:** `runs_na_fila_sem_inicio` (`queued`, fora do denominador), `runs_encerrados_sem_inicio` (ex.: expirados na fila), `runs_com_status_desconhecido`.
- **Limitações:** `succeeded` é o estado persistido do run, não sucesso verificado. Foto do snapshot: um run ativo hoje pode estar encerrado numa nova exportação. Não filtra por `kind`; usar os filtros do exportador.

### 6. Iterações por tarefa

- **Unidade:** chamadas lógicas por run (mediana e p95, método do posto mais próximo). `value` é `{"median", "p95"}`; `numerator` é o total de chamadas lógicas e `denominator`, o número de runs.
- **Fonte:** `len(observed.logical_calls)` de cada run encerrado (`succeeded`, `failed`, `timed_out`). Agrupamento por tarefa com `--by task` (`observed.task_metadata.task_id`) e por executor com `--by executor` (`executor`).
- **Lacunas:** `runs_ativos_excluidos` (contagem incompleta); `runs_legados_sem_chamada_logica` (só há `legacy_tool_stages`).
- **Limitações:** run encerrado sem chamada tem 0 legítimo. Contagem de chamadas lógicas não mede esforço nem qualidade; sem vínculo causal entre chamadas não se infere loop. Com poucos runs por grupo, p95 coincide com o máximo; reportar o tamanho da amostra (`denominator`).

### 7. Chamadas não observadas (P10)

- **Unidade:** fração das chamadas tentadas pelo agente.
- **Numerador:** soma de `content.parameters.unobserved_tool_calls`.
- **Denominador:** numerador + soma de `len(declared.experiment.tool_calls)` (chamadas declaradas que o servidor reconciliou).
- **Fonte:** só existe com `--include-content` no export, porque `parameters` é livre e fica em `content.parameters`.
- **Lacunas:** `sem_conteudo` (run sem `content`); `sem_experimento_declarado`; `parametro_ausente`; `parametro_invalido` (não inteiro ou negativo). Se **nenhum** run tem `content`, `value` é `null` com `null_reason = "export sem --include-content"`.
- **Limitações:** é declaração do cliente (`ToolClient`/`RunBridge`); o servidor não tem como confirmar uma chamada que nunca chegou a ele. Só runs de benchmark com resultado de experimento têm a contagem. Exportar com conteúdo exige armazenamento privado.

## Resumo

| # | Indicador | Numerador | Denominador | Origem principal | Sem dado |
| --- | --- | --- | --- | --- | --- |
| 1 | Sucesso lógico | chamadas lógicas com tentativa 2xx | com 2xx + falhas com desfecho conhecido | `observed.logical_calls`, `observed.physical_attempts[].http_status` | `null`; sem tentativa/desfecho em `gaps` |
| 2 | Erro por tentativa | tentativas ≥ 400 ou `interrupted` | tentativas com desfecho conhecido | `observed.physical_attempts[].http_status`, `response_state` | sem desfecho em `gaps` |
| 3 | Recuperação por retry | chamadas com falha seguida de 2xx | chamadas com ≥ 1 falha | idem, ordenado por `started_at` | `null` se nenhuma falha |
| 4 | Efeito confirmado | escritas com `effect_confirmed` | escritas avaliáveis | `observed.physical_attempts[].phases`, `observed.artifacts` | `null` sem escritas; replays à parte |
| 5 | Runs encerradas | runs iniciados em estado terminal | runs com `observed.started_at` | `observed.status`, `observed.started_at` | `null` sem iniciados; fila em `gaps` |
| 6 | Iterações por tarefa | chamadas lógicas (total) | runs encerrados | `observed.logical_calls`, `observed.task_metadata.task_id`, `executor` | `null`; ativos/legado em `gaps` |
| 7 | Chamadas não observadas | `content.parameters.unobserved_tool_calls` | esse valor + `declared.experiment.tool_calls` | `content.parameters`, `declared.experiment` | `null`: "export sem --include-content" |

## Proposta (não implementada)

Levar a contagem do P10 para `declared.experiment` (campo próprio, sem exigir `--include-content`) depende do aceite da Metodologia (#24) e de mudança no exportador e no contrato; não foi feito. Até lá o indicador 7 exige conteúdo. Também ficam como proposta, sem instrumentação hoje: transições inválidas, junções com falha parcial e falhas de composição (itens "indicadores adicionais" da observabilidade).

## Pendências

- Aceite da Metodologia sobre as definições (principalmente o que conta como falha lógica, o tratamento de 4xx no indicador 3 e os denominadores).
- Sucesso verificado e custo por sucesso dependem da avaliação independente e da coleta pareada; fora do escopo.
- Latência (fila, execução, p50/p95) não está neste dicionário.

## Análise sintética

Dados **sintéticos**, de um SQLite temporário com corpus fictício; não representam desempenho real e não medem ganho. Ganhos reais dependem da coleta pareada com parâmetros congelados. Montagem: 3 runs de benchmark executados pelo `SimulationAdapter` (como em `scripts/demo.py`), 1 run com chamadas injetadas à mão (leitura válida, três `ler_documento` com `document_id` inexistente e uma escrita `salvar_minuta` repetida com a mesma chave, gerando replay) e 1 run deixado na fila. A geração foi um script descartável fora do repositório; a exportação e o cálculo usam os comandos do projeto:

```powershell
uv run --locked python -m scripts.indicators sintetico.jsonl
uv run --locked python -m scripts.indicators sintetico.jsonl --by task
```

| Indicador | Valor | Numerador / denominador | Observação |
| --- | --- | --- | --- |
| 1. Sucesso lógico | 0,824 | 14 / 17 | as três leituras 404 são as falhas |
| 2. Erro por tentativa | 0,167 | 3 / 18 | 18 tentativas, todas com desfecho |
| 3. Recuperação por retry | 0,0 | 0 / 3 | nenhuma das 3 chamadas com falha foi repetida com êxito |
| 4. Efeito confirmado | 1,0 | 1 / 1 | `replay_phases` = 1 (a repetição foi replay) |
| 5. Runs encerradas | 1,0 | 4 / 4 | 3 `succeeded`, 1 `failed`; 1 run na fila fora do denominador |
| 6. Iterações | mediana 4, p95 5 | 17 / 4 | 1 run ativo excluído |
| 7. Não observadas | `null` | 0 / 0 | "export sem --include-content" |

Por tarefa (`--by task`): `DEV-001` a `DEV-003` têm sucesso lógico 1,0 e erro por tentativa 0,0; `DEV-004` tem sucesso lógico 0,4 (2/5) e erro por tentativa 0,5 (3/6). `DEV-005` (na fila) fica com valores `null`.

**Do indicador à ação (exemplo).** O erro por tentativa se concentra em `DEV-004`: as três tentativas com erro são `ler_documento` com `code = "not_found"` (404) e o retry não recuperou nenhuma (indicador 3 = 0/3). Classificação conforme a [seção de classificação](observabilidade-decisoes-backend-2026-10-29.md), feita aqui pelo autor do exercício, com certeza baixa, baseada só no `http_status` e no `code`: hipótese de **argumentos inválidos** ou **incompatibilidade entre etapas** (o `document_id` não veio do resultado de `buscar_documentos`); não é falha de infraestrutura (sem 5xx) nem de retry. Ação proposta: revisar a descrição e os exemplos de `ler_documento` e a transformação do identificador no adaptador, mantendo a validação estrita, e **não** aumentar retry/backoff, que não ajuda em 404. Critério mensurável de reavaliação: erro por tentativa de `ler_documento` por `task_id` antes e depois, em tarefas pareadas, com as mesmas condições. Neste exercício a ação não foi aplicada nem medida.

## Verificação

- Testes de unidade sobre JSONL sintético: `tests/backend/test_indicators.py` (retry com e sem recuperação, timeout, run ativa, replay, legado sem tentativas físicas, sem conteúdo, denominador zero, versão errada, `--by`).
- Teste ponta a ponta: `tests/backend/test_indicators_export.py` cria runs pela aplicação, exporta com `scripts.export_chat` e confronta numeradores e denominadores com consultas SQL diretas nas tabelas, sem usar o leitor do exportador.
- Ver comandos e resultados no relatório de entrega da tarefa; PostgreSQL 17 e homologação global permanecem no bloco H.
