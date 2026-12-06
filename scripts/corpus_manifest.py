"""Gera o manifesto determinístico de uma `corpus_version` (somente leitura).

Uso: `python -m scripts.corpus_manifest <corpus_version> [--database-url URL] [--output ARQUIVO]`.

Lê processos, documentos e contagem de chunks em uma única transação de leitura; nunca grava no
banco nem altera tabelas, migrações ou ingestão do corpus. O manifesto traz apenas hashes,
identificadores e contagens, jamais texto de documento.

Campos por documento (todos derivados das colunas/payloads armazenados):
`process_id`, `document_id`, `sha256` (o do `Document`), `page_count`, `page_min`, `page_max`
(números de página físicos presentes no payload), `chunk_count` (linhas em `chunks`),
`chunks_sha256` (ver abaixo), além de `export_completeness`
(`complete`/`partial`/`unknown`), que vive no payload do processo.

`chunks_sha256` = `digest` (mesma serialização abaixo) da lista de chunks do documento ordenada por
(page, start, chunk_id), cada item com `chunk_id`, `page`, `start`, `end` e `text_sha256`
(SHA-256 hex do texto do chunk em UTF-8; o texto em si nunca entra). Como cada entrada de
documento carrega `chunks_sha256`, o `corpus_sha256` cobre também o conteúdo dos chunks.

Canonicalização de `corpus_sha256`: lista dos documentos ordenada por (process_id, document_id),
serializada com `services.backend.hashing.digest`, isto é, JSON com chaves ordenadas,
`separators=(",", ":")` e `ensure_ascii=False`, codificado em UTF-8, e então SHA-256 em hex.
Processos sem documentos não entram no hash; aparecem apenas em `processes`.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from services.backend.hashing import digest
from services.backend.storage import chunks, documents, make_engine, processes


class UnknownCorpusVersion(ValueError):
    """A `corpus_version` informada não possui processos no banco."""


def build_manifest(engine, corpus_version: str) -> dict:
    """Monta o manifesto usando apenas SELECTs em uma transação de leitura."""
    with engine.connect() as connection:
        process_rows = connection.execute(
            select(processes.c.process_id, processes.c.payload).where(
                processes.c.corpus_version == corpus_version
            )
        ).all()
        if not process_rows:
            raise UnknownCorpusVersion(f"corpus_version desconhecida: {corpus_version}")
        document_rows = connection.execute(
            select(documents.c.process_id, documents.c.document_id, documents.c.payload).where(
                documents.c.corpus_version == corpus_version
            )
        ).all()
        chunk_rows = connection.execute(
            select(
                chunks.c.process_id,
                chunks.c.document_id,
                chunks.c.chunk_id,
                chunks.c.text,
                chunks.c.payload,
            ).where(chunks.c.corpus_version == corpus_version)
        ).all()
    chunk_items: dict[tuple[str, str], list[dict]] = {}
    for process_id, document_id, chunk_id, text, payload in chunk_rows:
        chunk_items.setdefault((process_id, document_id), []).append(
            {
                "chunk_id": chunk_id,
                "page": payload["page"],
                "start": payload["start"],
                "end": payload["end"],
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
        )
    for items in chunk_items.values():
        items.sort(key=lambda item: (item["page"], item["start"], item["chunk_id"]))
    completeness = {pid: payload["export_completeness"] for pid, payload in process_rows}
    entries = []
    for process_id, document_id, payload in document_rows:
        numbers = [page["number"] for page in payload["pages"]]
        entries.append(
            {
                "process_id": process_id,
                "document_id": document_id,
                "sha256": payload["sha256"],
                "page_count": len(numbers),
                "page_min": min(numbers),
                "page_max": max(numbers),
                "chunk_count": len(chunk_items.get((process_id, document_id), [])),
                "chunks_sha256": digest(chunk_items.get((process_id, document_id), [])),
                "export_completeness": completeness[process_id],
            }
        )
    entries.sort(key=lambda entry: (entry["process_id"], entry["document_id"]))
    return {
        "corpus_version": corpus_version,
        "corpus_sha256": digest(entries),
        "totals": {
            "processes": len(process_rows),
            "documents": len(entries),
            "pages": sum(entry["page_count"] for entry in entries),
            "chunks": sum(entry["chunk_count"] for entry in entries),
        },
        "processes": sorted(
            (
                {"process_id": pid, "export_completeness": payload["export_completeness"]}
                for pid, payload in process_rows
            ),
            key=lambda item: item["process_id"],
        ),
        "documents": entries,
    }


def render(manifest: dict) -> str:
    return json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("corpus_version")
    parser.add_argument("--database-url", help="padrão: DATABASE_URL")
    parser.add_argument("--output", type=Path, help="arquivo novo; nunca sobrescreve")
    args = parser.parse_args(argv)
    engine = None
    try:
        engine = make_engine(args.database_url)
        text = render(build_manifest(engine, args.corpus_version))
        if args.output:
            # Modo exclusivo: jamais sobrescrever um manifesto anterior.
            with args.output.open("x", encoding="utf-8", newline="\n") as output:
                output.write(text)
            print(f"Manifesto gravado em {args.output}", file=sys.stderr)
        else:
            sys.stdout.write(text)
    except (UnknownCorpusVersion, FileExistsError, SQLAlchemyError, OSError) as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
