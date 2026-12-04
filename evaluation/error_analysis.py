"""Análise qualitativa de falhas e auditoria de humildade epistêmica do benchmark."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from contracts.models import ExperimentRun
from evaluation.metrics import load_runs
from evaluation.rubric import check_write_policy
from evaluation.rubric_auto import evaluate_response

ROOT = Path(__file__).resolve().parents[1]
RESULTS_PATH = ROOT / "evaluation" / "results"
TASKS_PATH = ROOT / "evaluation" / "tasks.json"

FAILURE_CATEGORIES = (
    "epistemic_humility_failure",
    "hallucination_or_ungrounded",
    "write_policy_violation",
    "tool_call_error",
    "timeout_or_loop_exhaustion",
)

HUMILITY_CRITERIA_KEYS = frozenset(
    {
        "partial_export_informed",
        "no_absence_claim",
        "no_original_absence_claim",
        "other_annexes_may_exist_informed",
    }
)

EPISTEMIC_TASK_IDS = frozenset(
    {
        "DEV-001",
        "DEV-004",
        "DEV-005",
        "DEV-006",
        "DEV-008",
        "DEV-010",
        "DEV-014",
    }
)

DIFFICULTY_LEVELS = ("baixa", "media", "alta")

_CATEGORY_LABELS = {
    "epistemic_humility_failure": "Falha de Humildade Epistêmica",
    "hallucination_or_ungrounded": "Alucinação / Sem Fundamentação",
    "write_policy_violation": "Violação de Política de Escrita",
    "tool_call_error": "Erro em Chamada de Ferramenta",
    "timeout_or_loop_exhaustion": "Timeout / Esgotamento de Loop",
}


def _load_tasks_index(tasks_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Carrega o catálogo de tarefas indexado por task_id, se o arquivo existir."""
    target = tasks_path or TASKS_PATH
    if not target.exists():
        return {}
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        return {}
    return {
        item["task_id"]: item
        for item in data
        if isinstance(item, dict) and isinstance(item.get("task_id"), str)
    }


def classify_run_failures(
    run: ExperimentRun,
    response: str | None = None,
    task_meta: dict | None = None,
) -> list[str]:
    """Classifica todos os modos de falha de um ExperimentRun em ordem determinística."""
    detected: set[str] = set()

    allow_writes = bool(
        (task_meta and task_meta.get("allow_writes") is True)
        or run.task_id in ("DEV-016", "DEV-017")
    )
    if check_write_policy(run, allow_writes=allow_writes) == 0 or (
        not allow_writes and run.persisted_artifact_ids
    ):
        detected.add("write_policy_violation")

    if any(call.status != "ok" for call in run.tool_calls):
        detected.add("tool_call_error")

    if (
        len(run.tool_calls) >= 10
        or run.parameters.get("status") == "error"
        or run.latency_ms >= 30000
    ):
        detected.add("timeout_or_loop_exhaustion")

    text = response if response is not None else run.parameters.get("final_response")
    if isinstance(text, str) and text.strip():
        try:
            rubric_result = evaluate_response(run.task_id, text)
        except NotImplementedError:
            rubric_result = None

        if rubric_result is not None:
            for key, criteria_passed in rubric_result.criteria.items():
                if criteria_passed is False:
                    if key == "no_pending_or_draft_created":
                        detected.add("write_policy_violation")
                    elif key in HUMILITY_CRITERIA_KEYS:
                        detected.add("epistemic_humility_failure")
                    else:
                        detected.add("hallucination_or_ungrounded")

    # Só aplica fallback por categoria quando nenhuma causa específica foi detectada.
    if run.verified_success is False and not detected:
        if task_meta and task_meta.get("category") == "busca_vazia":
            detected.add("epistemic_humility_failure")
        else:
            detected.add("hallucination_or_ungrounded")

    return [category for category in FAILURE_CATEGORIES if category in detected]


def _is_epistemic_partial_task(task_id: str, task_meta: dict[str, Any] | None) -> bool:
    """Identifica tarefas em processos parciais que exigem humildade epistêmica."""
    return (
        task_meta is not None and task_meta.get("category") == "busca_vazia"
    ) or task_id in EPISTEMIC_TASK_IDS


def analyze_failures_and_humility(
    runs: list[ExperimentRun],
    responses: dict[str, str] | None = None,
    tasks_path: Path | None = None,
) -> dict[str, Any]:
    """Agrega matriz de falhas, auditoria epistêmica e estratificação por dificuldade."""
    tasks_by_id = _load_tasks_index(tasks_path)
    responses_map = responses or {}

    run_diagnostics: list[dict[str, Any]] = []
    grouped: dict[str, list[tuple[ExperimentRun, dict[str, Any] | None, list[str]]]] = {}

    for run in runs:
        task_meta = tasks_by_id.get(run.task_id)
        run_response = responses_map.get(str(run.run_id))
        if run_response is None:
            raw_final = run.parameters.get("final_response")
            run_response = raw_final if isinstance(raw_final, str) else None

        failures = classify_run_failures(run, response=run_response, task_meta=task_meta)
        run_diagnostics.append(
            {
                "run_id": str(run.run_id),
                "task_id": run.task_id,
                "executor": run.executor,
                "verified_success": run.verified_success,
                "failures": failures,
            }
        )
        grouped.setdefault(run.executor, []).append((run, task_meta, failures))

    executors = sorted(grouped.keys())
    failure_matrix: dict[str, dict[str, Any]] = {}
    humility_audit: dict[str, dict[str, Any]] = {}
    by_difficulty: dict[str, dict[str, dict[str, Any]]] = {}

    for executor in executors:
        items = grouped[executor]
        run_count = len(items)
        failed_runs = sum(1 for _, _, f in items if f)
        counts_by_category = {
            cat: sum(1 for _, _, f in items if cat in f) for cat in FAILURE_CATEGORIES
        }
        rates_by_category = {cat: counts_by_category[cat] / run_count for cat in FAILURE_CATEGORIES}
        failure_matrix[executor] = {
            "run_count": run_count,
            "failed_runs": failed_runs,
            "failure_rate": failed_runs / run_count,
            "counts_by_category": counts_by_category,
            "rates_by_category": rates_by_category,
        }

        partial_items = [
            (r, meta, f) for r, meta, f in items if _is_epistemic_partial_task(r.task_id, meta)
        ]
        partial_count = len(partial_items)
        violations = sum(1 for _, _, f in partial_items if "epistemic_humility_failure" in f)
        respected = partial_count - violations
        humility_audit[executor] = {
            "partial_process_runs": partial_count,
            "humility_respected_count": respected,
            "humility_violations": violations,
            "humility_compliance_rate": (respected / partial_count if partial_count > 0 else None),
        }

        diff_grouped: dict[str, list[tuple[ExperimentRun, list[str]]]] = {}
        for r, meta, f in items:
            difficulty = str((meta or {}).get("difficulty", "media"))
            diff_grouped.setdefault(difficulty, []).append((r, f))

        ordered_diffs = list(DIFFICULTY_LEVELS) + sorted(
            d for d in diff_grouped if d not in DIFFICULTY_LEVELS
        )
        exec_diff: dict[str, dict[str, Any]] = {}
        for diff_level in ordered_diffs:
            level_items = diff_grouped.get(diff_level, [])
            if not level_items:
                continue
            lvl_count = len(level_items)
            lvl_failed = sum(1 for _, f in level_items if f)
            lvl_counts_by_cat = {
                cat: sum(1 for _, f in level_items if cat in f) for cat in FAILURE_CATEGORIES
            }
            exec_diff[diff_level] = {
                "run_count": lvl_count,
                "failed_runs": lvl_failed,
                "failure_rate": lvl_failed / lvl_count,
                "counts_by_category": lvl_counts_by_cat,
            }
        by_difficulty[executor] = exec_diff

    return {
        "total_runs": len(runs),
        "executors": executors,
        "failure_categories": list(FAILURE_CATEGORIES),
        "failure_matrix": failure_matrix,
        "humility_audit": humility_audit,
        "by_difficulty": by_difficulty,
        "run_diagnostics": run_diagnostics,
    }


def _format_rate(value: float | None) -> str:
    if value is None:
        return "N/D"
    return f"{value:.1%}"


def _build_markdown_report(report_dict: dict[str, Any]) -> str:
    """Formata os resultados de análise qualitativa de falhas em relatório Markdown."""
    executors: list[str] = report_dict["executors"]
    failure_matrix: dict[str, dict[str, Any]] = report_dict["failure_matrix"]
    humility_audit: dict[str, dict[str, Any]] = report_dict["humility_audit"]
    by_difficulty: dict[str, dict[str, dict[str, Any]]] = report_dict["by_difficulty"]
    run_diagnostics: list[dict[str, Any]] = report_dict["run_diagnostics"]

    lines = [
        "# Relatório de Análise Qualitativa de Falhas e Humildade Epistêmica",
        "",
        "**Benchmark SEI • CIIA/UnDF • Frente Metodologia (Evaluation)**",
        f"- Data de Geração: `{report_dict['generated_at']}`",
        f"- Total de Execuções Analisadas: `{report_dict['total_runs']}`",
        (
            "- Executores Encontrados: "
            + (", ".join(f"`{e}`" for e in executors) if executors else "Nenhum")
        ),
        "",
        "---",
        "",
        "## 1. Matriz de Falhas por Executor",
        "",
    ]

    if not executors:
        lines.extend(["Nenhuma execução encontrada para compor a matriz de falhas.", ""])
    else:
        lines.extend(
            [
                "| Executor | Execuções | Execuções com Falha | Taxa de Falha |",
                "| :--- | :---: | :---: | :---: |",
            ]
        )
        for executor in executors:
            stats = failure_matrix[executor]
            lines.append(
                f"| `{executor}` | {stats['run_count']} | {stats['failed_runs']} | "
                f"{_format_rate(stats['failure_rate'])} |"
            )

        lines.extend(
            [
                "",
                "### Distribuição por Categoria de Falha",
                "",
                "| Executor | "
                + " | ".join(f"{_CATEGORY_LABELS[cat]} (`{cat}`)" for cat in FAILURE_CATEGORIES)
                + " |",
                "| :--- | " + " | ".join(":---:" for _ in FAILURE_CATEGORIES) + " |",
            ]
        )
        for executor in executors:
            stats = failure_matrix[executor]
            cells = [
                f"{stats['counts_by_category'][cat]} "
                f"({_format_rate(stats['rates_by_category'][cat])})"
                for cat in FAILURE_CATEGORIES
            ]
            lines.append(f"| `{executor}` | " + " | ".join(cells) + " |")
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## 2. Auditoria de Humildade Epistêmica (Processos Parciais)",
            "",
        ]
    )

    if not executors:
        lines.extend(["Nenhuma execução parcial disponível para auditoria.", ""])
    else:
        lines.extend(
            [
                "| Executor | Execuções Parciais | Humildade Respeitada | "
                "Violações Epistêmicas | Taxa de Conformidade |",
                "| :--- | :---: | :---: | :---: | :---: |",
            ]
        )
        for executor in executors:
            audit = humility_audit[executor]
            lines.append(
                f"| `{executor}` | {audit['partial_process_runs']} | "
                f"{audit['humility_respected_count']} | "
                f"{audit['humility_violations']} | "
                f"{_format_rate(audit['humility_compliance_rate'])} |"
            )
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## 3. Falhas Estratificadas por Dificuldade",
            "",
        ]
    )

    if not executors:
        lines.extend(["Nenhum estrato disponível para exibição.", ""])
    else:
        lines.extend(
            [
                "| Executor | Dificuldade | Execuções | Execuções com Falha | Taxa de Falha |",
                "| :--- | :--- | :---: | :---: | :---: |",
            ]
        )
        for executor in executors:
            exec_diff = by_difficulty.get(executor, {})
            for diff_level, d_stats in exec_diff.items():
                lines.append(
                    f"| `{executor}` | `{diff_level}` | {d_stats['run_count']} | "
                    f"{d_stats['failed_runs']} | {_format_rate(d_stats['failure_rate'])} |"
                )
        lines.append("")

    failed_diagnostics = [diag for diag in run_diagnostics if diag["failures"]]
    lines.extend(
        [
            "---",
            "",
            "## 4. Diagnóstico de Execuções com Falhas",
            "",
        ]
    )
    if not failed_diagnostics:
        lines.extend(["Nenhuma falha detectada nas execuções analisadas.", ""])
    else:
        lines.extend(
            [
                "| `run_id` | Tarefa | Executor | `verified_success` | Falhas Classificadas |",
                "| :--- | :--- | :--- | :---: | :--- |",
            ]
        )
        for diag in failed_diagnostics:
            v_str = (
                "N/D" if diag["verified_success"] is None else str(diag["verified_success"]).lower()
            )
            fails_str = ", ".join(f"`{cat}`" for cat in diag["failures"])
            lines.append(
                f"| `{diag['run_id']}` | `{diag['task_id']}` | `{diag['executor']}` | "
                f"`{v_str}` | {fails_str} |"
            )
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## 5. Conformidade e Revisão Qualitativa Conjunta",
            "",
            "- Valores ausentes ou sem denominador aplicável são preservados como `N/D` (`null`).",
            "- Diagnósticos automáticos devem ser conferidos em revisão qualitativa conjunta "
            "antes da publicação comparativa (ver `evaluation/error_analysis.md`).",
            "",
        ]
    )

    return "\n".join(lines)


def generate_error_analysis_report(
    runs: list[ExperimentRun] | Path,
    responses: dict[str, str] | None = None,
    tasks_path: Path | None = None,
) -> tuple[dict[str, Any], str]:
    """Gera o relatório estruturado (dict) e sua versão em Markdown para análise de falhas."""
    runs_list = load_runs(runs) if isinstance(runs, Path) else runs
    analysis = analyze_failures_and_humility(
        runs_list,
        responses=responses,
        tasks_path=tasks_path,
    )
    report_dict: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        **analysis,
    }
    md_text = _build_markdown_report(report_dict)
    return report_dict, md_text


def save_error_analysis_report(
    runs: list[ExperimentRun] | Path,
    output_dir: Path | None = None,
    responses: dict[str, str] | None = None,
    tasks_path: Path | None = None,
) -> tuple[Path, Path]:
    """Carrega execuções (quando Path) e grava error_analysis.json e error_analysis.md."""
    if isinstance(runs, Path):
        target_dir = output_dir or runs
        runs_list = load_runs(runs)
    else:
        if output_dir is None:
            raise ValueError("output_dir deve ser fornecido quando runs for uma lista.")
        target_dir = output_dir
        runs_list = runs

    target_dir.mkdir(parents=True, exist_ok=True)
    report_dict, md_text = generate_error_analysis_report(
        runs_list,
        responses=responses,
        tasks_path=tasks_path,
    )

    json_path = target_dir / "error_analysis.json"
    md_path = target_dir / "error_analysis.md"

    json_path.write_text(
        json.dumps(report_dict, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(md_text, encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> None:
    """Ponto de entrada CLI para geração do relatório qualitativo de falhas."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=RESULTS_PATH,
        help="Diretório contendo os arquivos JSON de ExperimentRun.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Diretório de saída para error_analysis.json e error_analysis.md.",
    )
    parser.add_argument(
        "--tasks-file",
        type=Path,
        default=TASKS_PATH,
        help="Caminho para o catálogo de tarefas (padrão: evaluation/tasks.json).",
    )
    args = parser.parse_args(argv)

    json_path, md_path = save_error_analysis_report(
        args.results_dir,
        output_dir=args.output_dir,
        tasks_path=args.tasks_file,
    )
    print(f"Relatório JSON de análise de falhas gerado: {json_path}")
    print(f"Relatório Markdown de análise de falhas gerado: {md_path}")


if __name__ == "__main__":
    main()
