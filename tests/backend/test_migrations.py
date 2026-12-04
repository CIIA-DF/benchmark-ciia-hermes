import pytest
import sqlalchemy as sa
from sqlalchemy import JSON, Column, MetaData, String, Table, inspect, select

from pipelines.documents.ingest import chunk_document
from scripts.checklist import import_checklist
from services.backend.migrate import migrate, schema_revisions
from services.backend.schema import requirements
from services.backend.storage import chunks, documents, ingest, initialize, make_engine, processes


def test_legacy_migration_preserves_corpus_and_rejects_schema_drift(tmp_path, corpus):
    database = make_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    baseline = MetaData()
    for table in (processes, documents, chunks):
        table.to_metadata(baseline)
    baseline.create_all(database)
    process, document = corpus
    ingest(database, process, document, chunk_document(document))
    initialize(database)
    with database.connect() as conn:
        assert conn.execute(select(processes.c.payload)).scalar_one()["process_id"] == (
            process.process_id
        )
    assert "runs" in inspect(database).get_table_names()
    migrate(database, "0001", downgrade=True)
    assert "runs" not in inspect(database).get_table_names()
    initialize(database)
    database.dispose()

    drift = make_engine(f"sqlite:///{tmp_path / 'drift.db'}")
    metadata = MetaData()
    Table("unknown", metadata, Column("id", String, primary_key=True))
    metadata.create_all(drift)
    with pytest.raises(RuntimeError, match="incompatível"):
        initialize(drift)
    assert inspect(drift).get_table_names() == ["unknown"]
    drift.dispose()


def test_checklist_is_immutable_and_transactional(engine, corpus):
    process, document = corpus
    ingest(engine, process, document, chunk_document(document))
    values = [{"requirement_id": "REQ-1", "description": "Descrição fictícia", "source": "Teste"}]
    args = (engine, process.process_id, process.corpus_version, process.requirements_version)
    import_checklist(*args, values)
    import_checklist(*args, values)
    with pytest.raises(ValueError, match="imutável"):
        import_checklist(*args, [{**values[0], "description": "Alterada"}])
    with engine.connect() as conn:
        rows = (
            conn.execute(
                select(requirements.c.payload).where(
                    requirements.c.process_id == process.process_id
                )
            )
            .scalars()
            .all()
        )
        assert rows == values


def test_legacy_with_incompatible_primary_key_is_not_stamped(tmp_path):
    database = make_engine(f"sqlite:///{tmp_path / 'bad-primary-key.db'}")
    broken = MetaData()
    Table(
        "processes",
        broken,
        Column("process_id", String, primary_key=True),
        Column("corpus_version", String, nullable=False),
        Column("payload", JSON, nullable=False),
    )
    for table in (documents, chunks):
        table.to_metadata(broken)
    broken.create_all(database)
    try:
        with pytest.raises(RuntimeError, match="incompatível"):
            initialize(database)
        assert "alembic_version" not in inspect(database).get_table_names()
    finally:
        database.dispose()


# --- Upgrade 0001 -> 0012 sobre banco populado (SQLite local e PostgreSQL no CI) -------------
#
# As tabelas abaixo são descrições mínimas, congeladas por revisão, em vez do schema atual:
# assim a inserção em cada revisão intermediária não depende de colunas criadas depois
# (por exemplo runs.partial_chars, só existente a partir da 0012). Todos os dados são fictícios.

RUN = "run-mig-1"
OTHER_RUN = "run-mig-2"


def _table(name, **columns):
    return sa.table(name, *(sa.column(key, kind) for key, kind in columns.items()))


S, F, INT, B, J = sa.String(), sa.Float(), sa.Integer(), sa.Boolean(), sa.JSON()


def _run_row(run_id, key, created_at):
    return {
        "run_id": run_id,
        "owner_id": "owner-1",
        "conversation_id": "conv-1",
        "idempotency_key": key,
        "input_sha256": "a" * 64,
        "kind": "chat",
        "executor": "langgraph",
        "status": "succeeded",
        "context": {"k": "v"},
        "history": [{"role": "user", "content": "olá"}],
        "task": "tarefa fictícia",
        "task_metadata": {},
        "created_at": created_at,
        "event_sequence": 4,
    }


def _populate_0002():
    """Identidades, conversa, runs, mensagens, eventos e artefato; devolve (tabela, linhas)."""
    principals = _table(
        "principals",
        principal_id=S,
        token_sha256=S,
        role=S,
        executor=S,
        can_write=B,
    )
    run_columns = {
        key: kind
        for key, kind in {
            "run_id": S,
            "owner_id": S,
            "conversation_id": S,
            "idempotency_key": S,
            "input_sha256": S,
            "kind": S,
            "executor": S,
            "status": S,
            "context": J,
            "history": J,
            "task": S,
            "task_metadata": J,
            "created_at": F,
            "event_sequence": INT,
        }.items()
    }
    # Um run com deltas (o backfill da 0012 deve somá-los) e outro sem nenhum delta.
    deltas = [("olá ", 1), ("mundo", 2), (" \u2713", 3)]
    events = [
        {
            "run_id": RUN,
            "sequence": seq,
            "event_id": f"ev-{seq}",
            "kind": "text_delta",
            "payload": {"text": text},
            "created_at": 10.0 + seq,
        }
        for text, seq in deltas
    ] + [
        {
            "run_id": RUN,
            "sequence": 4,
            "event_id": "ev-4",
            "kind": "status",
            "payload": {"text": "não conta"},
            "created_at": 14.0,
        }
    ]
    return [
        (
            principals,
            [
                {
                    "principal_id": "owner-1",
                    "token_sha256": "b" * 64,
                    "role": "operator",
                    "executor": None,
                    "can_write": True,
                },
                {
                    "principal_id": "worker-1",
                    "token_sha256": "c" * 64,
                    "role": "worker",
                    "executor": "langgraph",
                    "can_write": False,
                },
            ],
        ),
        (
            _table("process_permissions", principal_id=S, process_id=S, corpus_version=S),
            [{"principal_id": "owner-1", "process_id": "P-MIG", "corpus_version": "v1"}],
        ),
        (
            _table(
                "requirements",
                process_id=S,
                corpus_version=S,
                requirements_version=S,
                requirement_id=S,
                payload=J,
            ),
            [
                {
                    "process_id": "P-MIG",
                    "corpus_version": "v1",
                    "requirements_version": "r1",
                    "requirement_id": "REQ-1",
                    "payload": {"description": "Descrição fictícia"},
                }
            ],
        ),
        (
            _table(
                "conversations",
                conversation_id=S,
                owner_id=S,
                process_id=S,
                corpus_version=S,
                requirements_version=S,
                executor=S,
                created_at=F,
            ),
            [
                {
                    "conversation_id": "conv-1",
                    "owner_id": "owner-1",
                    "process_id": "P-MIG",
                    "corpus_version": "v1",
                    "requirements_version": "r1",
                    "executor": "langgraph",
                    "created_at": 1.5,
                }
            ],
        ),
        (
            _table("runs", **run_columns),
            [_run_row(RUN, "key-1", 2.5), _run_row(OTHER_RUN, "key-2", 3.5)],
        ),
        (
            _table(
                "messages",
                message_id=S,
                conversation_id=S,
                run_id=S,
                role=S,
                content=S,
                created_at=F,
            ),
            [
                {
                    "message_id": "msg-1",
                    "conversation_id": "conv-1",
                    "run_id": RUN,
                    "role": "user",
                    "content": "olá",
                    "created_at": 2.6,
                }
            ],
        ),
        (
            _table(
                "run_events",
                run_id=S,
                sequence=INT,
                event_id=S,
                kind=S,
                payload=J,
                created_at=F,
            ),
            events,
        ),
        (
            _table(
                "artifacts",
                artifact_id=S,
                run_id=S,
                tool=S,
                idempotency_key=S,
                input_sha256=S,
                payload=J,
                receipt=J,
            ),
            [
                {
                    "artifact_id": "art-1",
                    "run_id": RUN,
                    "tool": "gerar_relatorio",
                    "idempotency_key": "k1",
                    "input_sha256": "d" * 64,
                    "payload": {"ok": True},
                    "receipt": {"id": "rc-1"},
                }
            ],
        ),
    ]


def _tool_call(attempt, args_sha256):
    return {
        "run_id": RUN,
        "tool_call_id": "tc-1",
        "attempt": attempt,
        "tool": "gerar_relatorio",
        "started_at": 5.0 + attempt,
        "duration_ms": 12.5,
        "http_status": 200,
        "code": None,
        "replayed": attempt > 1,
        "artifact_id": "art-1",
        "args_sha256": args_sha256,
    }


def _populate_0004():
    columns = dict(
        run_id=S,
        tool_call_id=S,
        attempt=INT,
        tool=S,
        started_at=F,
        duration_ms=F,
        http_status=INT,
        code=S,
        replayed=B,
        artifact_id=S,
        args_sha256=S,
    )
    # A primeira tentativa define a identidade lógica copiada pela 0005; a segunda,
    # inconsistente, permanece só no histórico.
    return [(_table("tool_calls", **columns), [_tool_call(1, "1" * 64), _tool_call(2, "2" * 64)])]


def _populate_0006():
    attempts = _table(
        "physical_tool_attempts",
        attempt_id=S,
        tool=S,
        method=S,
        run_id=S,
        tool_call_id=S,
        args_sha256=S,
        started_at=F,
        finished_at=F,
        response_state=S,
        http_status=INT,
        code=S,
        client_received=B,
    )
    phases = _table(
        "physical_tool_phases",
        attempt_id=S,
        phase=S,
        recorded_at=F,
        artifact_id=S,
        replayed=B,
    )
    attempt_id = "11111111-1111-4111-8111-111111111111"
    return [
        (
            attempts,
            [
                {
                    "attempt_id": attempt_id,
                    "tool": "gerar_relatorio",
                    "method": "POST",
                    "run_id": RUN,
                    "tool_call_id": "tc-1",
                    "args_sha256": "1" * 64,
                    "started_at": 5.0,
                    "finished_at": 5.5,
                    "response_state": "committed",
                    "http_status": 200,
                    "code": None,
                    "client_received": True,
                }
            ],
        ),
        (
            phases,
            [
                {
                    "attempt_id": attempt_id,
                    "phase": "committed",
                    "recorded_at": 5.4,
                    "artifact_id": "art-1",
                    "replayed": False,
                }
            ],
        ),
    ]


def _populate_0007():
    return [
        (
            _table("worker_presence", principal_id=S, executor=S, observed_at=F, source=S),
            [
                {
                    "principal_id": "worker-1",
                    "executor": "langgraph",
                    "observed_at": 20.0,
                    "source": "claim",
                }
            ],
        )
    ]


def _populate_0008():
    return [
        (
            _table("stream_leases", lease_id=S, principal_id=S, run_id=S, lease_until=F),
            [
                {
                    "lease_id": "22222222-2222-4222-8222-222222222222",
                    "principal_id": "owner-1",
                    "run_id": RUN,
                    "lease_until": 99.0,
                }
            ],
        )
    ]


def _populate_0009():
    return [
        (
            _table(
                "administrative_events",
                event_id=S,
                principal_id=S,
                operation=S,
                source=S,
                recorded_at=F,
                credential_changed=B,
                before_state=J,
                after_state=J,
            ),
            [
                {
                    "event_id": "33333333-3333-4333-8333-333333333333",
                    "principal_id": "owner-1",
                    "operation": "create",
                    "source": "provision",
                    "recorded_at": 30.0,
                    "credential_changed": True,
                    "before_state": None,
                    "after_state": {"role": "operator"},
                }
            ],
        )
    ]


def _populate_0010():
    return [
        (
            _table("experiment_runs", run_id=S, revision=INT, payload=J, updated_at=F),
            [{"run_id": RUN, "revision": 2, "payload": {"score": 0.5}, "updated_at": 41.0}],
        ),
        (
            _table("experiment_run_revisions", run_id=S, revision=INT, payload=J, recorded_at=F),
            [
                {"run_id": RUN, "revision": 1, "payload": {"score": 0.1}, "recorded_at": 40.0},
                {"run_id": RUN, "revision": 2, "payload": {"score": 0.5}, "recorded_at": 41.0},
            ],
        ),
    ]


def test_upgrade_from_0001_to_head_over_populated_database(engine, corpus):
    """Sobe 0001 -> 0012 passo a passo, gravando dados em cada revisão que cria tabelas.

    Roda no dialeto da fixture ``engine``: SQLite localmente e PostgreSQL 17 no CI (schema
    isolado por teste). Em PostgreSQL cada migração roda dentro de uma transação, sob o
    advisory lock de ``migrate``; o teste confere também que nada é perdido ou reescrito.
    """
    process, document = corpus
    migrate(engine, "0001", downgrade=True)
    assert "runs" not in inspect(engine).get_table_names()
    ingest(engine, process, document, chunk_document(document))

    inserted = []  # (tabela, linhas) na ordem de inserção, para conferir no head

    def populate(rows_by_table):
        with engine.begin() as conn:
            for table, rows in rows_by_table:
                conn.execute(table.insert(), rows)
        inserted.extend(rows_by_table)

    with engine.connect() as conn:
        corpus_counts = {
            table.name: conn.execute(select(sa.func.count()).select_from(table)).scalar_one()
            for table in (processes, documents, chunks)
        }
    assert all(corpus_counts.values())

    # 0002: identidades, conversas, runs, mensagens, eventos e artefatos.
    migrate(engine, "0002")
    populate(_populate_0002())
    # 0003 só adiciona conversations.participant_id (nulo nas linhas antigas); uma conversa
    # nova já grava o marcador.
    migrate(engine, "0003")
    with engine.connect() as conn:
        legacy = conn.execute(
            select(sa.column("participant_id")).select_from(sa.table("conversations"))
        )
        assert [row[0] for row in legacy] == [None]
    populate(
        [
            (
                _table(
                    "conversations",
                    conversation_id=S,
                    owner_id=S,
                    process_id=S,
                    corpus_version=S,
                    requirements_version=S,
                    executor=S,
                    created_at=F,
                    participant_id=S,
                ),
                [
                    {
                        "conversation_id": "conv-2",
                        "owner_id": "owner-1",
                        "process_id": "P-MIG",
                        "corpus_version": "v1",
                        "requirements_version": "r1",
                        "executor": "hermes",
                        "created_at": 9.5,
                        "participant_id": "44444444-4444-4444-8444-444444444444",
                    }
                ],
            )
        ]
    )
    migrate(engine, "0004")
    populate(_populate_0004())
    # 0005 copia a identidade da tentativa 1 para logical_tool_calls (dados -> dados).
    migrate(engine, "0005")
    logical = _table("logical_tool_calls", run_id=S, tool_call_id=S, tool=S, args_sha256=S)
    with engine.connect() as conn:
        backfilled = [dict(row._mapping) for row in conn.execute(select(logical))]
    assert backfilled == [
        {
            "run_id": RUN,
            "tool_call_id": "tc-1",
            "tool": "gerar_relatorio",
            "args_sha256": "1" * 64,
        }
    ]
    migrate(engine, "0006")
    populate(_populate_0006())
    migrate(engine, "0007")
    populate(_populate_0007())
    migrate(engine, "0008")
    populate(_populate_0008())
    migrate(engine, "0009")
    populate(_populate_0009())
    migrate(engine, "0010")
    populate(_populate_0010())
    # 0011 só recusa U+0000; os dados sintéticos não o contêm e nada muda.
    migrate(engine, "0011")
    migrate(engine)

    with engine.connect() as conn:
        assert schema_revisions(conn)[0] == schema_revisions(conn)[1] == "0012"
        # Contagens: todas as tabelas inseridas mantêm exatamente as linhas gravadas.
        expected = {}
        for table, rows in inserted:
            expected[table.name] = expected.get(table.name, 0) + len(rows)
        for name, count in expected.items():
            total = conn.execute(select(sa.func.count()).select_from(sa.table(name))).scalar_one()
            assert total == count, name
        for table in (processes, documents, chunks):
            total = conn.execute(select(sa.func.count()).select_from(table)).scalar_one()
            assert total == corpus_counts[table.name], table.name
        assert conn.execute(select(sa.func.count()).select_from(logical)).scalar_one() == 1
        # Valores originais preservados, coluna a coluna.
        for table, rows in inserted:
            stored = [dict(row._mapping) for row in conn.execute(select(*table.c))]
            for row in rows:
                assert row in stored, table.name
        # Backfill: o run com deltas soma só os text_delta; o outro fica em zero.
        partial = dict(
            conn.execute(
                select(sa.column("run_id"), sa.column("partial_chars")).select_from(
                    sa.table("runs", sa.column("run_id"), sa.column("partial_chars"))
                )
            ).all()
        )
        assert partial == {RUN: len("olá mundo \u2713"), OTHER_RUN: 0}
        assert conn.execute(select(processes.c.payload)).scalar_one()["process_id"] == (
            process.process_id
        )
