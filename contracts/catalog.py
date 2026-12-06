"""Catálogo comum; argumentos do modelo nunca incluem contexto privilegiado."""

import hashlib
import inspect
import json
from copy import deepcopy
from typing import NamedTuple

from pydantic import BaseModel

from contracts import models
from contracts.models import (
    DocumentResult,
    PendencyInput,
    ProcessResult,
    ReadInput,
    RequirementsResult,
    SearchInput,
    SearchResult,
    ToolContext,
    WriteInput,
    WriteReceipt,
)


class ToolSpec(NamedTuple):
    input_model: type[BaseModel]
    description: str
    output_model: type[BaseModel]


TOOLS = {
    "consultar_processo": ToolSpec(
        ToolContext,
        "Consulta o processo autorizado desta execução: título, versões do corpus e do "
        "checklist, completude da exportação e inventário de documentos. Use primeiro, para "
        "saber quais documentos existem antes de buscar ou ler. Não recebe argumentos: o "
        "processo vem do contexto autenticado. Retorna `process` (process_id, title, "
        "corpus_version, requirements_version, export_completeness, export_note) e "
        "`inventory`, com document_id, title, source, pages e sha256 de cada documento. "
        "Inventário vazio ou exportação partial/unknown não provam que um documento falta "
        "no processo original.",
        ProcessResult,
    ),
    "buscar_documentos": ToolSpec(
        SearchInput,
        "Busca um texto literal nos trechos (chunks) do corpus autorizado e devolve os "
        "trechos que o contêm, com a localização exata. Use para achar onde um termo, nome, "
        "número ou frase aparece antes de ler ou citar. A busca não é semântica: a `query` "
        "é comparada como substring, sem diferenciar maiúsculas e minúsculas, então prefira "
        "termos curtos e exatos do documento. A ordem é por document_id e chunk_id, não por "
        "relevância, e só os primeiros `limit` trechos voltam. Retorna `items` (chunk_id, "
        "document_id, page, start, end, source, text), `export_completeness` e um aviso. "
        "Copie document_id, chunk_id e page de um item para usá-lo em `evidence` nas "
        "ferramentas de escrita. Nenhum resultado não prova ausência no processo original.",
        SearchResult,
    ),
    "ler_documento": ToolSpec(
        ReadInput,
        "Lê o texto de um documento do corpus autorizado, página por página, com título, "
        "origem e SHA-256. Use depois de `consultar_processo` ou `buscar_documentos`, para "
        "confirmar o contexto de um trecho antes de citá-lo. Peça em `pages` só as páginas "
        "necessárias, porque documentos inteiros podem ser longos. Retorna `document` "
        "(document_id, title, source, sha256 e `pages` com number e text). Documento ou "
        "página inexistente devolve erro `not_found`.",
        DocumentResult,
    ),
    "consultar_requisitos": ToolSpec(
        ToolContext,
        "Lista os requisitos do checklist vinculado a esta execução. Use antes de avaliar o "
        "processo e antes de `registrar_pendencia`, que exige um requirement_id desta lista. "
        "Não recebe argumentos. Retorna `items`, com requirement_id, description e source de "
        "cada requisito.",
        RequirementsResult,
    ),
    "registrar_pendencia": ToolSpec(
        PendencyInput,
        "Grava uma pendência: um requisito do checklist que o processo não atende ou não "
        "comprova, com o texto da pendência e as fontes que a sustentam. Use só depois de "
        "conferir o requisito (`consultar_requisitos`) e as fontes (`buscar_documentos` ou "
        "`ler_documento`). Cada evidência repete document_id, chunk_id e page de um trecho "
        "devolvido pela busca, ou aponta o inventário com kind=inventory. Retorna o "
        "comprovante: artifact_id, persisted_at, content_sha256 e replayed. Repetir a "
        "chamada com a mesma idempotency_key e o mesmo conteúdo devolve o comprovante "
        "anterior (replayed=true) sem gravar de novo; a mesma chave com outro conteúdo dá "
        "`idempotency_conflict`. Requisito ou fonte inexistente dá `validation_error`.",
        WriteReceipt,
    ),
    "salvar_minuta": ToolSpec(
        WriteInput,
        "Grava uma minuta de texto fundamentada em fontes do corpus autorizado. Use ao final "
        "da análise, depois de conferir as fontes com `buscar_documentos` ou `ler_documento`. "
        "Cada evidência repete document_id, chunk_id e page de um trecho devolvido pela "
        "busca, ou aponta o inventário com kind=inventory. Retorna o comprovante: "
        "artifact_id, persisted_at, content_sha256 e replayed. Repetir a chamada com a mesma "
        "idempotency_key e o mesmo conteúdo devolve o comprovante anterior (replayed=true) "
        "sem gravar de novo; a mesma chave com outro conteúdo dá `idempotency_conflict`. "
        "Fonte inexistente dá `validation_error`.",
        WriteReceipt,
    ),
}


def _class_docstrings() -> set[str]:
    # Docstrings de classe documentam o OpenAPI (ADR 010), mas não entram no prompt do modelo.
    return {
        inspect.cleandoc(value.__doc__)
        for value in vars(models).values()
        if isinstance(value, type) and issubclass(value, BaseModel) and value.__doc__
    }


def _drop_class_descriptions(schema: dict, docstrings: set[str]) -> None:
    for node in [schema, *schema.get("$defs", {}).values()]:
        if node.get("description") in docstrings:
            del node["description"]


def _drop_titles(node) -> None:
    # Títulos gerados pelo Pydantic só repetem o nome do campo em inglês ("Query", "Limit").
    if isinstance(node, dict):
        for key in ("properties", "$defs"):
            for child in node.get(key, {}).values():
                if isinstance(child, dict):
                    child.pop("title", None)
        for value in node.values():
            _drop_titles(value)
    elif isinstance(node, list):
        for value in node:
            _drop_titles(value)


def tool_catalog():
    """Gere o catálogo para o modelo sem campos do contexto autenticado do servidor."""
    docstrings = _class_docstrings()
    result = []
    for name, spec in TOOLS.items():
        model, description = spec.input_model, spec.description
        schema = deepcopy(model.model_json_schema())
        _drop_class_descriptions(schema, docstrings)
        for field in ToolContext.model_fields:
            schema["properties"].pop(field, None)
        schema["required"] = [
            field for field in schema.get("required", []) if field not in ToolContext.model_fields
        ]
        schema.pop("title", None)
        _drop_titles(schema)
        result.append({"name": name, "description": description, "parameters": schema})
    return result


def openai_tools() -> list[dict]:
    """Catálogo no formato de function calling (``/chat/completions`` e ``bind_tools``).

    Hermes e LangGraph devem enviar ao modelo estas mesmas definições, para que a comparação
    não dependa de descrições escritas por cada executor.
    """
    return [{"type": "function", "function": item} for item in tool_catalog()]


def catalog_version() -> str:
    """SHA-256 do catálogo em JSON canônico; registre em ``ExperimentRun.parameters``."""
    canonical = json.dumps(
        tool_catalog(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
