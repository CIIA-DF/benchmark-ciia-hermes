"""Schemas e utilitários das ferramentas do agente Hermes no formato OpenAI function calling."""

import copy
import hashlib
import importlib
import inspect
import json
from typing import Any

from pydantic import BaseModel

from contracts import models
from contracts.models import ReadInput, SearchInput, ToolContext, WriteInput

PendencyInput = getattr(models, "PendencyInput", WriteInput)

CONTEXT_FIELDS: frozenset[str] = frozenset(
    {"run_id", "process_id", "corpus_version", "requirements_version"}
)


def _class_docstrings() -> set[str]:
    return {
        inspect.cleandoc(value.__doc__)
        for value in vars(models).values()
        if isinstance(value, type) and issubclass(value, BaseModel) and value.__doc__
    }


def _drop_class_descriptions(schema: dict[str, Any], docstrings: set[str]) -> None:
    for node in [schema, *schema.get("$defs", {}).values()]:
        if isinstance(node, dict) and node.get("description") in docstrings:
            del node["description"]


def _clean_schema(raw_schema: dict[str, Any]) -> dict[str, Any]:
    """Remove campos de ToolContext, título e docstrings de classe do schema para a LLM."""
    cleaned = copy.deepcopy(raw_schema)
    _drop_class_descriptions(cleaned, _class_docstrings())
    properties = cleaned.get("properties")
    if isinstance(properties, dict):
        for field in CONTEXT_FIELDS:
            properties.pop(field, None)
    required = cleaned.get("required")
    if isinstance(required, list):
        cleaned["required"] = [field for field in required if field not in CONTEXT_FIELDS]
    cleaned.pop("title", None)
    return cleaned


def inject_tool_context(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    """Mescla argumentos do modelo com os valores oficiais e autenticados de ToolContext.

    A sobreposição é estrita: os valores do ToolContext autenticado sempre
    prevalecem sobre quaisquer campos homônimos enviados pelo LLM.
    """
    context_dict = context.model_dump(mode="json", include=set(CONTEXT_FIELDS))
    return {**arguments, **context_dict}


TOOL_DEFINITIONS = [
    (
        "consultar_processo",
        "Consulta o processo autorizado desta execução: título, versões do corpus e "
        "do checklist, completude da exportação e inventário de documentos. Use "
        "primeiro, para saber quais documentos existem antes de buscar ou ler. Não "
        "recebe argumentos: o processo vem do contexto autenticado. Retorna `process` "
        "(process_id, title, corpus_version, requirements_version, "
        "export_completeness, export_note) e `inventory`, com document_id, title, "
        "source, pages e sha256 de cada documento. Inventário vazio ou exportação "
        "partial/unknown não provam que um documento falta no processo original.",
        ToolContext,
    ),
    (
        "buscar_documentos",
        "Busca um texto literal nos trechos (chunks) do corpus autorizado e devolve "
        "os trechos que o contêm, com a localização exata. Use para achar onde um "
        "termo, nome, número ou frase aparece antes de ler ou citar. A busca não é "
        "semântica: a `query` é comparada como substring, sem diferenciar maiúsculas "
        "e minúsculas, então prefira termos curtos e exatos do documento. A ordem é "
        "por document_id e chunk_id, não por relevância, e só os primeiros `limit` "
        "trechos voltam. Retorna `items` (chunk_id, document_id, page, start, end, "
        "source, text), `export_completeness` e um aviso. Copie document_id, chunk_id "
        "e page de um item para usá-lo em `evidence` nas ferramentas de escrita. "
        "Nenhum resultado não prova ausência no processo original.",
        SearchInput,
    ),
    (
        "ler_documento",
        "Lê o texto de um documento do corpus autorizado, página por página, com "
        "título, origem e SHA-256. Use depois de `consultar_processo` ou "
        "`buscar_documentos`, para confirmar o contexto de um trecho antes de "
        "citá-lo. Peça em `pages` só as páginas necessárias, porque documentos "
        "inteiros podem ser longos. Retorna `document` (document_id, title, source, "
        "sha256 e `pages` com number e text). Documento ou página inexistente devolve "
        "erro `not_found`.",
        ReadInput,
    ),
    (
        "consultar_requisitos",
        "Lista os requisitos do checklist vinculado a esta execução. Use antes de "
        "avaliar o processo e antes de `registrar_pendencia`, que exige um "
        "requirement_id desta lista. Não recebe argumentos. Retorna `items`, com "
        "requirement_id, description e source de cada requisito.",
        ToolContext,
    ),
    (
        "registrar_pendencia",
        "Grava uma pendência: um requisito do checklist que o processo não atende ou "
        "não comprova, com o texto da pendência e as fontes que a sustentam. Use só "
        "depois de conferir o requisito (`consultar_requisitos`) e as fontes "
        "(`buscar_documentos` ou `ler_documento`). Cada evidência repete document_id, "
        "chunk_id e page de um trecho devolvido pela busca, ou aponta o inventário "
        "com kind=inventory. Retorna o comprovante: artifact_id, persisted_at, "
        "content_sha256 e replayed. Repetir a chamada com a mesma idempotency_key e o "
        "mesmo conteúdo devolve o comprovante anterior (replayed=true) sem gravar de "
        "novo; a mesma chave com outro conteúdo dá `idempotency_conflict`. Requisito "
        "ou fonte inexistente dá `validation_error`.",
        PendencyInput,
    ),
    (
        "salvar_minuta",
        "Grava uma minuta de texto fundamentada em fontes do corpus autorizado. Use "
        "ao final da análise, depois de conferir as fontes com `buscar_documentos` ou "
        "`ler_documento`. Cada evidência repete document_id, chunk_id e page de um "
        "trecho devolvido pela busca, ou aponta o inventário com kind=inventory. "
        "Retorna o comprovante: artifact_id, persisted_at, content_sha256 e replayed. "
        "Repetir a chamada com a mesma idempotency_key e o mesmo conteúdo devolve o "
        "comprovante anterior (replayed=true) sem gravar de novo; a mesma chave com "
        "outro conteúdo dá `idempotency_conflict`. Fonte inexistente dá "
        "`validation_error`.",
        WriteInput,
    ),
]


def _load_shared_catalog_module() -> Any | None:
    try:
        return importlib.import_module("contracts.catalog")
    except ImportError:
        return None


def tool_catalog() -> list[dict[str, Any]]:
    """Retorna o catálogo canônico de ferramentas sem expor ToolContext ao LLM."""
    shared = _load_shared_catalog_module()
    if shared is not None and callable(getattr(shared, "tool_catalog", None)):
        return list(shared.tool_catalog())
    return [
        {
            "name": name,
            "description": description,
            "parameters": _clean_schema(model.model_json_schema()),
        }
        for name, description, model in TOOL_DEFINITIONS
    ]


def openai_tools() -> list[dict[str, Any]]:
    """Catálogo no formato de function calling (/chat/completions)."""
    shared = _load_shared_catalog_module()
    if shared is not None and callable(getattr(shared, "openai_tools", None)):
        return list(shared.openai_tools())
    return [{"type": "function", "function": item} for item in tool_catalog()]


def hermes_tool_schemas() -> list[dict[str, Any]]:
    """Gera o catálogo das 6 ferramentas no formato OpenAI sem expor ToolContext ao LLM."""
    return openai_tools()


def catalog_version() -> str:
    """SHA-256 do catálogo em JSON canônico para registro em ExperimentRun.parameters."""
    shared = _load_shared_catalog_module()
    if shared is not None and callable(getattr(shared, "catalog_version", None)):
        return str(shared.catalog_version())
    canonical = json.dumps(
        tool_catalog(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


TOOLS = hermes_tool_schemas()
