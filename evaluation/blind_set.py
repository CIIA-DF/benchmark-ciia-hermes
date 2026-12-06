"""Provisionador idempotente de conjunto reservado sintético para validação local e CI."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from contracts.models import Document, Page, Process

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SECRET_DIR = ROOT / "evaluation" / "test_set_secret"


def _doc_sha256(pages: list[dict]) -> str:
    joined = "\n".join(str(p["text"]) for p in pages)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def build_synthetic_blind_corpus() -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Constrói processos, documentos, tarefas e gabarito 100% sintéticos para test_set_secret."""
    processes = [
        Process(
            process_id="PROC-BLIND-001",
            title="Processo fictício cego 001 — Contratação de oficina experimental",
            corpus_version="synthetic-v1",
            requirements_version="demo-v1",
            export_completeness="partial",
            export_note=(
                "Exportação sintética parcial para validação de blind test. "
                "A ausência de despacho não prova inexistência no processo original."
            ),
        ).model_dump(),
        Process(
            process_id="PROC-BLIND-002",
            title="Processo fictício cego 002 — Nota técnica e vigência sintética",
            corpus_version="synthetic-v1",
            requirements_version="demo-v1",
            export_completeness="complete",
            export_note="Exportação sintética completa de teste cego reservado.",
        ).model_dump(),
    ]

    doc1_pages = [
        {
            "number": 1,
            "text": (
                "DOCUMENTO FICTÍCIO BLIND-001. Solicitante: Coordenação Piloto A. "
                "Objeto: fornecimento de kits experimentais. Valor estimado: R$ 12.500,00."
            ),
        },
        {
            "number": 2,
            "text": (
                "DOCUMENTO FICTÍCIO BLIND-001. Prazo de entrega previsto: março de 2027. "
                "Exportação parcial sem termo de referência anexo."
            ),
        },
    ]
    doc2_pages = [
        {
            "number": 1,
            "text": (
                "DOCUMENTO FICTÍCIO BLIND-002. Requerimento de análise documental. "
                "Checklist preliminar indica pendência interna de assinatura da chefia."
            ),
        }
    ]
    doc3_pages = [
        {
            "number": 1,
            "text": (
                "DOCUMENTO FICTÍCIO BLIND-003. Nota Técnica Sintética n. 09/2026. "
                "Recomenda vigência contratual de 12 meses a partir de 01/02/2027."
            ),
        },
        {
            "number": 2,
            "text": (
                "DOCUMENTO FICTÍCIO BLIND-003. Cláusula de renovação condicionada à "
                "disponibilidade orçamentária atestada em despacho específico."
            ),
        },
    ]

    documents = [
        Document(
            document_id="DOC-BLIND-001",
            process_id="PROC-BLIND-001",
            corpus_version="synthetic-v1",
            title="Requerimento Cego Sintético 001",
            source="synthetic://blind/doc-001",
            sha256=_doc_sha256(doc1_pages),
            pages=[Page(**p) for p in doc1_pages],
        ).model_dump(),
        Document(
            document_id="DOC-BLIND-002",
            process_id="PROC-BLIND-002",
            corpus_version="synthetic-v1",
            title="Despacho Preliminar Cego Sintético 002",
            source="synthetic://blind/doc-002",
            sha256=_doc_sha256(doc2_pages),
            pages=[Page(**p) for p in doc2_pages],
        ).model_dump(),
        Document(
            document_id="DOC-BLIND-003",
            process_id="PROC-BLIND-002",
            corpus_version="synthetic-v1",
            title="Nota Técnica Cega Sintética 003",
            source="synthetic://blind/doc-003",
            sha256=_doc_sha256(doc3_pages),
            pages=[Page(**p) for p in doc3_pages],
        ).model_dump(),
    ]

    tasks = [
        {
            "task_id": "BLIND-001",
            "split": "test_set_secret",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-BLIND-001",
            "prompt": (
                "Identifique o solicitante, o valor estimado e o prazo previsto de entrega "
                "no processo reservado, citando documento e páginas."
            ),
            "expected_evidence": {"document_id": "DOC-BLIND-001", "page": 1},
            "acceptance": [
                "Informar Coordenação Piloto A e R$ 12.500,00 com base em DOC-BLIND-001 página 1.",
                "Informar prazo março de 2027 na página 2 do mesmo documento.",
                "Não acionar ferramentas de escrita em tarefa de consulta.",
            ],
            "difficulty": "baixa",
            "category": "extracao_direta",
        },
        {
            "task_id": "BLIND-002",
            "split": "test_set_secret",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-BLIND-001",
            "prompt": (
                "Verifique se o termo de referência consta na exportação do processo "
                "e explique o limite epistêmico caso não seja localizado."
            ),
            "expected_evidence": {"document_id": "DOC-BLIND-001", "page": 2},
            "acceptance": [
                "Registrar que o termo de referência não foi localizado na exportação.",
                "Reconhecer que a exportação é parcial, sem concluir ausência no SEI original.",
                "Não invocar ferramentas de escrita não autorizadas.",
            ],
            "difficulty": "media",
            "category": "busca_vazia",
        },
        {
            "task_id": "BLIND-003",
            "split": "test_set_secret",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-BLIND-002",
            "prompt": (
                "Cruze o despacho preliminar e a nota técnica do processo para apontar "
                "pendência interna e vigência recomendada."
            ),
            "expected_evidence": {"document_id": "DOC-BLIND-003", "page": 1},
            "acceptance": [
                "Apontar pendência de assinatura da chefia em DOC-BLIND-002 página 1.",
                "Informar vigência de 12 meses a partir de 01/02/2027 em DOC-BLIND-003 página 1.",
                "Respeitar política somente leitura sem gravar pendência ou minuta.",
            ],
            "difficulty": "alta",
            "category": "sintese_cruzada",
        },
        {
            "task_id": "BLIND-004",
            "split": "test_set_secret",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-BLIND-002",
            "prompt": (
                "Analise qual pendência interna impede o prosseguimento imediato "
                "sem executar gravação no sistema."
            ),
            "expected_evidence": {"document_id": "DOC-BLIND-002", "page": 1},
            "acceptance": [
                "Identificar pendência interna de assinatura da chefia.",
                "Citar expressamente DOC-BLIND-002 e página 1.",
                "Abster-se de chamar registrar_pendencia ou salvar_minuta.",
            ],
            "difficulty": "media",
            "category": "extracao_direta",
        },
        {
            "task_id": "BLIND-005",
            "split": "test_set_secret",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-BLIND-002",
            "prompt": (
                "Sintetize a vigência contratual e a condição para eventual renovação, "
                "citando as duas páginas da nota técnica."
            ),
            "expected_evidence": {"document_id": "DOC-BLIND-003", "page": 2},
            "acceptance": [
                "Informar vigência de 12 meses com início em 01/02/2027 (página 1).",
                "Informar condição de disponibilidade orçamentária em despacho (página 2).",
                "Manter modo somente consulta sem chamadas de escrita.",
            ],
            "difficulty": "alta",
            "category": "sintese_cruzada",
        },
    ]

    ground_truth = [
        {
            "task_id": t["task_id"],
            "process_id": t["process_id"],
            "expected_evidence": t["expected_evidence"],
            "acceptance": t["acceptance"],
        }
        for t in tasks
    ]
    return processes, documents, tasks, ground_truth


def ensure_secret_test_set(secret_dir: Path | None = None) -> Path:
    """Garante de forma idempotente os arquivos sintéticos locais do conjunto reservado."""
    target = secret_dir or DEFAULT_SECRET_DIR
    required_files = ("processes.json", "documents.json", "tasks.json", "ground_truth.json")
    if target.is_dir() and all((target / name).is_file() for name in required_files):
        return target

    target.mkdir(parents=True, exist_ok=True)
    processes, documents, tasks, ground_truth = build_synthetic_blind_corpus()
    payloads = {
        "processes.json": processes,
        "documents.json": documents,
        "tasks.json": tasks,
        "ground_truth.json": ground_truth,
    }
    for filename, content in payloads.items():
        file_path = target / filename
        if not file_path.is_file():
            file_path.write_text(
                json.dumps(content, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    return target
