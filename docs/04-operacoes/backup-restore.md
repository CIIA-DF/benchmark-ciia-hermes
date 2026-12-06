# Backup e restauração

Procedimento preparado para Compose; requer Docker e banco em execução. Artefatos ficam fora do Git. Definir responsável, frequência (sugestão inicial: antes de cada implantação e diariamente durante coleta), retenção, destino externo criptografado e teste periódico antes de usar dados reais.

## Criar e testar uma cópia

Na raiz, escolha nome novo para cada backup:

```sh
uv run --locked python -m scripts.database_backup backup backups/piloto-2026-09-29.dump
uv run --locked python -m scripts.database_backup restore-test backups/piloto-2026-09-29.dump
```

O script usa pg_dump em formato custom e fluxo binário, inclusive no PowerShell. Recusa sobrescrever arquivo existente. A restauração cria o banco novo `restore_check_<id>`, restaura com `pg_restore --exit-on-error` e verifica a cópia contra o banco original:

- lista todas as tabelas base do schema `public` em `information_schema.tables` (menos `alembic_version`), sem lista fixa; tabelas novas entram sozinhas na comparação;
- compara, tabela a tabela, contagem de linhas e hash de conteúdo (`md5` das linhas ordenadas pelo texto da linha), além de tabelas ausentes ou inesperadas;
- compara `alembic_version` da origem e da cópia;
- sai com código diferente de zero e lista as divergências se algo não bater;
- remove o banco `restore_check_*` ao final, com sucesso ou falha, exceto com `--keep` (útil para inspecionar; nesse caso a limpeza fica com Infra);
- imprime uma linha JSON de registro com data (UTC), versão do PostgreSQL, revisão do Alembic, SHA-256 e tamanho do dump, duração, número de tabelas comparadas, resultado e divergências. Não contém credenciais nem conteúdo de linhas.

Original e volume permanecem intactos. A comparação é com o banco original no momento do teste: se houve gravações depois do dump, divergências são esperadas; faça o backup e o teste com gravações paradas (agentes e workers pausados). Por isso, conecte também uma instância isolada do backend à cópia (use `--keep`) para validar consultas e `GET /ready`. Guarde a linha de registro junto do dump, com o commit implantado; mantenha .env/chaves fora do dump e com backup privado separado.

Falha pode deixar arquivo parcial; o script sinaliza isso. Não considere a cópia válida até restaurar com sucesso e sem divergências. O script nunca aponta a limpeza ao banco original: remove apenas o nome `restore_check_<id>` que ele mesmo criou.

## Cobertura em CI

`tests/integration/test_backup_restore.py` tem testes puros (SQL gerado, comparação, formato do registro) que rodam em qualquer máquina e um ciclo completo que só roda quando `TEST_DATABASE_URL` é PostgreSQL e há Docker (imagem `postgres:17`) ou `pg_dump` 17 local; caso contrário é ignorado com o motivo. No job `integration` do CI, o ciclo popula as tabelas do backend com dados sintéticos pela API, executa `pg_dump -Fc` do schema isolado do teste, restaura em banco novo com `pg_restore --exit-on-error`, compara contagem e hash de todas as tabelas e a revisão do Alembic, e confirma que um backend sobre a cópia responde `GET /ready` na revisão head. Isso cobre a mecânica do procedimento, não o ambiente real: o `restore-test` por Compose ainda precisa ser executado pela Infra em cada ambiente.

## Recuperação real

Parar gravações/agentes; preservar backup do estado atual; restaurar em banco novo; confirmar compatibilidade de schema/versão; executar saúde e consultas; só então, com autorização, apontar serviços para a cópia. Não restaurar por cima do banco ativo. Registrar perda potencial de dados desde o backup e coordenar reexecução experimental.

Scripts foram preparados localmente; execução contra PostgreSQL/Compose precisa de ambiente Docker. [pg_dump oficial](https://www.postgresql.org/docs/17/app-pgdump.html) e [pg_restore](https://www.postgresql.org/docs/17/app-pgrestore.html).
