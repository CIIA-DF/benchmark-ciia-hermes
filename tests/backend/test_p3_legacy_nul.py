"""P3: banco antigo com U+0000 não é atualizado em silêncio (migração 0011)."""

import pytest
from sqlalchemy import delete, insert
from sqlalchemy.exc import DBAPIError

from services.backend.migrate import migrate, schema_revisions
from services.backend.schema import requirements
from services.backend.storage import make_engine, processes


@pytest.fixture
def legacy(tmp_path):
    database = make_engine(f"sqlite:///{tmp_path / 'legacy-nul.db'}")
    migrate(database, "0010")
    yield database
    database.dispose()


def revision(database):
    with database.connect() as conn:
        return schema_revisions(conn)[0]


@pytest.mark.parametrize(
    ("table", "row", "where"),
    [
        (
            processes,
            {"process_id": "PROC-NUL", "corpus_version": "v1", "payload": {"title": "a\x00b"}},
            "processes.payload (1)",
        ),
        (
            requirements,
            {
                "process_id": "PROC-NUL",
                "corpus_version": "v1",
                "requirements_version": "r1",
                "requirement_id": "REQ\x00",
                "payload": {"description": "ok"},
            },
            "requirements.requirement_id (1)",
        ),
    ],
)
def test_upgrade_stops_on_legacy_nul_without_changing_data(legacy, table, row, where):
    with legacy.begin() as conn:
        conn.execute(insert(table).values(**row))
    with pytest.raises(RuntimeError, match=r"U\+0000") as error:
        migrate(legacy)
    assert where in str(error.value)
    # Nada é exposto nem alterado: o banco continua na 0010 com a linha original.
    assert "a\x00b" not in str(error.value) and "REQ\x00" not in str(error.value)
    assert revision(legacy) == "0010"
    with legacy.connect() as conn:
        assert conn.execute(table.select()).one()


def test_upgrade_passes_without_nul_and_ignores_escaped_backslash(legacy):
    with legacy.begin() as conn:
        conn.execute(
            insert(processes).values(
                process_id="PROC-OK", corpus_version="v1", payload={"title": r"literal \u0000"}
            )
        )
    migrate(legacy, "0011")
    assert revision(legacy) == "0011"


@pytest.fixture
def at_0010(engine):
    """Banco do dialeto da fixture ``engine`` (SQLite local, PostgreSQL 17 no CI) na 0010."""
    migrate(engine, "0010", downgrade=True)
    assert revision(engine) == "0010"
    return engine


def test_upgrade_refuses_json_nul_then_succeeds_after_cleanup(at_0010):
    """JSON com U+0000 é representável nos dois dialetos e recusado pela 0011.

    No PostgreSQL ``processes.payload`` é ``json`` (texto preservado), que aceita o escape
    ``U+0000``; ``jsonb`` não aceitaria. A inserção usa o mesmo caminho do aplicativo.
    """
    row = {"process_id": "PROC-NUL", "corpus_version": "v1", "payload": {"title": "a\x00b"}}
    with at_0010.begin() as conn:
        conn.execute(insert(processes).values(**row))
    with pytest.raises(RuntimeError, match=r"U\+0000") as error:
        migrate(at_0010)
    assert "processes.payload (1)" in str(error.value) and "a\x00b" not in str(error.value)
    # Recusa sem alterar nada: continua na 0010 e a linha segue idêntica.
    assert revision(at_0010) == "0010"
    with at_0010.connect() as conn:
        assert conn.execute(processes.select()).one().payload == row["payload"]
    with at_0010.begin() as conn:
        conn.execute(delete(processes).where(processes.c.process_id == "PROC-NUL"))
    migrate(at_0010)
    assert revision(at_0010) == schema_revisions_head(at_0010)


def schema_revisions_head(database):
    with database.connect() as conn:
        return schema_revisions(conn)[1]


def test_postgresql_text_column_cannot_hold_nul(at_0010):
    """No PostgreSQL, colunas ``text``/``varchar`` rejeitam U+0000 já na gravação.

    Por isso só o JSON (tipo ``json``) pode carregar o caractere num banco legado em
    PostgreSQL; a variante de texto do teste acima só existe no SQLite.
    """
    if at_0010.dialect.name != "postgresql":
        pytest.skip("SQLite aceita U+0000 em texto; a rejeição na gravação é do PostgreSQL")
    row = {
        "process_id": "PROC-NUL",
        "corpus_version": "v1",
        "requirements_version": "r1",
        "requirement_id": "REQ\x00",
        "payload": {"description": "ok"},
    }
    with pytest.raises(DBAPIError), at_0010.begin() as conn:
        conn.execute(insert(requirements).values(**row))
    assert revision(at_0010) == "0010"
