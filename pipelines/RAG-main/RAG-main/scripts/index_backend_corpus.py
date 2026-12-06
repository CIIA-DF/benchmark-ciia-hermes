"""Indexa os chunks canônicos do Backend preservando seus identificadores."""

import argparse
import json
from pathlib import Path

from app.config import Settings
from app.db.session import (
    IndexConfigurationError,
    create_database_engine,
    initialize_database,
    session_factory,
)
from app.ingestion.backend_snapshot import load_backend_snapshot
from app.ingestion.embeddings import Embedder, ModelError
from app.ingestion.indexing import index_exports
from sqlalchemy.exc import SQLAlchemyError


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        settings = Settings()
        encoder = Embedder(settings)
        exports = load_backend_snapshot(args.snapshot, encoder.token_offsets, settings.chunk_tokens)
        engine = create_database_engine(settings)
        try:
            initialize_database(engine, settings)
            result = index_exports(session_factory(engine), settings, encoder, exports)
        finally:
            engine.dispose()
    except (ValueError, OSError, SQLAlchemyError, IndexConfigurationError, ModelError):
        parser.exit(1, "Falha ao indexar. Confira o snapshot, o modelo e o PostgreSQL do RAG.\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
