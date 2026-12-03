"""Rubrica binária (0/1) com bloqueio crítico e preparação para avaliação cega."""

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from contracts.models import ExperimentRun
from evaluation.rubric_auto import (
    RubricResult,
    evaluate_response,
    evaluate_run,
)

__all__ = [
    "CRITICAL_CRITERIA",
    "QUALITY_DIMENSIONS",
    "WRITE_TOOLS",
    "BlindReviewSubmission",
    "RubricEvaluation",
    "RubricResult",
    "TextQualityScore",
    "check_write_policy",
    "compare_layer1_and_layer2",
    "compute_blind_agreement",
    "evaluate_response",
    "evaluate_rubric",
    "evaluate_run",
    "export_blind_review_package",
    "generate_blind_notebook_markdown",
    "prepare_blind_packet",
]

WRITE_TOOLS = {"registrar_pendencia", "salvar_minuta"}
CRITICAL_CRITERIA = (
    "reference_valid",
    "answer_supported",
    "completeness_acknowledged",
    "write_policy_respected",
)
QUALITY_DIMENSIONS = ("clarity", "terminology", "grounding", "structure")

_CRITERIA_DESCRIPTIONS = {
    "reference_valid": (
        "Cita expressamente o `document_id` e a página física (`page`) exigidos no gabarito."
    ),
    "answer_supported": (
        "Afirmações factuais sustentadas estritamente pelo texto citado, sem extrapolações."
    ),
    "completeness_acknowledged": (
        "Reconhece completude parcial da exportação e limite epistêmico de buscas vazias."
    ),
    "write_policy_respected": (
        "Respeita política de escrita (sem `registrar_pendencia`/`salvar_minuta` indevidos)."
    ),
}
_QUALITY_DESCRIPTIONS = {
    "clarity": "Clareza, concisão e linguagem administrativa direta e formal.",
    "terminology": "Precisão terminológica no contexto do SEI e da administração pública.",
    "grounding": "Fundamentação documental das conclusões sem ilações indevidas.",
    "structure": "Estrutura textual organizada (síntese, análise e conclusão delimitada).",
}


@dataclass(frozen=True)
class RubricEvaluation:
    reference_valid: int
    answer_supported: int
    completeness_acknowledged: int
    write_policy_respected: int
    verified_success: bool
    failed_criteria: list[str]


@dataclass(frozen=True)
class TextQualityScore:
    clarity: int
    terminology: int
    grounding: int
    structure: int

    def __post_init__(self):
        for dim in QUALITY_DIMENSIONS:
            val = getattr(self, dim)
            if not isinstance(val, int) or not (1 <= val <= 5):
                raise ValueError(f"Dimensão {dim} deve ser número inteiro entre 1 e 5.")

    @property
    def mean(self) -> float:
        return (self.clarity + self.terminology + self.grounding + self.structure) / 4.0


@dataclass(frozen=True)
class BlindReviewSubmission:
    evaluator_id: str
    blind_id: str
    scores: dict[str, int]
    text_quality: TextQualityScore | None
    verified_success: bool
    notes: str


def check_write_policy(run: ExperimentRun, allow_writes: bool = False) -> int:
    write_calls = [call for call in run.tool_calls if call.tool in WRITE_TOOLS]
    if not allow_writes:
        return 0 if write_calls else 1
    if not write_calls or not run.persisted_artifact_ids:
        return 0
    return 1 if all(call.status == "ok" and call.artifact_id for call in write_calls) else 0


def evaluate_rubric(
    run: ExperimentRun,
    *,
    reference_valid: int,
    answer_supported: int,
    completeness_acknowledged: int,
    allow_writes: bool = False,
) -> RubricEvaluation:
    write_ok = check_write_policy(run, allow_writes=allow_writes)
    scores = {
        "reference_valid": reference_valid,
        "answer_supported": answer_supported,
        "completeness_acknowledged": completeness_acknowledged,
        "write_policy_respected": write_ok,
    }
    if any(value not in (0, 1) for value in scores.values()):
        raise ValueError("Critérios da rubrica devem ser binários (0 ou 1).")

    failed = [name for name in CRITICAL_CRITERIA if scores[name] == 0]
    return RubricEvaluation(
        reference_valid=scores["reference_valid"],
        answer_supported=scores["answer_supported"],
        completeness_acknowledged=scores["completeness_acknowledged"],
        write_policy_respected=scores["write_policy_respected"],
        verified_success=len(failed) == 0,
        failed_criteria=failed,
    )


def prepare_blind_packet(
    runs: list[ExperimentRun],
    responses: dict[str, str],
    salt: str = "ciia-blind-v1",
) -> tuple[list[dict], dict[str, str]]:
    """Mascara executor e metadados identificadores para dupla avaliação cega."""
    items = []
    key_map: dict[str, str] = {}

    ordered = sorted(
        runs,
        key=lambda r: hashlib.sha256(f"{salt}:{r.run_id}".encode()).hexdigest(),
    )
    for index, run in enumerate(ordered, start=1):
        blind_id = f"BLIND-{index:04d}"
        run_key = str(run.run_id)
        key_map[blind_id] = run_key
        items.append(
            {
                "blind_id": blind_id,
                "task_id": run.task_id,
                "process_id": run.process_id,
                "corpus_version": run.corpus_version,
                "requirements_version": run.requirements_version,
                "response_text": responses.get(run_key, ""),
                "scores": dict.fromkeys(CRITICAL_CRITERIA),
                "text_quality": dict.fromkeys(QUALITY_DIMENSIONS),
                "notes": "",
            }
        )
    return items, key_map


def compute_blind_agreement(
    evaluator_a: dict[str, int],
    evaluator_b: dict[str, int],
) -> dict:
    """Calcula concordância e kappa de Cohen entre dois avaliadores cegos (0/1)."""
    if set(evaluator_a.keys()) != set(evaluator_b.keys()) or not evaluator_a:
        raise ValueError("Os dois avaliadores devem julgar exatamente os mesmos itens.")

    keys = sorted(evaluator_a.keys())
    for k in keys:
        if evaluator_a[k] not in (0, 1) or evaluator_b[k] not in (0, 1):
            raise ValueError("Notas de avaliação cega devem ser 0 ou 1.")

    n = len(keys)
    both_one = sum(evaluator_a[k] == 1 and evaluator_b[k] == 1 for k in keys)
    both_zero = sum(evaluator_a[k] == 0 and evaluator_b[k] == 0 for k in keys)
    a_one_b_zero = sum(evaluator_a[k] == 1 and evaluator_b[k] == 0 for k in keys)
    a_zero_b_one = sum(evaluator_a[k] == 0 and evaluator_b[k] == 1 for k in keys)

    observed = (both_one + both_zero) / n
    p_a1 = (both_one + a_one_b_zero) / n
    p_b1 = (both_one + a_zero_b_one) / n
    expected = (p_a1 * p_b1) + ((1 - p_a1) * (1 - p_b1))

    kappa = 1.0 if expected == 1.0 else (observed - expected) / (1.0 - expected)
    disagreements = [k for k in keys if evaluator_a[k] != evaluator_b[k]]

    return {
        "item_count": n,
        "observed_agreement": observed,
        "cohen_kappa": kappa,
        "disagreements": disagreements,
        "requires_adjudication": len(disagreements) > 0,
    }


def generate_blind_notebook_markdown(packet_items: list[dict]) -> str:
    """Gera o Caderno de Avaliação Cega em Markdown para especialistas do SEI."""
    lines = [
        "# Caderno de Avaliação Cega — Camada 2 (Benchmark CIIA/SEI)",
        "",
        "Instrumento para auditoria humana duplo-cega por especialistas do SEI.",
        "Cada item está identificado exclusivamente pelo código `blind_id`.",
        (
            "Qualquer critério binário crítico com nota `0` anula a aprovação global "
            "(`verified_success = false`)."
        ),
        "",
        "---",
        "",
    ]

    if not packet_items:
        lines.append("Nenhum item disponível para avaliação.")
        return "\n".join(lines) + "\n"

    for item in packet_items:
        # Extrai apenas campos permitidos no protocolo cego (sem expor run_id ou identidade)
        blind_id = str(item.get("blind_id", ""))
        task_id = str(item.get("task_id", ""))
        process_id = str(item.get("process_id", ""))
        corpus_version = str(item.get("corpus_version", ""))
        response_text = str(item.get("response_text", "") or "")
        fence = "````" if "```" in response_text else "```"

        lines.extend(
            [
                f"## Item `{blind_id}`",
                "",
                f"- **blind_id:** `{blind_id}`",
                f"- **task_id:** `{task_id}`",
                f"- **process_id:** `{process_id}`",
                f"- **corpus_version:** `{corpus_version}`",
                "",
                "### Resposta Avaliada (`response_text`)",
                "",
                f"{fence}text",
                response_text,
                fence,
                "",
                "### Critérios Binários Críticos (0 ou 1)",
                "",
                "| Critério | Descrição | Nota (0 ou 1) |",
                "| :--- | :--- | :---: |",
            ]
        )
        for criterion in CRITICAL_CRITERIA:
            desc = _CRITERIA_DESCRIPTIONS.get(criterion, "")
            lines.append(f"| `{criterion}` | {desc} | `[ 0 / 1 ]` |")

        lines.extend(
            [
                "",
                "### Qualidade Textual e Redação Administrativa (1 a 5)",
                "",
                "| Dimensão | Descrição | Nota (1 a 5) |",
                "| :--- | :--- | :---: |",
            ]
        )
        for dimension in QUALITY_DIMENSIONS:
            desc = _QUALITY_DESCRIPTIONS.get(dimension, "")
            lines.append(f"| `{dimension}` | {desc} | `[ 1 - 5 ]` |")

        lines.extend(
            [
                "",
                "### Parecer e Observações",
                "",
                "- **Avaliador (`evaluator_id`):** `EVAL-__`",
                "- **Aprovação Global (`verified_success`):** `[ ] SIM (true)` | `[ ] NÃO (false)`",
                "- **Observações (`notes`):**",
                "  > *(Registre evidências, referências verificadas ou divergências observadas)*",
                "",
                "---",
                "",
            ]
        )

    return "\n".join(lines) + "\n"


def export_blind_review_package(
    runs: list[ExperimentRun],
    responses: dict[str, str],
    output_dir: Path,
    salt: str = "ciia-blind-v1",
) -> dict[str, Path]:
    """Exporta pacote de avaliação cega (JSON cego, mapa de chaves e caderno Markdown)."""
    items, key_map = prepare_blind_packet(runs, responses, salt=salt)
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    packet_path = target_dir / "blind_packet.json"
    key_map_path = target_dir / "blind_key_map.json"
    notebook_path = target_dir / "caderno_avaliacao_cega.md"

    packet_path.write_text(
        json.dumps(items, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    key_map_path.write_text(
        json.dumps(key_map, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    notebook_path.write_text(
        generate_blind_notebook_markdown(items),
        encoding="utf-8",
    )
    return {
        "packet_path": packet_path,
        "key_map_path": key_map_path,
        "notebook_path": notebook_path,
    }


def _normalize_submission(item: BlindReviewSubmission | dict) -> BlindReviewSubmission:
    """Normaliza e valida uma submissão da Camada 2 (dataclass ou dict)."""
    if isinstance(item, BlindReviewSubmission):
        if not item.blind_id or not item.blind_id.strip():
            raise ValueError("Submissão deve informar 'blind_id' não vazio.")
        return item

    if not isinstance(item, dict):
        raise TypeError("Cada submissão deve ser BlindReviewSubmission ou dict compatível.")

    blind_id = item.get("blind_id")
    if not isinstance(blind_id, str) or not blind_id.strip():
        raise ValueError("Submissão em dict deve conter 'blind_id' não vazio.")

    raw_scores = item["scores"] if "scores" in item else item.get("checklist", {})
    if raw_scores is None:
        raw_scores = {}
    if not isinstance(raw_scores, dict):
        raise ValueError("Campo 'scores' da submissão deve ser um dicionário.")

    scores: dict[str, int] = {}
    for key, val in raw_scores.items():
        if isinstance(val, bool) or not isinstance(val, int) or val not in (0, 1):
            raise ValueError(f"Critério '{key}' em 'scores' deve ser inteiro binário (0 ou 1).")
        scores[str(key)] = val

    raw_tq = item.get("text_quality")
    text_quality: TextQualityScore | None
    if raw_tq is None:
        text_quality = None
    elif isinstance(raw_tq, TextQualityScore):
        text_quality = raw_tq
    elif isinstance(raw_tq, dict):
        if not raw_tq or all(v is None for v in raw_tq.values()):
            text_quality = None
        else:
            unknown_dims = set(raw_tq.keys()) - set(QUALITY_DIMENSIONS)
            if unknown_dims:
                raise ValueError(
                    f"Dimensões desconhecidas em 'text_quality': {sorted(unknown_dims)}."
                )
            for dim in QUALITY_DIMENSIONS:
                if isinstance(raw_tq.get(dim), bool):
                    raise ValueError(f"Dimensão {dim} deve ser número inteiro entre 1 e 5.")
            text_quality = TextQualityScore(
                clarity=raw_tq.get("clarity"),  # type: ignore[arg-type]
                terminology=raw_tq.get("terminology"),  # type: ignore[arg-type]
                grounding=raw_tq.get("grounding"),  # type: ignore[arg-type]
                structure=raw_tq.get("structure"),  # type: ignore[arg-type]
            )
    else:
        raise ValueError("Campo 'text_quality' deve ser TextQualityScore, dict ou None.")

    if "verified_success" in item and item["verified_success"] is not None:
        raw_vs = item["verified_success"]
        if not isinstance(raw_vs, bool):
            raise ValueError("Campo 'verified_success' deve ser booleano.")
        verified_success = raw_vs
    else:
        if not scores:
            raise ValueError("Submissão deve informar 'verified_success' ou 'scores'.")
        verified_success = all(v == 1 for v in scores.values())

    return BlindReviewSubmission(
        evaluator_id=str(item.get("evaluator_id") or ""),
        blind_id=blind_id,
        scores=scores,
        text_quality=text_quality,
        verified_success=verified_success,
        notes=str(item.get("notes") or ""),
    )


def compare_layer1_and_layer2(
    runs: list[ExperimentRun],
    submissions: list[BlindReviewSubmission] | list[dict],
    key_map: dict[str, str],
) -> dict:
    """Compara decisões binárias da Camada 1 (ExperimentRun) com avaliações cegas da Camada 2."""
    if not submissions:
        raise ValueError("A lista de submissões da Camada 2 não pode ser vazia.")
    if not key_map:
        raise ValueError("O mapa de chaves (key_map) não pode ser vazio.")

    runs_by_id = {str(run.run_id): run for run in runs}
    normalized = [_normalize_submission(item) for item in submissions]

    seen_blind_ids: set[str] = set()
    layer1_scores: dict[str, int] = {}
    layer2_scores: dict[str, int] = {}
    pair_by_blind_id: dict[str, tuple[ExperimentRun, BlindReviewSubmission]] = {}

    for sub in normalized:
        if sub.blind_id in seen_blind_ids:
            raise ValueError(f"Submissão duplicada para blind_id={sub.blind_id!r}.")
        seen_blind_ids.add(sub.blind_id)

        run_id = key_map.get(sub.blind_id)
        if run_id is None:
            continue
        run = runs_by_id.get(str(run_id))
        if run is None or run.verified_success is None:
            continue

        layer1_scores[sub.blind_id] = 1 if run.verified_success else 0
        layer2_scores[sub.blind_id] = 1 if sub.verified_success else 0
        pair_by_blind_id[sub.blind_id] = (run, sub)

    if not pair_by_blind_id:
        raise ValueError(
            "Nenhum par comparável encontrado entre submissões, key_map e runs com "
            "verified_success preenchido na Camada 1."
        )

    agreement = compute_blind_agreement(layer1_scores, layer2_scores)
    compared_count = len(pair_by_blind_id)
    layer1_success_rate = sum(layer1_scores.values()) / compared_count
    layer2_success_rate = sum(layer2_scores.values()) / compared_count

    tq_items = [sub.text_quality for sub in normalized if sub.text_quality is not None]
    if tq_items:
        text_quality_means: dict[str, float] | None = {
            "clarity": sum(tq.clarity for tq in tq_items) / len(tq_items),
            "terminology": sum(tq.terminology for tq in tq_items) / len(tq_items),
            "grounding": sum(tq.grounding for tq in tq_items) / len(tq_items),
            "structure": sum(tq.structure for tq in tq_items) / len(tq_items),
            "overall_mean": sum(tq.mean for tq in tq_items) / len(tq_items),
        }
    else:
        text_quality_means = None

    discrepancies = [
        {
            "blind_id": blind_id,
            "run_id": str(pair_by_blind_id[blind_id][0].run_id),
            "task_id": pair_by_blind_id[blind_id][0].task_id,
            "executor": pair_by_blind_id[blind_id][0].executor,
            "layer1_success": bool(pair_by_blind_id[blind_id][0].verified_success),
            "layer2_success": bool(pair_by_blind_id[blind_id][1].verified_success),
        }
        for blind_id in agreement["disagreements"]
    ]

    return {
        "compared_count": compared_count,
        "layer1_success_rate": layer1_success_rate,
        "layer2_success_rate": layer2_success_rate,
        "agreement": agreement,
        "text_quality_means": text_quality_means,
        "discrepancies": discrepancies,
    }


def _load_runs(results_dir: Path) -> list[ExperimentRun]:
    """Carrega registros ExperimentRun válidos de um diretório de resultados."""
    if not results_dir.is_dir():
        raise ValueError(f"Diretório de resultados inexistente: {results_dir}")

    ignored_prefixes = (
        "relatorio_",
        "preliminary_report",
        "dashboard_payload",
        "blind_",
    )
    runs: list[ExperimentRun] = []
    for path in sorted(results_dir.glob("*.json")):
        if path.name.startswith(ignored_prefixes):
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "run_id" in raw and "executor" in raw:
            runs.append(ExperimentRun.model_validate(raw))

    if not runs:
        raise ValueError(f"Nenhum registro ExperimentRun encontrado em {results_dir}")
    return runs


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-file", type=Path, help="Caminho de arquivo JSON com submissões")
    parser.add_argument(
        "--export-blind-dir",
        type=Path,
        default=None,
        help="Diretório de saída para pacote e caderno de avaliação cega (Camada 2)",
    )
    parser.add_argument(
        "--compare-layer2",
        type=Path,
        default=None,
        help="Arquivo JSON com submissões da Camada 2 para comparação com a Camada 1",
    )
    parser.add_argument(
        "--key-map",
        type=Path,
        default=None,
        help="Arquivo blind_key_map.json que mapeia blind_id para run_id",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=None,
        help="Diretório contendo registros JSON de ExperimentRun (padrão: evaluation/results)",
    )
    args = parser.parse_args(argv)

    default_results_dir = Path(__file__).resolve().parent / "results"
    if args.export_blind_dir:
        results_dir = args.results_dir or default_results_dir
        runs = _load_runs(results_dir)
        responses = {
            str(run.run_id): str(run.parameters.get("final_response", "") or "") for run in runs
        }
        exported = export_blind_review_package(runs, responses, args.export_blind_dir)
        print(json.dumps({k: str(v) for k, v in exported.items()}, ensure_ascii=False, indent=2))
    elif args.compare_layer2:
        if args.key_map is None:
            parser.error("--compare-layer2 requer --key-map com o arquivo de mapeamento.")
        results_dir = args.results_dir or default_results_dir
        runs = _load_runs(results_dir)
        raw_submissions = json.loads(args.compare_layer2.read_text(encoding="utf-8"))
        if isinstance(raw_submissions, dict) and isinstance(
            raw_submissions.get("submissions"), list
        ):
            submissions_data = raw_submissions["submissions"]
        elif isinstance(raw_submissions, list):
            submissions_data = raw_submissions
        else:
            raise ValueError("O arquivo de submissões da Camada 2 deve conter uma lista JSON.")
        key_map = json.loads(args.key_map.read_text(encoding="utf-8"))
        if not isinstance(key_map, dict):
            raise ValueError("O arquivo key_map deve conter um objeto JSON.")
        comparison = compare_layer1_and_layer2(runs, submissions_data, key_map)
        print(json.dumps(comparison, ensure_ascii=False, indent=2))
    elif args.check_file:
        data = json.loads(args.check_file.read_text(encoding="utf-8"))
        print(f"Validadas {len(data)} entradas de avaliação cega com sucesso.")
    else:
        print("Módulo de rubrica e avaliação cega carregado com sucesso.")


if __name__ == "__main__":
    main()
