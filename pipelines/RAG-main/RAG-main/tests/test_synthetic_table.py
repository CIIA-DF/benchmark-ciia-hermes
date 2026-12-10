"""Synthetic RAG-03 tests: table extraction and OCR candidates, without real PDFs."""

import pymupdf
from app.ingestion import loader, parser
from app.ingestion.sei import TextoLimpo

TABLE_LINES = [
    "Item | Description | Value",
    "1 | Undergraduate scholarship | 1.500,00",
    "2 | Doctoral scholarship | 6.900,00",
]


def make_table_pdf(path):
    """Create a one-page PDF with a simple text table."""
    document = pymupdf.open()
    page = document.new_page()
    for index, line in enumerate(TABLE_LINES):
        page.insert_text((72, 100 + index * 20), line, fontsize=11)
    document.save(path)
    document.close()
    return path


def make_page(number, text, image_coverage):
    """Build a minimal page record in the format the parser receives from the loader."""
    return {
        "arquivo_origem": "test.pdf",
        "processo_sei": "04030-00000001/2024-01",
        "pagina": number,
        "texto": text,
        "rodape": None,
        "cobertura_imagens": image_coverage,
        "flags": [],
    }


def make_cleaned_text(text):
    """Stand-in for sei.limpar_texto, which returns a TextoLimpo."""
    return TextoLimpo(texto=text, glifos_reparados=0, glifos_desconhecidos=0)


def test_text_table_keeps_content_and_page(tmp_path):
    pdf = make_table_pdf(tmp_path / "table.pdf")

    result = loader.carregar_pdf(pdf)
    pages = result["paginas"]

    assert len(pages) == 1
    assert pages[0]["pagina"] == 1
    for term in ("Undergraduate scholarship", "1.500,00", "Doctoral scholarship"):
        assert term in pages[0]["texto"]


def test_dominant_image_with_little_text_is_ocr_candidate():
    page = make_page(3, "Short text.", image_coverage=0.9)

    flags = parser._flags_texto(page, make_cleaned_text("Short text."))

    assert "imagem_dominante" in flags
    assert "candidata_ocr" in flags


def test_dominant_image_with_enough_text_is_not_ocr_candidate():
    text = "word " * 60  # well above MIN_CHARS_CONTEUDO
    page = make_page(4, text, image_coverage=0.9)

    flags = parser._flags_texto(page, make_cleaned_text(text))

    assert "imagem_dominante" in flags
    assert "candidata_ocr" not in flags

def test_table_text_reaches_cleaned_document_text(tmp_path):
    pdf = make_table_pdf(tmp_path / "table.pdf")
    pages_jsonl = loader.salvar_paginas_jsonl(loader.carregar_pdf(pdf), tmp_path)

    result = parser.processar_arquivo(pages_jsonl)

    documents = result["documentos"]
    assert documents, "nenhum documento foi identificado a partir da tabela"
    table_text = " ".join(
        page["texto_limpo"] for doc in documents for page in doc["paginas"]
    )
    for term in ("Undergraduate scholarship", "1.500,00", "Doctoral scholarship"):
        assert term in table_text
    assert documents[0]["pagina_inicio"] == 1