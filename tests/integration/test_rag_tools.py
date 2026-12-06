import httpx
import pytest

from contracts.catalog import catalog_version, openai_tools
from pipelines.documents.ingest import chunk_document
from scripts.export_rag_corpus import build_snapshot
from scripts.verify_reference_queries import _open_run
from services.backend.rag_retrieval import scoped_chunk_id
from services.backend.storage import ingest


@pytest.fixture
def ranked_run(engine, corpus, monkeypatch, request):
    process, document = corpus
    monkeypatch.setenv("BACKEND_RAG_URL", "http://127.0.0.1:8010")
    monkeypatch.setenv("BACKEND_RAG_CORPUS_VERSION", process.corpus_version)
    client = request.getfixturevalue("client")
    second = document.model_copy(update={"document_id": "DOC-RAG-002", "source": "synthetic://two"})
    ingest(engine, process, second, chunk_document(second))
    run_id, headers, context, error = _open_run(
        client,
        client.operator_headers,
        client.worker_headers,
        "simulation",
        {**process.model_dump(), "id": "RAG-TOOLS"},
        process.requirements_version,
    )
    assert run_id and error is None
    (snapshot,) = build_snapshot(engine, process.corpus_version)["processes"]
    return client, headers, context, snapshot


def _remote_hits(snapshot, items):
    return [
        {
            "chunk_id": scoped_chunk_id(snapshot["scope"], item["chunk_id"]),
            "processo_sei": snapshot["scope"],
            "text": item["text"],
        }
        for item in items
    ]


def test_tool_ranked_results_reuse_canonical_chunks(ranked_run, monkeypatch):
    client, headers, context, snapshot = ranked_run
    chosen = [snapshot["chunks"][0]]
    chosen.append(
        next(row for row in snapshot["chunks"] if row["document_id"] != chosen[0]["document_id"])
    )
    calls = []

    def rank(url, *, json, timeout, trust_env):
        calls.append(json)
        assert url == "http://127.0.0.1:8010/api/query" and not trust_env
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "mode": "hybrid",
                "corpus_scope": snapshot["scope"],
                "results": _remote_hits(snapshot, chosen),
            },
        )

    original_catalog = catalog_version()
    monkeypatch.setattr(httpx, "post", rank)
    wrong = client.post(
        "/tools/buscar_documentos",
        json={**context, "corpus_version": "wrong", "query": "termo"},
        headers=headers,
    )
    assert wrong.status_code == 403 and calls == []
    body = {**context, "query": "termo fora dos recortes", "limit": 2}
    for _ in range(2):
        response = client.post("/tools/buscar_documentos", json=body, headers=headers)
        assert response.status_code == 200
        assert response.json()["items"] == chosen
    assert (
        calls[0]
        == calls[1]
        == {
            "question": body["query"],
            "top_k": 2,
            "mode": "hybrid",
            "corpus_scope": snapshot["scope"],
        }
    )
    assert len(openai_tools()) == 6 and catalog_version() == original_catalog


@pytest.mark.parametrize("behavior", ["empty", "stale", "tampered", "timeout"])
def test_tool_handles_rag_failures_without_exposing_hits(ranked_run, monkeypatch, behavior):
    client, headers, context, snapshot = ranked_run

    def rank(url, **_):
        if behavior == "timeout":
            raise httpx.ReadTimeout("timeout")
        hits = [] if behavior == "empty" else _remote_hits(snapshot, snapshot["chunks"][:1])
        if behavior == "stale":
            hits[0]["chunk_id"] = "c" * 64
        if behavior == "tampered":
            hits[0]["text"] = "conteúdo forjado"
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"mode": "hybrid", "corpus_scope": snapshot["scope"], "results": hits},
        )

    monkeypatch.setattr(httpx, "post", rank)
    response = client.post(
        "/tools/buscar_documentos", json={**context, "query": "termo"}, headers=headers
    )
    if behavior == "empty":
        assert response.status_code == 200 and response.json()["items"] == []
    else:
        assert response.status_code == 503 and "conteúdo forjado" not in response.text
        assert response.json()["code"] == "storage_unavailable"
