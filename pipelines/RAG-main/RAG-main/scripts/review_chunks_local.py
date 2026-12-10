# scripts/review_chunks_local.py
"""Generate corpus.chunks.jsonl for manual review, without touching PostgreSQL."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import mkdtemp

from app.config import Settings
from app.ingestion import loader, parser
from app.ingestion.chunking import chunk_document
from app.ingestion.embeddings import Embedder, ModelError
from app.ingestion.indexing import ExportError, ParsedExport


def prepare_pdfs(pdf_paths: list[Path], output_dir: Path) -> list[Path]:
    if len({path.stem.casefold() for path in pdf_paths}) != len(pdf_paths):
        raise ExportError("Informe PDFs com nomes distintos.")

    jsonl_paths = []
    for position, pdf_path in enumerate(pdf_paths, start=1):
        try:
            pages = loader.salvar_paginas_jsonl(loader.carregar_pdf(pdf_path), output_dir)
            result = parser.processar_arquivo(pages)
            jsonl_paths.append(parser.salvar_documentos_jsonl(result, output_dir))
        except (loader.ErroIngestao, ValueError, OSError) as exc:
            raise ExportError(f"Falha na preparação do PDF na posição {position}.") from exc
    return jsonl_paths


def main() -> None:
    cli = argparse.ArgumentParser(
        description="Gera corpus.chunks.jsonl para conferência, sem gravar no banco."
    )
    cli.add_argument("files", nargs="*", type=Path, help="PDFs de entrada (padrão: app/data/raw)")
    cli.add_argument("--output", type=Path, default=None, help="pasta de saída (padrão: temporária)")
    args = cli.parse_args()

    pdf_paths = args.files or sorted(loader.PASTA_RAW.glob("*.pdf"))
    if not pdf_paths:
        cli.error("Coloque os PDFs em app/data/raw ou informe os caminhos.")

    try:
        output_dir = args.output or Path(mkdtemp(prefix="conferencia-"))
        output_dir.mkdir(parents=True, exist_ok=True)

        settings = Settings()
        embedder = Embedder(settings)  # usado apenas para tokenizar

        jsonl_paths = prepare_pdfs(pdf_paths, output_dir)
        exports = [ParsedExport.from_jsonl(path) for path in jsonl_paths]

        sources = {(export.processo, export.arquivo) for export in exports}
        if len(sources) != len(exports):
            raise ExportError("A mesma exportação foi informada mais de uma vez.")

        chunks_file = output_dir / "corpus.chunks.jsonl"
        chunk_count = 0
        with chunks_file.open("w", encoding="utf-8") as stream:
            for export in exports:
                for document in export.documents:
                    chunks = chunk_document(
                        document,
                        embedder.token_offsets,
                        settings.chunk_tokens,
                        settings.chunk_overlap,
                    )
                    for chunk in chunks:
                        stream.write(json.dumps(asdict(chunk), ensure_ascii=False) + "\n")
                        chunk_count += 1
    except (ExportError, ModelError) as exc:
        cli.exit(1, f"{exc}\n")
    except (ValueError, OSError) as exc:
        cli.exit(1, f"Falha de configuração ou leitura/gravação: {exc}\n")

    summary = {
        "exports": len(exports),
        "documents": sum(len(export.documents) for export in exports),
        "pages": sum(len(doc["paginas"]) for export in exports for doc in export.documents),
        "chunks": chunk_count,
        "file": str(chunks_file),
    }
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()