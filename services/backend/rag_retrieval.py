"""Cliente do ranking experimental para o corpus autorizado pelo Backend."""

import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Self

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from contracts.models import Identifier
from services.backend.errors import fail
from services.backend.storage import chunks

Mode = Literal["keyword", "dense", "hybrid", "hybrid_rerank"]
MODES = ("keyword", "dense", "hybrid", "hybrid_rerank")


def corpus_scope(process_id: str, corpus_version: str, items: Iterable[tuple[str, str]]) -> str:
    fingerprints = sorted(
        f"{key}:{hashlib.sha256(text.encode()).hexdigest()}" for key, text in items
    )
    values = "\n".join((process_id, corpus_version, *fingerprints))
    return "tool:" + hashlib.sha256(values.encode("utf-8")).hexdigest()


def scoped_chunk_id(scope: str, chunk_id: str) -> str:
    return hashlib.sha256(f"{scope}\n{chunk_id}".encode()).hexdigest()


class _Hit(BaseModel):
    chunk_id: Identifier
    text: str
    processo_sei: str


class _Ranking(BaseModel):
    mode: Mode
    corpus_scope: str
    results: list[_Hit]


@dataclass(frozen=True)
class RagRetriever:
    url: str
    corpus_version: str
    mode: str
    timeout: float = 35

    @classmethod
    def from_env(cls) -> Self | None:
        url = os.getenv("BACKEND_RAG_URL")
        if not url:
            return None
        base = httpx.URL(url)
        version = os.getenv("BACKEND_RAG_CORPUS_VERSION")
        mode = os.getenv("BACKEND_RAG_MODE", "hybrid")
        if (
            base.scheme != "http"
            or base.host not in {"127.0.0.1", "::1"}
            or base.path != "/"
            or base.query
            or base.fragment
            or base.userinfo
            or not version
            or mode not in MODES
        ):
            raise ValueError("Configure URL HTTP local, corpus e modo do RAG.")
        return cls(str(base.join("/api/query")), version, mode)

    def rank(self, engine, context, query, limit) -> dict[str, str]:
        with engine.connect() as conn:
            scoped = conn.execute(
                select(chunks.c.chunk_id, chunks.c.text).filter_by(
                    process_id=context["process_id"], corpus_version=context["corpus_version"]
                )
            ).tuples()
            items = dict(scoped.all())
        if not items:
            return {}
        scope = corpus_scope(context["process_id"], context["corpus_version"], items.items())
        by_rank_id = {scoped_chunk_id(scope, key): key for key in items}
        ranking = self._rank(scope, query, limit, context["run_id"])
        ordered = {hit.chunk_id: hit for hit in ranking.results}
        if (
            len(ordered) != len(ranking.results)
            or len(ordered) > limit
            or ordered.keys() - by_rank_id.keys()
        ):
            fail(503, "storage_unavailable", "Índice RAG incompatível.", context["run_id"])
        if any(items[by_rank_id[rank_id]] != hit.text for rank_id, hit in ordered.items()):
            fail(503, "storage_unavailable", "Índice RAG incompatível.", context["run_id"])
        return {by_rank_id[key]: hit.text for key, hit in ordered.items()}

    def _rank(self, scope, query, limit, run_id):
        try:
            response = httpx.post(
                self.url,
                json={"question": query, "top_k": limit, "mode": self.mode, "corpus_scope": scope},
                timeout=self.timeout,
                trust_env=False,
            )
            response.raise_for_status()
            ranking = _Ranking.model_validate_json(response.content)
        except (httpx.HTTPError, ValidationError):
            fail(503, "storage_unavailable", "Recuperação RAG indisponível.", run_id)
        if (
            ranking.corpus_scope != scope
            or ranking.mode != self.mode
            or any(hit.processo_sei != scope for hit in ranking.results)
        ):
            fail(503, "storage_unavailable", "Índice RAG incompatível.", run_id)
        return ranking
