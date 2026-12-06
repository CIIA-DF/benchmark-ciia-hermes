"""Persistência transacional mínima; dados de cada corpus são imutáveis."""

import os
from pathlib import Path

from sqlalchemy import (
    create_engine,
    event,
    insert,
    select,
)
from sqlalchemy.engine import URL, Engine

from contracts.models import Chunk, Document, Process
from services.backend.migrate import migrate
from services.backend.tables import chunks as chunks
from services.backend.tables import documents as documents
from services.backend.tables import metadata as metadata
from services.backend.tables import processes as processes


def make_engine(url: str | URL | None = None) -> Engine:
    from_env = os.getenv("DATABASE_URL", "sqlite:///./data/demo.db")
    target = url or from_env
    if target == "sqlite:///./data/demo.db":
        Path("data").mkdir(exist_ok=True)
    engine = create_engine(target, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")

    return engine


def initialize(engine: Engine) -> None:
    migrate(engine)


def ingest(engine: Engine, process: Process, document: Document, items: list[Chunk]) -> int:
    """Persista dados preparados com trechos rastreáveis e corpus versionado imutável.

    Rejeita referências inconsistentes e alterações de conteúdo na mesma versão.
    A preparação do corpus permanece sob responsabilidade de Documentos/RAG.
    """
    if (document.process_id, document.corpus_version) != (
        process.process_id,
        process.corpus_version,
    ):
        raise ValueError("Documento não pertence ao processo/corpus informado.")
    pages = {page.number: page.text for page in document.pages}
    for item in items:
        if (
            (item.process_id, item.document_id, item.corpus_version, item.source)
            != (process.process_id, document.document_id, process.corpus_version, document.source)
            or item.page not in pages
            or pages[item.page][item.start : item.end] != item.text
        ):
            raise ValueError("Chunk sem rastreabilidade válida.")
    if not items or len({item.chunk_id for item in items}) != len(items):
        raise ValueError("Informe chunks não vazios e com IDs únicos.")
    with engine.begin() as connection:
        for table, key, payload in [
            (
                processes,
                {"process_id": process.process_id, "corpus_version": process.corpus_version},
                process,
            ),
            (
                documents,
                {
                    "process_id": document.process_id,
                    "corpus_version": document.corpus_version,
                    "document_id": document.document_id,
                },
                document,
            ),
        ]:
            existing = connection.execute(
                select(table.c.payload).filter_by(**key)
            ).scalar_one_or_none()
            serialized = payload.model_dump(mode="json")
            if existing is not None and existing != serialized:
                raise ValueError("Corpus imutável: alteração exige nova corpus_version.")
            if existing is None:
                connection.execute(insert(table).values(**key, payload=serialized))
        existing_items = (
            connection.execute(
                select(chunks.c.payload).where(
                    chunks.c.process_id == process.process_id,
                    chunks.c.corpus_version == process.corpus_version,
                    chunks.c.document_id == document.document_id,
                )
            )
            .scalars()
            .all()
        )
        expected = {item.chunk_id: item.model_dump(mode="json") for item in items}
        if existing_items:
            if {item["chunk_id"]: item for item in existing_items} != expected:
                raise ValueError("Chunking diferente: gere nova corpus_version.")
            return 0
        connection.execute(
            insert(chunks),
            [
                dict(
                    chunk_id=item.chunk_id,
                    process_id=item.process_id,
                    corpus_version=item.corpus_version,
                    document_id=item.document_id,
                    text=item.text,
                    payload=item.model_dump(mode="json"),
                )
                for item in items
            ],
        )
    return len(items)
