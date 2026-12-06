"""Converte o snapshot canônico em entradas do indexador RAG existente."""

import hashlib
import re
from collections import defaultdict
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.ingestion.chunking import ChunkData, TokenOffsets, document_key
from app.ingestion.indexing import ExportError, IndexExport, ParsedExport
from app.schemas.query import CORPUS_SCOPE_PATTERN, DOCUMENT_PATTERN

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")]


class SnapshotChunk(BaseModel):
    chunk_id: Identifier
    document_id: Identifier
    process_id: Identifier
    corpus_version: Identifier
    source: str = Field(min_length=1)
    text: str = Field(min_length=1)
    page: int = Field(strict=True, ge=1)
    start: int = Field(strict=True, ge=0)
    end: int = Field(strict=True, gt=0)


class SnapshotProcess(BaseModel):
    process_id: Identifier
    scope: str = Field(pattern=CORPUS_SCOPE_PATTERN)
    chunks: list[SnapshotChunk] = Field(min_length=1)


class BackendSnapshot(BaseModel):
    corpus_version: Identifier
    processes: list[SnapshotProcess] = Field(min_length=1)


def _validate_process(process: SnapshotProcess, version: str) -> None:
    ids = [chunk.chunk_id for chunk in process.chunks]
    fingerprints = sorted(
        f"{chunk.chunk_id}:{hashlib.sha256(chunk.text.encode()).hexdigest()}"
        for chunk in process.chunks
    )
    values = "\n".join((process.process_id, version, *fingerprints))
    if (
        len(set(ids)) != len(ids)
        or process.scope != "tool:" + hashlib.sha256(values.encode("utf-8")).hexdigest()
        or any(
            chunk.process_id != process.process_id
            or chunk.corpus_version != version
            or chunk.end - chunk.start != len(chunk.text)
            or "\x00" in chunk.text
            for chunk in process.chunks
        )
    ):
        raise ExportError("Snapshot do Backend incompatível com o escopo ou os offsets.")


def _prepare_source(scope, source, documents, tokenize, token_limit):
    docs, chunks = [], []
    starts = set()
    for doc_id, items in documents.items():
        first, last = min(item.page for item in items), max(item.page for item in items)
        if first in starts:
            raise ExportError("Dois documentos ocupam o mesmo início no arquivo canônico.")
        starts.add(first)
        sei_id = doc_id[4:] if re.fullmatch(f"SEI-{DOCUMENT_PATTERN}", doc_id) else None
        doc = {
            "processo_sei": scope,
            "arquivo_origem": source,
            "documento_sei_id": sei_id,
            "tipo_documento": None,
            "pagina_inicio": first,
            "pagina_fim": last,
        }
        docs.append(doc)
        key = document_key(doc)
        for item in items:
            count = len(tokenize(item.text))
            if not 0 < count <= token_limit:
                raise ExportError("Trecho canônico fora do limite de tokens do índice.")
            ranked_id = hashlib.sha256(f"{scope}\n{item.chunk_id}".encode()).hexdigest()
            chunks.append(
                ChunkData(
                    ranked_id,
                    key,
                    scope,
                    sei_id,
                    None,
                    source,
                    item.page,
                    item.page,
                    (item.page,),
                    count,
                    item.text,
                )
            )
    return IndexExport(ParsedExport(scope, source, docs), chunks)


def load_backend_snapshot(
    path: Path, tokenize: TokenOffsets, token_limit: int
) -> list[IndexExport]:
    snapshot = BackendSnapshot.model_validate_json(path.read_bytes())
    if len({process.process_id for process in snapshot.processes}) != len(snapshot.processes):
        raise ExportError("Snapshot com repetição de processo.")
    exports = []
    for process in snapshot.processes:
        _validate_process(process, snapshot.corpus_version)
        by_source = defaultdict(lambda: defaultdict(list))
        for chunk in process.chunks:
            by_source[chunk.source][chunk.document_id].append(chunk)
        for source, documents in by_source.items():
            exports.append(_prepare_source(process.scope, source, documents, tokenize, token_limit))
    return exports
