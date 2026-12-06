"""Backup binário sem redirecionamento de shell e restauração verificada em banco novo de teste."""

import argparse
import hashlib
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "public"
# Controle do Alembic: comparado à parte, não entra na lista de tabelas de dados.
VERSION_TABLE = "alembic_version"
SEPARATOR = "|"


# --- Funções puras (testáveis sem Docker) -------------------------------------------------


def quote_identifier(name: str) -> str:
    """Identificador SQL entre aspas duplas, com aspas internas duplicadas."""
    return '"' + name.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def list_tables_sql(schema: str = SCHEMA) -> str:
    """Tabelas base do schema, sem a de controle do Alembic."""
    return (
        "SELECT table_name FROM information_schema.tables "
        f"WHERE table_schema = {quote_literal(schema)} AND table_type = 'BASE TABLE' "
        f"AND table_name <> {quote_literal(VERSION_TABLE)} ORDER BY table_name"
    )


def snapshot_sql(tables: list[str], schema: str = SCHEMA) -> str:
    """Uma consulta que devolve (tabela, contagem, md5) por tabela.

    O hash ordena pelo texto da linha, então independe da ordem física e de a chave primária
    ser simples ou composta. Com zero linhas o hash é o md5 da string vazia.
    """
    if not tables:
        raise ValueError("Nenhuma tabela para comparar.")
    parts = [
        f"SELECT {quote_literal(name)} AS tabela, count(*)::bigint AS linhas, "
        f"md5(coalesce(string_agg(t::text, '{SEPARATOR}' ORDER BY t::text), '')) AS hash "
        f"FROM {quote_identifier(schema)}.{quote_identifier(name)} AS t"
        for name in tables
    ]
    return " UNION ALL ".join(parts) + " ORDER BY 1"


def parse_psql_rows(output: str) -> list[tuple[str, ...]]:
    """Converte a saída `psql -At -F '|'` em tuplas, ignorando linhas vazias."""
    return [tuple(line.split(SEPARATOR)) for line in output.splitlines() if line.strip()]


def parse_snapshot(rows) -> dict[str, tuple[int, str]]:
    """Linhas (tabela, contagem, hash) -> {tabela: (contagem, hash)}."""
    return {str(name): (int(count), str(digest)) for name, count, digest in rows}


def compare_snapshots(
    source: dict[str, tuple[int, str]], copy: dict[str, tuple[int, str]]
) -> list[str]:
    """Divergências entre origem e cópia; lista vazia significa idênticas."""
    problems = []
    for name in sorted(source.keys() - copy.keys()):
        problems.append(f"tabela ausente na cópia: {name}")
    for name in sorted(copy.keys() - source.keys()):
        problems.append(f"tabela inesperada na cópia: {name}")
    for name in sorted(source.keys() & copy.keys()):
        (source_count, source_hash), (copy_count, copy_hash) = source[name], copy[name]
        if source_count != copy_count:
            problems.append(f"{name}: contagem {source_count} (origem) != {copy_count} (cópia)")
        elif source_hash != copy_hash:
            problems.append(f"{name}: hash de conteúdo difere com {source_count} linhas")
    return problems


def compare_revisions(source: str | None, copy: str | None) -> list[str]:
    if source is None or copy is None or source != copy:
        return [f"alembic_version: {source!r} (origem) != {copy!r} (cópia)"]
    return []


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def format_record(
    *,
    started_at: datetime,
    server_version: str,
    revision: str | None,
    dump_sha256: str,
    dump_bytes: int,
    duration_seconds: float,
    tables: int,
    problems: list[str],
) -> str:
    """Linha JSON de registro do teste. Não recebe nem emite credenciais ou conteúdo."""
    record = {
        "date_utc": started_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "postgres_version": server_version,
        "alembic_revision": revision,
        "dump_sha256": dump_sha256,
        "dump_bytes": dump_bytes,
        "duration_seconds": round(duration_seconds, 1),
        "tables_compared": tables,
        "result": "ok" if not problems else "falha",
        "problems": problems,
    }
    return json.dumps(record, ensure_ascii=False, sort_keys=True)


# --- Execução via Compose ----------------------------------------------------------------


def run_psql(compose, sql: str, database: str | None = None) -> str:
    """Executa SQL com psql no contêiner do banco; sem `database`, usa o banco original."""
    target = '"$2"' if database else '"$POSTGRES_DB"'
    arguments = ["sh", sql] + ([database] if database else [])
    result = subprocess.run(
        [
            *compose,
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            f'psql -U "$POSTGRES_USER" -d {target} -At -F "|" -v ON_ERROR_STOP=1 -c "$1"',
            *arguments,
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=600,
    )
    return result.stdout


def read_state(compose, database: str | None) -> tuple[dict[str, tuple[int, str]], str | None]:
    """Contagens/hashes de todas as tabelas de dados e a revisão do Alembic."""
    names = [row[0] for row in parse_psql_rows(run_psql(compose, list_tables_sql(), database))]
    snapshot = parse_snapshot(parse_psql_rows(run_psql(compose, snapshot_sql(names), database)))
    revisions = parse_psql_rows(
        run_psql(compose, f"SELECT version_num FROM {VERSION_TABLE}", database)
    )
    return snapshot, revisions[0][0] if revisions else None


def restore_test(compose, dump: Path, keep: bool) -> list[str]:
    started_at = datetime.now(UTC)
    clock = time.perf_counter()
    target = "restore_check_" + uuid4().hex[:12]
    dump_sha256 = sha256_file(dump)
    created = False
    problems: list[str] = []
    snapshot: dict[str, tuple[int, str]] = {}
    revision = None
    server_version = "desconhecida"
    try:
        subprocess.run(
            [*compose, "exec", "-T", "db", "sh", "-c", 'createdb -U "$POSTGRES_USER" "$1"']
            + ["sh", target],
            cwd=ROOT,
            check=True,
            timeout=120,
        )
        created = True
        with dump.open("rb") as source:
            subprocess.run(
                [
                    *compose,
                    "exec",
                    "-T",
                    "db",
                    "sh",
                    "-c",
                    'pg_restore -U "$POSTGRES_USER" -d "$1" --no-owner '
                    "--no-privileges --exit-on-error",
                    "sh",
                    target,
                ],
                cwd=ROOT,
                stdin=source,
                check=True,
                timeout=3600,
            )
        server_version = run_psql(compose, "SHOW server_version", target).strip()
        source_state, source_revision = read_state(compose, None)
        snapshot, revision = read_state(compose, target)
        problems = compare_revisions(source_revision, revision) + compare_snapshots(
            source_state, snapshot
        )
    finally:
        if created and not keep:
            subprocess.run(
                [*compose, "exec", "-T", "db", "sh", "-c"]
                + ['dropdb -U "$POSTGRES_USER" --if-exists "$1"', "sh", target],
                cwd=ROOT,
                check=True,
                timeout=120,
            )
    print(
        format_record(
            started_at=started_at,
            server_version=server_version,
            revision=revision,
            dump_sha256=dump_sha256,
            dump_bytes=dump.stat().st_size,
            duration_seconds=time.perf_counter() - clock,
            tables=len(snapshot),
            problems=problems,
        )
    )
    if keep and created:
        print(f"Banco de teste preservado (--keep): {target}. Remova após a inspeção.")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "restore-test"])
    parser.add_argument("file", type=Path)
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--project-name")
    parser.add_argument(
        "--keep", action="store_true", help="restore-test: não remove o banco restore_check_*."
    )
    args = parser.parse_args()
    compose = ["docker", "compose", "--env-file", args.env_file, "-f", "infra/compose.yml"]
    if args.project_name:
        compose += ["--project-name", args.project_name]
    try:
        if args.operation == "backup":
            args.file.parent.mkdir(parents=True, exist_ok=True)
            # Modo exclusivo: jamais sobrescrever um backup anterior.
            with args.file.open("xb") as output:
                subprocess.run(
                    [
                        *compose,
                        "exec",
                        "-T",
                        "db",
                        "sh",
                        "-c",
                        'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
                        "-Fc --no-owner --no-privileges",
                    ],
                    cwd=ROOT,
                    stdout=output,
                    check=True,
                )
            print(f"Backup concluído: {args.file}. Confirme com restore-test.")
        else:
            problems = restore_test(compose, args.file, args.keep)
            if problems:
                parser.exit(
                    1,
                    "Restauração divergente da origem (se o banco recebeu escritas depois do "
                    "dump, divergências são esperadas; refaça o backup com gravações paradas):\n"
                    + "\n".join(problems)
                    + "\n",
                )
    except (OSError, subprocess.SubprocessError) as exc:
        parser.exit(
            1,
            f"Falha de backup/restauração: {exc}. "
            "Arquivo parcial ou banco de teste pode permanecer; não use como backup validado.\n",
        )


if __name__ == "__main__":
    main()
