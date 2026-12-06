"""Importa a saída do parser RAG (`*.documentos.jsonl`) para o corpus do backend.

Lê o JSONL como dados (sem importar código do parser). Um documento por linha. Mapeamento:

- process_id: `processo_sei` com "/" trocado por "_" (reversível: `NNNNN-NNNNNNNN/NNNN-NN` não
  tem "_"); o número original vai para `export_note`. Todos os arquivos precisam ter o mesmo
  `processo_sei`.
- document_id: `SEI-<documento_sei_id>` quando o ID existe e é único na importação; ausente ou
  repetido (todas as ocorrências) vira `DOC-<sha256("<arquivo_origem>:<pagina_inicio>")[:16]>`,
  com o motivo em `export_note`. IDs finais colidentes são erro.
- Page.number = `pagina` (página física do PDF); Page.text = `texto_limpo`. Página sem texto
  (vazia/só espaços) é omitida do Document, listada em `export_note` e força `partial`.
  Documento sem nenhuma página com texto não é ingerido (também listado, `partial`).
  U+0000 em `texto_limpo` é erro: o contrato recusa e nada é removido em silêncio.
- Document.source = `arquivo_origem`; title = primeiro não vazio entre `assunto`, `rotulo`,
  `tipo_documento`, senão "Documento <document_id>"; sha256 = SHA-256 da linha original
  parseada (`json.dumps(sort_keys, separators=(",", ":"), ensure_ascii=False)`, UTF-8).
- Chunks: `pipelines.documents.ingest.chunk_document`.

Tudo é validado e montado em memória antes da primeira escrita; depois `storage.ingest` grava
um documento por vez. Reexecução com a mesma entrada não grava nada novo (`export_note` é
determinístico); mudança de conteúdo na mesma `corpus_version` falha com a mensagem do storage.
Reimportar na mesma `corpus_version` exige o mesmo conteúdo e o mesmo `--completeness`
(declarado no `export_note`); outra declaração exige nova `corpus_version`. Os nomes dos
arquivos não entram no `export_note`: a proveniência está em `Document.source`. Se a gravação
falhar no meio, os documentos anteriores permanecem e reexecutar retoma de forma idempotente.
"""

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from contracts.models import Chunk, Document, Page, Process
from pipelines.documents.ingest import chunk_document
from services.backend.storage import ingest, initialize, make_engine

MAX_LISTED = 200


@dataclass
class ImportPlan:
    process: Process
    documents: list[tuple[Document, list[Chunk]]]
    pages: int = 0
    omitted_pages: list[tuple[str, int, list[str]]] = field(default_factory=list)
    skipped_documents: list[str] = field(default_factory=list)

    def summary(self, chunks_written: int | None = None) -> dict:
        return {
            "process_id": self.process.process_id,
            "corpus_version": self.process.corpus_version,
            "documents": len(self.documents),
            "documents_skipped": len(self.skipped_documents),
            "pages": self.pages,
            "pages_omitted": len(self.omitted_pages),
            "chunks": sum(len(items) for _, items in self.documents),
            "chunks_written": chunks_written,
            "completeness": self.process.export_completeness,
        }


def _read_lines(path: Path) -> list[dict]:
    if not path.is_file():
        raise ValueError(f"Arquivo não encontrado: {path}")
    rows = []
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path.name}:{number}: JSON inválido ({error.msg}).") from error
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{number}: a linha deve ser um objeto JSON.")
            row["__line__"] = number
            rows.append(row)
    if not rows:
        raise ValueError(f"{path.name}: nenhum documento encontrado.")
    return rows


def _text(value) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return value.strip() if isinstance(value, str) else ""


def _listing(items: list[str]) -> str:
    shown = items[:MAX_LISTED]
    extra = len(items) - len(shown)
    return "; ".join(shown) + (f"; ... e mais {extra}" if extra > 0 else "")


def build_plan(
    paths: list[Path],
    corpus_version: str | None,
    requirements_version: str,
    title: str,
    completeness: str = "unknown",
) -> ImportPlan:
    """Valida a entrada e monta Process/Document/Chunk em memória, sem tocar no banco."""
    if not paths:
        raise ValueError("Informe ao menos um arquivo .documentos.jsonl.")
    resolved: set[Path] = set()
    for path in paths:
        key = path.resolve()
        if key in resolved:
            raise ValueError(f"arquivo repetido: {path.name}")
        resolved.add(key)
    entries = []  # (nome do arquivo, número da linha, linha parseada)
    for path in sorted(paths, key=lambda p: (p.name, str(p))):
        for row in _read_lines(path):
            number = row.pop("__line__")
            row_id = row.get("documento_sei_id")
            if row_id is not None and (
                isinstance(row_id, bool) or not isinstance(row_id, str | int)
            ):
                raise ValueError(
                    f"{path.name}:{number}: documento_sei_id deve ser texto ou inteiro."
                )
            entries.append((path.name, number, row))

    if corpus_version is None:
        fingerprints = sorted(
            hashlib.sha256(
                json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            for _, _, row in entries
        )
        version_data = json.dumps(
            ["sei-import-v1/140-20", requirements_version, title, completeness, fingerprints],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        corpus_version = "sei-" + hashlib.sha256(version_data.encode()).hexdigest()

    processos = {_text(row.get("processo_sei")) for _, _, row in entries}
    if "" in processos:
        raise ValueError("Há documento sem processo_sei.")
    if len(processos) != 1:
        raise ValueError(
            "Os arquivos pertencem a processos diferentes: " + ", ".join(sorted(processos)) + "."
        )
    processo_sei = processos.pop()
    process_id = processo_sei.replace("/", "_")

    counts: dict[str, int] = {}
    for _, _, row in entries:
        sei_id = _text(row.get("documento_sei_id"))
        if sei_id:
            counts[sei_id] = counts.get(sei_id, 0) + 1

    fallbacks: list[str] = []
    documents: list[tuple[Document, list[Chunk]]] = []
    omitted: list[tuple[str, int, list[str]]] = []
    skipped: list[str] = []
    seen: dict[str, str] = {}
    total_pages = alerts = 0
    for name, number, row in entries:
        where = f"{name}:{number}"
        source = _text(row.get("arquivo_origem"))
        if not source:
            raise ValueError(f"{where}: arquivo_origem ausente.")
        sei_id = _text(row.get("documento_sei_id"))
        if sei_id and counts[sei_id] == 1:
            document_id = f"SEI-{sei_id}"
        else:
            key = f"{source}:{row.get('pagina_inicio')}"
            document_id = "DOC-" + hashlib.sha256(key.encode()).hexdigest()[:16]
            reason = "ID repetido" if sei_id else "sem documento_sei_id"
            fallbacks.append(f"{document_id} ({reason}{' ' + sei_id if sei_id else ''}; {source})")
        if document_id in seen:
            raise ValueError(
                f"{where}: document_id {document_id} repete {seen[document_id]}; "
                "ajuste a exportação."
            )
        seen[document_id] = where
        if isinstance(row.get("alertas"), list):
            alerts += len(row["alertas"])
        raw_pages = row.get("paginas")
        if not isinstance(raw_pages, list):
            raise ValueError(f"{where}: paginas deve ser uma lista.")
        pages, doc_omitted = [], []
        for raw in raw_pages:
            if not isinstance(raw, dict):
                raise ValueError(f"{where}: página inválida.")
            total_pages += 1
            text = raw.get("texto_limpo")
            if isinstance(text, str) and "\x00" in text:
                raise ValueError(
                    f"{where}: texto_limpo da página {raw.get('pagina')} contém U+0000; "
                    "o contrato recusa. Corrija a exportação."
                )
            if not isinstance(text, str) or not text.strip():
                flags = [str(flag) for flag in raw.get("flags") or []]
                doc_omitted.append((source, raw.get("pagina"), flags))
                continue
            try:
                pages.append(Page(number=raw.get("pagina"), text=text))
            except ValidationError as error:
                raise ValueError(
                    f"{where}: página inválida ({error.errors()[0]['msg']})."
                ) from error
        omitted.extend(doc_omitted)
        if not pages:
            skipped.append(f"{document_id} ({source})")
            continue
        # ler_documento exige páginas em ordem numérica; não depender da ordem do arquivo.
        pages.sort(key=lambda item: item.number)
        sha = hashlib.sha256(
            json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        doc_title = (
            _text(row.get("assunto"))
            or _text(row.get("rotulo"))
            or _text(row.get("tipo_documento"))
            or f"Documento {document_id}"
        )
        try:
            document = Document(
                document_id=document_id,
                process_id=process_id,
                corpus_version=corpus_version,
                title=doc_title,
                source=source,
                sha256=sha,
                pages=pages,
            )
        except ValidationError as error:
            raise ValueError(
                f"{where}: documento inválido ({error.errors()[0]['msg']})."
            ) from error
        documents.append((document, chunk_document(document)))

    effective = "partial" if omitted or skipped else completeness
    parts = [
        f"Importado da saída do parser RAG. Processo SEI original: {processo_sei}.",
        f"Documentos importados: {len(documents)} de {len(entries)}; páginas com texto: "
        f"{total_pages - len(omitted)} de {total_pages}; alertas do parser: {alerts}.",
        f"Completude declarada na importação: {completeness}.",
    ]
    if fallbacks:
        parts.append("IDs DOC- por ausência ou repetição do ID SEI: " + _listing(fallbacks) + ".")
    if omitted:
        items = [f"{a} p.{p} [{', '.join(f) or 'sem flags'}]" for a, p, f in omitted]
        parts.append("Páginas sem texto omitidas: " + _listing(items) + ".")
    if skipped:
        parts.append("Documentos sem texto não ingeridos: " + _listing(skipped) + ".")
    if effective != completeness:
        parts.append("Exportação tratada como parcial por causa das omissões acima.")
    try:
        process = Process(
            process_id=process_id,
            title=title,
            corpus_version=corpus_version,
            requirements_version=requirements_version,
            export_completeness=effective,
            export_note=" ".join(parts),
        )
    except ValidationError as error:
        raise ValueError(f"Processo inválido ({error.errors()[0]['msg']}).") from error
    if not documents:
        raise ValueError("Nenhum documento com texto para importar.")
    return ImportPlan(process, documents, total_pages - len(omitted), omitted, skipped)


def import_export(engine, plan: ImportPlan) -> int:
    """Grava um documento por vez; devolve o total de chunks novos (0 em reexecução igual)."""
    total = 0
    for done, (doc, items) in enumerate(plan.documents):
        try:
            total += ingest(engine, plan.process, doc, items)
        except (ValueError, SQLAlchemyError) as error:
            detail = str(error) if isinstance(error, ValueError) else type(error).__name__
            raise ValueError(
                f"Falha ao gravar o documento {doc.document_id} ({done + 1} de "
                f"{len(plan.documents)}): {detail} Já gravados nesta execução: {done}. "
                "Reexecutar com a mesma entrada retoma de forma idempotente."
            ) from error
    return total


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Importa *.documentos.jsonl do parser RAG.")
    parser.add_argument("files", nargs="+", type=Path, help="um ou mais *.documentos.jsonl")
    version = parser.add_mutually_exclusive_group(required=True)
    version.add_argument("--corpus-version")
    version.add_argument(
        "--derive-version", action="store_true", help="calcula a versão pelo conteúdo"
    )
    parser.add_argument("--requirements-version", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--completeness", choices=["complete", "partial", "unknown"])
    parser.add_argument("--database-url", help="padrão: DATABASE_URL ou SQLite local")
    parser.add_argument("--dry-run", action="store_true", help="valida e resume sem gravar")
    args = parser.parse_args(argv)
    try:
        plan = build_plan(
            args.files,
            args.corpus_version,
            args.requirements_version,
            args.title,
            args.completeness or "unknown",
        )
        written = None
        if not args.dry_run:
            engine = make_engine(args.database_url)
            try:
                initialize(engine)
                written = import_export(engine, plan)
            finally:
                engine.dispose()
    except (ValueError, SQLAlchemyError) as error:
        print(f"Erro: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    print(json.dumps(plan.summary(written), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
