"""Importador da saída do parser RAG: mapeamento, erros, idempotência e jornada das tools."""

import hashlib
import json

import pytest
from sqlalchemy.exc import SQLAlchemyError

import scripts.import_rag_export as module
from scripts.checklist import import_checklist
from scripts.import_rag_export import build_plan, import_export, main

PROCESSO = "00000-00000000/2026-00"
CORPUS = "rag-test-v1"
REQS = "demo-v1"


def page(number, text, flags=None):
    return {
        "pagina": number,
        "pagina_no_documento": number - 2,
        "texto_bruto": text,
        "texto_limpo": text,
        "flags": flags or [],
        "cobertura_imagens": 0.0,
    }


def line(**over):
    base = {
        "versao_formato": 1,
        "processo_sei": PROCESSO,
        "arquivo_origem": "exportacao-a.pdf",
        "documento_sei_id": "1000001",
        "rotulo": "Rótulo fictício",
        "tipo_documento": "Ofício",
        "numero_documento": "1",
        "assunto": "Assunto fictício",
        "data_documento": None,
        "pagina_inicio": 3,
        "pagina_fim": 4,
        "total_paginas": 2,
        "alertas": [],
        "paginas": [
            page(3, "Solicitação de material didático para o curso fictício de teste."),
            page(4, "Segunda página com o termo zebracinza e demais palavras."),
        ],
    }
    return {**base, **over}


def write(path, *rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", "utf-8")
    return path


def plan_for(*paths, completeness="unknown"):
    return build_plan(list(paths), CORPUS, REQS, "Processo fictício", completeness)


@pytest.fixture
def export(tmp_path):
    return write(tmp_path / "a.documentos.jsonl", line())


def test_mapping(export):
    row = json.loads(export.read_text("utf-8"))
    plan = plan_for(export, completeness="complete")
    assert plan.process.process_id == "00000-00000000_2026-00"
    assert PROCESSO in plan.process.export_note
    assert plan.process.export_completeness == "complete"
    document, items = plan.documents[0]
    assert document.document_id == "SEI-1000001"
    assert [p.number for p in document.pages] == [3, 4]
    assert document.pages[0].text == row["paginas"][0]["texto_limpo"]
    assert document.source == "exportacao-a.pdf"
    assert document.title == "Assunto fictício"
    expected = hashlib.sha256(
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert document.sha256 == expected
    assert items and {c.page for c in items} == {3, 4}


def test_derived_version_changes_with_export_or_completeness(export, tmp_path):
    same = write(tmp_path / "outra-copia.documentos.jsonl", line())
    changed = write(tmp_path / "alterado.documentos.jsonl", line(assunto="Outro assunto fictício"))

    def version(path, completeness="complete"):
        return build_plan(
            [path], None, REQS, "Processo fictício", completeness
        ).process.corpus_version

    assert version(export).startswith("sei-")
    assert version(export) == version(same)
    assert version(export) != version(changed)
    assert version(export) != version(export, "partial")


def test_pages_are_ordered_by_physical_number(tmp_path):
    row = line(paginas=[page(4, "Quarta página fictícia."), page(3, "Terceira página fictícia.")])
    document, _ = plan_for(write(tmp_path / "o.documentos.jsonl", row)).documents[0]
    assert [p.number for p in document.pages] == [3, 4]


def test_title_fallbacks(tmp_path):
    rows = [
        line(documento_sei_id="1", assunto=" ", rotulo="Só rótulo"),
        line(documento_sei_id="2", assunto=None, rotulo=None, tipo_documento=None),
    ]
    docs = plan_for(write(tmp_path / "t.documentos.jsonl", *rows)).documents
    assert docs[0][0].title == "Só rótulo"
    assert docs[1][0].title == "Documento SEI-2"


def test_missing_and_repeated_ids_use_deterministic_fallback(tmp_path):
    rows = [
        line(documento_sei_id=None, arquivo_origem="b.pdf", pagina_inicio=1),
        line(documento_sei_id="77", arquivo_origem="c.pdf", pagina_inicio=5),
        line(documento_sei_id="77", arquivo_origem="d.pdf", pagina_inicio=9),
    ]
    path = write(tmp_path / "x.documentos.jsonl", *rows)
    plan = plan_for(path)
    ids = [d.document_id for d, _ in plan.documents]
    assert ids[0] == "DOC-" + hashlib.sha256(b"b.pdf:1").hexdigest()[:16]
    assert ids[1] == "DOC-" + hashlib.sha256(b"c.pdf:5").hexdigest()[:16]
    assert ids[2] == "DOC-" + hashlib.sha256(b"d.pdf:9").hexdigest()[:16]
    assert "sem documento_sei_id" in plan.process.export_note
    assert "ID repetido 77" in plan.process.export_note
    assert plan_for(path).process.export_note == plan.process.export_note


def test_colliding_fallback_ids_fail(tmp_path):
    rows = [line(documento_sei_id=None), line(documento_sei_id=None)]
    with pytest.raises(ValueError, match="repete"):
        plan_for(write(tmp_path / "c.documentos.jsonl", *rows))


def test_page_without_text_is_omitted_and_listed(tmp_path):
    row = line(
        paginas=[page(3, "Texto fictício com conteúdo."), page(4, "   ", ["sem_texto"])],
        alertas=["a", "b"],
    )
    plan = plan_for(write(tmp_path / "p.documentos.jsonl", row), completeness="complete")
    document = plan.documents[0][0]
    assert [p.number for p in document.pages] == [3]
    assert plan.omitted_pages == [("exportacao-a.pdf", 4, ["sem_texto"])]
    assert plan.process.export_completeness == "partial"
    assert "exportacao-a.pdf p.4 [sem_texto]" in plan.process.export_note
    assert "alertas do parser: 2" in plan.process.export_note


def test_document_without_any_text_is_not_ingested(tmp_path):
    empty = line(documento_sei_id="9", paginas=[page(3, "", ["erro_extracao"])])
    plan = plan_for(write(tmp_path / "e.documentos.jsonl", line(), empty))
    assert [d.document_id for d, _ in plan.documents] == ["SEI-1000001"]
    assert plan.skipped_documents and "SEI-9" in plan.process.export_note
    assert plan.process.export_completeness == "partial"
    with pytest.raises(ValueError, match="Nenhum documento"):
        plan_for(write(tmp_path / "f.documentos.jsonl", empty))


def test_divergent_process_between_files_fails(tmp_path):
    a = write(tmp_path / "a.documentos.jsonl", line())
    b = write(tmp_path / "b.documentos.jsonl", line(processo_sei="11111-11111111/2026-11"))
    with pytest.raises(ValueError, match="processos diferentes"):
        plan_for(a, b)


def test_nul_in_text_fails(tmp_path):
    row = line(paginas=[page(3, "texto com \x00 nulo")])
    with pytest.raises(ValueError, match="U\\+0000"):
        plan_for(write(tmp_path / "n.documentos.jsonl", row))


def test_reimport_is_idempotent_and_changes_fail(engine, export, tmp_path):
    assert import_export(engine, plan_for(export)) > 0
    assert import_export(engine, plan_for(export)) == 0
    changed = json.loads(export.read_text("utf-8"))
    changed["paginas"][0]["texto_limpo"] += " alterado"
    (tmp_path / "v2").mkdir()
    other = write(tmp_path / "v2" / "a.documentos.jsonl", changed)
    assert plan_for(other).process.export_note == plan_for(export).process.export_note
    with pytest.raises(ValueError, match="imutável"):
        import_export(engine, plan_for(other))


def test_renamed_file_with_same_content_writes_nothing(engine, export, tmp_path):
    assert import_export(engine, plan_for(export)) > 0
    renamed = write(tmp_path / "outro-nome.documentos.jsonl", line())
    assert import_export(engine, plan_for(renamed)) == 0


def test_partial_failure_reports_progress(engine, tmp_path, monkeypatch):
    rows = [line(documento_sei_id="1"), line(documento_sei_id="2"), line(documento_sei_id="3")]
    plan = plan_for(write(tmp_path / "m.documentos.jsonl", *rows))
    real, calls = module.ingest, []

    def flaky(engine_, process, document, items):
        calls.append(document.document_id)
        if len(calls) == 2:
            raise SQLAlchemyError("boom")
        return real(engine_, process, document, items)

    monkeypatch.setattr(module, "ingest", flaky)
    with pytest.raises(ValueError, match="SEI-2.*Já gravados nesta execução: 1.*idempotente"):
        import_export(engine, plan)
    monkeypatch.setattr(module, "ingest", real)
    assert import_export(engine, plan) > 0  # só o que faltou
    assert import_export(engine, plan) == 0


def test_main_reports_storage_failure_without_traceback(export, tmp_path, monkeypatch, capsys):
    def broken(*_args):
        raise SQLAlchemyError("boom")

    monkeypatch.setattr(module, "ingest", broken)
    args = [str(export), "--corpus-version", CORPUS, "--requirements-version", REQS]
    args += ["--title", "F", "--database-url", f"sqlite:///{tmp_path / 'x.db'}"]
    with pytest.raises(SystemExit) as info:
        main(args)
    assert info.value.code == 1
    assert "Erro: " in capsys.readouterr().err


def test_same_file_twice_is_refused(export):
    with pytest.raises(ValueError, match=r"arquivo repetido: a\.documentos\.jsonl"):
        plan_for(export, export.parent / "." / export.name)


def test_numeric_sei_id_is_accepted_and_other_types_fail(tmp_path):
    ok = write(tmp_path / "n.documentos.jsonl", line(documento_sei_id=1000001))
    assert plan_for(ok).documents[0][0].document_id == "SEI-1000001"
    for bad in (True, 1.5, ["1"]):
        path = write(tmp_path / "b.documentos.jsonl", line(documento_sei_id=bad))
        with pytest.raises(ValueError, match="documento_sei_id"):
            plan_for(path)


def test_malformed_inputs_fail_clearly(tmp_path):
    bad_json = tmp_path / "j.documentos.jsonl"
    bad_json.write_text(json.dumps(line()) + "\n{nao e json\n", "utf-8")
    with pytest.raises(ValueError, match=r"j\.documentos\.jsonl:2"):
        plan_for(bad_json)
    with pytest.raises(ValueError, match="paginas deve ser uma lista"):
        plan_for(write(tmp_path / "p.documentos.jsonl", line(paginas="texto")))
    dup = line(paginas=[page(3, "um texto"), page(3, "outro texto")])
    with pytest.raises(ValueError, match="únicos"):
        plan_for(write(tmp_path / "d.documentos.jsonl", dup))
    row = line()
    del row["processo_sei"]
    with pytest.raises(ValueError, match="sem processo_sei"):
        plan_for(write(tmp_path / "s.documentos.jsonl", row))


def test_dry_run_does_not_write(export, tmp_path, capsys):
    database = f"sqlite:///{tmp_path / 'dry.db'}"
    args = [str(export), "--corpus-version", CORPUS, "--requirements-version", REQS]
    args += ["--title", "Fictício", "--database-url", database]
    main([*args, "--dry-run"])
    summary = json.loads(capsys.readouterr().out)
    assert summary["documents"] == 1 and summary["chunks_written"] is None
    assert not (tmp_path / "dry.db").exists()
    main(args)
    written = json.loads(capsys.readouterr().out)
    assert written["chunks_written"] == written["chunks"] > 0


@pytest.fixture
def corpus(engine, tmp_path):
    """Substitui o corpus sintético padrão: o `client` ingere o que o importador gravou."""
    path = write(tmp_path / "j.documentos.jsonl", line())
    plan = plan_for(path)
    import_export(engine, plan)
    return plan.process, plan.documents[0][0]


def test_end_to_end_journey(client, engine, corpus, context):
    process, _ = corpus
    # O fixture `client` já importou o checklist; repetir o mesmo conteúdo é idempotente.
    import_checklist(
        engine,
        process.process_id,
        process.corpus_version,
        process.requirements_version,
        [
            {
                "requirement_id": "REQ-DEMO-001",
                "description": "Checklist fictício de teste",
                "source": "Fixture sintética",
            }
        ],
    )
    found = client.post("/tools/buscar_documentos", json={**context, "query": "zebracinza"})
    assert found.status_code == 200, found.text
    hits = found.json()["items"]
    assert hits and hits[0]["document_id"] == "SEI-1000001" and hits[0]["page"] == 4
    read = client.post(
        "/tools/ler_documento", json={**context, "document_id": "SEI-1000001", "pages": [4]}
    )
    assert read.status_code == 200, read.text
    assert [p["number"] for p in read.json()["document"]["pages"]] == [4]
    body = {
        **context,
        "idempotency_key": "pend-rag-1",
        "requirement_id": "REQ-DEMO-001",
        "content": "Pendência fictícia fundamentada no trecho localizado.",
        "evidence": [
            {"document_id": hits[0]["document_id"], "chunk_id": hits[0]["chunk_id"], "page": 4}
        ],
        "evidence_note": "Trecho da página física 4.",
    }
    saved = client.post("/tools/registrar_pendencia", json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["artifact_id"]
