"""Exporta os chunks canônicos de uma versão para indexação local no RAG."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from contracts.models import Chunk
from services.backend.rag_retrieval import corpus_scope
from services.backend.storage import chunks, make_engine


def build_snapshot(engine, corpus_version: str) -> dict:
    by_process = defaultdict(list)
    with engine.connect() as conn:
        rows = conn.execute(
            select(chunks)
            .where(chunks.c.corpus_version == corpus_version)
            .order_by(chunks.c.process_id, chunks.c.chunk_id)
        ).mappings()
        for row in rows:
            item = Chunk.model_validate(row["payload"])
            fields = ("chunk_id", "document_id", "process_id", "corpus_version", "text")
            if any(getattr(item, field) != row[field] for field in fields):
                raise ValueError("Trecho inconsistente no corpus.")
            by_process[item.process_id].append(item)
    if not by_process:
        raise ValueError("Versão sem trechos para exportação.")
    return {
        "corpus_version": corpus_version,
        "processes": [
            {
                "process_id": process_id,
                "scope": corpus_scope(
                    process_id, corpus_version, ((item.chunk_id, item.text) for item in items)
                ),
                "chunks": [item.model_dump(mode="json") for item in items],
            }
            for process_id, items in by_process.items()
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus_version")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    engine = make_engine()
    try:
        snapshot = build_snapshot(engine, args.corpus_version)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(snapshot, stream, ensure_ascii=False)
    except (ValueError, SQLAlchemyError, OSError):
        parser.exit(1, "Falha ao exportar a versão. Confira o banco e o destino privado.\n")
    finally:
        engine.dispose()
    print(f"Snapshot exportado com {len(snapshot['processes'])} processo(s).")


if __name__ == "__main__":
    main()
