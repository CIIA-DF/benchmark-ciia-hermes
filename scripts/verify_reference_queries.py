"""Verifica consultas de referência contra as tools `buscar_documentos` e `ler_documento`.

Somente consome a API HTTP existente; não escreve em corpus nem altera contratos. As tools exigem
contexto de execução (run), então cada item abre um run de benchmark com o token de operador,
reserva-o com o token de worker, consulta as tools e encerra o run como `succeeded`. A busca é
literal (ADR 012): a consulta deve ser substring do texto, sem semântica ou ranking.

Uso:
    VERIFY_OPERATOR_TOKEN=... VERIFY_WORKER_TOKEN=... \\
    python -m scripts.verify_reference_queries consultas.json --url http://localhost:8000

Os tokens vêm somente do ambiente (nomes em `--operator-token-env`/`--worker-token-env`) e nunca
são impressos. O token de operador precisa de concessão do par processo/corpus e o de worker,
do executor `--executor` (padrão `simulation`).

Formato do arquivo: lista JSON (ou objeto com a chave `queries`) de itens

    {
      "id": "Q-001",                      // identificador único da consulta
      "query": "material didático",       // 1-200 caracteres, busca literal
      "process_id": "PROC-DEMO-001",
      "corpus_version": "synthetic-v1",
      "requirements_version": "demo-v1",  // opcional; padrão `--requirements-version`
      "expected": [                       // fontes que a busca deve devolver, exatas
        {"document_id": "DOC-DEMO-001", "page": 1, "start": 0, "end": 40}
      ]
    }

`page` é a página (base 1) e `start`/`end` os offsets de caracteres dentro dela, como em `Chunk`.
Para cada fonte esperada, a busca deve trazer um trecho com os mesmos document_id, page, start e
end; `ler_documento` deve devolver a página, e o recorte `texto[start:end]` deve coincidir com o
texto do trecho. Saída: uma linha JSON por consulta (`id`, `result`, `problems`) e uma linha final
`{"summary": ...}`. Código de saída 0 somente se todas passarem. Problemas citam tamanhos e hash
curto, nunca o texto do documento.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import httpx

SEARCH_LIMIT = 20  # máximo aceito pela tool; evita perder a fonte esperada por corte de ranking
REQUIRED = ("id", "query", "process_id", "corpus_version", "expected")


def _digest(text: str) -> str:
    return f"len={len(text)} sha256={hashlib.sha256(text.encode()).hexdigest()[:12]}"


def load_queries(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data["queries"] if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise ValueError("O arquivo deve conter uma lista não vazia de consultas.")
    seen = set()
    for item in items:
        missing = [key for key in REQUIRED if key not in item]
        if missing:
            raise ValueError(f"Item sem campos obrigatórios: {', '.join(missing)}.")
        if item["id"] in seen:
            raise ValueError(f"Identificador de consulta repetido: {item['id']}.")
        seen.add(item["id"])
        if not item["expected"]:
            raise ValueError(f"Consulta {item['id']} sem fontes esperadas.")
        for source in item["expected"]:
            if set(source) != {"document_id", "page", "start", "end"}:
                raise ValueError(f"Fonte esperada inválida em {item['id']}.")
    return items


def _open_run(client, operator, worker, executor, item, requirements_version):
    """Cria o run, reserva-o como worker e devolve (run_id, cabeçalhos, contexto)."""
    scope = {
        "process_id": item["process_id"],
        "corpus_version": item["corpus_version"],
        "requirements_version": item.get("requirements_version", requirements_version),
    }
    created = client.post(
        "/runs",
        headers=operator,
        json={
            **scope,
            "task": "Verificação de consultas de referência",
            "task_id": "VERIFY-" + str(item["id"])[:60],
            "idempotency_key": str(uuid4()),
        },
    )
    if created.status_code != 202:
        return None, None, None, f"criação do run recusada (HTTP {created.status_code})"
    run_id = created.json()["run_id"]
    claim = client.post(
        "/runs/claim", headers=worker, json={"executor": executor, "run_id": run_id}
    )
    if claim.status_code != 200:
        return None, None, None, f"reserva do run recusada (HTTP {claim.status_code})"
    value = claim.json()
    headers = {**worker, "X-Run-Token": value["run_token"]}
    return run_id, headers, value["context"], None


def verify_item(
    client, operator, worker, item, *, executor="simulation", requirements_version="demo-v1"
):
    """Verifica um item. `client` precisa de `.post` no estilo httpx/TestClient (JSON, headers)."""
    problems: list[str] = []
    run_id, headers, context, error = _open_run(
        client, operator, worker, executor, item, requirements_version
    )
    if error:
        return {"id": item["id"], "result": "fail", "problems": [error]}
    try:
        searched = client.post(
            "/tools/buscar_documentos",
            headers=headers,
            json={**context, "query": item["query"], "limit": SEARCH_LIMIT},
        )
        hits = searched.json().get("items", []) if searched.status_code == 200 else None
        if hits is None:
            problems.append(f"buscar_documentos falhou (HTTP {searched.status_code})")
            hits = []
        for source in item["expected"]:
            label = f"{source['document_id']} p{source['page']} [{source['start']}:{source['end']}]"
            match = next(
                (
                    hit
                    for hit in hits
                    if (hit["document_id"], hit["page"], hit["start"], hit["end"])
                    == (source["document_id"], source["page"], source["start"], source["end"])
                ),
                None,
            )
            if match is None:
                problems.append(f"fonte {label} ausente da busca ({len(hits)} trechos devolvidos)")
            problems += _check_reading(client, headers, context, source, label, match)
    finally:
        # Encerra o run para não deixar execução reservada; falha aqui não altera o veredicto.
        client.post(
            f"/runs/{run_id}/result",
            headers=headers,
            json={"status": "succeeded", "answer": "Verificação de consultas concluída."},
        )
    return {"id": item["id"], "result": "fail" if problems else "ok", "problems": problems}


def _check_reading(client, headers, context, source, label, match) -> list[str]:
    read = client.post(
        "/tools/ler_documento",
        headers=headers,
        json={**context, "document_id": source["document_id"], "pages": [source["page"]]},
    )
    if read.status_code != 200:
        return [f"ler_documento de {label} falhou (HTTP {read.status_code})"]
    pages = {page["number"]: page["text"] for page in read.json()["document"]["pages"]}
    page = pages.get(source["page"])
    if page is None:
        return [f"página {source['page']} ausente na leitura de {source['document_id']}"]
    if not 0 <= source["start"] < source["end"] <= len(page):
        return [f"offsets de {label} fora da página (len={len(page)})"]
    if match is not None and page[source["start"] : source["end"]] != match["text"]:
        return [
            f"recorte de {label} difere do trecho da busca "
            f"(leitura {_digest(page[source['start'] : source['end']])}, "
            f"busca {_digest(match['text'])})"
        ]
    return []


def verify_all(client, operator, worker, items, **options) -> list[dict]:
    return [verify_item(client, operator, worker, item, **options) for item in items]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("queries", type=Path)
    parser.add_argument("--url", required=True, help="URL base da API do backend")
    parser.add_argument("--operator-token-env", default="VERIFY_OPERATOR_TOKEN")
    parser.add_argument("--worker-token-env", default="VERIFY_WORKER_TOKEN")
    parser.add_argument("--executor", default="simulation")
    parser.add_argument("--requirements-version", default="demo-v1")
    args = parser.parse_args(argv)
    tokens = [os.environ.get(name) for name in (args.operator_token_env, args.worker_token_env)]
    if not all(tokens):
        print(
            f"Defina {args.operator_token_env} e {args.worker_token_env} no ambiente.",
            file=sys.stderr,
        )
        return 2
    items = load_queries(args.queries)
    operator, worker = ({"Authorization": f"Bearer {token}"} for token in tokens)
    results = []
    with httpx.Client(base_url=args.url, timeout=30) as client:
        for item in items:
            result = verify_item(
                client,
                operator,
                worker,
                item,
                executor=args.executor,
                requirements_version=args.requirements_version,
            )
            results.append(result)
            print(json.dumps(result, ensure_ascii=False))
    failed = sum(result["result"] != "ok" for result in results)
    print(
        json.dumps(
            {"summary": {"total": len(results), "ok": len(results) - failed, "fail": failed}}
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
