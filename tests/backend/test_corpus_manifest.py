"""Manifesto do corpus: determinismo, sensibilidade a mudanças, somente leitura e sem texto."""

import json

import pytest
from sqlalchemy import func, select, update

from pipelines.documents.ingest import chunk_document
from scripts.corpus_manifest import UnknownCorpusVersion, build_manifest, main, render
from services.backend.storage import chunks, documents, ingest, processes


def seed(engine, corpus, version="manifest-v1", alter=False):
    process, document = corpus
    process = process.model_copy(update={"corpus_version": version})
    pages = list(document.pages)
    if alter:
        pages[0] = pages[0].model_copy(update={"text": pages[0].text + " alterado"})
    document = document.model_copy(
        update={"corpus_version": version, "pages": pages, "sha256": ("b" if alter else "a") * 64}
    )
    ingest(engine, process, document, chunk_document(document))
    return process, document


def counts(engine):
    with engine.connect() as connection:
        return [
            connection.execute(select(func.count()).select_from(table)).scalar_one()
            for table in (processes, documents, chunks)
        ]


def test_manifest_is_deterministic(engine, corpus):
    process, document = seed(engine, corpus)
    first, second = build_manifest(engine, "manifest-v1"), build_manifest(engine, "manifest-v1")
    assert render(first) == render(second)
    assert first["corpus_sha256"] == second["corpus_sha256"]
    entry = first["documents"][0]
    assert (entry["process_id"], entry["document_id"]) == (
        process.process_id,
        document.document_id,
    )
    assert entry["sha256"] == document.sha256
    assert entry["page_count"] == len(document.pages)
    assert entry["chunk_count"] == first["totals"]["chunks"] > 0
    assert entry["export_completeness"] == process.export_completeness
    assert first["totals"]["documents"] == 1


def test_changed_document_changes_corpus_hash(engine, corpus):
    seed(engine, corpus, "manifest-v1")
    seed(engine, corpus, "manifest-v2", alter=True)
    one, two = build_manifest(engine, "manifest-v1"), build_manifest(engine, "manifest-v2")
    assert one["corpus_sha256"] != two["corpus_sha256"]


def test_unknown_version_is_error(engine, capsys):
    with pytest.raises(UnknownCorpusVersion):
        build_manifest(engine, "nao-existe")
    assert (
        main(["nao-existe", "--database-url", engine.url.render_as_string(hide_password=False)])
        == 1
    )
    assert "desconhecida" in capsys.readouterr().err


def test_manifest_has_no_document_text(engine, corpus):
    _, document = seed(engine, corpus)
    output = render(build_manifest(engine, "manifest-v1"))
    assert all(page.text not in output for page in document.pages)
    assert all(item.text not in output for item in chunk_document(document))
    assert document.title not in output


def test_manifest_does_not_write(engine, corpus):
    seed(engine, corpus)
    before = counts(engine)
    build_manifest(engine, "manifest-v1")
    assert counts(engine) == before


def test_output_refuses_overwrite(engine, corpus, tmp_path, capsys):
    seed(engine, corpus)
    target = tmp_path / "manifest.json"
    args = ["manifest-v1", "--database-url", engine.url.render_as_string(hide_password=False)]
    assert main([*args, "--output", str(target)]) == 0
    saved = target.read_text(encoding="utf-8")
    assert json.loads(saved)["corpus_version"] == "manifest-v1"
    assert main([*args, "--output", str(target)]) == 1
    assert target.read_text(encoding="utf-8") == saved
    assert "Erro" in capsys.readouterr().err


def test_changed_chunk_text_changes_hashes(engine, corpus):
    seed(engine, corpus)
    before = build_manifest(engine, "manifest-v1")
    # Variante escrita só no teste, via SQL: mesmo sha256 de documento, um chunk com texto novo.
    with engine.begin() as connection:
        chunk_id = connection.execute(
            select(chunks.c.chunk_id).order_by(chunks.c.chunk_id).limit(1)
        ).scalar_one()
        connection.execute(
            update(chunks).where(chunks.c.chunk_id == chunk_id).values(text="texto fictício novo")
        )
    after = build_manifest(engine, "manifest-v1")
    assert before["documents"][0]["sha256"] == after["documents"][0]["sha256"]
    assert before["documents"][0]["chunks_sha256"] != after["documents"][0]["chunks_sha256"]
    assert before["corpus_sha256"] != after["corpus_sha256"]
    assert "texto fictício novo" not in render(after)
