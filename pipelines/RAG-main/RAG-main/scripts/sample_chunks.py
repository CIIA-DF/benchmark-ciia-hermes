"""Draw a reproducible sample of chunks for manual review against the source PDFs (RAG-01)."""

import argparse
import csv
import json
import random
from pathlib import Path

FIELDS = [
    "chunk_id",
    "source_file",
    "process_number",
    "sei_document_id",
    "document_type",
    "source_pages",
    "text_preview",
    "document_matches",
    "page_matches",
    "notes",
]


def load_chunks(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def build_row(chunk: dict) -> dict:
    return {
        "chunk_id": chunk["chunk_id"],
        "source_file": chunk["arquivo_origem"],
        "process_number": chunk["processo_sei"],
        "sei_document_id": chunk["documento_sei_id"],
        "document_type": chunk["tipo_documento"],
        "source_pages": ",".join(map(str, chunk["paginas_origem"])),
        "text_preview": chunk["text"][:200].replace("\n", " "),
        "document_matches": "",
        "page_matches": "",
        "notes": "",
    }


def main() -> None:
    cli = argparse.ArgumentParser(description="Gera amostra de trechos para conferência.")
    cli.add_argument("chunks", type=Path, help="corpus.chunks.jsonl")
    cli.add_argument("--size", type=int, default=20, help="tamanho da amostra")
    cli.add_argument("--seed", type=int, default=42, help="semente do sorteio")
    cli.add_argument("--output", type=Path, default=Path("amostra_trechos.csv"))
    args = cli.parse_args()

    chunks = load_chunks(args.chunks)
    if not chunks:
        cli.error("O arquivo de trechos está vazio.")

    rng = random.Random(args.seed)
    sample = rng.sample(chunks, min(args.size, len(chunks)))

    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(build_row(chunk) for chunk in sample)

    print(f"{len(sample)} trechos gravados em {args.output}")


if __name__ == "__main__":
    main()