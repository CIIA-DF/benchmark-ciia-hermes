"""Fronteira de leitura do corpus preparado por Documentos/RAG.

Recebe uma conexão da transação do chamador. Não ingere nem reindexa documentos.
"""

from pydantic import Field, StrictInt, ValidationError
from sqlalchemy import case, func, select

from contracts.models import (
    Chunk,
    Contract,
    Document,
    Identifier,
    InventoryEvidence,
    Process,
    Text,
)
from services.backend.errors import fail
from services.backend.rag_retrieval import RagRetriever
from services.backend.storage import chunks, documents, processes

_INVENTORY_FIELDS = ("document_id", "process_id", "corpus_version", "title", "source", "sha256")


class _InventoryFields(Contract):
    """Mesmas restrições do Document para os campos que o inventário lê do payload."""

    document_id: Identifier
    process_id: Identifier
    corpus_version: Identifier
    title: Text
    source: Text
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    pages: StrictInt = Field(ge=1)


def _pages_count(dialect):
    pages = documents.c.payload["pages"].as_json()
    count = func.json_array_length(pages)
    if dialect == "postgresql":
        # O PostgreSQL falha em json_array_length de valor que não é array; o SQLite devolve 0.
        return case((func.json_typeof(pages) == "array", count), else_=None)
    return count


def _inventory_item(row, context):
    """Valida tipos (JSON reais, sem coerção) e escopo antes de devolver o item."""
    try:
        fields = _InventoryFields.model_validate(
            {name: row[name] for name in (*_INVENTORY_FIELDS, "pages")}
        )
        if (fields.document_id, fields.process_id, fields.corpus_version) != (
            row["key_document_id"],
            context["process_id"],
            context["corpus_version"],
        ):
            raise ValueError("Inventory scope mismatch")
    except (ValidationError, ValueError):
        fail(500, "invalid_response", "Inventario do processo inconsistente.")
    return {
        "document_id": fields.document_id,
        "title": fields.title,
        "source": fields.source,
        "pages": fields.pages,
        "sha256": fields.sha256,
    }


def _indexed_chunk(row):
    try:
        chunk = Chunk.model_validate(row["payload"])
        fields = ("chunk_id", "document_id", "process_id", "corpus_version", "text")
        if any(getattr(chunk, field) != row[field] for field in fields):
            raise ValueError("Search payload differs from stored index")
    except (ValidationError, ValueError):
        fail(500, "invalid_response", "Resultado de busca inconsistente.")
    return chunk


class CorpusRepository:
    """Lê corpus preparado por Documentos/RAG usando a transação do chamador."""

    def __init__(self):
        self.rag = RagRetriever.from_env()

    def process(self, conn, context):
        row = conn.execute(
            select(processes.c.payload).where(
                processes.c.process_id == context["process_id"],
                processes.c.corpus_version == context["corpus_version"],
            )
        ).first()
        if row is None:
            fail(404, "not_found", "Processo/corpus não encontrado.")
        # A present row with JSON null is invalid metadata, not a missing process.
        # Validate before indexing fields so malformed data follows audited ToolFailure.
        try:
            process = Process.model_validate(row[0])
            if (process.process_id, process.corpus_version) != (
                context["process_id"],
                context["corpus_version"],
            ):
                raise ValueError("Stored process identity differs from selected scope")
        except (ValidationError, ValueError):
            fail(500, "invalid_response", "Metadados do processo inconsistentes.")
        if process.requirements_version != context["requirements_version"]:
            fail(409, "version_mismatch", "Versão dos requisitos incompatível.")
        return process.model_dump(mode="json")

    def inventory(self, conn, context):
        # Extrai só os campos do inventário no SQL (sem carregar o payload inteiro).
        # A validação completa do Document continua em read/ler_documento e na ingestão.
        payload = documents.c.payload
        rows = conn.execute(
            select(
                documents.c.document_id.label("key_document_id"),
                # as_json devolve o valor JSON com seu tipo real (número não vira texto).
                *(payload[name].as_json().label(name) for name in _INVENTORY_FIELDS),
                _pages_count(conn.dialect.name).label("pages"),
            )
            .where(
                documents.c.process_id == context["process_id"],
                documents.c.corpus_version == context["corpus_version"],
            )
            .order_by(documents.c.document_id)
        ).mappings()
        return [_inventory_item(row, context) for row in rows]

    def search(self, conn, context, query, limit, *, ranked=None):
        if ranked is not None:
            rows = self._ranked_chunks(conn, context, ranked)
        else:
            rows = self._literal_search(conn, context, query, limit)
        return [_indexed_chunk(row) for row in rows]

    def _ranked_chunks(self, conn, context, ranked):
        rows = {
            row["chunk_id"]: row
            for row in conn.execute(
                select(chunks)
                .filter_by(
                    process_id=context["process_id"], corpus_version=context["corpus_version"]
                )
                .where(chunks.c.chunk_id.in_(list(ranked)))
            ).mappings()
        }
        if len(rows) != len(ranked) or any(
            rows[key]["text"] != text for key, text in ranked.items()
        ):
            fail(503, "storage_unavailable", "Índice RAG incompatível.", context["run_id"])
        return [rows[key] for key in ranked]

    def _literal_search(self, conn, context, query, limit):
        # Preserve SQL substring semantics, escaping, ordering and scope before LIMIT.
        return conn.execute(
            select(chunks)
            .where(
                chunks.c.process_id == context["process_id"],
                chunks.c.corpus_version == context["corpus_version"],
                chunks.c.text.icontains(query, autoescape=True),
            )
            .order_by(chunks.c.document_id, chunks.c.chunk_id)
            .limit(limit)
        ).mappings()

    def read(self, conn, context, document_id, pages=None):
        row = conn.execute(
            select(documents.c.payload).where(
                documents.c.process_id == context["process_id"],
                documents.c.corpus_version == context["corpus_version"],
                documents.c.document_id == document_id,
            )
        ).first()
        if row is None:
            fail(404, "not_found", "Documento não encontrado neste processo/corpus.")
        try:
            document = Document.model_validate(row[0])
            if (document.document_id, document.process_id, document.corpus_version) != (
                document_id,
                context["process_id"],
                context["corpus_version"],
            ):
                raise ValueError("Stored document differs from selected scope")
            numbers = [page.number for page in document.pages]
            if numbers != sorted(numbers):
                raise ValueError("Stored document pages are out of order")
        except (ValidationError, ValueError):
            fail(500, "invalid_response", "Documento armazenado inconsistente.")
        if pages is not None and not set(pages) <= set(numbers):
            fail(404, "not_found", "Página não encontrada no documento.")
        result = document.model_dump(mode="json")
        if pages is not None:
            result["pages"] = [page for page in result["pages"] if page["number"] in pages]
        return result

    def validate_sources(self, conn, context, sources):
        """Confira referências contra o corpus e o escopo, sem inferir completude."""
        for ref in sources:
            if isinstance(ref, InventoryEvidence):
                if (ref.process_id, ref.corpus_version) != (
                    context["process_id"],
                    context["corpus_version"],
                ):
                    fail(422, "validation_error", "Inventário fora do processo/corpus.")
                continue
            row = conn.execute(
                select(chunks.c.payload, chunks.c.text).where(
                    chunks.c.chunk_id == ref.chunk_id,
                    chunks.c.document_id == ref.document_id,
                    chunks.c.process_id == context["process_id"],
                    chunks.c.corpus_version == context["corpus_version"],
                )
            ).first()
            if row is None:
                fail(422, "validation_error", "Referência de evidência inválida.")
            try:
                chunk = Chunk.model_validate(row.payload)
                if (
                    chunk.chunk_id,
                    chunk.document_id,
                    chunk.process_id,
                    chunk.corpus_version,
                    chunk.text,
                ) != (
                    ref.chunk_id,
                    ref.document_id,
                    context["process_id"],
                    context["corpus_version"],
                    row.text,
                ):
                    raise ValueError("Evidence payload differs from stored identity")
            except (ValidationError, ValueError):
                fail(500, "invalid_response", "Evidência armazenada inconsistente.")
            if chunk.page != ref.page:
                fail(422, "validation_error", "Referência de evidência inválida.")
