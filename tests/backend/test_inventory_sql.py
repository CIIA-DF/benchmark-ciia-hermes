"""Inventory extracts its fields in SQL and still rejects malformed payloads."""

from copy import deepcopy

import pytest
from sqlalchemy import select, update

from contracts.models import Document
from services.backend.storage import documents


def tamper(engine, context, mutate):
    scope = (
        documents.c.process_id == context["process_id"],
        documents.c.corpus_version == context["corpus_version"],
    )
    with engine.begin() as conn:
        row = conn.execute(select(documents).where(*scope)).mappings().one()
        payload = deepcopy(row["payload"])
        mutate(payload)
        conn.execute(
            update(documents)
            .where(*scope, documents.c.document_id == row["document_id"])
            .values(payload=payload)
        )


def test_inventory_matches_document_fixture(client, context, corpus):
    _, document = corpus
    result = client.post("/tools/consultar_processo", json=context)
    assert result.status_code == 200
    item = next(i for i in result.json()["inventory"] if i["document_id"] == document.document_id)
    assert item == {
        "document_id": document.document_id,
        "title": document.title,
        "source": document.source,
        "pages": len(document.pages),
        "sha256": document.sha256,
    }
    assert Document.model_validate(document.model_dump()).sha256 == item["sha256"]


def drop(field):
    return lambda payload: payload.pop(field)


def put(field, value):
    return lambda payload: payload.__setitem__(field, value)


@pytest.mark.parametrize(
    "mutate",
    [
        drop("title"),
        drop("source"),
        drop("pages"),
        drop("sha256"),
        put("title", 7),
        put("title", ""),
        put("sha256", 123),
        put("sha256", "ABC"),
        put("pages", "not-a-list"),
        put("pages", {"a": 1}),
        put("pages", None),
        put("pages", []),
        drop("document_id"),
    ],
)
def test_malformed_payload_is_invalid_response(client, context, engine, mutate):
    tamper(engine, context, mutate)
    result = client.post("/tools/consultar_processo", json=context)
    assert result.status_code == 500
    assert result.json()["code"] == "invalid_response"


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda p: p.update(title=7), id="title-number"),
        pytest.param(lambda p: p.update(source=True), id="source-bool"),
        pytest.param(lambda p: p.update(sha256=["a" * 64]), id="sha256-list"),
    ],
)
def test_inventory_rejects_non_string_json_without_coercion(client, context, engine, mutate):
    # Sem coerção: um número no payload não pode virar texto, em nenhum dialeto.
    tamper(engine, context, mutate)
    result = client.post("/tools/consultar_processo", json=context)
    assert result.status_code == 500
    assert result.json()["code"] == "invalid_response"
