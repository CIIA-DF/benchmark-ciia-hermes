"""Verificador de consultas de referência executado em processo contra o app ASGI."""

import copy
import json
from pathlib import Path

import pytest

from scripts.demo import ROOT
from scripts.verify_reference_queries import load_queries, verify_all, verify_item

EXAMPLE = ROOT / "examples/reference_queries.example.json"


@pytest.fixture
def items(corpus):
    # O fixture `corpus` usa um process_id único; reaponta o exemplo sintético para ele.
    process, _ = corpus
    loaded = load_queries(EXAMPLE)
    for item in loaded:
        item["process_id"] = process.process_id
    return loaded


def run(client, item):
    return verify_item(client, client.operator_headers, client.worker_headers, item)


def test_example_file_passes(client, items):
    results = verify_all(client, client.operator_headers, client.worker_headers, items)
    assert [r["result"] for r in results] == ["ok"] * len(items), results
    assert all(r["problems"] == [] for r in results)


def test_wrong_page_fails(client, items):
    item = copy.deepcopy(items[0])
    item["expected"][0]["page"] = 2
    result = run(client, item)
    assert result["result"] == "fail"
    assert any("ausente da busca" in problem for problem in result["problems"])


def test_wrong_offsets_fail(client, items):
    item = copy.deepcopy(items[0])
    item["expected"][0]["end"] = 139
    result = run(client, item)
    assert result["result"] == "fail"
    assert any("ausente da busca" in problem for problem in result["problems"])


def test_unknown_document_fails(client, items):
    item = copy.deepcopy(items[0])
    item["expected"][0]["document_id"] = "DOC-INEXISTENTE"
    result = run(client, item)
    assert result["result"] == "fail"
    assert len(result["problems"]) >= 2  # ausente da busca e leitura recusada


def test_other_process_or_corpus_is_not_satisfied(client, items):
    # Sem concessão para outro processo ou corpus, o run nem abre: nada vaza entre escopos.
    other_process = {**copy.deepcopy(items[0]), "process_id": "PROC-OUTRO"}
    other_corpus = {**copy.deepcopy(items[0]), "corpus_version": "synthetic-v2"}
    for item in (other_process, other_corpus):
        result = run(client, item)
        assert result["result"] == "fail"
        assert any("recusada" in p for p in result["problems"])


def test_problems_do_not_leak_document_text(client, items):
    item = copy.deepcopy(items[0])
    item["expected"][0]["end"] = 100
    serialized = json.dumps(run(client, item), ensure_ascii=False)
    assert "FICTÍCIO" not in serialized and "oficina" not in serialized


def test_load_queries_rejects_malformed_file(tmp_path: Path):
    path = tmp_path / "q.json"
    path.write_text(json.dumps([{"id": "X", "query": "a"}]), encoding="utf-8")
    with pytest.raises(ValueError):
        load_queries(path)
