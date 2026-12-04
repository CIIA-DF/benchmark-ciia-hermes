"""Backup/restauração: funções puras do script e ciclo pg_dump -> pg_restore verificado.

Os testes puros rodam em qualquer máquina. O ciclo completo exige PostgreSQL em
TEST_DATABASE_URL e Docker (imagem postgres:17) ou um pg_dump 17 local; sem isso é ignorado
com o motivo explícito. Todos os dados são sintéticos.
"""

import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, make_url, text

from contracts.models import ToolCallRecord
from scripts.database_backup import (
    SCHEMA,
    VERSION_TABLE,
    compare_revisions,
    compare_snapshots,
    format_record,
    list_tables_sql,
    parse_psql_rows,
    parse_snapshot,
    quote_identifier,
    sha256_file,
    snapshot_sql,
)
from services.backend.app import create_app
from services.backend.migrate import schema_revisions
from tests.backend.test_execution import conversation, send
from tests.backend.test_experiment_runs import body, make_run, real_call
from tests.backend.test_tool_calls import write_body

# Tabelas que o preenchimento sintético precisa deixar com linhas para o teste ter valor.
POPULATED = {
    "processes",
    "documents",
    "chunks",
    "principals",
    "process_permissions",
    "requirements",
    "conversations",
    "messages",
    "runs",
    "run_events",
    "artifacts",
    "tool_calls",
    "worker_presence",
    "administrative_events",
    "experiment_runs",
    "experiment_run_revisions",
}


# --- Funções puras -----------------------------------------------------------------------


def test_list_tables_sql_targets_base_tables_without_alembic_version():
    sql = list_tables_sql()
    assert "information_schema.tables" in sql
    assert f"table_schema = '{SCHEMA}'" in sql
    assert "table_type = 'BASE TABLE'" in sql
    assert f"table_name <> '{VERSION_TABLE}'" in sql
    assert "'x''y'" in list_tables_sql("x'y")


def test_snapshot_sql_covers_every_table_with_count_and_ordered_hash():
    sql = snapshot_sql(["runs", "tool_calls"], schema="s1")
    assert sql.count("UNION ALL") == 1
    for name in ("runs", "tool_calls"):
        assert f'FROM "s1"."{name}" AS t' in sql
    assert sql.count("count(*)") == 2
    assert sql.count("string_agg(t::text, '|' ORDER BY t::text)") == 2
    assert sql.endswith("ORDER BY 1")
    with pytest.raises(ValueError):
        snapshot_sql([])


def test_quote_identifier_escapes_double_quotes():
    assert quote_identifier('a"b') == '"a""b"'


def test_parse_psql_output_into_snapshot():
    rows = parse_psql_rows("runs|3|abc\n\ntool_calls|0|def\n")
    assert parse_snapshot(rows) == {"runs": (3, "abc"), "tool_calls": (0, "def")}


def test_compare_snapshots_reports_missing_extra_count_and_hash():
    source = {"a": (1, "h1"), "b": (2, "h2"), "c": (3, "h3"), "d": (0, "h4")}
    copy = {"a": (1, "h1"), "b": (2, "OUTRO"), "c": (4, "h3"), "e": (0, "h5")}
    problems = compare_snapshots(source, copy)
    assert problems == [
        "tabela ausente na cópia: d",
        "tabela inesperada na cópia: e",
        "b: hash de conteúdo difere com 2 linhas",
        "c: contagem 3 (origem) != 4 (cópia)",
    ]
    assert compare_snapshots(source, dict(source)) == []


def test_compare_revisions():
    assert compare_revisions("0012", "0012") == []
    assert compare_revisions("0012", "0011")
    assert compare_revisions(None, None)


def test_sha256_file(tmp_path):
    path = tmp_path / "x.dump"
    path.write_bytes(b"abc")
    assert sha256_file(path) == ("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


def test_format_record_has_required_fields_and_no_secrets():
    import json

    common = dict(
        started_at=datetime(2026, 12, 4, 10, 30, tzinfo=UTC),
        server_version="17.2",
        revision="0012",
        dump_sha256="a" * 64,
        dump_bytes=2048,
        duration_seconds=3.14159,
        tables=17,
    )
    ok = json.loads(format_record(**common, problems=[]))
    assert ok == {
        "date_utc": "2026-12-04T10:30:00Z",
        "postgres_version": "17.2",
        "alembic_revision": "0012",
        "dump_sha256": "a" * 64,
        "dump_bytes": 2048,
        "duration_seconds": 3.1,
        "tables_compared": 17,
        "result": "ok",
        "problems": [],
    }
    failed = json.loads(format_record(**common, problems=["runs: contagem 1 != 2"]))
    assert failed["result"] == "falha" and failed["problems"]


# --- Preenchimento sintético ---------------------------------------------------------------


def populate(client, context, corpus):
    """Gera dados pela API em (quase) todas as tabelas do schema."""
    process, _ = corpus
    conversation_id = conversation(client, corpus)
    assert send(client, conversation_id).status_code in (200, 201, 202)
    read = real_call(client, context, "bk-read")
    saved = client.post(
        "/tools/salvar_minuta",
        headers={"X-Tool-Call-Id": "bk-write"},
        json=write_body(context, corpus, key="bk-draft"),
    )
    assert saved.status_code == 200, saved.text
    artifact_id = saved.json()["artifact_id"]
    write = ToolCallRecord(
        tool_call_id="bk-write",
        tool="salvar_minuta",
        duration_ms=4,
        status="ok",
        artifact_id=artifact_id,
    )
    extra = {"persisted_artifact_ids": [artifact_id]}
    run = make_run(context, tool_calls=[read, write], **extra)
    created = client.post("/experiments", json=body(run))
    assert created.status_code == 200, created.text
    second = make_run(context, revision=2, latency_ms=25, tool_calls=[read, write], **extra)
    updated = client.put(f"/experiments/{run.run_id}", json=body(second))
    assert updated.status_code == 200, updated.text


def row_counts(engine):
    names = [n for n in inspect(engine).get_table_names() if n != VERSION_TABLE]
    with engine.connect() as conn:
        return {
            n: conn.execute(text(f"SELECT count(*) FROM {quote_identifier(n)}")).scalar_one()
            for n in names
        }


def test_populate_fills_the_tables_the_roundtrip_depends_on(client, engine, context, corpus):
    populate(client, context, corpus)
    counts = row_counts(engine)
    empty = sorted(name for name in POPULATED if counts.get(name, 0) == 0)
    assert not empty, f"tabelas sem dados sintéticos: {empty}"
    # As tabelas de tool calls lógicas/físicas existem no schema e entram na comparação.
    assert {"logical_tool_calls", "physical_tool_attempts"} <= counts.keys()


# --- Ciclo completo com PostgreSQL ---------------------------------------------------------


def pg_tool_prefix(url):
    """Comando para executar pg_dump/pg_restore 17, ou None com o motivo."""
    if shutil.which("docker"):
        try:
            subprocess.run(["docker", "info"], check=True, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
        else:
            return (
                ["docker", "run", "--rm", "-i", "--network", "host", "-e", "PGPASSWORD"]
                + ["postgres:17"],
                None,
            )
    if shutil.which("pg_dump"):
        version = subprocess.run(
            ["pg_dump", "--version"], capture_output=True, text=True, timeout=30
        ).stdout
        match = re.search(r"(\d+)", version)
        if match and int(match.group(1)) == 17:
            return [], None
        return None, f"pg_dump local não é da versão 17 ({version.strip()})"
    return None, "nem Docker utilizável nem pg_dump 17 encontrados"


@pytest.fixture
def pg_tools():
    base = os.getenv("TEST_DATABASE_URL")
    if not base or not make_url(base).get_backend_name().startswith("postgresql"):
        pytest.skip("TEST_DATABASE_URL não aponta para PostgreSQL (ciclo pg_dump/pg_restore)")
    prefix, reason = pg_tool_prefix(make_url(base))
    if prefix is None:
        pytest.skip(reason)
    return prefix


def connection_args(url):
    return [
        "-h",
        url.host or "localhost",
        "-p",
        str(url.port or 5432),
        "-U",
        url.username,
    ]


def snapshot_of(engine, schema):
    with engine.connect() as conn:
        names = [r[0] for r in conn.execute(text(list_tables_sql(schema)))]
        rows = conn.execute(text(snapshot_sql(names, schema))).all()
        revision = conn.execute(
            text(f"SELECT version_num FROM {quote_identifier(schema)}.{VERSION_TABLE}")
        ).scalar_one()
    return parse_snapshot(rows), revision


def test_dump_restore_roundtrip_matches_source_and_serves_ready(
    pg_tools, engine, client, context, corpus, tmp_path: Path
):
    """pg_dump do schema isolado do teste -> pg_restore em banco novo -> contagem/hash/ready.

    O `engine` isola cada teste em um schema `t_<hex>` do mesmo banco. Em vez de criar outro
    banco e repetir a migração/preenchimento, o dump usa `-n <schema>` e a cópia restaura o
    mesmo nome de schema em um banco novo; o app da cópia usa o mesmo search_path.
    """
    populate(client, context, corpus)
    source_url = engine.url
    schema = source_url.query["options"].removeprefix("-csearch_path=")
    password_env = {**os.environ, "PGPASSWORD": source_url.password or ""}
    dump = tmp_path / "roundtrip.dump"
    copy_name = "bkp_copy_" + uuid4().hex[:12]
    admin = create_engine(source_url.set(query={}), isolation_level="AUTOCOMMIT")
    copy_engine = None
    try:
        with dump.open("xb") as output:
            subprocess.run(
                [
                    *pg_tools,
                    "pg_dump",
                    *connection_args(source_url),
                    "-d",
                    source_url.database,
                    "-n",
                    schema,
                    "-Fc",
                    "--no-owner",
                    "--no-privileges",
                ],
                stdout=output,
                env=password_env,
                check=True,
                timeout=300,
            )
        assert dump.stat().st_size > 0 and len(sha256_file(dump)) == 64
        with admin.connect() as conn:
            conn.execute(text(f"CREATE DATABASE {quote_identifier(copy_name)}"))
        with dump.open("rb") as source:
            subprocess.run(
                [
                    *pg_tools,
                    "pg_restore",
                    *connection_args(source_url),
                    "-d",
                    copy_name,
                    "--no-owner",
                    "--no-privileges",
                    "--exit-on-error",
                ],
                stdin=source,
                env=password_env,
                check=True,
                timeout=300,
            )
        copy_engine = create_engine(source_url.set(database=copy_name))
        source_state, source_revision = snapshot_of(engine, schema)
        copy_state, copy_revision = snapshot_of(copy_engine, schema)

        assert compare_revisions(source_revision, copy_revision) == []
        assert compare_snapshots(source_state, copy_state) == []
        # A comparação cobre todas as tabelas do schema, não uma lista fixa.
        assert {"experiment_runs", "tool_calls", "worker_presence", "stream_leases"} <= (
            source_state.keys()
        )
        assert POPULATED <= {n for n, (rows, _) in source_state.items() if rows}

        # O backend sobre a cópia responde /ready com o schema no head.
        with copy_engine.connect() as conn:
            current, head = schema_revisions(conn)
        assert current == head
        from fastapi.testclient import TestClient

        app_engine = create_engine(source_url.set(database=copy_name))
        with TestClient(create_app(app_engine)) as restored:
            ready = restored.get("/ready")
        assert ready.status_code == 200, ready.text
        assert ready.json() == {"status": "ready", "schema_revision": head}
    finally:
        if copy_engine is not None:
            copy_engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {quote_identifier(copy_name)} (FORCE)"))
        admin.dispose()
