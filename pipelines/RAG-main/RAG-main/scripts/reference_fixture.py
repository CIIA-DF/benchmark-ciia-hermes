"""Gera um PDF SEI inteiramente sintético e 10 consultas de desenvolvimento."""

import argparse
import json
from pathlib import Path

import pymupdf

PROCESS = "00000-00000001/2026-01"
PAGES = (
    (91000001, "Protocolo azul. As lanternas solares chegam em sete de abril."),
    (91000001, "O memorando autoriza a oficina de cerâmica na sala sete."),
    (91000001, "A ata aprova um inventário das sementes de maracujá."),
    (91000001, "O almoxarifado guarda termômetros na prateleira de cedro."),
    (91000001, "A primeira versão da minuta recebe o código âmbar."),
    (91000002, "Protocolo azul. A equipe Aurora encaminha o processo ao arquivo."),
    (91000002, "A versão revisada da minuta recebe o código safira."),
    (91000002, "A vistoria do telhado ficou marcada para quinze de setembro."),
    (91000002, "O recibo confirma a entrega de doze acopladores de bronze."),
    (91000002, "O parecer recomenda restaurar os vitrais do auditório."),
)
QUESTIONS = (
    ("protocolo azul", (1, 6)),
    ("oficina de cerâmica", (2,)),
    ("sementes de maracujá", (3,)),
    ("prateleira de cedro", (4,)),
    ("código âmbar", (5,)),
    ("equipe Aurora", (6,)),
    ("código safira", (7,)),
    ("quinze de setembro", (8,)),
    ("acopladores de bronze", (9,)),
    ("vitrais do auditório", (10,)),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--corpus-version", default="sei-referencia-sintetica-v1")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as pdf:
        for page, (document_id, content) in enumerate(PAGES, 1):
            sheet = pdf.new_page()
            sheet.insert_text((65, 80), content)
            sheet.insert_text((65, 760), f"Despacho ({document_id})   SEI {PROCESS} / pg. {page}")
        with (args.output / "sei-sintetico.pdf").open("xb") as stream:
            stream.write(pdf.tobytes())
    queries = []
    for number, (query, pages) in enumerate(QUESTIONS, 1):
        queries.append(
            {
                "id": f"SEI-REF-{number:02d}",
                "query": query,
                "process_id": PROCESS.replace("/", "_"),
                "corpus_version": args.corpus_version,
                "requirements_version": "ref-v1",
                "expected": [
                    {
                        "document_id": f"SEI-{PAGES[page - 1][0]}",
                        "page": page,
                        "start": 0,
                        "end": len(PAGES[page - 1][1]),
                    }
                    for page in pages
                ],
            }
        )
    with (args.output / "consultas.json").open("x", encoding="utf-8") as stream:
        json.dump({"queries": queries}, stream, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
